"""Images for the README: two animated SVGs and the paper's diagrams on a white background.

    .venv/bin/python docs/readme/make_assets.py

flow.svg  animated code flow (record -> analyze -> replay -> plan -> apply -> verify, with the recalibration loop)
race.svg  a real recorded pair (held-out refund agent, pair 1) replayed as a race, timings from runs/
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "paper"))
import diagrams  # noqa: E402
from viz import timeline_rows  # noqa: E402

BLUE, ORANGE, GREEN, AMBER, GRAY = "#257de0", "#f47230", "#00b894", "#f2a600", "#9c9c9c"
FONT = "font-family=\"-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif\""
MONO = "font-family=\"ui-monospace, SFMono-Regular, Menlo, monospace\""


def white(svg: str) -> str:
    """Give a diagram a white card so it reads in GitHub's dark mode too."""
    head, rest = svg.split(">", 1)
    return head + '><rect x="-6" y="-6" width="10000" height="10000" fill="#ffffff"/>' + rest


# ------------------------------------------------------------------ animated code flow
def flow() -> str:
    steps = [("Record", "agent.py", "Agent.run()", BLUE),
             ("Analyze", "profiler.py", "build()", BLUE),
             ("Replay", "profiler.py", "replay()", BLUE),
             ("Plan", "profiler.py", "plan()", ORANGE),
             ("Apply", "tune.py", "config diff", ORANGE),
             ("Verify live", "tune.py", "live pairs", GREEN)]
    T, n = 9.0, len(steps)
    W, G, Y, H = 112, 18, 46, 74
    x0 = 10
    css = [f"@keyframes dot {{0% {{transform: translateX(0px)}} 90% {{transform: translateX({(n - 1) * (W + G)}px)}} "
           f"100% {{transform: translateX({(n - 1) * (W + G)}px)}}}}",
           ".dot { animation: dot %.1fs linear infinite; }" % T,
           "@keyframes dash { to { stroke-dashoffset: -36; } }",
           ".loop { stroke-dasharray: 6 6; animation: dash 1.2s linear infinite; }"]
    body = []
    for i, (title, file, fn, col) in enumerate(steps):
        a, b = i / n * 90, (i + 1) / n * 90
        css.append(f"@keyframes hl{i} {{0%, {a:.1f}% {{fill-opacity: .08; stroke-width: 1.5}} "
                   f"{a + 2:.1f}%, {b - 2:.1f}% {{fill-opacity: .28; stroke-width: 3}} "
                   f"{b:.1f}%, 100% {{fill-opacity: .08; stroke-width: 1.5}}}}")
        css.append(f".b{i} {{ animation: hl{i} {T:.1f}s linear infinite; }}")
        x = x0 + i * (W + G)
        body.append(f'<rect class="b{i}" x="{x}" y="{Y}" width="{W}" height="{H}" rx="10" fill="{col}" '
                    f'fill-opacity=".08" stroke="{col}" stroke-width="1.5"/>')
        body.append(f'<text x="{x + 12}" y="{Y + 20}" font-size="11" fill="{col}" font-weight="700">{i + 1}</text>')
        body.append(f'<text x="{x + W / 2}" y="{Y + 30}" font-size="14" font-weight="700" fill="#1f2328" '
                    f'text-anchor="middle">{title}</text>')
        body.append(f'<text x="{x + W / 2}" y="{Y + 49}" font-size="11" fill="#59636e" text-anchor="middle" {MONO}>{file}</text>')
        body.append(f'<text x="{x + W / 2}" y="{Y + 63}" font-size="11" fill="#59636e" text-anchor="middle" {MONO}>{fn}</text>')
        if i < n - 1:
            body.append(f'<line x1="{x + W + 2}" y1="{Y + H / 2}" x2="{x + W + G - 3}" y2="{Y + H / 2}" '
                        f'stroke="#8c959f" stroke-width="2" marker-end="url(#ah)"/>')
    rx, vx = x0 + 2 * (W + G) + W / 2, x0 + 5 * (W + G) + W / 2
    body.append(f'<path class="loop" d="M{vx},{Y + H + 2} C{vx},{Y + H + 52} {rx},{Y + H + 52} {rx},{Y + H + 6}" '
                f'fill="none" stroke="{GREEN}" stroke-width="2" marker-end="url(#ahg)"/>')
    body.append(f'<text x="{(rx + vx) / 2}" y="{Y + H + 58}" font-size="12" fill="#1f2328" text-anchor="middle">'
                f'a missed prediction is measured and recalibrates the replay</text>')
    body.append(f'<circle class="dot" cx="{x0 + W / 2}" cy="{Y - 12}" r="6" fill="{ORANGE}"/>')
    body.append(f'<text x="{x0 + W / 2}" y="20" font-size="12" fill="#59636e" text-anchor="middle">live (Claude API)</text>')
    body.append(f'<text x="{x0 + 2 * (W + G) + W / 2}" y="20" font-size="12" fill="#59636e" text-anchor="middle">'
                f'offline: runs in seconds, no API cost</text>')
    body.append(f'<text x="{x0 + 5 * (W + G) + W / 2}" y="20" font-size="12" fill="#59636e" text-anchor="middle">live (Claude API)</text>')
    w = x0 * 2 + n * W + (n - 1) * G
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} 200" {FONT}>'
            f'<style>{" ".join(css)}</style>'
            f'<rect width="{w}" height="200" rx="12" fill="#ffffff"/>'
            '<defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">'
            '<path d="M0,0 L10,5 L0,10 z" fill="#8c959f"/></marker>'
            f'<marker id="ahg" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">'
            f'<path d="M0,0 L10,5 L0,10 z" fill="{GREEN}"/></marker></defs>'
            + "".join(body) + "</svg>")


