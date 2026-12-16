# TigerBeetle Upstream Distillation Plan (`tigerbeetle`)

## 1. Scope & Lock Provenance

- **Upstream**: `https://github.com/tigerbeetle/tigerbeetle.git` (`main` @ `50ff0945475e001ff92e3c2054a71433dfc1d05d`, `2026-12-15T22:45:37+01:00`)
- **Transport**: `git_sparse` (`sparse_roots=["docs"]`, excluding user/ops manuals `docs/{about,assets,coding,gui,operating,reference}/`)
- **Snapshot**: `21` files (`18` trackable units + `3` directory `README.md` indexes), `192,172` bytes

## 2. Portable Invariants Distilled into Grimoire

1. **Explicit Static Upper Bounds & Upfront 4-Resource Sketches (`docs/TIGER_STYLE.md`, `docs/concepts/performance.md`)** -> `skills/first-principles-axiomatic-design/`:
   - Put explicit static upper bounds on every loop, queue, and memory pool inside Constraints (`C`), preventing unbounded recursion or tail-latency spikes.
   - Perform upfront back-of-the-envelope sketches across `{network, disk, memory, CPU} × {bandwidth, latency}` ordered slowest-first weighted by call frequency, and separate control plane from batched data plane so the program paces external events via bounded batches.
2. **Control-Flow Centralization, Paired Positive/Negative Assertions & Zero-Gap Scope (`docs/TIGER_STYLE.md`)** -> `skills/implementation-craft/` & `skills/defensive-code-assessment/`:
   - Push `if`s up and `for`s down: keep branching and local state ownership in the parent, delegating pure batch work to non-branching leaf functions.
   - Pair assertions across independent paths (e.g., pre-write and post-read), split compound assertions (`assert(a); assert(b);`), verify `const` layout relationships at compile time, and assert both expected positive space and forbidden negative space.
   - Shrink variable scope to eliminate POCPOU/TOCTOU gaps, keep `0`-based `index`, `1`-based `count`, and `count * unit` `size` distinct with explicit rounding division and trailing unit qualifiers (`latency_ms_max`), and zero unused buffer/struct padding to prevent buffer bleeds.
3. **Deterministic Simulation Testing & Pessimistic Storage Fault Model (`docs/internals/{vopr,testing}.md`, `docs/concepts/safety.md`)** -> `skills/verification-harness-design/` & `skills/proof-guided-implementation/`:
   - Abstract clock, network, and storage behind a `(git_sha, seed)` deterministic simulator (VOPR pattern) compressing virtual time while injecting packet drop/reorder, partitions, latent sector corruption, misdirected I/O, and gray slowdowns against production-active assertions and replica byte-convergence checkers.

## 3. Stripped Zig / Domain-Specific Conventions

- Zig-specific syntax and repo policies (`zig fmt`, `4`-space/100-column formatting, zero third-party dependencies policy, writing repo scripts exclusively in `.zig`, double-entry financial accounting ledger domain schema, and `io_uring`/Linux kernel `>= 5.6` deployment requirements) remain in the read-only upstream mirror without polluting portable Grimoire skills.
