"""What each kind of incident should look like in the data.

The verifier uses these checks to challenge a diagnosis. The rules baseline uses the same
checks to pick a cause without any language model, so the comparison is fair.
"""
from dataclasses import dataclass, field

from droptrace.data.incidents import CAUSE_DIMENSION, DIMENSIONS
from droptrace.stats import Analyzer

MIN_Z = 5.0          # chosen on the dev incidents
MIN_Z_PRICE = 3.0    # shelf prices are noisy, and the cart check below backs them up
MIN_EFFECT = 7.0     # percent change against the other segments
MIN_KPI_SHARE = 3.0  # percent of company revenue (or conversion) the cause must explain


@dataclass
class Verdict:
    cause: str
    segment: str | None
    passed: bool
    kpi_share_pct: float = 0.0
    onset: str | None = None
    z: float = 0.0
    facts: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


PRIMARY = {
    "checkout_bug": ("payment_success", "device"), "payment_outage": ("payment_success", "payment_method"),
    "traffic_loss": ("sessions", "channel"), "mix_shift": ("sessions", "channel"),
    "tracking_loss": ("tracked_orders_ratio", "device"),
    "stockout": ("in_stock_rate", "department"), "price_change": ("list_price", "department"),
}


class Evidence:
    """Runs each scan once and remembers it."""

    def __init__(self, analyzer: Analyzer):
        self.a = analyzer
        self._cache: dict = {}
        rev = analyzer.cube[analyzer.cube.day < analyzer.days[-7]]
        self.rev_share = {d: rev.dropna(subset=[d]).groupby(d)["ledger_revenue"].sum().pipe(lambda s: s / s.sum()).to_dict() for d in DIMENSIONS}
        self.visit_share = {d: rev.dropna(subset=[d]).groupby(d)["sessions"].sum().pipe(lambda s: s / s.sum()).to_dict() for d in DIMENSIONS}

    def effect(self, metric: str, dimension: str, segment: str):
        key = (metric, dimension)
        if key not in self._cache:
            rows = self.a.catalog_scan() if metric in ("in_stock_rate", "list_price") else self.a.scan(metric, dimension)
            for r in rows:
                self._cache.setdefault((r.metric, dimension), {})[r.segment] = r
        return self._cache[key][segment]


def check(ev: Evidence, cause: str, segment: str | None) -> Verdict:
    """Test one claim: 'this cause hit this segment'."""
    if cause == "no_incident":
        rivals = [v for v in rank(ev) if v.passed]
        if rivals:
            r = rivals[0]
            return Verdict(cause, None, False, problems=[
                f"{r.segment} shows a segment-specific change that explains about {r.kpi_share_pct:.0f}% of the KPI: {'; '.join(r.facts)}"])
        return Verdict(cause, None, True, facts=["no segment moved differently from the others by a meaningful amount"])
    if cause == "other":
        return check_other(ev, segment)
    dim = CAUSE_DIMENSION[cause]
    if segment not in DIMENSIONS[dim]:
        return Verdict(cause, segment, False, problems=[f"for {cause} the segment must be one of {DIMENSIONS[dim]}"])
    metric, _ = PRIMARY[cause]
    e = ev.effect(metric, dim, segment)
    v = Verdict(cause, segment, True, onset=e.onset, z=e.z)
    fact = f"{metric} for {segment} moved {e.vs_others_pct:+.0f}% against the other segments (z={e.z:.0f}, from {e.onset})"
    up = cause in ("mix_shift", "price_change")
    minimum = {"mix_shift": 20.0, "price_change": 12.0}.get(cause, MIN_EFFECT)
    ok = (e.vs_others_pct >= minimum) if up else (e.vs_others_pct <= -minimum)
    if ok and abs(e.z) >= (MIN_Z_PRICE if cause == "price_change" else MIN_Z):
        v.facts.append(fact)
    else:
        v.passed = False
        v.problems.append(fact + f"; a {cause} needs a clear move {'up' if up else 'down'}")
    size = abs(e.vs_others_pct)
    if cause in ("checkout_bug", "payment_outage"):
        track = min((ev.effect("tracked_orders_ratio", "device", d) for d in DIMENSIONS["device"]), key=lambda x: x.vs_others_pct)
        if cause == "checkout_bug" and track.segment == segment and track.vs_others_pct < -MIN_EFFECT:
            v.passed = False
            v.problems.append(f"the payment ledger still has the orders for {segment}, so sales did not fail; analytics lost them")
    if cause in ("stockout", "price_change"):
        c = ev.effect("cart_rate", "department", segment)
        size = abs(min(c.vs_others_pct, 0))
        if c.vs_others_pct > -MIN_EFFECT:
            v.passed = False
            v.problems.append(f"cart_rate for {segment} only moved {c.vs_others_pct:+.0f}%, so shoppers did not react")
        else:
            v.facts.append(f"cart_rate for {segment} moved {c.vs_others_pct:+.0f}%")
    share = ev.visit_share if cause == "mix_shift" else ev.rev_share
    v.kpi_share_pct = size * share[dim].get(segment, 0)
    if v.kpi_share_pct < MIN_KPI_SHARE:
        v.passed = False
        v.problems.append(f"it would explain only {v.kpi_share_pct:.1f}% of the KPI, too small to cause this alert")
    return v


