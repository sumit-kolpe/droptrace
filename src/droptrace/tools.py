"""The agent's tools. Each one returns a few short lines, because tokens cost time and money."""
from droptrace.data.incidents import CAUSE_DIMENSION, CAUSES, DIMENSIONS
from droptrace.retrieval import hybrid_search
from droptrace.signatures import Evidence
from droptrace.sqlguard import UnsafeSQL, guard
from droptrace.stats import DIMS, METRICS, Analyzer, SegmentEffect

ALL_SEGMENTS = [s for v in DIMENSIONS.values() for s in v]


def _line(e: SegmentEffect) -> str:
    strength = "STRONG" if abs(e.z) >= 5 and abs(e.vs_others_pct) >= 7 else "normal"
    return f"{e.segment}: {e.before:.4g} -> {e.after:.4g}, {e.vs_others_pct:+.0f}% vs other segments, {strength} (z={e.z:.0f}), since {e.onset}"


class Toolbox:
    def __init__(self, con, alert_day: str):
        self.con = con
        self.alert_day = alert_day
        self.analyzer = Analyzer(con, alert_day)
        self.evidence = Evidence(self.analyzer)

    def kpi_breakdown(self) -> str:
        """Split the revenue change into funnel steps."""
        rows = self.analyzer.overview().itertuples()
        return "\n".join(f"{r.step}: expected {r.expected:,.4g}, actual {r.actual:,.4g} ({r.change_pct:+.0f}%)" for r in rows)

    def scan_segments(self, metric: str, dimension: str, within: str | None = None) -> str:
        """Compare all segments of one dimension on one metric."""
        rows = self.analyzer.scan(metric, dimension, within or None)
        share = self.evidence.rev_share.get(dimension, {})
        return "\n".join(_line(r) + f", {100 * share.get(r.segment, 0):.0f}% of revenue" for r in rows)

    def check_catalog(self) -> str:
        """Look at stock levels and shelf prices by department."""
        rows = [r for r in self.analyzer.catalog_scan()]
        return "\n".join(f"{r.metric} {_line(r)}" for r in sorted(rows, key=lambda r: (r.metric, -abs(r.z))))

    def compare_ledger(self) -> str:
        """Compare analytics orders with the payment ledger, by device."""
        return "\n".join(_line(r) for r in self.analyzer.scan("tracked_orders_ratio", "device")) + "\n(1.0 means analytics saw every paid order)"

    def changes(self, first: str | None = None, last: str | None = None) -> list[dict]:
        q = "SELECT change_id, CAST(day AS VARCHAR) AS day, team, title, body FROM change_log WHERE day BETWEEN coalesce(?, DATE '1900-01-01') AND coalesce(?, DATE '2999-01-01') ORDER BY day, change_id"
        return self.con.execute(q, [first, last]).df().to_dict("records")

    def search_changes(self, query: str) -> str:
        """Search the company change log."""
        hits = hybrid_search(query, self.changes(), 5)
        return "\n".join(f"{h['change_id']} {h['day']} [{h['team']}] {h['title']}: {h['body']}" for h in hits) or "no entries"

    def run_sql(self, query: str) -> str:
        """Run one read-only SELECT."""
        return self.con.execute(guard(query)).df().to_csv(index=False, float_format="%.4g", sep="|")

    def call(self, name: str, args: dict) -> str:
        """Run a tool. Errors come back as text so the model can correct itself."""
        if name not in HANDLERS:
            return f"ERROR: unknown tool {name}. Available: {', '.join(HANDLERS)}"
        try:
            return getattr(self, name)(**args)
        except UnsafeSQL as e:
            return f"BLOCKED: {e}"
        except Exception as e:  # noqa: BLE001 - the model needs to see any tool error
            return f"ERROR: {str(e)[:300]}"


HANDLERS = ["kpi_breakdown", "scan_segments", "check_catalog", "compare_ledger", "search_changes", "run_sql"]


def _fn(name, description, properties=None, required=None):
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties or {}, "required": required or list(properties or {})}}}


SUBMIT = _fn("submit_diagnosis", "Give the final answer. Call this once, when the evidence is clear.", {
    "cause": {"type": "string", "enum": [*CAUSES, "other"]},
    "segment": {"type": "string", "description": "the affected segment, e.g. android_app, or a pair such as android_app+card, or none"},
    "change_id": {"type": "string", "description": "the change-log id that caused it, or none"},
    "reason": {"type": "string", "description": "one sentence with the key number"}})

SCHEMAS = {
    "kpi_breakdown": _fn("kpi_breakdown", "Split the revenue change into visits, cart, checkout, payment and order value."),
    "scan_segments": _fn("scan_segments", "Compare every segment of a dimension on one metric, with holidays and weekends removed. Use 'within' to look inside one segment.", {
        "metric": {"type": "string", "enum": list(METRICS)}, "dimension": {"type": "string", "enum": DIMS},
        "within": {"type": "string", "description": "optional segment to look inside, e.g. android_app"}}, ["metric", "dimension"]),
    "check_catalog": _fn("check_catalog", "Stock level and shelf price changes by department."),
    "compare_ledger": _fn("compare_ledger", "Check whether analytics is missing orders that the payment ledger has."),
    "search_changes": _fn("search_changes", "Search the company change log for releases, campaigns, price moves and outages.", {"query": {"type": "string"}}),
    "run_sql": _fn("run_sql", "Run one read-only DuckDB SELECT. Tables: sessions(session_id, day, department, device, region, channel, views, carted, checkout, purchased, units, revenue, payment_method), orders(session_id, day, device, region, channel, department, payment_method, units, revenue) from the payment ledger, catalog(day, department, list_price, in_stock_rate), change_log(change_id, day, team, title, body).", {"query": {"type": "string"}}),
    "submit_diagnosis": SUBMIT,
}
__all__ = ["Toolbox", "SCHEMAS", "HANDLERS", "CAUSE_DIMENSION", "ALL_SEGMENTS"]
