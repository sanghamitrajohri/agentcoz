# Outlier policy, version 1

Written 21 Dec 2026, **before** any experiment that applies it. `outliers.py` implements exactly this
text. Every result file records this file's SHA-256, so any later edit is visible. Changing the policy
means a new version number. Nothing is applied retroactively without being reported as such.

## Why there is a policy

In `experiment-20261221-143052.json` (pair 4), one model request took 28.4 s to its first token
against ≈4.4 s in every comparable request. The agent's behavior was unchanged. Time to first token
on the API is dominated by server-side queueing, which the agent cannot influence. One such response
distorted both a measured speedup (1.93×) and a prediction (+87% error). That was noticed after the
fact. This policy fixes the rule in advance.

## Definitions

- **TTFT**: time from sending a model request to its first streamed content delta.
- **Position**: the 1-based index of a model request within its run.
- **Reference TTFT** of a position: the median TTFT of all sampled requests at that position, in the
  same experiment arm (baseline or tuned), on the same workload. If fewer than 3 requests are available
  at that position, the reference is the median TTFT of all sampled requests in that arm and workload.
  Container resumes (no tokens in or out, no TTFT) are never considered.

## Rule 1: latency spike (request level)

A sampled request is a **latency spike** if **both** hold:
- its TTFT > 3 × the reference TTFT of its position, **and**
- its TTFT − reference TTFT > 5.0 s.

Both conditions are required so that small absolute jitter on fast requests is never flagged.

## Rule 2: outlier run

A run that contains **at least one latency spike** is an **outlier run**.

## Rule 3: failures are not outliers

A run that errors or gives a wrong answer is a **failure**, never an outlier. Failures are counted in
every correctness metric, in both views. Their wall-clock times are excluded from timing statistics
in both views (an incomplete run has no comparable time), and the number excluded is reported.

## Rule 4: pairs

In a paired comparison, a pair is excluded from the **"without outliers"** view if either of its runs
is an outlier run. The **"all runs"** view keeps it.

## Rule 5: reporting

Every metric is reported **twice**: all runs, and without outlier runs. Each view states its n. The
flagged requests are listed with position, TTFT and reference. Nothing else is excluded, for any reason.

## Rule 6: robust profiling (prediction inputs, not reported results)

When AgentCoz profiles several baseline runs, a spiking request's duration is corrected by removing
only its excess wait: `duration − (TTFT − reference TTFT)`. Decode time is kept. This changes the
predictor's input only; measured results are never altered.
