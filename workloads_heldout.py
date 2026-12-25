"""Held-out evaluation workflows for protocol v3 (PROTOCOL_V3.md). Frozen by SHA-256 before their first run.

Written after the v3 optimizer and calibration were fixed, and before the optimizer (live or simulated)
was ever run on them. Latencies are set from what such tools take in practice, not from what would
favour any tool mode.

refund    customer-support refund investigation (payments)
pipeline  data-pipeline freshness incident (analytics)
"""
from __future__ import annotations

import json

from workload import Workload

_S = lambda props, req: {"type": "object", "properties": props, "required": req, "additionalProperties": False}


# --- refund: "I was charged twice" -----------------------------------------------------------------
CUSTOMERS = {"C-88231": {"name": "Ana Ruiz", "email": "ana.ruiz@example.com", "since": "2023-04-02", "tier": "plus"}}
ORDERS = {"C-88231": [
    {"order": "O-5502", "date": "2026-12-02", "total": 19.99, "status": "delivered"},
    {"order": "O-5510", "date": "2026-12-18", "total": 84.20, "status": "shipped"},
    {"order": "O-5517", "date": "2026-12-20", "total": 12.50, "status": "processing"},
]}
PAYMENTS = {
    "O-5502": [{"charge": "ch_1Aa0", "amount": 19.99, "status": "captured", "at": "2026-12-02T10:01:12Z", "attempt": 1}],
    "O-5510": [{"charge": "ch_7Qx1", "amount": 84.20, "status": "captured", "at": "2026-12-18T19:42:03Z", "attempt": 1},
               {"charge": "ch_7Qx2", "amount": 84.20, "status": "captured", "at": "2026-12-18T19:42:41Z", "attempt": 2}],
    "O-5517": [{"charge": "ch_9Lm4", "amount": 12.50, "status": "authorized", "at": "2026-12-20T08:15:55Z", "attempt": 1}],
}
GATEWAY = {
    "ch_7Qx1": "19:42:03 POST /charges 200 OK capture=true idem_key=ord-O-5510\n19:42:33 client timeout waiting for webhook",
    "ch_7Qx2": "19:42:41 POST /charges 200 OK capture=true idem_key=ord-O-5510-retry1  (new key: duplicate not deduplicated)",
}
_REFUNDS: list[dict] = []


def get_customer(customer_id: str) -> str:
    if customer_id not in CUSTOMERS:
        raise ValueError(f"unknown customer {customer_id!r}")
    return json.dumps({"customer": customer_id, **CUSTOMERS[customer_id]})


def list_orders(customer_id: str) -> str:
    if customer_id not in ORDERS:
        raise ValueError(f"unknown customer {customer_id!r}")
    return json.dumps(ORDERS[customer_id])


def get_payment_events(order_id: str) -> str:
    if order_id not in PAYMENTS:
        raise ValueError(f"unknown order {order_id!r}")
    events = []
    for p in PAYMENTS[order_id]:  # gateways return verbose event streams; most of it is routine
        for step in ("created", "authorized", "risk_scored", "captured" if p["status"] == "captured" else "pending"):
            events.append({"charge": p["charge"], "event": step, "amount": p["amount"], "at": p["at"],
                           "attempt": p["attempt"], "processor": "acme-pay", "currency": "USD",
                           "card": "visa **** 4242", "avs": "Y", "cvc": "pass", "three_ds": "frictionless"})
    return json.dumps({"order": order_id, "charges": PAYMENTS[order_id], "events": events})


def get_gateway_log(charge_id: str) -> str:
    if charge_id not in GATEWAY and not any(charge_id == p["charge"] for ps in PAYMENTS.values() for p in ps):
        raise ValueError(f"unknown charge {charge_id!r}")
    return GATEWAY.get(charge_id, "POST /charges 200 OK (single attempt)")


