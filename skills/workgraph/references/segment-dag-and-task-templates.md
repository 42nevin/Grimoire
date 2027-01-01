# Workgraph Planning Mode: Decomposition Rules, DAG Schematic & Task Templates

On-demand planning rules and templates for `workgraph` (Planning mode). Never mutate code/Git, create worktrees, or dispatch waves (`ready` != dispatch authorization; PM dispatches verified specialists). Keep the Segment Index planning-only; give executors only their local `@@@task` mission block.

## 1. Vertical Slicing, Bindings & Scoped Adjustments

- **Pin before slicing**: pin Spec `S` (User Goals/AC + amendments), repo rules, and `HEAD`; separate verified code/receipts from open product questions (ask only when ambiguity shifts user goals, authority, boundaries, or gates).
- **Complete vertical behaviors**: define slice boundaries, missions, DAG edges, and AC before specialist/model bindings; slice by observable vertical behavior (model + commands + persistence + real E2E consumer + fixtures/tests together—never `model -> wiring -> postponed tests` layers or consumer-less helpers). Keep coupled state/identity/persistence invariants under one writer slice and retire superseded paths in hard cuts.
- **Post-decomposition bindings** (`mission != model tier`): match specialist/model (`implementor`/`developer` + declared `modelOptions`/effort) to semantic uncertainty, coupling, verification depth, data/security risk, toolchain access, and rework cost (e.g., WAL/crash `prototype` → frontier high-reasoning binding; bounded adapter → fast binding). Mark unverified host bindings unknown; keep binding rationale + global DAG in the Segment Index, **never** inside executor `@@@task` blocks.
- **Task-local adjustment fields** (approval & non-waivable gates owned by [../SKILL.md](../SKILL.md)): list every approved relaxation with columns `requirement | simplification | isolation | claim limit | P restoration owner` (empty = `0` waivers).
- **Settled-semantics impact inventory** (checkpoint preservation owned by [../SKILL.md](../SKILL.md)): inventory affected behavior, producers/consumers, and fixtures/tests, mark invalidated tasks/receipts **`stale`**, and update affected task blocks before releasing dependents.

## 2. Two-Segment Continuity Schematic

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

## 3. Planning-Only Segment Index Note (Do Not Embed in Execution Tasks)

- **Basis**: `S` rev & amendments | inspected HEAD SHA | protected behavior | settled semantics | unrun evidence limits.
- **DAG & Segment Table**: `Task ID | Segment | Mission | Edge Type & Input SHAs (prereq / merge / port) | Clean Start -> Exit | Specialist/Binding Rationale`.
- **Clause Ownership**: `S Clause | Prototype/I Evidence | P Owner Task | Status (outline | ready | active | verified | stale | deferred)`.
- **Impact Log (on settled-semantics change)**: affected producers/consumers/fixtures, tasks/receipts marked `stale`, preserved checkpoints.

## 4. Intent `@@@task` Mission Block (Local Executor Contract)

Include **only** fields for the single assigned mission (`foundation` | `prototype` | `integration` | `productization`):

- **Scope & Mission**: `mission`, owner specialist, expected area / coarse parallel module partition (only when peers edit concurrently), branch/worktree rule, clean `start_sha`, pinned `source_shas` (`merge` heads for `I`; frozen `I` `port` SHA for `P`).
- **Outcome & Invariants**: assigned User Goals / `S` clauses, real E2E consumer, protected prior segment behavior, hard-cut retirements.
- **Scoped Adjustments** (`prototype` / inherited by `I`; empty = zero waivers; `P` lists mandatory restorations):
  `Requirement | Approved Simplification | Isolation | Claim Limit | P Restoration Owner`
- **Mission Delta**:
  - `foundation`: contracts established + real E2E consumer test.
  - `prototype`: decisive question answered + runnable check + merge assumptions for `I`.
  - `integration`: ordered prototype SHAs + per-source smoke + combined checks (`--no-ff` merges; escalate product conflicts).
  - `productization`: clean product `start_sha` (never `I`), per-clause `keep|adapt|rewrite|independent` obligation, restored prototype shortcuts, full `S`/regression gates.
- **Verification & Escalation**: exact commands, receipt/evidence path, mandatory vs. optional flags (`passed|failed|not run|blocked|out of scope`), explicit disclosure of any files/deps touched beyond expected area, stop triggers (active-peer collision or shared-contract/User-Goal conflict via parent; `[NEEDS ROOT-CAUSE DIAGNOSIS]` after two failed fixes for one defect or two failed runs of one acceptance gate, including inherited attempts).
