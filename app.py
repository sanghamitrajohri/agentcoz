"""AgentCoz + ToolRace dashboard.

AgentCoz tab: profile an agent once, predict what each tool-mode change does, apply the best plan, verify live.
ToolRace tab: four fixed tool-calling presets race on the same incident.

    streamlit run app.py
"""
from __future__ import annotations

import json
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st
from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))

import lanes  # noqa: E402
import world  # noqa: E402
from race import RUNS, run_race  # noqa: E402
from tune import autotune  # noqa: E402
from workload import WORKLOADS  # noqa: E402

st.set_page_config(page_title="AgentCoz", page_icon="🔬", layout="wide")

KINDS = {  # span kind -> (legend label, color). Validated categorical slots 1-4, in order; hold is neutral.
    "model": ("Model request (prefill + decode)", "#257de0"),
    "tool": ("Tool call, direct JSON", "#f47230"),
    "code_tool": ("Tool call from Claude's code", "#00b894"),
    "async_tool": ("Async tool running in background", "#f2a600"),
    "hold": ("Holding Claude's wait call", "#9c9c9c"),
}

# --- sidebar -------------------------------------------------------------------------------------
creds = lanes.have_credentials()
with st.sidebar:
    st.header("🔬 AgentCoz")
    mode = st.radio("Mode", ["Live (real API)", "Simulated rehearsal"], index=0 if creds else 1,
                    help="Simulated replays a fixed plan with made-up timings: no API calls, no tokens.")
    live = mode.startswith("Live")
    if live and not creds:
        st.error("No credentials. Run `ant auth login` or put ANTHROPIC_API_KEY in .env.")
    st.divider()
    st.caption("ToolRace tab only")
    picked = st.multiselect("Lanes", list(lanes.LANES), default=list(lanes.LANES),
                            format_func=lambda k: lanes.LANES[k]["title"])
    effort = st.select_slider("Effort", ["low", "medium", "high"], value="low", disabled=not live)
    fast = st.toggle("⚡ Fast mode (2× price, faster decode)", value=False, disabled=not live)
    load_s = st.slider("Load-test duration (the slow tool), s", 5, 60, 20)
    st.caption(f"Model `{lanes.MODEL}` · prompt caching on · server-side fallbacks on")
    go = st.button("Start race", type="primary", width="stretch", disabled=(live and not creds) or not picked)

st.markdown("### AgentCoz: which of your agent's tool calls should run as code, async, or stay as they are?")


# --- rendering -----------------------------------------------------------------------------------
def lane_card(col, s: dict, best: dict):
    with col:
        badge = {"waiting": "⚪ waiting", "running": "🟡 working", "done": "✅ done", "error": "❌ error"}[s["status"]]
        if s["status"] == "done":
            badge += " · correct" if s["grade"].get("correct") else " · WRONG answer"
        st.markdown(f"**{s['title']}**  \n{badge}" + ("  \n`SIMULATED`" if s["simulated"] else ""))
        st.metric("Wall clock", f"{s['elapsed_s']:.1f} s",
                  delta=("fastest" if best.get("time") == s["lane"] else None), delta_color="off")
        u = s["usage"]
        tin = u["input"] + u["cache_read"] + u["cache_write"]
        a, b = st.columns(2)
        a.metric("Model requests", s["requests"])
        b.metric("Tool calls", s["tool_calls"])
        if not s["simulated"]:
            a.metric("Input tokens", f"{tin:,}")
            b.metric("Cost", f"${s['cost_usd']:.4f}",
                     delta=("cheapest" if best.get("cost") == s["lane"] else None), delta_color="off")
            if u["cache_read"]:
                st.caption(f"cache hits: {u['cache_read']:,} tokens")
        st.code("\n".join(s["log"][-7:]) or "…", language=None)


