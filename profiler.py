"""AgentCoz: profile one agent run, predict what each tool-mode change would do, and pick a plan.

Input: one trace from agent.py (all tools `direct`, the default most agents run today).

1. Chain. An agent run is a strict sequence of model requests R1..Rn. Between Ri and Ri+1 sits a
   gap. The tools whose results Ri+1 consumed block that gap; the longest one is on the critical path.
2. Data flow. Tool B depends on tool A if one of B's argument values appears in A's result text
   (for example `v4.2.0` from get_deploys feeding run_load_test). A request depends on a tool if it
   issues a call that depends on it. The final request depends on everything.
3. Replay. `replay(profile, modes)` re-times the chain under new per-tool modes:
     code   consecutive requests that only issue code-mode tools collapse into one code run:
            the first pays a code-writing overhead, the rest become cheap container resumes, and
            code-mode results stop entering the context (fewer input tokens on every later request)
     async  the tool stops blocking its gap; the next request that depends on it waits for it,
            and an extra short `wait` exchange is added
   Assumption, stated in the report: Claude keeps the same plan order. Live validation checks it.
4. Causal profile. Coz-style virtual speedups: shrink one component (the model, or one tool) by
   10..100% and replay. A tool that takes 40% of the time can be worth 0% if it is never critical.
5. Plan. Greedy search over per-tool modes that minimises predicted wall time while predicted cost
   stays within a budget. Tools with side effects are never changed.
"""
from __future__ import annotations

import json
import statistics
from collections import Counter
from pathlib import Path

CALIBRATION = Path(__file__).with_name("runs") / "calibration.json"
from dataclasses import dataclass, field

# Assumptions the replay uses. They are printed in every report and checked by validation.
ASSUME = {
    "resume_s": 0.5,             # one container resume (a paused code run gets a tool result)
    "max_code_chain": 99,        # tool batches one code run covers before Claude stops to look and think again
    "code_write_s": 1.0,         # extra seconds the first request of a code run spends writing the code
    "code_write_tokens": 300,    # output tokens of that code
    "ptc_prompt_tokens": 1200,   # extra input tokens per sampled request once code execution is on
    "summary_frac": 0.10,        # share of a code-mode result that comes back to Claude as printed output
    "wait_turn_frac": 0.5,       # a `wait` exchange takes this share of a median request
    "async_min_s": 2.0,          # tools faster than this are never made async (an extra exchange costs more)
    "chars_per_token": 4.0,      # token estimate for tool results
    "cost_bias": 1.0,            # learned: measured Δcost / predicted Δcost (scales the predicted change in cost)
    # v3 (off by default, so v2 results stay reproducible; calibration-v3 turns them on)
    "cost_model": "measured",    # "measured": each request's billed $/token (v2) · "steady": warm-cache pricing (v3)
    "async_tool_tokens": 0,      # prompt tokens the `wait` tool definition adds to every request (measured: 189)
    "robust_plan": False,        # True: a plan must win in EVERY profiled baseline, not on the median
    "min_gain_s": 0.5,           # ...by at least this much
    "min_gain_frac": 0.02,       # ...and at least this share of that baseline's wall time
}

PRICE_PER_TOKEN = {"read": 0.20 / 1e6, "write": 5.00 / 1e6, "out": 20.00 / 1e6}  # claude-opus-5-5, from agent.PRICE


def steady_cost(seq: list[tuple[int, int]]) -> float:
    """Cost of a run with a warm prompt cache, from its (input tokens, output tokens) per sampled request.

    Each request re-reads what the previous one sent (cache read) and writes only what is new (cache
    write); the first request's prefix (tools + system) counts as warm, as it is for a deployed agent.
    This removes cache luck from comparisons: a run that repeats an earlier run byte for byte gets a
    fully warm cache and looks 2x cheaper on the bill without being cheaper in production."""
    cost, prev = 0.0, (seq[0][0] if seq else 0)
    for tin, tout in seq:
        cost += min(tin, prev) * PRICE_PER_TOKEN["read"] + max(tin - prev, 0) * PRICE_PER_TOKEN["write"]
        cost += tout * PRICE_PER_TOKEN["out"]
        prev = tin
    return cost


