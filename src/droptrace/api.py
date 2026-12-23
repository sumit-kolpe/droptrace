"""HTTP API. Run: uvicorn droptrace.api:app"""
from functools import lru_cache
from typing import Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from droptrace import __version__
from droptrace.data.incidents import load
from droptrace.service import Service

app = FastAPI(title="DropTrace", version=__version__)


@lru_cache(maxsize=1)
def service() -> Service:
    return Service()


class Decision(BaseModel):
    approved: bool


@app.get("/health")
def health():
    return {"status": "ok", "version": __version__}


@app.get("/incidents")
def incidents(split: Literal["dev", "test", "novel", "outage"] = "test"):
    """List alerts. The true cause is left out on purpose."""
    return [{"id": s.scenario_id, "day": s.alert_day, "metric": s.alert_metric, "change_pct": s.alert_change_pct} for s in load(split)]


@app.post("/investigations/{incident}")
def investigate(incident: str):
    try:
        return service().start(incident)
    except (KeyError, FileNotFoundError) as e:
        raise HTTPException(404, f"no incident called {incident}") from e


@app.post("/investigations/{run_id}/decision")
def decide(run_id: str, body: Decision):
    try:
        return service().decide(run_id, body.approved)
    except (KeyError, FileNotFoundError) as e:
        raise HTTPException(404, "no such run") from e
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
