"""Hand-drawn explanatory diagrams for the paper (schematic, not measured data)."""

BLUE, ORANGE, AMBER, GREEN, GRAY = "#257de0", "#f47230", "#f2a600", "#00b894", "#9c9c9c"
FONT = 'font-family="Helvetica Neue, Helvetica, Arial, sans-serif"'
ARROW = ('<defs><marker id="{id}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
         'orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#444"/></marker></defs>')


def _t(x, y, s, size=10.5, fill="#151515", anchor="start", weight="400", italic=False):
    st = ' font-style="italic"' if italic else ""
    return (f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" text-anchor="{anchor}" '
            f'font-weight="{weight}"{st}>{s}</text>')


# ---------------------------------------------------------------- Figure 1: the problem
def _seg(x0, scale, y, a, b, color, h=12, idle=False):
    x, w = x0 + a * scale, max((b - a) * scale - 2, 1)
    if idle:
        return (f'<rect x="{x}" y="{y + h / 2 - 1}" width="{w}" height="2" fill="{GRAY}"/>')
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="3" fill="{color}"/>'


def _panel(x0, title, sub, direct, asyn, bg, end_d, end_a, verdict, good):
    scale, out = 1.15, []
    out.append(_t(x0, 18, title, 11.5, weight="600"))
    out.append(_t(x0, 33, sub, 9.5, "#555"))
    rows = [("Direct", 52, direct, None, end_d), ("Background", 104, asyn, bg, end_a)]
    for name, y, segs, bgseg, end in rows:
        out.append(_t(x0, y + 10, name, 10, "#333", weight="600"))
        lx = x0 + 70
        for a, b, kind in segs:
            out.append(_seg(lx, scale, y, a, b, {"c": BLUE, "q": ORANGE, "s": AMBER, "w": BLUE}.get(kind, GRAY),
                            idle=(kind == "i")))
        if bgseg:
            a, b = bgseg
            out.append(_seg(lx, scale, y + 18, a, b, AMBER, h=10))
            out.append(_t(lx + a * scale + 4, y + 37, "slow tool runs in the background", 8.5, "#666"))
        ex = lx + end * scale
        out.append(f'<line x1="{ex}" y1="{y - 4}" x2="{ex}" y2="{y + 30}" stroke="#151515" stroke-width="1" '
                   f'stroke-dasharray="2 2"/>')
        out.append(_t(ex + 4, y + 10, f"{end} s", 9.5, "#151515", weight="600"))
    col = "#0a7a3e" if good else "#c0392b"
    out.append(_t(x0, 172, verdict, 10.5, col, weight="600"))
    return "".join(out)


def problem():
    # times in seconds (schematic). c = Claude, q = quick tools, s = slow tool, i = Claude idle
    a_direct = [(0, 15, "c"), (15, 25, "q"), (25, 40, "c"), (40, 115, "s"), (115, 130, "c"),
                (130, 140, "q"), (140, 155, "c"), (155, 170, "c")]
    a_async = [(0, 15, "c"), (15, 25, "q"), (25, 40, "c"), (40, 55, "c"), (55, 65, "q"), (65, 80, "c"),
               (80, 115, "i"), (115, 130, "c")]
    b_direct = [(0, 15, "c"), (15, 25, "q"), (25, 40, "c"), (40, 55, "c"), (55, 65, "q"), (65, 80, "c"),
                (80, 155, "s"), (155, 170, "c")]
    b_async = [(0, 15, "c"), (15, 25, "q"), (25, 40, "c"), (40, 55, "c"), (55, 65, "q"), (65, 80, "c"),
               (80, 92, "w"), (92, 155, "i"), (155, 167, "w"), (167, 182, "c")]
    legend_y = 198
    leg = [(BLUE, "Claude working"), (ORANGE, "quick tools"), (AMBER, "slow tool"), (GRAY, "Claude waiting (idle)")]
    lg, x = [], 4
    for c, s in leg:
        if c == GRAY:
            lg.append(f'<rect x="{x}" y="{legend_y + 4}" width="14" height="2" fill="{c}"/>')
        else:
            lg.append(f'<rect x="{x}" y="{legend_y}" width="14" height="10" rx="2" fill="{c}"/>')
        lg.append(_t(x + 19, legend_y + 9, s, 9.5, "#333"))
        x += 30 + len(s) * 5.6
    return (f'<svg viewBox="0 0 720 212" xmlns="http://www.w3.org/2000/svg" {FONT}>'
            + _panel(4, "A. Claude has other work to do", "the slow tool's result is needed only at the end",
                     a_direct, a_async, (40, 115), 170, 130, "Background is faster: 170 s → 130 s", True)
            + f'<line x1="362" y1="6" x2="362" y2="180" stroke="#e3e3e3"/>'
            + _panel(372, "B. The slow tool is the last step", "nothing left to do while it runs",
                     b_direct, b_async, (80, 155), 170, 182, "Background is slower: 170 s → 182 s", False)
            + "".join(lg) + "</svg>")


