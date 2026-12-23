"""The maths. No language model touches a number in this file.

The main idea is difference-in-differences: compare one segment with all the other segments
over the same days. Holidays and weekends hit everyone, so they cancel out. A broken Android
checkout only hits Android, so it stands out.
"""
from dataclasses import dataclass
from datetime import timedelta

import numpy as np
import pandas as pd

METRICS = {
    # name: (numerator, denominator, plain-English meaning)
    "sessions": ("sessions", None, "visits"),
    "cart_rate": ("carted", "sessions", "share of visits that add to cart"),
    "payment_success": ("orders", "checkout", "share of checkout starts that become orders"),
    "conversion": ("orders", "sessions", "share of visits that become orders"),
    "tracked_orders_ratio": ("orders", "ledger_orders", "analytics orders divided by payment-ledger orders"),
}
DIMS = ["device", "payment_method", "channel", "department", "region"]


@dataclass
class SegmentEffect:
    metric: str
    dimension: str
    segment: str
    before: float
    after: float
    change_pct: float      # raw change in the segment
    vs_others_pct: float   # change after removing what happened to the other segments
    z: float
    onset: str


class Analyzer:
    def __init__(self, con, alert_day: str):
        self.con = con
        self.alert_day = pd.Timestamp(alert_day)
        dims = ", ".join(DIMS)
        cube = con.execute(f"""SELECT day, {dims}, count(*) sessions, sum(carted::INT) carted, sum(checkout::INT) checkout,
                               sum(purchased::INT) orders, sum(revenue) revenue FROM sessions GROUP BY ALL""").df()
        ledger = con.execute(f"SELECT day, {dims}, count(*) ledger_orders, sum(revenue) ledger_revenue FROM orders GROUP BY ALL").df()
        self.cube = pd.concat([cube, ledger], ignore_index=True)
        self.cube["day"] = pd.to_datetime(self.cube["day"])
        self.cube = self.cube.fillna({c: 0 for c in self.cube.columns if c not in ["day", *DIMS]})
        self.catalog = con.execute("SELECT * FROM catalog").df()
        self.catalog["day"] = pd.to_datetime(self.catalog["day"])
        self.days = pd.DatetimeIndex(sorted(self.cube.day.unique()))

    # ---------- company-wide view ----------
    def expected(self, series: pd.Series, onset: pd.Timestamp) -> pd.Series:
        """Same-weekday average of the weeks before the drop."""
        pre = series[series.index < onset]
        by_wd = pre.groupby(pre.index.weekday).mean()
        return pd.Series([by_wd.get(d.weekday(), pre.mean()) for d in series.index], index=series.index)

    def overview(self, onset: str | None = None) -> pd.DataFrame:
        """Break the revenue change into visits x cart x checkout x payment x order value."""
        o = pd.Timestamp(onset) if onset else self.alert_day - timedelta(days=3)
        t = self.cube.groupby("day")[["sessions", "carted", "checkout", "orders", "revenue", "ledger_orders", "ledger_revenue"]].sum()
        exp = pd.DataFrame({c: self.expected(t[c], o) for c in t})
        a, e = t[t.index >= o].sum(), exp[exp.index >= o].sum()
        steps = {"visits": ("sessions", None), "visit_to_cart": ("carted", "sessions"), "cart_to_checkout": ("checkout", "carted"),
                 "checkout_to_order": ("orders", "checkout"), "revenue_per_order": ("revenue", "orders")}
        rows = []
        total = np.log(max(a.revenue, 1) / e.revenue)
        for name, (n, d) in steps.items():
            now, exp_v = (a[n], e[n]) if d is None else (a[n] / max(a[d], 1), e[n] / e[d])
            rows.append((name, exp_v, now, 100 * (now / exp_v - 1), 100 * np.log(max(now, 1e-9) / exp_v) / total if total else 0))
        rows.append(("REVENUE (analytics)", e.revenue, a.revenue, 100 * (a.revenue / e.revenue - 1), 100))
        rows.append(("REVENUE (payment ledger)", e.ledger_revenue, a.ledger_revenue, 100 * (a.ledger_revenue / e.ledger_revenue - 1), np.nan))
        return pd.DataFrame(rows, columns=["step", "expected", "actual", "change_pct", "share_of_drop_pct"])

    # ---------- segment view ----------
    def _did(self, table: pd.DataFrame, seg: str) -> tuple[float, float, pd.Timestamp]:
        """Best break point in the last 7 days: (effect in log points, z, onset).

        The comparison line is the median of the other segments, not their total. With a total,
        a broken segment drags the line down and makes every healthy segment look like it grew.
        """
        logs = np.log(table.clip(lower=1e-6)).T.reindex(self.days).ffill().bfill()
        logs = logs - logs.iloc[:-7].median()
        gap = logs[seg] - logs.drop(columns=seg).median(axis=1)
        best = (0.0, 0.0, self.days[-1])
        for k in range(2, 8):
            pre, post = gap.iloc[:-k], gap.iloc[-k:]
            # Median and MAD keep one odd day from hiding a real change.
            centre = pre.median()
            sd = max(1.4826 * (pre - centre).abs().median(), 0.01)
            eff = post.mean() - centre
            z = eff / (sd * np.sqrt(1 / k + 1 / len(pre)))
            if abs(z) > abs(best[1]):
                best = (float(eff), float(z), post.index[0])
        return best

    def scan(self, metric: str, dimension: str, within: str | None = None) -> list[SegmentEffect]:
        """Compare every segment of a dimension. `within` looks inside one segment, e.g. 'android_app'."""
        if metric not in METRICS:
            raise ValueError(f"metric must be one of {list(METRICS)}")
        if dimension not in DIMS:
            raise ValueError(f"dimension must be one of {DIMS}")
        num, den, _ = METRICS[metric]
        cols = [num] + ([den] if den else [])
        cube = self.cube.dropna(subset=[dimension])
        if within:
            home = next((d for d in DIMS if within in set(self.cube[d].dropna())), None)
            if home is None or home == dimension:
                raise ValueError(f"'{within}' is not a segment of another dimension")
            cube = cube[cube[home] == within]
        g = cube.groupby([dimension, "day"])[cols].sum().unstack("day", fill_value=0)
        # The +1/+2 smoothing stops a quiet day with zero orders from looking like a total outage.
        table = (g[num] + 1) / (g[den] + 2) if den else g[num]
        out = []
        for seg in table.index:
            m = table.loc[seg]
            eff, z, onset = self._did(table, seg)
            before, after = m[m.index < onset].mean(), m[m.index >= onset].mean()
            out.append(SegmentEffect(metric, dimension, seg, float(before), float(after), 100 * (after / before - 1) if before else 0.0,
                                     100 * (np.exp(eff) - 1), z, onset.date().isoformat()))
        return sorted(out, key=lambda e: -abs(e.z))

    def fell_everywhere(self) -> tuple[float, float, str] | None:
        """Find a payment failure that hits every segment: (percent change, z, start), or None.

        Comparing segments with each other cannot see this, because they all fall together. So this
        compares the shop with its own past, and asks that every single segment fell.
        """
        def moves(rate: pd.Series, k: int):
            logs = np.log(rate.reindex(self.days).ffill().bfill())
            pre, post = logs.iloc[:-k], logs.iloc[-k:]
            centre = pre.median()
            sd = max(1.4826 * (pre - centre).abs().median(), 0.02)
            eff = post.mean() - centre
            return eff, eff / (sd * np.sqrt(1 / k + 1 / len(pre))), post.index[0]

        def rate(cube):
            g = cube.groupby("day")[["orders", "checkout"]].sum()
            return (g["orders"] + 1) / (g["checkout"] + 2)

        shop = rate(self.cube)
        eff, z, start = min((moves(shop, k) for k in range(2, 8)), key=lambda m: m[1])
        if z > -5 or eff > np.log(0.80):  # the shop's own New Year dip reaches 18%
            return None
        k = int((self.days >= start).sum())
        for dim in ("device", "payment_method", "region", "channel"):
            for _, part in self.cube.dropna(subset=[dim]).groupby(dim):
                if moves(rate(part), k)[0] > np.log(0.90):
                    return None
        return 100 * (np.exp(eff) - 1), z, start.date().isoformat()

    def revenue_lost_everywhere(self, onset: str) -> float:
        """Money lost in a site-wide failure: checkouts that normally pay, times the normal order value."""
        t = self.cube.groupby("day")[["orders", "checkout", "ledger_revenue"]].sum()
        pre, post = t[t.index < onset], t[t.index >= onset]
        normal = pre.ledger_revenue.sum() / max(pre.checkout.sum(), 1)
        return float(max(0.0, post.checkout.sum() * normal - post.ledger_revenue.sum()))

    def catalog_scan(self) -> list[SegmentEffect]:
        out = []
        for metric in ("in_stock_rate", "list_price"):
            g = self.catalog.pivot(index="day", columns="department", values=metric)
            for seg in g:
                eff, z, onset = self._did(g.T, seg)
                before, after = g[seg][g.index < onset].mean(), g[seg][g.index >= onset].mean()
                out.append(SegmentEffect(metric, "department", seg, float(before), float(after), 100 * (after / before - 1),
                                         100 * (np.exp(eff) - 1), z, onset.date().isoformat()))
        return sorted(out, key=lambda e: -abs(e.z))

    def revenue_lost(self, cause: str, dimension: str | None, segment: str | None, onset: str) -> float:
        """Estimate the money lost, using the other segments as the 'what if nothing broke' line."""
        if cause in ("no_incident", "tracking_loss", "mix_shift") or not segment:
            return 0.0
        o = pd.Timestamp(onset)
        g = self.cube.dropna(subset=[dimension]).groupby([dimension, "day"])["ledger_revenue"].sum().unstack("day", fill_value=0)
        mine, rest = g.loc[segment], g.drop(segment).sum()
        pre = mine.index < o
        share = mine[pre].sum() / rest[pre].sum()
        return float(max(0.0, (rest[~pre] * share).sum() - mine[~pre].sum()))

    def revenue_lost_pair(self, parts: list[str], onset: str) -> float:
        """Same idea for a pair such as android_app + card, compared with everything else."""
        dims = [next(d for d in DIMS if p in set(self.cube[d].dropna())) for p in parts]
        mask = (self.cube[dims[0]] == parts[0]) & (self.cube[dims[1]] == parts[1])
        mine = self.cube[mask].groupby("day")["ledger_revenue"].sum().reindex(self.days, fill_value=0)
        rest = self.cube[~mask].groupby("day")["ledger_revenue"].sum().reindex(self.days, fill_value=0)
        pre = self.days < pd.Timestamp(onset)
        return float(max(0.0, rest[~pre].sum() * mine[pre].sum() / rest[pre].sum() - mine[~pre].sum()))