def steady_cost_of_trace(trace: dict) -> float:
    """steady_cost of a measured run (its model requests in order, wait exchanges included)."""
    ms = sorted((s for s in trace["spans"] if s["kind"] == "model"), key=lambda s: s["start"])
    return steady_cost([(s.get("tokens_in", 0), s.get("tokens_out", 0)) for s in ms])


def _tok(text: str | None) -> int:
    return int(len(text or "") / ASSUME["chars_per_token"])


@dataclass
class Profile:
    reqs: list[dict]            # {i, start, dur, ttft, tin, tout, cost}
    tools: list[dict]           # {id, name, args, issued, consumed, start, dur, tokens, deps:set[id], mode}
    gaps: list[float]           # gap after request i (len n-1): start(R_{i+1}) - end(R_i)
    overhead: list[float]       # gap minus its longest blocker: harness time we keep as-is
    wall: float
    in_price: float             # $ per input token, blended from the run (cache reads included)
    out_price: float
    side_effects: set = field(default_factory=set)
    req_deps: dict = field(default_factory=dict)  # request index -> set of tool ids it depends on
    base_cost: float = 0.0      # measured cost of the profiled run

    @property
    def n(self) -> int:
        return len(self.reqs)


def build(trace: dict, side_effects=()) -> Profile:
    spans = trace["spans"]
    models = sorted((s for s in spans if s["kind"] == "model"), key=lambda s: s["start"])
    reqs = [{"i": k + 1, "start": s["start"], "dur": s["end"] - s["start"], "ttft": s.get("ttft") or 0.0,
             "tin": s.get("tokens_in", 0), "tout": s.get("tokens_out", 0), "cost": s.get("cost", 0.0)}
            for k, s in enumerate(models)]
    for r in reqs:  # each request's own measured $/input token: captures how much of it was cache reads
        r["price"] = max(r["cost"] - r["tout"] * 20.0 / 1e6, 0.0) / r["tin"] if r["tin"] else None
    n = len(reqs)
    tools = []
    for k, s in enumerate(sorted((s for s in spans if s["kind"] in ("tool", "code_tool", "async_tool")), key=lambda s: s["start"])):
        tools.append({"id": k, "name": s["name"], "args": s.get("args", {}), "issued": s.get("issued"),
                      "consumed": s.get("consumed", (s.get("issued") or 0) + 1), "start": s["start"],
                      "dur": s["end"] - s["start"], "tokens": _tok(s.get("result")), "result": s.get("result") or "",
                      "mode": s.get("mode", "direct"), "deps": set()})
    # data flow: B depends on A if a value B was called with appears in A's result (and A finished first)
    for b in tools:
        vals = [str(v) for v in b["args"].values() if len(str(v)) >= 3]
        for a in tools:
            if a["id"] != b["id"] and a["start"] + a["dur"] <= b["start"] + 1e-6 and any(v in a["result"] for v in vals):
                b["deps"].add(a["id"])
    req_deps: dict[int, set] = {i: set() for i in range(1, n + 1)}
    for b in tools:
        if b["issued"]:
            req_deps[b["issued"]] |= b["deps"]
    if n:
        req_deps[n] = {t["id"] for t in tools}  # the final answer needs everything
    gaps, overhead = [], []
    for i in range(n - 1):
        g = reqs[i + 1]["start"] - (reqs[i]["start"] + reqs[i]["dur"])
        blockers = [t["dur"] for t in tools if t["consumed"] == i + 2]
        gaps.append(max(g, 0.0))
        overhead.append(max(g - max(blockers, default=0.0), 0.0))
    tin, tout = sum(r["tin"] for r in reqs), sum(r["tout"] for r in reqs)
    cost = sum(r["cost"] for r in reqs)
    out_price = 20.0 / 1e6
    in_price = max(cost - tout * out_price, 0.0) / tin if tin else 4.0 / 1e6
    wall = trace.get("elapsed_s") or ((reqs[-1]["start"] + reqs[-1]["dur"]) if reqs else 0.0)
    return Profile(reqs, tools, gaps, overhead, wall, in_price, out_price, set(side_effects), req_deps, base_cost=cost)


