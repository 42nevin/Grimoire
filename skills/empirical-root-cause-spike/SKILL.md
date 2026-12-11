---
name: empirical-root-cause-spike
description: "Falsify a causal hypothesis via isolated live probes, git-provenance archaeology, offline trace forensics, or throwaway prototypes after two failed attempts, a mystery crash/perf problem, or an architectural factual deadlock."
---

# Empirical Root-Cause Spike

Zero primary checkout, Git-history, or Spec mutation. Work solely in disposable worktrees or `$TMPDIR` and clean temp state before returning. Run probes yourself (`scout` static facts or `desktop-operator` GUI evidence only when permitted; never delegate fixes, suites, QA, or design rulings).

1. **Hypothesis**: freeze SHA, env, failing observation, and prior attempts; state **one** falsifiable hypothesis + pass/fail oracle (for 2-attempt breakers, mystery flake/crash/`SIGKILL`/RSS/perf regressions, unexplained constants, or Round-2 factual/UX ties—never value ties).
2. **Causal probe (`entry -> propagation -> failure` vs control; defensive source-only on security—zero exploits/payloads)**:
   - *Live repro / bisect / provenance*: 5–10-line repro, disposable `git bisect run`, vetted timing/RSS counters (checking limiter, errors, executed work), or `git log -S` / `-L` / `git blame` + PR archaeology separating **verbatim author rationale**, **labeled inferences**, and **unanswered gaps**.
   - *Offline trace forensics*: treat existing captures (`.cpuprofile`, `.json.gz`, spindump, `.heapsnapshot`, core/log) as **fixed read-only datasets—never overwrite by re-running**. Load large captures into a queryable table (e.g., SQLite samples/frames/retainers) first; walk hot paths/wait states/retainer chains to `file:symbol:line` via artifact symbols (noting missing symbols plainly); mark single-capture results as strongest artifact-supported hypothesis unless paired before/after.
   - *Throwaway prototype*: for pre-Spec behavioral/timing/UI forks, build the lightest scratch instrument (`$TMPDIR`/disposable dir, never product source) placing `2–3` labeled variants behind a switcher to record timings/outputs/screenshots; state explicitly it is **throwaway decision evidence, never merged directly**.
3. **Verdict**: open evidence note (`<= 6 KB`) and parent return (`<= 10` lines, `<= 500` chars) with **one** tag once proven (leave untagged if unresolved):
   - `[CONTRACT IMPACT: NONE — ROUTE TO IMPLEMENTOR]`
   - `[CONTRACT IMPACT: ARCHITECTURAL — ROUTE TO SPEC-WRITER]`
   - `[SPIKE REPORT: CONFIRMED]` | `[SPIKE REPORT: FALSIFIED]`
