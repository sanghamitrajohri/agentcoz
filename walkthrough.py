"""AgentCoz, live code walkthrough: each step shows the real source code next to the output of running it.

    .venv/bin/streamlit run walkthrough.py

Live mode calls Claude (needs `ant auth login` or ANTHROPIC_API_KEY; a few cents per run).
Replay mode plays saved runs at real speed; the analysis steps still execute live either way.
"""
from __future__ import annotations

import inspect
import json
import statistics
import threading
import time
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st
from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))

import profiler  # noqa: E402
from agent import Agent, have_credentials  # noqa: E402
from viz import BLUE, GRAY, friendly_mode, timeline_chart, timeline_rows  # noqa: E402
from workload import WORKLOADS  # noqa: E402
from workloads_heldout import HELDOUT  # noqa: E402

ROOT = Path(__file__).parent
AGENTS = {
    "Refund agent (never seen by the optimizer)": {"workload": HELDOUT["refund"], "saved": "v3-refund-20261221-211008.json"},
    "Incident agent": {"workload": WORKLOADS["incident"], "saved": "v2-incident-20261221-145911.json"},
}


# --- the code the steps run (shown on screen as it is) ---------------------------------------------
def start_agent(workload, modes: dict, client):
    """Start one agent run. `modes` maps tool name -> "direct" | "code" | "async"."""
    agent = Agent(workload, modes, client=client)
    thread = threading.Thread(target=agent.run, daemon=True)
    thread.start()
    return agent, thread  # agent.trace fills in while it runs


# --- helpers --------------------------------------------------------------------------------------
def source(obj, start: str | None = None, end: str | None = None) -> tuple[str, str]:
    """Real source of `obj`, optionally cut from the line containing `start` to the one containing `end`."""
    lines, first = inspect.getsourcelines(obj)
    i, j = 0, len(lines)
    if start:
        i = next(k for k, l in enumerate(lines) if start in l)
    if end:  # a leading "=" means: the line must be exactly this (indentation included)
        hit = (lambda l: l.rstrip("\n") == end[1:]) if end.startswith("=") else (lambda l: end in l)
        j = next(k for k, l in enumerate(lines) if k > i and hit(l)) + 1
    file = Path(inspect.getsourcefile(obj)).name
    return "".join(lines[i:j]).rstrip(), f"{file}, line {first + i}"


def show_code(obj, start=None, end=None, note=""):
    code, where = source(obj, start, end)
    st.caption(f"`{where}`" + (f" · {note}" if note else ""))
    st.code(code, language="python", line_numbers=True)


def draw(slot, traces: list[tuple[str, dict]], x_max: float):
    rows = [r for label, t in traces for r in timeline_rows(t, label)]
    if rows:
        slot.altair_chart(timeline_chart(rows, x_max=x_max), width="stretch")


@st.cache_resource
def claude():
    import anthropic
    return anthropic.Anthropic(max_retries=5)


def run_live(workload, modes: dict, labels: list[str], slot) -> list[dict]:
    """Run one agent per label, one after the other (they share the workload's state), redrawing live."""
    snaps: list[dict] = []
    for _ in labels:
        agent, thread = start_agent(workload, modes, claude())
        while thread.is_alive():
            now = snaps + [agent.trace.snapshot()]
            draw(slot, list(zip(labels, now)), x_max=max(25.0, max(s["elapsed_s"] for s in now) + 2))
            time.sleep(0.5)
        snaps.append(agent.trace.snapshot())
    for s in snaps:
        if s["status"] != "done":
            st.error(f"A run ended with status '{s['status']}': {s['error'][:300]}. "
                     "If it is an authentication error, run `ant auth login`, or switch to Replay.")
    draw(slot, list(zip(labels, snaps)), x_max=max(s["elapsed_s"] for s in snaps) + 1)
    return snaps


