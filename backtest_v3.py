"""Backtest the v3 fixes on saved live runs only (no API calls).

For each saved v2 phase: re-plan from its K profiling runs with v2 settings and with v3 settings,
and compare predicted vs measured cost under both the billed and the steady (warm-cache) cost.
In-sample: v3 was designed after seeing these runs, so this checks consistency, not generalization."""
import glob, json, statistics as st
import profiler
from workload import WORKLOADS as W

V3 = {"cost_model": "steady", "async_tool_tokens": 189, "robust_plan": True, "cost_bias": 1.0}


def with_assume(over, fn):
    saved = dict(profiler.ASSUME)
    profiler.ASSUME.update(over)
    try:
        return fn()
    finally:
        profiler.ASSUME.clear(); profiler.ASSUME.update(saved)


def phase(wk):
    d = json.load(open(sorted(glob.glob(f"runs/v2-{wk}-*.json"))[-1]))
    traces = [r["trace"] for r in d["profiling_runs"]]
    ps = profiler.build_multi(traces, W[wk].side_effects)
    v2 = with_assume({**{k: d["constants"][k] for k in d["constants"] if k in profiler.ASSUME}},
                     lambda: profiler.plan(ps, cost_budget=d["budget"]))
    calib = {k: d["constants"][k] for k in d["constants"] if k in profiler.ASSUME}
    v3 = with_assume({**calib, **V3}, lambda: profiler.plan(ps, cost_budget=d["budget"]))
    ran = d["plan"]["modes"]
    pred_ratio = with_assume({**calib, **V3}, lambda: profiler.replay_multi(ps, ran)["cost"] / profiler.replay_multi(ps, {})["cost"])
    meas_bill = [p["measured_cost_ratio"] for p in d["pairs"] if not p["outlier"]]
    meas_std = [profiler.steady_cost_of_trace(p["tuned_trace"]) / profiler.steady_cost_of_trace(p["baseline_trace"])
                for p in d["pairs"] if not p["outlier"]]
    return {"workload": wk, "plan_that_ran": ran, "measured_speedup_median": st.median(p["speedup"] for p in d["pairs"] if not p["outlier"]),
            "v2_plan": v2["modes"], "v3_plan": v3["modes"], "v3_per_profile_gain_s": v3["per_profile_gain_s"],
            "v3_rejected_not_robust": v3["rejected_not_robust"],
            "v2_predicted_cost_ratio": d["plan"]["predicted_cost_ratio"],
            "v3_predicted_cost_ratio": round(pred_ratio, 3),
            "measured_billed_cost_ratio": [round(x, 3) for x in meas_bill],
            "measured_steady_cost_ratio": [round(x, 3) for x in meas_std]}


if __name__ == "__main__":
    out = [phase("incident"), phase("ci")]
    for r in out:
        print(json.dumps(r, indent=1))
