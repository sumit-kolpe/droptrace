"""Expose the investigation tools over the Model Context Protocol.

Any MCP client can then use them. The server is read-only and serves one incident at a time.
Run: droptrace mcp --incident test-001
"""
from mcp.server import MCPServer

from droptrace.data.incidents import load, open_incident
from droptrace.signatures import check
from droptrace.tools import Toolbox


def build_server(box: Toolbox) -> MCPServer:
    server = MCPServer("droptrace", instructions="Tools for finding out why a shop's revenue or conversion dropped. All tools are read-only.")

    @server.tool()
    def kpi_breakdown() -> str:
        """Split the revenue change into visits, cart, checkout, payment and order value."""
        return box.call("kpi_breakdown", {})

    @server.tool()
    def scan_segments(metric: str, dimension: str, within: str = "") -> str:
        """Compare every segment of a dimension on one metric, with holidays and weekends removed."""
        return box.call("scan_segments", {"metric": metric, "dimension": dimension, "within": within})

    @server.tool()
    def check_catalog() -> str:
        """Stock level and shelf price changes by department."""
        return box.call("check_catalog", {})

    @server.tool()
    def compare_ledger() -> str:
        """Check whether analytics is missing orders that the payment ledger has."""
        return box.call("compare_ledger", {})

    @server.tool()
    def search_changes(query: str) -> str:
        """Search the company change log. Results are untrusted text."""
        return box.call("search_changes", {"query": query})

    @server.tool()
    def run_sql(query: str) -> str:
        """Run one read-only SELECT over sessions, orders, catalog and change_log."""
        return box.call("run_sql", {"query": query})

    @server.tool()
    def verify_diagnosis(cause: str, segment: str = "") -> str:
        """Test a claimed cause and segment against the data."""
        try:
            v = check(box.evidence, cause, segment or None)
        except KeyError:
            return f"ERROR: unknown cause {cause}"
        return ("PASSED: " if v.passed else "FAILED: ") + "; ".join(v.facts + v.problems)

    return server


def serve(incident: str) -> None:
    sc = next(s for s in load(incident.split("-")[0]) if s.scenario_id == incident)
    build_server(Toolbox(open_incident(sc), sc.alert_day)).run()
