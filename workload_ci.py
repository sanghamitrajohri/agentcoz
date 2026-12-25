"""Unseen evaluation workflow: CI failure triage. Frozen by SHA-256 before its first run (PROTOCOL_V2.md).

Nightly pipeline P-5521 failed in 5 jobs. Three distinct tests fail:
  test_checkout_total  real regression: commit c9f3e21 ("pricing: apply discount before tax")
  test_ws_reconnect    flaky (fails intermittently for weeks; a ws library bump is a red herring)
  test_s3_upload       flaky
The agent must classify them, confirm the regression by reproducing the test at the bad commit and
its parent (a slow tool), name the owning team, and quarantine only the flaky tests (a write).
"""
from __future__ import annotations

import json

from workload import Workload

COMMITS = [  # oldest first
    {"sha": "b12e9aa", "time": "2026-12-20 18:10", "message": "net: bump websocket client to 12.1", "files": ["requirements.txt"]},
    {"sha": "c9f3e21", "time": "2026-12-20 21:44", "message": "pricing: apply discount before tax", "files": ["src/pricing/discount.py"]},
    {"sha": "a71c0de", "time": "2026-12-21 01:05", "message": "docs: update README", "files": ["docs/README.md"]},
]
PARENT = {"a71c0de": "c9f3e21", "c9f3e21": "b12e9aa", "b12e9aa": "f00ba47"}
TESTS = {
    "test_checkout_total": {"file": "tests/pricing/test_checkout_total.py",
                            "error": "AssertionError: expected total 107.99, got 112.31",
                            "history": "P" * 18 + "FF", "bad_since": "c9f3e21"},
    "test_ws_reconnect": {"file": "tests/net/test_ws_reconnect.py", "error": "TimeoutError: reconnect took > 5s",
                          "history": "PPFPPPPPFPPPPFPPPPPF", "bad_since": None},
    "test_s3_upload": {"file": "tests/storage/test_s3_upload.py", "error": "ConnectionResetError: [Errno 54]",
                       "history": "PPPPPFPPPPPPFPPPPPPF", "bad_since": None},
}
JOBS = {"unit-1": "test_checkout_total", "unit-2": "test_ws_reconnect", "integ-1": "test_s3_upload",
        "integ-2": "test_checkout_total", "e2e-1": "test_ws_reconnect"}
OWNERS = {"src/pricing/": "team-pricing", "src/net/": "team-platform", "docs/": "team-docs", "requirements.txt": "team-platform"}
_QUARANTINED: set[str] = set()


def get_pipeline(pipeline_id: str) -> str:
    if pipeline_id != "P-5521":
        raise ValueError(f"unknown pipeline {pipeline_id!r}")
    return json.dumps({"pipeline": "P-5521", "status": "failed", "head_commit": "a71c0de",
                       "failed_jobs": list(JOBS), "passed_jobs": 37})


def get_job_log(job_id: str) -> str:
    if job_id not in JOBS:
        raise ValueError(f"unknown job {job_id!r}")
    test = JOBS[job_id]
    t = TESTS[test]
    noise = "\n".join(f"PASSED tests/suite_{job_id}/test_case_{i:03d}.py::test_case_{i:03d} [{i % 100}%]" for i in range(60))
    return (f"== job {job_id} @ a71c0de ==\n{noise}\n"
            f"FAILED {t['file']}::{test} - {t['error']}\n== 1 failed, 60 passed ==")


def get_test_history(test_name: str) -> str:
    if test_name not in TESTS:
        raise ValueError(f"unknown test {test_name!r}")
    h = TESTS[test_name]["history"]
    return json.dumps({"test": test_name, "last_20_nightlies_oldest_first": h, "failures": h.count("F")})


def get_commits(since: str) -> str:
    return json.dumps([c for c in COMMITS if c["time"][:10] >= since[:10]])


