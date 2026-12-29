---
name: first-principles-axiomatic-design
description: "Apply first principles, Occam's razor, and Suh's Axiomatic Design to architecture, specs, types, caller APIs, delivery order and authority boundaries."
---

# First-Principles Axiomatic Design

Combine **First-Principles reduction**, **Occam's razor**, and **Suh Axiom 1 (`FR = [A] DP`) + Axiom 2 (`I -> 0`)** (Axiom 1 > razor; never Axiom 1 alone). Companions: `proof-guided-implementation` | `verification-harness-design` | `xunit-test-patterns`.

**Settled private contracts**: change the owning type and migrate every caller exhaustively. Show how the ambiguous case becomes unrepresentable. Give a concrete success **and** a specific failing input with its expected error (e.g. a malformed date → invalid format), not just “test invalid data”. Stop at the real boundary; no signature contest, matrix paperwork or remote-call policy for an in-process type change.

## 1. First-Principles & Occam's Razor (Pre-Matrix)

- **State space and mirror hazard**: model `(declared inputs, ambient env, concurrency/crash/storage faults, control layer)` over symptom patches; prefer **1 verified mechanism** over stacked `if`/flag epicycles (replace broken `DP` models), and check the **mirror-image hazard** (narrowing cache inputs to stop false reds creates silent false greens). **Occam's razor (*ceteris paribus*)**: each added entity (process, queue, cache, `1`-impl trait/wrapper, knob, state) needs an unmet `FR`/`C` sketch (**Suh Cor. 3**: fuse if `FR`s stay independent)—**never** shave `FR`/`C`, couple independent `FR`s into a god-object, or cut required **Rule of 2**/crash/decoupling seams. Disambiguate ambiguous terms across 2–3 observable models first; cite only verified systems/specs.
- **`FR` vs `C` vs Non-Goals**: `FR` = minimal solution-neutral capabilities (never solution `DP`s like `"use Redis"`). **`C` = all quantitative thresholds (latency/RSS/timeouts), static upper bounds on every loop/queue/pool, upfront `{net, disk, mem, CPU} × {bw, latency}` sketches, compatibility floors, and authority bans**—never put thresholds/bans in `FR`s. Pace external input via bounded pull/batches.
- **Before capping payloads for latency**, ask whether metadata alone can decide the hot path. Show how replacing a payload updates or invalidates its decision metadata atomically. Hold decision inputs fixed and scale cold bytes to check hot work. Justify any remaining dependency.

### Cross-process work only

- **Unknown outcome**: a timeout does not prove rollback. Stop automatic replay of an unsafe write. **Reconcile the original effect with its owner before retrying**; if unresolved, keep it pending. A fresh key cannot protect the earlier write.
- **Safe replay**: require a stable caller-issued `client_token` per intent. Atomically commit caller + token, canonical parameter fingerprint, mutation and recoverable result. Serialize concurrent duplicates. Within the supported replay horizon return an equivalent result even for late duplicates, reject changed parameters and never silently treat an expired, uncertain request as new.
- **One retry owner**: disable retries at other layers. Bound connection time, end-to-end deadline, attempts and work; use a local token budget with capped exponential backoff and jitter. Throttle producers under load. Bound queues, expire stale work and shed early by priority rather than amplify overload.
- Keep liveness independent of overload; ramp cold starts and require exit hysteresis. No cold fallback paths that multiply demand: harden the primary or continuously exercise constant-work failover. See [practice patterns](references/practice-patterns-and-antipatterns.md).

## 2. Axiom 1 — Independence (`FR = [A] DP`)

- **1-to-1 zigzag**: square matrix per level; **Diagonal (uncoupled) > sparse lower-triangular (decoupled, topological build/delivery/runtime order) >> coupled**. Prune needless lower-triangular `x`s (**Suh Cor. 7**: isolate docs/tooling from runtime closures; split control vs. batched data planes).
- **Bounded decoupling (`<= 3` retries)**: split `FR`s, redefine `DP`s, insert pure data/event seams, or move ownership. **Reject passthrough paperwork wrappers** that hide cycles while inflating `I`; if irreducible after `<= 3` tries, record **`Accepted Coupling`**: `(coupled FRs/DPs, modules, rationale, risks, guard tests, refactor trigger)`.
- **Hidden channels, authority & Rule of 2**: audit out-of-import couplings (env/dotfiles, implicit `cwd` → root-anchored paths, OS/SDK drift, shared caches/ports/pasteboards, unleased RAM/disk). Partition modules/agents by **independent action/authority `FR`—never directory (`src/a`, `tests/`)**—declaring **`Non-Responsibility`**, **`Side Effects`**, **`Failure Behavior`**, and outer **API Boundaries** (core types non-serializable; `(T, Vec<Error>)` partial outputs on bad user artifacts; crash-prone plugins out-of-process). **Suspension points end critical sections**: actor/task data-race safety does **not** hold multi-step invariants across `await`—keep mutations synchronous or re-validate versioned state on resume. **Rule of 2**: never combine all 3 of `(untrusted/complex input, memory-unsafe or unencapsulated unsafe, high privilege / no sandbox)` (`unsafe`: small, safe-API-encapsulated, `// SAFETY:`-documented).

## 3. Axiom 2 — Information Axiom (`I -> 0`)

1. **Illegal states unrepresentable**: replace parallel bools/arrays, nullable error bags, and denylists with closed sum types (error payload on failure only; orthogonal axes like cache state kept separate), newtypes, typestates, and acyclic codegen.
2. **Caller-first 2-shape sketch**: skip contests on settled mechanical changes (e.g., approved private renames). On open boundaries after `FR <-> DP` decoupling, compare **two distinct caller-facing signatures/ownership shapes** at real call sites—prefer **one state owner**, one canonical path, and least caller knowledge; repeated workarounds trigger redesign (`spec-workflow` governs formal promotion).
3. **1-to-1 grounding (`<= 1` page)**: bind every `FR`/`DP` 1-to-1 to a concrete user/failure scenario and exact code/schema ID (never bare `FR1`/`DP2`/`Slice-3` labels), separating binding `FR`/`C` from revisable `DP` hypotheses (revisable immediately on contradiction). Link SSOT files (`cli.rs`) over copied tables; cut multi-page roadmaps to Non-Goals.

## 4. Verification Proportionality

- **Tier 0 (`0` extra proof)**: compiler types, exhaustiveness, acyclic crate graphs, `const` asserts, schema/shell flags.
- **Tier 1 (`proof-guided-implementation`)**: code-grounded obligation proofs + counterexamples on dynamic invariants (e.g., duplicate replay races).
- **Tier 2 (Formal / DST / `SIGKILL` & anomaly loops)**: critical concurrency, consensus, crash/power-loss atomicity, and cache invalidation.
