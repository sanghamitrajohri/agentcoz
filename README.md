<div align="center">

# AgentCoz

### Automatically finding the right tool-calling strategy for AI agents

**Profile an agent once. AgentCoz tells you which tools should run as code, which should run in the
background, and which to leave alone. It predicts the gain, applies the change, and re-runs the agent
to check its own prediction.**

[![Paper](https://img.shields.io/badge/paper-PDF-b31b1b)](paper/agentcoz.pdf)
[![License: Apache-2.0](https://img.shields.io/badge/code-Apache--2.0-blue)](LICENSE)
[![License: CC BY 4.0](https://img.shields.io/badge/paper%20%26%20data-CC%20BY%204.0-lightgrey)](paper/LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776ab)](requirements.txt)
[![Tests](https://img.shields.io/badge/tests-25%20passing-2ea44f)](#run-it)
[![Model](https://img.shields.io/badge/model-Claude%20Opus%205.5-d97757)](https://platform.claude.com/docs)

<img src="docs/readme/flow.svg" alt="Animated AgentCoz loop: record, analyze, replay, plan, apply, verify live, with a recalibration loop" width="100%">

[**The problem**](#-the-problem) · [**See it work**](#-see-it-work) · [**How it works**](#-how-it-works) ·
[**Results**](#-results) · [**What is new**](#-where-it-fits-and-what-is-new) · [**Run it**](#-run-it) ·
[**Cite**](#-credit-citation-and-license)

</div>

---

## 📊 At a glance

On a **held-out agent it had never seen** (a refund investigation), AgentCoz chose one change, moving the
slow fraud check to the background, and verified it with 5 live before/after pairs:

<div align="center">

| ⚡ Faster | ✅ Faster in | 🎯 Answers correct | 💰 Extra cost | 🧪 Total API spend |
|:---:|:---:|:---:|:---:|:---:|
| **1.29×** ± 0.04 | **5 / 5** pairs | **5 / 5** before and after | **+6.8%** (warm cache) | **$2.33** for every experiment |

</div>

> [!NOTE]
> Honest status: the time prediction was **11.4%** off, just missing the pre-registered 10% target, so the
> held-out test counts as a partial success. Failures are reported in full below, not hidden.

---

## 🧩 The problem

Claude's API gives every tool three ways to run: a **direct** call, a **programmatic** call (Claude writes code
that calls the tool, keeping big results out of its context), or an **asynchronous** call (a slow tool runs in
the background while Claude keeps working). **The same change can speed one agent up and slow another down:**

<img src="docs/readme/problem.svg" alt="Diagram: backgrounding a slow tool helps agent A (170 s to 130 s) but hurts agent B (170 s to 182 s)" width="100%">

Anthropic's own measurements show it too: programmatic calling cut billed input tokens by **~38%** on one
agent and cost **~8% more** on another, and the [docs](https://platform.claude.com/docs/en/agents-and-tools/tool-use/programmatic-tool-calling)
advise measuring your own traffic before enabling it. Today, developers guess.

<details>
<summary><b>Today vs. with AgentCoz</b> (click to expand)</summary>
<br>
<img src="docs/readme/then_now.svg" alt="Diagram: today developers guess a mode and deploy; with AgentCoz runs are recorded, options replayed, safe wins kept, applied and verified live" width="100%">
</details>

---

## 🎬 See it work

A **real recorded run** of the held-out refund agent, replayed at real relative timing. Before, Claude sits idle
while the 9-second fraud check blocks. After, the check runs in the background and Claude keeps working:

<img src="docs/readme/race.svg" alt="Animated race of a real run: before 20.1 seconds, after 15.1 seconds" width="100%">

<sub>Pair 1 of 5. Across all five pairs the mean was 1.29×. Hover a bar (on desktop) to see which tool it is.</sub>

---

## ⚙️ How it works

### The loop

| # | Step | What happens | Code |
|:-:|---|---|---|
| 1 | **Record** | Run the agent normally a few times; log every model request and tool call with timings, tokens and cost | [`agent.py`](agent.py) `Agent.run()` |
| 2 | **Analyze** | Find the critical path; infer which tool results feed which later calls (no annotations needed) | [`profiler.py`](profiler.py) `build()` |
| 3 | **Replay** | Re-time each recorded run under every mix of modes: what *would* have happened | [`profiler.py`](profiler.py) `replay()` |
| 4 | **Plan** | Keep only changes that win in **every** run, within the cost budget, never touching tools with side effects | [`profiler.py`](profiler.py) `plan()` |
| 5 | **Apply** | Output a one-line config change for the agent | [`tune.py`](tune.py) |
| 6 | **Verify** | Run before/after pairs live; if the prediction missed, measure why and recalibrate | [`profiler.py`](profiler.py) `calibrate()` |

### The code path

```mermaid
flowchart LR
    subgraph LIVE1["🟦 live · Claude API"]
        A["agent.py<br/><b>Agent.run()</b><br/>records a trace"]
    end
    subgraph OFF["⬜ offline · seconds · no API cost"]
        B["profiler.py<br/><b>build()</b><br/>critical path + data flow"]
        C["profiler.py<br/><b>replay()</b><br/>what-if per mode"]
        D["profiler.py<br/><b>plan()</b><br/>robust choice"]
        R["profiler.py<br/><b>retry_waste()</b><br/>tool-contract bugs"]
    end
    subgraph LIVE2["🟩 live · Claude API"]
        E["tune.py<br/><b>apply + verify</b><br/>before/after pairs"]
    end
    A --> B --> C --> D --> E
    B --> R
    E -. "missed? calibrate()" .-> C
```

<details>
<summary><b>System architecture diagram</b></summary>
<br>
<img src="docs/readme/architecture.svg" alt="Architecture: recorder, analyzer, replay engine, planner, apply, live verifier, with retry detector, calibration store and prediction log" width="100%">
</details>

<details>
<summary><b>The decision rule, in code</b></summary>

```python
def robust_ok(modes):                       # a change is accepted only if...
    for profile, base in zip(profiles, baselines):
        r = replay(profile, modes)
        if base.wall - r.wall < max(0.5, 0.02 * base.wall):   return False   # ...it wins in EVERY run
        if r.cost > base.cost * (1 + budget):                 return False   # ...and stays within budget
    return True
```
Tools with side effects (refunds, writes, approvals) are pinned to direct calls, and the agent refuses an
unsafe configuration at runtime.
</details>

---

## 📈 Results

Every experiment followed rules written and checksummed **before** it ran. "v2" and "v3" below are versions of
that test protocol.

| Agent | Role | Change chosen | Speed-up | Faster | Prediction error | Extra cost (warm) | Correct |
|---|---|---|:-:|:-:|:-:|:-:|:-:|
| **Refund** | 🆕 held-out (v3) | fraud check → background | **1.29×** | **5/5** | 11.4% | +6.8% | 5/5 · 5/5 |
| Incident | designed on (v2) | load test → background | 1.07× | 4/4 | 2.4% | +5.3% | 5/5 · 5/5 |
| CI triage | unseen (v2) | test run → background | 0.89× ❌ | 0/5 | 14.9% | +13.4% | 5/5 · 5/5 |
| Approval | "no change" check | **none** (correct) | — | — | — | — | 3/3 |

<table>
<tr>
<td width="50%"><img src="paper/figures/fig_speedup.svg" alt="Speed-up per pair for each agent" width="100%"><br><sub><b>Speed-up per pair.</b> Right of the dashed line = faster.</sub></td>
<td width="50%"><img src="paper/figures/fig_prediction.svg" alt="Time-prediction error per pair" width="100%"><br><sub><b>Prediction error per pair.</b> Shaded band = ±10% target.</sub></td>
</tr>
</table>

### ❌ When it failed, and what that fixed

The CI agent got **slower** in all 5 pairs. Reading the saved traces found three causes, each now fixed:

| Cause | What went wrong | Fix |
|---|---|---|
| Trusted the median | In 1 of 3 profiling runs there was nothing to overlap; the median hid it | Change must win in **every** run |
| Priced cache luck | Billed cost swung up to 2.4× with prompt-cache state | Price runs at **steady state** (warm cache) |
| A tool-contract bug | Logs print `tests/x.py::name`, the tool accepts only `name`: Claude retried in 8 of 13 runs | **Retry detector** now flags it |

<img src="paper/figures/fig_timeline_ci.svg" alt="CI pair 1 timeline: the test starts in the last batch, so there is nothing to overlap" width="100%">

### 🔄 The optimization can change the agent

When every tool was called from code, Claude **changed its strategy**: it fetched metrics and deploys for all 8
services, **16 calls instead of 5**. Each call was cheaper, but the run got slower.

<img src="paper/figures/fig_behaviour.svg" alt="Tool calls per tool: baseline vs every tool called from code" width="80%">

> [!IMPORTANT]
> **Open research question:** how do you optimize an agent reliably when the optimization itself changes what
> the agent does?

<details>
<summary><b>Full experiment history</b> (every stage, in order)</summary>

**Stage 1: first live tune, uncalibrated (incident agent).** Predicted programmatic calling everywhere would be
1.15× faster; measured **0.90×**. Code execution's prompt cost +3,788 tokens per request (guessed 1,200), writing
the script took +2.7 s, Claude wrote two scripts, and it changed strategy (16 calls instead of 5). These became
the first calibration; the re-plan chose only the asynchronous load test. Next fresh run: predicted 30.7 s,
measured **29.5 s** (+4%).

**Stage 2: repeated runs (5 alternating pairs, constants frozen).** Plan: load test → background. Tuned faster in
5/5; excluding one API latency spike, **1.08× ± 0.03** with **2.6%** mean prediction error; 10/10 correct. The
approval agent was correctly left alone 3/3 times.

**Stage 3: protocol v2, pre-registered.** K = 3 profiling runs, an explicit outlier rule (time to first token
> 3× the per-position median *and* > 5 s above it), metrics with and without outliers. Incident (seen):
1.07× ± 0.02, 2.4% error. CI (unseen): **0.89×**, 14.9% error: a failure, diagnosed above.

**Stage 4: v3 fixes, offline ($0).** Robust every-run rule, steady-state cost, retry detection. Checked on the
saved runs (`backtest_v3.py`): the incident plan is kept, and CI becomes "leave it alone", the right call. Because
these were designed after seeing CI, two **new** held-out agents were written and frozen before any run.

**Stage 5: protocol v3, held-out refund agent.** 1.29× ± 0.04, 5/5 faster, 5/5 correct, +6.8% steady-state cost.
H2–H5 passed; H1 failed (11.4% prediction error vs 10%). The second held-out agent (pipeline) has not run yet.

All raw runs are in [`runs/`](runs/); protocols in [`PROTOCOL_V2.md`](PROTOCOL_V2.md),
[`PROTOCOL_V3.md`](PROTOCOL_V3.md) and [`OUTLIER_POLICY.md`](OUTLIER_POLICY.md).
</details>

---

## 🗺️ Where it fits, and what is new

<img src="docs/readme/landscape.svg" alt="Landscape: measure, decide, execute, verify layers with related systems" width="100%">

| Layer | Question | Existing work (checked 25 Dec 2026) |
|---|---|---|
| **Measure** | Where does the time go? | [TraceLab](https://arxiv.org/abs/2606.30560) · [Agency](https://arxiv.org/abs/2611.12122) · [AgentReplay](https://arxiv.org/abs/2609.32283) · [toolgraph-profiler](https://github.com/yashkhou/toolgraph-profiler) · [agent-trace](https://github.com/neevseedani/agent-trace) |
| **Execute** | How can work run faster? | programmatic & async calls · [PASTE](https://arxiv.org/abs/2603.18897) · [spec-PTC](https://alexzhang13.github.io/blog/2026/spec-ptc/) · [ShadowTool](https://arxiv.org/abs/2612.04925) · [AWO](https://arxiv.org/abs/2601.22037) · [TracePar](https://github.com/joelvarun/tracepar) |
| **Decide** | Which technique, for this workload? | [Agent JIT Compilation](https://agent-jit-compilation.github.io/) · [AgentPRO](https://arxiv.org/abs/2611.00628) · **AgentCoz** |
| **Verify** | Did the predicted gain hold? | **AgentCoz** |

| ♻️ Reused (not ours) | ✨ New in AgentCoz |
|---|---|
| Programmatic & async tool calls (API features) | A per-tool **API execution mode** as the decision |
| Agent profiling, critical paths | Choosing each tool's mode from **what-if replay** of agent runs |
| Trace replay of a *fixed* run (AgentReplay) | Replay that predicts a **changed** run, then checks it live |
| Dependency discovery (TracePar, from explicit references) | Inferring data flow from **argument values** |
| Automatic strategy selection (Agent JIT, AgentPRO) | Must win **every** run, within **cost** and **side-effect** limits |
| | **Live verification** and **recalibration** from misses |
| | **Tool-contract bug** detection from retries |

Full comparison: Section 2 of the [paper](paper/agentcoz.pdf).

---

## 🚀 Run it

```bash
git clone https://github.com/sanghamitrajohri/agentcoz && cd agentcoz
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # Python 3.12+
```

| I want to… | Command | Needs API? |
|---|---|:-:|
| 📖 Understand it in 5 minutes | `.venv/bin/streamlit run demo.py` | ❌ |
| 🎤 Present the code, step by step | `.venv/bin/streamlit run walkthrough.py` | optional (has replay mode) |
| 🔬 Tune an agent live | `.venv/bin/python tune.py` (`--workload approval`, `--budget 0.0`) | ✅ |
| 🖥️ Open the live dashboard | `.venv/bin/streamlit run app.py` | ✅ |
| 🧪 Run the tests | `.venv/bin/python -m pytest -q` | ❌ |
| 📄 Rebuild the paper | `.venv/bin/python paper/make_figures.py && .venv/bin/python paper/build_tex.py` | ❌ |

For the API: `ant auth login` (or set `ANTHROPIC_API_KEY` in `.env`). A live tune costs cents.

<details>
<summary><b>📁 Repository map</b></summary>

| Area | Files |
|---|---|
| Engine | `agent.py` (agent loop with per-tool modes) · `profiler.py` (critical path, data flow, replay, planner, calibration, retry detector) · `tune.py` (the full loop) · `outliers.py` |
| Test agents | `world.py`, `workload.py` (incident, approval) · `workload_ci.py` (CI triage) · `workloads_heldout.py` (refund, pipeline) |
| Experiments | `experiment.py`, `evaluate.py`, `evaluate_v3.py`, `backtest_v3.py` · protocols `PROTOCOL_V2.md`, `PROTOCOL_V3.md`, `OUTLIER_POLICY.md` · raw runs `runs/` |
| Demos | `demo.py` · `walkthrough.py` · `app.py` · `viz.py`, `lanes.py`, `race.py`, `sim.py` |
| Paper | `paper/agentcoz.pdf` · LaTeX source `paper/tex/` · figures `paper/figures/` |
| README images | `docs/readme/` (rebuild: `.venv/bin/python docs/readme/make_assets.py`) |
| Tests | `test_lanes.py`, `test_profiler.py`, `test_v2.py`, `test_v3.py` |
</details>

<details>
<summary><b>⚠️ Limitations</b></summary>

- Small samples: 5 pairs per agent, one model, one effort level; tool latencies are simulated.
- The same author wrote the optimizer and the test agents; freezing the agents first and reporting every outcome
  reduces, but does not remove, that bias.
- The replay assumes Claude keeps roughly the same plan; live verification exists to catch when it does not.
- Data flow is inferred by matching values, which can add false dependencies (this makes predictions more
  conservative).
- The second held-out agent (pipeline) has not been run yet.
</details>

<details>
<summary><b>🎤 4-minute talk outline</b></summary>

1. **The problem (30 s):** new ways to call tools; "should I turn them on?" depends on the agent. Show the problem figure.
2. **Watch it (60 s):** run `walkthrough.py` steps 1–2: record the agent, show time spent vs time that matters.
3. **Predict and decide (60 s):** steps 3–4: every option predicted; it picks the fraud check, and refuses anything touching the refund tool.
4. **Prove it (45 s):** step 5: live before/after, predicted vs measured.
5. **The honest part (30 s):** the CI failure and the tool-contract bug it found; the 16-instead-of-5 behaviour shift.
6. **Close (15 s):** "Measure, don't guess." Paper and code are open.
</details>

---

## 📜 Credit, citation and license

AgentCoz was created by **Sanghamitra Johri**. If you use the code, the method, the results or the paper,
**you must credit the author and link to this repository.**

- **Code:** [Apache License 2.0](LICENSE). Copies and derivative works must keep the copyright notice and the
  [NOTICE](NOTICE) file, which credits the author.
- **Paper, figures, docs and experiment data** (`paper/`, `docs/`, `*.md`, `runs/`): [CC BY 4.0](paper/LICENSE).
  Reuse requires credit to Sanghamitra Johri and a link to this repository.

**Cite as** (GitHub's "Cite this repository" button gives the same):

```bibtex
@techreport{johri2026agentcoz,
  author      = {Sanghamitra Johri},
  title       = {{AgentCoz}: Choosing How an {AI} Agent Calls Its Tools, with Live Verification},
  institution = {Technical report},
  year        = {2026},
  month       = dec,
  url         = {https://github.com/sanghamitrajohri/agentcoz}
}
```

<div align="center"><sub>Copyright © 2026 Sanghamitra Johri</sub></div>
