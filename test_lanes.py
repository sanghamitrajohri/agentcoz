"""Offline tests of the live agent loop against a fake client that returns documented response shapes.

    .venv/bin/python -m pytest -q
"""
from __future__ import annotations

import copy
from types import SimpleNamespace as NS

import lanes
import world
from workload import INCIDENT

ANSWER = "Root cause payments v4.2.0; roll back to v4.1.3 (load test p99 2390ms, no migrations)."


def usage():
    return NS(input_tokens=100, output_tokens=20, cache_read_input_tokens=0, cache_creation_input_tokens=0, speed="standard")


def msg(content, stop, container=None):
    return NS(content=content, stop_reason=stop, usage=usage(), container=NS(id=container) if container else None)


def tool_use(id_, name, input_, caller="direct", tool_id=None):
    c = NS(type="direct") if caller == "direct" else NS(type="code_execution_20260120", tool_id=tool_id)
    return NS(type="tool_use", id=id_, name=name, input=input_, caller=c)


text = lambda t: NS(type="text", text=t)
server = lambda id_: NS(type="server_tool_use", id=id_, name="code_execution", input={"code": "..."})


class FakeStream:
    def __init__(self, m): self.m = m
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def __iter__(self): yield NS(type="content_block_delta")
    def get_final_message(self): return self.m


class FakeClient:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []
        self.beta = NS(messages=NS(stream=self._stream))

    def _stream(self, **kw):
        self.calls.append(copy.deepcopy(kw))
        return FakeStream(self.responses.pop(0))


def fast_world(monkeypatch):
    monkeypatch.setattr(INCIDENT, "latency", {k: 0.01 for k in INCIDENT.latency})


def test_classic_sends_one_call_per_turn(monkeypatch):
    fast_world(monkeypatch)
    fc = FakeClient([msg([tool_use("t1", "list_services", {})], "tool_use"), msg([text(ANSWER)], "end_turn")])
    t = lanes.Lane("classic", client=fc).run()
    assert t.status == "done" and t.grade["correct"]
    assert fc.calls[0]["tool_choice"] == {"type": "auto", "disable_parallel_tool_use": True}
    assert not any(d.get("type") == "wait_20261101" for d in fc.calls[0]["tools"])
    assert fc.calls[1]["messages"][-1]["content"][0]["tool_use_id"] == "t1"
    assert fc.calls[0]["fallbacks"] == "default" and lanes.FALLBACK_BETA in fc.calls[0]["betas"]


def test_ptc_async_full_flow(monkeypatch):
    fast_world(monkeypatch)
    fc = FakeClient([
        # 1: Claude's code calls get_metrics twice (programmatic, run concurrently)
        msg([server("srv1"), tool_use("p1", "get_metrics", {"service": "payments"}, "code", "srv1"),
             tool_use("p2", "get_metrics", {"service": "checkout"}, "code", "srv1")], "tool_use", container="C1"),
        # 2: a direct call to the slow tool, answered 'running'
        msg([tool_use("d1", "run_load_test", {"service": "payments", "version": "v4.2.0"})], "tool_use", container="C1"),
        # 3: nothing left to do: wait (we hold it until the load test finishes)
        msg([tool_use("w1", "wait", {"timeout_seconds": 30})], "tool_use", container="C1"),
        # 4: final report
        msg([text(ANSWER)], "end_turn", container="C1"),
    ])
    lane = lanes.Lane("ptc_async", client=fc, load_test_s=0.3)
    t = lane.run()
    assert t.status == "done", t.error
    assert t.grade["correct"]

    tools = fc.calls[0]["tools"]
    by_name = {d.get("name"): d for d in tools}
    assert by_name["code_execution"]["type"] == "code_execution_20260521"
    assert by_name["get_metrics"]["allowed_callers"] == ["code_execution_20260120"]
    assert "allowed_callers" not in by_name["run_load_test"]          # slow tool stays direct so it can be async
    assert by_name["wait"] == {"type": "wait_20261101", "name": "wait", "max_wait_seconds": lanes.MAX_WAIT_SECONDS}
    assert "tool_choice" not in fc.calls[0]

    # 2nd request: container passed, last user message holds ONLY the two programmatic results
    assert fc.calls[1]["container"] == "C1"
    last = fc.calls[1]["messages"][-1]["content"]
    assert {b["tool_use_id"] for b in last} == {"p1", "p2"} and all(b["type"] == "tool_result" for b in last)

    # 3rd request: the load test answered with a running result
    r = fc.calls[2]["messages"][-1]["content"]
    assert r[0]["tool_use_id"] == "d1" and r[0]["status"] == "running"

    # 4th request: wait answered with 'A result arrived.' and the late final result in the same message
    r = {b["tool_use_id"]: b for b in fc.calls[3]["messages"][-1]["content"]}
    assert r["w1"]["content"] == "A result arrived."
    assert "status" not in r["d1"] and "REGRESSION" in r["d1"]["content"]

    kinds = {s["kind"] for s in t.spans}
    assert {"model", "code_tool", "async_tool", "hold"} <= kinds
    assert all(s["end"] is not None for s in t.spans)


def test_end_turn_while_running_waits_for_late_result(monkeypatch):
    fast_world(monkeypatch)
    fc = FakeClient([
        msg([tool_use("d1", "run_load_test", {"service": "payments", "version": "v4.2.0"})], "tool_use"),
        msg([text("Load test is running; I'll report when it finishes.")], "end_turn"),
        msg([text(ANSWER)], "end_turn"),
    ])
    t = lanes.Lane("ptc_async", client=fc, load_test_s=0.2).run()
    assert t.status == "done" and t.answer == ANSWER
    late = fc.calls[2]["messages"][-1]
    assert late["role"] == "user" and late["content"][0]["tool_use_id"] == "d1"


def test_pause_turn_resends_without_user_message(monkeypatch):
    fast_world(monkeypatch)
    fc = FakeClient([msg([server("srv1")], "pause_turn", container="C9"), msg([text(ANSWER)], "end_turn")])
    t = lanes.Lane("ptc", client=fc).run()
    assert t.status == "done"
    assert fc.calls[1]["messages"][-1]["role"] == "assistant" and fc.calls[1]["container"] == "C9"


def test_tool_error_goes_back_to_claude(monkeypatch):
    fast_world(monkeypatch)
    fc = FakeClient([msg([tool_use("t1", "get_metrics", {"service": "nope"})], "tool_use"), msg([text(ANSWER)], "end_turn")])
    t = lanes.Lane("parallel", client=fc).run()
    b = fc.calls[1]["messages"][-1]["content"][0]
    assert t.status == "done" and b["is_error"] and "unknown service" in b["content"]


def test_grader():
    assert world.grade(ANSWER)["correct"]
    assert not world.grade("It was inventory v2.9.1")["correct"]
