# AgentCoz: project archive

A complete record of what was built, every experiment that was run, and what each one showed,
failures included. Written 25 Dec 2026. All runs used `claude-opus-5-5` at low effort.

**Status:** the optimizer works on the agents it was designed on, and it made one never-seen agent
1.29× faster in every run with correct answers. It has not yet passed a full held-out evaluation:
its time prediction on that agent was 11.4% off against a 10% limit, and the second held-out
workflow has not been run.

---

## 1. The problem

An AI agent spends most of its time on round trips: the model asks for a tool, waits, reads the
result and asks again. The Claude API offers two newer ways to call tools:

- **Programmatic calling:** Claude writes code that calls several tools, so their results need not
  pass through its context.
- **Async tools:** a slow tool runs in the background while Claude keeps working (the `wait` tool).

Neither always helps. Programmatic calling adds a code-writing step and prompt tokens. An async tool
only helps when Claude has independent work to do while it runs. Choosing wrong makes an agent
slower and more expensive, and no existing tool tells a developer which tools to change.

## 2. What AgentCoz does

For a given agent, AgentCoz:

1. **Records** several normal runs (requests, tool calls, timings, tokens, cost).
2. **Finds the critical path**: the steps the total time waits on.
3. **Infers data flow**: a tool depends on another if one of its argument values appears in the
   other's result (for example the release version `v4.2.0` feeding the load test).
4. **Replays** each recorded run under every combination of per-tool modes (direct, from code,
   async) and predicts wall time, requests, tokens and cost.
5. **Plans**: picks the fastest combination within a cost budget (+10% by default) that wins in
   every recorded run. Tools with side effects are never changed.
6. **Verifies** the plan with live runs and compares predicted with measured.
7. **Learns** from misses: measures the overheads behind a wrong prediction and saves them as a new
   calibration version.
8. **Flags tool bugs**: calls that fail and force Claude to retry, with their cost.

## 3. How it differs from existing work

Searched 21 Dec 2026. Agent observability tools and critical-path profilers (Berkeley's Agency,
toolgraph-profiler, agent-trace) show where time goes. Speculative tool calling (spec-PTC) applies one
latency trick everywhere. Tool-description optimizers (AT-AT) tune wording. Coz does causal profiling
for ordinary programs. None was found that chooses each tool's execution mode from a trace, predicts
the effect and verifies it live. The building blocks (critical path, replay, virtual speedups) are
known; their combination for LLM tool execution modes is the contribution.

## 4. Code

| File | Role |
|---|---|
| `agent.py` | Live agent loop with per-tool modes (direct, programmatic via `allowed_callers`, async via `wait`) and full tracing |
| `profiler.py` | Trace model, critical path, data flow, replay, causal profile, planner, steady-state cost, retry detection, calibration |
| `outliers.py` | Outlier policy v1: latency spikes, robust traces, the two reporting views |
| `workload.py`, `world.py` | Incident and approval agents; registry (`ci`, `ci_fixed`) |
| `workload_ci.py` | CI-triage agent, the v2 unseen workflow (frozen) |
| `workloads_heldout.py` | Refund and pipeline agents, the v3 held-out workflows (frozen) |
| `tune.py` | Profile → plan → verify → calibrate loop (terminal) |
| `experiment.py`, `evaluate.py`, `evaluate_v3.py` | Repeat-run experiment, protocol v2 harness, protocol v3 harness |
| `backtest_v3.py` | Offline check of the v3 fixes against saved runs |
| `app.py` | Live dashboard: tune an agent, ToolRace presets, saved runs |
| `demo.py` | Explainer for a general audience, built only from saved runs |
| `walkthrough.py` | Live code walkthrough: each step's real source beside its output; live or replayed agent runs |
| `viz.py` | Timeline drawing shared by the two pages |
| `paper/` | Research-paper write-up (`agentcoz.pdf`), rebuilt from saved runs by `make_figures.py` and `build_tex.py` (LaTeX, via tectonic) |
| `sim.py`, `lanes.py`, `race.py` | Offline simulator (rehearsal only) and the ToolRace presets |
| `test_*.py` | 25 offline tests |

## 5. Experiments, in order

Total API spend for all experiments: about **$2.33**.

### 5.1 ToolRace (exploration)
Four fixed calling strategies raced side by side on the incident agent. Dropped as the main demo
because it only showcased existing features; kept as a tab in `app.py`.

### 5.2 First live tune: a wrong prediction (`runs/tune-incident-20261221-141415.json`)
Plan: call every tool from code. Predicted 29.0 s; measured 37.0 s against a 33.3 s baseline
(0.90×, error −22%). Causes, measured from the run: programmatic calling added about 3,800 prompt
tokens per request and 2.7 s to write the code, and Claude split the work into two scripts. These
became calibration v1 (`runs/calibration.json`). The re-planned run
(`tune-incident-20261221-141706.json`) chose only the async load test: predicted 30.7 s, measured
29.5 s against 32.3 s. Approval agent: "leave it as it is" (`tune-approval-20261221-141718.json`).

### 5.3 Repeat runs (`runs/experiment-20261221-143052.json`)
5 alternating baseline/tuned pairs, plan "load test async", constants frozen. Tuned faster in 5/5.
Pair 4's baseline hit a 28 s API delay on one request; without it, **1.08× ± 0.03**, mean prediction
error 2.6%. Approval agent: "leave it as it is" in 3/3 runs.