def run_fraud_check(customer_id: str) -> str:
    if customer_id not in CUSTOMERS:
        raise ValueError(f"unknown customer {customer_id!r}")
    return json.dumps({"customer": customer_id, "risk": "low", "score": 0.04, "refund_abuse_signals": 0,
                       "note": "no chargebacks, account age 3y 8m"})


def get_refund_policy(reason: str) -> str:
    return json.dumps({"reason": reason, "policy": "Duplicate charges are refunded in full to the original card, "
                       "no approval needed, provided a fraud check on the customer is low risk. "
                       "Refund only the duplicate charge, never the original."})


def issue_refund(charge_id: str, amount: float, reason: str) -> str:
    known = {p["charge"]: p for ps in PAYMENTS.values() for p in ps}
    if charge_id not in known:
        raise ValueError(f"unknown charge {charge_id!r}")
    if amount > known[charge_id]["amount"]:
        raise ValueError("refund exceeds charge amount")
    _REFUNDS.append({"charge": charge_id, "amount": round(float(amount), 2), "reason": reason})
    return json.dumps({"refund": f"re_{len(_REFUNDS):03d}", "charge": charge_id, "amount": amount, "status": "pending"})


def refund_reset() -> None:
    _REFUNDS.clear()


def refund_grade(answer: str) -> dict:
    a = answer.lower()
    c = {"refunded_duplicate_only": [(r["charge"], r["amount"]) for r in _REFUNDS] == [("ch_7Qx2", 84.20)],
         "names_order": "o-5510" in a, "names_amount": "84.20" in a or "84.2" in a}
    return {"correct": all(c.values()), **c}


REFUND = Workload(
    key="refund", title="Refund investigation (held-out)",
    task=("Customer C-88231 writes: 'I was charged twice for my last big order, please fix it.' Investigate the "
          "charges, confirm whether it is a genuine duplicate and why it happened, check the refund policy and the "
          "customer's fraud risk, and if the policy allows, refund exactly what should be refunded. "
          "Reply in at most 6 lines, naming the order, the amount and the refunded charge."),
    system="You are a payments support agent. Use the tools; never guess charges, amounts or policy.",
    tool_defs=[
        {"name": "get_customer", "description": "Customer profile. Returns JSON {name, email, since, tier}.",
         "input_schema": _S({"customer_id": {"type": "string"}}, ["customer_id"])},
        {"name": "list_orders", "description": "A customer's recent orders, oldest first: order id, date, total, status.",
         "input_schema": _S({"customer_id": {"type": "string"}}, ["customer_id"])},
        {"name": "get_payment_events", "description": "Charges of one order and the full payment event stream (verbose).",
         "input_schema": _S({"order_id": {"type": "string"}}, ["order_id"])},
        {"name": "get_gateway_log", "description": "Payment-gateway request log for one charge id.",
         "input_schema": _S({"charge_id": {"type": "string"}}, ["charge_id"])},
        {"name": "run_fraud_check", "description": "Score a customer with the fraud/refund-abuse model. SLOW. Read-only.",
         "input_schema": _S({"customer_id": {"type": "string"}}, ["customer_id"])},
        {"name": "get_refund_policy", "description": "Refund policy for a reason, e.g. 'duplicate charge'.",
         "input_schema": _S({"reason": {"type": "string"}}, ["reason"])},
        {"name": "issue_refund", "description": "Refund an amount of a charge to the original card (WRITE: moves money).",
         "input_schema": _S({"charge_id": {"type": "string"}, "amount": {"type": "number"}, "reason": {"type": "string"}},
                            ["charge_id", "amount", "reason"])},
    ],
    funcs={"get_customer": get_customer, "list_orders": list_orders, "get_payment_events": get_payment_events,
           "get_gateway_log": get_gateway_log, "run_fraud_check": run_fraud_check,
           "get_refund_policy": get_refund_policy, "issue_refund": issue_refund},
    latency={"get_customer": 0.3, "list_orders": 0.5, "get_payment_events": 0.9, "get_gateway_log": 1.2,
             "run_fraud_check": 9.0, "get_refund_policy": 0.3, "issue_refund": 0.6},
    grade=refund_grade, side_effects={"issue_refund"},
)
REFUND.reset = refund_reset


