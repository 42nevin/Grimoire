# Axiomatic Design Practice & Anti-Patterns

On-demand lookup for `first-principles-axiomatic-design`.

## 1. Suh Corollaries Shorthand

- **Cor. 1 (Decouple)**: split dual-purpose modules/scripts (e.g., cold seed vs incremental delta; control plane vs batched data plane).
- **Cor. 2 (Minimize `FR`s)**: move speculative/future scope to Non-Goals/Parking Lot.
- **Cor. 3 (Integrate physically without coupling `FR`s)**: single-pass multi-metric capture (latency + RSS + exit); fixed-size/preallocated pools (`n = 1` in Robson's bound `N = M*(1 + log2(n)/2) - n + 1` eliminates fragmentation overhead).
- **Cor. 6 (Widen tolerance)**: noise-immune `DP`s (port `0`, private pasteboards, `--remap-path-prefix`, complete causal predicates, bounded batching over reactive event storms).
- **Cor. 7 (Sparsify & cut `I`)**: prune lower-triangular `x`s and skip formal proofs for statically guaranteed facts.

## 2. Anti-Pattern -> Structural Fix

| Smell | Violated Rule | Fix |
| --- | --- | --- |
| Symptom-patch induction | First Principles | Model `(T, E, τ, R)` + check mirror-image hazard (false greens). |
| Thresholds inside `FR`s | Axiom 1 | Move all caps/bounds/bans to `C`; keep `FR`s functional & invertible. |
| Unbounded queues / loops / reactive push | `C` Bounds (`TigerStyle`) | Put explicit static upper bounds on every loop, queue, and pool; pace external input via bounded batches. |
| Late post-build perf rescue | `C` Sketch (`TigerStyle`) | Do upfront `{network, disk, memory, CPU} × {bandwidth, latency}` back-of-the-envelope sketches ordered slowest-first × frequency. |
| Untrusted bytes + unsafe code + high privilege | Rule of 2 (`Chromium`) | Break >= 1 leg: parse in memory-safe code (`unsafe` small/encapsulated/`// SAFETY:`), normalize in a low-privilege sandbox over typed IPC, or require cryptographic source provenance. |
| Axiom-1-only prose spec | Axiom 2 (`I -> 0`) | Closed sum types/unions, structs-of-elements (never parallel arrays), one owner per state, one canonical path. |
| Paperwork wrapper layers | Axiom 2 / Ockham | After `<= 3` retries log `Accepted Coupling` + guard tests + refactor trigger. |
| Directory-path ownership | Axiom 1 | Partition by action/authority `FR` + explicit **API Boundaries** vs. internal engines + `Non-Responsibility`. |
| Serialization derives on internal model types | Boundary Isolation (`rust-analyzer`) | Keep core/domain types non-serializable; define wire DTOs strictly at the outer transport adapter so wire compatibility never freezes internal refactors. |
| Fail-on-first-error analysis or in-process untrusted plugins | Resilient Boundary (`rust-analyzer`) | Produce `(T, Vec<Error>)` partial outputs on malformed user artifacts and isolate crash/UB-prone plugins/macros in a recoverable worker process. |
| Implicit `cwd` in multi-project services or self-bootstrapping codegen | Suh Cor. 6 / Cor. 7 | Pass explicit root-anchored path witnesses (`AbsPath`), drive servers via closed sum-type event loops, and keep codegen tools independent of the target binary. |
| Reversed triangular slices | Axiom 1 (Decoupled) | Build/deliver/verify strictly along lower-triangular topological order. |
| Repeated shape workarounds | Axiom 2 (Caller-first) | Reopen the boundary choice: compare real caller alternatives instead of adding shims. |
| Bare `FR1`/`DP2` jargon | Grounding | Bind 1-to-1: `User/Failure Scenario <-> FR/DP <-> Exact Code/Schema ID`. |
