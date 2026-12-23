import asyncio

from fastapi.testclient import TestClient
from mcp import Client

from droptrace import api
from droptrace.mcp_server import build_server
from droptrace.tools import Toolbox


def test_mcp_client_can_use_the_tools(make):
    sc, con = make("checkout_bug", "android_app")
    server = build_server(Toolbox(con, sc.alert_day))

    async def go():
        async with Client(server) as c:
            names = {t.name for t in (await c.list_tools()).tools}
            ok = await c.call_tool("verify_diagnosis", {"cause": "checkout_bug", "segment": "android_app"})
            bad = await c.call_tool("run_sql", {"query": "drop table orders"})
            return names, ok.content[0].text, bad.content[0].text

    names, ok, bad = asyncio.run(go())
    assert {"scan_segments", "run_sql", "verify_diagnosis"} <= names
    assert ok.startswith("PASSED") and bad.startswith("BLOCKED")


class FakeService:
    def start(self, incident):
        if incident != "test-001":
            raise KeyError(incident)
        return {"run_id": "test-001.a", "status": "waiting_for_approval", "report": {}, "trace": []}

    def decide(self, run_id, approved):
        if run_id == "test-001.done":
            raise ValueError("this run is not waiting for a decision")
        return {"run_id": run_id, "status": "approved" if approved else "rejected", "report": {}}


def test_api(monkeypatch):
    monkeypatch.setattr(api, "service", FakeService)
    c = TestClient(api.app)
    assert c.get("/health").json()["status"] == "ok"
    assert c.post("/investigations/test-001").json()["status"] == "waiting_for_approval"
    assert c.post("/investigations/nope").status_code == 404
    assert c.post("/investigations/test-001.a/decision", json={"approved": True}).json()["status"] == "approved"
    assert c.post("/investigations/test-001.done/decision", json={"approved": True}).status_code == 409
