"""Outlier policy v1, exactly as written in OUTLIER_POLICY.md. Change the text and the code together,
and bump POLICY_VERSION."""
from __future__ import annotations

import hashlib
import statistics
from pathlib import Path

POLICY_VERSION = 1
POLICY_FILE = Path(__file__).with_name("OUTLIER_POLICY.md")
RATIO = 3.0        # Rule 1: TTFT > RATIO x reference
MIN_EXCESS_S = 5.0  # Rule 1: and TTFT - reference > MIN_EXCESS_S
MIN_SAMPLES = 3    # reference falls back to the pooled median below this many samples at a position


def policy_sha256() -> str:
    return hashlib.sha256(POLICY_FILE.read_bytes()).hexdigest()


def sampled_requests(trace: dict) -> list[dict]:
    """Model requests in order, with position, excluding container resumes (no tokens, no TTFT)."""
    models = sorted((s for s in trace["spans"] if s["kind"] == "model"), key=lambda s: s["start"])
    out = []
    for pos, s in enumerate(models, 1):
        if s.get("ttft") is None or not (s.get("tokens_in") or s.get("tokens_out")):
            continue
        out.append({"pos": pos, "ttft": s["ttft"], "dur": s["end"] - s["start"], "span": s})
    return out


def references(traces: list[dict]) -> dict:
    """Reference TTFT per position for one arm of one workload (Definitions)."""
    by_pos: dict[int, list[float]] = {}
    pooled: list[float] = []
    for t in traces:
        for r in sampled_requests(t):
            by_pos.setdefault(r["pos"], []).append(r["ttft"])
            pooled.append(r["ttft"])
    pooled_med = statistics.median(pooled) if pooled else 0.0
    return {"by_pos": {p: statistics.median(v) for p, v in by_pos.items() if len(v) >= MIN_SAMPLES},
            "pooled": pooled_med}


def ref_for(refs: dict, pos: int) -> float:
    return refs["by_pos"].get(pos, refs["pooled"])


def spikes(trace: dict, refs: dict) -> list[dict]:
    """Rule 1: requests in this run that are latency spikes."""
    out = []
    for r in sampled_requests(trace):
        ref = ref_for(refs, r["pos"])
        if r["ttft"] > RATIO * ref and r["ttft"] - ref > MIN_EXCESS_S:
            out.append({"pos": r["pos"], "ttft": round(r["ttft"], 2), "reference": round(ref, 2),
                        "excess_s": round(r["ttft"] - ref, 2)})
    return out


def is_failure(trace: dict) -> bool:
    """Rule 3: errors and wrong answers are failures, never outliers."""
    return trace.get("status") != "done" or not trace.get("grade", {}).get("correct")


def classify(traces: list[dict]) -> list[dict]:
    """Rule 2 for every run of one arm: {'outlier': bool, 'failure': bool, 'spikes': [...]}."""
    refs = references(traces)
    out = []
    for t in traces:
        sp = spikes(t, refs)
        out.append({"outlier": bool(sp), "failure": is_failure(t), "spikes": sp})
    return out


def robust_trace(trace: dict, refs: dict) -> dict:
    """Rule 6: a copy of the trace where each spiking request loses only its excess wait.
    Every other span keeps its duration and moves earlier by the time removed before it.
    Prediction input only: measured results are never altered."""
    sp = {s["pos"]: s["excess_s"] for s in spikes(trace, refs)}
    if not sp:
        return trace
    models = sorted((s for s in trace["spans"] if s["kind"] == "model"), key=lambda s: s["start"])
    cuts = [(m["start"], sp[pos], id(m)) for pos, m in enumerate(models, 1) if pos in sp]
    new_spans = []
    for s in trace["spans"]:
        shift = sum(c for t0, c, _ in cuts if s["start"] > t0 + 1e-9)  # time removed before this span began
        own = next((c for _, c, i in cuts if i == id(s)), 0.0)           # this span's own excess, if it spiked
        s2 = dict(s, start=s["start"] - shift, end=s["end"] - shift - own)
        if own:
            s2["ttft"] = (s.get("ttft") or 0.0) - own
        new_spans.append(s2)
    out = dict(trace, spans=new_spans)
    out["elapsed_s"] = trace["elapsed_s"] - sum(c for _, c, _ in cuts)
    out["robust_corrections"] = [{"pos": p, "removed_s": c} for p, c in sp.items()]
    return out


def views(rows: list[dict], key_outlier="outlier") -> dict:
    """Rule 5: the two views. Rows carry an 'outlier' flag (pair-level per Rule 4)."""
    return {"all": rows, "without_outliers": [r for r in rows if not r[key_outlier]]}
