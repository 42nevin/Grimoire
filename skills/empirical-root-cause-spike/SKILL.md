---
name: empirical-root-cause-spike
description: "Falsify a causal hypothesis via isolated live probes, git-provenance archaeology, offline trace forensics, or throwaway prototypes after two failed attempts, a mystery crash/perf problem, or an architectural factual deadlock."
---

# Empirical Root-Cause Spike

Zero primary checkout, Git-history, or Spec mutation: work solely in disposable worktrees or `$TMPDIR` and clean up before returning. Run probes yourself (`scout` static facts or `desktop-operator` GUI evidence only when permitted; zero fix/suite/QA/design delegation).

1. **Write-before-run hypothesis**: freeze SHA, env, symptom, and prior attempts; write **1** falsifiable hypothesis, probe, and pass/fail oracle **before** running (2-attempt breakers, mystery flake/crash/`SIGKILL`/RSS/perf regressions, unexplained constants, or R2 factual/UX ties—never value ties). Correlation != cause until minimal state delta reproduces; revert denied scratch attempts cleanly before testing the next hypothesis.
2. **Causal probe (`entry -> propagation -> failure` vs control; static-only on security—`0` exploits/payloads)**:
   - *Live repro / bisect / provenance*: minimal repro + control, disposable `git bisect run`, vetted counters (limiter, errors, executed work), or `git log -S`/`-L`/`blame` + PR archaeology separating **verbatim author rationale**, **labeled inferences**, and **unanswered gaps**.
   - *Offline trace forensics*: treat captures (`.cpuprofile`, `.json.gz`, spindump, `.heapsnapshot`, core/log) as **read-only—never overwrite by re-running**; load large traces into a queryable table (e.g., SQLite samples/frames/retainers), walk hot/wait/retainer chains to `file:symbol:line` (noting missing symbols), and qualify single captures unless paired before/after.
   - *Throwaway prototype*: compare `2–3` labeled behavioral/timing/UI variants behind a switcher in `$TMPDIR`—explicitly **throwaway decision evidence, never merged** (de-seat mid-Tourney findings into a neutral Common Addendum first).
3. **Verdict**: open evidence note (`<= 6 KB`) and parent report (`<= 10` lines, `<= 500` chars) with **1** exact tag when proven (untagged if unresolved): `[CONTRACT IMPACT: NONE — ROUTE TO IMPLEMENTOR]` | `[CONTRACT IMPACT: ARCHITECTURAL — ROUTE TO SPEC-WRITER]` | `[SPIKE REPORT: CONFIRMED]` | `[SPIKE REPORT: FALSIFIED]`.
