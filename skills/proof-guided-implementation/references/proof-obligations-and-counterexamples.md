# Proof Obligations & Counterexamples Reference

## 1. Technique Callers & Schema

- **Branches** → positive + negative-space partition | **Loops/queues/retries** → invariant + decreasing variant + static upper bound | **Trees/parsers** → non-recursive bounded structural induction | **State machines** → init + atomic edge preservation (`0` partial-mutation/OOM leak) | **Composition** → paired pre-write & post-read checks | **Concurrency** → single-sequence/atomic step + causal predicate + lock DAG | **Crash/storage** → pessimistic VFS + idempotent replay.
- **Schema**: `{ id, source_contract, tier: REQUIRED|ADVISORY, assumptions[], dependencies[], code_ref (file:sym@rev), argument, open_counterexamples[], conclusion, freshness, tested_by[] }`.

## 2. Six Attack Surfaces

1. **Boundaries & math**: empty/`0`/neg/max, self-aliasing (`from == to`), `index` (`0`-based) vs `count` (`1`-based) vs `size` (`count * unit`), `off + len` wrap vs `len >= sz - off`, bitmask `testcase` edges, duplicate keys.
2. **Partial failure, OOM & compound faults**: mid-sequence crash/error leaving partial debit/credit without idempotency record, 2-pass $N$-th OOM/I/O fault, **stacked fault during rollback/recovery**, early-return handle/lock leak.
3. **Retry/re-entrancy & cancellation**: concurrent duplicate `req_id` check-then-act TOCTOU, parameter-hash false dedup vs caller `client_token` ACID commit, same-token/changed-params mismatch, late retry after delete, actor/coroutine state drift across `await` suspension points, mid-poll future cancellation losing buffered I/O, nested UI pump reentry, self-destroying callback, stale epoch.
4. **Concurrency/lifetime**: shared-memory writer TOCTOU, self-owned IPC receiver UAF, reverse member dtor order, `settled()` races, lock inversion.
5. **Crash/storage/drift**: non-atomic sectors, unsynced write reorder, garbage file-extend before `fsync`, silent corruption/gray stall, omitted indirect cache inputs.
6. **Contract drift**: strengthened callee precondition, weakened postcondition, unpromised order/uniqueness assumptions.

## 3. `Conclusion x Freshness` Transitions

| Event | `Conclusion` | `Freshness` | `open_counterexamples` |
| --- | --- | --- | --- |
| Init | `NOT_REVIEWED` | `STALE` | `[]` |
| Complete code proof, `0` CX | `SUPPORTED` | `CURRENT` | `[]` |
| Unverified assumption | `CONDITIONAL` | `CURRENT` | preserved |
| Counterexample found | `DISPROVEN` | `CURRENT` | **append & retain** |
| Code/contract/upstream edit | **unchanged** | **transitive `STALE`** | **unchanged** |
| Verified fix on final diff | `SUPPORTED` | `CURRENT` | close with rev + oracle test |
