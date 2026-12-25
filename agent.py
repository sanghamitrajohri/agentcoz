"""One live agent loop on the Messages API where each tool has its own execution mode.

    modes = {"get_metrics": "code", "run_load_test": "async", "get_deploys": "direct", ...}

  direct  ordinary JSON tool call; its result goes back to Claude
  code    programmatic tool calling: only Claude's code (code execution sandbox) calls it
  async   direct call answered `status: "running"`; the real result is sent later (wait_20261101)

Every span records the request that issued it (`issued`) and the request whose input carried its
result (`consumed`), so profiler.py can rebuild the dependency chain and replay what-ifs.
"""
from __future__ import annotations

import copy
import itertools
import os
import threading
import time
from concurrent import futures
from dataclasses import dataclass, field
from pathlib import Path

from workload import Workload

MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
CODE_EXEC = {"type": "code_execution_20260521", "name": "code_execution"}
PTC_CALLER = "code_execution_20260120"  # interchangeable with 20260521 in allowed_callers
MAX_REQUESTS = 40
MAX_WAIT_SECONDS = 120
MAX_IDLE_SECONDS = 300
PRICE = {"input": 4.00, "output": 20.00, "cache_read": 0.20, "cache_write": 5.00}  # $/MTok, opus-5-5 standard


def have_credentials() -> bool:
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    return (Path.home() / ".config" / "anthropic").exists()  # an `ant auth login` profile


@dataclass
class Trace:
    lane: str
    title: str
    simulated: bool
    modes: dict = field(default_factory=dict)
    t0: float = field(default_factory=time.monotonic)
    spans: list = field(default_factory=list)
    log: list = field(default_factory=list)
    requests: int = 0
    tool_calls: int = 0
    usage: dict = field(default_factory=lambda: {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0})
    cost_usd: float = 0.0
    status: str = "waiting"
    answer: str = ""
    grade: dict = field(default_factory=dict)
    error: str = ""
    finished_s: float | None = None
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def now(self) -> float:
        return time.monotonic() - self.t0

    def span(self, kind: str, label: str, start: float, end: float | None = None, **extra) -> dict:
        s = {"kind": kind, "label": label, "start": start, "end": end, **extra}
        with self.lock:
            self.spans.append(s)
        return s

    def say(self, line: str) -> None:
        with self.lock:
            self.log.append(f"{self.now():5.1f}s  {line}")

    def snapshot(self) -> dict:
        with self.lock:
            now = self.now()
            return {
                "lane": self.lane, "title": self.title, "simulated": self.simulated, "modes": dict(self.modes),
                "status": self.status,
                "elapsed_s": self.finished_s if self.finished_s is not None else (now if self.status == "running" else 0.0),
                "requests": self.requests, "tool_calls": self.tool_calls, "usage": dict(self.usage),
                "cost_usd": self.cost_usd, "answer": self.answer, "grade": dict(self.grade), "error": self.error,
                "log": list(self.log),
                "spans": [{**s, "end": s["end"] if s["end"] is not None else now, "open": s["end"] is None} for s in self.spans],
            }


def fmt_args(args: dict) -> str:
    return ", ".join(str(v) for v in args.values())


