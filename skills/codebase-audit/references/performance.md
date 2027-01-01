# Codebase Audit — Performance Mode

Mode reference for `codebase-audit`. Core explicit-only, read-only (`0` edits/commits), full-scope `HEAD` SHA grounding, propose-never-run hillclimb authority, and ledger validator command live in [../SKILL.md](../SKILL.md). Apply mechanical-sympathy transformations strictly on **measured** hot paths or flat profiles.

## 1. Trace, Disprove & Rank by the 7-Step Mantra

1. **Intent vs. reality**: separate required behavior, drift, and obsolete assumptions; trace cross-boundary flows (redundant serialization/work, over-invalidation, split ownership, unfinished migrations); check existing repo/dep facilities and version-matched upstream docs (`0` private code leaks).
2. **Disprove & order**: verify callers, crash/rollback guards, and `rg`-invisible codegen/registrations before proposing removals. Separate **bug fixes**, **product changes**, **structural simplification** (name the exact eliminated sync/rule obligation—never `"maintainability"`), and **runtime optimization** ordered cheapest-first:
   **(1) don't do it** → **(2) don't do it again** (cache/reuse) → **(3) do it less** (batch/coalesce/bulk APIs) → **(4) do it later** → **(5) off-peak** → **(6) concurrently** (external sync/sharded locks/false-sharing isolation) → **(7) cheaper** (see §4 on measured hot paths / flat profiles only).

## 2. Seven-Question Benchmark Audit

Never invent `%` speedups from static complexity; vet every performance figure against **all 7 questions**:

1. **Limiter ("why not 2x?")**: bounding resource from an *untimed* profile/counter run (load generator unsaturated).
2. **Tuned parity**: prod release flags, batching/tx, pools, cache warmth, identical data/versions on all sides.
3. **Physical & Amdahl ceiling**: bytes/s vs. disk/NIC, ops×cost vs. cores, savings vs. E2E share (`>` ceiling proves cache hit, unexecuted no-op, or bug).
4. **Errors & validity**: `0` hidden errors/timeouts + verified outputs.
5. **Reproducibility**: `>= 5` interleaved runs (`A,B,A,B,...`, quiet host) reporting **median + range + runs + limiter** (inside spread = `no measurable difference`).
6. **E2E share**: pair microbenchmarks with user-path weight.
7. **Executed work**: timed region actually awaited/consumed real work (`0` DCE / lazy no-op).

Verdicts lead with `faster | slower | no measurable difference | inconclusive` (`inconclusive` if limiter unknown, untuned, or Q4/Q7 unchecked; 1-run ballparks still need Q4+Q7 + `1-run` tag and never pick winners).

## 3. Propose-Never-Run Hillclimb Contract

Propose (for a separately authorized implementer; never execute during audit) a bounded hillclimb contract:
- **Target & floor**: target delta paired with a fixed iteration floor and explicit stop predicate.
- **Frozen harness**: sensitivity-tested 1-command harness (never mutated mid-loop) printing error + work counts alongside a green regression gate.
- **Single-hypothesis attempts**: **1 causal hypothesis/attempt** (never stack multiple experimental tweaks in one commit); keep **only** above-noise valid green runs, else **full revert**.
- **Out-of-tree `decision.tsv`**: log every attempt outside Git with leading `# stop_predicate: ...` (or `--stop-predicate`), optional non-conflicting contract metadata (`# harness_sha256: <64-hex>`, `# direction:`, `# min_delta:`, `# target_delta:`, `# iteration_floor:`, `# max_attempts:`), and exact unpadded tab-separated header `id	hypothesis	change	before	after	delta	tests	verdict	note` (`verdict` in `keep|revert|inconclusive`, structured `tests` pass/count status). `before`, `after`, raw `delta`, and `min_delta` share one unit with exact `d = after - before` (zero tolerance; `%` deltas round only at displayed decimal precision, never for baseline/floor), strict per-keep floor `|d| > min_delta` (default `0`), and exact `before == retained` chaining where `retained` advances **only** on a valid `keep`. `revert` and `inconclusive` rows require whole-note attestation (`revert=true` canonical; aliases `full revert`, `full revert applied`, `reverted`, `reverted cleanly`, `rolled back`, `reverted=true`, `revert_commit=<7-40 hex>`, `git_revert=<7-40 hex>`, with optional `within noise spread; ` or `below noise floor; ` prefix only). Validate with `scripts/validate_hillclimb_ledger.py` (see [../SKILL.md](../SKILL.md)); passing this shape/arithmetic check is **not** proof of causal validity, statistical noise, or benchmark soundness.

## 4. Measured Hot-Path & Flat-Profile Data-Layout Tactics

- **Flat-profile compounding**: when no single function exceeds `~5%` CPU, stack **10–20 orthogonal `1%–2%` structural cuts** verified via hardware counters (LLC misses, branch mispredicts, instructions/op, allocs/op) along the memory hierarchy (registers/L1 → L2 → LLC → DRAM pointer chase → syscall/I/O).
- **Flatter layouts & allocation cuts** (per Abseil Swiss Tables & Performance Hints):
  - Replace pointer-heavy node containers (`std::map`, linked lists) and nested `Map<K1, Map<K2, V>>` with flat contiguous arrays or single open-addressed compound-key flat maps (`Map<(K1, K2), V>`, SIMD control-byte probing) to eliminate inner heap headers and double probes.
  - Replace 64-bit `T*` / `Box<T>` graphs (`< 2^32` nodes) with `u32` typed indices into contiguous `T[]` pools/arenas (halves pointer bytes, packs siblings, avoids L3/DRAM pointer chasing).
  - Use dense `T[id]` arrays or inline bitvectors for small dense ID sets; inline small-buffer storage (SBO / `SmallVec` / `InlinedVector`) for high-frequency tiny buffers; shrink/freeze millions of growable collections (`Box<[T]>`, `Arc<str>`, or concatenated backing buffer + `(offset, len)` slices) to drop capacity words; hoist scratch containers with `.clear()`; use pre-sized bump/arena allocators freed per phase (watch peak live retention).
- **API shape, code size & concurrency**:
  - Add bulk APIs (`lookup_many`/`encode_batch`) across module, FFI, storage, and lock boundaries; specialize `0`/`1`-item fast paths and hoist invariant lookups/formatting out of hot loops.
  - Default types to **thread-compatible** (single-owner callers pay zero atomic/lock tax; synchronize externally at shared boundaries—see [implementation-craft](../../implementation-craft/SKILL.md)).
  - Keep fast checks inline (`1–3` instructions) and move failure construction/formatting into **`#[cold]` / `noinline`** helpers (avoid monomorphizing large generic bodies over a non-generic core so hot I-cache lines are not evicted).
  - Keep critical sections free of I/O, formatting, and heap frees (swap under lock, drop outside); shard hot maps/counters; isolate concurrently mutated independent counters onto separate cache lines (`64B` baseline or profiled target line size) **only** when profiling confirms false sharing.

## 5. Performance Deliverable

Scope/`HEAD` SHA, limits, main recommendation, then ranked findings (**`"no worthwhile change established"` is valid**): `file:line/symbol & scenario` | `Evidence (7-Q verdict + median/range/runs/limiter vs. source fact vs. hypothesis)` | `Change (7-step rung & alternatives)` | `Safety/tradeoffs` | `Validation / hillclimb contract`, closing with **justified now**, **measure first**, **rejected temptations**, and **first concrete action**.
