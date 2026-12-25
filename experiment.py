"""Repeated live runs: is AgentCoz's speedup real, and are its predictions accurate, across runs?

    python experiment.py                  # 5 baseline/tuned pairs on incident + 3 approval runs
    python experiment.py --pairs 3 --approval 0

Design:
  * baseline and tuned runs alternate (B T B T ...) so drift in API speed hits both arms equally
  * constants stay frozen at runs/calibration.json: every prediction is out-of-sample
  * each tuned run is predicted from the baseline run just before it (paired prediction error)
  * each baseline is also re-planned, to check the recommendation is stable from run to run
"""
from __future__ import annotations

import argparse
import json
import statistics as stats
import time
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))

import anthropic  # noqa: E402

import profiler  # noqa: E402
from agent import MODEL, Agent  # noqa: E402
from workload import WORKLOADS  # noqa: E402

RUNS = Path(__file__).with_name("runs")
TUNED = {"run_load_test": "async"}  # the plan AgentCoz recommended at a +25% cost budget


def tin(t):
    return t["usage"]["input"] + t["usage"]["cache_read"] + t["usage"]["cache_write"]


def summary(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return {}
    return {"n": len(xs), "mean": stats.mean(xs), "sd": stats.stdev(xs) if len(xs) > 1 else 0.0, "min": min(xs), "max": max(xs)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", type=int, default=5)
    ap.add_argument("--approval", type=int, default=3)
    ap.add_argument("--effort", default="low")
    a = ap.parse_args()

    consts = profiler.load_calibration()
    client = anthropic.Anthropic(max_retries=10)
    inc, appr = WORKLOADS["incident"], WORKLOADS["approval"]
    pairs, approvals = [], []
    t0 = time.monotonic()
    for k in range(1, a.pairs + 1):
        b = Agent(inc, {}, lane="baseline", effort=a.effort, client=client).run().snapshot()
        prof = profiler.build(b, inc.side_effects)
        pred = profiler.replay(prof, TUNED)
        plan10, plan25 = profiler.plan(prof, 0.10)["modes"], profiler.plan(prof, 0.25)["modes"]
        t = Agent(inc, TUNED, lane="tuned", effort=a.effort, client=client).run().snapshot()
        row = {"pair": k, "baseline_s": b["elapsed_s"], "tuned_s": t["elapsed_s"], "predicted_s": pred["wall"],
               "speedup": b["elapsed_s"] / t["elapsed_s"] if t["elapsed_s"] else None,
               "pred_error": (pred["wall"] - t["elapsed_s"]) / t["elapsed_s"] if t["elapsed_s"] else None,
               "baseline_tin": tin(b), "tuned_tin": tin(t), "predicted_tin": pred["tin"],
               "baseline_cost": b["cost_usd"], "tuned_cost": t["cost_usd"],
               "baseline_correct": b["grade"].get("correct"), "tuned_correct": t["grade"].get("correct"),
               "baseline_status": b["status"], "tuned_status": t["status"],
               "tuned_waited": any(s["kind"] == "hold" for s in t["spans"]),
               "plan_at_10pct": plan10, "plan_at_25pct": plan25,
               "shift": profiler.behavior_shift(b, t), "baseline": b, "tuned": t}
        pairs.append(row)
        print(f"pair {k}: baseline {b['elapsed_s']:.1f}s  tuned {t['elapsed_s']:.1f}s  predicted {pred['wall']:.1f}s  "
              f"speedup {row['speedup']:.2f}x  error {row['pred_error']:+.0%}  correct {row['baseline_correct']}/{row['tuned_correct']}  "
              f"plan@10% {plan10 or 'none'}  plan@25% {plan25 or 'none'}", flush=True)
    for k in range(1, a.approval + 1):
        b = Agent(appr, {}, lane="baseline", effort=a.effort, client=client).run().snapshot()
        modes = profiler.plan(profiler.build(b, appr.side_effects), 0.25)["modes"]
        approvals.append({"run": k, "wall_s": b["elapsed_s"], "correct": b["grade"].get("correct"), "plan": modes,
                          "cost": b["cost_usd"], "trace": b})
        print(f"approval {k}: {b['elapsed_s']:.1f}s correct {b['grade'].get('correct')} plan {modes or 'leave as is'}", flush=True)

    ok = [p for p in pairs if p["baseline_status"] == "done" and p["tuned_status"] == "done"]
    res = {
        "when": datetime.now().isoformat(timespec="seconds"), "model": MODEL, "effort": a.effort,
        "constants": consts, "tuned_modes": TUNED, "minutes": round((time.monotonic() - t0) / 60, 1),
        "summary": {
            "baseline_s": summary([p["baseline_s"] for p in ok]), "tuned_s": summary([p["tuned_s"] for p in ok]),
            "speedup": summary([p["speedup"] for p in ok]),
            "abs_pred_error": summary([abs(p["pred_error"]) for p in ok]),
            "pred_error": summary([p["pred_error"] for p in ok]),
            "tuned_faster_in": f"{sum(p['tuned_s'] < p['baseline_s'] for p in ok)}/{len(ok)}",
            "correct": f"baseline {sum(bool(p['baseline_correct']) for p in ok)}/{len(ok)}, tuned {sum(bool(p['tuned_correct']) for p in ok)}/{len(ok)}",
            "tuned_used_wait": f"{sum(p['tuned_waited'] for p in ok)}/{len(ok)}",
            "plan_at_25pct_is_async_load_test": f"{sum(p['plan_at_25pct'] == TUNED for p in ok)}/{len(ok)}",
            "plan_at_10pct": [p["plan_at_10pct"] or "none" for p in ok],
            "cost_ratio": summary([p["tuned_cost"] / p["baseline_cost"] for p in ok if p["baseline_cost"]]),
            "approval_left_alone": f"{sum(not x['plan'] for x in approvals)}/{len(approvals)}",
            "approval_correct": f"{sum(bool(x['correct']) for x in approvals)}/{len(approvals)}",
            "spend_usd": round(sum(p["baseline_cost"] + p["tuned_cost"] for p in pairs) + sum(x["cost"] for x in approvals), 3),
        },
        "pairs": pairs, "approvals": approvals,
    }
    RUNS.mkdir(exist_ok=True)
    path = RUNS / f"experiment-{datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(res, indent=2, default=list))
    print("\nSUMMARY")
    for k, v in res["summary"].items():
        if isinstance(v, dict) and v:
            print(f"  {k:<34} mean {v['mean']:.3f}  sd {v['sd']:.3f}  min {v['min']:.3f}  max {v['max']:.3f}  (n={v['n']})")
        else:
            print(f"  {k:<34} {v}")
    print(f"\nsaved {path}")


if __name__ == "__main__":
    main()
