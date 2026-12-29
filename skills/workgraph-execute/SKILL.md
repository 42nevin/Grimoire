---
name: workgraph-execute
description: "Execute one assigned Intent task mission (foundation, prototype, integration, or productization) as its sole implementation-writing root with Git worktree hygiene, cold-start session pickup, and mission-specific merge/port evidence."
---

# Workgraph Execute

Execute **one assigned mission** as sole implementation-writing root on an authorized Intent task. See [workgraph-plan](../workgraph-plan/SKILL.md) for planning, [delivery-authority](../delivery-authority/SKILL.md) for hard stops and diff minimalism, and [pm-self-rotation](../pm-self-rotation/SKILL.md) for PM handoff. Playbooks & handoff tables: [references/mission-playbooks.md](references/mission-playbooks.md).

## 1. Local Scope, Mission Conflict Stop & Specialist Routing

- Scope task inputs to the local task block, repo rules, assigned User Goals / `S` clauses, and pinned input SHAs—do not pull the global Segment Index, sibling task plans, or transcripts outside the active workspace.
- **Mission resolution**: task `mission` governs; **if an explicit user command conflicts with the task `mission`, STOP and report both readings before dependent writes** (never blend or switch silently; if neither names a mission, recommend one from [references/mission-playbooks.md](references/mission-playbooks.md) without auto-running).
- **Sole writer**: make minimal clean edits/commits yourself—**never spawn writer subagents** or launder external patches. Explicitly disclose any files/deps touched beyond expected scope in your handoff; pause via parent only on active-peer module collision, shared-contract/User-Goal conflict, or a Spec design-hypothesis contradiction (proposing a simpler alternative). Use `scout` for `> 4 KB` static census. Route via parent: two failed fixes per defect or two failures per acceptance gate across handoffs → `[NEEDS ROOT-CAUSE DIAGNOSIS]` (`sherlock`); `> 2–3 min` suites/receipts → `test-runner` ([local-verification-run](../local-verification-run/SKILL.md)); live GUI → `desktop-operator`.

## 2. Worktree Hygiene, Cold-Start Pickup & Pause

- **Worktree != sandbox**: isolate scratch/caches/ports/DBs/UI; **preserve unrelated dirty/untracked files** (no auto-stash, `clean`, or `reset --hard`); push, merge to `main`, deploy, history rewrite, or live migration requires Principal authorization and role authority (`implementor` never pushes).
- **Cold-start pickup**: reconstruct state from `git log`, `git diff`, receipts, and workspace notes; continue from current `HEAD` **without resetting to `start_sha` or redoing verified slices**, checking inherited prose claims ("basically done") against real commits/receipts.
- **Pause**: “keep going” (even at bedtime) means continue. On explicit pause, stop at an atomic boundary; no push or PR. Leave disk and index intact unless separately authorized to commit. Then checkpoint only named, verified task changes locally as `wip:` (`userRequested: true` only on explicit commit request). **In either case record** disk vs `HEAD`, passed/failed/unrun checks, one-line breakage if red and first resume action.

## 3. Mission Rules, TSV Trail & Handoff

- **`foundation`**: contracts + real E2E consumer proof (`0` prototype waivers).
- **`prototype`**: apply **only** named adjustment-table rows (empty = `0` waivers; never waive core invariants, data safety, truthfulness, or mandatory gates); stop on conflicts until the parent supplies an approved amendment. Report failed approaches as disproved/incomplete.
- **`integration` (`I`)**: merge pinned prototype SHAs sequentially onto clean `I` base via `git merge --no-ff --no-commit "$SOURCE_SHA"` (never squash, cherry-pick, blanket `ours`/`theirs`, or drop conflicting features to compile—escalate product conflicts). `git merge-base --is-ancestor` proves Git transport only; run per-source smoke + combined checks.
- **`productization` (`P`)**: branch from approved **clean product base** (never `I`); record per-clause `keep | adapt | rewrite | independent` from frozen `I` against `S`, restore all prototype simplifications, and run full `S`/regression gates.
- **Multi-slice/unattended**: out-of-git append-only `decisions.tsv`, single-line `ts	phase	decision	why	evidence	result`. Pointer-only `evidence` (SHA, `file:line`, receipt/log path); strip tabs/newlines from cells, `'`-escape leading `=,+,-,@`. Resume with a `phase=start` row naming prior `ts` range + run ID. Append corrections as separate rows; never edit/delete. Verify pointers resolve.
- **Handoff**: label checks `passed|failed|not run|blocked|out of scope` (unrun mandatory native/env gates stay `unverified`/`blocked`, never static review); emit only the active mission’s handoff table and stop without dispatching dependents.
