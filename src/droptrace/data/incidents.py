"""Create business incidents with a known answer.

Each scenario takes a real 35-day slice of the store and changes specific rows, for example
"70% of Android purchases fail from January 12". Because I make the change, I know the exact
cause, the affected segment, the start date and the money lost. That is the answer key.
"""
import json
import random
from dataclasses import asdict, dataclass, field, replace
from datetime import date, timedelta

import duckdb

from droptrace.config import settings
from droptrace.data.changelog import NEUTRAL, NOTES

DIMENSIONS = {
    "device": ["ios_app", "android_app", "desktop", "mobile_web"],
    "payment_method": ["card", "digital_wallet", "paypal", "pay_later"],
    "channel": ["organic", "paid_search", "email", "direct", "paid_social"],
    "department": ["nails", "skincare", "hair", "makeup", "tools"],
    "region": ["west", "south", "northeast", "midwest"],
}
CAUSE_DIMENSION = {
    "checkout_bug": "device", "payment_outage": "payment_method", "traffic_loss": "channel",
    "stockout": "department", "price_change": "department", "tracking_loss": "device",
    "mix_shift": "channel",
}
CAUSES = [*CAUSE_DIMENSION, "no_incident"]
# Failure types that no rule was written for. Used only in the "novel" split.
NOVEL = {"regional": ["west", "south", "northeast", "midwest"],
         "interaction": ["android_app+card", "ios_app+card", "desktop+card", "ios_app+digital_wallet"]}
WINDOW_DAYS = 35


@dataclass
class Scenario:
    scenario_id: str
    split: str
    cause: str
    dimension: str | None
    segment: str | None
    onset: str
    alert_day: str
    severity: float
    culprit_change_id: str | None
    true_revenue_lost: float = 0.0
    impact_share: float = 0.0
    alert_metric: str = "revenue"
    alert_change_pct: float = 0.0
    bystander: dict | None = None  # a small real oddity that did not cause the drop
    changes: list[dict] = field(default_factory=list)

    @property
    def start(self) -> date:
        return date.fromisoformat(self.alert_day) - timedelta(days=WINDOW_DAYS - 1)


def _entry(note, day) -> dict:
    team, title, body = note
    return {"day": day.isoformat(), "team": team, "title": title, "body": body}


def _note(cause, segment, split, seed=0):
    """Novel incidents reuse test wording; only the test wording exists for them."""
    versions = NOTES[(cause, segment)]
    note = versions.get("dev" if split in ("dev", "outage_dev") else "test", versions["test"])
    return random.Random(seed).choice(note) if isinstance(note, list) else note


def make_changes(rng, split, cause, dimension, segment, onset, alert, documented, bystander=None):
    """Write a noisy change log: the real cause (sometimes missing), tempting decoys, and noise."""
    start = alert - timedelta(days=WINDOW_DAYS - 1)
    entries, culprit = [], None
    if cause != "no_incident" and documented:
        culprit = _entry(_note(cause, segment, split, onset.toordinal()), onset)
        entries.append(culprit)
    if bystander:
        entries.append(_entry(_note(bystander["cause"], bystander["segment"], split), onset))
    # Decoys: right time, wrong thing.
    used = {(cause, segment), (bystander or {}).get("cause") and (bystander["cause"], bystander["segment"])}
    pool = [k for k in NOTES if k not in used and k[1] != segment and k[0] in CAUSE_DIMENSION]
    for key in rng.sample(pool, 3):
        entries.append(_entry(_note(*key, split), onset + timedelta(days=rng.choice([-1, 0, 0]))))
    # Decoy: same segment, wrong kind of change (a nails price note during a nails stockout).
    same = [k for k in NOTES if k[1] == segment and k[0] != cause and k[0] in CAUSE_DIMENSION]
    if same and rng.random() < .5:
        entries.append(_entry(_note(*rng.choice(same), split), onset))
    # Decoy: right thing, wrong time. It shipped weeks ago and nothing happened.
    if cause != "no_incident" and not documented:
        entries.append(_entry(_note(cause, segment, split, onset.toordinal()), onset - timedelta(days=rng.randint(9, 20))))
    for t in rng.sample(NEUTRAL, 9):
        entries.append(_entry(t, start + timedelta(days=rng.randint(0, WINDOW_DAYS - 1))))
    rng.shuffle(entries)
    entries.sort(key=lambda e: e["day"])
    for i, e in enumerate(entries):
        e["change_id"] = f"CHG-{101 + i}"
    return entries, (culprit or {}).get("change_id")


