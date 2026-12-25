# Experiment protocol v3: held-out evaluation of the revised optimizer

Written 21 Dec 2026, before any v3 run and before the optimizer (live or simulated) was run on the
held-out workflows. The files listed in `runs/archive/FROZEN-v3.sha256` are frozen: `evaluate_v3.py`
checks every hash before it starts, again at the end, and refuses to run if any changed. All earlier
results stay read-only (`runs/archive/MANIFEST-before-v2.sha256`, plus the read-only v2 files).

## The optimizer under test (frozen)

`profiler.py` with `runs/calibration-v3.json`: robust planning (a plan must win in every profiled
baseline by max(0.5 s, 2%)), steady-state (warm-cache) cost model with the measured 189-token `wait`
tool overhead, retry-waste detection, outlier policy v1 (`OUTLIER_POLICY.md`). No parameter is set
per workflow. Model `claude-opus-5-5`, effort low, cost budget +10%, K = 3 profiling runs, N = 5
alternating baseline/tested pairs.

## Held-out workflows (`workloads_heldout.py`, frozen)

- `refund`: payments support. A customer reports a double charge; the agent investigates charges and
  gateway logs, checks policy and fraud risk (slow model, 9 s) and refunds only the duplicate (write).
- `pipeline`: data platform on call. A stale revenue dashboard; the agent walks lineage, checks
  freshness, job logs and schema changes, runs a data-quality scan (slow, 12 s) and backfills only the
  failed job (write).

Both were written after the v3 optimizer was frozen. Their tools and graders were checked by calling
the Python functions directly, never through the agent or the optimizer. **Known bias:** the same
author wrote the optimizer and the workflows. Mitigations: they were frozen before any optimizer run;
latencies follow the tools' nature; every outcome is reported whichever way it goes.

## What is evaluated

1. **Plan is non-empty** (`kind = optimization`): N pairs baseline vs tuned. Criteria, in the view
   without outliers:
   - H1: mean |time prediction error| ≤ 10% (prediction made before any tuned run).
   - H2: tuned faster in ≥ 4 of 5 timed pairs (fewer if runs are untimed, at least 3 timed), and
     median speedup > 1.
   - H3: mean steady-state cost ratio ≤ 1.10. The billed cost ratio is reported too but is not a
     criterion: it depends on whether the previous run left the prompt cache warm (v3 finding).
   - H4: tuned correctness ≥ baseline correctness (all runs).
   - H5: frozen files and calibration unchanged from start to end.
2. **Plan is "no change"** and the median rule (v2 behavior) would have chosen a plan
   (`kind = no_change_vs_alternative`): N pairs baseline vs that alternative. "No change" is judged right
   if the alternative's median speedup is < 1.02 (N1), plus H5.
3. **Plan is "no change" and there is no alternative** (`kind = no_change_uninformative`): no pairs;
   reported as uninformative.

## Overall verdict, stated in advance

- **Held-out success** = every held-out workflow passes its criteria, **and** at least one of them is an
  `optimization` that passes H1–H5.
- If every decision is right but none is an optimization, the result is "decisions correct,
  optimization on held-out data not demonstrated".
- Anything else is a failure and is reported as such.

Both views (all runs, without outliers) are reported with n. A failed criterion is reported as failed.
There are no re-runs to replace unfavorable results. A run lost to an infrastructure error is a
failure under policy Rule 3.
