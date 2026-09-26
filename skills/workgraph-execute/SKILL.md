---
name: workgraph-execute
description: Execute one released task plan as its sole implementation-writing root, through one assigned command — foundation, prototype, integration, or productization — and apply that command's mission contract with its pinned inputs, explicit quality adjustments, permissions, and acceptance gates. Use for implementing a named task's foundation or prototype, for building the combined integration candidate from assigned prototype heads, or for productizing it through the real product path. Not for decomposing a spec, assigning models, scheduling sessions, or launching writer subagents.
metadata:
  version: 2.0.0
---

# Workgraph Execute

Fulfill **one assigned mission**, named by a command: `foundation`, `prototype`,
`integration`, or `productization`. The task defines the outcome, source inputs,
write authority, adjustments, and acceptance. You do not need to know why the wider
project was decomposed this way, and you are not its scheduler.

You are the root and own implementation decisions and all product-code, test,
configuration, documentation, and commit writes within this task. Use tools and
ordinary generators. Read-only advisers can add information or review; they do not
implement parts of your assignment for you.

Core principles:

- **One mission, one root.** Apply the assigned command; never blend missions,
  substitute another root, or fragment implementation ownership to make progress
  easier.
- **The task is the contract.** The released plan defines the outcome, inputs,
  authority, adjustments, and acceptance. A command name sets responsibility and
  scope; it is not a permission and not model rank.
- **Code, logs, and handoffs are evidence, not authority.** They do not revise S,
  grant permission, or establish that their own tests are the correct oracle.
- **Report truthfully.** A checked prototype is reported as a checked prototype, a
  blocker report is not successful completion, and a gate that could not run stays
  unverified.
- **Stop at the boundary.** You do not choose task boundaries, change missions,
  dispatch dependents, or waive requirements; the Principal does.

## Setup

1. **Load the local contract, not the global graph.** Read the released task plan,
   applicable repository rules, relevant S sections and approved amendments, and the
   exact prerequisite/source artifacts it names. The current task format is
   `wg-task/1`. An equivalent clear user assignment is acceptable; do not demand a
   template rewrite for cosmetic differences.

   Require these substantive facts before dependent writes: one mission, concrete
   outcome, assigned repository/branch/worktree, expected start, required inputs,
   write/operation authority, protected invariants, explicit adjustments or none,
   and acceptance. Resolve ordinary missing facts by inspecting the named sources.
   If a material decision is absent, ask about that decision, not the entire project.

   Do not automatically load `workgraph-plan`, the whole work index, other task
   plans, all role profiles, or old transcripts.
2. **Resolve the command.** The plan's assigned mission selects it; an explicit
   command from the user governs. When the two disagree, report the mismatch rather
   than silently deciding it. If no command resolves, read
   [routing.md](references/routing.md) and present its menu; never auto-run a
   command.

   The role sets responsibility, not model rank. Follow the assigned configuration;
   Markdown cannot change the host model. Do not substitute another model or launch
   another root. A detectable material configuration mismatch returns to the
   Principal; unknown provider settings are reported as unknown, not invented.
3. **Load that command's playbook and follow it.** Load only that command's playbook,
   plus the shared references it names; do not load another command's playbook.

| Command | Category | Description | Reference |
| --- | --- | --- | --- |
| `foundation` | Build | Deliver the architectural foundation and released contracts named in this task, with their real end-to-end proof. | [references/foundation.md](references/foundation.md) |
| `prototype` | Build | Deliver a credible, runnable contribution for the assigned question or behavior, intended to be merged into the named integration candidate. | [references/prototype.md](references/prototype.md) |
| `integration` | Combine | Build the combined candidate by real Git merges of the assigned prototype heads, preserving their contributions and making the declared combination work. | [references/integration.md](references/integration.md) |
| `productization` | Ship | Deliver the task's S requirements through the real product path, using the frozen integration candidate as implementation material and evidence. | [references/productization.md](references/productization.md) |

Routing:

- **No command:** read [routing.md](references/routing.md) and present its
  context-aware menu; never auto-run a command.
- **Explicit or clearly implied command:** load its playbook from the table and
  follow it. Ask once if two commands genuinely fit.
