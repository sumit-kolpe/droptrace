"""Score every system on the same incidents and save every answer, right or wrong."""
import datetime as dt
import json
import time
from pathlib import Path

from droptrace.agent.graph import (
    DIRECT_QUESTION,
    DROPTRACE,
    SQL_AGENT,
    TOOL_AGENT,
    VERIFIED_AGENT,
    Agent,
)
from droptrace.agent.prompts import describe
from droptrace.agent.tagger import Tagger, tag_file
from droptrace.data.incidents import Scenario, load, open_incident
from droptrace.llm import LLM
from droptrace.retrieval import embed
from droptrace.signatures import rank, site_wide
from droptrace.tools import Toolbox

CONFIGS = {c.name: c for c in (SQL_AGENT, TOOL_AGENT, VERIFIED_AGENT, DIRECT_QUESTION, DROPTRACE)}
SIMILARITY_CUTOFF = 0.50  # chosen on dev


def rules_only(box: Toolbox, cutoff: float = SIMILARITY_CUTOFF) -> dict:
    """No language model: statistics pick the cause, embeddings pick the change."""
    ranked = rank(box.evidence)
    top = site_wide(box.evidence, ranked) or next((v for v in ranked if v.passed), None)
    if top is None:
        return {"cause": "no_incident", "segment": None, "change_id": None, "lost": 0.0}
    on = dt.date.fromisoformat(top.onset)
    options = box.changes((on - dt.timedelta(days=2)).isoformat(), (on + dt.timedelta(days=1)).isoformat())
    q = embed(describe(top.cause, top.segment))
    scored = sorted(((float(embed(f"{o['title']}. {o['body']}") @ q), o["change_id"]) for o in options), reverse=True)
    dim = next((k for k, v in box.evidence.rev_share.items() if top.segment in v), None)
    lost = box.analyzer.revenue_lost(top.cause, dim, top.segment, top.onset) if dim else box.analyzer.revenue_lost_everywhere(top.onset)
    return {"cause": top.cause, "segment": top.segment, "change_id": scored[0][1] if scored and scored[0][0] >= cutoff else None,
            "lost": lost}


def grade(sc: Scenario, d: dict, lost: float) -> dict:
    cause = "other" if sc.cause in ("regional", "interaction") else sc.cause
    seg = set((d["segment"] or "").split("+")) == set((sc.segment or "").split("+"))
    ok_cause = d["cause"] == cause and (seg or cause == "no_incident")
    ok_change = d["change_id"] == sc.culprit_change_id
    return {"cause_ok": ok_cause, "change_ok": ok_change, "full_ok": ok_cause and ok_change,
            "lost_true": sc.true_revenue_lost, "lost_est": round(lost, 2)}


def run_system(system: str, split: str, model: str = "none", llm_args: dict | None = None, limit: int | None = None, out_dir: str = "results/raw", every: int = 1, tag_model: str | None = None) -> dict:
    """`tag_model` reads the change notes. It runs when a note is written, so it can be slower and better."""
    tag_model = tag_model or model
    label = model if tag_model == model else f"{model}+{tag_model}"
    path = Path(out_dir) / f"{split}__{system}__{label.replace('/', '_')}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    done = {json.loads(line)["id"] for line in path.open()} if path.exists() else set()
    for sc in load(split)[::every][:limit]:
        if sc.scenario_id in done:
            continue
        start = time.time()
        box = Toolbox(open_incident(sc), sc.alert_day)
        row = {"id": sc.scenario_id, "truth": [sc.cause, sc.segment, sc.culprit_change_id]}
        if system == "rules_only":
            d = rules_only(box)
            row |= {"answer": [d["cause"], d["segment"], d["change_id"]], **grade(sc, d, d["lost"]), "tokens": 0, "path": "rules"}
        else:
            llm = LLM(model=model, **(llm_args or {}))
            tagger = Tagger(LLM(model=tag_model, budget=10**9, **(llm_args or {})), tag_file(tag_model))
            agent = Agent(box, llm, CONFIGS[system], tagger=tagger)
            s = agent.run({"day": sc.alert_day, "metric": sc.alert_metric, "change_pct": sc.alert_change_pct})
            d = s["diagnosis"]
            row |= {"answer": [d["cause"], d["segment"], d["change_id"]], **grade(sc, d, s["revenue_lost"]), "verified": s["verified"], "path": s["path"],
                    "revisions": s["revisions"], "prompt_tokens": llm.usage.prompt_tokens, "completion_tokens": llm.usage.completion_tokens,
                    "tokens": llm.usage.total + tagger.cold_tokens, "tag_tokens": tagger.cold_tokens, "llm_calls": llm.usage.calls, "llm_seconds": round(llm.usage.seconds, 1),
                    "tools": [x.get("tool") for x in agent.trace.spans if x["kind"] == "tool"], "gave_up": d.get("gave_up", False), "reason": d.get("change_reason", "")}
        row["seconds"] = round(time.time() - start, 1)
        with path.open("a") as f:
            f.write(json.dumps(row) + "\n")
    return summarise(path)


def tag_all(split: str, model: str, llm_args: dict | None = None) -> None:
    """Read every change note once, as an ingestion job would."""
    tagger = Tagger(LLM(model=model, budget=10**9, **(llm_args or {})), tag_file(model))
    for sc in load(split):
        for c in sc.changes:
            tagger.tag(c)


def summarise(path: Path) -> dict:
    rows = [json.loads(line) for line in Path(path).open()]
    n = len(rows)
    return {"file": Path(path).stem, "n": n, **{k: round(sum(r[f"{k}_ok"] for r in rows) / n, 3) for k in ("cause", "change", "full")},
            "tokens": round(sum(r["tokens"] for r in rows) / n), "seconds": round(sum(r["seconds"] for r in rows) / n, 1)}