def open_incident(sc: Scenario, warehouse=None) -> duckdb.DuckDBPyConnection:
    """Return an in-memory database that looks like the company's warehouse during the incident."""
    con = duckdb.connect()
    con.execute("SET threads=2; SET memory_limit='2GB'")
    con.execute(f"ATTACH '{warehouse or settings.warehouse}' AS base (READ_ONLY)")
    con.execute(f"""CREATE TEMP TABLE w AS SELECT *, (hash(session_id, '{sc.scenario_id}') % 10000) / 10000.0 AS roll,
                    day >= DATE '{sc.onset}' AS hit
                    FROM base.sessions WHERE day BETWEEN DATE '{sc.start}' AND DATE '{sc.alert_day}'""")
    con.execute(f"""CREATE TABLE catalog AS SELECT day, department, list_price,
                    round(0.95 + (hash(day, department) % 40) / 1000.0, 3) AS in_stock_rate
                    FROM base.catalog WHERE day BETWEEN DATE '{sc.start}' AND DATE '{sc.alert_day}'""")
    s = sc.severity
    if not sc.segment:
        where = "false"
    elif sc.cause == "site_outage":
        where = "hit"
    elif sc.cause == "interaction":
        dev, pay = sc.segment.split("+")
        where = f"hit AND device = '{dev}' AND payment_method = '{pay}'"
    else:
        where = f"hit AND {sc.dimension} = '{sc.segment}'"
    kill = "UPDATE w SET purchased=false, units=0, revenue=0 {extra} WHERE " + where
    if sc.bystander:
        b = sc.bystander
        if b["cause"] == "traffic_loss":
            con.execute(f"DELETE FROM w WHERE hit AND channel='{b['segment']}' AND (hash(session_id, 'by') % 10000) / 10000.0 < {b['size']}")
        else:
            con.execute(f"UPDATE catalog SET list_price = round(list_price * {1 + b['size']}, 2) WHERE day >= DATE '{sc.onset}' AND department='{b['segment']}'")
    ledger_first = sc.cause == "tracking_loss"
    if ledger_first:
        _ledger(con)
    if sc.cause in ("checkout_bug", "payment_outage", "tracking_loss", "regional", "interaction", "site_outage"):
        con.execute(kill.format(extra="") + f" AND roll < {s}")
    elif sc.cause == "traffic_loss":
        con.execute(f"DELETE FROM w WHERE {where} AND roll < {s}")
    elif sc.cause == "stockout":
        con.execute(kill.format(extra=", carted=false, checkout=false, payment_method=NULL") + f" AND roll < {s}")
        con.execute(f"UPDATE catalog SET in_stock_rate = round(in_stock_rate * (1 - {s}), 3) WHERE day >= DATE '{sc.onset}' AND department='{sc.segment}'")
    elif sc.cause == "price_change":
        # Shoppers see a higher price; some do not add to cart. The rest pay more.
        up = 0.15 + 0.25 * s
        con.execute(kill.format(extra=", carted=false, checkout=false, payment_method=NULL") + f" AND roll < {min(.85, 2.2 * up)}")
        con.execute(f"UPDATE w SET revenue = revenue * {1 + up} WHERE {where}")
        con.execute(f"UPDATE catalog SET list_price = round(list_price * {1 + up}, 2) WHERE day >= DATE '{sc.onset}' AND department='{sc.segment}'")
    elif sc.cause == "mix_shift":
        copies = max(1, round(3 * s))
        con.execute(f"""INSERT INTO w SELECT w.* REPLACE (hash(session_id, i) AS session_id, 1 AS views, false AS carted, false AS checkout, false AS purchased,
                        0 AS units, 0 AS revenue, NULL AS payment_method)
                        FROM w, range({copies}) t(i) WHERE {where} AND NOT carted""")
    if not ledger_first:
        _ledger(con)
    con.execute("CREATE TABLE sessions AS SELECT * EXCLUDE (roll, hit) FROM w; DROP TABLE w; DETACH base")
    con.execute("CREATE TABLE change_log (change_id VARCHAR, day DATE, team VARCHAR, title VARCHAR, body VARCHAR)")
    con.executemany("INSERT INTO change_log VALUES (?,?,?,?,?)",
                    [[c["change_id"], c["day"], c["team"], c["title"], c["body"]] for c in sc.changes])
    # Second lock behind the SQL guard: this connection can no longer touch files or the network.
    con.execute("SET enable_external_access=false; SET lock_configuration=true")
    return con


