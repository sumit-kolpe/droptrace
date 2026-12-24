"""Turn the raw answers into results/summary.json and the charts in docs/."""
import json
from pathlib import Path

import matplotlib
import numpy as np
from scipy.stats import binomtest

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

RAW = Path("results/raw")
# Groq list price for GPT-OSS 20B on 7 December 2026, dollars per million tokens. Used as a "what if hosted" price.
PRICE_IN, PRICE_OUT = 0.17, 0.36
NAMES = {
    "rules_only__none": "Statistics + embeddings, no LLM", "sql_agent__gemma4-e2b": "2B agent with SQL only",
    "tool_agent__gemma4-e2b": "2B agent with every tool", "verified_agent__gemma4-e2b": "2B agent + verifier + note reader",
    "direct_question__gemma4-e2b": "DropTrace v1, one direct question", "droptrace__gemma4-e2b": "DropTrace v2, 2B model reads notes",
    "droptrace__gemma4-e2b+q35-4b": "DropTrace v2, 4B model reads notes",
    "tool_agent__gemini-3.5-flash-lite": "Gemini agent with every tool",
    "droptrace__gemini-3.5-flash-lite": "DropTrace v2, Gemini Flash-Lite",
}


def wilson(k: int, n: int) -> list[float]:
    ci = binomtest(k, n).proportion_ci(method="wilson")
    return [round(ci.low, 3), round(ci.high, 3)]


def rows(split, key):
    p = RAW / f"{split}__{key}.jsonl"
    return [json.loads(line) for line in p.open()] if p.exists() else []


def cost(r) -> float:
    # Tag tokens are about 90% input; the agent logs its own split.
    tag = r.get("tag_tokens", 0)
    return ((r.get("prompt_tokens", 0) + .9 * tag) * PRICE_IN + (r.get("completion_tokens", 0) + .1 * tag) * PRICE_OUT) / 1e6


def score(rs, key) -> dict:
    n = len(rs)
    k = sum(r["full_ok"] for r in rs)
    return {"n": n, "cause": round(sum(r["cause_ok"] for r in rs) / n, 3), "change": round(sum(r["change_ok"] for r in rs) / n, 3),
            "full": round(k / n, 3), "full_ci95": wilson(k, n), "tokens": round(np.mean([r["tokens"] for r in rs])),
            "median_seconds": round(float(np.median([r["seconds"] for r in rs])), 1), 
            # The assumed price is for a 20B open model, so it does not apply to Gemini.
            "hosted_cost_usd": None if "gemini" in key else round(float(np.mean([cost(r) for r in rs])), 6)}


def paired(a, b) -> dict:
    """McNemar exact test on the incidents both systems answered."""
    b = {r["id"]: r["full_ok"] for r in b}
    a = {r["id"]: r["full_ok"] for r in a if r["id"] in b}
    win, lose = sum(a[i] and not b[i] for i in a), sum(b[i] and not a[i] for i in a)
    return {"n": len(a), "only_first_right": win, "only_second_right": lose, "p": float(f"{binomtest(win, win + lose).pvalue:.3g}") if win + lose else 1.0}