# ------------------------------------------------------------------ animated race (real data)
def race() -> str:
    d = json.loads((ROOT / "runs" / "v3-refund-20261221-211008.json").read_text())
    p = next(q for q in d["pairs"] if q["pair"] == 1)
    runs = [("Before", "all tools direct", timeline_rows(p["baseline_trace"], "b"), p["baseline_s"]),
            ("After", "fraud check async", timeline_rows(p["tuned_trace"], "t"), p["tuned_s"])]
    color = {"thinking": BLUE, "quick tool": ORANGE, "slow tool, blocking": AMBER,
             "slow tool, in the background": GREEN, "waiting for the slow tool": GRAY}
    lanes = ["Claude", "Quick tools", "Slow tool"]
    left, top, lane_h, gap = 210, 34, 22, 26
    tmax = max(r[3] for r in runs) + 0.5
    px = (820 - left - 64) / tmax
    k = 0.35                      # animation seconds per real second
    T = tmax * k + 3.0            # cycle: race, then hold the result
    pct = lambda t: t * k / T * 100
    css = [".bar { transform-box: fill-box; transform-origin: left center; }"]
    body, idx = [], 0
    y = top
    for title, sub, rows, total in runs:
        body.append(f'<text x="12" y="{y + 30}" font-size="15" font-weight="700" fill="#1f2328">{title}</text>')
        body.append(f'<text x="12" y="{y + 47}" font-size="11.5" fill="#59636e">{sub}</text>')
        for li, lane in enumerate(lanes):
            ly = y + li * lane_h
            body.append(f'<text x="{left - 8}" y="{ly + 14}" font-size="11.5" fill="#59636e" text-anchor="end">{lane}</text>')
            body.append(f'<line x1="{left}" y1="{ly + lane_h - 2}" x2="{left + tmax * px}" y2="{ly + lane_h - 2}" stroke="#eaeef2"/>')
        for r in rows:
            ly = y + lanes.index(r["lane"]) * lane_h
            a, b = pct(r["start"]), pct(r["end"])
            css.append(f"@keyframes g{idx} {{0%, {a:.2f}% {{transform: scaleX(0)}} {max(b, a + .01):.2f}%, 93% "
                       f"{{transform: scaleX(1)}} 100% {{transform: scaleX(0)}}}}")
            css.append(f".g{idx} {{ animation: g{idx} {T:.2f}s linear infinite; }}")
            w = max((r["end"] - r["start"]) * px - 1.5, 1.5)
            body.append(f'<rect class="bar g{idx}" x="{left + r["start"] * px:.1f}" y="{ly + 3}" width="{w:.1f}" '
                        f'height="{lane_h - 8}" rx="3" fill="{color[r["what"]]}"><title>{r["label"]}: '
                        f'{r["seconds"]:.1f} s</title></rect>')
            idx += 1
        e = pct(total)
        css.append(f"@keyframes f{idx} {{0%, {e:.2f}% {{opacity: 0}} {e + 1:.2f}%, 93% {{opacity: 1}} 100% {{opacity: 0}}}}")
        css.append(f".f{idx} {{ animation: f{idx} {T:.2f}s linear infinite; }}")
        fx = left + total * px
        body.append(f'<g class="f{idx}"><line x1="{fx}" y1="{y - 4}" x2="{fx}" y2="{y + 3 * lane_h}" stroke="#1f2328" '
                    f'stroke-dasharray="3 3"/><text x="{fx + 6}" y="{y + 12}" font-size="14" font-weight="700" '
                    f'fill="#1f2328">{total:.1f} s</text></g>')
        idx += 1
        y += 3 * lane_h + gap
    # playhead
    css.append(f"@keyframes ph {{0% {{transform: translateX(0px)}} {pct(tmax):.2f}% {{transform: translateX({tmax * px:.1f}px)}} "
               f"93% {{transform: translateX({tmax * px:.1f}px); opacity: 1}} 100% {{transform: translateX({tmax * px:.1f}px); opacity: 0}}}}")
    css.append(f".ph {{ animation: ph {T:.2f}s linear infinite; }}")
    body.append(f'<line class="ph" x1="{left}" y1="{top - 8}" x2="{left}" y2="{y - gap + 4}" stroke="{ORANGE}" stroke-width="2"/>')
    # verdict
    sp = p["baseline_s"] / p["tuned_s"]
    e = pct(runs[0][3])
    css.append(f"@keyframes v {{0%, {e:.2f}% {{opacity: 0}} {e + 2:.2f}%, 93% {{opacity: 1}} 100% {{opacity: 0}}}}")
    css.append(f".v {{ animation: v {T:.2f}s linear infinite; }}")
    body.append(f'<text class="v" x="{left}" y="22" font-size="14" font-weight="700" fill="{GREEN}">'
                f'{sp:.2f}× faster on this pair, same correct refund</text>')
    # legend
    lx, ly = 12, y + 6
    for name, col in (("Claude thinking", BLUE), ("quick tool", ORANGE), ("slow tool, blocking", AMBER),
                      ("slow tool, in the background", GREEN), ("Claude waiting", GRAY)):
        body.append(f'<rect x="{lx}" y="{ly}" width="12" height="12" rx="2" fill="{col}"/>'
                    f'<text x="{lx + 17}" y="{ly + 10.5}" font-size="11.5" fill="#59636e">{name}</text>')
        lx += 26 + len(name) * 6.0
    h = ly + 26
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 {h}" {FONT}>'
            f'<style>{" ".join(css)}</style><rect width="820" height="{h}" rx="12" fill="#ffffff"/>'
            + "".join(body) + "</svg>")


def main():
    (HERE / "flow.svg").write_text(flow())
    (HERE / "race.svg").write_text(race())
    for name, svg in (("problem", diagrams.problem()), ("then_now", diagrams.then_now()),
                      ("architecture", diagrams.architecture()), ("landscape", diagrams.landscape())):
        (HERE / f"{name}.svg").write_text(white(svg))
    print("wrote", ", ".join(sorted(p.name for p in HERE.glob("*.svg"))))


if __name__ == "__main__":
    main()