def _ledger(con) -> None:
    """Orders as the payment system saw them. Analytics can lose events; the ledger does not."""
    con.execute("""CREATE TABLE orders AS SELECT session_id, day, device, region, channel, department, payment_method, units, revenue
                   FROM w WHERE purchased""")


def _daily(con, table="sessions"):
    n = "count(*)" if table == "sessions" else "0"
    o = "sum(purchased::INT)" if table == "sessions" else "count(*)"
    return con.sql(f"SELECT day, {n} s, {o} o, sum(revenue) r FROM {table} GROUP BY 1 ORDER BY 1").df()


def generate(split: str, n: int, seed: int) -> list[Scenario]:
    rng = random.Random(seed)
    first = date(2019, 11, 5)
    days = [first + timedelta(days=i) for i in range((date(2020, 2, 28) - first).days)]
    out, i = [], 0
    while len(out) < n:
        kinds = list(NOVEL) if split.startswith("novel") else ["site_outage"] if split.startswith("outage") else CAUSES
        cause = kinds[len(out) % len(kinds)]
        alert = rng.choice(days)
        onset = alert - timedelta(days=rng.randint(2, 5))
        dim = {"regional": "region", "interaction": "device+payment_method"}.get(cause) or CAUSE_DIMENSION.get(cause)
        seg = rng.choice(NOVEL[cause] if cause in NOVEL else DIMENSIONS[dim]) if dim else None
        if cause == "site_outage":
            seg = "all"
        if cause == "mix_shift":
            seg = rng.choice(["paid_social", "organic"])
        severity = round(rng.uniform(.5, .95) if split.startswith("novel") else rng.uniform(.15, .9), 2)
        bystander = None
        if rng.random() < .5:
            # Either ad traffic that hardly sells, or a shelf price in the smallest department.
            options = [("traffic_loss", "paid_social", .30), ("price_change", "tools", .18)]
            options = [o for o in options if o[0] != cause and o[1] != seg]
            if cause != "mix_shift" and options:
                c, bs, size = rng.choice(options)
                bystander = {"cause": c, "segment": bs, "size": size}
        i += 1
        sid = f"{split}-{len(out) + 1:03d}"
        changes, culprit = make_changes(rng, split, cause, dim, seg, onset, alert, rng.random() < .75, bystander)
        sc = Scenario(sid, split, cause, dim, seg, onset.isoformat(), alert.isoformat(), severity, culprit, bystander=bystander, changes=changes)
        con = open_incident(sc)
        # The same world without the main incident. The difference is the true loss.
        clean = open_incident(replace(sc, cause="no_incident", segment=None))
        true_rev = clean.execute("SELECT sum(revenue) FROM orders WHERE day >= ?", [onset]).fetchall()[0][0]
        clean.close()
        led = con.execute("SELECT sum(revenue) FROM orders WHERE day >= ?", [onset]).fetchall()[0][0]
        df = _daily(con)
        con.close()
        df["day"] = df["day"].astype("datetime64[ns]").dt.date
        cur = df[df.day >= onset]
        ref = df[(df.day < onset)].assign(wd=lambda d: [x.weekday() for x in d.day]).groupby("wd")[["s", "o", "r"]].mean()
        exp = ref.loc[[d.weekday() for d in cur.day]].sum()
        rev_chg = cur.r.sum() / exp.r - 1
        cvr_chg = (cur.o.sum() / cur.s.sum()) / (exp.o / exp.s) - 1
        sc.true_revenue_lost = round(true_rev - led, 2)
        injected = 1 - cur.r.sum() / true_rev if cause != "mix_shift" else -cvr_chg
        sc.impact_share = round(float(injected), 4)
        sc.alert_metric = "conversion rate" if cause == "mix_shift" else "revenue"
        sc.alert_change_pct = round(100 * float(cvr_chg if cause == "mix_shift" else rev_chg), 1)
        # An alert only fires on a visible drop, and the injected cause must matter.
        if sc.alert_change_pct > -6 or (cause != "no_incident" and injected < .04):
            continue
        out.append(sc)
    return out


def save(scenarios: list[Scenario], split: str) -> None:
    settings.incident_dir.mkdir(parents=True, exist_ok=True)
    (settings.incident_dir / f"{split}.json").write_text(json.dumps([asdict(s) for s in scenarios], indent=1))


def load(split: str) -> list[Scenario]:
    return [Scenario(**d) for d in json.loads((settings.incident_dir / f"{split}.json").read_text())]