# --- replay -------------------------------------------------------------------------------------
def replay(p: Profile, modes: dict[str, str], speed: dict[str, float] | None = None) -> dict:
    """Predict wall time, requests, tokens and cost if tools ran in `modes`.
    `speed` maps a component ("model" or a tool name) to a duration multiplier (0.7 = 30% faster)."""
    speed = speed or {}
    mode = lambda name: modes.get(name, "direct")
    issued = {i: [t for t in p.tools if t["issued"] == i] for i in range(1, p.n + 1)}
    code_only = {i: bool(issued[i]) and all(mode(t["name"]) == "code" for t in issued[i]) for i in issued}
    any_code = "code" in modes.values()
    med = statistics.median([r["dur"] for r in p.reqs]) if p.reqs else 1.0

    # 1. per-request model time and tokens
    plan = []
    chain = 0  # batches in the current code run
    for r in p.reqs:
        i = r["i"]
        resume = i > 1 and code_only.get(i - 1) and code_only.get(i) and chain < ASSUME["max_code_chain"]
        chain = chain + 1 if resume else (1 if code_only.get(i) else 0)
        if resume:  # the code decides the next calls: no sampling, just a container round trip
            plan.append({"i": i, "dur": ASSUME["resume_s"], "tin": 0, "tout": 0, "kind": "resume"})
            continue
        dur = r["dur"] * speed.get("model", 1.0)
        tout = r["tout"]
        if code_only.get(i):
            dur += ASSUME["code_write_s"]
            tout += ASSUME["code_write_tokens"]
        # code-mode results consumed earlier no longer sit in the context
        saved = sum(int(t["tokens"] * (1 - ASSUME["summary_frac"])) for t in p.tools
                    if mode(t["name"]) == "code" and t["consumed"] and t["consumed"] <= i)
        tin = max(r["tin"] - saved, 0) + (ASSUME["ptc_prompt_tokens"] if any_code else 0)
        plan.append({"i": i, "dur": dur, "tin": tin, "tout": tout, "kind": "sample", "price": r.get("price")})

    # 2. re-time the chain
    t = 0.0
    done: dict[int, float] = {}     # tool id -> finish time
    extra_waits = 0
    any_async = "async" in modes.values()
    pad = ASSUME["async_tool_tokens"] if any_async else 0
    seq: list[tuple[int, int]] = []  # (input, output) tokens of each sampled request, in order
    for k, step in enumerate(plan):
        i = step["i"]
        if k > 0:
            ready = t + p.overhead[k - 1]
            for tl in issued[i - 1]:  # sync tools issued by the previous request block this one
                if mode(tl["name"]) != "async":
                    ready = max(ready, done[tl["id"]])
            pending = [tid for tid in p.req_deps.get(i, set())
                       if mode(p.tools[tid]["name"]) == "async" and tid in done and done[tid] > ready]
            if pending:  # Claude has run out of independent work: one short wait exchange, then the result
                extra_waits += 1
                ready = max(ready + ASSUME["wait_turn_frac"] * med, max(done[tid] for tid in pending))
                if seq:  # the wait exchange re-reads the whole context and adds a few tokens
                    seq.append((seq[-1][0] + 40, 50))
            t = ready
        step["start"] = t
        if step["kind"] == "sample":
            seq.append((step["tin"] + pad + 90 * extra_waits, step["tout"]))
        t += step["dur"]
        for tl in issued[i]:
            done[tl["id"]] = t + tl["dur"] * speed.get(tl["name"], 1.0)
    wall = t
    tin = sum(s["tin"] for s in plan) + extra_waits * (plan[-1]["tin"] if plan else 0)
    tout = sum(s["tout"] for s in plan) + extra_waits * 50
    requests = len(plan) + extra_waits
    later = [r["price"] for r in p.reqs[1:] if r.get("price")]
    extra_price = statistics.median(later) if later else p.in_price  # an added exchange re-reads a cached prefix
    raw = (sum(s["tin"] * (s.get("price") or p.in_price) for s in plan if s["kind"] == "sample")
           + extra_waits * (plan[-1]["tin"] if plan else 0) * extra_price + tout * p.out_price)
    base_raw = sum(r["tin"] * (r.get("price") or p.in_price) + r["tout"] * p.out_price for r in p.reqs)
    cost = base_raw + ASSUME["cost_bias"] * (raw - base_raw)  # the learned bias scales the predicted change only
    if ASSUME["cost_model"] == "steady":
        cost = steady_cost(seq)
    return {"wall": wall, "requests": requests, "sampled": sum(s["kind"] == "sample" for s in plan) + extra_waits,
            "tin": tin, "tout": tout, "cost": cost, "waits": extra_waits}


