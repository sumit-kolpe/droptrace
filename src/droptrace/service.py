"""Start, pause and resume investigations. The API, the dashboard and the CLI all use this."""
import sqlite3
import uuid
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from droptrace.agent.graph import Agent, Config
from droptrace.agent.tagger import Tagger
from droptrace.config import settings
from droptrace.data.incidents import Scenario, load, open_incident
from droptrace.llm import LLM
from droptrace.tools import Toolbox
from droptrace.tracing import Trace


def find(incident: str) -> Scenario:
    for sc in load(incident.split("-")[0]):
        if sc.scenario_id == incident:
            return sc
    raise KeyError(incident)


class Service:
    def __init__(self, db: str = "runs/state.sqlite", llm_factory=None):
        if db != ":memory:":
            Path(db).parent.mkdir(exist_ok=True)
        self.saver = SqliteSaver(sqlite3.connect(db, check_same_thread=False))
        self.llm_factory = llm_factory or LLM

    def _agent(self, incident: str) -> Agent:
        sc = find(incident)
        esc = LLM(settings.escalation_base_url, settings.escalation_api_key, settings.escalation_model) if settings.escalation_model else None
        name = settings.tag_model or settings.llm_model
        tagger = Tagger(LLM(settings.tag_base_url, model=name), settings.data_dir / f"tags_{name}.json")
        return Agent(Toolbox(open_incident(sc), sc.alert_day), self.llm_factory(), Config(ask_approval=True), Trace(), esc, tagger)

    def start(self, incident: str) -> dict:
        """Investigate until the agent needs a person's decision."""
        sc = find(incident)
        run_id = f"{incident}.{uuid.uuid4().hex[:8]}"
        agent = self._agent(incident)
        out = agent.build(self.saver).invoke({"alert": {"day": sc.alert_day, "metric": sc.alert_metric, "change_pct": sc.alert_change_pct}},
                                             {"configurable": {"thread_id": run_id}, "recursion_limit": 40})
        agent.trace.save(Path("runs") / f"{run_id}.jsonl")
        return {"run_id": run_id, "status": "waiting_for_approval", "report": out["report"], "trace": agent.trace.spans}

    def decide(self, run_id: str, approved: bool) -> dict:
        """Continue a paused run. It still works after a restart because the state is on disk."""
        cfg = {"configurable": {"thread_id": run_id}}
        graph = self._agent(run_id.split(".")[0]).build(self.saver)
        if not graph.get_state(cfg).next:
            raise ValueError("this run is not waiting for a decision")
        out = graph.invoke(Command(resume=approved), cfg)
        return {"run_id": run_id, "status": "approved" if out["approved"] else "rejected", "report": out["report"]}
