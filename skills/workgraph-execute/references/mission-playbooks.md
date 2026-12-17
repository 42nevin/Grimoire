# Mission Playbooks, No-Arg Routing & Handoff Tables

## 1. No-Argument Routing (Recommend 1 Mission + Evidence + 1st Unverified Prereq & Wait)

Inspect workspace artifacts (never branch names alone):
- Missing seam/contracts for a named consumer → `foundation`
- Scoped question + adjustment table targeting `I` → `prototype`
- Pinned prototype SHAs to combine pre-productization → `integration`
- Clean product base + frozen `I` port input + `S` acceptance & shortcut restoration → `productization`

## 2. Active-Mission Checklists & Handoff Tables (Emit Active Mission Only)

- **`foundation`**: exercise `>= 1` real consumer through live authority/execution paths (type checks != persistence proof); preserve prior behavior.
  - *Handoff*: `Start/Result SHAs | Released Contracts | Real E2E Consumer & Check | Compatibility Notes`
- **`prototype`**: enforce adjustment-table isolation (fixture stores never touch real user data or claim durability); fix local build/test breaks pre-`I`.
  - *Handoff*: `Base/Result SHAs | Entry Points & Run Cmd | Real vs Fixture Results | Active Adjustments & Claim Limits | Merge Assumptions`
- **`integration` (`I`)**: verify each pinned `SOURCE_SHA`, `git merge --no-ff --no-commit "$SOURCE_SHA"`, resolve wiring/interface glue keeping **every** contribution alive (never drop features, rewrite clean-room, hide product conflicts behind flags, or claim `S` sign-off), test, and commit normally.
  - *Handoff*: `Pinned Source SHA | Merge Commit & Ancestor Proof | Conflict Repairs & Preserved Behavior | Per-Source & Combined Checks | Inherited Limits | Disposition (merged-and-checked | merged-unverified | unmerged)`
- **`productization` (`P`)**: branch from clean product base (`accepted prior P + current foundation`; stop if stale—never retarget to `I`); rejecting messy `I` code never drops its `S` clause; restore durability, validation, error handling, and perf/UI.
  - *Handoff*: `S Clause | Frozen I / Source SHA | Decision (keep | adapt | rewrite | independent) | P Consumer & SHA | Restored Obligations & Product Gate Evidence`
