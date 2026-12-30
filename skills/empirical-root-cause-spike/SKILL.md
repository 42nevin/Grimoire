---
name: empirical-root-cause-spike
description: "Falsify a causal hypothesis via isolated live probes, git-provenance archaeology, offline trace forensics, or throwaway prototypes after two failed attempts, a mystery crash/perf problem, or an architectural factual deadlock."
---

# Empirical Root-Cause Spike

Zero primary checkout, Git-history or Spec mutation; work solely in disposable worktrees or `$TMPDIR` and clean temp state before returning. Run probes yourself (`scout` static facts or `desktop-operator` GUI evidence only when permitted; never delegate fixes, suites, QA or design rulings).

1. **Hypothesis & depth over breadth (`write-before-run`)**: freeze SHA, env, failing observation and prior attempts; write **one** falsifiable 1-sentence hypothesis, strongest baseline/edge, probe and pass/fail oracle **before** running (for 2-attempt breakers, mystery flake/crash/`SIGKILL`/RSS/perf regressions, unexplained constants or Round-2 factual/UX ties—never value ties). While attribution stays open, go **one layer deeper before wider**: let negative evidence falsify the premise instead of rationalizing; park tangents at end instead of shallow surveys (drop side branches if cutting half says more; if blocked short of edge, state exact depth and next blocker). Machine/OS/debugger correlation is evidence, not cause, until the minimal state delta reproduces deterministically; revert denied scratch attempts cleanly to baseline before the next hypothesis.
2. **Causal probe (`entry -> propagation -> failure` vs control; defensive source-only on security—zero exploits/payloads)**:
   - *Live repro / bisect / provenance*: minimal repro keeping failure + control (or side-blind pre/post worktree check emitting `REPRO_REACHED` via [scripts/dual_worktree_repro.py](scripts/dual_worktree_repro.py)), disposable `git bisect run`, vetted timing/RSS counters (checking limiter, errors, executed work) or `git log -S`/`-L`/`git blame` + PR archaeology separating **verbatim author rationale**, **labeled inferences** and **unanswered gaps**.
   - *Offline trace forensics*: treat existing captures (`.cpuprofile`, `.json.gz`, spindump, `.heapsnapshot`, core/log) as **fixed read-only datasets—never overwrite by re-running**. Load large captures into a queryable table (e.g. SQLite samples/frames/retainers) first; walk hot paths/wait states/retainer chains to `file:symbol:line` via artifact symbols (note missing symbols plainly); mark single-capture results as strongest artifact-supported hypothesis unless paired before/after.
   - *Throwaway prototype*: for pre-Spec behavioral/timing/UI forks, build lightest scratch instrument (`$TMPDIR`/disposable dir, never product source) putting `2–3` labeled variants behind a switcher for timings/outputs/screenshots; label explicitly as **throwaway decision evidence, never merged directly**. Mid-Tourney spike findings must be **de-seated** into a neutral Common Addendum before sharing with seats.
3. **Verdict**: run concrete read-only controls autonomously within the two-investigation ceiling per delivery defect; stop deeper probes once matched controls explain dominant cost and no clean local fix closes the gap (no absolute lower bound required). Unresolved → untagged confounders + next control or exhaustion. Evidence note <= 6 KB; parent <= 10 lines, <= 500 chars. One proven tag:
   - `[CONTRACT IMPACT: NONE — ROUTE TO IMPLEMENTOR]` — local bug + regression oracle.
   - `[CONTRACT IMPACT: HYPOTHESIS REVISION — ROUTE TO IMPLEMENTOR]` — tactic only, no contract/target change or task re-split; <= 15-line brief + oracle.
   - `[CONTRACT IMPACT: DERIVED TARGET — ROUTE TO SPEC-WRITER]` — disproven premise, no defect/regression, constraints intact; attach controls and Proposed Spec Delta, never waive.
   - `[CONTRACT IMPACT: ARCHITECTURAL — ROUTE TO SPEC-WRITER]` — boundary/schema/task change; unique delta or open Debate tradeoffs.
   - `[CONTRACT IMPACT: USER GOAL CONFLICT — ESCALATE TO PRINCIPAL]` — evidenced binding conflict, not mere target miss.
   - `[SPIKE REPORT: CONFIRMED]` | `[SPIKE REPORT: FALSIFIED]` — Debate/Tourney factual tie spikes.
