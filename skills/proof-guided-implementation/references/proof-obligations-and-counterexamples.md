# Proof Obligations, Counterexamples & Gate Reference

Use this reference alongside `SKILL.md` when structuring material proof obligations, selecting reasoning forms, hunting for counterexamples, or evaluating completion gates.

## 1. Proof Technique Selector

Choose the lightest reasoning form that actually covers the dynamic invariant:

| Invariant Class | Preferred Proof Technique | What Must Be Shown |
| --- | --- | --- |
| **Branching / validation / policy logic** | Exhaustive case analysis | Cases partition the full input domain; every branch satisfies postconditions or explicit failure behavior |
| **Loops, retries, pagination, backoff** | Loop invariant + termination variant | Invariant holds before entry and across iterations; strictly decreasing bounded measure guarantees termination or explicit bounded abort |
| **Trees, ASTs, recursive transforms, parsers** | Structural induction | Base cases hold; inductive step preserves invariants under well-founded sub-structure |
| **State machines & lifecycle transitions** | Reachability & transition invariant | Initial state satisfies invariant; every allowed transition preserves it; forbidden transitions fail closed without partial mutation |
| **Module / API composition** | Caller/callee contract compatibility | Caller satisfies callee preconditions; callee postconditions + side effects preserve caller invariants and global invariants |
| **Concurrency, async, lock protocols** | Interleaving / linearization trace | Shared state transitions are atomic or guarded by complete causal predicates; lock acquisition order is acyclic |
| **Crash recovery, persistence, idempotence** | Fault-point invariance | `SIGKILL`/crash at any write/network boundary leaves recoverable state; re-executing an operation produces the same final state |

## 2. Minimal Material Obligation Schema

Keep records compact—omit any obligation already proved statically by types/compiler:

| Field | Purpose |
| --- | --- |
| `id` | Stable identifier (only when tracked across revisions/dependencies) |
| `source_contract` | Requirement, acceptance criterion, or interface contract link |
| `tier` | `REQUIRED` (gate-blocking) or `ADVISORY` (non-blocking) — assigned *before* coding |
| `assumptions` | Explicit external/upstream assumptions required for the argument to hold |
| `dependencies` | Upstream obligations, contracts, or code paths whose change triggers `STALE` |
| `code_ref` | Exact file/symbol + reviewed revision or diff identity |
| `argument` | Concise logical argument derived from actual code |
| `open_counterexamples` | Unresolved failing triggers (retained across edits until verified closed) |
| `conclusion` | `SUPPORTED` \| `CONDITIONAL` \| `DISPROVEN` \| `UNPROVEN` \| `UNSPECIFIED` \| `NOT_REVIEWED` |
| `freshness` | `CURRENT` \| `STALE` (independent of `conclusion`) |
| `tested_by` | Supporting oracle-backed regression/contract tests (separate evidence, not proof) |

## 3. Adversarial Counterexample Checklist

Actively attempt to falsify each `REQUIRED` obligation across these six attack surfaces:

1. **Boundary & Degenerate Inputs**: empty collections, zero/negative/max integers, off-by-one slices, unicode/encoding/path-length extremes, duplicate keys, missing optional fields.
2. **Failure & Partial-Execution Paths**: error thrown halfway through a multi-step mutation (leaving state half-updated), swallowed exit codes, resource/lock leak on early return, fallback returning a vacuous default.
3. **Retry, Re-entrancy & Duplicate Delivery**: the same request/event delivered twice, out of order, or after timeout; non-idempotent side effects; stale token/epoch accepted after state moved on.
4. **Concurrency & Temporal Interleaving**: check-then-act (TOCTOU) races, waiting on an incomplete side effect instead of the full causal invariant, competing readers/writers under high host load, lock-order inversion.
5. **Crash & External World Drift**: process killed between write and commit (non-atomic JSON/file write), stale lockfile after crash, clock jump (wall-clock instead of monotonic clock), indirect build/cache dependency omitted from invalidation closure.
6. **Silent Contract / Assumption Mismatch**: callee silently strengthens a precondition or weakens a postcondition; caller assumes uniqueness, ordering, or non-emptiness the callee does not guarantee.

## 4. `Conclusion x Freshness` Gate & Transition Matrix

| Event | `Conclusion` Update | `Freshness` Update | Open Counterexamples |
| --- | --- | --- | --- |
| Obligation created before coding | `NOT_REVIEWED` | `STALE` | none |
| Complete code-grounded argument, justified assumptions, no counterexample | `SUPPORTED` | `CURRENT` | must be empty |
| Argument holds only under unverified material assumption | `CONDITIONAL` | `CURRENT` | preserved |
| Valid counterexample discovered | `DISPROVEN` | `CURRENT` | **append & keep open** |
| Upstream code, contract, assumption, or dependency changes | **preserve unchanged** | **mark `STALE` transitively** | **preserve unchanged** |
| Repair lands, counterexample trigger proved impossible / verified fixed, full re-review passes | `SUPPORTED` | `CURRENT` | mark resolved with revision + regression test |

### Completion / Merge Gate Verdict
- **PASS**: All affected `REQUIRED` obligations are `SUPPORTED` + `CURRENT` against the final candidate diff, with `0` open counterexamples and `0` unverified material assumptions.
- **BLOCK**: Any affected `REQUIRED` obligation is `STALE`, `NOT_REVIEWED`, `UNPROVEN`, `UNSPECIFIED`, `CONDITIONAL`, or `DISPROVEN`, or has an open counterexample, or exhausts its repair budget. Record blocked work only as WIP, never as complete.
