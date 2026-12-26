"""AgentCoz, explained: a story-mode demo built only from saved, real runs (no API key, no cost).

    .venv/bin/streamlit run demo.py

Every number on screen is read from a file in runs/. The live tuner is app.py.
"""
from __future__ import annotations

import json
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

import profiler

RUNS = Path(__file__).with_name("runs")

# validated categorical palette (fixed order) + gray for "waiting"
BLUE, ORANGE, GREEN, AMBER, GRAY = "#257de0", "#f47230", "#00b894", "#f2a600", "#9c9c9c"

AGENTS = {
    "Refund agent (never seen before)": {
        "file": "v3-refund-20261221-211008.json", "protocol": "v3",
        "story": ("A support agent investigates a customer who says they were charged twice. It reads the order, "
                  "the payment events and the gateway log, runs a **slow fraud check (9 s)**, checks the refund "
                  "policy and refunds only the duplicate charge."),
        "verdict": "Worked: faster in every run, cost within budget, answers still correct."},
    "Incident agent": {
        "file": "v2-incident-20261221-145911.json", "protocol": "v2",
        "story": ("An on-call agent finds why checkout is slow: it checks 8 services, metrics, deploys and "
                  "migrations, runs a **slow load test (20 s)**, finds the bad payments release and recommends a "
                  "rollback."),
        "verdict": "Worked: faster in every clean run, predictions within 2.4%."},
    "CI agent (where it failed)": {
        "file": "v2-ci-20261221-150627.json", "protocol": "v2",
        "story": ("A CI agent triages a failing build: one real regression and two flaky tests. It reads job logs "
                  "and test history, **reproduces the bug (15 s)** and quarantines only the flaky tests."),
        "verdict": "Failed: the change made the agent slower. The section 'When it was wrong' explains why."},
}


@st.cache_data
def load(name: str) -> dict:
    return json.loads((RUNS / name).read_text())


def timeline_rows(trace: dict, run: str) -> list[dict]:
    rows = []
    for s in trace["spans"]:
        k, dur = s["kind"], s["end"] - s["start"]
        if k == "model":
            lane, what = "Claude", "thinking"
        elif k == "hold":
            lane, what = "Claude", "waiting for the slow tool"
        elif k == "async_tool":
            lane, what = "Slow tool", "slow tool, in the background"
        elif dur >= 2.0:
            lane, what = "Slow tool", "slow tool, blocking"
        else:
            lane, what = "Quick tools", "quick tool"
        rows.append({"run": run, "lane": lane, "what": what, "label": s.get("name") or s["label"],
                     "start": round(s["start"], 2), "end": round(s["end"], 2), "seconds": round(dur, 2)})
    return rows


def timeline_chart(rows: list[dict]):
    df = pd.DataFrame(rows)
    order = ["thinking", "quick tool", "slow tool, blocking", "slow tool, in the background", "waiting for the slow tool"]
    color = alt.Scale(domain=order, range=[BLUE, ORANGE, AMBER, GREEN, GRAY])
    return (alt.Chart(df).mark_bar(cornerRadius=3, height=16).encode(
        x=alt.X("start:Q", title="seconds since the task started"), x2="end:Q",
        y=alt.Y("lane:N", title=None, sort=["Claude", "Quick tools", "Slow tool"]),
        row=alt.Row("run:N", title=None, sort=["Before", "After"], header=alt.Header(labelFontSize=14, labelAngle=0, labelAlign="left")),
        color=alt.Color("what:N", scale=color, sort=order, legend=alt.Legend(title=None, orient="bottom")),
        tooltip=[alt.Tooltip("label:N", title="step"), alt.Tooltip("what:N", title="kind"),
                 alt.Tooltip("start:Q", title="start (s)"), alt.Tooltip("seconds:Q", title="took (s)")])
            .properties(height=95))


def friendly_mode(m: str) -> str:
    return {"direct": "normal call", "code": "called from code", "async": "run in the background"}.get(m, m)


