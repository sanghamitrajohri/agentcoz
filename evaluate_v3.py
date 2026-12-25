"""Protocol v3 (PROTOCOL_V3.md): held-out evaluation of the revised optimizer.

    python evaluate_v3.py check                       # verify the frozen manifest; no API calls
    python evaluate_v3.py run --workload refund       # held-out workflow 1
    python evaluate_v3.py run --workload pipeline     # held-out workflow 2

Never writes a calibration. Refuses to run if any frozen file changed.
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
from evaluate import describe, tin  # noqa: E402
from workloads_heldout import HELDOUT  # noqa: E402

ROOT = Path(__file__).parent
RUNS = ROOT / "runs"
MANIFEST = RUNS / "archive" / "FROZEN-v3.sha256"
K, N, BUDGET = 3, 5, 0.10          # fixed by the protocol
NO_CHANGE_MARGIN = 1.02            # "no change" is right if the alternative's median speedup is below this
MIN_FASTER = 4                     # optimization success needs the tuned arm faster in >= 4 of 5 timed pairs


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_manifest() -> dict:
    """Every frozen file must match its recorded hash. Returns {file: sha}."""
    out = {}
    for line in MANIFEST.read_text().splitlines():
        h, name = line.split(None, 1)
        actual = sha(ROOT / name)
        if actual != h:
            raise SystemExit(f"FROZEN FILE CHANGED: {name}. Protocol v3 forbids running.")
        out[name] = h
    return out


def run_phase(workload_key: str, effort: str = "low", agent_factory=None, save: bool = True):
    frozen = check_manifest()
    w = HELDOUT[workload_key]
    consts = profiler.load_calibration()
    cal_file, cal_sha = profiler.active_calibration_file().name, profiler.calibration_sha256()
    if agent_factory is None:
        import anthropic
        from agent import Agent
        client = anthropic.Anthropic(max_retries=10)
        agent_factory = lambda modes, lane: Agent(w, modes, lane=lane, effort=effort, client=client)
    t0 = time.monotonic()
    log = lambda m: print(f"[{(time.monotonic() - t0) / 60:4.1f} min] {m}", flush=True)

    prof_runs = []
    for k in range(K):
        t = agent_factory({}, "profile").run().snapshot()
        prof_runs.append(t)
        log(f"profile baseline {k + 1}/{K}: {t['elapsed_s']:.1f}s status {t['status']} correct {t['grade'].get('correct')}")
    usable = [t for t in prof_runs if not outliers.is_failure(t)]
    if not usable:
        raise SystemExit("all profiling runs failed; nothing to plan from")
    profs = profiler.build_multi(usable, w.side_effects)
    pl = profiler.plan(profs, cost_budget=BUDGET)
    modes = pl["modes"]

    # the arm under test: the plan, or (if the plan is "no change") the plan the median rule would pick
    alternative = None
    if not modes:
        saved = profiler.ASSUME["robust_plan"]
        profiler.ASSUME["robust_plan"] = False
        try:
            alt = profiler.plan(profs, cost_budget=BUDGET)
        finally:
            profiler.ASSUME["robust_plan"] = saved
        alternative = alt["modes"] or None
    arm_modes = modes or alternative or {}
    arm_pred = pl["predicted"] if modes else (alt["predicted"] if alternative else pl["predicted"])
    pred_base = pl["baseline"]
    plan_sha = profiler.calibration_sha256()
    log(f"plan (budget +{BUDGET:.0%}): {modes or 'NO CHANGE'}; per-profile gain {pl['per_profile_gain_s']} s; "
        f"predicted {pl['predicted']['wall']:.1f}s (baseline {pred_base['wall']:.1f}s)")
    if not modes:
        log(f"median-rule alternative tested against it: {alternative or 'none (nothing to test)'}")

    pairs = []
    if arm_modes:
        for k in range(N):
            b = agent_factory({}, "baseline").run().snapshot()
            t = agent_factory(arm_modes, "tuned" if modes else "alternative").run().snapshot()
            pairs.append({"pair": k + 1, "baseline": b, "tuned": t})
            log(f"pair {k + 1}/{N}: baseline {b['elapsed_s']:.1f}s ({b['status']}, correct {b['grade'].get('correct')})  "
                f"{'tuned' if modes else 'alternative'} {t['elapsed_s']:.1f}s ({t['status']}, correct {t['grade'].get('correct')})")

    base_arm = prof_runs + [p["baseline"] for p in pairs]
    bflags = outliers.classify(base_arm)
    tflags = outliers.classify([p["tuned"] for p in pairs]) if pairs else []
    prof_flags = bflags[:K]
    rows = []
    for p, bf, tf in zip(pairs, bflags[K:], tflags):
        b, t = p["baseline"], p["tuned"]
        timed = b["status"] == "done" and t["status"] == "done"
        rows.append({
            "pair": p["pair"], "outlier": bf["outlier"] or tf["outlier"], "timed": timed,
            "baseline_failure": bf["failure"], "tuned_failure": tf["failure"],
            "spikes": {"baseline": bf["spikes"], "tuned": tf["spikes"]},
            "baseline_s": b["elapsed_s"], "tuned_s": t["elapsed_s"],
            "speedup": b["elapsed_s"] / t["elapsed_s"] if timed and t["elapsed_s"] else None,
            "pred_error": (arm_pred["wall"] - t["elapsed_s"]) / t["elapsed_s"] if timed and t["elapsed_s"] else None,
            "steady_cost_ratio": profiler.steady_cost_of_trace(t) / profiler.steady_cost_of_trace(b),
            "billed_cost_ratio": t["cost_usd"] / b["cost_usd"] if b["cost_usd"] else None,
            "baseline_cost": b["cost_usd"], "tuned_cost": t["cost_usd"], "baseline_tin": tin(b), "tuned_tin": tin(t),
            "baseline_correct": bool(b["grade"].get("correct")), "tuned_correct": bool(t["grade"].get("correct")),
            "tuned_waited": any(s["kind"] == "hold" for s in t["spans"]),
            "baseline_retry_rounds": profiler.retry_waste(profiler.build(b))["rounds"],
            "tuned_retry_rounds": profiler.retry_waste(profiler.build(t))["rounds"],
            "shift": profiler.behavior_shift(b, t)})

    def metrics(rs):
        tr = [r for r in rs if r["timed"]]
        return {"n_pairs": len(rs), "n_timed": len(tr),
                "abs_pred_error": describe([abs(r["pred_error"]) for r in tr]),
                "pred_error": describe([r["pred_error"] for r in tr]),
                "speedup": describe([r["speedup"] for r in tr]),
                "faster": sum(r["tuned_s"] < r["baseline_s"] for r in tr),
                "baseline_s": describe([r["baseline_s"] for r in tr]), "tuned_s": describe([r["tuned_s"] for r in tr]),
                "steady_cost_ratio": describe([r["steady_cost_ratio"] for r in tr]),
                "billed_cost_ratio": describe([r["billed_cost_ratio"] for r in tr]),
                "correct_baseline": sum(r["baseline_correct"] for r in rs), "correct_tuned": sum(r["tuned_correct"] for r in rs)}

    v = outliers.views(rows) if rows else {"all": [], "without_outliers": []}
    m_all, m_clean = metrics(v["all"]), metrics(v["without_outliers"])
    frozen_ok = check_manifest() == frozen and plan_sha == cal_sha
    if modes:
        kind = "optimization"
        crit = {
            "H1_mean_abs_pred_error_le_10pct": bool(m_clean["abs_pred_error"].get("n")) and m_clean["abs_pred_error"]["mean"] <= 0.10,
            "H2_tuned_faster_in_ge_4_of_5_and_median_speedup_gt_1": (m_clean["faster"] >= min(MIN_FASTER, m_clean["n_timed"])
                                                                     and m_clean["n_timed"] >= 3
                                                                     and m_clean["speedup"].get("median", 0) > 1.0),
            "H3_mean_steady_cost_ratio_le_1.10": bool(m_clean["steady_cost_ratio"].get("n")) and m_clean["steady_cost_ratio"]["mean"] <= 1 + BUDGET,
            "H4_tuned_correct_ge_baseline": m_all["correct_tuned"] >= m_all["correct_baseline"],
            "H5_frozen_files_and_constants_unchanged": frozen_ok,
        }
    elif alternative:
        kind = "no_change_vs_alternative"
        crit = {
            "N1_alternative_median_speedup_lt_1.02": bool(m_clean["speedup"].get("n")) and m_clean["speedup"]["median"] < NO_CHANGE_MARGIN,
            "H5_frozen_files_and_constants_unchanged": frozen_ok,
        }
    else:
        kind = "no_change_uninformative"
        crit = {"H5_frozen_files_and_constants_unchanged": frozen_ok}
    out = {
        "when": datetime.now().isoformat(timespec="seconds"), "protocol": "v3", "workload": workload_key, "kind": kind,
        "effort": effort, "K": K, "N": N, "budget": BUDGET, "frozen": frozen,
        "calibration_file": cal_file, "calibration_sha256": cal_sha, "constants": consts,
        "plan": {"modes": modes, "predicted": pl["predicted"], "predicted_baseline": pred_base,
                 "per_profile_gain_s": pl["per_profile_gain_s"], "rejected_not_robust": pl["rejected_not_robust"],
                 "predicted_cost_ratio": pl["predicted"]["cost"] / pred_base["cost"], "searched": pl["searched"]},
        "alternative": alternative, "arm_prediction": arm_pred,
        "analysis": {"breakdown": profiler.critical_breakdown(profs), "what_if": profiler.what_if_table(profs),
                     "deps": profiler.dependency_edges(profs), "retry_waste": profiler.retry_waste_multi(profs)},
        "profiling_runs": [{"trace": t, **f} for t, f in zip(prof_runs, prof_flags)],
        "pairs": [{**r, "baseline_trace": p["baseline"], "tuned_trace": p["tuned"]} for r, p in zip(rows, pairs)],
        "metrics": {"all_runs": m_all, "without_outliers": m_clean}, "criteria": crit, "passed": all(crit.values()),
        "spend_usd": round(sum(t["cost_usd"] for t in prof_runs) + sum(r["baseline_cost"] + r["tuned_cost"] for r in rows), 4),
        "minutes": round((time.monotonic() - t0) / 60, 1),
    }
    if save:
        path = RUNS / f"v3-{workload_key}-{datetime.now():%Y%m%d-%H%M%S}.json"
        path.write_text(json.dumps(out, indent=2, default=list))
        path.chmod(0o444)
        out["path"] = path.name

    print(f"\n=== {workload_key} ({kind}): plan {modes or 'NO CHANGE'}"
          + (f" · tested arm {arm_modes} · predicted {arm_pred['wall']:.1f}s" if arm_modes else ""))
    flagged = [(r["pair"], r["spikes"]) for r in rows if r["outlier"]] + \
              [(f"profile {i + 1}", f["spikes"]) for i, f in enumerate(prof_flags) if f["outlier"]]
    print(f"outliers (policy v1): {flagged or 'none'}")
    rw = out["analysis"]["retry_waste"]
    if rw["runs_with_retries"]:
        print(f"tool-contract retries: {rw['tools']} in {rw['runs_with_retries']}/{rw['runs']} profiles, "
              f"{rw['median_seconds_when_hit']}s each")
    for name, m in (("ALL RUNS", m_all), ("WITHOUT OUTLIERS", m_clean)):
        if not m["n_pairs"]:
            continue
        print(f"\n  {name}: {m['n_pairs']} pairs, {m['n_timed']} timed")
        for key in ("abs_pred_error", "speedup", "baseline_s", "tuned_s", "steady_cost_ratio", "billed_cost_ratio"):
            d = m[key]
            if d.get("n"):
                print(f"    {key:<20} mean {d['mean']:.3f}  median {d['median']:.3f}  sd {d['sd']:.3f}  "
                      f"min {d['min']:.3f}  max {d['max']:.3f}  (n={d['n']})")
        print(f"    faster {m['faster']}/{m['n_timed']} · correct baseline {m['correct_baseline']}/{m['n_pairs']}, "
              f"tested arm {m['correct_tuned']}/{m['n_pairs']}")
    print("\n  criteria: " + ", ".join(f"{k.split('_')[0]} {'PASS' if ok else 'FAIL'}" for k, ok in crit.items()))
    print(f"  spend ${out['spend_usd']:.3f} · {out['minutes']} min" + (f" · saved {out['path']}" if save else ""))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("phase", choices=["check", "run"])
    ap.add_argument("--workload", choices=sorted(HELDOUT))
    a = ap.parse_args()
    if a.phase == "check":
        for name, h in check_manifest().items():
            print(f"OK {h[:12]} {name}")
    else:
        run_phase(a.workload)


if __name__ == "__main__":
    main()