# ---------------------------------------------------------------- Figure 2: today vs AgentCoz
def _box(x, y, w, h, l1, l2, fill, stroke, size=10.5):
    return (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="7" fill="{fill}" stroke="{stroke}"/>'
            + _t(x + w / 2, y + h / 2 - 2, l1, size, "#151515", "middle", "600")
            + _t(x + w / 2, y + h / 2 + 12, l2, 9, "#444", "middle"))


def _arrow(x1, y1, x2, y2, mid="a"):
    return (f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="#444" stroke-width="1.4" '
            f'marker-end="url(#{mid})"/>')


def then_now():
    out = [f'<svg viewBox="0 0 720 278" xmlns="http://www.w3.org/2000/svg" {FONT}>', ARROW.format(id="tn")]
    # Today
    out.append(f'<rect x="0" y="0" width="720" height="112" rx="10" fill="#f6f6f6"/>')
    out.append(_t(14, 22, "Today: chosen by guesswork", 12, "#151515", weight="600"))
    xs, w = [14, 190, 366, 542], 158
    boxes = [("Read the API docs", "three ways to call a tool"), ("Guess a mode per tool", "often “make it async”"),
             ("Deploy the change", "side-effect tools included"), ("Hope it is faster", "nobody measures")]
    for x, (a, b) in zip(xs, boxes):
        out.append(_box(x, 36, w, 46, a, b, "#ffffff", "#b5b5b5"))
    for x in xs[:-1]:
        out.append(_arrow(x + w + 2, 59, x + w + 16, 59, "tn"))
    out.append(_t(14, 102, "Risk: the agent can get slower or costlier unnoticed (Figure 1B), "
                  "and a refund or write may be run in a way it was never tested.", 9.5, "#c0392b"))
    # AgentCoz
    y0 = 126
    out.append(f'<rect x="0" y="{y0}" width="720" height="152" rx="10" fill="#eef4fd"/>')
    out.append(_t(14, y0 + 22, "With AgentCoz: measured, predicted, verified", 12, "#151515", weight="600"))
    xs, w = [14, 156, 298, 440, 582], 124
    boxes = [("Record runs", "K normal runs", "#ffffff", BLUE), ("Replay options", "every mode mix", "#ffffff", BLUE),
             ("Keep safe wins", "wins every run", "#fff3e8", ORANGE), ("Apply", "one config change", "#fff3e8", ORANGE),
             ("Verify live", "predicted vs real", "#e6f8f3", GREEN)]
    for x, (a, b, f, s) in zip(xs, boxes):
        out.append(_box(x, y0 + 36, w, 46, a, b, f, s))
    for x in xs[:-1]:
        out.append(_arrow(x + w + 2, y0 + 59, x + w + 16, y0 + 59, "tn"))
    out.append(f'<path d="M644,{y0 + 82} C644,{y0 + 108} 218,{y0 + 108} 218,{y0 + 86}" fill="none" stroke="{GRAY}" '
               f'stroke-width="1.4" stroke-dasharray="5 4" marker-end="url(#tn)"/>')
    out.append(_t(431, y0 + 120, "a miss recalibrates the replay", 9.5, "#555", "middle"))
    out.append(_t(14, y0 + 142, "Guarantees: side-effect tools never change · cost stays within budget · "
                  "says “no change” when nothing wins every run.", 9.5, "#0a7a3e"))
    out.append("</svg>")
    return "".join(out)


