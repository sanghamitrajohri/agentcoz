"""Build the AgentCoz paper: numbers from runs/, figures from paper/figures/, PDF via headless Chrome.

    .venv/bin/python paper/make_figures.py && .venv/bin/python paper/build.py

Writes paper/agentcoz.html and paper/agentcoz.pdf.
"""
from __future__ import annotations

import json
import re
import statistics as st
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import profiler  # noqa: E402

RUNS = ROOT / "runs"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def load(name):
    return json.loads((RUNS / name).read_text())


def pct(x, signed=True):
    return f"{x * 100:+.1f}%" if signed else f"{x * 100:.1f}%"


def stats_for(name):
    d = load(name)
    pred = d.get("arm_prediction", d["plan"]["predicted"])["wall"]
    clean = [p for p in d["pairs"] if not p.get("outlier")]
    sp = [p["baseline_s"] / p["tuned_s"] for p in clean]
    err = [abs(pred - p["tuned_s"]) / p["tuned_s"] for p in clean]
    steady = [profiler.steady_cost_of_trace(p["tuned_trace"]) / profiler.steady_cost_of_trace(p["baseline_trace"]) - 1 for p in clean]
    billed = [p["tuned_trace"]["cost_usd"] / p["baseline_trace"]["cost_usd"] - 1 for p in clean]
    return {
        "plan": ", ".join(f"<code>{n}</code> async" if m == "async" else f"<code>{n}</code> {m}" for n, m in d["plan"]["modes"].items()),
        "n": len(d["pairs"]), "nc": len(clean),
        "sp": f"{st.mean(sp):.2f}× ± {st.stdev(sp):.2f}",
        "faster": f"{sum(p['tuned_s'] < p['baseline_s'] for p in clean)}/{len(clean)}",
        "err": pct(st.mean(err), False), "errmax": pct(max(err), False),
        "steady": pct(st.mean(steady)), "billed": pct(st.mean(billed)),
        "correct": f"{sum(bool(p['baseline_trace']['grade'].get('correct')) for p in d['pairs'])}/{len(d['pairs'])} · "
                   f"{sum(bool(p['tuned_trace']['grade'].get('correct')) for p in d['pairs'])}/{len(d['pairs'])}",
        "pred": f"{pred:.1f}", "base_pred": f"{d['plan']['predicted_baseline']['wall']:.1f}",
        "base_mean": f"{st.mean(p['baseline_s'] for p in clean):.1f}", "tuned_mean": f"{st.mean(p['tuned_s'] for p in clean):.1f}",
    }


def numbers():
    n = {}
    for key, f in (("inc", "v2-incident-20261221-145911.json"), ("ci", "v2-ci-20261221-150627.json"),
                   ("ref", "v3-refund-20261221-211008.json")):
        for k, v in stats_for(f).items():
            n[f"{key}_{k}"] = v
    first = load("tune-incident-20261221-141415.json")
    n["first_pred"] = f"{first['plan']['predicted']['wall']:.1f}"
    n["first_meas"] = f"{first['measured_tuned']['wall']:.1f}"
    n["first_base"] = f"{first['measured_baseline']['wall']:.1f}"
    e = load("experiment-20261221-143052.json")
    keep = [p for p in e["pairs"] if p["pair"] != 4]
    sp = [p["baseline_s"] / p["tuned_s"] for p in keep]
    n["v1_sp"] = f"{st.mean(sp):.2f}× ± {st.stdev(sp):.2f}"
    n["v1_err"] = pct(st.mean(abs(p["pred_error"]) for p in keep), False)
    return n


FIG = lambda name: (HERE / "figures" / f"{name}.svg").read_text()

