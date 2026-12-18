---
name: first-principles-axiomatic-design
description: "Apply first principles and Suh's Axiomatic Design to architecture, specs, type design, caller-facing APIs, delivery order and authority boundaries."
---

# First-Principles Axiomatic Design

Combine **First-Principles state-space reduction** with **Suh Axiom 1 (`FR = [A] DP`) + Axiom 2 (`I -> 0`)** (never Axiom 1 alone). Refs & companions: `references/practice-patterns-and-antipatterns.md` | `proof-guided-implementation` | `verification-harness-design` | `xunit-test-patterns`.

## 1. First-Principles Reduction (Pre-Matrix)

- **State space & mirror hazard**: model `(declared inputs, ambient env, concurrency/crash/storage faults, control layer)` over symptom patches; check the **mirror-image hazard** (e.g., narrowing cache inputs to stop false reds creates silent false greens). Disambiguate ambiguous domain terms across 2–3 observable models before sketching; cite only verified systems/specs.
- **`FR` vs `C` vs Non-Goals**: `FR` = minimal solution-neutral capabilities (never solution DPs like `"use Redis"`). **`C` (Constraints) = all quantitative thresholds (latency/RSS/timeouts), static upper bounds on every loop/queue/pool, upfront `{network, disk, memory, CPU} × {bandwidth, latency}` sketches, compatibility floors, and authority bans**—never put thresholds/bans in `FR` rows. Pace external input via bounded pull/batches.
- **Timeouts, single-layer retry budgets, overload shedding, anti-fallback & idempotency**: set connection + end-to-end timeouts on every cross-process/remote call (calibrated to downstream tail latency + network floor; pre-warm pools/caches before serving). **Retry at one stack layer only** (nested retries multiply load as $R^L$) gated by a **local token-bucket retry budget** + **capped exponential backoff with jitter** (use deterministic host-seeded jitter on periodic timers so overload patterns stay diagnosable), paired with **client-side adaptive throttling** ($\max(0, (\text{reqs} - K \cdot \text{accepts}) / (\text{reqs} + 1))$) so backends do not burn CPU purely rejecting excess calls. Shed server overload early by criticality using **LIFO or CoDel** bounded-sojourn queues (never FIFO-process stale requests past caller deadlines), keep liveness health checks separate from overload signals (failing health checks on slow locks shrinks the pool and triggers cascading death spirals), ramp crash-looping/cold-cache recoveries gradually (`1%` → step-up), and require **exit hysteresis** on degraded modes. **Avoid untested fallback paths** (`if cache_err { hit_db() }`) that hide latent bugs and amplify brownouts—harden the primary path, push data proactively, let callers retry, or run continuously exercised **constant-work failover/hedging**. Require caller-generated **`client_token` idempotency keys** reused across retries: commit `(token, params_hash, mutation)` atomically (ACID), return **semantically equivalent responses** on duplicate/late retries (not `AlreadyExists`), and reject same-token parameter mismatches.

## 2. Axiom 1 — Independence (`FR = [A] DP`)

- **1-to-1 zigzag**: square matrix per level; **Diagonal (uncoupled) > sparse lower-triangular (decoupled, topological build/delivery/runtime order) >> coupled**. Prune needless lower-triangular `x`s (**Suh Cor. 7**: isolate docs/tooling from runtime closures; split control vs. batched data planes).
- **Bounded decoupling (`<= 3` retries)**: split `FR`s, redefine `DP`s, insert pure data/event seams, or move ownership. **Reject passthrough paperwork wrappers** that hide cycles while inflating `I`; if irreducible after `<= 3` tries, record **`Accepted Coupling`**: `(coupled FRs/DPs, modules, rationale, risks, guard tests, refactor trigger)`.
- **Hidden channels, authority & Rule of 2**: audit out-of-import couplings (env/dotfiles, implicit `cwd`—pass root-anchored paths—OS/SDK drift, shared caches/ports/pasteboards, unleased RAM/disk). Partition modules/agents by **independent action/authority `FR`—never directory (`src/a`, `tests/`)**—declaring **`Non-Responsibility`**, **`Side Effects`**, **`Failure Behavior`**, and outer **API Boundaries** (keep core domain types non-serializable; return `(T, Vec<Error>)` partial outputs on bad user artifacts; isolate crash-prone plugins out-of-process). **Suspension points end critical sections**: actor/task data-race safety does **not** preserve multi-step invariants across `await`—keep invariant mutations synchronous or re-validate versioned state after resumption. Enforce **Rule of 2**: never combine all 3 of `(untrusted/complex input, memory-unsafe code or unencapsulated unsafe, high privilege / no sandbox)` (`unsafe` must be small, safe-API-encapsulated, and `// SAFETY:`-documented).

## 3. Axiom 2 — Information Axiom (`I -> 0`)

1. **Illegal states unrepresentable**: replace parallel booleans, parallel arrays, nullable error bags, and denylists with closed sum types (carrying error payload only on failure; keeping orthogonal axes like cache state separate), newtypes, typestates, and acyclic codegen.
2. **Caller-first 2-shape sketch**: skip contests on settled mechanical changes (e.g., approved private renames). On open boundaries after `FR <-> DP` decoupling, compare **two distinct caller-facing signatures/ownership shapes** at real call sites—prefer **one state owner**, one canonical path, and least caller knowledge; repeated workarounds trigger redesign (`spec-workflow` governs formal promotion).
3. **1-to-1 grounding (`<= 1` page)**: bind every `FR`/`DP` 1-to-1 to a concrete user/failure scenario and exact code/schema ID (never bare `FR1`/`DP2`/`Slice-3` labels), separating binding user goals/constraints (`FR`/`C`) from revisable implementation hypotheses (`DP`s—revisable immediately if reality contradicts them). Link authoritative sources (`cli.rs`) instead of duplicating tables; cut multi-page future roadmaps to Non-Goals.

## 4. Verification Proportionality

- **Tier 0 (`0` extra proof)**: compiler types, exhaustiveness, acyclic crate graphs, `const` asserts, schema/shell flags.
- **Tier 1 (`proof-guided-implementation`)**: code-grounded obligation proofs + counterexamples on dynamic invariants (e.g., duplicate replay races).
- **Tier 2 (Formal / DST / `SIGKILL` & anomaly loops)**: critical concurrency, consensus, crash/power-loss atomicity, and cache invalidation.
