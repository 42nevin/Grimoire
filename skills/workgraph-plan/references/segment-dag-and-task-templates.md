# Segment DAG Schematic & Intent Task Templates

Keep the Segment Index planning-only; pass executors only their local `@@@task` lease.

## 1. Two-Segment Continuity Schematic

```text
Clean C0
  |-- import-prototype (on C0 seam) ------------------\
  `-- foundation A1                                   |
         |-- selection-prototype ---------------------+--> I1 (git merge --no-ff)
         `-- input-prototype -------------------------/       | (port/evidence only)
         `------------------------------------------> P1 <----/ -> accepted C1
Accepted C1
  |-- fixtures-prototype -----------------------------\
  `-- foundation A2 (omit if C1 seam suffices)        +--> I2 (git merge --no-ff)
         `-- wal-recovery-prototype ------------------/       | (port/evidence only)
         `------------------------------------------> P2 <----/ -> accepted C2 (retains C1 + Seg 2)
```

## 2. Planning-Only Segment Index Note (Never Embed in `@@@task`)

- **Basis**: `S` rev & amendments | inspected `HEAD` SHA | protected behavior | settled semantics | unrun evidence limits.
- **DAG Table**: `Task ID | Segment | Mission | Edge & Input SHAs (prereq / merge / port) | Clean Start -> Exit | Binding Rationale`.
- **Clause Map**: `S Clause | Prototype/I Evidence | P Owner Task | Status (outline | ready | active | verified | stale | deferred)`.
- **Impact Log (settled-semantics edits)**: affected producers/consumers/fixtures, `stale` tasks/receipts, preserved checkpoints.

## 3. Local `@@@task` Mission Lease Template

Include **only** fields for the assigned `mission` (`foundation | prototype | integration | productization`):
- **Lease**: `mission`, owner specialist, effect domains, files/exclusions, branch/worktree rule, clean `start_sha`, pinned `source_shas` (`merge` heads for `I`; frozen `I` `port` SHA for `P`).
- **Invariants**: assigned `S`/L1 clauses, real E2E consumer, protected prior segment behavior, hard-cut retirements.
- **Scoped Adjustments** (`prototype`/inherited by `I`; empty = `0` waivers; `P` lists restorations): `Requirement | Simplification | Isolation | Claim Limit | P Restoration Owner`.
- **Mission Delta**: `foundation` (contracts + E2E consumer test) | `prototype` (question answered + runnable check + merge notes) | `integration` (ordered `--no-ff` merges + per-source smoke + combined checks; escalate product conflicts) | `productization` (clean product `start_sha`, per-clause `keep|adapt|rewrite|independent`, restored shortcuts, full `S`/regression gates).
- **Gates & Stops**: exact commands, receipt path, check labels (`passed|failed|not run|blocked|out of scope`), stops (`[NEEDS SPEC-WRITER RULING]` on unleased edits; `[NEEDS ROOT-CAUSE DIAGNOSIS]` at 2 failed fixes/defect or 2 failed runs/gate across handoffs).