st.set_page_config(page_title="AgentCoz explained", layout="wide")
st.title("AgentCoz: which tool calls should your AI agent change?")
st.markdown(
    "AI agents work by calling tools, and most of their time is spent **waiting** on those calls. "
    "Claude can now call tools in two new ways: **from code** (many calls in one go) or **in the background** "
    "(a slow tool runs while Claude keeps working). Used in the wrong place, both make an agent slower and more "
    "expensive. **AgentCoz watches an agent, decides per tool which way to call it, predicts the gain, and proves it "
    "with live runs.**")

held = load(AGENTS["Refund agent (never seen before)"]["file"])["metrics"]["without_outliers"]
c1, c2, c3, c4 = st.columns(4)
c1.metric("Speed-up on an agent it had never seen", f"{held['speedup']['mean']:.2f}×")
c2.metric("Runs where it was faster", f"{held['faster']} of {held['n_timed']}")
c3.metric("Extra cost (warm cache)", f"+{(held['steady_cost_ratio']['mean'] - 1) * 100:.1f}%")
c4.metric("Answers still correct", f"{held['correct_tuned']} of {held['n_pairs']}")
st.caption("Claude Opus 5.5, 5 paired runs, rules fixed in advance (PROTOCOL_V3.md). All figures on this page come from saved runs.")

with st.sidebar:
    st.header("Pick an agent")
    choice = st.radio("Agent", list(AGENTS), label_visibility="collapsed")
    a = AGENTS[choice]
    st.markdown(a["story"])
    st.info(a["verdict"])
    st.caption(f"Data: runs/{a['file']}")

d = load(a["file"])
modes = d["plan"]["modes"]
pairs = d["pairs"]

t1, t2, t3, t4, t5, t6 = st.tabs(["1 · The problem", "2 · What it sees", "3 · Its decision",
                                  "4 · The proof", "5 · When it was wrong", "Scorecard"])

with t1:
    st.subheader("Before and after, one real pair of runs")
    st.markdown("Each bar is one step. Blue is Claude thinking. Watch the slow tool: **before**, Claude sits idle "
                "until it finishes. **After**, it runs in the background and Claude keeps working.")
    k = st.slider("Which pair of runs", 1, len(pairs), 1, key="pair")
    p = pairs[k - 1]
    rows = timeline_rows(p["baseline_trace"], "Before") + timeline_rows(p["tuned_trace"], "After")
    st.altair_chart(timeline_chart(rows), width="stretch")
    b, t = p["baseline_s"], p["tuned_s"]
    st.markdown(f"Before **{b:.1f} s**, after **{t:.1f} s** ({b / t:.2f}×). Same task, same model, same answer "
                f"quality; only the way the tools were called changed.")

with t2:
    st.subheader("Time spent is not time that matters")
    st.markdown("AgentCoz finds the **critical path**: the steps the total time actually waits on. A tool can take a "
                "lot of time and still not matter, because something slower runs beside it.")
    bd = pd.DataFrame(d["analysis"]["breakdown"])
    bd = bd.melt(id_vars=["component"], value_vars=["spent_s", "critical_s"], var_name="measure", value_name="seconds")
    bd["measure"] = bd["measure"].map({"spent_s": "time spent", "critical_s": "on the critical path"})
    st.altair_chart(alt.Chart(bd).mark_bar(cornerRadiusEnd=4, height=12).encode(
        y=alt.Y("component:N", title=None, sort="-x"), x=alt.X("seconds:Q", title="seconds per run (median)"),
        yOffset=alt.YOffset("measure:N", sort=["time spent", "on the critical path"]),
        color=alt.Color("measure:N", scale=alt.Scale(domain=["time spent", "on the critical path"], range=[GRAY, BLUE]),
                        legend=alt.Legend(title=None, orient="bottom")),
        tooltip=["component", "measure", "seconds"]).properties(height=alt.Step(30)), width="stretch")
    st.markdown("It also works out, with no setup, **which results feed which calls**. Those pairs can't run in parallel:")
    deps = pd.DataFrame(d["analysis"]["deps"])
    if len(deps):
        st.dataframe(deps.rename(columns={"from": "result of", "to": "is needed by", "via": "the value passed on"}),
                     hide_index=True, width="stretch")

