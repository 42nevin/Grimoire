# Axiomatic Design Practice & Anti-Patterns

## 1. Suh Corollaries Shorthand

- **Cor. 1 (Decouple)**: split dual-purpose modules (cold seed vs delta; control vs batched data plane).
- **Cor. 2 (Minimize `FR`s)**: push speculative/future scope to Non-Goals.
- **Cor. 3 (Physical integration without `FR` coupling)**: single-pass latency+RSS capture; fixed-size pools (`n = 1` in Robson's bound `N = M*(1 + log2(n)/2) - n + 1` → `N = M`, zero fragmentation headroom).
- **Cor. 6 (Widen tolerance)**: port `0`, private pasteboards, `--remap-path-prefix`, causal waits, bounded pull batching.
- **Cor. 7 (Sparsify & cut `I`)**: sever lower-triangular `x`s; `0` formal proofs on Tier-0 static guarantees.

## 2. Anti-Pattern → Structural Fix

| Smell | Rule | Fix |
| --- | --- | --- |
| Symptom patches / stacked epicycles | First Principles / Occam | Model `(T, E, τ, R)` + 1 verified cause; replace broken `DP` model + mirror-image false-green check |
| Speculative entities vs. false-razor god-objects / shaved sandboxes | Occam (`Axiom 1 > Razor`) | Unmet `FR`/`C` sketch per entity (Cor. 3 fuse if `FR`s stay independent); never shave `FR`/`C`, couple `FR`s, or cut Rule-of-2 / crash / decoupling seams |
| Thresholds/bans/tech inside `FR`s | Axiom 1 | Move caps/bounds/bans to `C` and tech choices to `DP` |
| Unbounded loops/queues/push | `C` Bounds | Static upper bounds on every loop/queue/pool + bounded pull batches |
| Post-build perf rescue | `C` Sketch | Upfront `{net, disk, mem, CPU} × {bw, latency}` sketch (slowest × freq) |
| Untrusted input + unsafe + high priv | Rule of 2 | Break >= 1 leg: memory-safe parser (small/encapsulated/`// SAFETY:` `unsafe`), low-priv sandbox + typed IPC, or signed provenance |
| Parallel bools + nullable error / parallel arrays | Axiom 2 (`I -> 0`) | Closed sum types carrying payload per state; structs-of-elements; one state owner |
| Passthrough wrapper facades | Axiom 2 / Occam | Cap at `<= 3` decoupling tries; log `Accepted Coupling` + guard tests + trigger |
| Directory ownership (`src/`, `tests/`) | Axiom 1 | Partition by action/authority `FR` + `Non-Responsibility` + `Side Effects` + `Failure Behavior` |
| Serde derives on core domain types | Boundary Isolation | Keep core non-serializable; translate wire DTOs at outer adapter |
| Fail-first parsers / in-proc plugins | Resilient Boundary | Emit `(T, Vec<Error>)` partial outputs; isolate crash-prone plugins in worker processes |
| Implicit `cwd` / self-bootstrapping codegen | Cor. 6 / Cor. 7 | Explicit `AbsPath` witnesses, closed event-loop enums, target-independent codegen |
| Multi-layer retries / cold fallback branches | Bounded Control / Constant Work | 1-layer local token-bucket retry + capped exp backoff + jitter; replace cold fallbacks with primary hardening, proactive push, or continuous constant-work failover |
| FIFO overload queues / health-lock coupling / full-blast cold restart | Cascade Isolation | LIFO/CoDel shedding by criticality + client adaptive throttling (`reqs > K * accepts`); decouple liveness from overload; `1%` cold-cache ramp + exit hysteresis |
| Parameter-hashed dedup / `AlreadyExists` on retry | Idempotency (`I -> 0`) | Caller `client_token` + ACID `(token, params_hash, mutation)` + semantically equivalent retry response + mismatch rejection |
| Multi-step invariant split across `await` | Atomicity vs Isolation | Keep critical-section mutations synchronous; re-check state/epoch after every suspension point |
| Open boundary vs settled rename | Caller-First | 2-shape call-site comparison on open ownership; zero ceremony on settled private renames |
| Bare `FR1`/`DP2` labels & copied tables | Grounding / SSOT | `Scenario <-> FR/DP <-> Code ID` (`<= 1` page); link SSOT files, drop roadmaps |