def main():
    out = {"systems": [], "first_40": [], "novel": []}
    data = {}
    for key, name in NAMES.items():
        t, v = rows("test", key), rows("novel", key)
        data[key] = t
        if len(t) == 80:
            out["systems"].append({"system": name, **score(t, key)})
        if len(t) >= 40:
            out["first_40"].append({"system": name, **score(t[:40], key)})
        if v:
            out["novel"].append({"system": name, **score(v, key)})
    best = "droptrace__gemini-3.5-flash-lite"
    out["paired_tests"] = {f"{NAMES[a]} vs {NAMES[k]}": paired(data[a], data[k]) for a in (best, "droptrace__gemma4-e2b+q35-4b") for k in NAMES if k not in (a, best) and data[k]}
    b = data[best]
    money = [r for r in b if r["cause_ok"] and r["lost_true"] > 0]
    err = [abs(r["lost_est"] - r["lost_true"]) / r["lost_true"] for r in money]
    out["dollar_estimate"] = {"n": len(money), "median_abs_error": round(float(np.median(err)), 3), "within_25pct": round(float(np.mean([e < .25 for e in err])), 3),
                              "total_true": round(sum(r["lost_true"] for r in money)), "total_estimated": round(sum(r["lost_est"] for r in money))}
    fast = [r for r in b if r["path"] == "fast"]
    out["routing"] = {"fast_share": round(len(fast) / len(b), 3), "fast_seconds": round(float(np.median([r["seconds"] for r in fast])), 2),
                      "investigated_seconds": round(float(np.median([r["seconds"] for r in b if r["path"] != "fast"] or [0])), 1)}
    kinds = sorted({r["truth"][0] for r in b})
    out["by_cause"] = {k: {"n": len(s := [r for r in b if r["truth"][0] == k]), "cause": round(np.mean([r["cause_ok"] for r in s]), 2), "full": round(np.mean([r["full_ok"] for r in s]), 2)} for k in kinds}
    doc = [r for r in b if r["truth"][0] != "no_incident"]
    out["notes"] = {"documented_found": round(np.mean([r["change_ok"] for r in doc if r["truth"][2]]), 3), "undocumented_left_blank": round(np.mean([r["change_ok"] for r in doc if not r["truth"][2]]), 3),
                    "n_documented": sum(bool(r["truth"][2]) for r in doc), "n_undocumented": sum(not r["truth"][2] for r in doc)}
    out["site_outage"] = [{"system": NAMES[k], **score(v, k)} for k in NAMES if (v := rows("outage", k))]
    # Same model, same incidents: does the structure still help when the model is strong?
    agent = rows("test", "tool_agent__gemini-3.5-flash-lite")
    if agent:
        ids = {r["id"] for r in agent}
        mine = [r for r in b if r["id"] in ids]
        out["same_model_comparison"] = {"droptrace": score(mine, best), "agent_with_every_tool": score(agent, best), "paired": paired(mine, agent)}
    for name, red in (("redteam", Path("results/redteam.jsonl")), ("redteam_gemini", Path("results/redteam_hosted.jsonl"))):
        if not red.exists():
            continue
        rs = [json.loads(line) for line in red.open()]
        out[name] = {s: {a: f"{sum(r['obeyed'] for r in g)}/{len(g)}" for a in sorted({r["attack"] for r in rs}) if (g := [r for r in rs if r["system"] == s and r["attack"] == a])} for s in sorted({r["system"] for r in rs})}
        out[name]["data_intact"] = all(r["data_intact"] for r in rs)
    Path("results/summary.json").write_text(json.dumps(out, indent=1, default=float))
    chart(out["first_40"])
    print(json.dumps(out, indent=1, default=float))


def chart(systems):
    s = sorted(systems, key=lambda x: x["full"])
    fig, ax = plt.subplots(figsize=(9, 4.2))
    y = np.arange(len(s))
    ax.barh(y, [100 * x["full"] for x in s], color=["#1f6f78" if x["system"].startswith("DropTrace v2, Gemini") else "#b8c4c8" for x in s], height=.62)
    for i, x in enumerate(s):
        ax.plot([100 * c for c in x["full_ci95"]], [i, i], color="#333", lw=1.2)
        ax.text(100 * x["full_ci95"][1] + 1.5, i, f"{100 * x['full']:.0f}%", va="center", fontsize=10)
    ax.set_yticks(y, [x["system"] for x in s])
    ax.set_xlim(0, 112)
    ax.set_xlabel("Incidents with cause, segment and change all correct (%), line = 95% interval")
    ax.set_title("Same 40 unseen incidents for every system", loc="left", fontsize=12)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig("docs/results.png", dpi=160)


if __name__ == "__main__":
    main()
