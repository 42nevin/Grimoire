---
name: first-principles-axiomatic-design
description: "Apply first principles, Occam's razor, and Suh's Axiomatic Design to architecture, specs, types, caller APIs, delivery order and authority boundaries."
---

# First-Principles Axiomatic Design

Combine **First-Principles reduction**, **Occam's razor**, and **Suh Axiom 1 (`FR = [A] DP`) + Axiom 2 (`I -> 0`)** (Axiom 1 > razor; never Axiom 1 alone). Companions: `proof-guided-implementation` | `verification-craft`.

**Settled private contracts**: update owning type and migrate every caller exhaustively; show how the ambiguous case becomes unrepresentable; give one concrete success **and** one specific failing input + expected error (e.g. malformed date → invalid format), not “test invalid data”. Stop at the real boundary—no signature contest, matrix paperwork or remote-call policy for in-process type changes.

## 1. First-Principles & Occam's Razor (Pre-Matrix)

- **State space & mirror hazard**: model `(declared inputs, ambient env, concurrency/crash/storage faults, control layer)` over symptom patches; prefer **1 verified mechanism** over stacked `if`/flag epicycles (replace broken `DP`s), checking the **mirror-image hazard** (narrowing cache inputs to fix false reds causes silent false greens). **Occam's razor (*ceteris paribus*)**: every added entity (process, queue, cache, `1`-impl trait/wrapper, knob, state) needs an unmet `FR`/`C` sketch (**Suh Cor. 3**: fuse if `FR`s stay independent)—**never** shave `FR`/`C`, couple independent `FR`s into a god-object, or cut **Rule of 2**/crash/decoupling seams. Disambiguate terms across 2–3 observable models first; cite only verified systems/specs.
- **`FR` vs `C` vs Non-Goals**: `FR` = minimal solution-neutral capabilities (never `DP`s like `"use Redis"`). **`C` = quantitative thresholds (latency/RSS/timeouts), static upper bounds on every loop/queue/pool, upfront `{net, disk, mem, CPU} × {bw, latency}` sketches, compatibility floors and authority bans**—never put thresholds or bans in `FR`s. Pace external input via bounded pull/batches.
- **Before capping payloads for latency**, check if metadata alone decides the hot path; show how payload replacement atomically updates or invalidates decision metadata; fix decision inputs while scaling cold bytes to verify hot work, justifying any remaining dependency.

### Cross-process work only

- **Unknown outcome**: timeout != rollback. Stop auto-replay of unsafe writes; **reconcile original effect with owner before retrying** (keep unresolved pending). A fresh key cannot protect the earlier write.
- **Safe replay**: require stable caller-issued `client_token` per intent; atomically commit caller + token, canonical parameter fingerprint, mutation and recoverable result; serialize concurrent duplicates. Within replay horizon return equivalent result even for late duplicates, reject changed params and never silently treat an expired uncertain request as new.
- **One retry owner**: disable retries at other layers; bound connect time, end-to-end deadline, attempts and work; use a local token budget with capped exponential backoff and jitter. Throttle producers under load; bound queues, expire stale work and shed early by priority rather than amplifying overload.
- Keep liveness independent of overload; ramp cold starts and require exit hysteresis. No cold fallback paths multiplying demand: harden primary or run continuous constant-work failover. See [practice patterns](references/practice-patterns-and-antipatterns.md).

## 2. Axiom 1 — Independence (`FR = [A] DP`)

- **1-to-1 zigzag**: square matrix per level; **Diagonal (uncoupled) > sparse lower-triangular (decoupled, topological build/delivery/runtime order) >> coupled**. Prune needless lower-triangular `x`s (**Suh Cor. 7**: isolate docs/tooling from runtime closures; split control vs batched data planes).
- **Bounded decoupling (`<= 3` retries)**: split `FR`s, redefine `DP`s, add pure data/event seams or move ownership. **Reject passthrough paperwork wrappers** hiding cycles while inflating `I`; if irreducible after `<= 3` tries, record **`Accepted Coupling`**: `(coupled FRs/DPs, modules, rationale, risks, guard tests, refactor trigger)`.
- **Hidden channels, authority & Rule of 2**: audit out-of-import couplings (env/dotfiles, implicit `cwd` → root-anchored paths, OS/SDK drift, shared caches/ports/pasteboards, unleased RAM/disk). Partition modules/agents by **independent action/authority `FR`—never directory (`src/a`, `tests/`)**—declaring **`Non-Responsibility`**, **`Side Effects`**, **`Failure Behavior`** and outer **API Boundaries** (core types non-serializable; `(T, Vec<Error>)` partial outputs on bad user artifacts; crash-prone plugins out-of-process). **Suspension points end critical sections**: actor/task data-race safety does **not** hold multi-step invariants across `await`—keep mutations sync or revalidate versioned state on resume. **Rule of 2**: never combine all 3 of `(untrusted/complex input, memory-unsafe or unencapsulated unsafe, high privilege / no sandbox)` (`unsafe`: small, safe-API-encapsulated, `// SAFETY:`-documented).

## 3. Axiom 2 — Information Axiom (`I -> 0`)

1. **Illegal states unrepresentable**: replace parallel bools/arrays, nullable error bags and denylists with closed sum types (error payload on failure only; orthogonal axes like cache state separate), newtypes, typestates and acyclic codegen.
2. **Caller-first 2-shape sketch**: skip contests on settled mechanical changes (e.g. approved private renames). On open boundaries after `FR <-> DP` decoupling, compare **two distinct caller-facing signatures/ownership shapes** at real call sites—prefer **one state owner**, one canonical path and least caller knowledge; repeated workarounds or a first contradictory witness trigger in-contract redesign against the binding source first; escalate via `spec-workflow` only if the contract itself conflicts.
3. **1-to-1 grounding (`<= 1` page)**: bind every `FR`/`DP` one-to-one to a concrete user/failure scenario + exact code/schema ID (never bare `FR1`/`DP2`/`Slice-3` labels), separating binding `FR`/`C` from revisable `DP` hypotheses (revise immediately on contradiction). Link SSOT files (`cli.rs`) over copied tables; cut multi-page roadmaps to Non-Goals.

## 4. Verification Proportionality

- **Tier 0 (`0` extra proof)**: compiler types, exhaustiveness, acyclic crate graphs, `const` asserts, schema/shell flags.
- **Tier 1 (`proof-guided-implementation`)**: code-grounded obligation proofs + counterexamples on dynamic invariants (e.g. duplicate replay races).
- **Tier 2 (Formal / DST / `SIGKILL` & anomaly loops)**: critical concurrency, consensus, crash/power-loss atomicity, cache invalidation.
