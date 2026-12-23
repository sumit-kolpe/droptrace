"""The agent as a LangGraph state machine.

triage -> (fast path | investigate <-> verify) -> attribute -> size -> approve -> act

Code does the maths and the checking. Language models do two jobs only: decide what to look at
when the case is unusual, and read messy human notes to find the change behind it.
"""
import json
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from droptrace.agent.prompts import ANALYST, INVESTIGATOR, SQL_ONLY, describe
from droptrace.agent.tagger import AREA_OF_CAUSE, Tagger
from droptrace.llm import LLM, BudgetExceeded
from droptrace.signatures import check, rank, scope_problem, site_wide, surprise
from droptrace.tools import SCHEMAS, Toolbox
from droptrace.tracing import Trace

OWNERS = {"checkout_bug": "Checkout engineering", "payment_outage": "Payments", "traffic_loss": "Growth marketing", "stockout": "Supply chain",
          "price_change": "Pricing", "tracking_loss": "Data engineering", "mix_shift": "Growth marketing", "other": "Incident lead", "site_outage": "Platform engineering", "no_incident": "Nobody"}
ACTIONS = {"checkout_bug": "Roll back the latest release for {s}", "payment_outage": "Send {s} payments to the backup provider",
           "traffic_loss": "Restore delivery for {s}", "stockout": "Hide sold-out {s} items and speed up the restock", "price_change": "Review the new {s} prices",
           "tracking_loss": "Fix event tracking on {s} and do not roll back anything customer-facing", "mix_shift": "No fix needed; report conversion by channel until the {s} push ends",
           "other": "Open an incident for {s}", "site_outage": "Declare a site-wide incident and roll back the latest shared change", "no_incident": "Close the alert"}


class State(TypedDict, total=False):
    alert: dict
    diagnosis: dict
    path: str
    messages: list
    revisions: int
    verified: bool
    objections: list
    facts: list
    onset: str
    revenue_lost: float
    report: dict
    approved: bool


@dataclass
class Config:
    fast_path: bool = True          # let the statistics answer clear cases
    tools: tuple = ("kpi_breakdown", "scan_segments", "check_catalog", "compare_ledger", "search_changes", "run_sql")
    verify: bool = True
    analyst: bool = True
    tag_notes: bool = True          # False brings back the first design, one direct question
    ask_approval: bool = False
    max_steps: int = 8
    max_revisions: int = 1
    system: str = INVESTIGATOR
    name: str = "droptrace"


SQL_AGENT = Config(fast_path=False, tools=("search_changes", "run_sql"), verify=False, analyst=False, max_steps=10, system=SQL_ONLY, name="sql_agent")
TOOL_AGENT = Config(fast_path=False, verify=False, analyst=False, name="tool_agent")
VERIFIED_AGENT = Config(fast_path=False, name="verified_agent")
DROPTRACE = Config()
DIRECT_QUESTION = Config(tag_notes=False, name="direct_question")


def _clean(value: Any) -> str | None:
    v = re.sub(r"\s*[+&,]\s*", "+", str(value or "").strip())
    v = re.sub(r"(device|channel|region|department|payment_method)\s*[:=]\s*", "", v)  # "channel:organic" means organic
    return None if v.lower() in ("", "none", "null", "n/a", "all") else v