# --- error retries -----------------------------------------------------------------------------
def _failed(t: dict) -> bool:
    return t["result"].lstrip().lower().startswith("error")


def retry_waste(p: Profile) -> dict:
    """Round trips spent re-calling tools that failed: a tool-contract bottleneck, not a mode choice.

    A request is wasted when every call it issues repeats a tool that failed in the previous batch
    (for example a test id in the wrong format). Its model time, the gap after it and its input
    tokens would vanish if the tool had accepted the first call. Fix: loosen the tool's input
    contract or document the format in its description."""
    failed_by_req: dict[int, set] = {}
    for t in p.tools:
        if t["issued"] and _failed(t):
            failed_by_req.setdefault(t["issued"], set()).add(t["name"])
    wasted = []
    for r in p.reqs:
        i = r["i"]
        calls = [t for t in p.tools if t["issued"] == i]
        prev_failed = failed_by_req.get(i - 1, set())
        if calls and prev_failed and all(t["name"] in prev_failed and not _failed(t) for t in calls):
            gap = p.gaps[i - 1] if i - 1 < len(p.gaps) else 0.0
            wasted.append({"request": i, "tools": sorted({t["name"] for t in calls}),
                           "seconds": round(r["dur"] + gap, 2), "tokens_in": r["tin"],
                           "failed_example": next(t["result"][:120] for t in p.tools
                                                  if t["issued"] == i - 1 and _failed(t))})
    return {"rounds": len(wasted), "seconds": round(sum(w["seconds"] for w in wasted), 2),
            "tokens_in": sum(w["tokens_in"] for w in wasted), "share_of_wall": round(sum(w["seconds"] for w in wasted) / p.wall, 3) if p.wall else 0.0,
            "detail": wasted}


def retry_waste_multi(ps) -> dict:
    """retry_waste over several profiles: how often it happens and what it costs when it does."""
    rs = [retry_waste(q) for q in _as_list(ps)]
    hit = [r for r in rs if r["rounds"]]
    return {"runs": len(rs), "runs_with_retries": len(hit),
            "median_seconds_when_hit": statistics.median(r["seconds"] for r in hit) if hit else 0.0,
            "median_tokens_when_hit": statistics.median(r["tokens_in"] for r in hit) if hit else 0,
            "tools": sorted({tl for r in hit for w in r["detail"] for tl in w["tools"]}),
            "example": hit[0]["detail"][0]["failed_example"] if hit else None}


# --- several baseline runs ---------------------------------------------------------------------------
def _as_list(ps) -> list[Profile]:
    return ps if isinstance(ps, list) else [ps]


def replay_multi(ps, modes: dict[str, str], speed: dict[str, float] | None = None) -> dict:
    """Median of each predicted quantity over several profiled baseline runs."""
    rs = [replay(p, modes, speed) for p in _as_list(ps)]
    if len(rs) == 1:
        return rs[0]
    return {k: statistics.median(r[k] for r in rs) for k in rs[0]}


def build_multi(traces: list[dict], side_effects=()) -> list[Profile]:
    """Profiles of K baseline runs, each made robust to API latency spikes (OUTLIER_POLICY.md, Rule 6)."""
    import outliers
    refs = outliers.references(traces)
    return [build(outliers.robust_trace(t, refs), side_effects) for t in traces]


