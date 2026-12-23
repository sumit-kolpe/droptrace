import pytest

from droptrace.data.incidents import CAUSE_DIMENSION, DIMENSIONS
from droptrace.signatures import Evidence, check, rank, site_wide, surprise
from droptrace.stats import Analyzer


def evidence(con):
    return Evidence(Analyzer(con, "2020-02-04"))


@pytest.mark.parametrize("cause", [c for c in CAUSE_DIMENSION if c != "mix_shift"])
def test_every_known_cause_is_found(make, cause):
    segment = DIMENSIONS[CAUSE_DIMENSION[cause]][1]
    _, con = make(cause, segment)
    top = rank(evidence(con))[0]
    assert top.passed and (top.cause, top.segment) == (cause, segment)


def test_mix_shift_is_found(make):
    _, con = make("mix_shift", "paid_social")
    assert (rank(evidence(con))[0].cause, rank(evidence(con))[0].segment) == ("mix_shift", "paid_social")


def test_quiet_days_raise_nothing(make):
    _, con = make("no_incident")
    ev = evidence(con)
    assert not any(v.passed for v in rank(ev))
    assert check(ev, "no_incident", None).passed


def test_healthy_segments_do_not_look_better(make):
    """Regression: a broken segment used to drag the comparison line down and lift all the others."""
    _, con = make("payment_outage", "card", severity=0.9)
    rows = Analyzer(con, "2020-02-04").scan("payment_success", "payment_method")
    assert all(abs(r.vs_others_pct) < 15 for r in rows if r.segment != "card")


def test_revenue_estimate_is_close(make):
    broken, con = make("checkout_bug", "android_app")
    _, clean = make("no_incident")
    q = "SELECT sum(revenue) FROM orders WHERE day >= '2020-02-01'"
    truth = clean.execute(q).fetchall()[0][0] - con.execute(q).fetchall()[0][0]
    est = Analyzer(con, "2020-02-04").revenue_lost("checkout_bug", "device", "android_app", broken.onset)
    assert abs(est - truth) / truth < 0.15


@pytest.mark.parametrize("cause,segment", [("regional", "south"), ("interaction", "android_app+card")])
def test_unknown_failures_are_flagged_and_checkable(make, cause, segment):
    _, con = make(cause, segment, severity=0.9)
    ev = evidence(con)
    assert surprise(ev, rank(ev))
    assert check(ev, "other", segment).passed


def test_site_wide_failure_is_found(make):
    broken, con = make("site_outage", "all", severity=0.6)
    _, clean = make("no_incident")
    ev = evidence(con)
    v = site_wide(ev, rank(ev))
    assert v and v.segment == "all"
    q = "SELECT sum(revenue) FROM orders WHERE day >= '2020-02-01'"
    truth = clean.execute(q).fetchall()[0][0] - con.execute(q).fetchall()[0][0]
    assert abs(ev.a.revenue_lost_everywhere(broken.onset) - truth) / truth < 0.15


@pytest.mark.parametrize("cause,segment", [("no_incident", None), ("checkout_bug", "ios_app"), ("payment_outage", "card"), ("regional", "south")])
def test_site_wide_check_stays_quiet_otherwise(make, cause, segment):
    _, con = make(cause, segment, severity=0.9)
    ev = evidence(con)
    assert site_wide(ev, rank(ev)) is None