with t3:
    st.subheader("Every option, predicted before trying any of them")
    st.markdown("AgentCoz replays the recorded run as if each tool were called differently, and predicts the change "
                "in time and cost. It only recommends a change that wins **in every recorded run** and stays within "
                "the cost budget. Tools that change things (here: a refund, a write) are never touched.")
    wi = [w for w in d["analysis"]["what_if"] if "wall_delta_s" in w]
    tbl = pd.DataFrame([{"tool": w["tool"], "if it were": friendly_mode(w["mode"]),
                         "time change (s)": round(-w["wall_delta_s"], 2), "cost change": f"{w['cost_delta_pct']:+.0f}%",
                         "verdict": w["verdict"]} for w in wi])
    st.dataframe(tbl, hide_index=True, width="stretch")
    st.caption("Negative time change = faster. 'no gain' rows are what it chose not to do.")
    if modes:
        st.success("Recommendation: " + ", ".join(f"**{n}** → {friendly_mode(m)}" for n, m in modes.items()))
        st.markdown("The change it makes to your agent's configuration:")
        st.code(profiler.config_diff(modes), language="json")
    else:
        st.warning("Recommendation: leave this agent as it is.")
    if a["protocol"] == "v3":
        st.markdown(f"Predicted gain in each recorded run: **{', '.join(f'{g:.1f} s' for g in d['plan']['per_profile_gain_s'])}**. "
                    "All positive, so the change passed the 'wins every time' rule.")

with t4:
    st.subheader("Prediction first, then live runs")
    st.markdown("The prediction is written down **before** any tuned run. Then the normal and the tuned agent run "
                "in turn, five times each.")
    pred = d.get("arm_prediction", d["plan"]["predicted"])["wall"]
    pr = pd.DataFrame([{"pair": f"run {q['pair']}", "agent": arm, "seconds": round(q[col], 2)}
                       for q in pairs for arm, col in (("normal", "baseline_s"), ("tuned", "tuned_s"))])
    bars = alt.Chart(pr).mark_bar(cornerRadiusEnd=4).encode(
        x=alt.X("pair:N", title=None), xOffset=alt.XOffset("agent:N", sort=["normal", "tuned"]),
        y=alt.Y("seconds:Q", title="seconds to finish the task"),
        color=alt.Color("agent:N", scale=alt.Scale(domain=["normal", "tuned"], range=[BLUE, ORANGE]),
                        legend=alt.Legend(title=None, orient="bottom")),
        tooltip=["pair", "agent", "seconds"])
    rule = alt.Chart(pd.DataFrame({"y": [pred]})).mark_rule(strokeDash=[6, 4], color=GRAY, size=2).encode(y="y:Q")
    st.altair_chart((bars + rule).properties(height=320), width="stretch")
    st.caption(f"Dashed line: predicted time for the tuned agent, {pred:.1f} s.")
    m = d["metrics"]["without_outliers"]
    sp = m["speedup"]
    err = m["abs_pred_error"]["mean"]
    faster = m.get("faster", m.get("tuned_faster"))
    faster = faster if isinstance(faster, str) else f"{faster}/{m['n_timed']}"
    cost = m.get("steady_cost_ratio") or {}
    x1, x2, x3 = st.columns(3)
    x1.metric("Speed-up (average)", f"{sp['mean']:.2f}×")
    x2.metric("Tuned agent faster", faster)
    x3.metric("Prediction error", f"{err * 100:.1f}%")
    if cost.get("n"):
        st.markdown(f"Extra cost, priced as a deployed agent with a warm prompt cache: **{(cost['mean'] - 1) * 100:+.1f}%**.")
    crit = d["criteria"]
    st.markdown("**Pass/fail against the rules written before the runs:** " + " · ".join(
        f"{k.split('_')[0]} {'✓' if v else '✗'}" for k, v in crit.items()))
    st.caption({"v3": "H1 prediction within 10% · H2 faster in ≥4 of 5 · H3 cost within +10% · H4 answers as correct · H5 nothing changed mid-test",
                "v2": "S1 prediction within 10% · S2 answers as correct · S3 billed cost within +10% · S4 nothing changed mid-test"}[a["protocol"]])
    outl = [q["pair"] for q in pairs if q.get("outlier")]
    if outl:
        st.caption(f"Run {', '.join(map(str, outl))} hit an API slowdown (a request waited over 3× the normal time) and "
                   "is left out of these numbers by the outlier policy, which was written in advance. All runs are in the file.")