class Agent:
    def __init__(self, workload: Workload, modes: dict[str, str] | None = None, *, lane: str = "agent",
                 title: str = "", parallel: bool = True, effort: str = "low", fast: bool = False,
                 latency_override: dict | None = None, client=None):
        self.w = workload
        self.modes = {d["name"]: "direct" for d in workload.tool_defs}
        self.modes.update(modes or {})
        for name in workload.side_effects:  # safety rule, enforced here too
            if self.modes.get(name) != "direct":
                raise ValueError(f"{name} changes the world; it must stay direct")
        self.parallel, self.effort, self.fast = parallel, effort, fast
        self.latency_override = latency_override or {}
        self.client = client
        self.trace = Trace(lane, title or lane, simulated=False, modes=dict(self.modes))
        self.pool = futures.ThreadPoolExecutor(max_workers=16)
        self.running: dict[str, tuple[futures.Future, dict, str]] = {}
        self.job_ids = itertools.count(101)
        self.unconsumed: list[dict] = []  # tool spans whose result is in messages but not yet sent

    # --- tools --------------------------------------------------------------------------------
    def tools(self) -> list[dict]:
        defs = copy.deepcopy(self.w.tool_defs)
        for d in defs:
            if self.modes[d["name"]] == "code":
                d["allowed_callers"] = [PTC_CALLER]
            else:
                d["eager_input_streaming"] = True  # we stream; the tool functions validate their inputs
        if "code" in self.modes.values():
            defs.insert(0, dict(CODE_EXEC))
        if "async" in self.modes.values():
            defs.append({"type": "wait_20261101", "name": "wait", "max_wait_seconds": MAX_WAIT_SECONDS})
        return defs

    def _run_tool(self, name: str, args: dict) -> tuple[str, float]:
        out = self.w.call(name, args, self.latency_override)
        return out, self.trace.now()  # finish time measured where the tool finished, not when we read it

    # --- one API request ----------------------------------------------------------------------
    def request(self, messages: list, container: str | None):
        t = self.trace
        kw = dict(model=MODEL, max_tokens=16000, system=self.w.system, tools=self._tools, messages=messages,
                  output_config={"effort": self.effort}, cache_control={"type": "ephemeral"},
                  betas=[FALLBACK_BETA], fallbacks="default")
        if not self.parallel:
            kw["tool_choice"] = {"type": "auto", "disable_parallel_tool_use": True}
        if self.fast:
            kw["speed"] = "fast"
        if container:
            kw["container"] = container
        with t.lock:
            t.requests += 1
            n = t.requests
        for sp in self.unconsumed:
            sp["consumed"] = n
        self.unconsumed.clear()
        start = t.now()
        sp = t.span("model", f"request {n}", start, req=n)
        ttft = None
        with self.client.beta.messages.stream(**kw) as stream:
            for event in stream:
                if ttft is None and event.type == "content_block_delta":
                    ttft = t.now() - start
            msg = stream.get_final_message()
        sp["end"], sp["ttft"] = t.now(), ttft
        u = msg.usage
        add = {"input": u.input_tokens or 0, "output": u.output_tokens or 0,
               "cache_read": u.cache_read_input_tokens or 0, "cache_write": u.cache_creation_input_tokens or 0}
        mult = 2.0 if getattr(u, "speed", None) == "fast" else 1.0
        cost = sum(add[k] * PRICE[k] for k in add) / 1e6 * mult
        with t.lock:
            for k in add:
                t.usage[k] += add[k]
            t.cost_usd += cost
        sp["tokens_in"], sp["tokens_out"], sp["cost"] = add["input"] + add["cache_read"] + add["cache_write"], add["output"], cost
        code_runs = sum(1 for b in msg.content if b.type == "server_tool_use")
        t.say(f"🧠 request {n}: {sp['end'] - start:.1f}s (first token {ttft or 0:.1f}s), "
              f"{sp['tokens_in']:,} in / {add['output']:,} out" + (f", {code_runs} code run" if code_runs else "")
              + f" → {msg.stop_reason}")
        return msg

    # --- answering calls ----------------------------------------------------------------------
    def first_results(self, calls, issued: int) -> list[dict]:
        t = self.trace
        sync, results = [], []
        for c in calls:
            if c.name == "wait":
                continue
            programmatic = getattr(getattr(c, "caller", None), "type", "direct") != "direct"
            with t.lock:
                t.tool_calls += 1
            args = dict(c.input) if isinstance(c.input, dict) else {}
            label = f"{c.name}({fmt_args(args)})"
            meta = {"name": c.name, "args": args, "issued": issued}
            if self.modes.get(c.name) == "async" and not programmatic:
                job = f"J-{next(self.job_ids)}"
                sp = t.span("async_tool", label, t.now(), mode="async", **meta)
                self.running[c.id] = (self.pool.submit(self._run_tool, c.name, args), sp, job)
                t.say(f"⏳ {label} started as job {job}, answered 'running'; Claude keeps working")
                results.append({"type": "tool_result", "tool_use_id": c.id, "status": "running",
                                "content": f"Started job {job}. It is still running."})
                continue
            sp = t.span("code_tool" if programmatic else "tool", label, t.now(),
                        mode="code" if programmatic else "direct", **meta)
            sync.append((c, sp, self.pool.submit(self._run_tool, c.name, args), programmatic))
        for c, sp, fut, programmatic in sync:  # all calls of one response run concurrently
            try:
                (out, end), err = fut.result(), None
            except Exception as e:  # a tool's error goes back to Claude; it doesn't end the run
                out, end, err = None, t.now(), f"{type(e).__name__}: {e}"
            sp["end"] = end
            sp["result"] = out if err is None else f"Error: {err}"
            self.unconsumed.append(sp)
            t.say(f"{'🐍' if programmatic else '🔧'} {sp['label']} {sp['end'] - sp['start']:.1f}s"
                  + (" (called by Claude's code)" if programmatic else "") + (f" ERROR {err}" if err else ""))
            block = {"type": "tool_result", "tool_use_id": c.id, "content": sp["result"]}
            if err is not None:
                if "async" in self.modes.values() and not programmatic:
                    block["status"] = "failed"
                else:
                    block["is_error"] = True
            results.append(block)
        return results

    def take_finished(self, seconds: float) -> list[dict]:
        if not self.running:
            return []
        futures.wait([f for f, _, _ in self.running.values()], timeout=seconds, return_when=futures.FIRST_COMPLETED)
        out = []
        for tid, (fut, sp, job) in list(self.running.items()):
            if fut.done():
                del self.running[tid]
                err = fut.exception()
                sp["end"] = fut.result()[1] if err is None else self.trace.now()
                sp["result"] = fut.result()[0] if err is None else f"Error: {err}"
                self.unconsumed.append(sp)
                if err is None:
                    out.append({"type": "tool_result", "tool_use_id": tid, "content": f"Job {job} finished: {sp['result']}"})
                else:
                    out.append({"type": "tool_result", "tool_use_id": tid, "status": "failed", "content": f"Job {job}: {err}"})
                self.trace.say(f"✅ job {job} finished after {sp['end'] - sp['start']:.1f}s; late result sent")
        return out

    # --- the loop -------------------------------------------------------------------------------
    def run(self) -> Trace:
        t = self.trace
        if self.w.reset:
            self.w.reset()
        t.t0 = time.monotonic()
        t.status = "running"
        self._tools = self.tools()
        messages: list = [{"role": "user", "content": self.w.task}]
        last_results: dict[str, dict] = {}
        container = None

        def add_response(content):
            if content:  # leave an empty response out of messages
                messages.append({"role": "assistant", "content": content})
                last_results.clear()

        def add_results(results):
            if last_results:  # no response since our last message: merge into it, newer result wins
                messages.pop()
            for r in results:
                last_results[r["tool_use_id"]] = r
            messages.append({"role": "user", "content": list(last_results.values())})

        try:
            while True:
                if t.requests >= MAX_REQUESTS:
                    raise RuntimeError(f"gave up after {MAX_REQUESTS} requests")
                msg = self.request(messages, container)
                n = t.requests
                if getattr(msg, "container", None):
                    container = msg.container.id
                if msg.stop_reason == "refusal":
                    raise RuntimeError(f"refused: {getattr(msg, 'stop_details', None)}")
                if msg.stop_reason == "pause_turn":  # server tool paused: send it back, no new user message
                    add_response(msg.content)
                    continue
                if msg.stop_reason not in ("tool_use", "end_turn"):
                    raise RuntimeError(f"stopped early: {msg.stop_reason}")
                calls = [b for b in msg.content if b.type == "tool_use"]
                if not calls:
                    add_response(msg.content)
                    text = "\n".join(b.text for b in msg.content if b.type == "text").strip()
                    if self.running:  # Claude ended its turn while an async job runs: keep going
                        if text:
                            t.say(f"💬 interim: {text[:90]}")
                        late = self.take_finished(MAX_IDLE_SECONDS)
                        if late:
                            add_results(late)
                            continue
                    t.answer = text
                    break
                hold = bool(self.running) and all(c.name == "wait" for c in calls)
                limit = 0.0
                if hold:
                    asked = [c.input.get("timeout_seconds") for c in calls]
                    limit = min([MAX_WAIT_SECONDS, *(a for a in asked if isinstance(a, (int, float)))])
                    hs = t.span("hold", "holding Claude's wait call", t.now(), issued=n)
                    t.say("⏸️ Claude called wait: nothing left to do until the async job finishes")
                h0 = time.monotonic()
                late = self.take_finished(limit)
                held = int(time.monotonic() - h0)
                if hold:
                    hs["end"] = t.now()
                first = self.first_results(calls, issued=n)
                if any(c.name == "wait" for c in calls):
                    ans = ("A result arrived." if late else
                           f"No news. The wait ended after {held} seconds." if self.running else "No call is running.")
                    first += [{"type": "tool_result", "tool_use_id": c.id, "content": ans} for c in calls if c.name == "wait"]
                add_response(msg.content)
                add_results(first + late)
            t.grade = self.w.grade(t.answer)
            t.status = "done"
        except Exception as e:
            t.error = f"{type(e).__name__}: {e}"
            t.status = "error"
            t.say(f"❌ {t.error}")
        finally:
            t.finished_s = t.now()
            for _, sp, _ in self.running.values():
                sp["end"] = t.now()
            self.running.clear()
            self.pool.shutdown(wait=False, cancel_futures=True)
        return t