# --- analysis -----------------------------------------------------------------------------------
def critical_breakdown(ps) -> list[dict]:
    """Time spent vs time on the critical path, per component (median over profiles)."""
    ps = _as_list(ps)
    if len(ps) > 1:
        rows = [{r["component"]: r for r in critical_breakdown(p)} for p in ps]
        comps = sorted(set().union(*rows))
        med = lambda c, k: round(statistics.median(r[c][k] if c in r else 0.0 for r in rows), 3)
        return [{"component": c, "spent_s": med(c, "spent_s"), "critical_s": med(c, "critical_s"),
                 "share_of_wall": med(c, "share_of_wall")} for c in comps]
    p = ps[0]
    rows = {"model": {"spent": sum(r["dur"] for r in p.reqs), "critical": sum(r["dur"] for r in p.reqs)}}
    for t in p.tools:
        rows.setdefault(t["name"], {"spent": 0.0, "critical": 0.0})["spent"] += t["dur"]
    for i in range(p.n - 1):
        blockers = [t for t in p.tools if t["consumed"] == i + 2]
        if blockers:
            top = max(blockers, key=lambda t: t["dur"])
            rows[top["name"]]["critical"] += top["dur"]
    return [{"component": k, "spent_s": round(v["spent"], 2), "critical_s": round(v["critical"], 2),
             "share_of_wall": round(v["critical"] / p.wall, 3) if p.wall else 0} for k, v in rows.items()]


def causal_profile(ps, steps=(0, .1, .2, .3, .4, .5, .6, .7, .8, .9, 1.0)) -> list[dict]:
    ps = _as_list(ps)
    base = replay_multi(ps, {})["wall"]
    comps = ["model"] + sorted({t["name"] for p in ps for t in p.tools})
    return [{"component": c, "speedup": s, "task_speedup": round(1 - replay_multi(ps, {}, {c: 1 - s})["wall"] / base, 4)}
            for c in comps for s in steps]


def _options(ps) -> dict[str, list[str]]:
    """Modes each tool may take. Side-effect tools stay direct; only slow tools may go async."""
    ps = _as_list(ps)
    opts = {}
    tools = [t for p in ps for t in p.tools]
    for n in sorted({t["name"] for t in tools}):
        if n in ps[0].side_effects:
            continue
        o = ["direct", "code"]
        if statistics.median(t["dur"] for t in tools if t["name"] == n) >= ASSUME["async_min_s"]:
            o.append("async")
        opts[n] = o
    return opts


def plan(p, cost_budget: float = 0.10, max_combos: int = 20000) -> dict:
    """Search per-tool modes for the lowest predicted wall time within the cost budget.

    Exhaustive over all combinations when small enough (changes interact: making two tools code-mode
    can merge model turns that neither change merges alone, which a one-at-a-time search misses);
    greedy otherwise. Ties go to fewer changes, then lower cost."""
    import itertools
    base = replay_multi(p, {})
    opts = _options(p)
    names = list(opts)
    total = 1
    for n in names:
        total *= len(opts[n])
    limit = base["cost"] * (1 + cost_budget)
    best_modes, best = {}, base
    searched = 0
    ps_list = _as_list(p)
    base_each = [replay(q, {}) for q in ps_list]
    rejected = []  # plans the median liked but at least one profile did not

    def robust_ok(modes: dict) -> bool:
        if not ASSUME["robust_plan"] or not modes:
            return True
        for q, b in zip(ps_list, base_each):
            r = replay(q, modes)
            if b["wall"] - r["wall"] < max(ASSUME["min_gain_s"], ASSUME["min_gain_frac"] * b["wall"]):
                return False
            if r["cost"] > b["cost"] * (1 + cost_budget):
                return False
        return True
    if total <= max_combos:
        for combo in itertools.product(*(opts[n] for n in names)):
            modes = {n: m for n, m in zip(names, combo) if m != "direct"}
            r = replay_multi(p, modes)
            searched += 1
            if r["cost"] > limit:
                continue
            key = (round(r["wall"], 2), len(modes), r["cost"])
            if key < (round(best["wall"], 2), len(best_modes), best["cost"]):
                if not robust_ok(modes):
                    rejected.append(modes)
                    continue
                best_modes, best = modes, r
    else:  # greedy fallback for very large tool sets
        improved = True
        while improved:
            improved = False
            for n in names:
                for m in opts[n]:
                    trial = {k: v for k, v in {**best_modes, n: m}.items() if v != "direct"}
                    r = replay_multi(p, trial)
                    searched += 1
                    if r["cost"] <= limit and r["wall"] < best["wall"] - 0.05 and robust_ok(trial):
                        best_modes, best, improved = trial, r, True
    if best["wall"] > base["wall"] - 0.05:  # not worth changing anything
        best_modes, best = {}, base
    # explain the chosen plan as a sequence: add its changes one by one, biggest marginal gain first
    steps, cur_modes, left = [{"change": "baseline (all direct)", **base}], {}, dict(best_modes)
    while left:
        n, m = min(left.items(), key=lambda kv: (lambda r: (round(r["wall"], 2), r["cost"]))(replay_multi(p, {**cur_modes, kv[0]: kv[1]})))
        cur_modes[n] = m
        del left[n]
        steps.append({"change": f"{n} → {m}", **replay_multi(p, cur_modes)})
    return {"modes": best_modes, "baseline": base, "predicted": best, "steps": steps,
            "searched": searched, "search": "exhaustive" if total <= max_combos else "greedy",
            "cost_budget": cost_budget, "robust": ASSUME["robust_plan"],
            "rejected_not_robust": rejected[-5:],
            "per_profile_gain_s": [round(b["wall"] - replay(q, best_modes)["wall"], 2)
                                   for q, b in zip(ps_list, base_each)]}