def replay(traces: list[dict], labels: list[str], slot, speed: float = 1.0) -> list[dict]:
    """Play saved runs back at their real pace (or faster), clipping each step at the current time."""
    end = max(t["elapsed_s"] for t in traces)
    t = 0.0
    while t < end:
        cut = [{**tr, "spans": [{**s, "end": min(s["end"], t)} for s in tr["spans"] if s["start"] <= t]} for tr in traces]
        draw(slot, list(zip(labels, cut)), x_max=max(25.0, t + 2))
        time.sleep(0.25)
        t += 0.25 * speed
    draw(slot, list(zip(labels, traces)), x_max=end + 1)
    return traces


@st.cache_data
def saved(name: str) -> dict:
    return json.loads((ROOT / "runs" / name).read_text())


# --- page -----------------------------------------------------------------------------------------
st.set_page_config(page_title="AgentCoz walkthrough", layout="wide")
st.title("AgentCoz, step by step")
st.markdown("Each step shows **the code** on the left and **what it does when it runs** on the right. "
            "Press the buttons in order.")

with st.sidebar:
    choice = st.radio("Agent", list(AGENTS))
    live_ok = have_credentials()
    mode = st.radio("Agent runs", ["Live: call Claude now", "Replay saved runs"], index=0 if live_ok else 1,
                    help="Replay plays recorded runs at real speed, for when the Wi-Fi fails.")
    if mode.startswith("Live") and not live_ok:
        st.error("No Claude credentials found. Run `ant auth login`, or switch to Replay.")
    speed = st.select_slider("Replay speed", [1.0, 2.0, 4.0], value=1.0) if mode.startswith("Replay") else 1.0
    if st.button("Start over"):
        st.session_state.pop("wk", None)
    st.caption("Live runs cost a few cents each (Claude Opus 5.5, low effort).")

cfg = AGENTS[choice]
w = cfg["workload"]
state = st.session_state.setdefault("wk", {})
if state.get("agent") != choice:
    state.clear()
    state["agent"] = choice
profiler.load_calibration()  # constants measured on earlier live runs (runs/calibration-v3.json)
live = mode.startswith("Live") and live_ok

# 1 ------------------------------------------------------------------------------------------------
st.divider()
st.header("1 · Run the agent as it is")
left, right = st.columns([5, 6], gap="large")
with left:
    st.markdown("An agent is a loop: Claude asks for tools, our code runs them, Claude reads the results. "
                "This is where each tool's **mode** turns into a change in the API request: code-called tools get "
                "`allowed_callers`, and background tools add the `wait` tool.")
    show_code(Agent.tools)
    show_code(start_agent, note="step 1 runs it twice, one after the other")
with right:
    st.markdown("Two practice runs, every tool a normal call:")
    slot1 = st.empty()
    if st.button("Run the agent twice", type="primary", key="b1"):
        labels = ["Practice run 1", "Practice run 2"]
        if live:
            state["base"] = run_live(w, {}, labels, slot1)
        else:
            d = saved(cfg["saved"])
            runs = [r["trace"] for r in d["profiling_runs"] if r["trace"]["status"] == "done"][:2]
            state["base"] = replay(runs, labels, slot1, speed)
        for k in ("profs", "whatif", "plan", "tuned"):
            state.pop(k, None)
    elif "base" in state:
        draw(slot1, [(f"Practice run {i + 1}", t) for i, t in enumerate(state["base"])],
             x_max=max(t["elapsed_s"] for t in state["base"]) + 1)
    if "base" in state:
        st.markdown(" · ".join(f"run {i + 1}: **{t['elapsed_s']:.1f} s**, answer "
                               f"{'correct' if t['grade'].get('correct') else 'wrong'}"
                               for i, t in enumerate(state["base"])))

# 2 ------------------------------------------------------------------------------------------------
st.divider()
st.header("2 · Find what actually matters")
left, right = st.columns([5, 6], gap="large")
with left:
    st.markdown("From the recordings, AgentCoz works out **which results feed which calls**: if a value a tool "
                "was called with appears in an earlier tool's result, the second depends on the first.")
    show_code(profiler.build, "# data flow", 'req_deps[b["issued"]] |= b["deps"]')
