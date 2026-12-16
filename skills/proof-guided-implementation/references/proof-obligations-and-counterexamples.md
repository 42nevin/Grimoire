# Proof Obligations & Counterexamples Reference

## 1. Technique Callers & Schema

- **Branches** → exhaustive positive + negative-space partition | **Loops/queues/retries** → invariant + decreasing variant + explicit static upper bound | **Trees/parsers** → structural induction (non-recursive on bounded paths) | **State machines** → init + edge preservation (`0` partial mutation or resource leak on rejected/OOM edge) | **Composition** → paired pre/postcondition chain (e.g., pre-disk-write & post-disk-read) | **Concurrency** → single-sequence ownership or atomic step + complete causal predicate + acyclic lock order | **Crash & storage** → pessimistic VFS fault invariance + idempotent replay.
- **Schema**: `{ id, source_contract, tier: REQUIRED|ADVISORY, assumptions[], dependencies[], code_ref (file:sym@rev), argument, open_counterexamples[], conclusion, freshness, tested_by[] }`.

## 2. Six Attack Surfaces

1. **Boundaries & integer math**: empty, `0`/neg/max, `0`-based `index` vs `1`-based `count` vs `count * unit` `size`, `offset + len` overflow vs `len >= size - offset`, bitmask independent condition effects (`testcase`), encoding/path limits, duplicate keys.
2. **Partial failure, OOM & compound faults**: non-fatal error handler bugs, $N$-th allocation OOM or I/O error mid-mutation (both one-shot and persistent), **stacked fault during rollback/crash recovery**, early-return lock/FD/memory leak, vacuous fallback.
3. **Retry/re-entrancy**: duplicate/reordered/post-timeout delivery, non-idempotent side effect, nested modal/UI message-pump task reentry, self-destroying callback, stale epoch/token.
4. **Concurrency/lifetime**: shared-memory concurrent-writer TOCTOU, self-owned IPC receiver outliving host session via message backlog, reverse member destruction order, indirect `settled()` waits, lock-order inversion.
5. **Crash, storage & drift**: pessimistic storage model (non-atomic sector writes, OS write reordering before `fsync`, file extension exposing garbage before content write, hot-journal rename/symlink mismatch, silent bitrot/misdirected I/O, gray tail-latency stall), stale lock, clock jump, indirect build/cache input omitted.
6. **Contract drift**: callee strengthens precondition/weakens postcondition; caller relies on library default options or assumes unpromised order/uniqueness.

## 3. `Conclusion x Freshness` Transitions

| Event | `Conclusion` | `Freshness` | `open_counterexamples` |
| --- | --- | --- | --- |
| Pre-coding init | `NOT_REVIEWED` | `STALE` | `[]` |
| Complete code proof, `0` counterexamples | `SUPPORTED` | `CURRENT` | `[]` |
| Unverified material assumption | `CONDITIONAL` | `CURRENT` | preserved |
| Valid counterexample found | `DISPROVEN` | `CURRENT` | **append & retain** |
| Code/contract/assumption/dep edit | **unchanged** | **transitive `STALE`** | **unchanged** |
| Verified fix on final diff | `SUPPORTED` | `CURRENT` | close with rev + oracle test |
