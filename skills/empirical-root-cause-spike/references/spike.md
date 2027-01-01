# Authorized Sherlock Spike Protocol (`empirical-root-cause-spike`)

Read-only causal diagnosis mode for authorized `sherlock` investigations (after two failed attempts, a mystery crash/flake/perf problem, unexplained constants, or a Debate/Tourney factual/UX tie). For bounded `implementor`/`developer`/`test-runner` runtime capture or live crash/hang/leak/DWARF triage commands, load [capture.md](capture.md) and [native-crash-and-hang-triage.md](native-crash-and-hang-triage.md).

## 1. Isolation, Authority & Depth Over Breadth (`write-before-run`)

- **Zero primary mutation**: never mutate the primary checkout, Git history, or Spec; work solely in disposable worktrees or `$TMPDIR` and clean temporary state before returning. Run probes yourself (`scout` static facts or authorized live GUI repro via [gui-e2e-verification](../../gui-e2e-verification/SKILL.md) when permitted; never delegate fixes, suites, QA, or design rulings; no self-grant).
- **Write-before-run falsifier**: freeze `HEAD` SHA, env, failing observation, and prior attempts; write **one** falsifiable 1-sentence hypothesis, strongest baseline/edge, probe, and pass/fail oracle **before** running (for 2-attempt breakers, mystery flake/crash/`SIGKILL`/RSS/perf regressions, unexplained constants, or Round-2 factual/UX ties—**never** value ties and **never** invent failures for a ticket or tie).
- **Depth before breadth**: while attribution stays open, go **one layer deeper before wider**—let negative evidence falsify the premise instead of rationalizing; park tangents at the end instead of running shallow surveys (drop side branches if cutting half says more; if blocked short of the edge, state exact depth and next blocker).
- Machine, OS, or debugger correlation is evidence, not cause, until the minimal state delta reproduces deterministically; revert denied scratch attempts cleanly to baseline before the next hypothesis.

## 2. Causal Probes (`entry -> propagation -> failure` vs Matched Controls)

Keep security investigations strictly defensive and source-only (`0` exploits or live payloads).

- **Live repro, matched controls, bisect & provenance**:
  - Build a minimal repro keeping the failure alongside a **matched control executing actual work** (e.g. pipe-drain vs computation controls measuring real workload cost—never bare target comparisons without actual work), or run a side-blind pre/post worktree check emitting whole-line stdout `REPRO_REACHED` via [../scripts/dual_worktree_repro.py](../scripts/dual_worktree_repro.py).
  - Use disposable `git bisect run`, vetted timing/RSS counters (checking limiter, errors, and executed work), or `git log -S`/`-L`/`git blame` + commit/PR archaeology strictly separating **verbatim author rationale**, **labeled inferences**, and **unanswered gaps**.
- **Offline trace forensics**:
  - Treat existing captures (`.cpuprofile`, `.json.gz`, spindump, `.heapsnapshot`, core/log) as **fixed read-only datasets—never overwrite by re-running**.
  - Load large captures into a queryable table (e.g. SQLite samples/frames/retainers) before reading; walk hot paths, wait states, and retainer chains to exact `file:symbol:line` via artifact symbols (note missing/unmapped symbols plainly); mark single-capture results as the strongest artifact-supported hypothesis unless confirmed by paired before/after captures.
- **Throwaway prototype**:
  - For pre-Spec behavioral, timing, or UI forks, build the lightest scratch instrument (`$TMPDIR` or disposable dir, never product source) placing `2–3` labeled variants behind a switcher to capture observed timings, outputs, or screenshots.
  - Label explicitly as **throwaway decision evidence, never merged directly** into production. Mid-Tourney spike findings must be **de-seated** into a neutral Common Addendum before sharing with seats.

## 3. Verdict, Matched-Control Stop & Escalation

- **Autonomous read-only controls & stop rule**: run concrete read-only controls autonomously within the **two-investigation ceiling per delivery defect**; stop deeper probes once matched controls explain dominant cost and no clean local fix closes the gap (**no absolute physical lower bound required**).
- **Uncertainty & escalation**: when unresolved, omit any verdict tag—list confounders and the smallest matched control needed next (never a future runbook). Escalate on genuine first-pass exhaustion or a **second inconclusive investigation** on the same defect (`0` third investigation, `0` invented impossibility).
- **Budgets & exact proven tags** (evidence note `<= 6 KB`; parent return `<= 10` lines, `<= 500` chars; open proven returns with the exact bracketed tag first):
  - `[CONTRACT IMPACT: NONE — ROUTE TO IMPLEMENTOR]` — local bug + regression oracle.
  - `[CONTRACT IMPACT: HYPOTHESIS REVISION — ROUTE TO IMPLEMENTOR]` — tactic only, no contract/target change or task re-split; attach `<= 15`-line Remediation Brief + verification oracle.
  - `[CONTRACT IMPACT: DERIVED TARGET — ROUTE TO SPEC-WRITER]` — disproven premise, no defect/regression, constraints intact; attach matched controls and `Proposed Spec Delta`, never waive.
  - `[CONTRACT IMPACT: ARCHITECTURAL — ROUTE TO SPEC-WRITER]` — boundary/schema/task change; attach unique `Proposed Spec Delta` or open Debate tradeoffs.
  - `[CONTRACT IMPACT: USER GOAL CONFLICT — ESCALATE TO PRINCIPAL]` — evidenced binding conflict, not mere target miss.
  - `[SPIKE REPORT: CONFIRMED]` | `[SPIKE REPORT: FALSIFIED]` — Debate/Tourney factual/UX tie spikes.
