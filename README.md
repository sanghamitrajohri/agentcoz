# AgentCoz: an autotuner for agent tool calls

> **New here?** Run `.venv/bin/streamlit run demo.py` for a plain-language walkthrough built from the saved runs (no API key needed). To present the code, run `.venv/bin/streamlit run walkthrough.py`: each step shows the real source next to its live output, with a replay switch for when there is no network. The full record of every experiment is in [ARCHIVE.md](ARCHIVE.md), and the research-paper write-up is [paper/agentcoz.pdf](paper/agentcoz.pdf).

**Profile an agent once. AgentCoz tells you which tool calls should run as code, which should run
async, and which to leave alone. It predicts the gain, applies the change, and re-runs the agent to
check its own prediction.**

## The engineering problem

Tool-calling agents now have three ways to run each tool: **direct** JSON calls, **programmatic**
(Claude writes code that calls the tool, so large results stay out of its context), and **async**
(a slow tool answers `running` and Claude keeps working). The features exist. Knowing **which tool
should use which mode** does not, and getting it wrong costs real money:

- Programmatic calling saves 20–40% of tokens on fan-out work, but costs **~8% more** on simple
  sequential tasks (Anthropic's τ²-bench numbers).
- Async only helps if there is **independent work** to do while the slow tool runs. Otherwise it
  adds an extra exchange and gains nothing.
- Tools that **change the world** (deploys, approvals, payments) must never be fired off unchecked.

Today engineers guess. AgentCoz measures instead.

**Use case shipped here:** an on-call SRE agent triaging a production latency incident (fan-out over
8 services, large metrics payloads, a slow load test, an independent "affected orders → refund
exposure" chain). Goal: shorter time-to-diagnosis and lower cost, with the answer still correct.
A second agent (change approval: 3 small sequential calls and one write) checks that the tuner
says **"leave it alone"** when nothing pays off.

## How it works (`profiler.py`)

1. **Trace.** Run the agent as it is (all direct). Every span records which model request issued a
   tool and which request consumed its result.
2. **Critical path.** Between two model requests, the tools the next request waits for block the gap.
   Only the longest one is critical. "Time spent" and "time that matters" are reported separately.
3. **Data flow inference.** Tool B depends on tool A if one of B's argument values appears in A's
   result text (`v4.2.0` from `get_deploys` → `run_load_test`; `ORD-BATCH-7731` →
   `estimate_refund_exposure`). No annotations needed.
4. **Replay.** Re-time the run under any per-tool mode assignment: code-only turns collapse into
   one code run (cheap container resumes, results out of context); async tools stop blocking and the
   first *dependent* request waits for them, plus one `wait` exchange.
5. **Causal profile.** Coz-style virtual speedups: "if this got X% faster, how much faster is the
   whole task?", per tool and for the model.
6. **Plan.** Exhaustive search over mode combinations (they interact: two code-mode tools can merge
   turns that neither merges alone) for the lowest predicted wall time within a cost budget. Side-effect
   tools are never changed, and the agent refuses an unsafe config at runtime too.
7. **Verify.** Apply the plan, run again, and report predicted vs measured (wall, requests, input tokens).
   Outputs a config diff you can paste into your agent.
8. **Learn from misses.** If the prediction is off, AgentCoz measures its own constants from the tuned
   run (container resume time, code execution's prompt overhead, code-writing time, how many tool batches
   one script covers before Claude stops to think), flags behavior changes (e.g. `get_metrics` 1 → 8 calls),
   saves them to `runs/calibration.json`, and plans again. Later plans, on any agent, start from measured values.

## Live results (21 Dec 2026, `claude-opus-5-5`, effort low, $0.20 total)

**Run 1, incident agent, uncalibrated guesses → the prediction was wrong.** AgentCoz predicted
programmatic calling everywhere would be 1.15× faster with half the tokens. Measured: **0.90× (slower)**,
same tokens. Why, read straight from the trace:
- Claude changed its strategy: with cheap code calls it pulled metrics and deploys for all 8 services
  (16 calls) instead of the baseline's targeted 5.
- Code execution's own prompt costs **+3,788 input tokens** per sampled request (I had guessed 1,200), and
  writing the script took **+2.7 s** (guessed +25%).
- Claude didn't write one script: it ran one, **stopped to look at the data**, then wrote a second.

**Calibrated from that run → the model fits.** With measured constants, AgentCoz's prediction for the
plan that ran is 37.1 s vs **37.0 s** measured, tokens within 7% (in-sample). New recommendation:
at +10% cost budget, **don't use programmatic calling on this agent**; at +25%, make only `run_load_test` async.

**Run 2, a fresh run the constants never saw (out-of-sample):**

| | baseline | predicted | measured | error |
|---|---|---|---|---|
| wall clock | 32.3 s | 30.7 s | **29.5 s** | +4% |
| model requests | 5 | 6 | 6 | 0% |
| input tokens | 17,039 | 22,989 | 24,000 | −4% |

Correct answer kept. In the trace, Claude started the 20 s load test, got `running`, kept working
(metrics, migrations, affected orders, refund exposure), and only then called `wait`.

**Approval agent:** "leave it as it is" (programmatic calling: +281% cost, no gain; the write is blocked).

### Repeated runs (`experiment.py`, 5 alternating baseline/tuned pairs, constants frozen, $0.48)

Plan: `run_load_test → async`. Every prediction is out-of-sample, made from the baseline just before.

| pair | baseline | tuned | predicted | speedup | prediction error |
|---|---|---|---|---|---|
| 1 | 32.0 s | 29.7 s | 30.3 s | 1.08× | +2% |
| 2 | 33.1 s | 29.4 s | 31.2 s | 1.13× | +6% |
| 3 | 31.3 s | 29.2 s | 29.6 s | 1.07× | +1% |
| 4 | 56.4 s* | 29.3 s | 54.7 s* | 1.93×* | +87%* |
| 5 | 31.1 s | 29.6 s | 29.3 s | 1.05× | −1% |

\* Pair 4: the baseline's final model request took 28.4 s to first token (≈4.4 s in every other run), an
API latency spike, not agent behavior. The replay copies measured model times, so the prediction inherited it.

- **Tuned faster in 5/5 pairs.** Excluding pair 4: **1.08× ± 0.03**, mean |prediction error| **2.6%** (max 6.1%).
- **Tuned runs are steadier:** 29.4 s ± 0.2 vs baseline 31–33 s (56 s with the spike).
- **Correct answers: 10/10.** Claude used `wait` in 5/5 tuned runs, after finishing the independent work.
- **Plan stable:** 5/5 baselines give "async load test" at +25% budget; 4/5 give "no change" at +10%.
- **Cost:** tuned measured +4% (pairs 1–3, 5); AgentCoz predicted about +22%. It over-estimates the cost
  of the extra `wait` exchange (most of it is cache reads). Conservative, but worth calibrating.
- **Approval agent: "leave as is" in 3/3 runs,** correct 3/3.

Known weakness found here: one slow API response in the profiled run distorts the prediction. Fix to try:
profile from the median of several baseline runs, or replace outlier request times with the median.

Also included: a fast-mode what-if (model-speed lever), and **ToolRace**, four fixed presets
(classic / parallel / programmatic / programmatic+async) racing side by side.

## v2: calibrated optimizer, pre-registered evaluation (21 Dec 2026, $1.38)

Protocol and outlier policy were written and checksummed **before** these runs
(`PROTOCOL_V2.md`, `OUTLIER_POLICY.md`, hashes in every result file). All earlier results are
read-only and verified against `runs/archive/MANIFEST-before-v2.sha256`.

**What changed:** (1) profiling uses K=3 baseline runs and plans on the median; (2) a latency
spike is a request whose time to first token is >3x the per-position median *and* >5 s over it;
only that excess wait is removed, and wrong or failed runs are never discarded as outliers;
(3) cost is predicted from each request's measured price, plus a learned bias
(`cost_bias` = 0.29, fitted in Phase 0 from the earlier experiment, `runs/calibration-v2.json`).
Constants were frozen after Phase 0; nothing was tuned on Phases 1–2.

| | Phase 1: incident (seen) | | Phase 2: CI triage (unseen) | |
|---|---|---|---|---|
| | all 5 pairs | without outliers (4) | all 5 pairs | without outliers (5) |
| Plan chosen | load test → async | | reproduce_test → async | |
| Mean abs. time prediction error | 2.4% | 2.4% | **14.9%** | 14.9% |
| Speedup (mean) | 1.41× | **1.07× ± 0.02** | **0.89×** (slower) | 0.89× |
| Tuned faster | 5/5 | 4/4 | **0/5** | 0/5 |
| Correct (baseline / tuned) | 5/5 · 5/5 | 4/4 · 4/4 | 5/5 · 5/5 | 5/5 · 5/5 |
| Cost ratio (mean / median) | 1.23 / 1.12 | 1.29 / 1.19 | 1.54 / 1.39 | 1.54 / 1.39 |
| S1 time error ≤10% · S2 correct · S3 cost ≤+10% · S4 frozen | PASS · PASS · **FAIL** · PASS | | **FAIL** · PASS · **FAIL** · PASS | |

Outliers (policy v1): Phase 1 pair 3 baseline, final request TTFT 54.6 s vs 4.2 s reference.
Phase 2: none.

**Why Phase 2 failed (diagnosed from the saved traces, no extra runs).** Async only helps if
Claude has independent work left after starting the slow tool. In 2 of the 3 CI profiling runs
it did (one more round of checks after starting `reproduce_test`), so those replays predicted
−2.2 s; in the third, the test was started in the last batch and the replay predicted 0 s. The
planner took the **median**, which hid the disagreement. In all 5 validation runs Claude started
the test in its last batch, so the `wait` call was pure overhead: one extra request (~1.4 s) and
a larger prompt. Claude also re-queried test history in 3/5 tuned runs (6 calls vs 3).

**Why cost (S3) failed in both phases.** Predicted +3–4%, measured +12–54%. The extra `wait`
exchange re-reads the whole context, and the prompt cache hit rate varied run to run; the
single `cost_bias` fitted on 4 earlier pairs did not transfer.

**Proposed fix (post-hoc, so not claimed as validated):** recommend a change only if it wins in
*every* profiled baseline, not on the median. Applied to the saved profiles, this keeps the
incident plan (predicted gains 1.6 / 2.0 / 1.8 s) and turns the CI plan into "leave it alone"
(gains 0.0 / 2.1 / 2.2 s), which would have been right. A fair test needs a new unseen workflow.

## v3: the three bottlenecks behind the v2 failures, and their fixes (offline, $0)

Found by reading the saved v2 runs; checked against them (`backtest_v3.py`, output in
`runs/backtest-v3.json.txt`). Settings live in the new `runs/calibration-v3.json`; v2 files are untouched.
**In-sample:** these fixes were designed after seeing those runs, so CI is no longer an unseen workflow.

1. **Planner trusted the median.** Fix: `robust_plan` recommends a change only if it wins in every
   profiled baseline by max(0.5 s, 2%). On the saved profiles: incident keeps `run_load_test → async`
   (gains 1.6 / 2.0 / 1.8 s); CI becomes "leave it alone" (0.0 / 2.1 / 2.2 s), the right call.
2. **Cost model priced cache luck.** The bill swings 2x depending on whether the previous run left the
   prompt cache warm (incident pair 4: zero cache writes, because it repeated the run before it
   byte for byte). Fix: `steady_cost` prices every run as a deployed agent with a warm cache (re-read
   = cache read, new tokens = cache write), plus the 189 tokens the `wait` tool adds to every request
   (measured, identical in all 10 pairs). Predicted vs measured steady cost ratio: incident 1.061 vs
   1.036–1.065; CI 1.044 vs 1.047–1.051 when Claude kept its plan, 1.17–1.22 when it did not (point 3).
3. **A tool-contract bug wasted round trips.** The CI job logs print full test ids
   (`tests/pricing/test_checkout_total.py::test_checkout_total`) but `get_test_history` accepts only
   the short name. In 8 of 13 CI runs Claude hit the error and retried: a median of 2.6 s (~8% of
   the run) and 13k input tokens. Baselines without the retry were ~2.5 s faster. Fix: the profiler
   now detects failed-then-retried calls (`retry_waste`) and reports them as a tool-contract
   bottleneck. `ci_fixed` is the CI workflow with that tool loosened (the frozen file is unchanged).

Not yet validated live: the robust rule on a new unseen workflow, and the measured saving of `ci_fixed`.

## Is this new? Where it fits

Checked 25 Dec 2026 against each paper's abstract or project page. Full comparison: Section 2 of the
[paper](paper/agentcoz.pdf).

| Layer | Question | Existing work |
|---|---|---|
| Measure | Where does the time go? | [TraceLab](https://arxiv.org/abs/2606.30560) (4,300 coding-agent sessions, 430k tool calls), [Agency](https://arxiv.org/abs/2611.12122) (harness optimizations, up to 35% lower cost), [toolgraph-profiler](https://github.com/yashkhou/toolgraph-profiler), [agent-trace](https://github.com/neevseedani/agent-trace) |
| Execute | How can work run faster? | programmatic and async tool calls (API features), [PASTE](https://arxiv.org/abs/2603.18897) and [spec-PTC](https://alexzhang13.github.io/blog/2026/spec-ptc/) (speculation), [ShadowTool](https://arxiv.org/abs/2612.04925) (pre-execution), [AWO](https://arxiv.org/abs/2601.22037) (meta-tools), [TracePar](https://github.com/joelvarun/tracepar) (parallel scheduling) |
| Decide | Which technique, for this workload? | [Agent JIT Compilation](https://agent-jit-compilation.github.io/) (serial / parallel / hedged, web agents, ICML 2026), [AgentPRO](https://arxiv.org/abs/2611.00628) (compiler passes from execution profiles), **AgentCoz** |
| Verify | Did the predicted gain hold? | **AgentCoz** (live pairs, recalibration) |

**Why the decision is needed:** Anthropic's [documentation](https://platform.claude.com/docs/en/agents-and-tools/tool-use/programmatic-tool-calling)
reports programmatic tool calling cut billed input tokens by roughly 38% on one benchmark agent and cost
roughly 8% more on another, and advises measuring your own traffic first. AgentCoz automates that.

**Not new:** programmatic/async calls, agent profiling, critical paths, dependency discovery, and choosing an
execution strategy automatically (Agent JIT, AgentPRO already do it with other decision variables).
**What we did not find elsewhere:** choosing each tool's API execution mode, predicting each option
counterfactually from recorded runs, accepting only changes that win every run within cost and side-effect
limits, then verifying live and recalibrating from misses.

**Open research question our runs exposed:** the optimization can change the agent. Calling tools from code
made Claude fetch data for all 8 services (16 calls instead of 5). How do you optimize an agent reliably when
the optimization changes what it does?

## Run it

```bash
git clone https://github.com/sanghamitrajohri/agentcoz && cd agentcoz
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # Python 3.12+
ant auth login                      # or put ANTHROPIC_API_KEY=... in .env
.venv/bin/streamlit run app.py      # 🔬 AgentCoz tab
.venv/bin/python tune.py            # same pipeline in the terminal; --workload approval; --budget 0.0
.venv/bin/python tune.py --sim      # offline rehearsal (SIMULATED numbers, never quote them)
.venv/bin/python -m pytest -q       # 25 tests: agent loop, profiler, outlier policy, calibration, v3 fixes
```

Every run is saved to `runs/` and can be replayed in **📼 Saved runs** (your Wi-Fi fallback).
A live tune is two agent runs on `claude-opus-5-5` at low effort: cents. Costs shown are token costs;
code-execution container time is billed separately.

## Limitations (say these out loud)

- **Small sample.** 5 pairs per workload; one seen and one unseen workflow. The unseen one failed (see v2).
- The replay assumes Claude keeps the **same plan order** under new modes. That's exactly what
  step 7 checks; a large prediction error means the assumption broke.
- Data flow inference is string matching, so it can find spurious edges (a timestamp that appears
  in two results). Extra edges make async predictions more conservative, not more optimistic.
- Constants such as container resume time and code-writing overhead are in `profiler.ASSUME` and
  printed in every report; calibrate them from live runs.

## Files

`workload.py` agents to tune · `world.py` the incident · `agent.py` the live loop with per-tool modes ·
`profiler.py` critical path, data flow, replay, causal profile, planner · `tune.py` profile→plan→verify ·
`sim.py` offline simulator · `lanes.py`/`race.py` ToolRace presets · `app.py` dashboard · `test_*.py`

---

## 4-minute demo script

**Setup:** a live tune of `incident` run today (saved), dashboard at 125%, 🔬 AgentCoz tab open.

**0:00 – The problem (30 s).** "Two months ago I showed an agent that recovers from failure. Since then
the APIs gave us new ways to call tools: Claude can write code that calls them, and slow tools can run
async. Everyone asks *should I turn these on?* The honest answer is *it depends on your agent*, and today
nobody can tell you. So I built the thing that tells you."

**0:30 – Press "Profile, plan and verify" (live, ~1 min).** While the baseline runs: "This is our on-call
agent triaging a real-looking incident: 8 services, a slow load test, refund exposure. It runs as most
agents do today, every tool a direct call."

**1:30 – Chart 1: time spent vs critical (30 s).** "get_metrics burns 5 seconds, but only 1 of them is on
the critical path, because those calls ran in parallel. Profilers that sum time point you at the wrong thing."

**2:00 – Chart 2: causal profile (30 s).** "If I made get_metrics infinitely fast, the task gets 3% faster.
The load test and the model are the only things that matter. This is causal profiling, the Coz idea, for agents."

**2:30 – The miss, and the fix (60 s).** Saved run `tune-incident-…141415`. "The first time I ran this live,
it was wrong. It said 'turn on programmatic calling', and the agent got 10% *slower*. The trace says why:
Claude used the cheap calls to look at all 8 services, the code-execution prompt costs 3,800 tokens, and it
stopped halfway to think. So AgentCoz now measures those constants from its own miss." Then the fresh run
`…141706`: "Out of sample: predicted 30.7, measured 29.5 seconds. It now says *don't* use programmatic calling
here, make only the load test async. And watch the timeline: Claude keeps working while the test runs."

**3:15 – The 'no' case (30 s).** Switch to the *approval* agent (saved run). "Same tool on a different agent:
it says *don't*. Programmatic calling would cost 78% more for nothing, and the approval write is never
touched. A tool that only ever says *turn on the new feature* is a sales pitch. This one says no."

**3:45 – Close (15 s).** "Measure, don't guess: critical path, data flow, prediction, verification.
It's open, and it's the first experiment of the paper I'm writing."

## Credit, citation and license

AgentCoz was created by **Sanghamitra Johri**. If you use the code, the method, the results or the paper,
**you must credit the author and link to this repository.**

- **Code:** [Apache License 2.0](LICENSE). Copies and derivative works must keep the copyright notice and the
  [NOTICE](NOTICE) file, which credits the author.
- **Paper, figures, docs and experiment data** (`paper/`, `*.md`, `runs/`): [CC BY 4.0](paper/LICENSE).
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

Copyright © 2026 Sanghamitra Johri.
