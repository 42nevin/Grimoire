# Proof Obligations & Counterexamples Reference

## 1. Technique Callers & Schema

- **Branches** → exhaustive partition | **Loops/retries** → invariant + decreasing variant | **Trees/parsers** → structural induction | **State machines** → init + edge preservation (`0` partial mutation on rejected edge) | **Composition** → precondition/postcondition chain | **Concurrency** → atomic step or complete causal predicate + acyclic lock order | **Crash** → `SIGKILL` fault-point invariance + idempotent replay.
- **Schema**: `{ id, source_contract, tier: REQUIRED|ADVISORY, assumptions[], dependencies[], code_ref (file:sym@rev), argument, open_counterexamples[], conclusion, freshness, tested_by[] }`.

## 2. Six Attack Surfaces

1. **Boundaries**: empty, `0`/neg/max, off-by-one, encoding/path limits, duplicate keys, omitted optionals.
2. **Partial failure**: error mid-mutation, masked exit codes, early-return lock/FD leak, vacuous fallback.
3. **Retry/re-entrancy**: duplicate/reordered/post-timeout delivery, non-idempotent side effect, stale epoch/token.
4. **Concurrency/time**: TOCTOU, indirect `settled()` waits, load interleaving, lock-order inversion.
5. **Crash/drift**: non-atomic write under `SIGKILL`, stale lock, clock jump, indirect build/cache input omitted.
6. **Contract drift**: callee strengthens precondition/weakens postcondition; caller assumes unpromised order/uniqueness.

## 3. `Conclusion x Freshness` Transitions

| Event | `Conclusion` | `Freshness` | `open_counterexamples` |
| --- | --- | --- | --- |
| Pre-coding init | `NOT_REVIEWED` | `STALE` | `[]` |
| Complete code proof, `0` counterexamples | `SUPPORTED` | `CURRENT` | `[]` |
| Unverified material assumption | `CONDITIONAL` | `CURRENT` | preserved |
| Valid counterexample found | `DISPROVEN` | `CURRENT` | **append & retain** |
| Code/contract/assumption/dep edit | **unchanged** | **transitive `STALE`** | **unchanged** |
| Verified fix on final diff | `SUPPORTED` | `CURRENT` | close with rev + oracle test |