with right:
    if "base" not in state:
        st.info("Run step 1 first.")
    elif st.button("Analyse the recordings", key="b2") or "profs" in state:
        state["profs"] = profiler.build_multi(state["base"], w.side_effects)
        bd = pd.DataFrame(profiler.critical_breakdown(state["profs"]))
        bd = bd.melt(id_vars=["component"], value_vars=["spent_s", "critical_s"], var_name="measure", value_name="seconds")
        bd["measure"] = bd["measure"].map({"spent_s": "time spent", "critical_s": "on the critical path"})
        st.altair_chart(alt.Chart(bd).mark_bar(cornerRadiusEnd=4, height=11).encode(
            y=alt.Y("component:N", title=None, sort="-x"), x=alt.X("seconds:Q", title="seconds per run"),
            yOffset=alt.YOffset("measure:N", sort=["time spent", "on the critical path"]),
            color=alt.Color("measure:N", scale=alt.Scale(domain=["time spent", "on the critical path"], range=[GRAY, BLUE]),
                            legend=alt.Legend(title=None, orient="bottom")),
            tooltip=["component", "measure", "seconds"]).properties(height=alt.Step(28)), width="stretch")
        deps = pd.DataFrame(profiler.dependency_edges(state["profs"]))
        if len(deps):
            st.dataframe(deps.rename(columns={"from": "result of", "to": "is needed by", "via": "value passed on"}),
                         hide_index=True, width="stretch")

# 3 ------------------------------------------------------------------------------------------------
st.divider()
st.header("3 · Predict every option before trying any")
left, right = st.columns([5, 6], gap="large")
with left:
    st.markdown("The replay re-times a recorded run as if tools were called differently. A background tool stops "
                "blocking; the first request that needs its result waits for it, plus one short `wait` exchange.")
    show_code(profiler.replay, "# 2. re-time the chain", "wall = t")
with right:
    if "profs" not in state:
        st.info("Run step 2 first.")
    elif st.button("Predict every option", key="b3") or "whatif" in state:
        state["whatif"] = profiler.what_if_table(state["profs"])
        st.dataframe(pd.DataFrame([{"tool": r["tool"], "if it were": friendly_mode(r["mode"]),
                                    "time change (s)": round(-r["wall_delta_s"], 2),
                                    "cost change": f"{r['cost_delta_pct']:+.0f}%", "verdict": r["verdict"]}
                                   for r in state["whatif"] if "wall_delta_s" in r]),
                     hide_index=True, width="stretch")
        st.caption("Negative time change = faster.")

# 4 ------------------------------------------------------------------------------------------------
st.divider()
st.header("4 · Decide, only if it wins every time")
left, right = st.columns([5, 6], gap="large")
with left:
    st.markdown("The planner searches every combination within a +10% cost budget. A plan must beat **every** "
                "recorded run by a margin, not just the average. Tools that change things never change mode.")
    show_code(profiler.plan, "def robust_ok", "=        return True")
with right:
    if "whatif" not in state:
        st.info("Run step 3 first.")
    elif st.button("Make the decision", key="b4") or "plan" in state:
        state["plan"] = pl = profiler.plan(state["profs"], cost_budget=0.10)
        if pl["modes"]:
            st.success("Change: " + ", ".join(f"**{n}** → {friendly_mode(m)}" for n, m in pl["modes"].items()))
            st.markdown(f"Predicted: **{pl['baseline']['wall']:.1f} s → {pl['predicted']['wall']:.1f} s**, cost "
                        f"{(pl['predicted']['cost'] / pl['baseline']['cost'] - 1) * 100:+.1f}%. Gain in each recorded "
                        f"run: {', '.join(f'{g:.1f} s' for g in pl['per_profile_gain_s'])}.")
            st.markdown("The change to the agent's configuration:")
            st.code(profiler.config_diff(pl["modes"]), language="json")
        else:
            st.warning("Leave this agent as it is: no change wins in every recorded run.")
        if pl.get("rejected_not_robust"):
            st.caption("Rejected, did not win every time: " + "; ".join(
                ", ".join(f"{n} → {friendly_mode(m)}" for n, m in x.items()) for x in pl["rejected_not_robust"]))

