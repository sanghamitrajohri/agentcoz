"""Protocol v2 (PROTOCOL_V2.md), outlier policy v1 (OUTLIER_POLICY.md).

    python evaluate.py phase0                    # cost calibration from preserved results; no API calls
    python evaluate.py run --workload incident   # Phase 1
    python evaluate.py run --workload ci         # Phase 2 (unseen)

Calibration is frozen after phase0: `run` never writes a calibration.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics as stats
import time
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))

import outliers  # noqa: E402
import profiler  # noqa: E402
from agent import MODEL, Agent  # noqa: E402
from workload import WORKLOADS  # noqa: E402

ROOT = Path(__file__).parent
RUNS = ROOT / "runs"
PRESERVED = RUNS / "experiment-20261221-143052.json"
K, N, BUDGET = 3, 5, 0.10  # fixed by the protocol


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def hashes() -> dict:
    return {"OUTLIER_POLICY.md": sha(ROOT / "OUTLIER_POLICY.md"), "PROTOCOL_V2.md": sha(ROOT / "PROTOCOL_V2.md"),
            "workload_ci.py": sha(ROOT / "workload_ci.py"), "policy_version": outliers.POLICY_VERSION}


def tin(t):
    return t["usage"]["input"] + t["usage"]["cache_read"] + t["usage"]["cache_write"]


def describe(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return {"n": 0}
    return {"n": len(xs), "mean": round(stats.mean(xs), 4), "median": round(stats.median(xs), 4),
            "sd": round(stats.stdev(xs), 4) if len(xs) > 1 else 0.0, "min": round(min(xs), 4), "max": round(max(xs), 4)}


# --- Phase 0 ---------------------------------------------------------------------------------------
def phase0():
    src = json.loads(PRESERVED.read_text())
    profiler.load_calibration()
    profiler.ASSUME["cost_bias"] = 1.0  # fit the bias on the unbiased per-request price model
    modes = src["tuned_modes"]
    pairs = src["pairs"]
    bflags = outliers.classify([p["baseline"] for p in pairs])
    tflags = outliers.classify([p["tuned"] for p in pairs])
    rows = []
    for p, bf, tf in zip(pairs, bflags, tflags):
        prof = profiler.build(p["baseline"])
        pred = profiler.replay(prof, modes)
        pred_d = pred["cost"] - prof.base_cost
        meas_d = p["tuned_cost"] - p["baseline_cost"]
        rows.append({"pair": p["pair"], "outlier": bf["outlier"] or tf["outlier"], "failure": bf["failure"] or tf["failure"],
                     "spikes": {"baseline": bf["spikes"], "tuned": tf["spikes"]},
                     "predicted_delta_cost": pred_d, "measured_delta_cost": meas_d,
                     "ratio": meas_d / pred_d if pred_d > 0 else None,
                     "predicted_cost_ratio_unbiased": pred["cost"] / prof.base_cost,
                     "measured_cost_ratio": p["tuned_cost"] / p["baseline_cost"]})
    used = [r for r in rows if not r["outlier"] and not r["failure"] and r["ratio"] is not None]
    bias = min(2.0, max(0.2, stats.median(r["ratio"] for r in used))) if used else 1.0
    path = profiler.save_calibration({"cost_bias": round(bias, 4)}, {
        "phase": "0", "protocol": "PROTOCOL_V2.md", "source": PRESERVED.name, "source_sha256": sha(PRESERVED),
        "policy_applied_retroactively": True, "pairs_used": [r["pair"] for r in used],
        "pairs_excluded_as_outliers": [r["pair"] for r in rows if r["outlier"]], "hashes": hashes()})
    out = {"when": datetime.now().isoformat(timespec="seconds"), "phase": 0, "hashes": hashes(), "rows": rows,
           "cost_bias": bias, "calibration_file": path.name, "calibration_sha256": sha(path)}
    res = RUNS / f"v2-phase0-{datetime.now():%Y%m%d-%H%M%S}.json"
    res.write_text(json.dumps(out, indent=2))
    res.chmod(0o444)
    print(f"Policy v1 applied retroactively to {PRESERVED.name}:")
    for r in rows:
        print(f"  pair {r['pair']}: outlier={r['outlier']} spikes={r['spikes']['baseline'] or r['spikes']['tuned'] or '-'}  "
              f"Δcost predicted ${r['predicted_delta_cost']:.4f}  measured ${r['measured_delta_cost']:.4f}  "
              f"cost ratio predicted {r['predicted_cost_ratio_unbiased']:.3f} measured {r['measured_cost_ratio']:.3f}")
    print(f"cost_bias = median(measured Δ / predicted Δ) over pairs {[r['pair'] for r in used]} = {bias:.3f}")
    print(f"wrote {path.name} (sha256 {sha(path)[:12]}…) and {res.name}")


# --- Phases 1 and 2 --------------------------------------------------------------------------------
def run_phase(workload_key: str, effort: str = "low"):
    import anthropic
    w = WORKLOADS[workload_key]
    consts = profiler.load_calibration()
    cal_file, cal_sha = profiler.active_calibration_file().name, profiler.calibration_sha256()
    client = anthropic.Anthropic(max_retries=10)
    t0 = time.monotonic()
    log = lambda m: print(f"[{(time.monotonic() - t0) / 60:4.1f} min] {m}", flush=True)

    # profile K baselines (independent of the pair baselines below)
    prof_runs = []
    for k in range(K):
        t = Agent(w, {}, lane="profile", effort=effort, client=client).run().snapshot()
        prof_runs.append(t)
        log(f"profile baseline {k + 1}/{K}: {t['elapsed_s']:.1f}s status {t['status']} correct {t['grade'].get('correct')}")
    usable = [t for t in prof_runs if not outliers.is_failure(t)]
    if not usable:
        raise SystemExit("all profiling runs failed; nothing to plan from")
    profs = profiler.build_multi(usable, w.side_effects)
    pl = profiler.plan(profs, cost_budget=BUDGET)
    modes = pl["modes"]
    pred, pred_base = pl["predicted"], pl["baseline"]
    plan_cal_sha = profiler.calibration_sha256()
    log(f"plan (budget +{BUDGET:.0%}): {modes or 'NO CHANGE'}; predicted {pred['wall']:.1f}s "
        f"(baseline {pred_base['wall']:.1f}s), cost ratio {pred['cost'] / pred_base['cost']:.3f}")

    # N alternating pairs
    pairs = []
    for k in range(N):
        b = Agent(w, {}, lane="baseline", effort=effort, client=client).run().snapshot()
        t = Agent(w, modes, lane="tuned", effort=effort, client=client).run().snapshot()
        pairs.append({"pair": k + 1, "baseline": b, "tuned": t})
        log(f"pair {k + 1}/{N}: baseline {b['elapsed_s']:.1f}s ({b['status']}, correct {b['grade'].get('correct')})  "
            f"tuned {t['elapsed_s']:.1f}s ({t['status']}, correct {t['grade'].get('correct')})")

    # apply the outlier policy: references per arm, over every run of that arm in this phase
    base_arm = prof_runs + [p["baseline"] for p in pairs]
    bflags = outliers.classify(base_arm)
    tflags = outliers.classify([p["tuned"] for p in pairs]) if modes else bflags[K:]
    prof_flags, pair_bflags = bflags[:K], bflags[K:]
    rows = []
    for p, bf, tf in zip(pairs, pair_bflags, tflags):
        b, t = p["baseline"], p["tuned"]
        timed = b["status"] == "done" and t["status"] == "done"  # Rule 3: incomplete runs have no comparable time
        rows.append({
            "pair": p["pair"], "outlier": bf["outlier"] or tf["outlier"],
            "baseline_failure": bf["failure"], "tuned_failure": tf["failure"], "timed": timed,
            "spikes": {"baseline": bf["spikes"], "tuned": tf["spikes"]},
            "baseline_s": b["elapsed_s"], "tuned_s": t["elapsed_s"],
            "speedup": b["elapsed_s"] / t["elapsed_s"] if timed and t["elapsed_s"] else None,
            "pred_error": (pred["wall"] - t["elapsed_s"]) / t["elapsed_s"] if timed and t["elapsed_s"] else None,
            "baseline_pred_error": (pred_base["wall"] - b["elapsed_s"]) / b["elapsed_s"] if timed else None,
            "measured_cost_ratio": t["cost_usd"] / b["cost_usd"] if b["cost_usd"] else None,
            "steady_cost_ratio": profiler.steady_cost_of_trace(t) / profiler.steady_cost_of_trace(b),
            "baseline_retry_rounds": profiler.retry_waste(profiler.build(b))["rounds"],
            "tuned_retry_rounds": profiler.retry_waste(profiler.build(t))["rounds"],
            "baseline_cost": b["cost_usd"], "tuned_cost": t["cost_usd"], "baseline_tin": tin(b), "tuned_tin": tin(t),
            "baseline_correct": bool(b["grade"].get("correct")), "tuned_correct": bool(t["grade"].get("correct")),
            "tuned_waited": any(s["kind"] == "hold" for s in t["spans"]),
            "shift": profiler.behavior_shift(b, t)})

    def metrics(rs):
        tr = [r for r in rs if r["timed"]]
        return {
            "n_pairs": len(rs), "n_timed": len(tr), "n_untimed_failures": len(rs) - len(tr),
            "abs_pred_error": describe([abs(r["pred_error"]) for r in tr]),
            "pred_error": describe([r["pred_error"] for r in tr]),
            "baseline_pred_error": describe([r["baseline_pred_error"] for r in tr]),
            "speedup": describe([r["speedup"] for r in tr]),
            "tuned_faster": f"{sum(r['tuned_s'] < r['baseline_s'] for r in tr)}/{len(tr)}",
            "baseline_s": describe([r["baseline_s"] for r in tr]), "tuned_s": describe([r["tuned_s"] for r in tr]),
            "measured_cost_ratio": describe([r["measured_cost_ratio"] for r in tr]),
            "steady_cost_ratio": describe([r["steady_cost_ratio"] for r in tr if r.get("steady_cost_ratio")]),
            "correct_baseline": f"{sum(r['baseline_correct'] for r in rs)}/{len(rs)}",
            "correct_tuned": f"{sum(r['tuned_correct'] for r in rs)}/{len(rs)}",
            "tuned_used_wait": f"{sum(r['tuned_waited'] for r in rs)}/{len(rs)}" if "async" in modes.values() else "n/a",
        }

    v = outliers.views(rows)
    m_all, m_clean = metrics(v["all"]), metrics(v["without_outliers"])
    pred_cost_ratio = pred["cost"] / pred_base["cost"]
    crit = {
        "S1_mean_abs_pred_error_le_10pct_without_outliers": (m_clean["abs_pred_error"].get("mean") is not None
                                                             and m_clean["abs_pred_error"]["mean"] <= 0.10),
        "S2_tuned_correct_ge_baseline": sum(r["tuned_correct"] for r in rows) >= sum(r["baseline_correct"] for r in rows),
        "S3_measured_cost_ratio_le_budget_without_outliers": (m_clean["measured_cost_ratio"].get("mean") is not None
                                                              and m_clean["measured_cost_ratio"]["mean"] <= 1 + BUDGET),
        "S4_constants_unchanged_since_phase0": plan_cal_sha == cal_sha,
    }
    out = {
        "when": datetime.now().isoformat(timespec="seconds"), "protocol": "v2", "workload": workload_key,
        "model": MODEL, "effort": effort, "K": K, "N": N, "budget": BUDGET, "hashes": hashes(),
        "calibration_file": cal_file, "calibration_sha256": cal_sha, "constants": consts,
        "plan": {"modes": modes, "predicted": pred, "predicted_baseline": pred_base,
                 "predicted_cost_ratio": pred_cost_ratio, "steps": pl["steps"], "searched": pl["searched"]},
        "analysis": {"breakdown": profiler.critical_breakdown(profs), "what_if": profiler.what_if_table(profs),
                     "deps": profiler.dependency_edges(profs), "causal": profiler.causal_profile(profs),
                     "fast_mode": profiler.fast_mode_whatif(profs), "retry_waste": profiler.retry_waste_multi(profs)},
        "profiling_runs": [{"trace": t, **f} for t, f in zip(prof_runs, prof_flags)],
        "pairs": [{**r, "baseline_trace": p["baseline"], "tuned_trace": p["tuned"]} for r, p in zip(rows, pairs)],
        "metrics": {"all_runs": m_all, "without_outliers": m_clean}, "criteria": crit,
        "spend_usd": round(sum(t["cost_usd"] for t in prof_runs) + sum(r["baseline_cost"] + r["tuned_cost"] for r in rows), 4),
        "minutes": round((time.monotonic() - t0) / 60, 1),
    }
    path = RUNS / f"v2-{workload_key}-{datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(out, indent=2, default=list))
    path.chmod(0o444)

    print(f"\n=== {workload_key}: plan {modes or 'NO CHANGE'} · predicted {pred['wall']:.1f}s, cost ratio {pred_cost_ratio:.3f}")
    flagged = [(r["pair"], r["spikes"]) for r in rows if r["outlier"]] + \
              [(f"profile {i + 1}", f["spikes"]) for i, f in enumerate(prof_flags) if f["outlier"]]
    print(f"outliers (policy v1): {flagged or 'none'}")
    for name, m in (("ALL RUNS", m_all), ("WITHOUT OUTLIERS", m_clean)):
        print(f"\n  {name}: {m['n_pairs']} pairs, {m['n_timed']} timed")
        for key in ("abs_pred_error", "pred_error", "baseline_pred_error", "speedup", "baseline_s", "tuned_s", "measured_cost_ratio", "steady_cost_ratio"):
            d = m[key]
            if d.get("n"):
                print(f"    {key:<22} mean {d['mean']:.3f}  median {d['median']:.3f}  sd {d['sd']:.3f}  "
                      f"min {d['min']:.3f}  max {d['max']:.3f}  (n={d['n']})")
        print(f"    tuned faster {m['tuned_faster']} · correct baseline {m['correct_baseline']}, tuned {m['correct_tuned']}"
              f" · used wait {m['tuned_used_wait']}")
    print("\n  criteria: " + ", ".join(f"{k.split('_')[0]} {'PASS' if v else 'FAIL'}" for k, v in crit.items()))
    print(f"  spend ${out['spend_usd']:.3f} · {out['minutes']} min · saved {path.name}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("phase", choices=["phase0", "run"])
    ap.add_argument("--workload", default="incident", choices=["incident", "ci"])
    a = ap.parse_args()
    phase0() if a.phase == "phase0" else run_phase(a.workload)


if __name__ == "__main__":
    main()