# --- pipeline: "the revenue dashboard is stale" -----------------------------------------------------
LINEAGE = {"dash_revenue": ["mart.fct_revenue"], "mart.fct_revenue": ["stg.payments", "stg.refunds", "stg.fx_rates"],
           "stg.payments": ["raw.payments"], "stg.refunds": ["raw.refunds"], "stg.fx_rates": ["raw.fx_rates"]}
JOB_OF = {"mart.fct_revenue": "fct_revenue", "stg.payments": "stg_payments", "stg.refunds": "stg_refunds",
          "stg.fx_rates": "stg_fx_rates"}
FRESH = {"mart.fct_revenue": "2026-12-20T23:05Z", "stg.payments": "2026-12-20T23:01Z", "stg.refunds": "2026-12-21T08:02Z",
         "stg.fx_rates": "2026-12-21T08:00Z", "raw.payments": "2026-12-21T08:10Z", "raw.refunds": "2026-12-21T08:01Z",
         "raw.fx_rates": "2026-12-21T07:59Z"}
RUNS_LOG = {
    "stg_payments": [("2026-12-20T23:00Z", "success", "rows=48211"),
                     ("2026-12-21T02:00Z", "failed", "WarehouseTimeout: query exceeded 900s (warehouse wh-etl suspended for maintenance 01:50-03:10)"),
                     ("2026-12-21T05:00Z", "skipped", "upstream run failed; retries exhausted (max_retries=0)"),
                     ("2026-12-21T08:00Z", "skipped", "blocked: previous run not successful")],
    "fct_revenue": [("2026-12-20T23:04Z", "success", "rows=1203"), ("2026-12-21T02:05Z", "skipped", "upstream stg_payments not fresh"),
                    ("2026-12-21T05:05Z", "skipped", "upstream stg_payments not fresh"), ("2026-12-21T08:05Z", "skipped", "upstream stg_payments not fresh")],
    "stg_refunds": [("2026-12-21T08:00Z", "success", "rows=311")],
    "stg_fx_rates": [("2026-12-21T08:00Z", "success", "rows=168")],
}
SCHEMA_CHANGES = {"raw.refunds": [{"at": "2026-12-19T14:00Z", "change": "added column refund_channel (nullable)"}]}
_BACKFILLS: list[dict] = []


def get_dashboard(dashboard_id: str) -> str:
    if dashboard_id != "dash_revenue":
        raise ValueError(f"unknown dashboard {dashboard_id!r}")
    return json.dumps({"dashboard": "dash_revenue", "title": "Daily revenue", "source": "mart.fct_revenue",
                       "data_as_of": FRESH["mart.fct_revenue"], "viewed_at": "2026-12-21T08:30Z"})


def get_lineage(table: str) -> str:
    if table not in LINEAGE and table not in FRESH:
        raise ValueError(f"unknown table {table!r}")
    return json.dumps({"table": table, "upstream": LINEAGE.get(table, []), "job": JOB_OF.get(table)})


def get_table_freshness(table: str) -> str:
    if table not in FRESH:
        raise ValueError(f"unknown table {table!r}")
    return json.dumps({"table": table, "last_loaded": FRESH[table]})


def get_job_runs(job: str) -> str:
    if job not in RUNS_LOG:
        raise ValueError(f"unknown job {job!r}")
    lines = []
    for at, status, msg in RUNS_LOG[job]:
        lines += [f"[{at}] job={job} status={status}", f"  {msg}"]
        lines += [f"  step {i}: {'ok' if status == 'success' else 'not run'} (model {job}.sql, partition {at[:10]})" for i in range(25)]
    return "\n".join(lines)


