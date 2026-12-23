"""Tests use a small made-up warehouse, so they run in seconds without any download."""
import duckdb
import pytest

from droptrace.data import incidents as inc


@pytest.fixture(scope="session")
def warehouse(tmp_path_factory):
    path = tmp_path_factory.mktemp("wh") / "w.duckdb"
    con = duckdb.connect(str(path))
    con.execute("SELECT setseed(0.42)").fetchall()
    con.execute("""
        CREATE TABLE sessions AS
        WITH r AS (SELECT i, hash(i) AS session_id, DATE '2020-01-01' + CAST(i % 35 AS INT) AS day,
                          (hash(i, 'a') % 1000)/1000.0 a, (hash(i, 'b') % 1000)/1000.0 b, (hash(i, 'c') % 1000)/1000.0 c,
                          (hash(i, 'd') % 1000)/1000.0 d, (hash(i, 'e') % 1000)/1000.0 e, (hash(i, 'f') % 1000)/1000.0 f
                   FROM range(420000) t(i)),
        s AS (SELECT *, f < 0.30 AS carted, f < 0.15 AS checkout, f < 0.10 AS purchased FROM r)
        SELECT session_id, day,
               ['nails','skincare','hair','makeup','tools'][1 + CAST(floor(a*5) AS INT)] AS department,
               ['ios_app','android_app','desktop','mobile_web'][1 + CAST(floor(b*4) AS INT)] AS device,
               ['west','south','northeast','midwest'][1 + CAST(floor(c*4) AS INT)] AS region,
               ['organic','paid_search','email','direct','paid_social'][1 + CAST(floor(d*5) AS INT)] AS channel,
               3 AS views, carted, checkout, purchased, CASE WHEN purchased THEN 2 ELSE 0 END AS units,
               CASE WHEN purchased THEN 40.0 ELSE 0.0 END::DOUBLE AS revenue,
               CASE WHEN checkout THEN ['card','digital_wallet','paypal','pay_later'][1 + CAST(floor(e*4) AS INT)] END AS payment_method
        FROM s""")
    con.execute("""CREATE TABLE catalog AS SELECT DISTINCT day, department, 10.0 + (hash(day, department) % 20) / 100.0::DOUBLE AS list_price FROM sessions""")
    con.close()
    return path


@pytest.fixture
def make(warehouse):
    """Build a scenario by hand: make('checkout_bug', 'android_app')."""
    def _make(cause, segment=None, severity=0.7, changes=None):
        dim = {"regional": "region", "interaction": "device+payment_method"}.get(cause) or inc.CAUSE_DIMENSION.get(cause)
        sc = inc.Scenario("t-1", "test", cause, dim, segment, "2020-02-01", "2020-02-04", severity, None, changes=changes or [
            {"change_id": "CHG-101", "day": "2020-02-01", "team": "App Eng", "title": "Play Console rollout", "body": "New order screen."}])
        return sc, inc.open_incident(sc, warehouse)
    return _make
