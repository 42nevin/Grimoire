# Segment DAG Schematic & Intent Task Templates

On-demand planning templates for `workgraph-plan`. Keep the Segment Index planning-only; give executors only their local `@@@task` lease.

## 1. Two-Segment Continuity Schematic

```text
Clean C0
  |-- import-prototype (on C0 seam) ------------------\
  `-- foundation A1                                   |
         |-- selection-prototype ---------------------+--> I1 (git merge --no-ff)
         `-- input-prototype -------------------------/       | (port/evidence only)
         `------------------------------------------> P1 <----/
                                                       |
                                              accepted product C1
Accepted C1
  |-- fixtures-prototype -----------------------------\
  `-- foundation A2 (omit if C1 seam suffices)        +--> I2 (git merge --no-ff)
         `-- wal-recovery-prototype ------------------/       | (port/evidence only)
         `------------------------------------------> P2 <----/
                                                       |
                                              accepted product C2 (retains C1 + Seg 2)
```

## 2. Planning-Only Segment Index Note (Do Not Embed in Execution Tasks)

- **Basis**: `S` rev & amendments | inspected HEAD SHA | protected behavior | settled semantics | unrun evidence limits.
- **DAG & Segment Table**: `Task ID | Segment | Mission | Edge Type & Input SHAs (prereq / merge / port) | Clean Start -> Exit | Specialist/Binding Rationale`.
- **Clause Ownership**: `S Clause | Prototype/I Evidence | P Owner Task | Status (outline | ready | active | verified | stale | deferred)`.
- **Impact Log (on settled-semantics change)**: affected producers/consumers/fixtures, tasks/receipts marked `stale`, preserved checkpoints.

## 3. Intent `@@@task` Mission Lease Block (Local Executor Contract)

Include **only** fields for the single assigned mission (`foundation` | `prototype` | `integration` | `productization`):

- **Lease & Mission**: `mission`, owner specialist, effect domains, leased files/exclusions, branch/worktree rule, clean `start_sha`, pinned `source_shas` (`merge` heads for `I`; frozen `I` `port` SHA for `P`).
- **Outcome & Invariants**: assigned `S`/L1 clauses, real E2E consumer, protected prior segment behavior, hard-cut retirements.
- **Scoped Adjustments** (`prototype` / inherited by `I`; empty = zero waivers; `P` lists mandatory restorations):
  `Requirement | Approved Simplification | Isolation | Claim Limit | P Restoration Owner`
- **Mission Delta**:
  - `foundation`: contracts established + real E2E consumer test.
  - `prototype`: decisive question answered + runnable check + merge assumptions for `I`.
  - `integration`: ordered prototype SHAs + per-source smoke + combined checks (`--no-ff` merges; escalate product conflicts).
  - `productization`: clean product `start_sha` (never `I`), per-clause `keep|adapt|rewrite|independent` obligation, restored prototype shortcuts, full `S`/regression gates.
- **Verification & Escalation**: exact commands, receipt/evidence path, mandatory vs. optional flags (`passed|failed|not run|blocked|out of scope`), stop triggers (`[NEEDS SPEC-WRITER RULING]` on unleased edits; `[NEEDS ROOT-CAUSE DIAGNOSIS]` after two failed fixes for one defect or two failed runs of one acceptance gate, including inherited attempts).