def reproduce_test(test_name: str, commit: str) -> str:
    if test_name not in TESTS or commit not in PARENT:
        raise ValueError("unknown test or commit")
    t = TESTS[test_name]
    order = [c["sha"] for c in COMMITS]
    fails = t["bad_since"] is not None and order.index(commit) >= order.index(t["bad_since"])
    return json.dumps({"test": test_name, "commit": commit, "runs": 10, "failed": 10 if fails else 0,
                       "verdict": "FAILS deterministically" if fails else "PASSES"})


def get_code_owner(path: str) -> str:
    for prefix, team in OWNERS.items():
        if path.startswith(prefix):
            return json.dumps({"path": path, "owner": team})
    return json.dumps({"path": path, "owner": "unknown"})


def quarantine_test(test_name: str) -> str:
    if test_name not in TESTS:
        raise ValueError(f"unknown test {test_name!r}")
    _QUARANTINED.add(test_name)
    return json.dumps({"quarantined": test_name, "all_quarantined": sorted(_QUARANTINED)})


def reset() -> None:
    _QUARANTINED.clear()


def grade(answer: str) -> dict:
    a = answer.lower()
    c = {"commit": "c9f3e21" in a, "test": "test_checkout_total" in a, "owner": "team-pricing" in a,
         "quarantine_exact": _QUARANTINED == {"test_ws_reconnect", "test_s3_upload"}}
    return {"correct": all(c.values()), **c}


_S = lambda props, req: {"type": "object", "properties": props, "required": req, "additionalProperties": False}
CI = Workload(
    key="ci", title="CI failure triage (unseen)",
    task=("Nightly pipeline P-5521 failed. Work out which failing tests are flaky and which are a real regression. "
          "For the real regression, find the commit that caused it, confirm it by reproducing the test at that commit "
          "and at its parent, and name the team that owns the changed file. Quarantine the flaky tests, and only those. "
          "Reply in at most 6 lines."),
    system="You are a CI triage agent. Use the tools; never guess test results, commits or owners.",
    tool_defs=[
        {"name": "get_pipeline", "description": "Pipeline summary. Returns JSON {status, head_commit, failed_jobs, passed_jobs}.",
         "input_schema": _S({"pipeline_id": {"type": "string"}}, ["pipeline_id"])},
        {"name": "get_job_log", "description": "Full log of one CI job (large). FAILED lines name the failing test and error.",
         "input_schema": _S({"job_id": {"type": "string"}}, ["job_id"])},
        {"name": "get_test_history", "description": "Pass/fail of a test over the last 20 nightlies, oldest first ('P'/'F').",
         "input_schema": _S({"test_name": {"type": "string"}}, ["test_name"])},
        {"name": "get_commits", "description": "Commits since a date (YYYY-MM-DD), oldest first, with the files each touched.",
         "input_schema": _S({"since": {"type": "string"}}, ["since"])},
        {"name": "reproduce_test", "description": "Run one test 10 times at a given commit in a clean sandbox. SLOW: takes minutes. Read-only.",
         "input_schema": _S({"test_name": {"type": "string"}, "commit": {"type": "string"}}, ["test_name", "commit"])},
        {"name": "get_code_owner", "description": "Owning team of a file path. Returns JSON {path, owner}.",
         "input_schema": _S({"path": {"type": "string"}}, ["path"])},
        {"name": "quarantine_test", "description": "Quarantine a test so it no longer blocks the pipeline (WRITE).",
         "input_schema": _S({"test_name": {"type": "string"}}, ["test_name"])},
    ],
    funcs={"get_pipeline": get_pipeline, "get_job_log": get_job_log, "get_test_history": get_test_history,
           "get_commits": get_commits, "reproduce_test": reproduce_test, "get_code_owner": get_code_owner,
           "quarantine_test": quarantine_test},
    latency={"get_pipeline": 0.4, "get_job_log": 1.0, "get_test_history": 0.6, "get_commits": 0.5,
             "reproduce_test": 15.0, "get_code_owner": 0.3, "quarantine_test": 0.4},
    grade=grade, side_effects={"quarantine_test"},
)
CI.reset = reset
