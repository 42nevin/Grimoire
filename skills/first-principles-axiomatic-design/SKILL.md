---
name: first-principles-axiomatic-design
description: "Apply first principles and Suh's Axiomatic Design to architecture, specs, type design, caller-facing APIs, delivery order and authority boundaries."
---

# First-Principles Axiomatic Design

Combine **First-Principles state-space reduction** with **Suh Axiom 1 (`FR = [A] DP`) + Axiom 2 (`I -> 0`)** (never Axiom 1 alone). Refs & companions: `references/practice-patterns-and-antipatterns.md` | `proof-guided-implementation` (dynamic invariants) | `verification-harness-design` (M1–M6 harnesses) | `xunit-test-patterns` (oracles/seams/doubles).

## 1. First-Principles Reduction (Pre-Matrix)

- **Deductive state space & mirror check**: model `(declared inputs, ambient env, concurrency/crash/storage-fault paths, control layer)` instead of patching yesterday's symptom; always check the **mirror-image hazard** (e.g., narrowing cache closures to cure false reds causes silent false greens).
- **Canonical framing**: for ambiguous requests, distinguish 2–3 plausible domain models by observable differences. Use established terms, note where analogies break and cite only verified primary systems, papers or specs.
- **Separate `FR` vs `C` vs Non-Goals**: `FR` = minimal solution-neutral functional capabilities; **`C` (Constraints) = all quantitative thresholds, latency/RSS/timeout caps, explicit static upper bounds on every loop/queue/memory pool, upfront 4-resource `{network, disk, memory, CPU} × {bandwidth, latency}` back-of-the-envelope sketches, compatibility floors, and authority bans**—never place thresholds in `FR` rows (they couple to every `DP` and break invertibility). Pace external events via bounded pull/batching so control flow and work-per-tick stay bounded.

## 2. Axiom 1 — Independence (`FR = [A] DP`)

- **1-to-1 single-level zigzag**: square matrix per level; **Diagonal (uncoupled) > sparse lower-triangular (decoupled, upper = `0`) >> coupled**. Respect triangular dependencies where they apply (build, delivery or runtime); actively sever needless lower-triangular `x`s (**Suh Cor. 7**, e.g., isolate docs/tooling from runtime closures; separate control plane from batched data plane).
- **Bounded decoupling (`<= 3` retries)**: split broad `FR`s, redefine `DP`s, insert pure data/event/interface seams, or reassign ownership. **Reject fake paperwork wrappers** that inflate `I`; if irreducible, log **`Accepted Coupling`**: `(coupled FRs/DPs, rationale, modules, risks, guard tests, refactor trigger)`.
- **Hidden channels, authority & Rule of 2**: audit out-of-import couplings (env/dotfiles, implicit process `cwd` in multi-workspace services—require anchored path witnesses—OS/SDK drift, shared caches/ports/clipboard/GUI focus, unleased RAM/disk). Partition modules/agents by **independent action/authority `FR`—never directory path**—declaring explicit **API Boundaries** vs. internal data-oriented engines (treating public surface expansion and new cross-component re-exports/dependencies as architectural changes, keeping internal domain types non-serializable by translating at transport adapters, returning `(T, Vec<Error>)` partial outputs on broken user input, and isolating crash-prone plugins out-of-process), **`Non-Responsibility`**, **`Side Effects`**, and **`Failure Behavior`**. Enforce the **Rule of 2**: no component may combine all three of `(untrustworthy/complex-grammar input, memory-unsafe language or unencapsulated unsafe, high privilege / unsandboxed process)`—drop at least one via memory-safe implementation (with minimal, safe-API-encapsulated, `// SAFETY:`-justified `unsafe`), sandboxed low-privilege normalization into structured IPC types, or cryptographic provenance.

## 3. Axiom 2 — Information Axiom (`I -> 0`)

1. **Make illegal states unrepresentable**: among independent designs, maximize the probability of meeting the design range. Prefer sum types (including closed event-loop enums over open callback dispatch), newtypes, typestate/capability tokens and closed allowlists to parallel flags, parallel arrays, nullable bags or denylists; keep code generators free of self-bootstrapping cycles.
2. **Caller-first alternatives**: a settled rename needs no contest. For an open boundary, establish `FR <-> DP` independence, then trace affected callers and sketch two distinct signatures or ownership models before coding. Compare their call sites: prefer **one authority per mutable state**, one canonical path and least caller knowledge. Repeated workarounds mean redesign, not more wrappers. For formal rulings, `spec-workflow` governs tier, independent review and promotion.
3. **Ground the contract**: pair each `FR`/`DP` 1-to-1 with a concrete user or failure scenario and exact code/schema identifier, never bare labels. Keep the boundary spec `<= 1` page: current scope, contract, oracle and order. Link to authoritative definitions instead of copying them; defer future work.

## 4. Verification Proportionality

- **Tier 0 (Static, 0 extra proof cost)**: stop when proved by types, ownership/exhaustiveness, `const` asserts, visibility, acyclic deps, closed schemas, or build/shell validators.
- **Tier 1 (`proof-guided-implementation`)**: code-grounded informal proofs + counterexamples for dynamic invariants.
- **Tier 2 (Formal / DST / `SIGKILL` & anomaly fault loops)**: reserve strictly for algebraic laws, concurrency races, crash/power-loss atomicity, OOM/I/O fault recovery, and cache under-invalidation.
