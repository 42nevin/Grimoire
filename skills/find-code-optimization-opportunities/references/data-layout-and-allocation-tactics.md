# Data-Layout, Allocation & Synchronization Tactics

Apply these mechanical-sympathy transformations on **measured** hot paths or flat profiles (never speculate without a 7-Question benchmark harness).

## 1. Flat Profiles & Back-of-the-Envelope Anchors

- **Flat-profile compounding**: when no single function exceeds `~5%` CPU, stack **10–20 orthogonal `1%–2%` structural cuts** (fewer allocations, flatter layouts, out-of-line cold code, bulk boundary calls) measured via hardware counters (LLC misses, branch mispredicts, instructions/op, allocs/op).
- **Latency order-of-magnitude check**: L1 hit `~0.5–1 ns`, L2 `~3–5 ns`, LLC `~15–30 ns`, uncontended mutex `~15–25 ns`, main-memory pointer chase `~50–100 ns`, heap `malloc`/`free` pair `~25–60 ns`, syscall/IPC hop `~0.5–5 us`, NVMe 4 KiB random read `~20–100 us`. Chasing `N` linked nodes costs `~N * 80 ns` regardless of arithmetic simplicity.

## 2. Memory Representation & Allocation Cuts

| Anti-Pattern | Replacement | Mechanism |
| --- | --- | --- |
| Node containers (`std::map`, `std::unordered_map`, linked lists, pointer trees) | Flat contiguous arrays or open-addressed hash tables (SIMD control-byte group probing) | Eliminates per-node heap header + 64-bit pointers + L3/DRAM pointer chasing |
| 64-bit `T*` / `Box<T>` graphs (`< 2^32` nodes) | `u32` typed index/handle into contiguous `T[]` pool/arena | Halves reference bytes, packs siblings into shared cache lines, simplifies lifetime teardown |
| Nested maps `Map<A, Map<B, V>>` | Single flat map `Map<(A, B), V>` with combined hash | Cuts 2 hash probes + inner-map heap headers down to 1 contiguous table |
| Hash/tree sets over small dense integer IDs | Dense `T[id]` array or inline bitvector (`find_next_set` / `trailing_zeros`) | `O(1)` direct indexing + bit-parallel set ops, zero hashing or rehashing |
| High-frequency tiny vectors/strings (`0–4` items) | Inline small-buffer storage (SBO / `SmallVec` / `InlinedVector`) | Eliminates heap `malloc`/`free` when cardinality stays within inline capacity |
| Wide structs mixing hot predicate fields with cold metadata strings/blobs | Pack fields by alignment (`sizeof` static assert) + split cold payload behind an index/pointer | Fits `2x–4x` more hot records per 64B cache line during linear/binary scans |
| Allocating fresh scratch `Vec`/`String`/`HashMap` inside loops | Hoist container outside loop and `.clear()` (preserving capacity), or pass `&mut scratch` | Amortizes heap allocations to `O(1)` steady-state |
| Frozen collections held as growable `Vec<T>` / `String` in millions of nodes | Shrink/freeze (`Box<[T]>`, `Arc<str>`, or single concatenated backing buffer + `(offset, len)` slices) | Saves 8B capacity word per node + eliminates per-item allocator metadata |
| Complex multi-node request/AST object graphs | Pre-sized bump/arena allocator freed in one shot at phase end | Packs sub-objects contiguously and reduces teardown to pointer reset (watch peak live retention) |

## 3. API Shape, Hot Loops, Code Size & Concurrency

- **Bulk APIs over chatty item loops**: add `lookup_many` / `encode_batch` interfaces across module, FFI, storage, and lock boundaries—amortizes dispatch/lock acquisition and enables SIMD/prefetching inside the callee.
- **Thread-compatible by default**: expose unsynchronized types for single-owner callers and synchronize externally at shared boundaries; reserve internal mutex/atomic tax for genuinely concurrent types.
- **Common-case fast paths & loop hoisting**: specialize `0`- and `1`-element cases inline before general loops; precompute hashes/compiled patterns once; hoist invariant lookups and bounds/feature checks outside loops; defer formatting/materialization until a branch actually needs the value (never eagerly build log strings or stats labels on skipped levels).
- **I-cache & cold-path outlining**: widely inlined macros/helpers (`CHECK_OK`, `ensure!`, error builders) blow up binary size and evict hot instruction cache lines—keep the fast boolean check inline (`1–3` instructions) and move failure construction/formatting into an **`#[cold]` / `noinline`** function. Avoid monomorphizing large generic bodies across dozens of types when a thin typed shim over a non-generic slice/callback core suffices.
- **Contention & false sharing**: keep critical sections free of I/O, formatting, and heap frees (swap out under lock, drop outside); shard hot maps/counters by thread or key hash; align concurrently mutated independent counters to separate cache lines (`64B`, or `128B` on Apple Silicon / spatial-prefetch CPUs) **only** when profiling confirms false sharing.
