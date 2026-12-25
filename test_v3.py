"""v3 fixes: steady-state cost, robust planning, error-retry detection. Offline, no API calls."""
import profiler


def span(kind, start, end, **kw):
    return {"kind": kind, "start": start, "end": end, **kw}


def test_steady_cost_ignores_cache_luck():
    # same token sequence -> same cost, whatever the bill said; growth is priced as cache writes
    seq = [(1000, 50), (3000, 50), (3100, 50)]
    c = profiler.steady_cost(seq)
    expect = (1000 * 0.2 + 1000 * 0.2 + 2000 * 5.0 + 3000 * 0.2 + 100 * 5.0) / 1e6 + 150 * 20 / 1e6
    assert abs(c - expect) < 1e-12
    trace = {"spans": [span("model", 0, 1, tokens_in=1000, tokens_out=50, cost=0.9),
                       span("model", 2, 3, tokens_in=3000, tokens_out=50, cost=0.0),
                       span("model", 4, 5, tokens_in=3100, tokens_out=50, cost=0.0)]}
    assert abs(profiler.steady_cost_of_trace(trace) - expect) < 1e-12


def _trace(slow_issued_last: bool):
    """A slow tool either has independent work after it (async can help) or is issued last (it can't)."""
    sp = [span("model", 0, 1, tokens_in=1000, tokens_out=50, cost=0.01)]
    if slow_issued_last:
        sp += [span("tool", 1, 2, name="a", args={}, issued=1, consumed=2, result="x", mode="direct"),
               span("model", 2, 3, tokens_in=1100, tokens_out=50, cost=0.01),
               span("tool", 3, 13, name="slow", args={}, issued=2, consumed=3, result="y", mode="direct"),
               span("model", 13, 14, tokens_in=1200, tokens_out=50, cost=0.01)]
        end = 14
    else:
        sp += [span("tool", 1, 11, name="slow", args={}, issued=1, consumed=3, result="y", mode="direct"),
               span("tool", 1, 2, name="a", args={}, issued=1, consumed=2, result="x", mode="direct"),
               span("model", 11, 12, tokens_in=1100, tokens_out=50, cost=0.01),
               span("tool", 12, 13, name="b", args={"v": "xxx"}, issued=2, consumed=3, result="z", mode="direct"),
               span("model", 13, 14, tokens_in=1200, tokens_out=50, cost=0.01)]
        end = 14
    return {"spans": sp, "elapsed_s": end}


def test_robust_plan_needs_a_win_in_every_profile(monkeypatch):
    for k, v in {"cost_model": "steady", "robust_plan": False, "async_tool_tokens": 0,
                 "wait_turn_frac": 0.0, "max_code_chain": 1, "code_write_s": 50.0}.items():
        monkeypatch.setitem(profiler.ASSUME, k, v)
    ps = [profiler.build(_trace(False)), profiler.build(_trace(False)), profiler.build(_trace(True))]
    median_plan = profiler.plan(ps, cost_budget=1.0)
    assert median_plan["modes"].get("slow") == "async"           # 2 of 3 profiles like it: the median says go
    monkeypatch.setitem(profiler.ASSUME, "robust_plan", True)
    robust = profiler.plan(ps, cost_budget=1.0)
    assert robust["modes"] == {} and robust["rejected_not_robust"]  # one profile gains nothing: leave it alone
    agree = profiler.plan([profiler.build(_trace(False))] * 3, cost_budget=1.0)
    assert agree["modes"].get("slow") == "async"                # all profiles agree: still recommended


def test_retry_waste_finds_wrong_format_retries():
    t = {"elapsed_s": 6, "spans": [
        span("model", 0, 1, tokens_in=1000, tokens_out=50, cost=0.01),
        span("tool", 1, 1.5, name="hist", args={"t": "path/x::x"}, issued=1, consumed=2, result="Error: unknown test"),
        span("model", 1.5, 3, tokens_in=2000, tokens_out=50, cost=0.01),
        span("tool", 3, 3.5, name="hist", args={"t": "x"}, issued=2, consumed=3, result='{"ok": 1}'),
        span("model", 3.5, 6, tokens_in=3000, tokens_out=50, cost=0.01)]}
    w = profiler.retry_waste(profiler.build(t))
    assert w["rounds"] == 1 and w["detail"][0]["request"] == 2 and w["detail"][0]["tools"] == ["hist"]
    assert abs(w["seconds"] - 2.0) < 1e-9 and w["tokens_in"] == 2000
    clean = profiler.build({"elapsed_s": 6, "spans": [s for s in t["spans"] if not s.get("result", "").startswith("Error")]})
    assert profiler.retry_waste(clean)["rounds"] == 0