def what_if_table(p) -> list[dict]:
    """Every single change on its own, including the ones the planner rejected, with the reason."""
    base = replay_multi(p, {})
    rows = []
    ps = _as_list(p)
    tools = [t for q in ps for t in q.tools]
    for n in sorted({t["name"] for t in tools}):
        for m in ("code", "async"):
            if n in ps[0].side_effects:
                rows.append({"tool": n, "mode": m, "verdict": "blocked: side effect"})
                continue
            if m == "async" and statistics.median(t["dur"] for t in tools if t["name"] == n) < ASSUME["async_min_s"]:
                rows.append({"tool": n, "mode": m, "verdict": f"skipped: faster than {ASSUME['async_min_s']}s"})
                continue
            r = replay_multi(p, {n: m})
            rows.append({"tool": n, "mode": m, "wall_delta_s": round(r["wall"] - base["wall"], 2),
                         "cost_delta_pct": round(100 * (r["cost"] / base["cost"] - 1), 1) if base["cost"] else None,
                         "requests_delta": r["requests"] - base["requests"],
                         "verdict": "helps" if r["wall"] < base["wall"] - 0.05 else "no gain"})
    return rows


def dependency_edges(ps) -> list[dict]:
    seen, out = set(), []
    for p in _as_list(ps):
      for t in p.tools:
        for a in sorted(t["deps"]):
            via = next((str(v) for v in t["args"].values() if len(str(v)) >= 3 and str(v) in p.tools[a]["result"]), "")
            key = (p.tools[a]["name"], t["name"], via)
            if key not in seen:
                seen.add(key)
                out.append({"from": key[0], "to": key[1], "via": via})
    return out


def config_diff(modes: dict[str, str]) -> str:
    """The change to paste into an agent's tool definitions."""
    out = {"tools": {}}
    for n, m in sorted(modes.items()):
        if m == "code":
            out["tools"][n] = {"allowed_callers": ["code_execution_20260120"]}
        elif m == "async":
            out["tools"][n] = {"answer_first_call_with": {"status": "running"}}
    if "code" in modes.values():
        out["add_tools"] = [{"type": "code_execution_20260521", "name": "code_execution"}]
    if "async" in modes.values():
        out.setdefault("add_tools", []).append({"type": "wait_20261101", "name": "wait", "max_wait_seconds": 120})
    return json.dumps(out, indent=2)


def fast_mode_whatif(ps, decode_speedup: float = 2.5, price_mult: float = 2.0) -> dict:
    """Fast mode speeds up output (decode), not time to first token. Predict the wall-time effect and its price."""
    ps = _as_list(ps)
    reqs = [r for p in ps for r in p.reqs]
    total = sum(r["dur"] for r in reqs)
    if not total:
        return {}
    faster = sum(r["ttft"] + max(r["dur"] - r["ttft"], 0) / decode_speedup for r in reqs)
    base, r = replay_multi(ps, {}), replay_multi(ps, {}, {"model": faster / total})
    return {"wall": r["wall"], "wall_delta_s": r["wall"] - base["wall"], "speedup": base["wall"] / r["wall"],
            "cost": base["cost"] * price_mult, "note": f"assumes ~{decode_speedup}x decode and {price_mult}x price"}


