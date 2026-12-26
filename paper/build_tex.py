"""Typeset the AgentCoz paper with LaTeX (tectonic), arXiv-preprint style.

    .venv/bin/python paper/make_figures.py && .venv/bin/python paper/build_tex.py

Every number comes from runs/ (via build.numbers), every chart from paper/figures/.
Writes paper/tex/agentcoz.tex and paper/agentcoz.pdf.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import vl_convert as vlc

import build
import diagrams

HERE = Path(__file__).resolve().parent
TEX = HERE / "tex"


def esc(v: str) -> str:
    v = str(v)
    v = re.sub(r"<code>(.*?)</code>", lambda m: r"\texttt{" + m.group(1).replace("_", r"\_") + "}", v)
    return v.replace("%", r"\%")


BODY = r"""\documentclass[10pt]{article}
\usepackage[letterpaper,textwidth=5.5in,textheight=9in,centering]{geometry}
\usepackage{fontspec}
\usepackage{unicode-math}
\setmainfont{texgyretermes}[Extension=.otf,UprightFont=*-regular,BoldFont=*-bold,ItalicFont=*-italic,BoldItalicFont=*-bolditalic]
\setsansfont{texgyreheros}[Extension=.otf,UprightFont=*-regular,BoldFont=*-bold,ItalicFont=*-italic,BoldItalicFont=*-bolditalic]
\setmonofont{texgyrecursor}[Extension=.otf,UprightFont=*-regular,BoldFont=*-bold,ItalicFont=*-italic,BoldItalicFont=*-bolditalic]
\setmathfont{texgyretermes-math.otf}
\usepackage{microtype}
\usepackage{graphicx,booktabs,tabularx,array,enumitem,xcolor}
\usepackage[font=small,labelsep=colon,skip=6pt]{caption}
\usepackage{algorithm,algpseudocode}
\usepackage[hyphens]{url}
\usepackage[colorlinks,linkcolor=black,citecolor=black,urlcolor={rgb:red,0;green,0;blue,0.55}]{hyperref}
\usepackage{fancyhdr}
\usepackage{titlesec}
\titleformat*{\section}{\large\bfseries}
\titleformat*{\subsection}{\normalsize\bfseries}
\titlespacing*{\section}{0pt}{12pt}{6pt}
\titlespacing*{\subsection}{0pt}{9pt}{4pt}
\fancypagestyle{firstpage}{\fancyhf{}\renewcommand{\headrulewidth}{0pt}\fancyfoot[L]{\small Technical report. Not peer reviewed.}}
\pagestyle{plain}
\setlength{\parindent}{0pt}
\setlength{\parskip}{5.5pt}
\setlist{itemsep=1pt,topsep=2pt}
\newcolumntype{C}{>{\centering\arraybackslash}X}
\newcommand{\yes}{\textcolor[HTML]{0A7A3E}{$\checkmark$}}
\newcommand{\no}{\textcolor{gray}{--}}
\newcommand{\fail}[1]{\textcolor[HTML]{C0392B}{\textbf{#1}}}
\renewcommand{\algorithmicrequire}{\textbf{Input:}}
\algrenewcommand\algorithmiccomment[1]{\hfill$\triangleright$ \textit{#1}}

\begin{document}
\thispagestyle{firstpage}
\begin{center}
\rule{\textwidth}{4pt}\\[14pt]
{\LARGE\bfseries AgentCoz: Choosing How an AI Agent Calls Its Tools,\\[3pt] with Live Verification\par}
\vspace{10pt}\rule{\textwidth}{1pt}\\[18pt]
{\bfseries Sanghamitra Johri}\\[2pt]
Code, protocols and every run: \url{https://github.com/sanghamitrajohri/agentcoz}\\[2pt]
December 2026
\end{center}

\vspace{6pt}
\begin{center}
\includegraphics[width=\textwidth]{fig_problem.pdf}
\captionof{figure}{The problem, schematically. Moving the same slow tool to the background (an asynchronous call)
speeds up agent A, where Claude has independent work to do while it runs, and slows down agent B, where the slow
tool is the last step and the background call only adds a \texttt{wait} exchange. The right choice depends on the
agent's dependency structure and timings, which is what AgentCoz measures.}
\label{fig:problem}
\end{center}

\begin{center}\textbf{\large Abstract}\end{center}
\vspace{-4pt}
\begin{quote}\setlength{\parskip}{0pt}
AI agents spend most of their wall-clock time in round trips: the model requests a tool, waits for it and reads
the result. Recent model APIs offer two alternatives to the plain tool call, \emph{programmatic} calling (the model
writes code that calls tools) and \emph{asynchronous} tools (a slow tool runs while the model keeps working). Each
can speed an agent up or slow it down (Figure~\ref{fig:problem}), and developers currently choose by guesswork. We
present AgentCoz, which records an agent's runs, finds the critical path, infers data flow between tool calls,
replays the runs under every combination of per-tool execution modes, and recommends a change only if it wins in
every recorded run within a cost budget. It then applies the change and verifies the prediction with live runs. On
a held-out refund-investigation agent that the optimizer had never seen, the chosen change made the agent
\textbf{<<ref_sp>>} faster, faster in \textbf{<<ref_faster>>} paired runs, with answers still correct and
\textbf{<<ref_steady>>} steady-state cost; the time prediction was <<ref_err>> off, missing our pre-registered 10\%
target. We also report a failure on an earlier unseen agent, trace it to three causes (one of them a bug in a
tool's input contract, which AgentCoz now detects), and release all code, protocols and raw runs.
\end{quote}

\section{Introduction}
A tool-using agent is a loop. The model emits a request for one or more tools, the host executes them and sends
the results back, and the model decides what to do next. Every iteration pays model latency and re-reads a growing
context. Two newer mechanisms change this loop. With \textbf{programmatic tool calling}, the model writes a short
program in a sandbox that calls several tools, so their raw results need not enter its context. With
\textbf{asynchronous tools}, a slow call returns immediately with a ``running'' status, the model continues with
other work, and a \texttt{wait} tool collects the result when it is needed.

Neither mechanism is free. Programmatic calling adds a code-writing step and extra prompt tokens on every request;
an asynchronous tool helps only if the model has independent work to do while it runs, and otherwise adds an extra
exchange (Figure~\ref{fig:problem}). Whether a given tool should be called directly, from code or in the
background therefore depends on the agent's dependency structure and timings. Today that choice is made by
guesswork (Figure~\ref{fig:thennow}). We found no tool that makes it from data, so we built one.

\textbf{Contributions.} (1)~A trace model and replay engine that predicts an agent's time and cost under any
assignment of per-tool execution modes. (2)~A planner that recommends a change only if it wins in every recorded
run within a cost budget, and never changes tools with side effects. (3)~A closed loop that verifies each
recommendation live and recalibrates from misses. (4)~Detection of tool-contract bugs that force retries. (5)~A
pre-registered evaluation on held-out agents, with every result, including failures, published.

\begin{figure}[t]
\centering\includegraphics[width=\textwidth]{fig_then_now.pdf}
\caption{How the execution mode of a tool is chosen today and with AgentCoz. Today a developer guesses and rarely
measures; AgentCoz predicts every option from recorded runs, keeps only changes that win in every run within
budget, and checks the prediction live.}
\label{fig:thennow}
\end{figure}

\section{Related work}
Agent observability platforms record traces, latency and cost. Critical-path profilers for agents, such as
Agency~\cite{agency}, toolgraph-profiler~\cite{toolgraph} and agent-trace~\cite{agenttrace}, show where time goes.
Speculative tool calling~\cite{specptc,spec2} hides latency by starting likely calls early, applied uniformly.
Tool-description optimizers such as AT-AT~\cite{atat} tune how tools are described to the model. Coz~\cite{coz}
introduced causal profiling for ordinary programs: asking what would speed a program up, not where its time is
spent. Table~\ref{tab:related} summarises what each line of work does; our reading is from a search on 21 December
2026, and ``--'' means we did not find the capability, not that it is impossible.

\begin{table}[t]
\caption{Capabilities compared.}\label{tab:related}
\small\setlength{\tabcolsep}{3pt}
\begin{tabularx}{\textwidth}{@{}>{\raggedright\arraybackslash}p{4.3cm}CCCCCC@{}}
\toprule
Approach & Shows where time goes & Predicts a change & Picks mode per tool & Verifies live & Can say ``no change'' & Flags contract bugs\\
\midrule
Observability platforms & \yes & \no & \no & \no & \no & \no\\
Agent critical-path profilers~\cite{agency,toolgraph,agenttrace} & \yes & \no & \no & \no & \no & \no\\
Speculative tool calling \cite{specptc,spec2} & \no & \no & \no & \no & \no & \no\\
Tool-description optimizers \cite{atat} & \no & \no & \no & \no & \no & \no\\
Coz (programs, not agents) \cite{coz} & \yes & \yes & \no & \no & \no & \no\\
\midrule
\textbf{AgentCoz (this work)} & \yes & \yes & \yes & \yes & \yes & \yes\\
\bottomrule
\end{tabularx}
\end{table}

\section{Method}
Figure~\ref{fig:arch} shows the system. Two components talk to the model API: the recorder, which runs the agent
normally, and the live verifier. Everything between them is offline and takes seconds: the analyzer, the replay
engine and the planner work only on recorded traces. Algorithm~\ref{alg:tune} gives the full procedure.

\begin{figure}[t]
\centering\includegraphics[width=\textwidth]{fig_arch.pdf}
\caption{AgentCoz architecture. Solid arrows are data flow; the dashed arrow is the feedback loop, where a
measured miss becomes a new calibration version used by later replays.}
\label{fig:arch}
\end{figure}

\subsection{Trace model}
A run is a strict sequence of model requests $R_1,\dots,R_n$. Each tool call records the request that issued it
and the request whose input carried its result, plus start and end times measured where the tool ran. Each request
records its duration, time to first token, input and output tokens and cost.

\subsection{Critical path and data flow}
The gap between two requests is blocked by the tools whose results the second consumes; the longest of them is on
the critical path. A tool $B$ depends on a tool $A$ if one of $B$'s argument values (three or more characters)
appears in $A$'s result and $A$ finished first, for example a release version from a deploy log that becomes an
argument of a load test. A request depends on the tools its calls depend on, and the final answer depends on
everything. Figure~\ref{fig:breakdown} shows, for the refund agent, that time spent and time on the critical path
differ.

\begin{figure}[t]
\centering\includegraphics[width=0.7\textwidth]{fig_breakdown.pdf}
\caption{Refund agent: seconds each component takes per run (gray) and seconds it contributes to the critical path
(blue), median over the profiling runs.}
\label{fig:breakdown}
\end{figure}

\subsection{Replay}
Given a recorded run and an assignment of modes, the replay re-times the request chain. A \textsc{code} tool's
consecutive requests collapse into one code run: the first pays a measured code-writing overhead, later ones become
container resumes, and the tool's results leave the context, reducing input tokens on every later request. An
\textsc{async} tool stops blocking its gap; the first request that depends on it waits for its result, after one
short \texttt{wait} exchange. Measured constants (resume time, code-writing time, prompt overhead of code
execution, the 189 tokens the \texttt{wait} tool adds to every request) come from earlier live runs and are
versioned.

\subsection{Cost}
Billed cost depends on whether the previous run left the prompt cache warm: a run that repeats an earlier one byte
for byte is almost free. We therefore price runs in \textbf{steady state}, as a deployed agent with a warm cache:
each request re-reads its predecessor's input at the cache-read price and pays the cache-write price only for new
tokens. Billed cost is always reported alongside.

\subsection{Planner}
The planner searches every combination of modes (exhaustively for the tool counts here). A candidate must fit the
cost budget ($+10\%$ by default) and must beat \emph{every} recorded run by at least $\max(0.5\,\mathrm{s},\,2\%)$;
among those it takes the lowest mean predicted time, with ties going to fewer changes
(Algorithm~\ref{alg:tune}, lines 6--8). Tools flagged as having side effects (refunds, writes) always stay direct,
and the agent refuses an unsafe assignment at runtime.

\begin{algorithm}[t]
\caption{AgentCoz: tune one agent}\label{alg:tune}
\begin{algorithmic}[1]
\Require agent $A$ with tools $T$; side-effect tools $S\subseteq T$; budget $\beta$; profiling runs $K$; pairs $N$
\State $P \gets$ record $K$ runs of $A$ with every tool \textsc{direct}
\ForAll{runs $p \in P$} find the critical path of $p$ and infer data flow between its tool calls \EndFor
\State $C \gets \{\, m : T \to \{\textsc{direct},\textsc{code},\textsc{async}\} \mid m(s)=\textsc{direct}\ \forall s\in S \,\}$
\ForAll{$m \in C,\ p \in P$} replay $p$ under $m$: time $t_p(m)$, steady-state cost $c_p(m)$ \EndFor
\State $R \gets \{\, m\in C \mid \forall p:\ t_p(\textsc{d}) - t_p(m) \ge \max(0.5,\,0.02\,t_p(\textsc{d}))
       \ \wedge\ c_p(m) \le (1+\beta)\,c_p(\textsc{d}) \,\}$ \Comment{wins every run}
\If{$R = \emptyset$} \Return ``no change'' \EndIf
\State $m^\star \gets \arg\min_{m\in R} \operatorname{mean}_p t_p(m)$; ties: fewer changed tools, then lower cost
\State save the prediction; apply $m^\star$; run $N$ alternating \textsc{direct}\,/\,$m^\star$ pairs live
\If{prediction error $>$ tolerance} measure the overheads behind the miss; save calibration $v{+}1$ \EndIf
\State \Return speed-up, cost, correctness, and wasted retries (a tool-contract bug signal)
\end{algorithmic}
\end{algorithm}

\subsection{Verification, calibration and retry detection}
A recommendation is applied and the agent is run live, alternating with unmodified runs. The prediction is fixed
before any tuned run. When a prediction misses, the overheads behind the miss are measured and saved as a new
calibration version, and behaviour shifts (Claude making different calls) are flagged. Separately, a request is
counted as \emph{wasted} when every call it issues repeats a tool that failed in the previous batch; this signals a
tool-contract bug.

\section{Experimental setup}
All runs use Claude Opus 5.5 at low effort through the Messages API. Tool latencies are simulated with fixed
delays. Each evaluation records $K=3$ profiling runs, plans once, then runs $N=5$ alternating baseline/tuned
pairs. Answers are graded programmatically, including the exact writes performed (Table~\ref{tab:agents}).

\begin{table}[t]
\caption{Agents used in the evaluation.}\label{tab:agents}
\small\setlength{\tabcolsep}{4pt}
\begin{tabularx}{\textwidth}{@{}l>{\raggedright\arraybackslash}Xlll@{}}
\toprule
Agent & Task & Slow tool & Side-effect tool & Role\\
\midrule
Incident & Find why checkout is slow across 8 services; recommend a rollback & load test, 20\,s & -- & designed on\\
Approval & Approve a change request after three small lookups & -- & post approval & ``no change'' check\\
CI triage & Separate a real regression from flaky tests; quarantine the flaky ones & reproduce, 15\,s & quarantine & unseen (v2)\\
Refund & Investigate a double charge; refund only the duplicate & fraud check, 9\,s & issue refund & held-out (v3)\\
Pipeline & Find why a revenue dashboard is stale; backfill one job & DQ scan, 12\,s & trigger backfill & held-out, not run\\
\bottomrule
\end{tabularx}
\end{table}

\textbf{Pre-registration.} Each protocol was written and checksummed before its runs. The outlier policy marks a
request as a latency spike if its time to first token exceeds three times the per-position median \emph{and} is
more than 5\,s above it; only that excess is removed in profiling, and wrong or failed runs are never discarded.
Results are reported with and without outliers. The v3 held-out agents were written after the optimizer was frozen
and checked only by calling their functions directly; the harness refuses to run if any frozen file changes.
Success criteria for an optimization (v3): H1 mean time-prediction error $\le 10\%$; H2 tuned faster in at least
4 of 5 pairs with median speed-up $>1$; H3 mean steady-state cost increase $\le 10\%$; H4 correctness not reduced;
H5 no frozen file changed.

\section{Results}
\begin{figure}[t]
\centering\includegraphics[width=\textwidth]{fig_timeline_refund.pdf}
\caption{One held-out refund pair. Before, Claude (blue) is idle for nine seconds while the fraud check blocks.
After, the check runs in the background (green), Claude finishes its other lookups, and only the remaining wait is
spent idle (gray).}
\label{fig:tlrefund}
\end{figure}

\begin{table}[t]
\caption{Main results, pairs with latency spikes excluded ($n$ shown). Speed-up is mean $\pm$ standard deviation of
baseline/tuned time per pair. Correct is baseline\,$\cdot$\,tuned, over all pairs.}\label{tab:results}
\footnotesize\setlength{\tabcolsep}{2.6pt}
\begin{tabularx}{\textwidth}{@{}>{\raggedright\arraybackslash}p{1.75cm}>{\raggedright\arraybackslash}Xcccccc@{}}
\toprule
Agent & Change chosen & $n$ & Speed-up & Faster & Pred.\ error & Steady / billed cost & Correct\\
\midrule
Incident (v2) & <<inc_plan>> & <<inc_nc>> & <<inc_sp>> & <<inc_faster>> & <<inc_err>> & <<inc_steady>> / <<inc_billed>> & <<inc_correct>>\\
CI, unseen (v2) & <<ci_plan>> & <<ci_nc>> & <<ci_sp>> & <<ci_faster>> & <<ci_err>> & <<ci_steady>> / <<ci_billed>> & <<ci_correct>>\\
\textbf{Refund, held-out (v3)} & <<ref_plan>> & <<ref_nc>> & \textbf{<<ref_sp>>} & \textbf{<<ref_faster>>} & <<ref_err>> & <<ref_steady>> / <<ref_billed>> & <<ref_correct>>\\
\bottomrule
\end{tabularx}
\end{table}

On the held-out refund agent the optimizer chose to run the fraud check asynchronously
(Figure~\ref{fig:tlrefund}, Table~\ref{tab:results}). It predicted <<ref_base_pred>>\,s $\to$ <<ref_pred>>\,s;
measured times were <<ref_base_mean>>\,s $\to$ <<ref_tuned_mean>>\,s. Against the v3 criteria, H2--H5 passed and
\fail{H1 failed}: the mean time-prediction error was <<ref_err>> (maximum <<ref_errmax>>), always optimistic. Under
our pre-registered rule this is therefore not a full held-out success. The approval agent was correctly left
unchanged in 3 of 3 runs, and earlier repeat runs on the incident agent gave <<v1_sp>> with <<v1_err>> mean
prediction error. Figures~\ref{fig:speedup}--\ref{fig:cost} show every pair.

\begin{figure}[t]
\centering\includegraphics[width=0.92\textwidth]{fig_speedup.pdf}
\caption{Speed-up per pair (dashed line: no change). The incident triangle is a pair whose baseline hit an API
latency spike (one request waited 54.6\,s against a 4.2\,s norm); the outlier policy excludes it.}
\label{fig:speedup}
\end{figure}
\begin{figure}[t]
\centering\includegraphics[width=0.92\textwidth]{fig_prediction.pdf}
\caption{Time-prediction error per pair; the shaded band is the $\pm10\%$ target. Incident predictions are
slightly pessimistic, refund and CI predictions optimistic.}
\label{fig:prediction}
\end{figure}
\begin{figure}[t]
\centering\includegraphics[width=0.92\textwidth]{fig_cost.pdf}
\caption{Extra cost per pair, billed (gray) and in steady state (blue); the dashed line is the $+10\%$ budget.
Billed cost scatters widely with cache state; steady-state cost is stable and, for agents whose plan Claude
followed, within the budget.}
\label{fig:cost}
\end{figure}

\section{Failure analysis}
\subsection{The first live tune}
The very first recommendation, before any calibration, was to call every incident tool from code. It predicted
<<first_pred>>\,s and measured <<first_meas>>\,s against a <<first_base>>\,s baseline. Measurement showed about
3,800 extra prompt tokens per request and 2.7\,s to write the code, and Claude split the work into two scripts.
These became the first calibration; the re-planned run chose only the asynchronous load test.

\subsection{The unseen CI agent}
Under protocol v2 the optimizer made the CI agent slower in all five pairs (Figure~\ref{fig:tlci}). Analysis of
the saved runs found three causes.
\begin{enumerate}
\item \textbf{The planner trusted the median.} In two of three profiling runs Claude had work left after starting
the test; in the third it did not, and the median hid the disagreement. Fix: the every-run rule of
Section~3.5.
\item \textbf{Cost measured cache luck.} Billed ratios ranged up to 2.4$\times$. Fix: steady-state pricing
(Section~3.4), after which predicted and measured steady-state cost agree within about 3\% whenever Claude keeps
its plan.
\item \textbf{A tool-contract bug.} The CI logs print tests as \texttt{tests/x.py::name}, but the history tool
accepts only \texttt{name}. In 8 of 13 runs Claude hit the error and retried, wasting about 2.6\,s (8\% of the
run) and 13,000 input tokens each time. AgentCoz now reports such retries.
\end{enumerate}
\begin{figure}[t]
\centering\includegraphics[width=\textwidth]{fig_timeline_ci.pdf}
\caption{CI pair 1. Claude starts the 15-second reproduction in its last batch, so there is nothing to overlap and
the background wait only adds an exchange.}
\label{fig:tlci}
\end{figure}
Applied to the saved runs, the revised planner keeps the incident plan and leaves the CI agent unchanged, the
correct decision. Because these fixes were designed after seeing the CI runs, CI no longer counts as unseen, which
is why the held-out agents of Section~5 were written afterwards.

\subsection{The held-out prediction miss}
On the refund agent the replay was optimistic by about 1.5--2\,s. The likely cause is that the \texttt{wait}
exchange costs a full model request in practice, while the replay assumes half of one. As the protocol requires,
this was not changed after the fact; it is the first item of future work.

\section{Limitations}
\begin{itemize}
\item Small samples: five pairs per agent, one model, one effort level; tool latencies are simulated.
\item The same author wrote the optimizer and the evaluation agents. Freezing the agents before any optimizer run
and reporting every outcome mitigates, but does not remove, this bias.
\item The replay assumes Claude keeps roughly the same plan when modes change; live verification exists to catch
violations, and behaviour shifts are reported.
\item Data flow is inferred by matching values, which can create false dependencies; these make predictions more
conservative.
\item The second held-out agent (pipeline) has not been run yet.
\end{itemize}

\section{Conclusion}
Choosing how each tool is called is a real lever on agent latency, and the right choice depends on the agent's own
dependency structure. AgentCoz turns that choice into a measured decision: it predicts the effect of every option,
recommends only changes that win in every recorded run, verifies them live and learns from its misses. On an agent
it had never seen it chose a change that made the agent <<ref_sp>> faster in every run; its time prediction still
needs work. Next steps are modelling the \texttt{wait} exchange as a full request, running the pipeline held-out
agent, and measuring the saving from fixing the CI tool contract.

\paragraph{Reproducibility.} Code, protocols (\texttt{PROTOCOL\_V2.md}, \texttt{PROTOCOL\_V3.md}), outlier policy,
every raw run and the checksum manifests are in the repository. \texttt{demo.py} explains the results from saved
runs without an API key; \texttt{walkthrough.py} shows each step's source beside its live output; this paper is
rebuilt from the saved runs by \texttt{paper/build\_tex.py}. Total API spend for all experiments: about \$2.33.

\begin{thebibliography}{9}\small
\bibitem{agency} Agency: an open-source platform for debugging, profiling and analyzing AI agents (UC Berkeley),
reported October 2026. \url{https://clawdbytes.com/article/2026-10-21-agency-open-source-platform-for-debugging-profiling-and-analyzing-ai-agents}
\bibitem{toolgraph} toolgraph-profiler. \url{https://github.com/yashkhou/toolgraph-profiler}
\bibitem{agenttrace} agent-trace. \url{https://github.com/neevseedani/agent-trace}
\bibitem{specptc} A.~Zhang. Speculative programmatic tool calling (spec-PTC), 2026.
\url{https://alexzhang13.github.io/blog/2026/spec-ptc/}
\bibitem{spec2} arXiv:2512.15834. \url{https://arxiv.org/abs/2512.15834}
\bibitem{atat} AT-AT. arXiv:2610.34679. \url{https://arxiv.org/abs/2610.34679}
\bibitem{coz} C.~Curtsinger and E.~D.~Berger. Coz: Finding code that counts with causal profiling. In
\emph{Proceedings of the 25th Symposium on Operating Systems Principles (SOSP)}, 2015.
\end{thebibliography}
\end{document}
"""


def main():
    TEX.mkdir(exist_ok=True)
    for n in ("timeline_refund", "timeline_ci", "speedup", "prediction", "cost", "breakdown"):
        shutil.copy(HERE / "figures" / f"fig_{n}.pdf", TEX / f"fig_{n}.pdf")
    for n, svg in (("problem", diagrams.problem()), ("then_now", diagrams.then_now()), ("arch", diagrams.architecture())):
        (TEX / f"fig_{n}.pdf").write_bytes(vlc.svg_to_pdf(svg))
    nums = build.numbers()
    src = re.sub(r"<<(\w+)>>", lambda m: esc(nums[m.group(1)]), BODY)
    (TEX / "agentcoz.tex").write_text(src)
    r = subprocess.run(["tectonic", "-X", "compile", "--keep-logs", "agentcoz.tex"], cwd=TEX,
                       capture_output=True, text=True, timeout=600)
    if r.returncode:
        print(r.stdout[-3000:], r.stderr[-3000:])
        raise SystemExit("tectonic failed")
    warn = [l for l in r.stderr.splitlines() if "Overfull" in l or "Undefined" in l or "Missing character" in l]
    print("\n".join(warn[:20]) or "no overfull boxes or missing glyphs")
    shutil.copy(TEX / "agentcoz.pdf", HERE / "agentcoz.pdf")
    print("wrote paper/agentcoz.pdf")


if __name__ == "__main__":
    main()