# ---------------------------------------------------------------- Figure 3: architecture
def architecture():
    out = [f'<svg viewBox="0 0 720 306" xmlns="http://www.w3.org/2000/svg" {FONT}>', ARROW.format(id="ar")]
    # offline band
    out.append(f'<rect x="120" y="30" width="370" height="228" rx="10" fill="#f6f8fb" stroke="#dfe5ee" '
               f'stroke-dasharray="4 3"/>')
    out.append(_t(305, 46, "offline: runs in seconds, no API calls", 9.5, "#555", "middle", italic=True))
    out.append(_t(60, 144, "live (Claude API)", 9, "#555", "middle", italic=True))
    out.append(_t(674, 144, "live (Claude API)", 9, "#555", "middle", italic=True))
    W, H, Y = 104, 64, 62
    top = [(8, "Recorder", "trace store:", "requests, tools, tokens", "#eef4fd", BLUE),
           (130, "Analyzer", "critical path,", "data-flow inference", "#eef4fd", BLUE),
           (252, "Replay engine", "re-times the run", "under each mode", "#eef4fd", BLUE),
           (374, "Planner", "search + robust", "filter + tie-break", "#fff3e8", ORANGE),
           (496, "Apply", "per-tool mode", "config change", "#fff3e8", ORANGE),
           (608, "Live verifier", "alternating", "base/tuned pairs", "#e6f8f3", GREEN)]
    for x, t, a, b, f, s in top:
        w = W if x != 608 else 104
        out.append(f'<rect x="{x}" y="{Y}" width="{w}" height="{H}" rx="7" fill="{f}" stroke="{s}"/>')
        out.append(_t(x + w / 2, Y + 21, t, 11, "#151515", "middle", "600"))
        out.append(_t(x + w / 2, Y + 38, a, 9, "#444", "middle"))
        out.append(_t(x + w / 2, Y + 51, b, 9, "#444", "middle"))
    for x in (8, 130, 252, 374):
        out.append(_arrow(x + W + 2, Y + H / 2, x + 122 - 2, Y + H / 2, "ar"))
    out.append(_arrow(496 + W + 2, Y + H / 2, 606, Y + H / 2, "ar"))
    # bottom row
    BY, BH = 196, 54
    bottom = [(130, "Retry detector", "flags tool-contract bugs"), (252, "Calibration store", "versioned constants"),
              (374, "Prediction log", "fixed before live runs")]
    for x, t, a in bottom:
        out.append(f'<rect x="{x}" y="{BY}" width="{W}" height="{BH}" rx="7" fill="#ffffff" stroke="#9c9c9c"/>')
        out.append(_t(x + W / 2, BY + 22, t, 10, "#151515", "middle", "600"))
        out.append(_t(x + W / 2, BY + 38, a, 8.5, "#444", "middle"))
    out.append(_arrow(182, Y + H + 2, 182, BY - 2, "ar"))
    out.append(_arrow(304, BY - 2, 304, Y + H + 2, "ar"))
    out.append(_arrow(426, Y + H + 2, 426, BY - 2, "ar"))
    out.append(_t(310, BY - 26, "overheads", 8.5, "#555"))
    out.append(_t(432, BY - 26, "prediction", 8.5, "#555"))
    # verifier feedback to calibration
    out.append(f'<line x1="630" y1="{Y + H}" x2="630" y2="223" stroke="#444" stroke-width="1.4"/>')
    out.append(_arrow(630, 223, 480, 223, "ar"))
    out.append(_t(555, 216, "measured times: compare", 8.5, "#555", "middle"))
    out.append(f'<path d="M630,223 L630,282 L304,282 L304,{BY + BH + 2}" fill="none" stroke="{GRAY}" '
               f'stroke-width="1.4" stroke-dasharray="5 4" marker-end="url(#ar)"/>')
    out.append(_t(467, 298, "measured miss → new calibration version", 9.5, "#555", "middle"))
    # inputs
    out.append(_t(426, 18, "side-effect flags, cost budget β", 9.5, "#151515", "middle", "600"))
    out.append(_arrow(426, 24, 426, Y - 2, "ar"))
    out.append(_t(60, 18, "agent + its tools", 9.5, "#151515", "middle", "600"))
    out.append(_arrow(60, 24, 60, Y - 2, "ar"))
    out.append("</svg>")
    return "".join(out)


ALGORITHM = """<div class="algo"><div class="algo-h"><b>Algorithm 1</b> AgentCoz: tune one agent</div>
<ol>
<li><b>Input:</b> agent <i>A</i> with tools <i>T</i>; side-effect tools <i>S</i> &sub; <i>T</i>; cost budget <i>&beta;</i>;
profiling runs <i>K</i>; verification pairs <i>N</i></li>
<li><i>P</i> &larr; record <i>K</i> runs of <i>A</i> with every tool <span class="sc">direct</span></li>
<li><b>for each</b> run <i>p</i> &isin; <i>P</i>: find its critical path and infer data flow between its tool calls</li>
<li><i>C</i> &larr; all assignments <i>m</i>: <i>T</i> &rarr; {<span class="sc">direct</span>, <span class="sc">code</span>,
<span class="sc">async</span>} with <i>m</i>(<i>s</i>) = <span class="sc">direct</span> for every <i>s</i> &isin; <i>S</i></li>
<li><b>for each</b> <i>m</i> &isin; <i>C</i>: replay every <i>p</i> &isin; <i>P</i> under <i>m</i> &rarr; time <i>t<sub>p</sub></i>(<i>m</i>), steady-state cost <i>c<sub>p</sub></i>(<i>m</i>)</li>
<li><i>R</i> &larr; { <i>m</i> &isin; <i>C</i> : &forall;<i>p</i>&nbsp; <i>t<sub>p</sub></i>(direct) &minus; <i>t<sub>p</sub></i>(<i>m</i>) &ge; max(0.5&nbsp;s, 0.02&middot;<i>t<sub>p</sub></i>(direct))
&nbsp;and&nbsp; <i>c<sub>p</sub></i>(<i>m</i>) &le; (1+<i>&beta;</i>)&middot;<i>c<sub>p</sub></i>(direct) }
<span class="cmt">&#9655; must win in every run</span></li>
<li><b>if</b> <i>R</i> = &empty;: <b>return</b> &ldquo;no change&rdquo;</li>
<li><i>m</i>* &larr; arg min over <i>R</i> of mean predicted time; ties &rarr; fewer changed tools, then lower cost</li>
<li>save the prediction; apply <i>m</i>*; run <i>N</i> alternating direct / <i>m</i>* pairs live</li>
<li><b>if</b> prediction error &gt; tolerance: measure the overheads behind the miss; save calibration version <i>v</i>+1</li>
<li><b>report</b> speed-up, cost, correctness, and wasted retries (a tool-contract bug signal)</li>
</ol></div>"""
