---
name: workgraph-execute
description: "Execute one leased Intent task mission (foundation, prototype, integration, or productization) as its sole implementation-writing root with Git worktree hygiene, cold-start session pickup, and mission-specific merge/port evidence."
---

# Workgraph Execute (Intent Mission Lane)

Execute **one assigned mission** (`foundation` | `prototype` | `integration` | `productization`) as **sole implementation-writing root** on an authorized Intent task lease. Composes freely with [delivery-authority](../delivery-authority/SKILL.md), [local-verification-run](../local-verification-run/SKILL.md), [pm-self-rotation](../pm-self-rotation/SKILL.md), [workgraph-plan](../workgraph-plan/SKILL.md), and any engineering or tech-stack skills relevant to the slice. Playbooks & handoff tables: [references/mission-playbooks.md](references/mission-playbooks.md).

## 1. Local Lease, Mission Conflict Stop & Specialist Routing

- Scope task inputs to the local task lease, repo rules, assigned `S`/L1 clauses, and pinned input SHAs—do not pull the global Segment Index, sibling task plans, or transcripts outside the active workspace.
- **Mission resolution**: lease `mission` governs; **if an explicit user command conflicts with the lease `mission`, STOP and report both readings before dependent writes** (never blend or switch silently; if neither names a mission, recommend one from [references/mission-playbooks.md](references/mission-playbooks.md) without auto-running).
- **Sole writer + Intent specialists**: author all leased edits/commits yourself—**never spawn writer subagents** or launder external patches. Route `>= 1` unleased file/effect edit → `[NEEDS SPEC-WRITER RULING]`; 2nd same-goal failure → `[NEEDS ROOT-CAUSE DIAGNOSIS]` (`sherlock`); `> 4 KB` static census → `scout`; `> 2–3 min` suites/receipts → `test-runner` ([local-verification-run](../local-verification-run/SKILL.md)); live GUI → `desktop-operator`.

## 2. Worktree Hygiene, Cold-Start Pickup & Pause

- **Worktree != sandbox**: isolate scratch/caches/ports/DBs/UI; **preserve unrelated dirty/untracked files** (no auto-stash, `clean`, or `reset --hard`); push, merge to `main`, deploy, history rewrite, or live migration requires Tier-2 authorization.
- **Cold-start pickup**: reconstruct state from `git log`, `git diff`, receipts, and workspace notes; continue from current `HEAD` **without resetting to `start_sha` or redoing verified slices**, checking inherited prose claims ("basically done") against real commits/receipts.
- **Pause discipline**: never pause on `"keep going"` or `"going to bed, keep going"`. On explicit pause, stop at an atomic step (zero unapproved push/PR), commit **only** task-owned files as `wip:` (noting broken state in 1 line if red), and record disk-vs-in-head state, verified vs unrun checks, and first resume action.

## 3. Mission Rules, TSV Trail & Handoff

- **`foundation`**: contracts + real E2E consumer proof (`0` prototype waivers).
- **`prototype`**: apply **only** named adjustment-table rows (empty = `0` waivers; never waive core invariants, data safety, truthfulness, or mandatory gates); report failed approaches as disproved/incomplete.
- **`integration` (`I`)**: merge pinned prototype SHAs sequentially onto clean `I` base via `git merge --no-ff --no-commit "$SOURCE_SHA"` (never squash, cherry-pick, blanket `ours`/`theirs`, or drop conflicting features to compile—escalate product conflicts). `git merge-base --is-ancestor` proves Git transport only; run per-source smoke + combined checks.
- **`productization` (`P`)**: branch from approved **clean product base** (never `I`); record per-clause `keep | adapt | rewrite | independent` from frozen `I` against `S`, restore all prototype simplifications, and run full `S`/regression gates.
- **TSV trail & handoff**: on multi-slice/unattended runs keep out-of-git append-only single-line `decisions.tsv` (`ts	phase	decision	why	evidence	result` per [local-verification-run](../local-verification-run/SKILL.md): pointer-only `evidence`, strip tabs/newlines, `'`-escape leading `=,+,-,@`, `phase=start` resume row, append superseding rows without editing/deleting history, verify pointers resolve). Label checks `passed|failed|not run|blocked|out of scope` (unrun mandatory native/env gates stay `unverified`/`blocked`, never static review); emit active mission's handoff table and stop without dispatching dependents.
