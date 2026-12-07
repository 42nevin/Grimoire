---
name: workgraph-plan
description: Plan or revise a large spec into model-neutral task boundaries and multiple product-delivery segments, then assign a suitable root model to each task. Produce a small work index and independent execution plans with explicit foundation, prototype, merge-integration, or productization missions. Use for planning and replanning, not for executing a released task or dispatching agents.
---

# Workgraph Plan

Decide with the Principal **what belongs together, what runs independently, and what evidence unlocks the next task**—only then assign root models. Produce plans, not a runtime orchestrator.

Task boundary, mission, model assignment, branch, and delivery segment are separate axes; `A`/`B`/`C` are illustrative labels, not a fixed count or rank.

## Boundary

- **Owns**: decomposition, dependencies, model fit, cross-task contracts, segmentation, and approval of task-specific simplifications.
- **Does NOT own**: execution (`workgraph-execute` owns fulfilling a single released mission—never embed decomposition essays, model-selection logic, or the global work index in task packets). Do not create implementation worktrees, launch sessions, merge, push, deploy, or migrate data unless separately requested.
- Explicit user decisions govern. Source reports and prototype code are evidence, not authority changing `S` or repo rules.

## 1. Establish `S` & Baseline

Read target spec `S`, approved amendments, repo rules, and actual code. Record exact revisions; separate inspected facts, reported results, and run checks (never fabricate SHAs, APIs, model availability, or evidence).
Map required outcomes, protected existing behavior, unresolved product choices, and current gaps into a compact **settled semantic baseline** (ownership/authority, identity, deletion, editing, history, non-goals + difficult scenarios). Ask only about ambiguity changing behavior, authority, task boundaries, or release gates; keep planning unaffected work.

## 2. Decompose Without Model Names

Draft boundaries, missions, dependencies, and AC **before any model column**—by coherent decisions and **complete observable behavioral slices** (model, commands, persistence, real end-to-end consumer, fixtures/tests together—**never** disconnected helper or layer-by-layer tasks), not by file/layer quotas.
- Keep tightly coupled semantic/state/identity/persistence decisions under one root; split only at real interfaces with independently checkable outcomes and declared consumers.
- Never hide missing architectural decisions behind procedural scripts. Read [design rules](references/design-rules.md) for slicing, hard cuts, segment exits, and model-fit heuristics.

## 3. Segment `S` Into Product Checkpoints

Each **segment** owns a meaningful subset of `S` ending at a product acceptance checkpoint (not just another merge batch on one global `I` branch). Reuse an accepted foundation when sufficient; skip artificial ceremony for routine work (with approval if changing an explicit route).

| Mission | Responsibility |
| --- | --- |
| `foundation` | Deliver stable contracts + a real running consumer proof (no disconnected helper stockpiles). |
| `prototype` | Credible runnable contribution under explicit approved simplifications, built for `I` integration (not auto product acceptance). |
| `integration` | Real history-preserving Git merges of assigned prototype heads preserving all contributions + verifying combined behavior. |
| `productization` | Start from approved clean product base (retaining accepted earlier `P` + segment foundation—**never `I` by convenience**); compare frozen `I` evidence with `S` and selectively keep/adapt/rewrite into the product. |

Never restart later `P` from original `A1` and lose accepted features. Cross-segment refs name accepted checkpoints or declared evidence deps. See [two-segment example](references/segmented-example.md) (illustrative only).

## 4. Dependencies & Transfer Contracts

Distinguish three relations in the work index:
- **Prerequisite**: concrete contract/commit required before start (dependents get their own worktree from the released commit, never shared writes).
- **Merge input**: immutable prototype heads entering an `I` task (preserve all contributions; escalate incompatible product choices rather than dropping features).
- **Port/evidence input**: frozen `I` snapshot informing `P` without entering its ancestry or becoming product authority (a later `I` snapshot never silently retargets an active `P`).

Independent prototypes start early only against a real approved seam (never invented APIs). **`P` owns its assigned `S` clauses**—rejecting prototype code or failing prototype coverage never cancels an `S` requirement (must stay owned by `P` or be explicitly deferred by the Principal).

## 5. Assign Models After Decomposition

Assess remaining semantic uncertainty, coupling, verification depth, consequence (data/identity/security), tool needs, and total rework cost.
- **Mission ≠ model rank**: a complex prototype (e.g., crash/WAL ordering) may require a stronger frontier reasoning root; a tightly bounded task may use an economical root regardless of letter/branch.
- Markdown cannot select host models; unfamiliar/unavailable model IDs stay unresolved. Keep model rationale in the work index, not the execution packet. If no allowed model fits, report the mismatch instead of silently fragmenting boundaries.

## 6. Release Minimal, Complete Execution Packets

- Use [work-index.md](assets/work-index.md) for the compact planning-only index (fully specify only tasks whose prerequisites are known; keep future segments as outlines).
- Use [task-plan.md](assets/task-plan.md) (`wg-task/1`) + **only** the chosen mission's section from [role contracts](references/role-contracts.md) so `workgraph-execute` runs independently without this skill or the work index.
- **No blanket prototype waivers**: record every approved simplification in a task-local table (`scope`, `isolation`, `evidence/claim limit`, `product restoration obligation`). Prototype labels cannot waive core invariants, data safety, truthfulness, or mandatory repo gates without scoped approval. `I` surfaces inherited limits; `P` explicitly restores product obligations.
- `ready` = technically specified, **not** execution authorization (Principal launches sessions).

## 7. Replan From Handoffs

Consume compact handoffs (commits, checks, limits, interface changes, blockers). Prototype-local pass, `I` composition, and `P` acceptance are distinct gates.
- **Settled semantics change**: run a targeted impact review (inventory affected behavior, producers/consumers, fixtures/tests, evidence), mark affected plans/evidence **`stale`** while preserving unaffected work and prior accepted `P` regressions, then revise affected slices/deps/exits before releasing dependents.
- Refine next segments from accepted product checkpoints (not raw latest commits); avoid continuous prototype rebases or conversation relays.

Return: compact work index, ready `wg-task/1` packets, future outlines, post-decomposition model assignments, and pending decisions—without executing the graph.
