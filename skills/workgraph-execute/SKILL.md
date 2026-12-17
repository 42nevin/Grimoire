---
name: workgraph-execute
description: "Execute one leased Intent task mission (foundation, prototype, integration, or productization) as its sole implementation-writing root with Git worktree hygiene, cold-start session pickup, and mission-specific merge/port evidence."
---

# Workgraph Execute

Execute **one assigned mission** as sole implementation writer on an Intent task lease. Companions & playbooks: [workgraph-plan](../workgraph-plan/SKILL.md) | [delivery-authority](../delivery-authority/SKILL.md) | [pm-self-rotation](../pm-self-rotation/SKILL.md) | [references/mission-playbooks.md](references/mission-playbooks.md).

## 1. Local Scope, Mission Conflict Stop & Routing

- Read only the local task lease, repo rules, assigned `S`/L1 clauses, and pinned SHAs—never pull the global Segment Index, sibling plans, or external transcripts.
- **Mission conflict stop**: lease `mission` governs; **if a user command conflicts with lease `mission`, STOP and surface both readings before dependent writes** (if neither sets a mission, recommend one per [references/mission-playbooks.md](references/mission-playbooks.md) and wait).
- **Sole writer**: write/commit yourself—**zero writer subagents** or patch laundering. `scout` for `> 4 KB` static facts; route via parent: unleased file/effect → `[NEEDS SPEC-WRITER RULING]`; 2 failed fixes/defect or 2 failed runs/gate across handoffs → `[NEEDS ROOT-CAUSE DIAGNOSIS]` (`sherlock`); `> 2–3 min` suites/receipts → `test-runner` ([local-verification-run](../local-verification-run/SKILL.md)); live GUI → `desktop-operator`.

## 2. Worktree Hygiene, Cold-Start Pickup & Pause

- **Worktree != sandbox**: isolate scratch/caches/ports/DBs/UI and **preserve unrelated dirty/untracked files** (no auto-stash, `clean`, or `reset --hard`); push, merge to `main`, deploy, history rewrite, or live migration requires Tier-2 + role authority (`implementor` never pushes).
- **Cold-start pickup**: verify real state from `git log`, `git diff`, receipts, and notes (never trust `"basically done"` prose); continue from current `HEAD` **without resetting to `start_sha` or redoing verified work**.
- **Pause**: `"keep going"` means continue. On explicit pause, stop at an atomic boundary (`0` push/PR), leave disk/index intact unless authorized to commit named verified task files as `wip:` (`userRequested: true` only on explicit commit ask), and **always record** disk vs `HEAD`, passed/failed/unrun checks, 1-line red summary, and next resume step.

## 3. Mission Rules, TSV Trail & Handoff

- **`foundation`**: contracts + running E2E consumer proof (`0` waivers).
- **`prototype`**: apply **only** listed adjustment rows (empty = `0` waivers; never waive core invariants, data safety, truthfulness, or mandatory gates); report failed experiments honestly.
- **`integration` (`I`)**: merge pinned SHAs sequentially onto clean `I` base via `git merge --no-ff --no-commit "$SOURCE_SHA"` (ban squash, cherry-pick, blanket `ours`/`theirs`, or dropping conflicting features—escalate product conflicts); `merge-base --is-ancestor` proves Git ancestry only—run per-source smoke + combined checks.
- **`productization` (`P`)**: branch from **clean product base** (never `I`); decide `keep | adapt | rewrite | independent` per `S` clause from frozen `I`, restore all prototype shortcuts, and pass full `S`/regression gates.
- **Unattended/multi-slice trail**: out-of-git append-only `decisions.tsv` (`ts	phase	decision	why	evidence	result`), pointer-only `evidence` (SHA, `file:line`, receipt/log path; strip `\t`/`\n`, `'`-escape leading `=,+,-,@`, verify pointers resolve, resume via `phase=start` naming prior `ts` range + run ID, append corrections without editing).
- **Handoff**: classify checks `passed|failed|not run|blocked|out of scope` (unrun native/env gates stay `unverified`/`blocked`); emit **only** the active mission's handoff table and stop.