def timeline(snaps: list[dict]):
    rows = []
    for s in snaps:
        for sp in s["spans"]:
            rows.append({"lane": s["title"], "kind": KINDS[sp["kind"]][0], "label": sp["label"],
                         "start": round(sp["start"], 2), "end": round(max(sp["end"], sp["start"] + 0.05), 2),
                         "seconds": round(sp["end"] - sp["start"], 2)})
    if not rows:
        return None, pd.DataFrame()
    df = pd.DataFrame(rows)
    order = [s["title"] for s in snaps]
    color = alt.Color("kind:N", title=None, scale=alt.Scale(domain=[v[0] for v in KINDS.values()],
                                                             range=[v[1] for v in KINDS.values()]),
                      legend=alt.Legend(orient="top", columns=3))
    # Each lane gets its own band; overlapping spans (parallel calls) are packed into sub-rows.
    df["slot"] = 0
    slots = []
    for lane in order:
        ends: list[float] = []  # end time of the last span in each sub-row
        for i in df.index[df["lane"] == lane].tolist():
            st_, en = df.at[i, "start"], df.at[i, "end"]
            row = next((r for r, e in enumerate(ends) if e <= st_ + 0.01), None)
            if row is None:
                row = len(ends)
                ends.append(en)
            else:
                ends[row] = en
            slots.append((i, row))
    for i, row in slots:
        df.at[i, "slot"] = row
    df["slot"] = df["slot"].astype(int)
    chart = (alt.Chart(df).mark_bar(cornerRadius=3)
             .encode(x=alt.X("start:Q", title="seconds since start"), x2="end:Q",
                     y=alt.Y("lane:N", sort=order, title=None, axis=alt.Axis(labelLimit=220)),
                     yOffset=alt.YOffset("slot:O"),
                     color=color,
                     tooltip=["lane", "kind", "label", alt.Tooltip("seconds:Q", title="duration s"),
                              alt.Tooltip("start:Q", title="start s")])
             .properties(height=90 * len(order)))
    return chart, df


def winners(snaps):
    done = [s for s in snaps if s["status"] == "done" and s["grade"].get("correct")]
    best = {}
    if done:
        best["time"] = min(done, key=lambda s: s["elapsed_s"])["lane"]
        if not done[0]["simulated"]:
            best["cost"] = min(done, key=lambda s: s["cost_usd"])["lane"]
    return best


def render(snaps, cards, chart_slot, table_slot=None, final=False):
    best = winners(snaps) if final else {}
    for col, s in zip(cards, snaps):
        col.empty()
        lane_card(col.container(), s, best)
    chart, df = timeline(snaps)
    if chart is not None:
        chart_slot.altair_chart(chart, width="stretch")
    if final and table_slot is not None and not df.empty:
        with table_slot.container():
            summary = pd.DataFrame([{
                "lane": s["title"], "correct": s["grade"].get("correct"), "wall s": round(s["elapsed_s"], 1),
                "requests": s["requests"], "tool calls": s["tool_calls"],
                "model time s": round(sum(sp["end"] - sp["start"] for sp in s["spans"] if sp["kind"] == "model"), 1),
                "input tokens": None if s["simulated"] else s["usage"]["input"] + s["usage"]["cache_read"] + s["usage"]["cache_write"],
                "output tokens": None if s["simulated"] else s["usage"]["output"],
                "cost $": None if s["simulated"] else round(s["cost_usd"], 4),
            } for s in snaps])
            st.dataframe(summary, hide_index=True, width="stretch")
            for s in snaps:
                with st.expander(f"Answer: {s['title']}"):
                    st.write(s["answer"] or s["error"])
            with st.expander("Timeline as a table"):
                st.dataframe(df.drop(columns=["slot"]), hide_index=True, width="stretch")


SLOTS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]  # validated order