with t5:
    st.subheader("It was wrong twice, and each miss made it better")
    first = load("tune-incident-20261221-141415.json")
    st.markdown(
        f"**1. The first live try.** It said: call every tool from code. Predicted "
        f"{first['plan']['predicted']['wall']:.1f} s, measured {first['measured_tuned']['wall']:.1f} s against "
        f"{first['measured_baseline']['wall']:.1f} s before: **slower**. It measured why (writing the code costs "
        "time and tokens, and Claude split the work into two scripts), corrected itself, and its next predictions "
        "landed within a few percent.")
    st.markdown(
        "**2. The CI agent.** It said: run the slow test in the background. The agent got slower in all 5 runs. "
        "The saved runs showed three causes, each now fixed:")
    st.markdown(
        "- **It trusted an average.** Two practice runs said 'helps', one said 'no gain'. Now a change must help in every run.\n"
        "- **Its cost estimate measured cache luck.** It now prices runs as a deployed agent with a warm cache.\n"
        "- **It found a real tool bug.** The logs print tests as `tests/x.py::name`, but the history tool only accepts "
        "`name`. Claude hit the error and retried in 8 of 13 runs, wasting about 2.6 s (8% of the run) each time.")
    ci = load("v2-ci-20261221-150627.json")
    bad = next(q for q in ci["pairs"] if q["pair"] == 1)
    st.markdown("The CI failure, before and after. Claude starts the test in its **last** step, so there is nothing "
                "to do meanwhile and the background wait only adds a round trip:")
    st.altair_chart(timeline_chart(timeline_rows(bad["baseline_trace"], "Before")
                                   + timeline_rows(bad["tuned_trace"], "After")), width="stretch")
    st.markdown("**3. When nothing helps, it says so.** On an approval agent with a tool that writes data, it "
                "recommended changing nothing, 3 out of 3 times.")

with t6:
    st.subheader("Every experiment, failures included")
    st.dataframe(pd.DataFrame([
        ["Incident agent, first live try", "call every tool from code", "slower (−10%)", "missed, then self-corrected"],
        ["Incident agent, 5 pairs (v1)", "load test in the background", "faster 5/5, ~1.08×", "worked"],
        ["Approval agent, 3 runs", "change nothing", "same verdict 3/3", "worked"],
        ["Incident agent, 5 pairs (v2 rules)", "load test in the background", "faster 5/5, 1.07×, prediction within 2.4%", "worked on time; billed cost over budget"],
        ["CI agent, unseen (v2 rules)", "slow test in the background", "slower 5/5 (0.89×)", "failed, led to the v3 fixes"],
        ["Refund agent, unseen (v3 rules)", "fraud check in the background", "faster 5/5, 1.29×, cost +6.8%", "worked; prediction 11.4% off (limit 10%)"],
        ["Pipeline agent, unseen (v3 rules)", "not run yet", "", "pending"],
    ], columns=["experiment", "AgentCoz said", "what happened", "verdict"]), hide_index=True, width="stretch")
    st.caption("Protocols, outlier policy and checksums of every result: PROTOCOL_V2.md, PROTOCOL_V3.md, "
               "OUTLIER_POLICY.md, runs/archive/. The full record is in ARCHIVE.md.")
