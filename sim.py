"""Offline, mode-aware stand-in for a live agent run. NO API CALLS; every number it makes is labeled SIMULATED.

It follows a fixed investigation plan per workload, runs the real tool functions (real latency, real
results, so data-flow inference works), and fakes the model's timing and token counts with its OWN
constants and seeded noise, deliberately different from profiler.ASSUME so that validating the
profiler against it is not circular. Use it to rehearse; quote only live numbers.
"""
from __future__ import annotations

import random
import time
from concurrent import futures

from agent import Trace, fmt_args
from workload import Workload

# Each step is one thing the model decides to do. `needs` names async tools whose result it must see first.
PLANS = {
    "incident": [
        {"calls": [("list_services", {})]},
        {"calls": [("get_metrics", {"service": s}) for s in ("checkout", "payments", "inventory", "api-gateway")]},
        {"calls": [("get_deploys", {"service": "payments"}), ("get_deploys", {"service": "inventory"})]},
        {"calls": [("run_load_test", {"service": "payments", "version": "v4.2.0"}),
                   ("check_migrations", {"service": "payments", "from_version": "v4.2.0", "to_version": "v4.1.3"}),
                   ("get_affected_orders", {"service": "payments", "since": "14:03"})]},
        {"calls": [("estimate_refund_exposure", {"batch_id": "ORD-BATCH-7731"})]},
    ],
    "approval": [
        {"calls": [("get_change_request", {"cr_id": "CR-2291"})]},
        {"calls": [("get_oncall", {"service": "payments"})]},
        {"calls": [("post_approval", {"cr_id": "CR-2291", "approver": "bob", "decision": "approve"})]},
    ],
}
ANSWERS = {
    "incident": ("Root cause: payments v4.2.0 (14:02). p99 180 → ~2400 ms; load test 2390 ms REGRESSION. "
                 "Roll back to v4.1.3 (no migrations). 1,384 orders affected, refund exposure $18,733.40. [SIMULATED]"),
    "approval": "Approved CR-2291 by bob (primary on-call, low risk). [SIMULATED]",
}

# The simulator's own world model (NOT the profiler's assumptions).
SIM = {"think_base": 1.6, "think_per_ktok": 0.12, "final_extra": 1.4, "resume": (0.35, 0.8),
       "code_overhead": (0.15, 0.40), "code_tokens": (220, 420), "ptc_prompt": 1500, "summary_frac": 0.07,
       "wait_turn": (0.6, 1.1), "noise": 0.15, "context0": 900}


class SimAgent:
    def __init__(self, workload: Workload, modes: dict[str, str] | None = None, *, lane="sim", title="",
                 parallel=True, latency_override=None, time_scale=1.0, seed=7, **_):
        self.w = workload
        self.modes = {d["name"]: "direct" for d in workload.tool_defs}
        self.modes.update(modes or {})
        for n in workload.side_effects:
            if self.modes.get(n) != "direct":
                raise ValueError(f"{n} changes the world; it must stay direct")
        self.parallel = parallel
        self.lat = dict(workload.latency, **(latency_override or {}))
        self.scale = time_scale
        self.rng = random.Random(seed)
        self.trace = Trace(lane, title or lane, simulated=True, modes=dict(self.modes))
        self.pool = futures.ThreadPoolExecutor(max_workers=16)

    def _sleep(self, s):
        time.sleep(s * self.scale)

    def _noisy(self, s):
        return s * (1 + self.rng.uniform(-SIM["noise"], SIM["noise"]))

    def _tool(self, name, args):
        self._sleep(self.lat[name])
        return self.w.funcs[name](**args), self.trace.now()

    def run(self) -> Trace:
        t, w = self.trace, self.w
        t.t0 = time.monotonic()
        t.status = "running"
        mode = lambda n: self.modes[n]
        ctx = SIM["context0"] + (SIM["ptc_prompt"] if "code" in self.modes.values() else 0)
        unconsumed, running = [], []  # running: (future, span)
        prev_code_only = False

        def request(kind, dur, tin, tout):
            t.requests += 1
            n = t.requests
            for sp in unconsumed:
                sp["consumed"] = n
            unconsumed.clear()
            sp = t.span("model", f"request {n}" + (" (resume)" if kind == "resume" else ""), t.now(), req=n)
            self._sleep(dur)
            sp["end"] = t.now()  # same clock as the tool spans, so a time_scale keeps everything consistent
            cost = tin * 2.0 / 1e6 + tout * 20.0 / 1e6  # simulated blend of cached and fresh input
            sp.update(tokens_in=tin, tokens_out=tout, cost=cost, ttft=min(0.8, dur / 2))
            t.usage["input"] += tin
            t.usage["output"] += tout
            t.cost_usd += cost
            t.say(f"🧠 request {n}{' (resume)' if kind == 'resume' else ''}: {dur:.1f}s (simulated)")
            return n

        def think(extra=0.0):
            return self._noisy(SIM["think_base"] + SIM["think_per_ktok"] * ctx / 1000 + extra)

        def settle_async(names_needed=None):
            nonlocal ctx
            pend = [(f, s) for f, s in running if names_needed is None or s["name"] in names_needed]
            if not pend:
                return
            request("sample", self._noisy(self.rng.uniform(*SIM["wait_turn"])), ctx, 40)  # Claude calls wait
            hs = t.span("hold", "holding Claude's wait call", t.now(), issued=t.requests)
            for f, s in pend:
                s["result"], s["end"] = f.result()
                unconsumed.append(s)
                running.remove((f, s))
                ctx += int(len(s["result"]) / 4)
                t.say(f"✅ {s['label']} finished; late result sent")
            hs["end"] = t.now()

        steps = []
        for st in PLANS[w.key]:
            if self.parallel:
                steps.append(st)
            else:
                steps += [{"calls": [c], "needs": st.get("needs")} for c in st["calls"]]

        for st in steps:
            if st.get("needs"):
                settle_async(set(st["needs"]))
            code_only = all(mode(n) == "code" for n, _ in st["calls"])
            if code_only and prev_code_only:
                n = request("resume", self.rng.uniform(*SIM["resume"]), 0, 0)
            elif code_only:
                n = request("sample", think() * (1 + self.rng.uniform(*SIM["code_overhead"])), ctx,
                            120 + self.rng.randint(*SIM["code_tokens"]))
            else:
                n = request("sample", think(), ctx, 120)
            prev_code_only = code_only
            sync = []
            for name, args in st["calls"]:
                t.tool_calls += 1
                m = mode(name)
                kind = {"code": "code_tool", "async": "async_tool"}.get(m, "tool")
                sp = t.span(kind, f"{name}({fmt_args(args)})", t.now(), name=name, args=args, issued=n, mode=m)
                fut = self.pool.submit(self._tool, name, args)
                if m == "async":
                    running.append((fut, sp))
                    t.say(f"⏳ {sp['label']} answered 'running'")
                else:
                    sync.append((fut, sp))
            for fut, sp in sync:
                sp["result"], sp["end"] = fut.result()
                unconsumed.append(sp)
                tok = int(len(sp["result"]) / 4)
                ctx += int(tok * SIM["summary_frac"]) if sp["mode"] == "code" else tok
                t.say(f"{'🐍' if sp['mode'] == 'code' else '🔧'} {sp['label']} {sp['end'] - sp['start']:.1f}s")
        settle_async()  # the final answer needs every result
        request("sample", think(SIM["final_extra"]), ctx, 260)
        t.answer = ANSWERS[w.key]
        t.grade = w.grade(t.answer)
        t.status = "done"
        t.finished_s = t.now()
        self.pool.shutdown(wait=False)
        return t
