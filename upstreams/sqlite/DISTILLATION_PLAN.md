# SQLite Upstream Distillation Plan (`sqlite`)

## 1. Scope & Lock Provenance

- **Upstream**: `https://www.sqlite.org` (`current` @ `d020f362b6aa2654bacbd844691cf4f614396e2c`, `2026-12-14T18:32:40+00:00`)
- **Transport**: `http_static` (content-addressed snapshot of 5 canonical SQLite engineering and verification specifications: `testing.html`, `assert.html`, `atomiccommit.html`, `malloc.html`, `qmplan.html`)
- **Snapshot**: `5` files (`5` trackable units), `233,025` bytes

## 2. Portable Invariants Distilled into Grimoire

1. **Two-Pass $N$-th Fault-Counter Loops & Compound Recovery Testing (`docs/testing.html`, `docs/malloc.html`)** -> `skills/verification-harness-design/` & `skills/proof-guided-implementation/`:
   - Step allocator OOM and VFS I/O failure points $N = 1, 2, \dots$ until fault-free completion in **both** *one-shot* (fail only at $N$) and *persistent* (fail at $N$ and all subsequent calls) passes, plus **compound faults** (OOM or I/O failure *during* crash/hot-journal recovery), enforcing **`0` memory/FD/lock leaks** and `integrity_check` after every step.
2. **Pessimistic Storage Model & Crash-VFS Verification (`docs/atomiccommit.html`, `docs/testing.html`)** -> `skills/proof-guided-implementation/` & `skills/verification-harness-design/`:
   - Assume non-atomic linear sector writes, OS write reordering before `fsync`, and file-size extension exposing garbage bytes before content writes unless explicitly guaranteed; verify atomic commit via VFS snapshots + random power-loss damage (torn sectors, reordered unsynced writes, garbage appends) and journal-order VFS monitors asserting no main-file byte lands before its rollback/WAL record is synced.
3. **`assert(X)` vs. `ALWAYS(X)`/`NEVER(X)` vs. `testcase(X)` & As-Delivered Meta-Testing (`docs/assert.html`, `docs/testing.html`)** -> `skills/implementation-craft/` & `skills/verification-harness-design/`:
   - Reserve `assert(X)` for proven invariants; wrap unproven defense-in-depth assumptions in `ALWAYS(X)`/`NEVER(X)` (aborting in functional tests, constant truth in branch-coverage meta-tests, pass-through + trivial inspectable fallback in release) and verify identical outcomes across all 3 builds.
   - Treat coverage-instrumented (`gcov`) runs as a *meta-test of the test suite* (using `testcase(X)` for boundary equalities and MC/DC bitmask flags), then re-run the **as-delivered release binary** and **optimizations-on vs. optimizations-off differential runs** to catch UB or compiler codegen bugs.
4. **Robson Fragmentation Bound & Wide Checked Allocation Math (`docs/malloc.html`, `docs/qmplan.html`)** -> `skills/first-principles-axiomatic-design/` & `skills/defensive-code-assessment/`:
   - Robson's breakdown bound `N = M*(1 + log2(n)/2) - n + 1` (`n = 1` fixed-size pools eliminate fragmentation overhead), debug-allocator uninit/post-free poison + end sentinels, and wide 64-bit checked arithmetic for composite `N*X + M*Y + C` allocation sizes.
