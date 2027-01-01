# Proof Obligations & Counterexamples Reference

Mechanically validate JSON obligation ledgers via `python3 skills/proof-guided-implementation/scripts/validate_obligations.py <ledger-path>` ([../scripts/validate_obligations.py](../scripts/validate_obligations.py); pass `--previous <prev.json>` to enforce transition invariants).

## 1. Technique Callers & Ledger Schema

- **Branches** → positive + negative-space partition | **Loops/queues/retries** → invariant + decreasing variant + static upper bound | **Trees/parsers** → non-recursive bounded structural induction | **State machines** → init + atomic edge preservation (`0` partial-mutation/OOM leak) | **Composition** → paired pre-write & post-read checks | **Concurrency** → single-sequence/atomic step + causal predicate + lock DAG | **Crash/storage** → pessimistic VFS + idempotent replay.
- **JSON Ledger Schema** (validated by `validate_obligations.py`):
  - Root: `{ "max_repair_attempts": 3, "repair_attempts": { "<key>": 0 }, "obligations": [ ... ] }`.
  - Obligation: `{ id, source_contract, tier: "REQUIRED"|"ADVISORY", affected?, assumptions[], dependencies[], code_ref, argument, open_counterexamples[], closed_counterexamples[{id, closed_by: {rev, oracle_test}}], conclusion, freshness, tested_by[], repair_attempts?, lineage_key?, previous_id?, split_from?, approved_spec_change?, tier2?, solver_run? }`.

## 2. Unique Counterexample Attack Specifics

Complementing `SKILL.md` §3, probe these concrete failure modes:
- **Math & indexing**: `0`-based `index` vs `1`-based `count` vs `count * unit` `size`; `off + len` wrap vs `len >= sz - off`; bitmask `testcase` edges; duplicate keys.
- **Concurrency & lifetime**: shared-memory writer TOCTOU, self-owned IPC receiver UAF, reverse C++ member dtor order vs Rust drop order, `settled()` races, lock inversion, nested UI pump reentry, self-destroying callback, stale epoch.
- **Storage, drift & contracts**: silent corruption/gray stall, omitted indirect cache inputs, strengthened callee precondition, weakened postcondition, unpromised order/uniqueness assumptions.

## 3. Transition Summary (Enforced by `validate_obligations.py`)

Init `NOT_REVIEWED/STALE` → complete proof (`0` CX, `0` unverified material assumptions) `SUPPORTED/CURRENT` | unverified assumption `CONDITIONAL/CURRENT` | counterexample found `DISPROVEN/CURRENT` (append CX) | edit/upstream change keeps `Conclusion` unchanged, marks dependents `STALE` transitively, preserves `open_counterexamples` | verified fix closes CX with `closed_by: { rev, oracle_test }` → `SUPPORTED/CURRENT`.
