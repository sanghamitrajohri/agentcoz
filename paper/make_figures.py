"""Figures for the AgentCoz paper, drawn from the saved runs only. Writes paper/figures/*.svg.

    .venv/bin/python paper/make_figures.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import altair as alt
import pandas as pd
import vl_convert as vlc

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from viz import AMBER, BLUE, GRAY, GREEN, ORANGE, timeline_chart, timeline_rows  # noqa: E402

OUT = Path(__file__).with_name("figures")
RUNS = ROOT / "runs"
FONT = "Inter, Helvetica, Arial, sans-serif"
EXPS = [  # (label, file)
    ("Incident (designed on)", "v2-incident-20261221-145911.json"),
    ("CI triage (unseen, v2)", "v2-ci-20261221-150627.json"),
    ("Refund (held-out, v3)", "v3-refund-20261221-211008.json"),
]


def load(name: str) -> dict:
    return json.loads((RUNS / name).read_text())


def style(chart):
    return (chart.configure(font=FONT).configure_axis(labelFontSize=13, titleFontSize=13, gridColor="#ececec",
                                                     domainColor="#9c9c9c", tickColor="#9c9c9c")
            .configure_legend(labelFontSize=13, titleFontSize=13, orient="bottom", labelLimit=500)
            .configure_view(stroke=None).configure_scale(zero=False).configure_header(labelFontSize=12, titleFontSize=12))


def save(chart, name: str):
    OUT.mkdir(exist_ok=True)
    svg = vlc.vegalite_to_svg(style(chart).to_json())
    head, rest = svg.split(">", 1)   # full white card, so labels stay readable on dark backgrounds
    svg = head + '><rect x="-50" y="-50" width="5000" height="5000" fill="#ffffff"/>' + rest
    (OUT / f"{name}.svg").write_text(svg)
    (OUT / f"{name}.pdf").write_bytes(vlc.svg_to_pdf(svg))
    print("wrote", name)


def steady(trace):
    import profiler
    return profiler.steady_cost_of_trace(trace)


def pair_rows():
    rows = []
    for label, f in EXPS:
        d = load(f)
        pred = d.get("arm_prediction", d["plan"]["predicted"])["wall"]
        for p in d["pairs"]:
            rows.append({"experiment": label, "pair": p["pair"], "outlier": bool(p.get("outlier")),
                         "speedup": p["baseline_s"] / p["tuned_s"],
                         "pred_error": (pred - p["tuned_s"]) / p["tuned_s"] * 100,
                         "billed": (p["tuned_trace"]["cost_usd"] / p["baseline_trace"]["cost_usd"] - 1) * 100,
                         "steady": (steady(p["tuned_trace"]) / steady(p["baseline_trace"]) - 1) * 100})
    return pd.DataFrame(rows)


def fig_timeline(name, file, pair, title_before="Before", title_after="After"):
    d = load(file)
    p = next(q for q in d["pairs"] if q["pair"] == pair)
    rows = timeline_rows(p["baseline_trace"], title_before) + timeline_rows(p["tuned_trace"], title_after)
    x_max = max(p["baseline_s"], p["tuned_s"]) + 1
    save(timeline_chart(rows, x_max=x_max).properties(width=620, height=80), name)


def fig_speedup(df):
    order = [e for e, _ in EXPS]
    df = df.assign(kind=df["outlier"].map({False: "pair", True: "pair with API latency spike (excluded)"}))
    pts = alt.Chart(df).mark_point(size=90, filled=True, opacity=0.9).encode(
        y=alt.Y("experiment:N", sort=order, title=None),
        x=alt.X("speedup:Q", title="speed-up of the tuned agent (baseline time / tuned time)", scale=alt.Scale(domain=[0.7, 2.9])),
        color=alt.Color("experiment:N", sort=order, scale=alt.Scale(domain=order, range=[BLUE, ORANGE, GREEN]), legend=None),
        shape=alt.Shape("kind:N", scale=alt.Scale(domain=["pair", "pair with API latency spike (excluded)"], range=["circle", "triangle-up"]),
                        legend=alt.Legend(title=None)))
    one = alt.Chart(pd.DataFrame({"x": [1.0]})).mark_rule(color=GRAY, strokeDash=[5, 4], size=1.5).encode(x="x:Q")
    save((one + pts).properties(width=560, height=150), "fig_speedup")


def fig_prediction(df):
    order = [e for e, _ in EXPS]
    band = alt.Chart(pd.DataFrame({"a": [-10], "b": [10]})).mark_rect(color="#eef6ff").encode(x="a:Q", x2="b:Q")
    zero = alt.Chart(pd.DataFrame({"x": [0]})).mark_rule(color=GRAY, size=1).encode(x="x:Q")
    pts = alt.Chart(df[~df["outlier"]]).mark_point(size=90, filled=True).encode(
        y=alt.Y("experiment:N", sort=order, title=None),
        x=alt.X("pred_error:Q", title="time prediction error per pair, % (negative = predicted faster than it ran)", scale=alt.Scale(domain=[-25, 25])),
        color=alt.Color("experiment:N", sort=order, scale=alt.Scale(domain=order, range=[BLUE, ORANGE, GREEN]), legend=None))
    save((band + zero + pts).properties(width=560, height=150), "fig_prediction")


def fig_cost(df):
    order = [e for e, _ in EXPS]
    long = df[~df["outlier"]].melt(id_vars=["experiment", "pair"], value_vars=["billed", "steady"], var_name="measure", value_name="pct")
    long["measure"] = long["measure"].map({"billed": "as billed (depends on cache state)", "steady": "steady state (warm cache)"})
    dom = ["as billed (depends on cache state)", "steady state (warm cache)"]
    budget = alt.Chart(pd.DataFrame({"x": [10]})).mark_rule(color=AMBER, strokeDash=[5, 4], size=1.5).encode(x="x:Q")
    pts = alt.Chart(long).mark_point(size=80, filled=True, opacity=0.85).encode(
        y=alt.Y("experiment:N", sort=order, title=None), yOffset=alt.YOffset("measure:N", sort=dom),
        x=alt.X("pct:Q", title="extra cost of the tuned agent per pair, %"),
        color=alt.Color("measure:N", scale=alt.Scale(domain=dom, range=[GRAY, BLUE]), legend=alt.Legend(title=None)))
    save((budget + pts).properties(width=560, height=170), "fig_cost")


def fig_breakdown():
    d = load("v3-refund-20261221-211008.json")
    bd = pd.DataFrame(d["analysis"]["breakdown"])
    bd = bd.melt(id_vars=["component"], value_vars=["spent_s", "critical_s"], var_name="measure", value_name="seconds")
    bd["measure"] = bd["measure"].map({"spent_s": "time spent", "critical_s": "on the critical path"})
    dom = ["time spent", "on the critical path"]
    save(alt.Chart(bd).mark_bar(cornerRadiusEnd=3, height=9).encode(
        y=alt.Y("component:N", title=None, sort="-x"), x=alt.X("seconds:Q", title="seconds per run (median of profiles)"),
        yOffset=alt.YOffset("measure:N", sort=dom),
        color=alt.Color("measure:N", scale=alt.Scale(domain=dom, range=[GRAY, BLUE]), legend=alt.Legend(title=None)))
         .properties(width=520, height=alt.Step(22)), "fig_breakdown")


def fig_behaviour():
    """First live tune: tool calls per tool, all-direct baseline vs every tool called from code."""
    import collections
    d = load("tune-incident-20261221-141415.json")
    rows = []
    for key, label in (("baseline", "baseline (direct calls)"), ("tuned", "every tool called from code")):
        c = collections.Counter(sp["name"] for sp in d[key]["spans"] if sp.get("kind") != "model" and sp.get("name"))
        rows += [{"tool": t, "run": label, "calls": n} for t, n in c.items()]
    df = pd.DataFrame(rows)
    dom = ["baseline (direct calls)", "every tool called from code"]
    order = df.groupby("tool")["calls"].sum().sort_values(ascending=False).index.tolist()
    save(alt.Chart(df).mark_bar(cornerRadiusEnd=3, height=9).encode(
        y=alt.Y("tool:N", title=None, sort=order), x=alt.X("calls:Q", title="tool calls in one run", axis=alt.Axis(tickMinStep=1)),
        yOffset=alt.YOffset("run:N", sort=dom),
        color=alt.Color("run:N", scale=alt.Scale(domain=dom, range=[GRAY, BLUE]), legend=alt.Legend(title=None)))
         .properties(width=460, height=alt.Step(22)), "fig_behaviour")


if __name__ == "__main__":
    fig_behaviour()
    df = pair_rows()
    fig_timeline("fig_timeline_refund", "v3-refund-20261221-211008.json", 1)
    fig_timeline("fig_timeline_ci", "v2-ci-20261221-150627.json", 1)
    fig_speedup(df)
    fig_prediction(df)
    fig_cost(df)
    fig_breakdown()
    print(df.groupby("experiment")[["speedup", "pred_error", "billed", "steady"]].agg(["mean", "min", "max"]).round(2).to_string())