def check_other(ev: Evidence, segment: str | None) -> Verdict:
    """Test a claim the rulebook has no name for: a region, or a pair such as 'android_app+card'."""
    v = Verdict("other", segment, False)
    parts = [p.strip() for p in (segment or "").split("+")]
    dims = [next((d for d, vals in DIMENSIONS.items() if p in vals), None) for p in parts]
    if None in dims or len(parts) not in (1, 2) or len(set(dims)) != len(dims):
        v.problems.append("name one segment, or two from different dimensions joined with '+', e.g. android_app+card")
        return v
    try:
        rows = ev.a.scan("payment_success", dims[-1], within=parts[0] if len(parts) == 2 else None)
    except ValueError as e:
        v.problems.append(str(e))
        return v
    e = next(r for r in rows if r.segment == parts[-1])
    v.onset, v.z = e.onset, e.z
    v.kpi_share_pct = abs(e.vs_others_pct) * ev.rev_share[dims[0]][parts[0]] * (ev.rev_share[dims[1]][parts[1]] if len(parts) == 2 else 1)
    fact = f"payment_success for {segment} moved {e.vs_others_pct:+.0f}% against its peers (z={e.z:.0f}, from {e.onset})"
    v.passed = bool(e.vs_others_pct <= -MIN_EFFECT and abs(e.z) >= MIN_Z and v.kpi_share_pct >= MIN_KPI_SHARE)
    (v.facts if v.passed else v.problems).append(fact)
    return v


@dataclass
class Surprise:
    segment: str
    text: str
    kpi_share_pct: float


def surprise(ev: Evidence, ranked: list[Verdict]) -> Surprise | None:
    """Say why the rulebook answer should not be trusted, or None when it looks complete."""
    top = next((v for v in ranked if v.passed), None)
    # A region nobody wrote a rule for, if it explains more than the best rule does.
    for r in sorted(ev.a.scan("payment_success", "region"), key=lambda r: r.vs_others_pct):
        share = abs(r.vs_others_pct) * ev.rev_share["region"][r.segment]
        if r.vs_others_pct <= -MIN_EFFECT and abs(r.z) >= MIN_Z and share > max(MIN_KPI_SHARE, top.kpi_share_pct if top else 0):
            return Surprise(r.segment, f"payment_success fell {r.vs_others_pct:.0f}% in region {r.segment}, which no standard cause covers", share)
    if top and top.cause in ("checkout_bug", "payment_outage"):
        # A real device or payment failure hits everyone in the segment about equally.
        inner = "payment_method" if top.cause == "checkout_bug" else "device"
        rows = ev.a.scan("payment_success", inner, within=top.segment)
        worst = min(rows, key=lambda r: r.vs_others_pct)
        size = abs(worst.vs_others_pct) * ev.rev_share[CAUSE_DIMENSION[top.cause]][top.segment] * ev.rev_share[inner][worst.segment]
        if worst.vs_others_pct <= -45 and abs(worst.z) >= MIN_Z and size >= MIN_KPI_SHARE:
            pair = f"{top.segment}+{worst.segment}" if inner == "payment_method" else f"{worst.segment}+{top.segment}"
            return Surprise(pair, f"inside {top.segment}, almost all of the damage is in {worst.segment} ({worst.vs_others_pct:.0f}% against its peers)", size)
    return None


def site_wide(ev: Evidence, ranked: list[Verdict]) -> Verdict | None:
    """A failure for everyone, unless one segment already explains at least half of the drop."""
    found = ev.a.fell_everywhere()
    if found is None:
        return None
    rivals = [next((v for v in ranked if v.passed), None), surprise(ev, ranked)]
    if any(r and r.kpi_share_pct >= abs(found[0]) / 2 for r in rivals):
        return None
    change, z, onset = found
    return Verdict("site_outage", "all", True, kpi_share_pct=abs(change), onset=onset, z=z,
                   facts=[f"payment_success fell {change:.0f}% for the whole shop, in every device, payment method, region and channel (z={z:.0f}, from {onset})"])


def scope_problem(ev: Evidence, cause: str, segment: str | None) -> str | None:
    """Catch an answer that is partly right but too wide, such as 'card is down' when only card on Android is."""
    odd = surprise(ev, rank(ev))
    if odd and cause != "other":
        return f"this does not describe the damage well: {odd.text}. If your own checks agree, the cause is other and the segment is {odd.segment}"
    return None


def rank(ev: Evidence) -> list[Verdict]:
    """Test every possible claim and sort: passing ones first, then by share of KPI explained."""
    out = [check(ev, c, s) for c, d in CAUSE_DIMENSION.items() for s in DIMENSIONS[d]]
    return sorted(out, key=lambda v: (not v.passed, -v.kpi_share_pct))
