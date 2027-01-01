---
name: empirical-root-cause-spike
description: "Capture or Sherlock spikes."
---

# Empirical Root-Cause Spike

Bind manifest (missing->hold). Capture skips greenfield/1st assertion miss (never 0-fail spikes/ties).

| Mode | Entry |
|---|---|
| Capture (implementor/dev/runner: crash/hang/leak/DWARF/1st fail; no Sherlock auth; authorized 2nd repair w/o cap reset) | [capture.md](references/capture.md), [triage](references/native-crash-and-hang-triage.md) |
| Sherlock spike (2 fails or 0-fail mystery/factual/timing/UI tie; 0 value ties/invented fails; $TMPDIR/worktrees, clean temp, 0 primary/history/Spec/fix/QA/self-grant; security: defensive source-only, 0 exploits/payloads) | [spike.md](references/spike.md), [repro](scripts/dual_worktree_repro.py) |

- **Write-before-run**: freeze SHA/env/attempts; write 1 falsifiable hypothesis/probe/oracle first; carry ledger (attempt->premise->probe->verdict: Falsified/Confirmed/Unresolved) across handoffs; revert denied.
- **Traces/no false greens**: captures read-only: never overwrite; 0 invented frames/fails. Ban exit(0) masks, swallowed errors, weak assertions, blind retries, timeout bumps, lazy leak deferrals; causal completion (barrier/join/ack) & matched controls doing actual work (pipe-drain vs compute).
- **2-failure breaker**: 2 failed fixes/defect (any premise/flag/timeout/env/wrapper) or 2 fails/gate (any blockers) across owners->no 3rd try; hand off `[NEEDS ROOT-CAUSE DIAGNOSIS]`, stop probing. Exclude pre-fix RED & edit-compile; verified fix splits defects; swaps never reset caps.
- **Verdicts** (<=6KB; <=10L/500ch): 2-spike cap/defect; stop once matched controls explain dominant cost & no clean local fix closes gap (no lower bound). Unresolved->no tag (confounders+next control); escalate exhaustion/2nd inconclusive: `[CONTRACT IMPACT: NONE — ROUTE TO IMPLEMENTOR]`, `[CONTRACT IMPACT: HYPOTHESIS REVISION — ROUTE TO IMPLEMENTOR]` (<=15L), `[CONTRACT IMPACT: DERIVED TARGET — ROUTE TO SPEC-WRITER]` (delta, no waive), `[CONTRACT IMPACT: ARCHITECTURAL — ROUTE TO SPEC-WRITER]`, `[CONTRACT IMPACT: USER GOAL CONFLICT — ESCALATE TO PRINCIPAL]`, `[SPIKE REPORT: CONFIRMED]`|`[SPIKE REPORT: FALSIFIED]`.
