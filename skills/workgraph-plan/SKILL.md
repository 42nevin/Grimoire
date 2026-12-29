---
name: workgraph-plan
description: "Decompose multi-segment Specs and parallel exploration-to-productization DAGs into model-neutral behavioral slices, mission contracts (foundation, prototype, integration, productization), and coarse parallel Intent task slices before specialist/binding assignment."
---

# Workgraph Plan

Plan multi-segment milestones (`C0 -> C1 -> ... -> S`) combining parallel exploration prototypes, merge integration (`I`), and clean-base productization (`P`). Composes freely with [spec-workflow](../spec-workflow/SKILL.md) (Spec), [delivery-authority](../delivery-authority/SKILL.md) (hard stops & diff minimalism), and domain/engineering skills. Emits a planning-only Segment Index note + self-contained `@@@task` mission blocks (coarse module partitioning for concurrent workers)—never mutates Git, creates worktrees, or dispatches waves (`ready` != dispatch authorization; PM dispatches verified specialists). Templates: [references/segment-dag-and-task-templates.md](references/segment-dag-and-task-templates.md).

## 1. Model-Neutral Vertical Slicing First

- Pin Spec `S` (User Goals/AC + amendments), repo rules, and `HEAD`; separate verified code/receipts from open product questions (ask only when ambiguity shifts user goals, authority, boundaries, or gates).
- Define slice boundaries, missions, DAG edges, and AC **before** specialist/model bindings (`mission != model tier`).
- Slice by **complete vertical behaviors** (model + commands + persistence + real E2E consumer + fixtures/tests together—never `model -> wiring -> postponed tests` layers or consumer-less helpers). Keep coupled state/identity/persistence invariants under one writer slice and retire superseded paths in hard cuts.

## 2. Four Missions, Three Edges & Continuity

| Mission | Contract & Ancestry Rule |
| --- | --- |
| `foundation` | Stable contracts/seam + `>= 1` real running E2E consumer proof (`0` prototype waivers). |
| `prototype` | Runnable contribution for `I` under an explicit task-local adjustment table. |
| `integration` (`I`) | `git merge --no-ff` of pinned prototype SHAs preserving every contribution + combined behavioral checks. |
| `productization` (`P`) | Branch from **approved clean product base** (prior accepted `P` checkpoint + current foundation—**never branch from `I` or reset to `C0`/`A1`**); use frozen `I` as port/evidence input, decide `keep\|adapt\|rewrite\|independent` per `S` clause, and restore all prototype simplifications. |

- **Three DAG edges**: **Prerequisite** (commit/contract before branching) | **Merge input** (immutable prototype SHAs → `I`) | **Port/evidence input** (frozen `I` → `P`, outside `P`'s Git ancestry; later `I` snapshots feed later slices, never overwrite active `P`).
- **Requirement continuity**: rejecting messy prototype code or failed prototype coverage **never** drops its User Goal / `S` clause (`P` owns it unless Principal defers it).

## 3. Bindings, Scoped Adjustments, Replanning & Topologies

1. **Post-decomposition bindings**: match specialist/model (`implementor`/`developer` + declared `modelOptions`/effort) to semantic uncertainty, coupling, verification depth, data/security risk, toolchain access, and rework cost (e.g., WAL/crash `prototype` → frontier high-reasoning binding; bounded adapter → fast binding). Mark unverified host bindings unknown; keep binding rationale + global DAG in the Segment Index, **never** inside executor `@@@task` blocks.
2. **No blanket prototype waivers**: list every relaxation in a task-local adjustment table (`requirement | simplification | isolation | claim limit | P restoration owner`; empty = `0` waivers). Rows cannot waive core invariants, data safety, truthfulness, or mandatory repo gates. Obtain explicit scoped approval and amend the task before dispatching a change to its requirements.
3. **Self-contained `@@@task` blocks & amendments**: each `@@@task` contains everything needed to run via [workgraph-execute](../workgraph-execute/SKILL.md) without embedding the global Segment Index. When an amendment alters **settled semantics**, inventory affected behavior, producers/consumers, and fixtures/tests, mark invalidated tasks/receipts **`stale`** while preserving unaffected work and accepted `P` checkpoints, and update affected task blocks before releasing dependents.
4. **Parallel topology**: [tourney](../tourney/SKILL.md) = blind architectural competition (scratch prototypes never merged); **`prototype -> I -> P`** = competing same-brief implementations grafted onto clean product base; **disjoint parallel slices** ([delivery-authority](../delivery-authority/SKILL.md)) = non-overlapping module/audit shards drained into one wave/report.
