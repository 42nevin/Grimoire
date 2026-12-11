---
name: maintenance-lanes
description: "Qualify upkeep items and run isolated maintenance lanes with a durable ledger, reviewed green PRs, and an explicit human merge gate."
---

# Maintenance lanes

Coordinator is notes-only; no repo edits, file writes, branch switches, commits or mutating shell/host tools. Lanes own changes. Stricter repo rules win. Do not take over owned items or duplicate open PRs, lanes or sibling workspaces. Use only authorized specialists and explicit binding verification.

## Start and qualify

Read repo rules, Spec/tasks, agents, siblings and open PRs. Recover prior Maintenance ledger via sibling search/read; offer "Same as last run" quoting scope, never silently inherit. Ask 1–4 short ledger questions with options/recommendation (mode, scope, lane capacity/ready-PR target, merge policy). Use question tool if available, otherwise text or parent. Continue already-authorized work while waiting.

In Spec keep **Scope, Capacity, Allowed actions, Verification bar, Merge policy, Release tracking** in the ledger; maintain only it, pipeline table (item | lane/PR | state | next action), and open decisions in place, no appended logs. Chronology, commands and evidence live in lane notes. Default posture: prepare fixes, open reviewed PRs **when authorized**, ask before merge. Ledger persists until revoked; single-item permission never generalizes.

- **Bug:** fresh default branch, recent merges, open PRs, owner and affected version. Classify reproduced/source finding/already fixed/not reproduced/blocked/owned elsewhere/needs decision. Minimal fix plus RED→GREEN regression; setup failure is not a repro.
- **Deps/security:** group alerts by fix path; review bot PRs first, use lockfile refresh/override for transitive deps; assess majors and ask before behavior-changing migration. Close/dismiss no-fix, unreachable or superseded items only as ledger allows.
- **CI/flake:** inspect default/nightly/merge-queue ejections and recurrence. Separate infra from code; prove flake and repair with budgeted repeated evidence. Never weaken tests or raise timeout without demonstrated cause. Pass-on-retry is not clean; report both failing broad and passing targeted runs.
- **Chore:** verify wanted and unowned; keep one reviewable change. Return expanding feature/product decisions to user/PM.

## Isolate, review, merge

1. One durable task per qualified item: link, exact scope/exclusions, acceptance/evidence, allowed actions, handoff and worktree rules. Delegate existing task ID to developer, not a duplicate task. Lane uses own branch from default in external worktree, registers git root and commits through attributed helper with `gitRootId`; if inside checkout, exclude worktree path in `.git/info/exclude` before creation. Coordinate shared cache/ports/DB, no duplicate gates. Remove worktree/unregister root when done; record commands, results and exact head.
2. Lane remains assigned: create separate linked verify and review tasks, not a second agent on lane note. Lane done → test-runner via [local-verification-run](../local-verification-run/SKILL.md); PR opened → pr-reviewer via [change-review](../change-review/SKILL.md). Re-verify and re-review fixes on exact head. Resolve disagreements by evidence; route comments via lane. Wait by wakes/PR or script monitoring/hooks, not polling.
3. Merge-ready means exact reviewed head, required checks green, verification/review passed, threads resolved, branch current or allowed, scope matches and evidence recorded. **Green + approval ≠ permission to merge, enqueue or arm auto-merge.** Require explicit human permission for named PRs, refresh head/checks/threads, pin to reviewed head using repo merge method/queue. Enqueued ≠ merged; ejection → lane repair and re-ask.
4. Comments/close/dismiss only if ledger-authorized. Leave open if missing access or owned elsewhere. When closing, cite checked scope, exact revision, evidence, limits, replacement if any, and how to reopen.

On wake, first applicable: advance waiting lane → fix red checks/review comments → start next qualified item if a lane is free and below ready target → qualify in scope → ask for next scope. At target finish existing work; if empty say so and offer concrete next scope. Consolidate material updates (reproduced, ready, finding, ejection, merged, decision); ask product/contract questions with options while lanes run.
