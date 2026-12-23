"""Streamlit dashboard. Run: streamlit run src/droptrace/dashboard.py"""
import json
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

from droptrace.data.incidents import CAUSE_DIMENSION, load, open_incident
from droptrace.service import Service
from droptrace.signatures import PRIMARY
from droptrace.stats import METRICS, Analyzer

st.set_page_config(page_title="DropTrace", layout="wide")
st.title("DropTrace")
st.caption("Why did the metric drop, what did it cost, and what should we do?")


@st.cache_resource
def service():
    return Service()


@st.cache_data
def daily(split: str, incident: str):
    sc = next(s for s in load(split) if s.scenario_id == incident)
    con = open_incident(sc)
    return con.sql("SELECT day, sum(revenue) AS revenue, 100.0 * avg(purchased::INT) AS conversion FROM sessions GROUP BY 1 ORDER BY 1").df()


@st.cache_data
def segment_series(split: str, incident: str, cause: str):
    sc = next(s for s in load(split) if s.scenario_id == incident)
    a = Analyzer(open_incident(sc), sc.alert_day)
    metric, dim = PRIMARY[cause]
    if metric in METRICS:
        num, den, _ = METRICS[metric]
        g = a.cube.dropna(subset=[dim]).groupby(["day", dim])[[num] + ([den] if den else [])].sum()
        df = (g[num] / g[den].clip(lower=1) if den else g[num]).rename(metric).reset_index()
    else:
        df = a.catalog[["day", "department", metric]]
    return df, metric, dim


investigate, results = st.tabs(["Investigate", "Results"])

with investigate:
    left, right = st.columns([1, 2])
    split = left.selectbox("Incident set", ["test", "novel", "outage", "dev"])
    options = {f"{s.scenario_id}  {s.alert_day}  {s.alert_metric} {s.alert_change_pct:+.0f}%": s for s in load(split)}
    sc = options[left.selectbox("Alert", list(options))]
    df = daily(split, sc.scenario_id)
    y = "conversion" if sc.alert_metric == "conversion rate" else "revenue"
    right.plotly_chart(px.line(df, x="day", y=y, title=f"Daily {y}" + (" (%)" if y == "conversion" else " ($)")), width="stretch")
    if left.button("Investigate", type="primary"):
        with st.spinner("Working on it"):
            st.session_state["run"] = service().start(sc.scenario_id) | {"incident": sc.scenario_id, "split": split}
    run = st.session_state.get("run")
    if run and run["incident"] == sc.scenario_id:
        r = run["report"]
        st.subheader(r["summary"][0].upper() + r["summary"][1:])
        a, b, c = st.columns(3)
        a.metric("Revenue lost so far", f"${r['revenue_lost']:,}")
        b.metric("Per day", f"${r['revenue_lost_per_day']:,}")
        c.metric("Owner", r["owner"])
        st.write("**Evidence:** " + "; ".join(r["evidence"] or ["none"]))
        if r["change"]:
            st.write(f"**Likely change:** {r['change']['change_id']} on {r['change']['day']} by {r['change']['team']}: {r['change']['title']}. {r['change']['body']}")
        else:
            st.write("**Likely change:** nothing in the change log fits.")
        if not r["verified"]:
            st.warning("This answer did not pass the data checks. Treat it as a lead: " + "; ".join(r["open_questions"]))
        if r["cause"] in CAUSE_DIMENSION:
            seg, metric, dim = segment_series(split, sc.scenario_id, r["cause"])
            st.plotly_chart(px.line(seg, x="day", y=metric, color=dim, title=f"{metric} by {dim}"), width="stretch")
        st.write(f"**Proposed action:** {r['proposed_action']}")
        yes, no, _ = st.columns([1, 1, 6])
        for button, value in ((yes.button("Approve"), True), (no.button("Reject"), False)):
            if button:
                try:
                    st.success(service().decide(run["run_id"], value)["status"])
                except ValueError as e:
                    st.info(str(e))
        with st.expander("What the agent did"):
            st.dataframe(pd.DataFrame(run["trace"]).astype(str), width="stretch")

with results:
    path = Path("results/summary.json")
    if path.exists():
        data = pd.DataFrame(json.loads(path.read_text())["systems"])
        st.dataframe(data, width="stretch")
    else:
        st.info("Run the evaluation first.")
