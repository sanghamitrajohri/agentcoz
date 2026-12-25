"""Run the race from the terminal and save it to runs/<timestamp>.json (the dashboard can replay it).

    python race.py                      # live if credentials exist, else simulated
    python race.py --sim                # offline rehearsal, no API calls
    python race.py --effort medium --fast --load-test 30 --lanes classic ptc_async
"""
from __future__ import annotations

import argparse
import json
import threading
import time
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))

import lanes  # noqa: E402

RUNS = Path(__file__).with_name("runs")


def run_race(keys, live, effort="low", fast=False, load_test_s=20.0, on_tick=None):
    client = None
    if live:
        import anthropic
        client = anthropic.Anthropic(max_retries=10)  # a short overload must not kill a lane mid-load-test
    racers = lanes.make_lanes(keys, live, effort=effort, fast=fast, load_test_s=load_test_s, client=client)
    threads = [threading.Thread(target=r.run, daemon=True) for r in racers]
    for th in threads:
        th.start()
    while any(th.is_alive() for th in threads):
        if on_tick:
            on_tick([r.trace.snapshot() for r in racers])
        time.sleep(0.25)
    snaps = [r.trace.snapshot() for r in racers]
    if on_tick:
        on_tick(snaps)
    return save(snaps, live=live, effort=effort, fast=fast, load_test_s=load_test_s)


def save(snaps, **meta) -> dict:
    RUNS.mkdir(exist_ok=True)
    run = {"when": datetime.now().isoformat(timespec="seconds"), "model": lanes.MODEL, **meta, "lanes": snaps}
    path = RUNS / f"{datetime.now():%Y%m%d-%H%M%S}{'' if meta.get('live') else '-sim'}.json"
    path.write_text(json.dumps(run, indent=2))
    run["path"] = str(path)
    return run


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sim", action="store_true", help="offline rehearsal, no API calls")
    ap.add_argument("--effort", default="low", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--fast", action="store_true", help="fast mode (2x price, faster output)")
    ap.add_argument("--load-test", type=float, default=20.0, help="seconds the slow tool takes")
    ap.add_argument("--lanes", nargs="+", default=list(lanes.LANES), choices=list(lanes.LANES))
    a = ap.parse_args()
    live = not a.sim and lanes.have_credentials()
    if not a.sim and not live:
        print("No credentials found (run `ant auth login` or set ANTHROPIC_API_KEY): running SIMULATED.\n")
    run = run_race(a.lanes, live, a.effort, a.fast, a.load_test)
    print(f"{'lane':<30}{'status':<8}{'wall s':>8}{'reqs':>6}{'tools':>7}{'in tok':>9}{'out tok':>9}{'$':>9}  correct")
    for s in run["lanes"]:
        u = s["usage"]
        tin = u["input"] + u["cache_read"] + u["cache_write"]
        print(f"{s['title']:<30}{s['status']:<8}{s['elapsed_s']:>8.1f}{s['requests']:>6}{s['tool_calls']:>7}"
              f"{tin if live else '-':>9}{u['output'] if live else '-':>9}{format(s['cost_usd'], '.4f') if live else '-':>9}  "
              f"{s['grade'].get('correct')}" + (f"  {s['error']}" if s["error"] else ""))
    for s in run["lanes"]:
        print(f"\n--- {s['title']}\n{s['answer'] or s['error']}")
    print(f"\nsaved {run['path']}" + ("" if live else "   (SIMULATED: timings are made up, not measurements)"))


if __name__ == "__main__":
    main()
