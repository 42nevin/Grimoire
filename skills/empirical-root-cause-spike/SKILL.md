---
name: empirical-root-cause-spike
description: "Falsify a causal hypothesis after two failed attempts, a mystery crash or performance problem, or an architectural factual deadlock."
---

# Empirical root-cause spike

No primary checkout, git-history or Spec mutation. Work in disposable worktrees or `$TMPDIR`; clean temp state before returning. Run probes yourself; if permitted, request only scout static facts or desktop-operator GUI evidence. Never delegate a fix, suite, QA or design ruling.

1. Freeze revision, env, failing command/observation and attempted fixes. State one testable hypothesis and what confirms/falsifies it. Trigger on the two-attempt breaker, mystery flake/crash/SIGKILL/RSS, performance bottleneck, pre-Spec platform unknown, or bounded round-2 factual tie. Not a way to settle a value tie.
2. Isolate the suspect branch or resource: measured `entry → propagation → failure` with a contrasting control, not correlated symptoms. Prefer a 5–10-line non-security repro, `git bisect run` in disposable worktree, sampling/time/RSS/query or build timings for Pareto bottlenecks, or inspection of UNSAT/vacuous mutants as appropriate. Security defects stay defensive and source-only; do not reproduce an exploit or develop a payload.
3. Record input, commands, counts/measurements, causal evidence and limitations. If still unresolved or blocked, say so without fabricating a verdict or patching again.

Open the evidence note (≤6 KB) and parent return (≤10 lines/≤500 chars) with exactly one applicable verdict tag once established:

- `[CONTRACT IMPACT: NONE — ROUTE TO IMPLEMENTOR]` — cause confirmed and existing contract sufficient.
- `[CONTRACT IMPACT: ARCHITECTURAL — ROUTE TO SPEC-WRITER]` — proved a contract/boundary change is needed.
- `[SPIKE REPORT: CONFIRMED]` or `[SPIKE REPORT: FALSIFIED]` — bounded factual probe, not a delivery or architecture decision.