def render_tune(r: dict, slots: dict | None = None):
    """Draw an AgentCoz report. `slots` lets the live run fill placeholders stage by stage."""
    sim = not r.get("live", True)
    if sim:
        st.warning("SIMULATED: model timings and tokens come from the offline simulator. Do not quote these numbers.")
    an, pl = r["analysis"], r["plan"]

    st.markdown("#### 1 · Time spent vs time that matters")
    bd = pd.DataFrame(an["breakdown"])
    long = bd.melt(id_vars="component", value_vars=["spent_s", "critical_s"], var_name="measure", value_name="seconds")
    long["measure"] = long["measure"].map({"spent_s": "time spent", "critical_s": "on the critical path"})
    order = bd.sort_values("spent_s", ascending=False)["component"].tolist()
    st.altair_chart(alt.Chart(long).mark_bar(cornerRadius=3).encode(
        y=alt.Y("component:N", sort=order, title=None), x=alt.X("seconds:Q", title="seconds"),
        yOffset="measure:N",
        color=alt.Color("measure:N", title=None, scale=alt.Scale(range=SLOTS[:2]), legend=alt.Legend(orient="top")),
        tooltip=["component", "measure", "seconds"]).properties(height=36 * len(order)), width="stretch")
    st.caption("A tool can burn time without ever being on the critical path (it ran beside something slower). "
               "Only critical time can make the agent faster.")

    st.markdown("#### 2 · Causal profile: if this got X% faster, how much faster is the whole task?")
    cp = pd.DataFrame(an["causal"])
    half = cp[cp["speedup"] == 0.5].sort_values("task_speedup", ascending=False)
    keep = list(dict.fromkeys(["model"] + half["component"].tolist()))[:5]
    comp_order = [c for c in cp["component"].unique()]
    cp = cp[cp["component"].isin(keep)]
    st.altair_chart(alt.Chart(cp).mark_line(point=alt.OverlayMarkDef(size=60), strokeWidth=2).encode(
        x=alt.X("speedup:Q", title="component speedup", axis=alt.Axis(format="%")),
        y=alt.Y("task_speedup:Q", title="whole-task speedup", axis=alt.Axis(format="%")),
        color=alt.Color("component:N", title=None, scale=alt.Scale(domain=comp_order, range=SLOTS[:len(comp_order)]), legend=alt.Legend(orient="top", values=keep)),
        tooltip=["component", alt.Tooltip("speedup:Q", format=".0%"), alt.Tooltip("task_speedup:Q", format=".1%")]
    ).properties(height=280), width="stretch")
    fm = an.get("fast_mode")
    if fm:
        st.caption(f"Model lever: fast mode is predicted to save {-fm['wall_delta_s']:.1f}s ({fm['speedup']:.2f}×) "
                   f"for 2× the price ({fm['note']}).")

    st.markdown("#### 3 · Data flow found in the trace, and every change on its own")
    a, b = st.columns([1, 2])
    a.dataframe(pd.DataFrame(an["deps"]) if an["deps"] else pd.DataFrame([{"from": "-", "to": "-", "via": "none"}]),
                hide_index=True, width="stretch")
    b.dataframe(pd.DataFrame(an["what_if"]), hide_index=True, width="stretch")

    if r.get("rounds"):
        st.markdown("#### Rounds: plan → verify → measure the constants → plan again")
        rows = []
        for rd in r["rounds"]:
            a_ = rd["assumptions"]
            row = {"round": rd["round"], "plan": ", ".join(f"{n}→{m}" for n, m in sorted(rd.get("modes", {}).items())) or "no change",
                   "constants used": f"resume {a_['resume_s']}s · code prompt +{a_['ptc_prompt_tokens']} tok · "
                                     f"code writing +{a_['code_write_s']}s · chain {a_.get('max_code_chain')}"}
            if rd.get("measured"):
                row.update({"predicted s": round(rd["predicted"]["wall"], 1), "measured s": round(rd["measured"]["wall"], 1),
                            "wall error": f"{rd['error'].get('wall', 0):+.0%}", "token error": f"{rd['error'].get('tin', 0):+.0%}",
                            "plan changed?": ", ".join(f"{x['tool']} {x['baseline_calls']}→{x['tuned_calls']}" for x in rd["behavior_shift"]) or "no"})
            rows.append(row)
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")

    st.markdown(f"#### 4 · The plan ({pl['search']} search over {pl['searched']:,} combinations, cost budget +{pl['cost_budget']:.0%})")
    st.dataframe(pd.DataFrame([{"change": s["change"], "predicted wall s": round(s["wall"], 1), "requests": s["requests"],
                                "input tokens": s["tin"], "cost $": round(s["cost"], 4)} for s in pl["steps"]]),
                 hide_index=True, width="stretch")
    if not pl["modes"]:
        st.success("No change pays for itself on this agent. AgentCoz leaves it as it is.")
        return
    with st.expander("Config change to apply"):
        st.code(r["config_diff"], language="json")

    st.markdown("#### 5 · Verified: the plan applied, run again")
    m, base, pred = r["measured_tuned"], r["measured_baseline"], pl["predicted"]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Measured speedup", f"{base['wall'] / m['wall']:.2f}×", delta=f"predicted {base['wall'] / pred['wall']:.2f}×", delta_color="off")
    c2.metric("Wall clock", f"{m['wall']:.1f} s", delta=f"{m['wall'] - base['wall']:+.1f} s vs baseline", delta_color="inverse")
    c3.metric("Input tokens", f"{m['tin']:,}", delta=f"{(m['tin'] / base['tin'] - 1):+.0%}" if base["tin"] else None, delta_color="inverse")
    c4.metric("Still correct?", "yes" if m["correct"] else "NO", delta=None)
    err = r.get("prediction_error") or {}
    st.dataframe(pd.DataFrame([
        {"": "wall s", "baseline": round(base["wall"], 1), "predicted": round(pred["wall"], 1), "measured": round(m["wall"], 1), "error": f"{err.get('wall', 0):+.0%}"},
        {"": "requests", "baseline": base["requests"], "predicted": pred["requests"], "measured": m["requests"], "error": f"{err.get('requests', 0):+.0%}"},
        {"": "input tokens", "baseline": base["tin"], "predicted": pred["tin"], "measured": m["tin"], "error": f"{err.get('tin', 0):+.0%}"},
    ]), hide_index=True, width="stretch")
    chart, _ = timeline([r["baseline"], r["tuned"]])
    if chart is not None:
        st.altair_chart(chart, width="stretch")
    with st.expander("Assumptions the prediction used"):
        st.json(r["assumptions"])


