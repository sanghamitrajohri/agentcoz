"""A small, deterministic production incident for the agents to investigate.

Checkout p99 latency spikes at 14:03. The real cause is the `payments` deploy v4.2.0 at 14:02.
Red herrings: `inventory` deployed at 13:40 with no effect, and `notifications` has noisy errors.
Rolling payments back to v4.1.3 is safe (no schema migration in between).

Every tool sleeps for a realistic time so the race shows where wall-clock goes. All data is
generated from fixed rules, so every lane sees exactly the same world.
"""
from __future__ import annotations

import json
import time

TASK = (
    "Checkout p99 latency spiked at around 14:00 today. Find the root-cause service and the deploy "
    "that caused it, confirm it with a load test, and check that rolling back is safe (no database "
    "migration in the way). Also report how many orders were affected since the spike and the refund "
    "exposure for them. Reply in at most 6 lines: root-cause service, bad version, rollback version, "
    "affected orders, refund exposure, and the key numbers that prove it."
)

SYSTEM = (
    "You are an on-call SRE agent. Investigate with the tools; never guess numbers. "
    "Be efficient: fetch what you need, avoid repeating calls, and finish with the short report."
)

SERVICES = {
    "web-frontend": "team-web", "api-gateway": "team-platform", "auth": "team-identity",
    "cart": "team-commerce", "checkout": "team-commerce", "payments": "team-payments",
    "inventory": "team-supply", "notifications": "team-growth",
}

# Latency (seconds) of each tool. run_load_test is the slow one that async tools are for.
LATENCY = {
    "list_services": 0.3, "get_metrics": 1.2, "get_deploys": 0.6,
    "check_migrations": 0.5, "run_load_test": 20.0,
    "get_affected_orders": 0.8, "estimate_refund_exposure": 0.7,
}

DEPLOYS = {
    "payments": [("13:05", "v4.1.3", "bump stripe client"), ("14:02", "v4.2.0", "add idempotency retry wrapper")],
    "inventory": [("13:40", "v2.9.1", "cache warmup tweak")],
    "checkout": [("09:15", "v7.0.4", "copy changes")],
    "notifications": [("11:20", "v1.18.0", "new email template")],
}

BASE_P99 = {"web-frontend": 210, "api-gateway": 95, "auth": 60, "cart": 120, "checkout": 340,
            "payments": 180, "inventory": 75, "notifications": 140}


def _minutes():  # 13:30 .. 14:29, one point a minute
    return [f"{13 + (m // 60)}:{m % 60:02d}" for m in range(30, 90)]


def _p99(service: str, minute: int) -> int:
    base = BASE_P99[service]
    wobble = ((minute * 37 + len(service) * 11) % 17) - 8  # deterministic noise
    after = minute >= 63  # 14:03 onward
    if service == "payments" and after:
        return 2400 + wobble * 6
    if service == "checkout" and after:
        return 2650 + wobble * 6  # checkout waits on payments
    if service in ("web-frontend", "api-gateway") and after:
        return base + 380 + wobble
    return base + wobble


def _error_rate(service: str, minute: int) -> float:
    if service == "notifications":
        return round(0.02 + ((minute * 13) % 7) / 100, 3)  # noisy but unrelated
    if service == "payments" and minute >= 63:
        return 0.004
    return 0.001


# --- tools -----------------------------------------------------------------------------------

def list_services() -> str:
    return json.dumps([{"name": n, "owner": o} for n, o in SERVICES.items()])


def get_metrics(service: str) -> str:
    if service not in SERVICES:
        raise ValueError(f"unknown service {service!r}")
    points = [{"t": t, "p50_ms": int(_p99(service, m) * 0.35), "p99_ms": _p99(service, m),
               "error_rate": _error_rate(service, m), "rps": 400 + (m * 7) % 50}
              for m, t in zip(range(30, 90), _minutes())]
    return json.dumps({"service": service, "window": "13:30-14:29", "points": points})


def get_deploys(service: str) -> str:
    if service not in SERVICES:
        raise ValueError(f"unknown service {service!r}")
    return json.dumps([{"time": t, "version": v, "change": c} for t, v, c in DEPLOYS.get(service, [])])


