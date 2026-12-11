# Mission Playbooks, No-Arg Routing & Handoff Tables

On-demand execution reference for `workgraph-execute`.

## 1. No-Argument Routing (Never Auto-Run)

If invoked without an explicit mission and the task lease omits `mission`, inspect workspace artifacts (never guess from branch names alone), recommend **one** mission with 1-line evidence + first unverified prerequisite, and wait:
- Needed contracts/seam for a named consumer with no accepted foundation commit → `foundation`
- Scoped behavior/question + task-local adjustment table targeting an `I` merge → `prototype`
- Pinned prototype SHAs to combine without full `S` product sign-off → `integration`
- Clean product base + frozen `I` port/evidence input + `S` product acceptance & simplification restoration → `productization`

## 2. Mission Checklists & Handoff Evidence (Emit ONLY Active Mission's Table)

### `foundation`
- Wire at least one real consumer through actual authority/execution paths (type-only tests do not prove persistence/publication). Preserve prior segment behavior.
- **Handoff**: `Start/Result SHAs | Released Contracts | Real E2E Consumer & Check | Compatibility Notes`.

### `prototype`
- Honor adjustment-table isolation (e.g., fixture-only in-memory store cannot touch user data or claim durability). Resolve local build/test breaks before handing to `I`.
- **Handoff**: `Base/Result SHAs | Entry Points & Run Cmd | Real vs Fixture Results | Active Adjustments & Claim Limits | Merge Assumptions`.

### `integration` (`I`)
- Verify each pinned `SOURCE_SHA`; merge sequentially (`git merge --no-ff --no-commit "$SOURCE_SHA"`, resolve & test, normal hook-checked commit). Permitted repairs: compile/wiring fixes, interface adaptation, glue dedup keeping **every** contribution alive. Forbidden: dropping features, clean-room rewrites, hiding product conflicts behind ad-hoc flags, claiming full `S` acceptance.
- **Handoff Table**:
  `Pinned Source SHA | Merge Commit & Ancestor Proof | Conflict Repairs & Preserved Behavior | Per-Source & Combined Checks | Inherited Limits | Disposition (merged-and-checked | merged-unverified | unmerged)`

### `productization` (`P`)
- Branch from clean product base (`accepted prior P + current foundation`); if prerequisites are stale, stop and report rather than retargeting to `I`. Rejecting messy `I`/prototype code never drops its `S` clause. Restore durability, validation, error handling, and perf/UI simplified in prototypes.
- **Handoff Table**:
  `S Clause | Frozen I / Source SHA | Decision (keep | adapt | rewrite | independent) | P Consumer & SHA | Restored Obligations & Product Gate Evidence`
