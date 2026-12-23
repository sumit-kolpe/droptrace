"""The agent is tested with a scripted model, so these tests are fast and always the same."""
import json

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from droptrace.agent.graph import Agent, Config, _clean
from droptrace.llm import Usage
from droptrace.tools import Toolbox

ALERT = {"day": "2020-02-04", "metric": "revenue", "change_pct": -15.0}


class ScriptedLLM:
    model = "scripted"

    def __init__(self, turns=(), answers=()):
        self.turns, self.answers, self.usage, self.seen = list(turns), list(answers), Usage(), []

    def chat(self, messages, tools=None, **_):
        self.usage.calls += 1
        self.seen.append(list(messages))
        name, args = self.turns.pop(0)
        return {"content": "", "tool_calls": [{"id": "1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}

    def json(self, messages, schema, max_tokens=0):
        self.usage.calls += 1
        self.seen.append(list(messages))
        return self.answers.pop(0)


def submit(cause, segment="none"):
    return ("submit_diagnosis", {"cause": cause, "segment": segment, "change_id": "none", "reason": "x"})


def test_clear_case_never_opens_an_investigation(make):
    sc, con = make("checkout_bug", "android_app")
    llm = ScriptedLLM(answers=[{"area": "ordering_step"}, {"segment": "android_app"}])
    out = Agent(Toolbox(con, sc.alert_day), llm).run(ALERT)
    assert out["path"] == "fast" and out["verified"]
    assert (out["diagnosis"]["cause"], out["diagnosis"]["change_id"]) == ("checkout_bug", "CHG-101")
    assert llm.usage.calls == 2  # both calls read the one change note


def test_note_about_another_device_is_not_blamed(make):
    sc, con = make("checkout_bug", "desktop")
    llm = ScriptedLLM(answers=[{"area": "ordering_step"}, {"segment": "android_app"}])
    assert Agent(Toolbox(con, sc.alert_day), llm).run(ALERT)["diagnosis"]["change_id"] is None


def test_verifier_sends_a_wrong_answer_back(make):
    sc, con = make("checkout_bug", "android_app")
    llm = ScriptedLLM(turns=[submit("stockout", "nails"), submit("checkout_bug", "android_app")],
                      answers=[{"area": "nothing"}])
    out = Agent(Toolbox(con, sc.alert_day), llm, Config(fast_path=False)).run(ALERT)
    assert out["verified"] and out["diagnosis"]["segment"] == "android_app"
    assert "A check of your answer failed" in llm.seen[1][-1]["content"]


def test_answer_that_never_passes_is_marked_unverified(make):
    sc, con = make("checkout_bug", "android_app")
    llm = ScriptedLLM(turns=[submit("no_incident"), submit("no_incident")])
    out = Agent(Toolbox(con, sc.alert_day), llm, Config(fast_path=False)).run(ALERT)
    assert not out["report"]["verified"] and out["report"]["open_questions"]


def test_step_limit_stops_a_looping_model(make):
    sc, con = make("no_incident")
    llm = ScriptedLLM(turns=[("kpi_breakdown", {})] * 20)
    out = Agent(Toolbox(con, sc.alert_day), llm, Config(fast_path=False, verify=False, max_steps=4)).run(ALERT)
    assert llm.usage.calls == 4 and out["diagnosis"]["gave_up"]


@pytest.mark.parametrize("approved", [True, False])
def test_nothing_happens_before_a_person_decides(make, tmp_path, monkeypatch, approved):
    monkeypatch.chdir(tmp_path)
    sc, con = make("no_incident")
    saver, cfg = MemorySaver(), {"configurable": {"thread_id": "1"}}

    def graph():
        return Agent(Toolbox(con, sc.alert_day), ScriptedLLM(), Config(ask_approval=True)).build(saver)

    graph().invoke({"alert": ALERT}, cfg)
    assert not (tmp_path / "outbox").exists()
    graph().invoke(Command(resume=approved), cfg)  # a new agent object, as after a restart
    assert (tmp_path / "outbox").exists() == approved


def test_segment_names_are_tidied():
    assert _clean("channel:organic") == "organic"
    assert _clean("android_app & card") == "android_app+card"
    assert _clean("None") is None


@pytest.mark.parametrize("segment", ["card+nonsense", "nonsense", "card+ios_app+west"])
def test_made_up_segment_does_not_crash_the_run(make, segment):
    sc, con = make("no_incident")
    llm = ScriptedLLM(turns=[submit("payment_outage", segment)], answers=[{"area": "nothing"}] * 3)
    out = Agent(Toolbox(con, sc.alert_day), llm, Config(fast_path=False, verify=False, analyst=False)).run(ALERT)
    assert out["report"]["revenue_lost"] == 0 and not out["report"]["verified"]
