"""Tests for v2: outlier policy, robust multi-run profiling, empirical cost model, versioned calibration."""
from __future__ import annotations

import json

import pytest

import outliers
import profiler


def run(ttfts, durs=None, correct=True, status="done", tool_after=None):
    """A chain of model requests (each 'dur' long, with 'ttft'), 1 s tool between requests."""
    durs = durs or [t + 1.0 for t in ttfts]
    spans, t = [], 0.0
    for k, (tt, d) in enumerate(zip(ttfts, durs), 1):
        spans.append({"kind": "model", "label": f"request {k}", "req": k, "start": t, "end": t + d, "ttft": tt,
                      "tokens_in": 1000 * k, "tokens_out": 50, "cost": 1000 * k * 1e-6 + 50 * 2e-5})
        t += d
        if k < len(ttfts):
            spans.append({"kind": "tool", "label": "x", "name": "x", "args": {}, "issued": k, "consumed": k + 1,
                          "start": t, "end": t + 1.0, "result": "r", "mode": "direct"})
            t += 1.0
    return {"spans": spans, "elapsed_s": t, "status": status, "grade": {"correct": correct}}


# --- outlier policy ---------------------------------------------------------------------------
def test_spike_needs_both_ratio_and_absolute_excess():
    normal = [run([1.0, 1.0, 4.4]) for _ in range(4)]
    spiky = run([1.0, 1.0, 28.4])
    small = run([0.3, 1.0, 4.4])
    fast_jitter = run([1.0, 3.5, 4.4])  # 3.5x the reference but only +2.5 s: not a spike
    flags = outliers.classify(normal + [spiky, small, fast_jitter])
    assert [f["outlier"] for f in flags] == [False] * 4 + [True, False, False]
    assert flags[4]["spikes"][0]["pos"] == 3 and flags[4]["spikes"][0]["reference"] == pytest.approx(4.4)


def test_failures_are_never_outliers():
    flags = outliers.classify([run([1, 1, 4]) for _ in range(3)] + [run([1, 1, 4], correct=False), run([1, 1, 4], status="error")])
    assert [f["failure"] for f in flags] == [False, False, False, True, True]
    assert not any(f["outlier"] for f in flags)


def test_reference_falls_back_to_pooled_median_with_few_samples():
    refs = outliers.references([run([1.0, 2.0]), run([1.0, 2.0])])  # only 2 samples per position
    assert refs["by_pos"] == {} and refs["pooled"] == pytest.approx(1.5)


def test_robust_trace_removes_only_the_excess_wait():
    traces = [run([1.0, 1.0, 4.4]) for _ in range(4)] + [run([1.0, 1.0, 28.4])]
    refs = outliers.references(traces)
    fixed = outliers.robust_trace(traces[-1], refs)
    models = [s for s in fixed["spans"] if s["kind"] == "model"]
    assert models[2]["ttft"] == pytest.approx(4.4)
    assert models[2]["end"] - models[2]["start"] == pytest.approx(5.4)   # 29.4 - 24.0 excess
    tools = [s for s in fixed["spans"] if s["kind"] == "tool"]
    assert all(t["end"] - t["start"] == pytest.approx(1.0) for t in tools)  # other spans keep their durations
    assert fixed["elapsed_s"] == pytest.approx(traces[-1]["elapsed_s"] - 24.0)
    assert traces[-1]["spans"][-1]["ttft"] == 28.4  # the measured trace is untouched


def test_multi_profile_prediction_ignores_one_spike():
    traces = [run([1.0, 1.0, 4.4]) for _ in range(2)] + [run([1.0, 1.0, 28.4])]
    naive = profiler.replay_multi([profiler.build(t) for t in traces], {})
    robust = profiler.replay_multi(profiler.build_multi(traces), {})
    single_spiky = profiler.replay(profiler.build(traces[-1]), {})
    assert single_spiky["wall"] > 30 and robust["wall"] == pytest.approx(naive["wall"])  # median already robust
    assert robust["wall"] == pytest.approx(traces[0]["elapsed_s"])


# --- empirical cost model -----------------------------------------------------------------------
def test_replay_reproduces_measured_baseline_cost():
    t = run([1.0, 1.0, 2.0])
    p = profiler.build(t)
    assert profiler.replay(p, {})["cost"] == pytest.approx(sum(s.get("cost", 0) for s in t["spans"]))


def test_cost_bias_scales_only_the_change(monkeypatch):
    t = run([1.0, 1.0, 2.0])
    t["spans"][1]["end"] = t["spans"][1]["start"] + 10  # spans: m1, tool1, m2, tool2, m3 -> make tool1 slow (10 s)
    for s in t["spans"][2:]:
        s["start"] += 9; s["end"] += 9
    p = profiler.build(t)
    base = profiler.replay(p, {})["cost"]
    monkeypatch.setitem(profiler.ASSUME, "cost_bias", 1.0)
    full = profiler.replay(p, {"x": "async"})["cost"]
    monkeypatch.setitem(profiler.ASSUME, "cost_bias", 0.5)
    half = profiler.replay(p, {"x": "async"})["cost"]
    assert full > base  # the extra wait exchange costs something
    assert half - base == pytest.approx((full - base) * 0.5)


# --- versioned calibration -----------------------------------------------------------------------
def test_calibration_versions_never_overwrite(tmp_path, monkeypatch):
    v1 = tmp_path / "calibration.json"
    v1.write_text(json.dumps({"resume_s": 0.77}))
    monkeypatch.setattr(profiler, "CALIBRATION", v1)
    monkeypatch.setattr(profiler, "ASSUME", dict(profiler.ASSUME))
    a = profiler.save_calibration({"cost_bias": 0.3}, {"source": "test"})
    b = profiler.save_calibration({"cost_bias": 0.4}, {"source": "test2"})
    assert a.name == "calibration-v2.json" and b.name == "calibration-v3.json"
    assert json.loads(v1.read_text()) == {"resume_s": 0.77}
    assert json.loads(a.read_text())["constants"]["cost_bias"] == 0.3
    assert json.loads(b.read_text())["previous"] == "calibration-v2.json"
    assert profiler.load_calibration()["cost_bias"] == 0.4 and profiler.ASSUME["resume_s"] == 0.77
