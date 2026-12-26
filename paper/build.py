"""Numbers for the AgentCoz paper, computed from runs/.

The PDF is typeset with LaTeX by build_tex.py:
    .venv/bin/python paper/make_figures.py && .venv/bin/python paper/build_tex.py
"""
from __future__ import annotations

import json
import statistics as st
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import profiler  # noqa: E402

RUNS = ROOT / "runs"


def load(name):
    return json.loads((RUNS / name).read_text())


def pct(x, signed=True):
    return f"{x * 100:+.1f}%" if signed else f"{x * 100:.1f}%"


def stats_for(name):
    d = load(name)
    pred = d.get("arm_prediction", d["plan"]["predicted"])["wall"]
    clean = [p for p in d["pairs"] if not p.get("outlier")]
    sp = [p["baseline_s"] / p["tuned_s"] for p in clean]
    err = [abs(pred - p["tuned_s"]) / p["tuned_s"] for p in clean]
    steady = [profiler.steady_cost_of_trace(p["tuned_trace"]) / profiler.steady_cost_of_trace(p["baseline_trace"]) - 1 for p in clean]
    billed = [p["tuned_trace"]["cost_usd"] / p["baseline_trace"]["cost_usd"] - 1 for p in clean]
    return {
        "plan": ", ".join(f"<code>{n}</code> async" if m == "async" else f"<code>{n}</code> {m}" for n, m in d["plan"]["modes"].items()),
        "n": len(d["pairs"]), "nc": len(clean),
        "sp": f"{st.mean(sp):.2f}× ± {st.stdev(sp):.2f}",
        "faster": f"{sum(p['tuned_s'] < p['baseline_s'] for p in clean)}/{len(clean)}",
        "err": pct(st.mean(err), False), "errmax": pct(max(err), False),
        "steady": pct(st.mean(steady)), "billed": pct(st.mean(billed)),
        "correct": f"{sum(bool(p['baseline_trace']['grade'].get('correct')) for p in d['pairs'])}/{len(d['pairs'])} · "
                   f"{sum(bool(p['tuned_trace']['grade'].get('correct')) for p in d['pairs'])}/{len(d['pairs'])}",
        "pred": f"{pred:.1f}", "base_pred": f"{d['plan']['predicted_baseline']['wall']:.1f}",
        "base_mean": f"{st.mean(p['baseline_s'] for p in clean):.1f}", "tuned_mean": f"{st.mean(p['tuned_s'] for p in clean):.1f}",
    }


def numbers():
    n = {}
    for key, f in (("inc", "v2-incident-20261221-145911.json"), ("ci", "v2-ci-20261221-150627.json"),
                   ("ref", "v3-refund-20261221-211008.json")):
        for k, v in stats_for(f).items():
            n[f"{key}_{k}"] = v
    first = load("tune-incident-20261221-141415.json")
    n["first_pred"] = f"{first['plan']['predicted']['wall']:.1f}"
    n["first_meas"] = f"{first['measured_tuned']['wall']:.1f}"
    n["first_base"] = f"{first['measured_baseline']['wall']:.1f}"
    e = load("experiment-20261221-143052.json")
    keep = [p for p in e["pairs"] if p["pair"] != 4]
    sp = [p["baseline_s"] / p["tuned_s"] for p in keep]
    n["v1_sp"] = f"{st.mean(sp):.2f}× ± {st.stdev(sp):.2f}"
    n["v1_err"] = pct(st.mean(abs(p["pred_error"]) for p in keep), False)
    return n