# --- learning from a validation run ----------------------------------------------------------------
def behavior_shift(baseline: dict, tuned: dict) -> list[dict]:
    """Did the agent change its plan under the new modes? Compares calls per tool."""
    count = lambda t: Counter(s["name"] for s in t["spans"] if s["kind"] in ("tool", "code_tool", "async_tool"))
    b, t = count(baseline), count(tuned)
    return [{"tool": n, "baseline_calls": b[n], "tuned_calls": t[n]} for n in sorted(set(b) | set(t)) if b[n] != t[n]]


def calibrate(baseline: dict, tuned: dict) -> dict:
    """Measure the replay's constants from a real tuned run. Returns only what the run could measure."""
    bm = sorted((s for s in baseline["spans"] if s["kind"] == "model"), key=lambda s: s["start"])
    tm = sorted((s for s in tuned["spans"] if s["kind"] == "model"), key=lambda s: s["start"])
    out = {}
    resumes = [s["end"] - s["start"] for s in tm if not s.get("tokens_in") and not s.get("tokens_out")]
    if resumes:
        out["resume_s"] = round(statistics.mean(resumes), 2)
    modes = tuned.get("modes", {})
    if bm and tm and "code" in modes.values():
        # both first requests see the same task, so the difference is code execution's own prompt
        out["ptc_prompt_tokens"] = max(int(tm[0].get("tokens_in", 0) - bm[0].get("tokens_in", 0)), 0)
        # batches per code run: a sampled request that issued code tools, plus the resumes after it
        issued_code = {s.get("issued") for s in tuned["spans"] if s.get("mode") == "code"}
        runs, cur = [], 0
        for k, s in enumerate(tm, 1):
            if s.get("tokens_in") or s.get("tokens_out"):  # sampled
                if cur:
                    runs.append(cur)
                cur = 1 if k in issued_code else 0
            elif cur:
                cur += 1
        if cur:
            runs.append(cur)
        if runs:
            out["max_code_chain"] = max(1, round(statistics.mean(runs)))
        if True:
            out["code_write_s"] = round(max((tm[0]["end"] - tm[0]["start"]) - (bm[0]["end"] - bm[0]["start"]), 0.0), 2)
    return out


def _calibration_files() -> list[Path]:
    """v1 is runs/calibration.json (flat dict). v2+ are runs/calibration-v<N>.json with provenance."""
    files = sorted(CALIBRATION.parent.glob("calibration-v*.json"),
                   key=lambda f: int(f.stem.split("-v")[1]) if f.stem.split("-v")[1].isdigit() else 0)
    return ([CALIBRATION] if CALIBRATION.exists() else []) + files


def active_calibration_file() -> Path | None:
    files = _calibration_files()
    return files[-1] if files else None


def load_calibration() -> dict:
    """Load the newest calibration version into ASSUME. Returns the constants now in force."""
    f = active_calibration_file()
    if f:
        data = json.loads(f.read_text())
        ASSUME.update(data.get("constants", data))
    return dict(ASSUME)


def calibration_sha256() -> str | None:
    import hashlib
    f = active_calibration_file()
    return hashlib.sha256(f.read_bytes()).hexdigest() if f else None


def save_calibration(measured: dict, provenance: dict | None = None) -> Path:
    """Write a NEW calibration version (never overwrite an old one) = current constants + measured values."""
    CALIBRATION.parent.mkdir(exist_ok=True)
    load_calibration()
    nxt = 2 + sum(1 for f in _calibration_files() if f.stem.startswith("calibration-v"))
    path = CALIBRATION.parent / f"calibration-v{nxt}.json"
    ASSUME.update(measured)
    path.write_text(json.dumps({"version": nxt, "constants": dict(ASSUME), "measured_here": measured,
                                "previous": active_calibration_file().name if active_calibration_file() else None,
                                "provenance": provenance or {}}, indent=2))
    path.chmod(0o444)  # calibration versions are immutable once written
    return path
