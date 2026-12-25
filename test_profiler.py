"""Profiler tests on hand-built traces whose right answers can be worked out by hand."""
from __future__ import annotations

import pytest

import profiler
from agent import Agent
from workload import APPROVAL


def m(req, start, end, tin=1000, tout=100):
    return {"kind": "model", "label": f"request {req}", "req": req, "start": start, "end": end, "ttft": 0.5,
            "tokens_in": tin, "tokens_out": tout, "cost": tin * 4e-6 + tout * 2e-5}


def tool(name, issued, consumed, start, end, args=None, result=""):
    return {"kind": "tool", "label": name, "name": name, "args": args or {}, "issued": issued, "consumed": consumed,
            "start": start, "end": end, "result": result, "mode": "direct"}


@pytest.fixture
def trace():
    # R1 → A (1s) → R2 issues slow B (10s, needs A's "x-123") and C (1s) → R3 issues D (needs C's "batch-9") → R4 final
    big = "y" * 4000  # ~1000 tokens
    return {"elapsed_s": 20.0, "spans": [
        m(1, 0, 2, tin=1000), tool("A", 1, 2, 2, 3, result='{"id": "x-123"} ' + big),
        m(2, 3, 5, tin=2000), tool("B", 2, 3, 5, 15, args={"id": "x-123"}, result="ok"),
        tool("C", 2, 3, 5, 6, args={"svc": "pay"}, result='{"batch": "batch-9"}'),
        m(3, 15, 17, tin=2100), tool("D", 3, 4, 17, 18, args={"batch": "batch-9"}, result="$1"),
        m(4, 18, 20, tin=2200)]}


def test_dataflow_and_critical_path(trace):
    p = profiler.build(trace)
    edges = {(e["from"], e["to"]) for e in profiler.dependency_edges(p)}
    assert edges == {("A", "B"), ("C", "D")}
    crit = {r["component"]: r["critical_s"] for r in profiler.critical_breakdown(p)}
    assert crit["B"] == 10 and crit["C"] == 0  # C ran beside B: time spent, but never on the critical path


def test_replay_baseline_reproduces_wall(trace):
    assert profiler.replay(profiler.build(trace), {})["wall"] == pytest.approx(20.0)


def test_async_overlaps_independent_work(trace):
    p = profiler.build(trace)
    r = profiler.replay(p, {"B": "async"})
    # R3 no longer waits for B: starts at 6, D done at 9; R4 needs B (done at 15) → one wait exchange, R4 15-17
    assert r["wall"] == pytest.approx(17.0)
    assert r["waits"] == 1 and r["requests"] == 5


def test_code_merges_turns_and_drops_tokens(trace):
    p = profiler.build(trace)
    base = profiler.replay(p, {})
    r = profiler.replay(p, {n: "code" for n in "ABCD"})
    assert r["sampled"] < base["sampled"]          # R2 and R3 become container resumes
    assert r["tin"] < base["tin"]                   # A's big result stays out of the context


def test_causal_profile_finds_what_matters(trace):
    prof = {(c["component"], c["speedup"]): c["task_speedup"] for c in profiler.causal_profile(profiler.build(trace))}
    assert prof[("B", 0.5)] > 0.2      # halving B saves 5 of 20 s
    assert prof[("C", 0.5)] == 0.0     # halving C saves nothing: never critical


def test_side_effects_never_changed(trace):
    p = profiler.build(trace, side_effects={"B"})
    assert "B" not in profiler.plan(p)["modes"]
    assert all(r["verdict"] == "blocked: side effect" for r in profiler.what_if_table(p) if r["tool"] == "B")


def test_no_change_when_nothing_pays():
    t = {"elapsed_s": 6.6, "spans": [m(1, 0, 2), tool("get", 1, 2, 2, 2.3, result="a"), m(2, 2.3, 4.3),
                                     tool("put", 2, 3, 4.3, 4.6, args={"x": "abc"}), m(3, 4.6, 6.6)]}
    assert profiler.plan(profiler.build(t, side_effects={"put"}))["modes"] == {}


def test_agent_refuses_unsafe_modes():
    with pytest.raises(ValueError):
        Agent(APPROVAL, {"post_approval": "async"})