tab_tune, tab_race, tab_past = st.tabs(["🔬 AgentCoz autotune", "🏁 ToolRace presets", "📼 Saved runs"])

with tab_race:
    with st.expander("The task (identical for every lane)", expanded=False):
        st.write(world.TASK)
        st.caption("8 services · 7 tools · `get_metrics` returns 60 rows (large) · `run_load_test` is slow · "
                   "the culprit is planted, so every answer is graded.")
    if go:
        cards = [c.empty() for c in st.columns(len(picked))]
        chart_slot = st.empty()
        table_slot = st.empty()
        tick = {"n": 0}

        def on_tick(snaps):
            tick["n"] += 1
            render(snaps, cards, chart_slot)

        run = run_race(picked, live, effort=effort, fast=fast, load_test_s=float(load_s), on_tick=on_tick)
        render(run["lanes"], cards, chart_slot, table_slot, final=True)
        if not live:
            st.warning("SIMULATED rehearsal: timings come from a fixed plan, not the API. Do not quote these numbers.")
        st.caption(f"Saved to `{Path(run['path']).name}`. Costs are token costs only (code-execution container time not included).")
    else:
        st.info("Pick lanes and press **Start race**. Each live race makes roughly 20 API requests in total.")

with tab_past:
    files = sorted(RUNS.glob("*.json"), reverse=True) if RUNS.exists() else []
    if not files:
        st.write("No saved runs yet.")
    else:
        f = st.selectbox("Run", files, format_func=lambda p: p.name)
        run = json.loads(Path(f).read_text())
        if "plan" in run:
            render_tune(run)
        else:
            st.caption(f"{run['when']} · {'LIVE' if run.get('live') else 'SIMULATED'} · effort {run.get('effort')} · "
                       f"fast {run.get('fast')} · load test {run.get('load_test_s')} s")
            cards = [c.empty() for c in st.columns(len(run["lanes"]))]
            render(run["lanes"], cards, st.empty(), st.empty(), final=True)

with tab_tune:
    c1, c2 = st.columns([2, 1])
    wk = c1.selectbox("Agent to tune", list(WORKLOADS), format_func=lambda k: WORKLOADS[k].title)
    budget = c2.select_slider("Allowed cost increase", [0.0, 0.05, 0.10, 0.25], value=0.10, format_func=lambda v: f"+{v:.0%}")
    with st.expander("What this agent is asked to do"):
        st.write(WORKLOADS[wk].task)
        if WORKLOADS[wk].side_effects:
            st.caption(f"Tools that change the world (never changed): {', '.join(sorted(WORKLOADS[wk].side_effects))}")
    st.caption("Steps: run the agent once as-is → find the critical path and data flow → predict every tool-mode change "
               "→ pick the best plan → run again with the plan and check the prediction.")
    if st.button("Profile, plan and verify", type="primary", disabled=live and not creds, key="tune_go"):
        status = st.status("Running the agent as it is today (baseline)…", expanded=False)

        def on_stage(name, payload):
            if name == "planned":
                status.update(label="Plan ready. Running the agent again with the plan applied…")
            elif name == "validated":
                status.update(label="Done", state="complete")

        rep = autotune(wk, live=live, effort=effort, budget=budget, on_stage=on_stage)
        render_tune(rep)
        st.caption(f"Saved to `{Path(rep['path']).name}` (replay it in 📼 Saved runs).")
    else:
        st.info("Press **Profile, plan and verify**. A live run makes two agent runs (baseline + tuned).")