@dataclass
class Agent:
    box: Toolbox
    llm: LLM
    cfg: Config = field(default_factory=Config)
    trace: Trace = field(default_factory=Trace)
    escalation: LLM | None = None
    tagger: Tagger | None = None

    # ---------- nodes ----------
    def triage(self, state: State) -> State:
        with self.trace.span("triage"):
            if self.cfg.fast_path:
                ranked = rank(self.box.evidence)
                top = next((v for v in ranked if v.passed), None)
                outage = site_wide(self.box.evidence, ranked)
                top = outage or top
                odd = None if outage else surprise(self.box.evidence, ranked)
                if odd is None:
                    d = {"cause": top.cause if top else "no_incident", "segment": top.segment if top else None, "change_id": None}
                    return {"path": "fast", "diagnosis": d, "verified": True, "objections": [], "revisions": 0,
                            "onset": top.onset if top else state["alert"]["day"],
                            "facts": top.facts if top else ["no segment moved differently from the others"]}
                hint = f"\n\nAutomatic checks found something unusual: {odd.text}. Check it with scan_segments. If it holds, the cause is other and the segment is {odd.segment}. If not, give the standard cause."
            else:
                hint = ""
            a = state["alert"]
            user = f"ALERT on {a['day']}: {a['metric']} is {a['change_pct']:+.0f}% against the same weekdays before.{hint}"
            if "kpi_breakdown" in self.cfg.tools:
                user += f"\n\nKPI breakdown, last 4 days:\n{self.box.kpi_breakdown()}"
            return {"path": "investigate", "revisions": 0, "objections": [], "messages": [{"role": "system", "content": self.cfg.system}, {"role": "user", "content": user}]}

    def investigate(self, state: State) -> State:
        messages = list(state["messages"])
        # The second attempt can use a stronger model. Easy cases never pay for it.
        llm = self.escalation if (state["revisions"] > 0 and self.escalation) else self.llm
        schemas = [SCHEMAS[t] for t in (*self.cfg.tools, "submit_diagnosis")]
        seen: set[str] = set()
        for step in range(self.cfg.max_steps):
            if step == self.cfg.max_steps - 1:
                schemas = [SCHEMAS["submit_diagnosis"]]
                messages.append({"role": "user", "content": "Call submit_diagnosis now with your best answer."})
            try:
                with self.trace.span("model", model=llm.model):
                    reply = llm.chat(messages, tools=schemas)
            except BudgetExceeded:
                break
            calls = reply.get("tool_calls") or []
            messages.append({"role": "assistant", "content": reply.get("content") or "", **({"tool_calls": calls} if calls else {})})
            if not calls:
                messages.append({"role": "user", "content": "Use a tool, or call submit_diagnosis if you are done."})
                continue
            for c in calls:
                name = c["function"]["name"]
                try:
                    args = json.loads(c["function"]["arguments"] or "{}")
                except ValueError:
                    args = {}
                if name == "submit_diagnosis":
                    self.trace.event("submit", **args)
                    d = {"cause": args.get("cause", "no_incident"), "segment": _clean(args.get("segment")), "change_id": _clean(args.get("change_id"))}
                    return {"messages": messages, "diagnosis": d}
                key = name + json.dumps(args, sort_keys=True)
                with self.trace.span("tool", tool=name, args=args):
                    out = "You already ran this. Use the earlier result." if key in seen else self.box.call(name, args)[:1800]
                seen.add(key)
                messages.append({"role": "tool", "tool_call_id": c.get("id", "0"), "content": out})
        return {"messages": messages, "diagnosis": {"cause": "no_incident", "segment": None, "change_id": None, "gave_up": True}}

    def verify(self, state: State) -> State:
        d = state["diagnosis"]
        with self.trace.span("verify", cause=d["cause"], segment=d["segment"]) as s:
            v = check(self.box.evidence, d["cause"], d["segment"])
            if v.passed and (wide := scope_problem(self.box.evidence, d["cause"], d["segment"])):
                v.passed = False
                v.problems.append(wide)
            s["passed"] = v.passed
        out: State = {"verified": v.passed, "facts": v.facts, "objections": v.problems, "onset": v.onset or state["alert"]["day"]}
        if self.cfg.verify and not v.passed and state["revisions"] < self.cfg.max_revisions:
            note = "A check of your answer failed: " + "; ".join(v.problems) + ". Look again and submit a better answer."
            out |= {"messages": [*state["messages"], {"role": "user", "content": note}], "revisions": state["revisions"] + 1}
        elif not v.passed:
            out["revisions"] = self.cfg.max_revisions + 1
        return out

    def attribute(self, state: State) -> State:
        """Find the change behind a confirmed cause."""
        d = dict(state["diagnosis"])
        if not self.cfg.analyst or d["cause"] == "no_incident":
            if d["cause"] == "no_incident":
                d["change_id"] = None
            return {"diagnosis": d}
        onset = date.fromisoformat(state["onset"])
        options = self.box.changes((onset - timedelta(days=2)).isoformat(), (onset + timedelta(days=1)).isoformat())
        if not options:
            return {"diagnosis": d | {"change_id": None}}
        if self.cfg.tag_notes and d["cause"] in AREA_OF_CAUSE and d["segment"]:
            self.tagger = self.tagger or Tagger(self.llm)
            with self.trace.span("tag_notes", notes=len(options)):
                hit = self.tagger.match(d["cause"], d["segment"], state["onset"], options)
            return {"diagnosis": d | {"change_id": hit["change_id"] if hit else None}}
        # No tag covers an unknown kind of failure, so compare the notes with the incident directly.
        listing = "\n".join(f"{o['change_id']} | {o['day']} | {o['team']} | {o['title']} | {o['body']}" for o in options)
        schema = {"type": "object", "additionalProperties": False, "required": ["reason", "change_id"], "properties": {
            "reason": {"type": "string", "maxLength": 300}, "change_id": {"type": "string", "enum": [*[o["change_id"] for o in options], "none"]}}}
        with self.trace.span("model", model=self.llm.model, role="analyst"):
            ans = self.llm.json([{"role": "system", "content": ANALYST}, {"role": "user", "content":
                                 f"INCIDENT: {describe(d['cause'], d['segment'])}. Started around {onset}.\n\nCHANGES:\n{listing}\n\nWhich change caused it? Give a short reason, then the id or none."}], schema)
        d["change_id"], d["change_reason"] = _clean(ans.get("change_id")), ans.get("reason", "")
        return {"diagnosis": d}

    def size(self, state: State) -> State:
        """Put a dollar figure on it and write the report. Every number comes from code."""
        d, a = state["diagnosis"], state["alert"]
        parts = (d["segment"] or "").split("+")
        dim = next((k for k, v in self.box.evidence.rev_share.items() if parts[0] in v), None)
        known = {seg for v in self.box.evidence.rev_share.values() for seg in v}
        if d["cause"] == "site_outage":
            lost = self.box.analyzer.revenue_lost_everywhere(state["onset"])
        elif not dim or not set(parts) <= known or len(parts) > 2:
            lost = 0.0  # the model named something that does not exist; the report is already marked unverified
        elif len(parts) == 2:
            lost = self.box.analyzer.revenue_lost_pair(parts, state["onset"])
        else:
            lost = self.box.analyzer.revenue_lost(d["cause"], dim, d["segment"], state["onset"])
        change = next((c for c in self.box.changes() if c["change_id"] == d["change_id"]), None)
        days = max(1, (date.fromisoformat(a["day"]) - date.fromisoformat(state["onset"])).days + 1)
        report = {
            "title": f"{a['metric'].capitalize()} {a['change_pct']:+.0f}% on {a['day']}", "cause": d["cause"], "segment": d["segment"],
            "summary": describe(d["cause"], d["segment"]), "started": state["onset"], "verified": state["verified"], "evidence": state["facts"],
            "open_questions": state["objections"], "change": change, "revenue_lost": round(lost), "revenue_lost_per_day": round(lost / days),
            "owner": OWNERS[d["cause"]], "proposed_action": ACTIONS[d["cause"]].format(s=(d["segment"] or "").replace("_", " ")),
            "path": state["path"], "tokens": self.llm.usage.total + (self.escalation.usage.total if self.escalation else 0)
            + (self.tagger.llm.usage.total if self.tagger and self.tagger.llm is not self.llm else 0)}
        return {"report": report, "revenue_lost": lost}

    def approve(self, state: State) -> State:
        """Stop and wait for a person. Nothing leaves the system without a yes."""
        if not self.cfg.ask_approval:
            return {"approved": False}
        answer = interrupt({"question": state["report"]["proposed_action"], "report": state["report"]})
        return {"approved": bool(answer)}

    def act(self, state: State) -> State:
        """Write a ticket to the outbox. This is the only side effect the agent has."""
        if state["approved"]:
            box = Path("outbox")
            box.mkdir(exist_ok=True)
            name = re.sub(r"[^a-z0-9]+", "-", state["report"]["title"].lower()).strip("-")
            (box / f"{name}.json").write_text(json.dumps(state["report"], indent=2, default=str))
        return {}

    # ---------- wiring ----------
    def build(self, checkpointer=None):
        g = StateGraph(State)
        for n in ("triage", "investigate", "verify", "attribute", "size", "approve", "act"):
            g.add_node(n, getattr(self, n))
        g.add_edge(START, "triage")
        g.add_conditional_edges("triage", lambda s: "attribute" if s["path"] == "fast" else "investigate", ["attribute", "investigate"])
        g.add_edge("investigate", "verify")
        g.add_conditional_edges("verify", lambda s: "investigate" if self.cfg.verify and not s["verified"] and s["revisions"] <= self.cfg.max_revisions else "attribute", ["investigate", "attribute"])
        g.add_edge("attribute", "size")
        g.add_edge("size", "approve")
        g.add_edge("approve", "act")
        g.add_edge("act", END)
        return g.compile(checkpointer=checkpointer)

    def run(self, alert: dict) -> State:
        return self.build().invoke({"alert": alert}, {"recursion_limit": 40})
