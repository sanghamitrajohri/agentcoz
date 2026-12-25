"""AgentCoz autotuner: profile an agent, plan per-tool modes, apply them, and check the prediction live.

    python tune.py                         # incident workload, live if credentials exist
    python tune.py --workload approval     # the case where the right answer is "change almost nothing"
    python tune.py --sim                   # offline rehearsal (SIMULATED numbers)
    python tune.py --budget 0.0            # never accept a plan that is predicted to cost more
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))

import profiler  # noqa: E402
from agent import MODEL, Agent, have_credentials  # noqa: E402
from sim import SimAgent  # noqa: E402
from workload import WORKLOADS  # noqa: E402

RUNS = Path(__file__).with_name("runs")


def make_agent(live, w, modes, client, title, effort, time_scale=1.0, latency_override=None):
    if live:
        return Agent(w, modes, lane=title, title=title, effort=effort, client=client, latency_override=latency_override)
    return SimAgent(w, modes, lane=title, title=title, time_scale=time_scale, latency_override=latency_override)


def autotune(workload_key="incident", live=True, effort="low", budget=0.10, time_scale=1.0, on_stage=None,
             latency_override=None, max_rounds=2) -> dict:
    """on_stage(name, payload) is called after each stage so a UI can show progress."""
    w = WORKLOADS[workload_key]
    client = None
    if live:
        import anthropic
        client = anthropic.Anthropic(max_retries=10)
    stage = on_stage or (lambda *_: None)

    if live:
        profiler.load_calibration()  # constants measured on earlier live runs
    stage("profiling", None)
    base = make_agent(live, w, {}, client, "baseline (all direct)", effort, time_scale, latency_override).run().snapshot()
    if base["status"] != "done":
        raise RuntimeError(f"baseline run failed: {base['error']}")
    prof = profiler.build(base, w.side_effects)
    analysis = {
        "breakdown": profiler.critical_breakdown(prof),
        "causal": profiler.causal_profile(prof),
        "what_if": profiler.what_if_table(prof),
        "deps": profiler.dependency_edges(prof),
        "fast_mode": profiler.fast_mode_whatif(prof),
        "retry_waste": profiler.retry_waste_multi(prof),
    }
    measure = lambda t: {"wall": t["elapsed_s"], "requests": t["requests"],
                         "tin": t["usage"]["input"] + t["usage"]["cache_read"] + t["usage"]["cache_write"],
                         "cost": t["cost_usd"], "correct": t["grade"].get("correct")}
    base_m = measure(base)
    rounds, tuned, measured, pl = [], None, None, None
    for rnd in range(1, max_rounds + 1):
        pl = profiler.plan(prof, cost_budget=budget)
        stage("planned", {"round": rnd, "baseline": base, "analysis": analysis, "plan": pl})
        if not pl["modes"]:
            rounds.append({"round": rnd, "assumptions": dict(profiler.ASSUME), "modes": {}, "verdict": "no change pays for itself"})
            tuned = measured = None
            break
        if rounds and pl["modes"] == rounds[-1]["modes"]:
            break  # the corrected model still picks the same plan; it has been measured already
        tuned = make_agent(live, w, pl["modes"], client, f"tuned by AgentCoz (round {rnd})", effort, time_scale,
                           latency_override).run().snapshot()
        measured = measure(tuned)
        err = {k: round((pl["predicted"][k] - measured[k]) / measured[k], 3) for k in ("wall", "requests", "tin") if measured[k]}
        cal = profiler.calibrate(base, tuned)
        shift = profiler.behavior_shift(base, tuned)
        rounds.append({"round": rnd, "assumptions": dict(profiler.ASSUME), "modes": pl["modes"], "predicted": pl["predicted"],
                       "measured": measured, "error": err, "calibrated": cal, "behavior_shift": shift})
        stage("validated_round", rounds[-1])
        if abs(err.get("wall", 0)) <= 0.10 and abs(err.get("tin", 0)) <= 0.25:
            break  # the prediction held
        if live:
            profiler.save_calibration(cal)  # later plans, on any agent, start from measured constants
        else:
            profiler.ASSUME.update(cal)
    last_measured = next((r for r in reversed(rounds) if r.get("measured")), None)
    report = {
        "when": datetime.now().isoformat(timespec="seconds"), "model": MODEL, "workload": workload_key,
        "live": live, "effort": effort, "budget": budget, "assumptions": dict(profiler.ASSUME),
        "baseline": base, "tuned": tuned, "analysis": analysis, "plan": pl, "rounds": rounds,
        "config_diff": profiler.config_diff(pl["modes"]),
        "measured_baseline": base_m, "measured_tuned": measured,
        "prediction_error": rounds[-1].get("error") if rounds and rounds[-1].get("measured") else None,
        "last_measured_round": last_measured,
    }
    RUNS.mkdir(exist_ok=True)
    path = RUNS / f"tune-{workload_key}-{datetime.now():%Y%m%d-%H%M%S}{'' if live else '-sim'}.json"
    path.write_text(json.dumps(report, indent=2, default=list))
    report["path"] = str(path)
    stage("validated", report)
    return report


def print_report(r: dict):
    sim = "" if r["live"] else "   [SIMULATED: made-up model timings, do not quote]"
    print(f"\n=== AgentCoz · {r['workload']}{sim}")
    print("\nTime spent vs time that matters (critical path):")
    for row in sorted(r["analysis"]["breakdown"], key=lambda x: -x["spent_s"]):
        print(f"  {row['component']:<26} spent {row['spent_s']:6.1f}s   on critical path {row['critical_s']:6.1f}s  ({row['share_of_wall']:.0%} of wall)")
    print("\nData flow found in the trace:")
    for e in r["analysis"]["deps"] or [{"from": "-", "to": "-", "via": "none"}]:
        print(f"  {e['from']} → {e['to']}   (via {e['via']!r})")
    print("\nEvery single change, predicted:")
    for row in r["analysis"]["what_if"]:
        extra = (f"wall {row['wall_delta_s']:+.1f}s  cost {row['cost_delta_pct']:+.0f}%  requests {row['requests_delta']:+d}"
                 if "wall_delta_s" in row else "")
        print(f"  {row['tool']:<26} → {row['mode']:<6} {extra:<42} {row['verdict']}")
    rw = r["analysis"].get("retry_waste")
    if rw and rw["runs_with_retries"]:
        print(f"\nTool-contract bottleneck: {', '.join(rw['tools'])} failed and was re-called in "
              f"{rw['runs_with_retries']}/{rw['runs']} profiled runs, costing {rw['median_seconds_when_hit']:.1f}s and "
              f"{rw['median_tokens_when_hit']:,.0f} input tokens each time.\n  example: {rw['example']}\n"
              f"  fix: accept that input format, or state the format in the tool description.")
    fm = r["analysis"].get("fast_mode")
    if fm:
        print(f"\nModel lever, fast mode: wall {fm['wall_delta_s']:+.1f}s ({fm['speedup']:.2f}x) for 2x price ({fm['note']})")
    b = r["measured_baseline"]
    for rd in r.get("rounds", []):
        print(f"\n--- Round {rd['round']}  (constants: resume {rd['assumptions']['resume_s']}s, "
              f"code prompt +{rd['assumptions']['ptc_prompt_tokens']} tok, code writing +{rd['assumptions']['code_write_s']}s)")
        if not rd.get("modes"):
            print("  Plan: no change pays for itself. Leave this agent as it is.")
            continue
        print("  Plan: " + ", ".join(f"{n} → {m}" for n, m in sorted(rd["modes"].items())))
        if not rd.get("measured"):
            continue
        m, pr, err = rd["measured"], rd["predicted"], rd["error"]
        print(f"  {'':<14}{'baseline':>12}{'predicted':>12}{'measured':>12}{'error':>9}")
        for k, label, f in (("wall", "wall s", "{:.1f}"), ("requests", "requests", "{:d}"), ("tin", "input tokens", "{:,}")):
            e = err.get(k)
            print(f"  {label:<14}{f.format(b[k]):>12}{f.format(pr[k] if k == 'wall' else int(pr[k])):>12}{f.format(m[k]):>12}"
                  f"{(f'{e:+.0%}' if e is not None else ''):>9}")
        print(f"  correct answer: baseline {b['correct']}, tuned {m['correct']} · measured speedup {b['wall'] / m['wall']:.2f}× "
              f"(predicted {b['wall'] / pr['wall']:.2f}×)")
        if rd["behavior_shift"]:
            print("  ⚠ the agent changed its plan: " + ", ".join(
                f"{x['tool']} {x['baseline_calls']}→{x['tuned_calls']} calls" for x in rd["behavior_shift"]))
        if rd["calibrated"]:
            print("  measured constants: " + ", ".join(f"{k}={v}" for k, v in rd["calibrated"].items()))
    final = r["plan"]
    if final.get("robust") and final.get("rejected_not_robust"):
        print("\nRejected because they did not win in every profiled run: " + "; ".join(
            ", ".join(f"{n} → {m}" for n, m in sorted(x.items())) for x in final["rejected_not_robust"]))
    print("\nFinal recommendation: " + ("leave the agent as it is." if not final["modes"] else
          ", ".join(f"{n} → {m}" for n, m in sorted(final["modes"].items()))))
    if final["modes"]:
        print("Config change:\n" + "\n".join("  " + l for l in r["config_diff"].splitlines()))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workload", default="incident", choices=list(WORKLOADS))
    ap.add_argument("--sim", action="store_true")
    ap.add_argument("--effort", default="low", choices=["low", "medium", "high"])
    ap.add_argument("--budget", type=float, default=0.10, help="max predicted cost increase, e.g. 0.10 = +10%%")
    ap.add_argument("--rounds", type=int, default=2, help="max plan→verify rounds (each re-plans with measured constants)")
    ap.add_argument("--time-scale", type=float, default=1.0, help="sim only: scale all sleeps (0.2 = 5x faster)")
    a = ap.parse_args()
    live = not a.sim and have_credentials()
    if not a.sim and not live:
        print("No credentials (run `ant auth login` or set ANTHROPIC_API_KEY): running SIMULATED.")
    r = autotune(a.workload, live, a.effort, a.budget, a.time_scale, max_rounds=a.rounds)
    print_report(r)
    print(f"\nsaved {r['path']}")


if __name__ == "__main__":
    main()