### 5.4 Protocol v2: robust calibration and an unseen workflow
Written and frozen before the runs (`PROTOCOL_V2.md`, `OUTLIER_POLICY.md`). Changes: plan from the
median of 3 baseline runs; outlier policy (a request is a spike if its time to first token is >3×
the normal value and >5 s over it; only the excess is removed; wrong or failed runs are never
discarded); per-request cost model with a learned bias (`cost_bias` = 0.29, Phase 0,
`runs/v2-phase0-20261221-144834.json`).

| | Incident (seen) | CI triage (unseen) |
|---|---|---|
| Plan | load test async | reproduce test async |
| Time prediction error (without outliers) | 2.4% | 14.9% |
| Speedup, without outliers | **1.07× ± 0.02** (4 pairs) | **0.89×** (5 pairs, slower) |
| Tuned faster | 4/4 | 0/5 |
| Correct, baseline / tuned | 5/5 · 5/5 | 5/5 · 5/5 |
| Billed cost ratio (mean) | 1.29 | 1.54 |
| Criteria S1 · S2 · S3 · S4 | pass · pass · **fail** · pass | **fail** · pass · **fail** · pass |

Outliers: incident pair 3 baseline (a request waited 54.6 s against a 4.2 s norm). CI: none.
Files: `runs/v2-incident-20261221-145911.json`, `runs/v2-ci-20261221-150627.json`.

### 5.5 v3: three causes found in the saved runs, and their fixes (offline, $0)
1. **The planner trusted the median.** In 2 of 3 CI profiles Claude had work left after starting the
   slow test; in the third it did not, and the median hid that. Fix: a plan must win in every
   profiled run by max(0.5 s, 2%).
2. **The cost model priced cache luck.** The bill varies up to 2× with whether the previous run left
   the prompt cache warm. Fix: price every run as a deployed agent with a warm cache, plus the 189
   tokens the `wait` tool adds to every request (identical in all 10 pairs).
3. **A tool-contract bug.** CI logs print full test ids, but `get_test_history` accepts only short
   names. Claude failed and retried in 8 of 13 runs, about 2.6 s and 13,000 input tokens each time.
   Fix: retry detection in the profiler; `ci_fixed` is the CI agent with that tool loosened.

Checked against the saved runs (`backtest_v3.py`, `runs/backtest-v3.json.txt`): the incident plan
stays; CI becomes "leave it alone"; predicted and measured steady-state cost agree within about 3%
when Claude keeps its plan. Settings: `runs/calibration-v3.json`. These fixes were designed after
seeing the CI runs, so CI no longer counts as unseen.

### 5.6 Protocol v3: held-out evaluation (`PROTOCOL_V3.md`)
Two new workflows in new domains, written after the optimizer was frozen and before it ever ran on
them. The harness refuses to start if any frozen file changed (`runs/archive/FROZEN-v3.sha256`).

**Refund agent** (`runs/v3-refund-20261221-211008.json`). Plan: run the fraud check in the background.

| | Result (5 pairs, no outliers) |
|---|---|
| Speedup | **1.29× ± 0.04** (20.0 s → 15.5 s) |
| Tuned faster | **5/5** |
| Correct, baseline / tuned | 5/5 · 5/5 |
| Steady-state cost | **+6.8%** |
| Billed cost (reported, not a criterion) | +74% |
| Time prediction error | 11.4% (predicted 13.7 s, too optimistic) |
| Criteria H1 · H2 · H3 · H4 · H5 | **fail** · pass · pass · pass · pass |

One profiling run was lost to an API timeout (300 s); under the policy it counts as a failure and
the plan used the other two. Likely cause of the optimistic prediction: the `wait` exchange takes a
full request, while the replay assumes half of one. Not changed, as the protocol requires.

**Pipeline agent:** not run yet (the session ended and the sign-in expired). When run, it is a first
run, not a re-run.

**Verdict under the rules written in advance:** not a full held-out success, because H1 failed on the
refund agent.

## 6. Limitations

- Small samples: 5 pairs per agent, one model, one effort level.
- The same author wrote the optimizer and the evaluation workflows. Mitigated by freezing workflows
  before any optimizer run and reporting every outcome; not eliminated.
- The replay assumes Claude keeps roughly the same plan when tool modes change. Live verification
  exists to catch when it does not.
- Data flow is inferred by matching values, so it can find false links; these make predictions more
  cautious.
- Tool latencies in the workloads are simulated with fixed delays; real tools vary more.

## 7. Next steps

1. Run the pipeline held-out workflow under protocol v3.
2. Model the `wait` exchange as a full request, as a new version, then test on a new held-out workflow.
3. Measure `ci` against `ci_fixed` to confirm the saving from fixing the tool contract.

## 8. Reproduce

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q                        # 25 offline tests
.venv/bin/streamlit run demo.py                      # explainer from saved runs, no API key
.venv/bin/streamlit run walkthrough.py               # code beside live output (live or replay)
ant auth login                                       # or set ANTHROPIC_API_KEY
.venv/bin/python tune.py --workload incident         # live tune (cents)
.venv/bin/python evaluate_v3.py check                # verify the frozen v3 files
.venv/bin/python evaluate_v3.py run --workload pipeline
```

## 9. Integrity

- Results written before protocol v2: checksums in `runs/archive/MANIFEST-before-v2.sha256`.
- Protocol v2 inputs: `runs/archive/FROZEN-v2-inputs.sha256`.
- Protocol v3 inputs: `runs/archive/FROZEN-v3.sha256`.
- Result files are read-only. Calibrations are versioned (`calibration.json`, `-v2`, `-v3`) and never
  overwritten.
