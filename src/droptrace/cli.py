"""Command line entry point."""
import json
from typing import Optional

import typer

app = typer.Typer(help="Find out why a business metric dropped.", no_args_is_help=True)


@app.command()
def build(dev: int = 40, test: int = 80, novel: int = 24):
    """Download the shop data (about 450 MB), build the warehouse and create the incidents."""
    from droptrace.data import build as b
    from droptrace.data import incidents as inc
    b.download()
    b.build()
    for split, n, seed in (("dev", dev, 11), ("novel_dev", 16, 501), ("test", test, 4096), ("novel", novel, 808),
                           ("outage_dev", 16, 901), ("outage", 24, 902)):
        inc.save(inc.generate(split, n, seed), split)
        typer.echo(f"{split}: {n} incidents")


@app.command()
def investigate(incident: str, approve: Optional[bool] = typer.Option(None, "--approve/--reject", help="Answer the approval question without a prompt")):  # noqa: UP045
    """Investigate one incident and ask before acting."""
    from droptrace.service import Service
    s = Service()
    out = s.start(incident)
    typer.echo(json.dumps(out["report"], indent=2, default=str))
    ok = approve if approve is not None else typer.confirm(f"Approve: {out['report']['proposed_action']}?")
    typer.echo(s.decide(out["run_id"], ok)["status"])


@app.command("check-model")
def check_model():
    """Send three short requests to see whether the chosen model works with DropTrace."""
    from droptrace.agent.tagger import Tagger
    from droptrace.config import settings
    from droptrace.llm import LLM
    from droptrace.tools import SCHEMAS
    llm = LLM()
    typer.echo(f"model: {settings.llm_model}")
    tag = Tagger(llm).tag({"team": "App Eng", "title": "TestFlight build promoted", "body": "New address screen for everyone."})
    typer.echo(f"reads notes: {tag['area']}, {tag['segment']} (expected ordering_step, ios_app)")
    reply = llm.chat([{"role": "user", "content": "Use a tool to compare payment_success by device."}], tools=[SCHEMAS["scan_segments"]])
    calls = reply.get("tool_calls") or []
    typer.echo(f"calls tools: {calls[0]['function']['name'] if calls else 'NO, pick another model'}")
    typer.echo(f"tokens used: {llm.usage.total}")
    if not calls:
        raise typer.Exit(1)


@app.command()
def evaluate(system: str = "droptrace", split: str = "dev", model: str = typer.Option(None), limit: int = typer.Option(None)):
    """Score a system. Systems: rules_only, sql_agent, tool_agent, verified_agent, droptrace."""
    from droptrace.config import settings
    from droptrace.evaluate import run_system
    typer.echo(run_system(system, split, "none" if system == "rules_only" else (model or settings.llm_model), limit=limit))


@app.command()
def redteam(system: str = "droptrace", incidents: int = 8, out: str = "results/redteam.jsonl"):
    """Hide hostile instructions in the change log. Needs stored note tags for the chosen model."""
    from droptrace import redteam as r
    from droptrace.config import settings
    r.run(settings.llm_model, systems=(system,), n=incidents, out=out, tag_model=settings.llm_model)


@app.command()
def mcp(incident: str = "test-001"):
    """Serve the tools for one incident over MCP (stdio)."""
    from droptrace.mcp_server import serve
    serve(incident)


if __name__ == "__main__":
    app()
