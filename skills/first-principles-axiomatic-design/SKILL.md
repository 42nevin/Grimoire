---
name: first-principles-axiomatic-design
description: Apply First-Principles reasoning together with MIT Axiomatic Design (Nam Pyo Suh's Independence Axiom and Information Axiom, I -> 0) to software architecture, specifications, type-driven design, delivery slicing, multi-agent workflow boundaries, and design reviews. Use when decomposing complex requirements, eliminating hidden couplings, making illegal states unrepresentable at compile or schema time, auditing specs or systems for structural drift, or ascending from post-mortem symptom fixes to deductive invariants.
---

# First-Principles Axiomatic Design

Combine **First-Principles reasoning** (reducing a problem to its irreducible causal invariants) with **MIT Axiomatic Design** (Nam Pyo Suh's **Axiom 1: Independence** and **Axiom 2: Information**) to architect software systems, specifications, type models, and operational workflows whose failure modes are eliminated structurally rather than managed by discipline.

First Principles without Axiomatic Design stays abstract and unverified; Axiomatic Design without First Principles produces neat matrices over legacy assumptions and surface symptoms. Used together, they form a closed engineering calculus: First Principles discovers the minimal irreducible problem, Axiom 1 structures independent solutions, and Axiom 2 drives the probability of failure toward zero ($I \to 0$).

Load the companion reference and related skills as needed:
- `references/practice-patterns-and-antipatterns.md`: Concrete before/after engineering patterns, software translations of Suh's corollaries, field-observed anti-patterns, and the pre-approval audit rubric.
- `proof-guided-implementation`: Applies downstream during implementation and review to prove non-trivial dynamic invariants from actual code and hunt for counterexamples (occupying the middle tier between static compiler guarantees and machine-checked formal verification).
- `verification-harness-design`: Specializes these principles to build/test/qualification pipelines, incremental caches, cross-worktree/OS/VM isolation, and autonomous verification control loops (six orthogonal harness failure axes M1–M6).
- `xunit-test-patterns`: Applies when translating decoupled `FR`/`DP` boundaries and Design-for-Testability seams into individual automated unit/component/integration tests, fixtures, and Test Doubles, or refactoring flaky/fragile test suites.

## 1. First-Principles Reduction (Before Drawing Any Matrix)

Never start a design or post-mortem fix by patching yesterday's symptoms or copying an existing module layout.

1. **Ascend from induction to deduction**:
   - Post-mortem rules induced directly from past incidents ("strip this env var", "isolate this cache file", "reorder this one slow test") only guard against what already happened.
   - Instead, model the **entire state space** of the subsystem—its declared inputs, implicit ambient channels, concurrency/failure trajectories, and representation/control boundaries—and derive the general laws whose violation generates both observed *and unseen* failure classes.
   - Always check the **mirror-image failure**: fixing false negatives/waste (e.g., narrowing a cache closure) routinely introduces silent false positives (under-invalidation) unless soundness is designed as a first-class axis.
2. **Strip requirements to irreducible Functional Requirements (`FR`)**:
   - Ask: *"What must the system do if we forgot how it is currently built?"*
   - Eliminate solution-shaped pseudo-FRs (e.g., "use Redis cache" is a `DP`, not an `FR`; "bound read latency" is a Constraint `C`, not an `FR`).
3. **Separate Constraints (`C`) and Non-Goals from `FR`s**:
   - Quantitative bounds, thresholds, resource ceilings, compatibility floors, and authority prohibitions (e.g., peak RSS ceiling, startup latency limit, read-only execution boundary, zero network access) are **Constraints (`C`)**, NOT `FR`s.
   - Treating a threshold as an `FR` pollutes the design matrix with un-invertible rows that couple to every `DP`. Constraints narrow the acceptable **Design Range** across all `DP`s simultaneously.

## 2. Axiom 1 — The Independence Axiom in Software Practice

> Maintain the independence of functional requirements (`FR`s). At any single level of the hierarchy, map $FR_i \leftrightarrow DP_i$ 1-to-1 so that each `FR` can be satisfied and adjusted without breaking others.

$$\mathbf{FR} = [A]\,\mathbf{DP}$$

- **Uncoupled (diagonal $[A]$)**: Ideal. Every `DP` affects only its paired `FR`; modules, tests, and delivery slices can change in any order.
- **Decoupled (lower-triangular $[A]$, all upper-diagonal entries `0`)**: Acceptable **if and only if** design, build, delivery slicing, and runtime execution strictly follow the triangular order (upstream `DP`s settled before downstream `DP`s). Reversing the order turns a decoupled design into a coupled rework loop.
- **Coupled (non-zero upper-diagonal `x` entries)**: Structurally defective. Run up to **3 structural decoupling retries** before accepting coupling: (1) split overly broad `FR`s, (2) redefine `DP`s, (3) introduce explicit interfaces, events, adapters, or pure data boundaries, (4) reassign responsibilities across modules. Record what changed and why per retry.
- **Reject fake decoupling & record `Accepted Coupling` honestly**: Never split modules into meaningless paperwork wrappers merely to make a matrix look diagonal (that violates Ockham's razor and inflates Axiom 2 `I`). If coupling remains genuinely irreducible after retries, record an explicit **`Accepted Coupling`** entry specifying: coupled `FR`s/`DP`s, rationale, affected modules, explicit risks, required guard tests, and the concrete future trigger that would justify refactoring.

### Field-Tested Axiom 1 Practices

- **Zigzag cleanly, one level at a time**: Decompose $FR \to DP \to FR_{i.j} \to DP_{i.j}$ strictly one level per matrix. Never mix system-wide architectural goals with low-level helper flags in the same table.
- **Sparsify lower-triangular `x` couplings (Suh Corollary 7)**: Do not settle lazily for a dense lower-triangular matrix. Every lower-triangular `x` is still a propagation path for cache invalidation, merge conflicts, and cognitive load—actively sever unnecessary downstream dependencies (for example, keep documentation guards out of compiled runtime dependency closures).
- **Hunt hidden ambient and runtime couplings**: In software, the worst upper-diagonal `x`s rarely appear in static import graphs. Audit implicit channels: ambient environment inheritance, user dotfiles, OS/SDK versions, shared mutable caches with absolute paths, global GUI/clipboard/port namespaces, and unleased physical RAM/disk contention.
- **Split ownership by action/authority (`FR`), not by directory path, and state explicit `Non-Responsibility`**: Dividing modules or agent roles by folder ("role A owns `docs/`, role B owns `artifacts/`") creates artificial coupling whenever two independent authorities need to read shared files. Partition by **irreducible authority** (read-only mapping vs. source mutation vs. deterministic gate execution/sign-off vs. isolated root-cause investigation vs. adversarial review), and name each module's explicit **`Non-Responsibility`** plus every public interface's **`Side Effects`** and **`Failure Behavior`** so scope cannot creep across boundaries.

## 3. Axiom 2 — The Information Axiom ($I \to 0$) in Software Practice

> Among designs that satisfy Axiom 1, minimize Information Content:
> $$I = \sum_i \log_2\!\left(\frac{1}{p_i}\right), \qquad p_i = \frac{\text{Common Range}_i}{\text{System Range}_i}$$

Most engineering teams stop at Axiom 1 and ignore Axiom 2. In software, **Design Range** is the set of valid states/behaviors permitted by the contract, and **System Range** is the set of states/behaviors that the code, types, APIs, scripts, and workflows can actually produce. Driving $I \to 0$ ($p_i \to 1$) means **shrinking the System Range until $\text{System Range} \subseteq \text{Design Range}$**—never relying on humans or agents to "remember conventions" or "be careful".

### Six Structural Levers for $I \to 0$

1. **Make illegal states unrepresentable at compile or schema time**:
   - Replace parallel booleans (`is_ready`, `is_failed`, `result: Option<T>`), stringly-typed identifiers, nullable option bags, and denylists with algebraic sum types (enums/tagged unions), newtypes, typestate/capability tokens, and closed positive allowlist schemas.
   - Any invalid state ruled out statically shrinks the System Range permanently at zero runtime cost.
2. **Eliminate dual-representation state (Single Source of Truth)**:
   - Every duplicate mutable copy of the same fact creates a drift surface where $p$ decays over edits and handoffs:
     - *Data*: derive cached/indexed views from one authoritative representation instead of keeping two mutable structures in sync manually.
     - *Contracts vs. execution*: replace prose runbooks + hand-written ad-hoc shell wrappers with one version-controlled, tested executable driver and explicit `schema_version` on all machine artifacts.
     - *Session memory vs. state*: externalize completed proofs, leases, and falsified paths into a machine-readable ledger on disk so context truncation or handoffs cannot resurrect dead ends or duplicate work.
3. **Fail closed at the cheapest boundary**:
   - When an invalid state cannot be eliminated at compile time (runtime environment, external credentials/certificates, disk/RAM headroom, invalid test filters matching 0 tests, incremental slice checks hitting 0 or 100% of stages), narrow the System Range in a `< 10 s` fail-closed preflight rather than discovering invalidity deep into an expensive run.
4. **Minimize cognitive and communication entropy (Ockham's razor filter)**:
   - Keep boundary specifications compact ($\le 1$ page of invariants, `FR ↔ DP` matrix, constraints, and acceptance criteria) so contradictions have nowhere to hide.
   - Run a **5-question Ockham's razor filter** on every newly added spec section: *(1) Does it serve the current phase? (2) Does it confirm intent, bound a contract/oracle/proof/order, or reduce coupling? (3) Is it repeated elsewhere? (4) Is it future scope ("nice to have" / "later") that belongs in Non-Goals or a Parking Lot? (5) Can it be derived reliably from an existing source of truth?* Delete, merge, or defer anything that fails.
   - Keep failure handoffs and review rounds bounded: transmit the exact failing command, exit code, minimal verbatim error slice, and pointer to full logs—never multi-kilobyte raw log dumps—and lock follow-up review rounds strictly to prior blocking closures and delta regressions.
5. **Bound iterative control loops with orthogonal circuit-breakers**:
   - When an iterative repair/verification loop runs without structural bounds, $I$ explodes via silent retry thrashing. Use **two-speed routing** (fast direct repair for simple in-contract defects, immediate switch to isolated root-cause investigation when a failure family repeats) plus orthogonal caps across failure-family, single-revision, and total task budget.
6. **Ground abstractions 1-to-1 in concrete scenarios**:
   - Never author specs, reviews, or architectural explanations using bare internal codenames (`FR1`, `DP3`, slice IDs, type names) detached from concrete behavior, and never hide exact technical identifiers behind vague prose.
   - Pair every concrete real-world scenario or failure story **1-to-1** with its formal `FR`/`DP` concept and exact code/schema artifact. An `FR`/`DP` without a concrete scenario is speculative bloat; a real scenario without a structural `DP` is an uncovered defect.

## 4. Verification Proportionality Boundary

Axiom 2 applies to verification effort itself: adding redundant formal machinery for properties already proved statically increases maintenance information content without shrinking the System Range.

- **Stop at static/structural proof** whenever the property is already guaranteed by:
  - the type system, ownership/borrow checking, or pattern exhaustiveness;
  - `const` assertions, module visibility boundaries, or acyclic dependency graphs;
  - closed schemas, compiler/linker flags, shell strict modes (`set -euo pipefail`), or build-time validators.
- **Use code-grounded informal proofs (`proof-guided-implementation`) as the middle tier** for non-trivial dynamic invariants that do not justify full machine-checked formal tooling, and **reserve formal verification, model checking, mutation testing, or adversarial stress proofs** strictly for high-stakes dynamic invariants beyond static guarantees:
  - semantic or algebraic laws (round-trip, idempotence, commutativity, monotonicity);
  - multi-step state-transition and concurrency/interleaving invariants;
  - distributed or cross-process protocol and crash-atomicity guarantees under `SIGKILL`;
  - soundness of caching/invalidation closures (proving no build-affecting edit causes a false green).

## 5. Step-by-Step Design & Review Protocol

1. **Reduce from first principles**: Define the system state space, list concrete user/failure scenarios, extract minimal independent `FR`s, and move all thresholds/limits/prohibitions into Constraints (`C`) and Non-Goals.
2. **Build and audit the `FR ↔ DP` matrix (Axiom 1)**: Map 1-to-1 at a single level of abstraction. Hunt hidden ambient, wildcard, runtime, and ownership couplings; eliminate all upper-diagonal `x`s; sparsify lower-triangular `x`s (Corollary 7); align execution/delivery order with the lower triangle.
3. **Shrink System Range into Design Range (Axiom 2, $I \to 0$)**: Convert runtime invariants into static types/schemas, delete dual-representation state, hoist runtime preconditions to fail-closed Stage-0 entry guards, and externalize long-horizon state.
4. **Run the deductive inversion check**: Ask what unseen *mirror-image* failures (false greens, silent hangs, crash orphans, multi-revision livelocks) could arise from the chosen `DP`s. For build/test/qualification harnesses, pair this step with the domain-specific `verification-harness-design` skill.
5. **Verify proportionally and ground the output**: Place static guarantees in types/schemas/build checks, target dynamic proofs solely at non-trivial invariants, and present every design decision as a 1-to-1 mapping of **Concrete Scenario ↔ Formal `FR`/`DP` ↔ Exact Code/Schema Boundary**.
