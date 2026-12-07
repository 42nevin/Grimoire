---
name: first-principles-axiomatic-design
description: Apply First-Principles reduction and MIT Axiomatic Design (Suh Axiom 1 Independence + Axiom 2 Information Axiom, I -> 0) to software architecture, specs, type-driven design, delivery slicing, multi-agent boundaries, and reviews. Use to decompose requirements, eliminate hidden couplings, make illegal states unrepresentable, stop dual-state drift, or ascend from symptom patches to deductive invariants.
---

# First-Principles Axiomatic Design

Combine **First-Principles reduction** (find irreducible invariants before proposing structure) with **Suh Axiom 1 + Axiom 2 (`I -> 0`)**. Never apply Axiom 1 alone.

**References & companion skills** (load only when needed):
- `references/practice-patterns-and-antipatterns.md`: Anti-pattern table, Suh corollaries shorthand, pre-approval checklist.
- `proof-guided-implementation`: Code-grounded informal proofs & counterexample hunting (middle tier between static types and formal methods).
- `verification-harness-design`: Specializes these axioms to build/test/cache/VM harnesses & agent verification loops (M1–M6).
- `xunit-test-patterns`: Translates decoupled boundaries & DfT seams into oracle-backed unit/integration tests and Test Doubles.

## 1. First-Principles Reduction (Pre-Matrix)

- **Ascend from induction to deduction**: Never stop at patching yesterday's symptom. Model the full state space (declared inputs, ambient world, concurrency/crash paths, representation/control layer) and check the **mirror-image failure** (e.g., narrowing cache closures to fix false reds can create silent false greens).
- **Separate `FR` vs `C` vs Non-Goals**:
  - `FR` = minimal independent functional capabilities (never solution-shaped, e.g., "use Redis" is a `DP`).
  - `C` (Constraints) = **all quantitative thresholds, ceilings, compatibility floors, and authority prohibitions** (latency/RSS caps, timeouts, read-only rules). NEVER put thresholds in `FR` rows—they couple to every `DP` and destroy matrix invertibility.

## 2. Axiom 1 — Independence (`FR = [A] DP`)

- **Single-level 1-to-1 zigzag**: One abstraction level per square matrix (`FR -> DP -> FR_i.j -> DP_i.j`).
- **Matrix hygiene**: Diagonal (uncoupled) > sparse lower-triangular (decoupled, upper-diagonal = `0`) >> coupled (non-zero upper-diagonal `x`).
  - In a **decoupled** design, triangular order is a **binding contract** for build, delivery slices, and runtime order; reversing it re-introduces coupled rework.
  - **Sparsify lower-triangular `x`s (Suh Cor. 7)**: Actively sever needless downstream links (e.g., isolate docs/tooling from compiled runtime closures).
- **Coupling retry & honest acceptance**: On coupled `[A]`, run **<= 3 structural retries**: (1) split broad `FR`s, (2) redefine `DP`s, (3) insert interfaces/events/adapters/pure data boundaries, (4) reassign responsibilities.
  - **Reject fake decoupling**: Never invent paperwork wrapper modules just to look diagonal (inflates Axiom 2 `I`).
  - If coupling remains irreducible, log explicit **`Accepted Coupling`**: `(coupled FRs/DPs, rationale, affected modules, risks, required guard tests, future refactor trigger)`.
- **Hunt hidden couplings**: Audit implicit channels outside the import graph—env inheritance, dotfiles, OS/SDK drift, non-relocatable shared caches, global GUI/clipboard/port namespaces, unleased RAM/disk.
- **Ownership by action/authority `FR`, NEVER directory path**: Partition modules/agents by independent authority (read-only mapping vs. source mutation vs. gate execution/sign-off vs. isolated root-cause probing vs. adversarial review). State each module's explicit **`Non-Responsibility`** and each public interface's **`Side Effects`** and **`Failure Behavior`**.

## 3. Axiom 2 — Information Axiom (`I = sum log2(1/p_i) -> 0`)

Shrink `System Range` into `Design Range` structurally—never rely on humans/agents "remembering conventions":

1. **Compile/schema-time illegal-state elimination**: Replace parallel booleans, stringly-typed flags, nullable bags, and denylists with sum types, newtypes, typestate/capability tokens, and closed allowlists.
2. **Zero dual-representation drift (Single Source of Truth)**: Derive views from one owner; collapse prose runbooks + ad-hoc wrappers into one tested CLI driver + `schema_version` artifacts; externalize proofs/leases/falsified paths to a disk ledger so context truncation never resurrects dead ends.
3. **Stage-0 fail-closed narrowing (`<= 10 s`)**: Catch invalid runtime state (certs, headroom, 0-test filters, 0% or 100% slice invalidation) at entry, not deep into expensive runs.
4. **Low cognitive/context entropy (5-question Ockham filter)**: Keep boundary specs `<= 1 page`. Drop, merge, or move to Non-Goals/Parking Lot any added section that fails: *(1) serves current phase? (2) confirms scope, binds contract/oracle/proof/order, or reduces coupling? (3) duplicated elsewhere? (4) future scope ("nice to have"/"later")? (5) derivable from an authoritative source?* Keep failure handoffs to minimal verbatim slices + log pointers; lock re-reviews to prior blockers + delta regressions.
5. **Bounded control loops**: Use **two-speed routing** (fast direct fix on attempts 1–2; mandatory isolated root-cause probe on repeat) + orthogonal 3-level circuit-breakers (per-family, per-revision, task-level total).
6. **1-to-1 Scenario <-> Model <-> Code grounding**: Never communicate or review with bare codenames (`FR1`, `DP3`, slice IDs, type names), and never hide exact identifiers in vague prose. Every `FR`/`DP` pairs 1-to-1 with a concrete user/failure scenario and exact code/schema boundary.

## 4. Verification Proportionality Boundary

- **Static/structural proof (0 formal-verification overhead)**: Stop here for properties already proved by types, ownership/exhaustiveness, `const` assertions, visibility, acyclic dep-graphs, closed schemas, compiler/shell flags, or build validators.
- **Middle tier (`proof-guided-implementation`)**: Code-grounded informal proofs + counterexample hunting for non-trivial dynamic invariants that do not justify machine-checked provers.
- **Formal / mutation / crash-injection proofs**: Reserve strictly for high-stakes semantic/algebraic laws, concurrency/state-transition races, crash-atomicity under `SIGKILL`, and cache under-invalidation soundness.

## 5. Execution Sequence

Reduce state space + isolate `C`/Non-Goals -> 1-to-1 `FR <-> DP` matrix (`<= 3` retries or `Accepted Coupling`, Cor. 7) -> `I -> 0` (types/schemas, SSOT, Stage-0, Ockham) -> mirror-image check (`verification-harness-design`) -> Verification Proportionality (`proof-guided-implementation` / `xunit-test-patterns`) -> 1-to-1 **Scenario <-> `FR`/`DP` <-> Code**.