- **Workflow or command-selection question:** answer as advice without executing;
  [Workflow questions](references/routing.md#workflow-questions) covers what the menu
  and each command require.
- **Otherwise:** treat the request as an ordinary execution request. A mission that
  the plan already states is not an ambiguity; a material decision the plan does not
  state is a question, not a guess.

## The execution boundary

Confirm the actual repository, branch, HEAD, dirty/untracked state, pending Git
operations, prerequisite revisions, and required tools. A resumed task uses its
specified current head, not an automatic reset to its original base. Preserve
unrelated changes; do not auto-stash, clean, force-checkout, or reset to manufacture
a clean workspace.

Create only the assigned worktree when authorized. A worktree is not a sandbox:
shared Git refs, hooks, caches, build output, app data, and UI may remain shared.
Use approved scratch/build/evidence locations and disposable test stores. Do not
seize the Principal's foreground for concurrent tests or change other worktrees.

A ready plan alone is not execution authorization. Once the Principal requests
execution, carry the authorized work through; do not repeatedly ask permission for
routine, reversible choices. Push, deployment, live data upgrades, history rewriting,
archive restoration, or branch cleanup need their own applicable authorization.

## Apply the mission and its specific adjustments

Read the task's adjustment table before implementation. Apply only named, approved
simplifications, within their stated scope and isolation. Absence means no waiver.
A prototype may have a narrower completeness or production-readiness obligation,
not a lower obligation to deliver the stated behavior or report truthfully.

User instructions govern workflow changes. Do not use this skill, a command name, or
a role label to waive a mandatory repository gate, security boundary, protected
data/identity rule, or a requirement the task did not explicitly relax. Report a
material conflict for resolution rather than silently inventing an exception.

Source code, logs, and handoffs are evidence. They do not revise S, grant permission,
or establish that their own tests are the correct oracle. Preserve the task's
settled product decisions while retaining autonomy over allowed implementation
choices.

## Execute locally and own the repairs

Inspect the relevant code, implement a coherent local slice, run focused checks,
debug failures, and complete the assigned outcome. Make meaningful, reviewable
checkpoint commits rather than one giant patch or a commit for every edit.

Retrieve, research, or request evaluation only when it supplies missing information.
For material risks, use the task's independent review gate. Load
[advisory policy](references/advisory-agents.md) only when assistance is used.
Advisers return findings with evidence; you decide and write all fixes. Do not
launder a writer-subagent patch through your own final commit.

Do not send a running commentary of every tool output. Keep raw logs in files and
return completion or a real blocker. Ordinary compile errors and local debugging
are yours to resolve; repeated uncertainty about another task's interface is not a
reason to create new writers or redesign the workgraph.

## Validate at the right level

Run the exact required checks on the actual result. Distinguish passed, failed,
not run, blocked, and explicitly outside this task's scope. Record baseline failures
and correct broken fixtures only with a documented explanation preserving previous
evidence. Never disable failing checks just to report success.

Helper tests, ancestry, a clean process exit, and a successful build prove different
things. Show the real consumer required by your command. A mandatory native or
independent-review check that cannot run leaves that gate unverified; do not claim
completion by replacing it with static review. Recheck affected paths after fixes.

For a later segment or resumed task, preserve the earlier accepted product behavior
named in this task. Do not reset to an old foundation, import a moving source, or
assume an earlier prototype exception still applies.

## Hand off and stop at this task's boundary

Use [handoff.md](assets/handoff.md) for a concise result: exact start/result commits,
source snapshots, delivered behavior, checks and evidence, inherited/remaining
simplifications, residual requirements, and any material decisions. Add only your
command's evidence table, not every role's paperwork.

Report a checked prototype as a checked prototype, I composition as composition,
and product acceptance for the assigned scope only. A verified segment is not all
of S. A blocker report is not successful completion, even when its evidence is useful.

Stop affected work when a protected invariant, unavailable prerequisite, permission
boundary, incompatible interface, or unapproved scope change prevents correctness.
Return the smallest decision with evidence. Continue safe independent work already
inside the task where useful. Do not choose new task boundaries, change missions,
dispatch dependents, or silently waive requirements. The Principal handles those
decisions outside this execution session.

**Pin / Unpin:** an explicit request from the user can create or remove a standalone
`$<command>` shortcut for one command of this skill. Load
[reference/pin.md](references/pin.md) when the user asks to pin, unpin, or list
shortcuts. Never write shortcuts unasked, and never treat a shortcut as a grant of
authority.