def check_migrations(service: str, from_version: str, to_version: str) -> str:
    if service not in SERVICES:
        raise ValueError(f"unknown service {service!r}")
    return json.dumps({"service": service, "from": from_version, "to": to_version,
                       "schema_migrations": [], "rollback_safe": True})


def run_load_test(service: str, version: str) -> str:
    if service not in SERVICES:
        raise ValueError(f"unknown service {service!r}")
    bad = service == "payments" and version == "v4.2.0"
    p99 = 2390 if bad else BASE_P99[service] + 6
    return json.dumps({"service": service, "version": version, "duration_s": 300, "rps": 450,
                       "p99_ms": p99, "p50_ms": int(p99 * 0.35),
                       "verdict": "REGRESSION" if bad else "OK"})


def get_affected_orders(service: str, since: str) -> str:
    if service not in SERVICES:
        raise ValueError(f"unknown service {service!r}")
    if service != "payments":
        return json.dumps({"service": service, "since": since, "count": 0, "batch_id": None})
    return json.dumps({"service": service, "since": since, "count": 1384, "batch_id": "ORD-BATCH-7731",
                       "note": "orders whose payment call exceeded 2s"})


def estimate_refund_exposure(batch_id: str) -> str:
    if batch_id != "ORD-BATCH-7731":
        raise ValueError(f"unknown batch {batch_id!r}")
    return json.dumps({"batch_id": batch_id, "orders": 1384, "abandoned": 211, "refund_exposure_usd": 18733.40})


FUNCS = {"list_services": list_services, "get_metrics": get_metrics, "get_deploys": get_deploys,
         "check_migrations": check_migrations, "run_load_test": run_load_test,
         "get_affected_orders": get_affected_orders, "estimate_refund_exposure": estimate_refund_exposure}


def call_tool(name: str, args: dict) -> str:
    """Run a tool with its simulated latency. Raises on bad input, which the lane reports as failed."""
    if name not in FUNCS:
        raise ValueError(f"unknown tool {name!r}")
    time.sleep(LATENCY[name])
    return FUNCS[name](**args)


_S = lambda props, req: {"type": "object", "properties": props, "required": req, "additionalProperties": False}
_svc = {"service": {"type": "string", "description": "Service name from list_services"}}

TOOL_DEFS = [
    {"name": "list_services", "description": "List all production services and their owning team. Returns a JSON array of {name, owner}.",
     "input_schema": _S({}, [])},
    {"name": "get_metrics", "description": "Per-minute metrics for one service, 13:30-14:29 today. Returns JSON {service, window, points:[{t, p50_ms, p99_ms, error_rate, rps}]} with 60 points (large).",
     "input_schema": _S(_svc, ["service"])},
    {"name": "get_deploys", "description": "Today's deploys for one service. Returns a JSON array of {time, version, change}, oldest first.",
     "input_schema": _S(_svc, ["service"])},
    {"name": "check_migrations", "description": "Check whether rolling a service back between two versions crosses a DB schema migration. Returns JSON {schema_migrations, rollback_safe}.",
     "input_schema": _S({**_svc, "from_version": {"type": "string"}, "to_version": {"type": "string"}}, ["service", "from_version", "to_version"])},
    {"name": "run_load_test", "description": "Run a 5-minute replay load test of one service at a given version in staging. SLOW: takes minutes. Returns JSON {p99_ms, p50_ms, verdict}.",
     "input_schema": _S({**_svc, "version": {"type": "string"}}, ["service", "version"])},
    {"name": "get_affected_orders", "description": "Orders hurt by a service since a time (HH:MM). Returns JSON {count, batch_id}; pass batch_id to estimate_refund_exposure.",
     "input_schema": _S({**_svc, "since": {"type": "string", "description": "HH:MM"}}, ["service", "since"])},
    {"name": "estimate_refund_exposure", "description": "Refund exposure for a batch of affected orders. Returns JSON {orders, abandoned, refund_exposure_usd}.",
     "input_schema": _S({"batch_id": {"type": "string"}}, ["batch_id"])},
]

SLOW_TOOLS = {"run_load_test"}


def grade(answer: str) -> dict:
    """Did the lane get the right answer? Checks the three facts the report must contain."""
    a = answer.lower()
    checks = {"service": "payments" in a, "bad_version": "4.2.0" in a, "rollback": "4.1.3" in a}
    return {"correct": all(checks.values()), **checks}