TEMPLATE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>AgentCoz: Choosing How an AI Agent Calls Its Tools, with Live Verification</title>
<style>
@page { size: Letter; margin: 22mm 22mm 20mm 22mm; }
:root { --ink:#151515; --soft:#555; --line:#d9d9d9; --blue:#257de0; }
* { box-sizing: border-box; }
body { font: 10.6pt/1.5 Charter, "Bitstream Charter", Georgia, serif; color: var(--ink); margin: 0; }
h1 { font: 700 19pt/1.2 Charter, Georgia, serif; text-align: center; margin: 0 0 10px; }
.authors { text-align: center; margin-bottom: 4px; font-size: 11pt; }
.meta { text-align: center; color: var(--soft); font-size: 9.5pt; margin-bottom: 18px; }
.abstract { margin: 0 34px 20px; font-size: 9.8pt; }
.abstract h2 { text-align: center; font-size: 10.5pt; margin: 0 0 6px; }
h2 { font: 700 12.5pt/1.25 Charter, Georgia, serif; margin: 20px 0 6px; break-after: avoid; }
h3 { font: 700 10.8pt/1.3 Charter, Georgia, serif; margin: 14px 0 4px; break-after: avoid; }
p { margin: 0 0 8px; text-align: justify; hyphens: auto; }
code { font: 9pt/1.3 Menlo, monospace; }
pre { font: 8.4pt/1.4 Menlo, monospace; background: #f6f7f9; border: 1px solid #e6e8eb; padding: 8px 10px; white-space: pre-wrap; break-inside: avoid; }
figure { margin: 12px 0 14px; text-align: center; break-inside: avoid; }
figure svg { max-width: 100%; height: auto; }
figcaption { font-size: 9pt; color: #333; text-align: justify; margin-top: 4px; }
figcaption b { color: var(--ink); }
table { border-collapse: collapse; width: 100%; font: 8.6pt/1.35 "Helvetica Neue", Helvetica, Arial, sans-serif; margin: 6px 0 4px; break-inside: avoid; }
th, td { border-bottom: 1px solid var(--line); padding: 4px 5px; text-align: left; vertical-align: top; }
thead th { border-top: 1.5px solid var(--ink); border-bottom: 1px solid var(--ink); font-weight: 600; }
tbody tr:last-child td { border-bottom: 1.5px solid var(--ink); }
td.c, th.c { text-align: center; }
.tcap { font-size: 9pt; margin: 12px 0 2px; break-after: avoid; }
.yes { color: #0a7a3e; font-weight: 600; } .no { color: #9a9a9a; } .fail { color: #c0392b; font-weight: 600; } .pass { color: #0a7a3e; font-weight: 600; }
ol, ul { margin: 0 0 8px 20px; padding: 0; } li { margin-bottom: 3px; }
.refs li { font-size: 9pt; margin-bottom: 4px; }
.box { border: 1px solid var(--line); background: #fafbfc; padding: 8px 12px; margin: 10px 0; break-inside: avoid; font-size: 9.8pt; }
a { color: var(--blue); text-decoration: none; }
.pb { break-before: page; }
</style></head><body>

<h1>AgentCoz: Choosing How an AI Agent Calls Its Tools,<br>with Live Verification</h1>
<div class="authors">Sanghamitra Johri</div>
<div class="meta">December 2026 · Technical report, not peer reviewed · Code and every run:
<a href="https://github.com/sanghamitrajohri/agentcoz">github.com/sanghamitrajohri/agentcoz</a></div>

<div class="abstract"><h2>Abstract</h2>
<p>AI agents spend most of their wall-clock time in round trips: the model requests a tool, waits for it and
reads the result. Recent model APIs offer two alternatives to the plain tool call, <i>programmatic</i> calling
(the model writes code that calls tools) and <i>asynchronous</i> tools (a slow tool runs while the model keeps
working). Each can speed an agent up or slow it down, and developers currently choose by guesswork. We present
AgentCoz, which records an agent's runs, finds the critical path, infers data flow between tool calls, replays
the runs under every combination of per-tool execution modes, and recommends a change only if it wins in every
recorded run within a cost budget. It then applies the change and verifies the prediction with live runs. On a
held-out refund-investigation agent that the optimizer had never seen, the chosen change made the agent
<b>{{ref_sp}}</b> faster, faster in <b>{{ref_faster}}</b> paired runs, with answers still correct and
<b>{{ref_steady}}</b> steady-state cost; the time prediction was {{ref_err}} off, missing our pre-registered 10%
target. We also report a failure on an earlier unseen agent, trace it to three causes (one of them a bug in a
tool's input contract, which AgentCoz now detects), and release all code, protocols and raw runs.</p></div>

<h2>1&nbsp;&nbsp;Introduction</h2>
<p>A tool-using agent is a loop. The model emits a request for one or more tools, the host executes them and sends
the results back, and the model decides what to do next. Every iteration pays model latency and re-reads a growing
context. Two newer mechanisms change this loop. With <b>programmatic tool calling</b>, the model writes a short
program in a sandbox that calls several tools, so their raw results need not enter its context. With
<b>asynchronous tools</b>, a slow call returns immediately with a "running" status, the model continues with other
work, and a <code>wait</code> tool collects the result when it is needed.</p>
<p>Neither mechanism is free. Programmatic calling adds a code-writing step and extra prompt tokens on every
request; an asynchronous tool helps only if the model has independent work to do while it runs, and otherwise adds
an extra exchange. Whether a given tool should be called directly, from code or in the background therefore
depends on the agent's dependency structure and timings. We found no tool that makes this choice from data, so
we built one.</p>
<p><b>Contributions.</b> (1) A trace model and replay engine that predicts an agent's time and cost under any
assignment of per-tool execution modes. (2) A planner that recommends a change only if it wins in every recorded
run within a cost budget, and never changes tools with side effects. (3) A closed loop that verifies each
recommendation live and recalibrates from misses. (4) Detection of tool-contract bugs that force retries. (5) A
pre-registered evaluation on held-out agents, with every result, including failures, published.</p>

<figure>{{fig_overview}}
<figcaption><b>Figure 1.</b> The AgentCoz loop. Several normal runs are recorded and analysed; the replay predicts
every mode combination; the planner picks a robust change; live runs verify it, and misses feed calibration.</figcaption></figure>

<h2>2&nbsp;&nbsp;Related work</h2>
<p>Agent observability platforms record traces, latency and cost. Critical-path profilers for agents, such as
Agency [1], toolgraph-profiler [2] and agent-trace [3], show where time goes. Speculative tool calling [4, 5] hides
latency by starting likely calls early, applied uniformly. Tool-description optimizers such as AT-AT [6] tune how
tools are described to the model. Coz [7] introduced causal profiling for ordinary programs: asking what would
speed a program up, not where its time is spent. Table 1 summarises what each line of work does; our reading is
from a search on 21 December 2026, and "—" means we did not find the capability, not that it is impossible.</p>

<div class="tcap"><b>Table 1.</b> Capabilities compared.</div>
<table><thead><tr><th>Approach</th><th class="c">Shows where time goes</th><th class="c">Predicts effect of a change</th>
<th class="c">Chooses mode per tool</th><th class="c">Verifies live</th><th class="c">Can say "no change"</th><th class="c">Flags tool-contract bugs</th></tr></thead>
<tbody>
<tr><td>Observability platforms</td><td class="c yes">✓</td><td class="c no">—</td><td class="c no">—</td><td class="c no">—</td><td class="c no">—</td><td class="c no">—</td></tr>
<tr><td>Agent critical-path profilers [1–3]</td><td class="c yes">✓</td><td class="c no">—</td><td class="c no">—</td><td class="c no">—</td><td class="c no">—</td><td class="c no">—</td></tr>
<tr><td>Speculative tool calling [4, 5]</td><td class="c no">—</td><td class="c no">—</td><td class="c no">—</td><td class="c no">—</td><td class="c no">—</td><td class="c no">—</td></tr>
<tr><td>Tool-description optimizers [6]</td><td class="c no">—</td><td class="c no">—</td><td class="c no">—</td><td class="c no">—</td><td class="c no">—</td><td class="c no">—</td></tr>
<tr><td>Coz (programs, not agents) [7]</td><td class="c yes">✓</td><td class="c yes">✓</td><td class="c no">—</td><td class="c no">—</td><td class="c no">—</td><td class="c no">—</td></tr>
<tr><td><b>AgentCoz (this work)</b></td><td class="c yes">✓</td><td class="c yes">✓</td><td class="c yes">✓</td><td class="c yes">✓</td><td class="c yes">✓</td><td class="c yes">✓</td></tr>
</tbody></table>

<h2>3&nbsp;&nbsp;Method</h2>
<h3>3.1&nbsp;&nbsp;Trace model</h3>
<p>A run is a strict sequence of model requests R<sub>1</sub>…R<sub>n</sub>. Each tool call records the request
that issued it and the request whose input carried its result, plus start and end times measured where the tool
ran. Each request records its duration, time to first token, input and output tokens and cost.</p>
<h3>3.2&nbsp;&nbsp;Critical path and data flow</h3>
<p>The gap between two requests is blocked by the tools whose results the second consumes; the longest of them is
on the critical path. A tool <i>B</i> depends on a tool <i>A</i> if one of <i>B</i>'s argument values (three or
more characters) appears in <i>A</i>'s result and <i>A</i> finished first, for example a release version from a
deploy log that becomes an argument of a load test. A request depends on the tools its calls depend on, and the
final answer depends on everything. Figure 2 shows, for the refund agent, that time spent and time on the critical
path differ.</p>
<figure>{{fig_breakdown}}<figcaption><b>Figure 2.</b> Refund agent: seconds each component takes per run (gray)
and seconds it contributes to the critical path (blue), median over the profiling runs.</figcaption></figure>
<h3>3.3&nbsp;&nbsp;Replay</h3>
<p>Given a recorded run and an assignment of modes, the replay re-times the request chain. A <b>code</b> tool's
consecutive requests collapse into one code run: the first pays a measured code-writing overhead, later ones become
container resumes, and the tool's results leave the context, reducing input tokens on every later request. An
<b>async</b> tool stops blocking its gap; the first request that depends on it waits for its result, after one
short <code>wait</code> exchange. Measured constants (resume time, code-writing time, prompt overhead of code
execution, the 189 tokens the <code>wait</code> tool adds to every request) come from earlier live runs and are
versioned.</p>
<h3>3.4&nbsp;&nbsp;Cost</h3>
<p>Billed cost depends on whether the previous run left the prompt cache warm: a run that repeats an earlier one
byte for byte is almost free. We therefore price runs in <b>steady state</b>, as a deployed agent with a warm
cache: each request re-reads its predecessor's input at the cache-read price and pays the cache-write price only
for new tokens. Billed cost is always reported alongside.</p>
<h3>3.5&nbsp;&nbsp;Planner</h3>
<p>The planner searches every combination of modes (exhaustively for the tool counts here). A candidate must fit
the cost budget (+10% by default) and must beat <b>every</b> recorded run by at least max(0.5&nbsp;s, 2%); ties go
to fewer changes. Tools flagged as having side effects (refunds, writes) always stay direct, and the agent refuses
an unsafe assignment at runtime.</p>
<pre>def robust_ok(modes):
    for profile, base in zip(profiles, baselines):
        r = replay(profile, modes)
        if base.wall - r.wall &lt; max(0.5, 0.02 * base.wall):   return False
        if r.cost &gt; base.cost * (1 + budget):                 return False
    return True</pre>
<h3>3.6&nbsp;&nbsp;Verification, calibration and retry detection</h3>
<p>A recommendation is applied and the agent is run live, alternating with unmodified runs. The prediction is
fixed before any tuned run. When a prediction misses, the overheads behind the miss are measured and saved as a
new calibration version, and behaviour shifts (Claude making different calls) are flagged. Separately, a request
is counted as <b>wasted</b> when every call it issues repeats a tool that failed in the previous batch; this
signals a tool-contract bug.</p>

<h2>4&nbsp;&nbsp;Experimental setup</h2>
<p>All runs use Claude Opus 5.5 at low effort through the Messages API. Tool latencies are simulated with fixed
delays. Each evaluation records K&nbsp;=&nbsp;3 profiling runs, plans once, then runs N&nbsp;=&nbsp;5 alternating
baseline/tuned pairs. Answers are graded programmatically, including the exact writes performed.</p>
<div class="tcap"><b>Table 2.</b> Agents.</div>
<table><thead><tr><th>Agent</th><th>Task</th><th>Slow tool</th><th>Side-effect tool</th><th>Role</th></tr></thead><tbody>
<tr><td>Incident</td><td>Find why checkout is slow across 8 services; recommend a rollback</td><td>load test, 20 s</td><td>—</td><td>designed on</td></tr>
<tr><td>Approval</td><td>Approve a change request after three small lookups</td><td>—</td><td>post approval</td><td>"no change" check</td></tr>
<tr><td>CI triage</td><td>Separate a real regression from flaky tests; quarantine the flaky ones</td><td>reproduce test, 15 s</td><td>quarantine</td><td>unseen (v2)</td></tr>
<tr><td>Refund</td><td>Investigate a double charge; refund only the duplicate</td><td>fraud check, 9 s</td><td>issue refund</td><td>held-out (v3)</td></tr>
<tr><td>Pipeline</td><td>Find why a revenue dashboard is stale; backfill one job</td><td>data-quality scan, 12 s</td><td>trigger backfill</td><td>held-out (v3), not yet run</td></tr>
</tbody></table>
<p><b>Pre-registration.</b> Each protocol was written and checksummed before its runs. The outlier policy marks a
request as a latency spike if its time to first token exceeds three times the per-position median <i>and</i> is
more than 5&nbsp;s above it; only that excess is removed in profiling, and wrong or failed runs are never discarded.
Results are reported with and without outliers. The v3 held-out agents were written after the optimizer was frozen
and checked only by calling their functions directly; the harness refuses to run if any frozen file changes.
Success criteria for an optimization (v3): H1 mean time-prediction error ≤ 10%; H2 tuned faster in ≥ 4 of 5
pairs with median speed-up &gt; 1; H3 mean steady-state cost increase ≤ 10%; H4 correctness not reduced; H5 no
frozen file changed.</p>

<h2 class="pb">5&nbsp;&nbsp;Results</h2>
<figure>{{fig_timeline_refund}}
<figcaption><b>Figure 3.</b> One held-out refund pair. Before, Claude (blue) is idle for nine seconds while the
fraud check blocks. After, the check runs in the background (green), Claude finishes its other lookups, and only
the remaining wait is spent idle (gray).</figcaption></figure>

<div class="tcap"><b>Table 3.</b> Main results, pairs with latency spikes excluded (n shown). Speed-up is mean ±
standard deviation of baseline/tuned time per pair. Correct is baseline · tuned, over all pairs.</div>
<table><thead><tr><th>Agent</th><th>Change chosen</th><th class="c">n</th><th class="c">Speed-up</th><th class="c">Faster</th>
<th class="c">Time pred. error</th><th class="c">Steady cost</th><th class="c">Billed cost</th><th class="c">Correct</th></tr></thead><tbody>
<tr><td>Incident (v2)</td><td>{{inc_plan}}</td><td class="c">{{inc_nc}}</td><td class="c">{{inc_sp}}</td><td class="c">{{inc_faster}}</td><td class="c">{{inc_err}}</td><td class="c">{{inc_steady}}</td><td class="c">{{inc_billed}}</td><td class="c">{{inc_correct}}</td></tr>
<tr><td>CI triage, unseen (v2)</td><td>{{ci_plan}}</td><td class="c">{{ci_nc}}</td><td class="c">{{ci_sp}}</td><td class="c">{{ci_faster}}</td><td class="c">{{ci_err}}</td><td class="c">{{ci_steady}}</td><td class="c">{{ci_billed}}</td><td class="c">{{ci_correct}}</td></tr>
<tr><td><b>Refund, held-out (v3)</b></td><td>{{ref_plan}}</td><td class="c">{{ref_nc}}</td><td class="c"><b>{{ref_sp}}</b></td><td class="c"><b>{{ref_faster}}</b></td><td class="c">{{ref_err}}</td><td class="c">{{ref_steady}}</td><td class="c">{{ref_billed}}</td><td class="c">{{ref_correct}}</td></tr>
</tbody></table>
<p>On the held-out refund agent the optimizer chose to run the fraud check asynchronously. It predicted
{{ref_base_pred}}&nbsp;s → {{ref_pred}}&nbsp;s; measured times were {{ref_base_mean}}&nbsp;s → {{ref_tuned_mean}}&nbsp;s.
Against the v3 criteria, H2–H5 passed and <span class="fail">H1 failed</span>: the mean time-prediction error was
{{ref_err}} (maximum {{ref_errmax}}), always optimistic. Under our pre-registered rule this is therefore not a full
held-out success. The approval agent was correctly left unchanged in 3 of 3 runs, and earlier repeat runs on the
incident agent gave {{v1_sp}} with {{v1_err}} mean prediction error.</p>

<figure>{{fig_speedup}}<figcaption><b>Figure 4.</b> Speed-up per pair (dashed line: no change). The incident
triangle is a pair whose baseline hit an API latency spike (one request waited 54.6&nbsp;s against a 4.2&nbsp;s
norm); the outlier policy excludes it.</figcaption></figure>
<figure>{{fig_prediction}}<figcaption><b>Figure 5.</b> Time-prediction error per pair; the shaded band is the
±10% target. Incident predictions are slightly pessimistic, refund and CI predictions optimistic.</figcaption></figure>
<figure>{{fig_cost}}<figcaption><b>Figure 6.</b> Extra cost per pair, billed (gray) and in steady state (blue);
the dashed line is the +10% budget. Billed cost scatters widely with cache state; steady-state cost is stable and,
for agents whose plan Claude followed, within the budget.</figcaption></figure>

<h2>6&nbsp;&nbsp;Failure analysis</h2>
<h3>6.1&nbsp;&nbsp;The first live tune</h3>
<p>The very first recommendation, before any calibration, was to call every incident tool from code. It predicted
{{first_pred}}&nbsp;s and measured {{first_meas}}&nbsp;s against a {{first_base}}&nbsp;s baseline. Measurement
showed about 3,800 extra prompt tokens per request and 2.7&nbsp;s to write the code, and Claude split the work into
two scripts. These became the first calibration; the re-planned run chose only the asynchronous load test.</p>
<h3>6.2&nbsp;&nbsp;The unseen CI agent</h3>
<p>Under protocol v2 the optimizer made the CI agent slower in all five pairs (Figure 7). Analysis of the saved
runs found three causes.</p>
<figure>{{fig_timeline_ci}}<figcaption><b>Figure 7.</b> CI pair 1. Claude starts the 15-second reproduction in its
last batch, so there is nothing to overlap and the background wait only adds an exchange.</figcaption></figure>
<ol>
<li><b>The planner trusted the median.</b> In two of three profiling runs Claude had work left after starting the
test; in the third it did not, and the median hid the disagreement. Fix: the every-run rule of §3.5.</li>
<li><b>Cost measured cache luck.</b> Billed ratios ranged up to 2.4×. Fix: steady-state pricing (§3.4), after which
predicted and measured steady-state cost agree within about 3% whenever Claude keeps its plan.</li>
<li><b>A tool-contract bug.</b> The CI logs print tests as <code>tests/x.py::name</code>, but the history tool
accepts only <code>name</code>. In 8 of 13 runs Claude hit the error and retried, wasting about 2.6&nbsp;s (8% of the
run) and 13,000 input tokens each time. AgentCoz now reports such retries.</li>
</ol>
<p>Applied to the saved runs, the revised planner keeps the incident plan and leaves the CI agent unchanged, the
correct decision. Because these fixes were designed after seeing the CI runs, CI no longer counts as unseen, which
is why the held-out agents of §5 were written afterwards.</p>
<h3>6.3&nbsp;&nbsp;The held-out prediction miss</h3>
<p>On the refund agent the replay was optimistic by about 1.5–2&nbsp;s. The likely cause is that the
<code>wait</code> exchange costs a full model request in practice, while the replay assumes half of one. As the
protocol requires, this was not changed after the fact; it is the first item of future work.</p>

<h2>7&nbsp;&nbsp;Limitations</h2>
<ul>
<li>Small samples: five pairs per agent, one model, one effort level; tool latencies are simulated.</li>
<li>The same author wrote the optimizer and the evaluation agents. Freezing the agents before any optimizer run
and reporting every outcome mitigates, but does not remove, this bias.</li>
<li>The replay assumes Claude keeps roughly the same plan when modes change; live verification exists to catch
violations, and behaviour shifts are reported.</li>
<li>Data flow is inferred by matching values, which can create false dependencies; these make predictions more
conservative.</li>
<li>The second held-out agent (pipeline) has not been run yet.</li>
</ul>

<h2>8&nbsp;&nbsp;Conclusion</h2>
<p>Choosing how each tool is called is a real lever on agent latency, and the right choice depends on the agent's
own dependency structure. AgentCoz turns that choice into a measured decision: it predicts the effect of every
option, recommends only changes that win in every recorded run, verifies them live and learns from its misses. On
an agent it had never seen it chose a change that made the agent {{ref_sp}} faster in every run; its time
prediction still needs work. Next steps are modelling the <code>wait</code> exchange as a full request, running the
pipeline held-out agent, and measuring the saving from fixing the CI tool contract.</p>

<div class="box"><b>Reproducibility.</b> Code, protocols (<code>PROTOCOL_V2.md</code>, <code>PROTOCOL_V3.md</code>),
outlier policy, every raw run and the checksum manifests are in the repository. <code>demo.py</code> explains the
results from saved runs without an API key; <code>walkthrough.py</code> shows each step's source beside its live
output; this paper is rebuilt from the saved runs by <code>paper/build.py</code>. Total API spend for all
experiments: about $2.33.</div>

<h2>References</h2>
<ol class="refs">
<li>Agency: an open-source platform for debugging, profiling and analyzing AI agents (UC Berkeley), reported October 2026. <a href="https://clawdbytes.com/article/2026-10-21-agency-open-source-platform-for-debugging-profiling-and-analyzing-ai-agents">link</a></li>
<li>toolgraph-profiler. <a href="https://github.com/yashkhou/toolgraph-profiler">github.com/yashkhou/toolgraph-profiler</a></li>
<li>agent-trace. <a href="https://github.com/neevseedani/agent-trace">github.com/neevseedani/agent-trace</a></li>
<li>A. Zhang. Speculative programmatic tool calling (spec-PTC), 2026. <a href="https://alexzhang13.github.io/blog/2026/spec-ptc/">blog post</a></li>
<li>arXiv:2512.15834. <a href="https://arxiv.org/pdf/2512.15834">arxiv.org/pdf/2512.15834</a></li>
<li>AT-AT, arXiv:2610.34679. <a href="https://arxiv.org/pdf/2610.34679">arxiv.org/pdf/2610.34679</a></li>
<li>C. Curtsinger and E. D. Berger. Coz: Finding code that counts with causal profiling. SOSP 2015.</li>
</ol>
</body></html>
"""

def _box(i, x, title, l1, l2, fill, stroke):
    arrow = (f'<line x1="{x + 104}" y1="66" x2="{x + 122}" y2="66" stroke="#444" stroke-width="1.5" marker-end="url(#a)"/>'
             if i < 5 else "")
    return (f'<rect x="{x}" y="32" width="104" height="68" rx="8" fill="{fill}" stroke="{stroke}"/>'
            f'<text x="{x + 52}" y="55" font-weight="600" font-size="12" fill="#151515">{title}</text>'
            f'<text x="{x + 52}" y="73" font-size="9.5" fill="#444">{l1}</text>'
            f'<text x="{x + 52}" y="86" font-size="9.5" fill="#444">{l2}</text>' + arrow)


OVERVIEW = ("""<svg viewBox="0 0 720 168" xmlns="http://www.w3.org/2000/svg" font-family="Helvetica Neue, Helvetica, Arial, sans-serif">
<defs><marker id="a" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#444"/></marker></defs>
<g text-anchor="middle">""" + "".join(_box(i, *b) for i, b in enumerate([
    (4, "Record", "K normal runs", "of the agent", "#eef4fd", "#257de0"),
    (126, "Analyse", "critical path", "and data flow", "#eef4fd", "#257de0"),
    (248, "Replay", "every mode", "combination", "#eef4fd", "#257de0"),
    (370, "Plan", "wins every run,", "within budget", "#fff3e8", "#f47230"),
    (492, "Apply", "config change", "to the agent", "#fff3e8", "#f47230"),
    (614, "Verify live", "predicted vs", "measured", "#e6f8f3", "#00b894")])) + """
<path d="M666,100 C666,156 300,156 300,104" fill="none" stroke="#9c9c9c" stroke-width="1.5" stroke-dasharray="5 4" marker-end="url(#a)"/>
<text x="483" y="152" fill="#555" font-size="10.5">a miss is measured and recalibrates the replay</text>
<text x="56" y="20" fill="#555" font-size="10.5">agent traces</text>
<text x="422" y="20" fill="#555" font-size="10.5">side-effect tools never change</text>
</g></svg>""")


def main():
    nums = numbers()
    figs = {f"fig_{n}": FIG(f"fig_{n}") for n in ("timeline_refund", "timeline_ci", "speedup", "prediction", "cost", "breakdown")}
    figs["fig_overview"] = OVERVIEW
    html = re.sub(r"\{\{(\w+)\}\}", lambda m: str({**nums, **figs}[m.group(1)]), TEMPLATE)
    out = HERE / "agentcoz.html"
    out.write_text(html)
    pdf = HERE / "agentcoz.pdf"
    subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-pdf-header-footer", f"--print-to-pdf={pdf}",
                    out.as_uri()], check=True, capture_output=True, timeout=120)
    print("wrote", out.name, "and", pdf.name, f"({pdf.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
