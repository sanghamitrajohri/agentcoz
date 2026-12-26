"""Shared drawing helpers for demo.py and walkthrough.py."""
from __future__ import annotations

import altair as alt
import pandas as pd

# validated categorical palette (fixed order) + gray for "waiting"
BLUE, ORANGE, GREEN, AMBER, GRAY = "#257de0", "#f47230", "#00b894", "#f2a600", "#9c9c9c"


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


def timeline_chart(rows: list[dict], x_max: float | None = None):
    df = pd.DataFrame(rows)
    order = ["thinking", "quick tool", "slow tool, blocking", "slow tool, in the background", "waiting for the slow tool"]
    color = alt.Scale(domain=order, range=[BLUE, ORANGE, AMBER, GREEN, GRAY])
    return (alt.Chart(df).mark_bar(cornerRadius=3, height=16).encode(
        x=alt.X("start:Q", title="seconds since the task started", scale=alt.Scale(domain=[0, x_max]) if x_max else alt.Undefined), x2="end:Q",
        y=alt.Y("lane:N", title=None, sort=["Claude", "Quick tools", "Slow tool"]),
        row=alt.Row("run:N", title=None, sort=["Before", "After"], header=alt.Header(labelFontSize=14, labelAngle=0, labelAlign="left")),
        color=alt.Color("what:N", scale=color, sort=order, legend=alt.Legend(title=None, orient="bottom")),
        tooltip=[alt.Tooltip("label:N", title="step"), alt.Tooltip("what:N", title="kind"),
                 alt.Tooltip("start:Q", title="start (s)"), alt.Tooltip("seconds:Q", title="took (s)")])
            .properties(height=95))




def friendly_mode(m: str) -> str:
    return {"direct": "normal call", "code": "called from code", "async": "run in the background"}.get(m, m)
