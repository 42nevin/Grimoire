---
name: workgraph-plan
description: "Decompose multi-segment Specs and parallel exploration-to-productization DAGs into model-neutral behavioral slices, mission contracts (foundation, prototype, integration, productization), and disjoint Intent task leases before specialist/binding assignment."
---

# Workgraph Plan

Plan multi-segment milestones (`C0 -> C1 -> ... -> S`) across exploration prototypes, merge integration (`I`), and clean-base productization (`P`). Composes with [spec-workflow](../spec-workflow/SKILL.md), [delivery-authority](../delivery-authority/SKILL.md), and stack/engineering skills. Emits a planning-only Segment Index note + disjoint `@@@task` leases—zero Git/worktree mutation or wave dispatch (`ready` != dispatch; PM dispatches verified specialists). Templates: [references/segment-dag-and-task-templates.md](references/segment-dag-and-task-templates.md).

## 1. Model-Neutral Vertical Slicing First

- Pin Spec `S` (L1/AC + amendments), repo rules, and `HEAD`; separate verified code/receipts from behavior-changing product questions.
- Fix slice boundaries, missions, DAG edges, and AC **before** specialist/model bindings (`mission != model tier`).
- Slice by **complete vertical behaviors** (model + commands + persistence + real E2E consumer + fixtures/tests together—never `model -> wiring -> later tests` or consumer-less helpers). Keep coupled state/persistence under one writer lease and retire obsolete paths in hard cuts.

## 2. Four Missions, Three Edges & Continuity

| Mission | Contract & Ancestry |
| --- | --- |
| `foundation` | Stable seam/contracts + `>= 1` running E2E consumer proof (`0` prototype waivers). |
| `prototype` | Runnable contribution for `I` under an explicit task-local adjustment table. |
| `integration` (`I`) | `git merge --no-ff` of pinned prototype SHAs preserving all contributions + combined checks. |
| `productization` (`P`) | Branch from **clean product base** (accepted prior `P` + current foundation—**never from `I` or reset to `C0`/`A1`**); use frozen `I` as port/evidence input (`keep\|adapt\|rewrite\|independent` per `S` clause) and restore all prototype shortcuts. |

- **Edges**: **Prerequisite** (ancestry commit/contract) | **Merge input** (pinned prototype SHAs → `I`) | **Port/evidence input** (frozen `I` → `P`, outside `P`'s Git ancestry; later `I`s feed later slices without overwriting active `P`).
- **Continuity**: rejecting messy prototype/`I` code **never** drops its `S`/L1 clause (`P` owns it unless deferred via Tier-2).

## 3. Bindings, Adjustments, Amendments & Topologies

1. **Bindings**: assign `implementor`/`developer` + `modelOptions`/effort after slicing by uncertainty, coupling, verification depth, risk, toolchain, and rework cost (mark unverified bindings unknown; keep rationale + global DAG in Segment Index only, **never** inside `@@@task` blocks).
2. **Scoped adjustments**: itemize every prototype relaxation (`requirement | simplification | isolation | claim limit | P restoration owner`; empty = `0` waivers); never waive core invariants, data safety, truthfulness, or mandatory gates without approval.
3. **Self-contained `@@@task`s & amendments**: each `@@@task` runs standalone under [workgraph-execute](../workgraph-execute/SKILL.md). On settled-semantics amendments, inventory affected producers/consumers/fixtures, mark invalidated tasks/receipts **`stale`** while keeping unaffected work + accepted `P` checkpoints, and refresh leases before releasing dependents.
4. **Parallel topology**: [tourney](../tourney/SKILL.md) = blind architectural competition (scratch prototypes never merged); **`prototype -> I -> P`** = competing same-brief implementations grafted onto clean product base; **disjoint parallel leases** ([delivery-authority](../delivery-authority/SKILL.md)) = non-overlapping file/audit shards drained into one wave/report.
