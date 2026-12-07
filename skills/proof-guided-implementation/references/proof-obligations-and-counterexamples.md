# Proof Obligations & Counterexamples Reference

## 1. Technique Callers (Lightest Valid Form)

- **Branch/policy** -> Exhaustive domain partition (postcondition or explicit fail per branch).
- **Loops/retries** -> Loop invariant + decreasing bounded variant (or bounded abort).
- **Trees/ASTs/parsers** -> Structural induction.
- **State machines** -> Init + edge preservation; forbidden edges fail closed with 0 partial mutation.
- **API composition** -> Caller meets preconditions; callee postconditions + side effects preserve global invariants.
- **Concurrency/locks** -> Atomic transitions or complete causal waits; acyclic lock order.
- **Persistence/crash** -> `SIGKILL`-safe fault-point invariance at every write/network boundary + idempotent replay.

## 2. Minimal Obligation Schema (Omit Statically Proved Facts)

`{ id, source_contract, tier: REQUIRED|ADVISORY, assumptions[], dependencies[], code_ref (file:sym@rev), argument, open_counterexamples[], conclusion, freshness, tested_by[] }`

## 3. Six Counterexample Attack Surfaces

1. **Boundaries**: empty, 0/neg/max, off-by-one, encoding/path-length extremes, duplicate keys, missing optional fields.
2. **Partial failure**: error mid-multi-step mutation, masked exit codes, resource/lock leak on early return, vacuous fallback.
3. **Retry/re-entrancy**: duplicate/out-of-order/post-timeout delivery, non-idempotent side effect, stale token/epoch accepted.
4. **Concurrency/time**: TOCTOU, waiting on indirect side-effect (`settled()`) instead of full causal predicate, high-load interleaving, lock inversion.
5. **Crash/external drift**: `SIGKILL` mid-write (non-atomic JSON/file), stale lock, wall-clock jump, indirect build/cache dep omitted from invalidation closure.
6. **Contract drift**: callee secretly strengthens precondition or weakens postcondition; caller assumes ordering/uniqueness/non-emptiness not promised.

## 4. `Conclusion x Freshness` Transitions & Gate

| Event | `Conclusion` | `Freshness` | `open_counterexamples` |
| --- | --- | --- | --- |
| Created pre-coding | `NOT_REVIEWED` | `STALE` | `[]` |
| Complete code argument, justified assumptions, 0 counterexamples | `SUPPORTED` | `CURRENT` | must be `[]` |
| Unverified material assumption | `CONDITIONAL` | `CURRENT` | preserved |
| Valid counterexample found | `DISPROVEN` | `CURRENT` | **append & keep open** |
| Code, contract, assumption, or upstream dep changed | **unchanged** | **mark `STALE` transitively** | **unchanged** |
| Repair verified on final diff; trigger proved impossible/fixed | `SUPPORTED` | `CURRENT` | close with rev + regression test |

**Gate**: PASS iff all affected `REQUIRED` obligations are `SUPPORTED + CURRENT` on final diff with `0` open counterexamples and `0` unverified material assumptions; else BLOCK (WIP only).