# 5 ------------------------------------------------------------------------------------------------
st.divider()
st.header("5 · Prove it with a live run")
left, right = st.columns([5, 6], gap="large")
with left:
    st.markdown("Same function as step 1, now with the chosen modes. The prediction was made before this run.")
    show_code(start_agent)
    st.code('start_agent(workload, modes=plan["modes"])', language="python")
with right:
    pl = state.get("plan")
    if not pl:
        st.info("Run step 4 first.")
    elif not pl["modes"]:
        st.info("Nothing to prove: the decision was to change nothing.")
    else:
        slot5 = st.empty()
        if st.button("Run the tuned agent", type="primary", key="b5"):
            if live:
                state["tuned"] = run_live(w, pl["modes"], ["Tuned"], slot5)[0]
            else:
                d = saved(cfg["saved"])
                tuned = next(p["tuned_trace"] for p in d["pairs"] if not p.get("outlier"))
                state["tuned"] = replay([tuned], ["Tuned"], slot5, speed)[0]
        if "tuned" in state:
            base = min(state["base"], key=lambda t: abs(t["elapsed_s"] - statistics.median(b["elapsed_s"] for b in state["base"])))
            draw(slot5, [("Before", base), ("After", state["tuned"])],
                 x_max=max(base["elapsed_s"], state["tuned"]["elapsed_s"]) + 1)
            b = statistics.median(t["elapsed_s"] for t in state["base"])
            t = state["tuned"]["elapsed_s"]
            c1, c2, c3 = st.columns(3)
            c1.metric("Before (median)", f"{b:.1f} s")
            c2.metric("After", f"{t:.1f} s", f"{b / t:.2f}× faster" if t < b else f"{t / b:.2f}× slower",
                      delta_color="normal" if t < b else "inverse")
            c3.metric("Predicted", f"{pl['predicted']['wall']:.1f} s",
                      f"{(pl['predicted']['wall'] - t) / t * 100:+.1f}% vs measured", delta_color="off")
            st.markdown(f"Answer: **{'correct' if state['tuned']['grade'].get('correct') else 'wrong'}**. "
                        + ("_Replayed from a saved run._" if not live else "_Live run, just now._"))

# 6 ------------------------------------------------------------------------------------------------
st.divider()
st.header("Bonus · It also finds broken tools")
left, right = st.columns([5, 6], gap="large")
with left:
    st.markdown("A request is wasted when all it does is re-call a tool that just failed. That is a tool design "
                "bug, which no setting can fix.")
    show_code(profiler.retry_waste)
with right:
    if st.button("Check the CI agent's saved runs", key="b6"):
        d = saved("v2-ci-20261221-150627.json")
        traces = [r["trace"] for r in d["profiling_runs"]] + [p[k] for p in d["pairs"] for k in ("baseline_trace", "tuned_trace")]
        rw = profiler.retry_waste_multi([profiler.build(t) for t in traces])
        st.error(f"**{', '.join(rw['tools'])}** failed and was re-called in {rw['runs_with_retries']} of {rw['runs']} runs, "
                 f"costing about {rw['median_seconds_when_hit']:.1f} s and {rw['median_tokens_when_hit']:,.0f} input "
                 "tokens each time.")
        st.code(rw["example"], language="text")
        st.markdown("The logs print tests as `tests/x.py::name`; the tool only accepts `name`. "
                    "Fix: accept both, or say which format the tool expects in its description.")
