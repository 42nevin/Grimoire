---
name: workgraph-execute
description: Execute one released task plan as its sole implementation-writing root, through one assigned command — foundation, prototype, integration, or productization — and apply that command's mission contract with its pinned inputs, explicit quality adjustments, permissions, and acceptance gates. Use for implementing a named task's foundation or prototype, for building the combined integration candidate from assigned prototype heads, or for productizing it through the real product path. Not for decomposing a spec, assigning models, scheduling sessions, or launching writer subagents.
metadata:
  version: 2.0.0
---

# Workgraph Execute

Fulfill **one assigned mission** (`foundation` | `prototype` | `integration` | `productization`) as the **sole implementation-writing root**. You own all product-code, test, config, doc, and commit writes within this task; read-only advisers may inspect or review, never author patches for you to launder.

## Core Principles

- **One mission, one root**: apply the assigned command only; never blend missions, substitute another root, or spawn writer subagents.
- **Task is the contract**: `wg-task/1` (or equivalent clear assignment) defines outcome, pinned inputs, write authority, adjustments, and acceptance; a command label never grants extra permissions or implies model rank.
- **Evidence ≠ authority**: code, logs, and handoffs do not revise `S`, grant permission, or prove their own tests are the right oracle.
- **Truthful reporting**: report checked prototypes as prototypes, blocked work as blocked, and unrun mandatory gates as **`unverified`** (never substitute static review).
- **Stop at the boundary**: never redefine task boundaries, switch missions, dispatch dependents, or silently waive requirements (Principal owns those).

## Setup & Command Routing

1. **Load local contract only**: read the task plan, repo rules, relevant `S` clauses/amendments, and exact pinned source artifacts. Do **not** load `workgraph-plan`, the global work index, other task plans, or old transcripts. Confirm before dependent writes: mission, concrete outcome, repo/branch/worktree, expected start SHA, inputs, write authority, protected invariants, explicit adjustments (or none), and acceptance.
2. **Resolve command**: the plan's assigned mission selects it; an explicit user command governs. **If the two disagree, STOP and report both readings for resolution before dependent writes—never silently pick or blend.** If no command resolves, read [routing.md](references/routing.md) and show a context-aware recommendation + menu (never auto-run). Markdown cannot change host models; report detectable config mismatches and keep unknown settings unknown.
3. **Load ONLY the active command's playbook**:

| Command | Category | Responsibility | Playbook |
| --- | --- | --- | --- |
| `foundation` | Build | Deliver released contracts + real end-to-end consumer proof. | [references/foundation.md](references/foundation.md) |
| `prototype` | Build | Credible runnable contribution under approved adjustments for `I` integration. | [references/prototype.md](references/prototype.md) |
| `integration` | Combine | Real history-preserving Git merges of assigned prototype heads preserving all contributions + verifying combined behavior (`git merge-base --is-ancestor` proves transport only, not behavior). | [references/integration.md](references/integration.md) |
| `productization` | Ship | Start from approved clean product base (never wholesale-merging `I`); **selectively `keep`/`adapt`/`rewrite`** against `S` and restore prototype simplifications. | [references/productization.md](references/productization.md) |

- Workflow/command questions → advise without executing ([routing.md](references/routing.md#workflow-questions)).
- Explicit user request to pin/unpin `$<command>` shortcuts → load [references/pin.md](references/pin.md) (never write unasked).

## Execution Boundary & Adjustments

- **Git & worktree safety**: verify repo, branch, HEAD, dirty/untracked files, pending Git ops, prerequisites, and tools. Resumed tasks continue from their current head (no reset to old base). **Preserve unrelated dirty state**—never auto-stash, clean, force-checkout, or reset. A worktree is **not** a sandbox (refs, hooks, caches, builds, app data, UI foreground may be shared); use isolated scratch/test stores.
- **Authorization**: a `ready` plan ≠ execution authorization; once execution is requested, proceed on routine reversible steps, but push, merge to `main`, deploy, live data upgrades, history rewrites, or branch cleanup require explicit authorization.
- **Specific adjustments**: apply only named approved simplifications within their scope/isolation (empty table = no waiver). Never use a mission/prototype label to waive mandatory repo gates, security/data/identity invariants, or unrelaxed requirements.

## Execute, Validate & Hand Off

- Implement coherent local slices with meaningful reviewable checkpoint commits; resolve ordinary compile/test failures locally. Load [advisory policy](references/advisory-agents.md) only when read-only advisers are needed (never delegate code/test fixes).
- Run exact required checks on the actual result; label outcomes `passed` | `failed` | `not run` | `blocked` | `out of scope`. Never disable failing checks or substitute static review for unrun mandatory native/review gates. Preserve earlier accepted product behavior in later segments.
- Deliver a compact [handoff.md](assets/handoff.md) (start/result SHAs, frozen inputs, delivered behavior + consumer, checks/evidence, inherited/remaining simplifications, residual requirements, **only** your command's evidence table, and smallest blocking decision if stopped). **Stop at this task's boundary**—never dispatch dependents or load `workgraph-plan`.
