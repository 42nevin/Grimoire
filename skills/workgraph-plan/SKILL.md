---
name: workgraph-plan
description: "Decompose multi-segment Specs and parallel exploration-to-productization DAGs into model-neutral behavioral slices, mission contracts (foundation, prototype, integration, productization), and disjoint Intent task leases before specialist/binding assignment."
---

# Workgraph Plan

Plan multi-segment milestones (`C0 -> C1 -> ... -> S`) combining parallel exploration prototypes, merge integration (`I`), and clean-base productization (`P`). Composes freely with [spec-workflow](../spec-workflow/SKILL.md) (Lead Spec), [delivery-authority](../delivery-authority/SKILL.md) (envelopes & leases), and domain/engineering skills. Emits a planning-only Segment Index note + disjoint `@@@task` mission blocks—never mutates Git, creates worktrees, or dispatches waves (`ready` != dispatch authorization; PM dispatches verified specialists). Templates: [references/segment-dag-and-task-templates.md](references/segment-dag-and-task-templates.md).

## 1. Model-Neutral Vertical Slicing First

- Pin Spec `S` (L1/AC + amendments), repo rules, and `HEAD`; separate verified code/receipts from open product questions (ask only when ambiguity shifts behavior, authority, boundaries, or gates).
- Define slice boundaries, missions, DAG edges, and AC **before** specialist/model bindings (`mission != model tier`).
- Slice by **complete vertical behaviors** (model + commands + persistence + real E2E consumer + fixtures/tests together—never `model -> wiring -> postponed tests` layers or consumer-less helpers). Keep coupled state/identity/persistence invariants under one writer lease and retire obsolete paths in hard cuts.

## 2. Four Missions, Three Edges & Continuity

| Mission | Contract & Ancestry Rule |
| --- | --- |
| `foundation` | Stable contracts/seam + `>= 1` real running E2E consumer proof (`0` prototype waivers). |
| `prototype` | Runnable contribution for `I` under an explicit task-local adjustment table. |
| `integration` (`I`) | `git merge --no-ff` of pinned prototype SHAs preserving every contribution + combined behavioral checks. |
| `productization` (`P`) | Branch from **approved clean product base** (prior accepted `P` checkpoint + current foundation—**never branch from `I` or reset to `C0`/`A1`**); use frozen `I` as port/evidence input, decide `keep\|adapt\|rewrite\|independent` per `S` clause, and restore all prototype simplifications. |

- **Three DAG edges**: **Prerequisite** (commit/contract before branching) | **Merge input** (immutable prototype SHAs → `I`) | **Port/evidence input** (frozen `I` → `P`, outside `P`'s Git ancestry; later `I` snapshots feed later slices, never overwrite active `P`).
- **Requirement continuity**: rejecting messy prototype code or failed prototype coverage **never** drops its `S`/L1 clause (`P` owns it unless Principal defers via Tier-2).

## 3. Bindings, Scoped Adjustments & Replanning

1. **Post-decomposition bindings**: match specialist/model (`implementor`/`developer` + declared `modelOptions`/effort) to semantic uncertainty, coupling, verification depth, data/security risk, toolchain access, and rework cost (e.g., WAL/crash `prototype` → frontier high-reasoning binding; bounded adapter → fast binding). Mark unverified host bindings unknown; keep binding rationale + global DAG in the Segment Index, **never** inside executor `@@@task` blocks.
2. **No blanket prototype waivers**: list every relaxation in a task-local adjustment table (`requirement | simplification | isolation | claim limit | P restoration owner`; empty = `0` waivers). Never waive core invariants, data safety, truthfulness, or mandatory repo gates without scoped approval.
3. **Self-contained `@@@task` leases & amendments**: each `@@@task` contains everything needed to run via [workgraph-execute](../workgraph-execute/SKILL.md) without embedding the global Segment Index. When an amendment alters **settled semantics**, inventory affected behavior, producers/consumers, and fixtures/tests, mark invalidated tasks/receipts **`stale`** while preserving unaffected work and accepted `P` checkpoints, and update affected leases before releasing dependents.
4. **Parallel topology choice**: use [tourney](../tourney/SKILL.md) for blind architectural design competitions (scratch prototypes never merged); use **`prototype -> integration (I) -> productization (P)`** here when running competing implementations on the same brief and grafting proven ideas onto a clean product base; and use **disjoint parallel task leases** ([delivery-authority](../delivery-authority/SKILL.md)) when fanning out non-overlapping file slices or read-only audit shards into one consolidated wave/report.
