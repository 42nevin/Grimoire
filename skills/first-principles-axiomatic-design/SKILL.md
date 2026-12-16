---
name: first-principles-axiomatic-design
description: "Apply first principles and Suh's Axiomatic Design to architecture, specs, type design, caller-facing APIs, delivery order and authority boundaries."
---

# First-Principles Axiomatic Design

Combine **First-Principles state-space reduction** with **Suh Axiom 1 (`FR = [A] DP`) + Axiom 2 (`I -> 0`)** (never Axiom 1 alone). Refs & companions: `references/practice-patterns-and-antipatterns.md` | `proof-guided-implementation` (dynamic invariants) | `verification-harness-design` (M1–M6 harnesses) | `xunit-test-patterns` (oracles/seams/doubles).

## 1. First-Principles Reduction (Pre-Matrix)

- **Deductive state space & mirror check**: model `(declared inputs, ambient env, concurrency/crash paths, control layer)` instead of patching yesterday's symptom; always check the **mirror-image hazard** (e.g., narrowing cache closures to cure false reds causes silent false greens).
- **Canonical framing**: for ambiguous requests, distinguish 2–3 plausible domain models by observable differences. Use established terms, note where analogies break and cite only verified primary systems, papers or specs.
- **Separate `FR` vs `C` vs Non-Goals**: `FR` = minimal solution-neutral functional capabilities; **`C` (Constraints) = all quantitative thresholds, latency/RSS/timeout caps, compatibility floors, and authority bans**—never place thresholds in `FR` rows (they couple to every `DP` and break invertibility).

## 2. Axiom 1 — Independence (`FR = [A] DP`)

- **1-to-1 single-level zigzag**: square matrix per level; **Diagonal (uncoupled) > sparse lower-triangular (decoupled, upper = `0`) >> coupled**. Respect triangular dependencies where they apply (build, delivery or runtime); actively sever needless lower-triangular `x`s (**Suh Cor. 7**, e.g., isolate docs/tooling from runtime closures).
- **Bounded decoupling (`<= 3` retries)**: split broad `FR`s, redefine `DP`s, insert pure data/event/interface seams, or reassign ownership. **Reject fake paperwork wrappers** that inflate `I`; if irreducible, log **`Accepted Coupling`**: `(coupled FRs/DPs, rationale, modules, risks, guard tests, refactor trigger)`.
- **Hidden channels & authority ownership**: audit out-of-import couplings (env/dotfiles, OS/SDK drift, shared caches/ports/clipboard/GUI focus, unleased RAM/disk). Partition modules/agents by **independent action/authority `FR`—never directory path**—declaring **`Non-Responsibility`** plus public **`Side Effects`** and **`Failure Behavior`**.

## 3. Axiom 2 — Information Axiom (`I -> 0`)

1. **Make illegal states unrepresentable**: among independent designs, maximize the probability of meeting the design range. Prefer sum types, newtypes, typestate/capability tokens and closed allowlists to parallel flags, nullable bags or denylists.
2. **Caller-first alternatives**: a settled rename needs no contest. For an open boundary, establish `FR <-> DP` independence, then trace affected callers and sketch two distinct signatures or ownership models before coding. Compare their call sites: prefer **one authority per mutable state**, one canonical path and least caller knowledge. Repeated workarounds mean redesign, not more wrappers. For formal rulings, `spec-workflow` governs tier, independent review and promotion.
3. **Ground the contract**: pair each `FR`/`DP` 1-to-1 with a concrete user or failure scenario and exact code/schema identifier, never bare labels. Keep the boundary spec `<= 1` page separating binding user goals/constraints (`FR`/`C`) from revisable implementation hypotheses (`DP`s—revisable immediately if reality contradicts them). Link to authoritative definitions instead of copying them; defer future work.

## 4. Verification Proportionality

- **Tier 0 (Static, 0 extra proof cost)**: stop when proved by types, ownership/exhaustiveness, `const` asserts, visibility, acyclic deps, closed schemas, or build/shell validators.
- **Tier 1 (`proof-guided-implementation`)**: code-grounded informal proofs + counterexamples for dynamic invariants.
- **Tier 2 (Formal / mutation / `SIGKILL` crash tests)**: reserve strictly for algebraic laws, concurrency races, crash atomicity, and cache under-invalidation.
