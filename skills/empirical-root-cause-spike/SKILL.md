---
name: empirical-root-cause-spike
description: "Falsify a causal hypothesis via isolated live probes, git-provenance archaeology, offline trace forensics, or throwaway prototypes after two failed attempts, a mystery crash/perf problem, or an architectural factual deadlock."
---

# Empirical Root-Cause Spike

Zero primary checkout, Git-history, or Spec mutation. Work solely in disposable worktrees or `$TMPDIR` and clean temp state before returning. Run probes yourself (`scout` static facts or `desktop-operator` GUI evidence only when permitted; never delegate fixes, suites, QA, or design rulings).

1. **Hypothesis (`write-before-run`)**: freeze SHA, env, failing observation, and prior attempts; document **one** falsifiable hypothesis, planned probe, and pass/fail oracle **before** running (for 2-attempt breakers, mystery flake/crash/`SIGKILL`/RSS/perf regressions, unexplained constants, or Round-2 factual/UX ties—never value ties). Treat machine/OS/debugger correlation as evidence rather than a cause until the minimal state delta reproduces deterministically, and revert denied scratch attempts cleanly to baseline before trying the next hypothesis.
2. **Causal probe (`entry -> propagation -> failure` vs control; defensive source-only on security—zero exploits/payloads)**:
   - *Live repro / bisect / provenance*: minimal repro preserving the failure and its control (or side-blind pre/post worktree verification emitting `REPRO_REACHED` via [scripts/dual_worktree_repro.py](scripts/dual_worktree_repro.py)), disposable `git bisect run`, vetted timing/RSS counters (checking limiter, errors, executed work), or `git log -S` / `-L` / `git blame` + PR archaeology separating **verbatim author rationale**, **labeled inferences**, and **unanswered gaps**.
   - *Offline trace forensics*: treat existing captures (`.cpuprofile`, `.json.gz`, spindump, `.heapsnapshot`, core/log) as **fixed read-only datasets—never overwrite by re-running**. Load large captures into a queryable table (e.g., SQLite samples/frames/retainers) first; walk hot paths/wait states/retainer chains to `file:symbol:line` via artifact symbols (noting missing symbols plainly); mark single-capture results as strongest artifact-supported hypothesis unless paired before/after.
   - *Throwaway prototype*: for pre-Spec behavioral/timing/UI forks, build the lightest scratch instrument (`$TMPDIR`/disposable dir, never product source) placing `2–3` labeled variants behind a switcher to record timings/outputs/screenshots; state explicitly it is **throwaway decision evidence, never merged directly**. Any mid-Tourney spike findings must be **de-seated** into a neutral Common Addendum before sharing with competing seats.
3. **Verdict**: open evidence note (`<= 6 KB`) and parent return (`<= 10` lines, `<= 500` chars) with **one** tag once proven (untagged if unresolved):
   - `[CONTRACT IMPACT: NONE — ROUTE TO IMPLEMENTOR]` — code-internal fix + verification oracle.
   - `[CONTRACT IMPACT: HYPOTHESIS REVISION — ROUTE TO IMPLEMENTOR]` — falsifies a revisable Design Hypothesis (User Goals/ACs & cross-module contracts intact; no multi-task `@@@task` re-split); attach `<= 15`-line Remediation Brief + oracle (bypasses `spec-writer`).
   - `[CONTRACT IMPACT: ARCHITECTURAL — ROUTE TO SPEC-WRITER]` — cross-module contract/schema/multi-task `@@@task` change; attach compact `Proposed Spec Delta` (unique solution → Delta-Accept) or open tradeoffs (→ Debate).
   - `[CONTRACT IMPACT: USER GOAL CONFLICT — ESCALATE TO PRINCIPAL]` — binding User Goal/AC impossible/disproportionate (bypasses `spec-writer` → Principal).
   - `[SPIKE REPORT: CONFIRMED]` | `[SPIKE REPORT: FALSIFIED]` — Debate/Tourney factual tie spikes.
