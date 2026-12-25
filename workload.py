"""A workload is an agent job: tools (with latency and side-effect flags), a task, and a grader.

Two workloads ship:
  incident  on-call SRE triage: fan-out over 8 services, large metrics payloads, one slow load test
  approval  change approval: 3 small, sequential calls and one write (side effect). The right
            tuning here is "change almost nothing", so the tuner must not blindly apply new features.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Callable

import world


@dataclass
class Workload:
    key: str
    title: str
    task: str
    system: str
    tool_defs: list[dict]
    funcs: dict[str, Callable[..., str]]
    latency: dict[str, float]
    grade: Callable[[str], dict]
    side_effects: set[str] = field(default_factory=set)  # tools that change the world: never async, never code-called
    reset: Callable[[], None] | None = None  # clears world state between runs (for graders that check writes)

    def call(self, name: str, args: dict, latency_override: dict | None = None) -> str:
        if name not in self.funcs:
            raise ValueError(f"unknown tool {name!r}")
        time.sleep((latency_override or {}).get(name, self.latency[name]))
        return self.funcs[name](**args)


INCIDENT = Workload(
    key="incident", title="On-call incident triage", task=world.TASK, system=world.SYSTEM,
    tool_defs=world.TOOL_DEFS, funcs=world.FUNCS, latency=world.LATENCY, grade=world.grade,
)

# --- approval: small sequential workflow with a write --------------------------------------------
_CR = {"CR-2291": {"id": "CR-2291", "service": "payments", "change": "rollback to v4.1.3", "risk": "low",
                   "requested_by": "alice"}}
_ONCALL = {"payments": {"primary": "bob", "secondary": "carol"}}
_APPROVALS: list[dict] = []


def get_change_request(cr_id: str) -> str:
    if cr_id not in _CR:
        raise ValueError(f"unknown change request {cr_id!r}")
    return json.dumps(_CR[cr_id])


def get_oncall(service: str) -> str:
    if service not in _ONCALL:
        raise ValueError(f"unknown service {service!r}")
    return json.dumps(_ONCALL[service])


def post_approval(cr_id: str, approver: str, decision: str) -> str:
    if cr_id not in _CR or decision not in ("approve", "reject"):
        raise ValueError("invalid approval")
    if approver != _ONCALL[_CR[cr_id]["service"]]["primary"]:  # enforced in code, not trusted to the model
        raise ValueError(f"{approver} is not the primary on-call for {_CR[cr_id]['service']}")
    _APPROVALS.append({"cr": cr_id, "approver": approver, "decision": decision})
    return json.dumps({"recorded": True, "cr": cr_id, "decision": decision, "approver": approver})


_S = lambda props, req: {"type": "object", "properties": props, "required": req, "additionalProperties": False}
APPROVAL = Workload(
    key="approval", title="Change approval (sequential, has a write)",
    task=("Change request CR-2291 needs approval. Look it up, find the primary on-call for its service, and record "
          "an approval by that person if the risk is low (reject otherwise). Reply in one line with the decision and approver."),
    system="You are a release-management agent. Use the tools; never invent people or IDs.",
    tool_defs=[
        {"name": "get_change_request", "description": "Fetch a change request. Returns JSON {id, service, change, risk, requested_by}.",
         "input_schema": _S({"cr_id": {"type": "string"}}, ["cr_id"])},
        {"name": "get_oncall", "description": "On-call rota for a service. Returns JSON {primary, secondary}.",
         "input_schema": _S({"service": {"type": "string"}}, ["service"])},
        {"name": "post_approval", "description": "Record an approve/reject decision on a change request (WRITE).",
         "input_schema": _S({"cr_id": {"type": "string"}, "approver": {"type": "string"},
                             "decision": {"type": "string", "enum": ["approve", "reject"]}}, ["cr_id", "approver", "decision"])},
    ],
    funcs={"get_change_request": get_change_request, "get_oncall": get_oncall, "post_approval": post_approval},
    latency={"get_change_request": 0.4, "get_oncall": 0.3, "post_approval": 0.5},
    grade=lambda a: (lambda c: {"correct": all(c.values()), **c})({"approve": "approv" in a.lower(), "bob": "bob" in a.lower()}),
    side_effects={"post_approval"},
)

class _Workloads(dict):
    """Registry. The unseen CI workflow (workload_ci.py, frozen) is loaded on first use, so importing either
    module first works."""

    def __missing__(self, key):
        if key == "ci":
            from workload_ci import CI
            self[key] = CI
            return CI
        if key == "ci_fixed":
            self[key] = _ci_fixed()
            return self[key]
        raise KeyError(key)


def _ci_fixed() -> Workload:
    """The CI workflow with the tool-contract bottleneck AgentCoz found fixed: get_test_history also
    accepts the full test id the job logs print (`tests/x.py::name`), and its description says so.
    Everything else is the frozen workload_ci.CI, unchanged."""
    import copy
    import dataclasses
    from workload_ci import CI, get_test_history

    def tolerant(test_name: str) -> str:
        return get_test_history(test_name.split("::")[-1])

    defs = copy.deepcopy(CI.tool_defs)
    for d in defs:
        if d["name"] == "get_test_history":
            d["description"] += " Accepts the short test name or the full id from the logs (path::name)."
    return dataclasses.replace(CI, key="ci_fixed", title=CI.title + " (tool contract fixed)",
                               tool_defs=defs, funcs={**CI.funcs, "get_test_history": tolerant})


WORKLOADS = _Workloads({w.key: w for w in (INCIDENT, APPROVAL)})
try:
    from workload_ci import CI as _CI  # noqa: E402
    WORKLOADS[_CI.key] = _CI
except ImportError:  # workload_ci is importing this module right now; __missing__ loads it later
    pass
