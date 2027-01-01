# Tier-2 Formal Models, Statecharts & Drift Maintenance

## 1. Tool Fit & 1-to-1 Code Mapping

| Problem Shape | Tool | Required 1-to-1 Mapping Artifact |
| --- | --- | --- |
| Async message reorder, leases, consensus, WAL/crash recovery | **TLA+ / TLC** (or **Alloy**) | Spec vars & `Next` actions ↔ `file:symbol` state fields & atomic step boundaries |
| Algebraic data invariants, pure transforms, security lattices | **Lean 4** | Theorems + inductive types ↔ production sum types & constructors |
| Bit-precise bounded `unsafe` Rust / C memory & math | **Kani** | `#[kani::proof]` harnesses calling real production functions on symbolic inputs |

Abstract pure payload bytes, **never** real concurrency/fault seams (volatile RAM loss on restart, dup/dropped/reordered messages, split-brain timers, unsynced disk writes). Coarsening non-atomic steps into one action creates false formal greens.

## 2. Non-Vacuity, Statecharts & Shortest Counterexamples

1. **3 mandatory non-vacuity checks**: *(a)* every `Next` action fires `> 0` times; *(b)* negated happy-path goal (`~CanCompleteCleanly`) yields a witness trace (then remove negation); *(c)* seeding 1 guard/fence mutation fails red.
2. **From witness to replay**: preserve `(Step, Actor, Action, State Delta, file:symbol)` and reproduce the fault deterministically (`verification-craft/references/unit.md` / `verification-craft/references/harness.md`). When a shortest trace is needed on a finite unweighted graph, use BFS. When a statechart is requested, render the quotient reachable graph in Mermaid `stateDiagram-v2` (quote labels containing `()`/`:`); include recovery edges and deadlocks or breaches.

## 3. Drift Maintenance on Code Evolution

Diff changed symbols against the 1-to-1 mapping table first:
- **Implementation regression** (split atomic step, reordered `fsync`, weakened guard without contract change) → keep spec invariant, extract counterexample trace, fix code.
- **Approved contract evolution (model drift)** → update mapping table + model, re-run all 3 non-vacuity checks, and refresh any maintained statecharts.
- **Solver unavailable locally** → update spec + mapping table, mark machine verification **`unexecuted`**, and never claim solver pass.

When a new path supersedes an older implementation, port affected predicates and negative-control targets with the behavior change rather than deferring to final qualification or citing stale-target passes.
