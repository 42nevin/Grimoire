---
name: first-principles-axiomatic-design
description: "Apply First-Principles reduction, canonical domain framing, and MIT Axiomatic Design (Suh Axiom 1 Independence + Axiom 2 Information Axiom, I -> 0) to software architecture, specs, type-driven design, caller-first signature sketching, delivery slicing, multi-agent boundaries, and reviews."
---

# First-Principles Axiomatic Design

Combine **First-Principles state-space reduction** with **Suh Axiom 1 (`FR = [A] DP`) + Axiom 2 (`I -> 0`)** (never Axiom 1 alone). Refs & companions: `references/practice-patterns-and-antipatterns.md` | `proof-guided-implementation` (dynamic invariants) | `verification-harness-design` (M1–M6 harnesses) | `xunit-test-patterns` (oracles/seams/doubles).

## 1. First-Principles Reduction (Pre-Matrix)

- **Deductive state space & mirror check**: model `(declared inputs, ambient env, concurrency/crash paths, control layer)` instead of patching yesterday's symptom; always check the **mirror-image hazard** (e.g., narrowing cache closures to cure false reds causes silent false greens).
- **Canonical domain reframing**: when requests use ad-hoc phrasing, disambiguate the `2–3` candidate CS/domain problem classes (naming the observable separator), map onto established domain/neighboring-field vocabulary (noting where analogies break), and cite **only verified primary systems/papers/specs** (drop unverified citations).
- **Separate `FR` vs `C` vs Non-Goals**: `FR` = minimal solution-neutral functional capabilities; **`C` (Constraints) = all quantitative thresholds, latency/RSS/timeout caps, compatibility floors, and authority bans**—never place thresholds in `FR` rows (they couple to every `DP` and break invertibility).

## 2. Axiom 1 — Independence (`FR = [A] DP`)

- **1-to-1 single-level zigzag**: square matrix per level; **Diagonal (uncoupled) > sparse lower-triangular (decoupled, upper = `0`) >> coupled**. Decoupled triangular order is a **binding contract** for build, delivery slices, and runtime order; actively sever needless lower-triangular `x`s (**Suh Cor. 7**, e.g., isolate docs/tooling from runtime closures).
- **Bounded decoupling (`<= 3` retries)**: split broad `FR`s, redefine `DP`s, insert pure data/event/interface seams, or reassign ownership. **Reject fake paperwork wrappers** that inflate `I`; if irreducible, log **`Accepted Coupling`**: `(coupled FRs/DPs, rationale, modules, risks, guard tests, refactor trigger)`.
- **Hidden channels & authority ownership**: audit out-of-import couplings (env/dotfiles, OS/SDK drift, shared caches/ports/clipboard/GUI focus, unleased RAM/disk). Partition modules/agents by **independent action/authority `FR`—never directory path**—declaring **`Non-Responsibility`** plus public **`Side Effects`** and **`Failure Behavior`**.

## 3. Axiom 2 — Information Axiom (`I -> 0`)

1. **Illegal states unrepresentable**: sum types, newtypes, typestate/capability tokens, and closed allowlists over parallel bools, stringly flags, nullable bags, or denylists.
2. **Caller-first 2-shape sketch**: once `FR <-> DP` holds and before multi-function edits, trace touched subsystems and **sketch 2 distinct candidate shapes** (types/signatures/boundaries) from the caller's POV; pick the shape with **one state owner, one canonical path, and minimal caller knowledge**. If coding requires repeated workarounds around the shape, **scrap and redesign it** (escalate contested forks via `spec-workflow` Arena).
3. **SSOT & Stage-0 (`<= 10 s`)**: single tested CLI driver + `schema_version` artifacts + disk ledger for proofs/leases/falsified paths; fail closed at entry on certs, headroom, `0`-test filters, or `0%/100%` slice anomalies.
4. **Ockham filter (`<= 1`-page spec) & 1-to-1 grounding**: prune any section failing *(current phase? binds scope/contract/oracle/order? non-duplicate? non-future? non-derivable?)*. Use 2-speed routing (attempts 1–2 direct; repeat → isolated probe) + 3-level circuit breakers (per-family, per-SHA, task total) + Delta-Lock re-reviews. Pair every `FR`/`DP` **1-to-1** with a concrete user/failure scenario and exact code/schema identifier (never bare `FR1`/`DP3` codenames).

## 4. Verification Proportionality

- **Tier 0 (Static, 0 extra proof cost)**: stop when proved by types, ownership/exhaustiveness, `const` asserts, visibility, acyclic deps, closed schemas, or build/shell validators.
- **Tier 1 (`proof-guided-implementation`)**: code-grounded informal proofs + counterexamples for dynamic invariants.
- **Tier 2 (Formal / mutation / `SIGKILL` crash tests)**: reserve strictly for algebraic laws, concurrency races, crash atomicity, and cache under-invalidation.
