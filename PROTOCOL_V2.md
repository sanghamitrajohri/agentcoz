# Experiment protocol v2: robust calibration and an unseen workflow

Written 21 Dec 2026, before any v2 run. Result files record this file's SHA-256 and that of
`OUTLIER_POLICY.md` (version 1). Existing results in `runs/` are read-only and checksummed in
`runs/archive/MANIFEST-before-v2.sha256`. Nothing in them is edited or deleted.

## What changes in the optimizer (v2)

1. **Multi-run robust baseline.** AgentCoz profiles K = 3 baseline runs instead of one. Spiking requests
   are corrected per `OUTLIER_POLICY.md` Rule 6. Every prediction is the **median** over the K profiles,
   and the planner optimizes that median.
2. **Empirical cost model.** Each request's input cost is priced at that request's own measured
   $/input-token (which captures caching), not a run-wide blend. Added exchanges (`wait`) are priced at
   the median measured price of non-first requests. A learned correction `cost_bias` scales the predicted
   **change** in cost. It is fitted once, in Phase 0, as the median of measured Δcost / predicted Δcost.
3. **Versioned calibration.** Calibrations are written as new files (`runs/calibration-v2.json`, …) with
   provenance. v1 (`runs/calibration.json`) is never modified.

## Phases

**Phase 0: cost calibration, no API calls.** Source: `runs/experiment-20261221-143052.json`, pairs that
are not outliers under policy v1. Policy v1 is applied retroactively here and reported as such. Output:
`runs/calibration-v2.json` = v1 timing constants + `cost_bias`. **Constants are frozen from here on.**
No calibration update happens in Phases 1–2.

**Phase 1: incident workflow, regression check.** K = 3 baseline runs → robust profile → plan at the
default cost budget (+10%) → N = 5 alternating baseline/tuned pairs. If the plan is "no change", the
N pairs are baseline/baseline and only the prediction of "no gain" is evaluated.

**Phase 2: unseen workflow (`ci`, CI failure triage).** Defined in `workload_ci.py` and frozen by SHA-256
before its first run. The optimizer was never run on it, and no parameter is set for it: same frozen
constants, same default budget (+10%), same K and N, same code path as Phase 1.

## Metrics (each reported with all runs and without outlier runs, with n)

- **Prediction error (primary)**: (predicted wall − measured tuned wall) / measured, where predicted is
  the single multi-profile prediction made **before** any tuned run. Reported as mean and max |error|.
- Speedup per pair (baseline wall / tuned wall): mean, sd, min, max; pairs where tuned was faster.
- Cost: measured tuned/baseline cost ratio vs predicted ratio.
- Correctness: baseline and tuned, x/n (failures included in both views).
- Behavior shift (calls per tool, baseline vs tuned) and use of `wait`.

## Success criteria, stated in advance

- S1: mean |prediction error| on wall clock ≤ 10%, in the view without outliers, in each phase.
- S2: tuned correctness ≥ baseline correctness.
- S3: measured tuned cost ratio ≤ 1 + budget (1.10), without outliers.
- S4 (Phase 2): the plan is produced with no manual parameter change (checked: constants file hash is
  the same at plan time as after Phase 0).

A failed criterion is reported as failed. There are no re-runs to replace unfavorable results. If a run
is lost to an infrastructure error (an exception before the agent answers), it is a failure under
policy Rule 3 and is reported.
