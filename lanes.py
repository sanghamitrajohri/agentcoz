"""ToolRace lanes: four fixed tool-mode presets on the incident workload, built on agent.Agent.

  classic    all tools direct, one call per model turn (how agents worked in 2024)
  parallel   all tools direct, several calls per turn
  ptc        every tool called from Claude's code (programmatic tool calling)
  ptc_async  ptc, but slow tools are direct + async (answered `running`, result sent later)

AgentCoz (tune.py) replaces these presets with a plan computed from the agent's own trace.
"""
from __future__ import annotations

from agent import FALLBACK_BETA, MAX_WAIT_SECONDS, MODEL, Agent, have_credentials  # noqa: F401
from sim import SimAgent
from workload import INCIDENT

SLOW = {n for n, s in INCIDENT.latency.items() if s >= 5}

LANES = {
    "classic":   {"title": "Classic: one call per turn", "parallel": False, "preset": "direct"},
    "parallel":  {"title": "Parallel tool calls",         "parallel": True,  "preset": "direct"},
    "ptc":       {"title": "Programmatic tool calling",   "parallel": True,  "preset": "code"},
    "ptc_async": {"title": "Programmatic + async tools",  "parallel": True,  "preset": "code+async"},
}


def lane_modes(key: str) -> dict[str, str]:
    preset = LANES[key]["preset"]
    names = [d["name"] for d in INCIDENT.tool_defs]
    if preset == "direct":
        return {n: "direct" for n in names}
    if preset == "code":
        return {n: "code" for n in names}
    return {n: ("async" if n in SLOW else "code") for n in names}


class Lane(Agent):
    def __init__(self, key: str, effort: str = "low", fast: bool = False, load_test_s: float = 20.0, client=None):
        super().__init__(INCIDENT, lane_modes(key), lane=key, title=LANES[key]["title"], parallel=LANES[key]["parallel"],
                         effort=effort, fast=fast, latency_override={"run_load_test": load_test_s}, client=client)


def make_lanes(keys, live: bool, effort="low", fast=False, load_test_s=20.0, client=None):
    if live:
        return [Lane(k, effort=effort, fast=fast, load_test_s=load_test_s, client=client) for k in keys]
    return [SimAgent(INCIDENT, lane_modes(k), lane=k, title=LANES[k]["title"], parallel=LANES[k]["parallel"],
                     latency_override={"run_load_test": load_test_s}) for k in keys]