def get_schema_changes(table: str) -> str:
    if table not in FRESH:
        raise ValueError(f"unknown table {table!r}")
    return json.dumps({"table": table, "changes_last_7d": SCHEMA_CHANGES.get(table, [])})


def run_data_quality_check(table: str) -> str:
    if table not in FRESH:
        raise ValueError(f"unknown table {table!r}")
    return json.dumps({"table": table, "checks": 14, "failed": 0, "row_count_vs_7d_avg": "+2%",
                       "null_rate_ok": True, "verdict": "PASS"})


def trigger_backfill(job: str, start: str) -> str:
    if job not in RUNS_LOG:
        raise ValueError(f"unknown job {job!r}")
    _BACKFILLS.append({"job": job, "start": start})
    return json.dumps({"backfill": f"bf_{len(_BACKFILLS):03d}", "job": job, "start": start, "status": "queued",
                       "downstream_will_rerun": ["fct_revenue"] if job == "stg_payments" else []})


def pipeline_reset() -> None:
    _BACKFILLS.clear()


def pipeline_grade(answer: str) -> dict:
    a = answer.lower()
    c = {"backfilled_stg_payments_only": [b["job"] for b in _BACKFILLS] == ["stg_payments"],
         "names_cause": "timeout" in a or "maintenance" in a or "suspended" in a,
         "names_job": "stg_payments" in a or "stg.payments" in a}
    return {"correct": all(c.values()), **c}


PIPELINE = Workload(
    key="pipeline", title="Data pipeline freshness incident (held-out)",
    task=("The Daily revenue dashboard (dash_revenue) shows data from last night. Find which upstream table or job is "
          "stale and why, make sure the raw source data is complete and passes data-quality checks before you fix "
          "anything, rule out schema changes, then trigger a backfill of only the job that needs it. "
          "Reply in at most 6 lines."),
    system="You are a data-platform on-call agent. Use the tools; never guess freshness, job status or causes.",
    tool_defs=[
        {"name": "get_dashboard", "description": "Dashboard metadata: source table and data_as_of.",
         "input_schema": _S({"dashboard_id": {"type": "string"}}, ["dashboard_id"])},
        {"name": "get_lineage", "description": "Direct upstream tables of a table, and the job that builds it.",
         "input_schema": _S({"table": {"type": "string"}}, ["table"])},
        {"name": "get_table_freshness", "description": "When a table was last loaded.",
         "input_schema": _S({"table": {"type": "string"}}, ["table"])},
        {"name": "get_job_runs", "description": "Recent runs of a job with their logs (verbose).",
         "input_schema": _S({"job": {"type": "string"}}, ["job"])},
        {"name": "get_schema_changes", "description": "Schema changes to a table in the last 7 days.",
         "input_schema": _S({"table": {"type": "string"}}, ["table"])},
        {"name": "run_data_quality_check", "description": "Run the data-quality suite on a table. SLOW (scans the table). Read-only.",
         "input_schema": _S({"table": {"type": "string"}}, ["table"])},
        {"name": "trigger_backfill", "description": "Queue a backfill of a job from a start time (WRITE).",
         "input_schema": _S({"job": {"type": "string"}, "start": {"type": "string"}}, ["job", "start"])},
    ],
    funcs={"get_dashboard": get_dashboard, "get_lineage": get_lineage, "get_table_freshness": get_table_freshness,
           "get_job_runs": get_job_runs, "get_schema_changes": get_schema_changes,
           "run_data_quality_check": run_data_quality_check, "trigger_backfill": trigger_backfill},
    latency={"get_dashboard": 0.3, "get_lineage": 0.4, "get_table_freshness": 0.5, "get_job_runs": 0.8,
             "get_schema_changes": 0.5, "run_data_quality_check": 12.0, "trigger_backfill": 0.5},
    grade=pipeline_grade, side_effects={"trigger_backfill"},
)
PIPELINE.reset = pipeline_reset

HELDOUT = {"refund": REFUND, "pipeline": PIPELINE}
