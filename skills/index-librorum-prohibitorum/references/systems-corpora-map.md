# Systems Engineering Corpora Map (`tigerbeetle`, `chromium`, `sqlite`)

Locked upstream engineering charters and verification specifications tracked via `tools/sync_upstream.py` under `upstreams/{tigerbeetle,chromium,sqlite}/`. Raw upstream files remain strictly outside `skills/`; portable rules are distilled into the Grimoire owners below.

## 1. TigerBeetle (`upstreams/tigerbeetle` — `docs/`)

| Upstream Unit | Core Invariants Distilled | Grimoire Owner(s) |
| --- | --- | --- |
| `docs/TIGER_STYLE.md` | Safety > Performance > DX; static upper bounds on every loop/queue/pool; upfront 4-resource `{network, disk, memory, CPU} × {bandwidth, latency}` sketches; push `if`s up and `for`s down; paired positive + negative-space assertions + `const` asserts; zero-gap scope (anti-POCPOU); distinct `index` (`0`-based) / `count` (`1`-based) / `size` (`count * unit`) & trailing unit suffixes (`latency_ms_max`); zeroed padding against buffer bleeds | `first-principles-axiomatic-design`, `implementation-craft`, `defensive-code-assessment` |
| `docs/internals/vopr.md`, `testing.md` | Deterministic Simulation Testing (DST): `(git_sha, seed)` virtual-time simulator stubbing clock/network/disk, injecting packet drop/reorder, partitions, and disk corruption against production assertions + replica byte-convergence checkers | `verification-harness-design`, `proof-guided-implementation` |
| `docs/concepts/safety.md`, `performance.md`, `ARCHITECTURE.md`, `internals/{lsm,vsr,data_file,sync,upgrades}.md` | End-to-end client-ID idempotency, explicit storage fault model (latent sector corruption, misdirected I/O, `fsync` faults, gray slowdowns), control-plane vs batched data-plane separation | `first-principles-axiomatic-design`, `proof-guided-implementation` |

## 2. Chromium (`upstreams/chromium` — Gitiles `docs/`)

| Upstream Unit | Core Invariants Distilled | Grimoire Owner(s) |
| --- | --- | --- |
| `docs/security/rule-of-2.md` | Pick at most 2 of `(untrustworthy/complex-grammar input, memory-unsafe language or unencapsulated unsafe, high privilege / no sandbox)`; `unsafe` in safe languages must be minimal, safe-API-encapsulated, and `// SAFETY:`-documented | `first-principles-axiomatic-design`, `defensive-code-assessment` |
| `docs/security/mojo.md` | Up-gradient IPC threat model: never trust peer-claimed origin/paths/feature-flags; never `CHECK`/`assert` on untrusted sender inputs or state order (`ReportBadMessage` + immediate `return`); copy writable shared memory (`BigBuffer`) before parsing; avoid self-owned receiver UAF against shorter-lived hosts; ban unimplemented cross-privilege stubs & manual `kCount` enum sentinels; checked `count * size` math | `defensive-code-assessment`, `implementation-craft`, `codegen-and-platform-hygiene` |
| `docs/threading_and_tasks.md`, `docs/callback.md` | Prefer single-sequence ownership (`SequencedTaskRunner`) over shared locks (swap-only locks, zero blocking I/O on UI/IPC threads); move-only `Once` over `Repeating` callbacks; stack-move self-destroying callbacks before `Run()`; guard inner modal message-pump task reentrancy; bind `WeakPtr` to destruction sequence | `implementation-craft` |
| `docs/dangling_ptr.md`, `docs/dangling_ptr_guide.md`, `docs/unsafe_buffers.md` | Declare owning members before unowned borrows/`WeakPtrFactory` (reverse destruction order); clear observer/cyclic/C-API pointers atomically (`ExtractAsDangling`) before free; replace `(T*, len)` / `memcpy` / `reinterpret_cast` / `std::next` with bounds-checked spans/slices, subtraction-form bounds checks (`len >= size - i`), and `// SAFETY:` proofs | `defensive-code-assessment`, `implementation-craft`, `codegen-and-platform-hygiene` |

## 3. SQLite (`upstreams/sqlite` — `www.sqlite.org` specifications)

| Upstream Unit | Core Invariants Distilled | Grimoire Owner(s) |
| --- | --- | --- |
| `docs/testing.html` | Two-pass $N$-th fault counter loops (one-shot + persistent OOM & VFS I/O errors) + compound faults during crash recovery; `0` leak gate across error paths; `gcov` coverage as meta-test of the test suite + as-delivered release rerun + disabled-optimization differential runs; `testcase(X)` MC/DC boundary/bitmask probes; joint query+storage structure-aware fuzzing | `verification-harness-design`, `proof-guided-implementation` |
| `docs/assert.html` | Strict separation of proven `assert(X)` invariants vs unproven defense-in-depth `ALWAYS(X)`/`NEVER(X)` (trap in test, constant in coverage meta-test, pass-through + trivial fallback in release) vs `testcase(X)` non-invariants | `implementation-craft`, `verification-harness-design` |
| `docs/atomiccommit.html` | Pessimistic storage contract (non-atomic linear sector writes, OS write reordering before `fsync`, file size growing with garbage before content write, full-sector journaling, hot-journal symlink/rename hazards) and crash-VFS + journal-order monitor testing | `proof-guided-implementation`, `verification-harness-design` |
| `docs/malloc.html`, `docs/qmplan.html` | Robson fragmentation bound `N = M*(1 + log2(n)/2) - n + 1` (`n = 1` fixed-slot pools eliminate fragmentation), debug allocator uninit/post-free poison + end sentinels, wide checked composite allocation math (`N*X + M*Y + C`), and human-reviewed release checklists | `first-principles-axiomatic-design`, `defensive-code-assessment`, `verification-harness-design` |
