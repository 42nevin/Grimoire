# Unit, Component & Integration Test Craft (Meszaros xUnit Patterns)

Write, diagnose, and refactor unit, component, and integration tests with Meszaros's xUnit Test Patterns: oracles, fixtures, doubles, teardown, and smell diagnosis. Never mask flakiness with retries or sleeps; wait for observable causal completion.

## 1. Core Unit & Integration Obligations

- **Oracle first & S1 floor.** Enforce the [S1 Floor](../SKILL.md) (no Core/reference duplication). Specify exact return value, persisted state, event, or typed error before coding; non-null or exit zero alone proves too little. Tie numeric/quantized oracles to the owning product budget (e.g., integer step tolerance `<= 1` step, never an arbitrary shared float epsilon). For uncovered changes extend the owning test first where suitable.
- **Distinguishing pairs & bounded sequence tests.** For a new caller, lifetime, cardinality, or representation, add the smallest pair indistinguishable to existing checks yet distinct to the next consumer (asserting the target branch ran). To catch unanticipated cross-feature compositions without a second framework or widening private APIs, add a small fixed-seed deterministic sequence test inside the owning module's existing suite: short legal traces checked against a minimal fact-only model (never duplicating the engine/planner), failing if invalid ops silently skip assertions, printing seed + prefix, and minimizing failures into distinguishing-pair regressions (no random rerolls; keep directed fault and cost tests separate).
- **Four-Phase Test & guard assertions.** Every required case exercises SUT and asserts outcome (keep named subtests and loops that do); never skip assertions or swallow unexpected exceptions. Use a Guard Assertion before dereferencing; fail unfinished tests explicitly.
- **Size-sensitive & diverse legal fixtures.** Preserve logical boundaries; measure real bytes incl. framing for storage claims. Challenge assumed compression or low-diversity generators with reproducible valid inputs (e.g., real digests of distinct deterministic records, per [S1 Floor](../SKILL.md))—repeated fill tests length/content-independent charge rules or finite solid-tile domains, not diverse legal payloads.
- **Isolation.** Fresh minimal fixtures (strip unrelated syntax/config) and unique resources or DB sandboxes for parallel runs; never chain tests. Share immutable data or assert isolated changes from a snapshot (Delta Assertion); review snapshot diffs line-by-line (no blind refreshes); never share snapshots across distinct integration scenarios in loops or multiply E2E suites across orthogonal flags belonging to owning-layer unit tests.
- **Front Door First.** Concentrate tests on stable subsystem boundaries via one signature-insulating `check(fixture, expected)` helper to prevent call-site churn on internal refactors. Assert diagnostic domain values, not `toString()`, production equality hacks, or internal calls; never silence non-crashing bugs with `ignore`/skip (pin fallback with `FIXME` so fix flips visibly); use 1-to-1 branch hit marks pairing corner cases with canonical tests. Inject clock or Stub (Responder supplies data, Saboteur raises errors); spy on async outputs; mock contractual interactions only. Extract logic from UI, thread, or transaction hosts into a testable component behind a thin Humble Object. Never ship test deps.
- **Teardown.** Roll back covered writes or register cleanup on acquisition; run every cleanup even if one fails, reporting errors without masking original failure. For overlapping checkouts supply capacity for all and verify every lease returned after completion; for serial leaks test a one-slot pool and re-checkout after release is due.

## 2. Test Smells Diagnostic Callers

### Erratic (Flaky) Decision Tree
1. **Concurrent runners only?** → *Test Run War* → `Database Sandbox` / `Make Resource Unique` (`Distinct Generated Value`) / [harness M4](../references/harness.md) leases.
2. **Run 1 green, Run 2+ red?** → *Unrepeatable Test* → `Fresh Fixture` + `Fake`, or `Transaction Rollback` / `Automated Teardown` + `Distinct Generated Value`.
3. **Alone vs suite**: fails alone/passes in suite → *Lonely Test* (*Chained Tests*) → `Fresh Fixture`; passes alone/fails in suite → *Interacting Tests* → kill shared mutable state/singletons.
4. **Machine A vs B?** → *Resource Optimism* → `In-line` / `Setup External Resource` / `Stub` (or [harness M1/M2](../references/harness.md)).
5. **Degrades over N runs?** → suspect *Resource Leakage*. Trace checkouts and returns; try one slot only for serial reuse. Concurrent demand can exhaust a leak-free pool.
6. **Random even isolated?** → *Nondeterministic Test* → fixed boundary seeds, Virtual Clock `Stub`, sync `Humble Executable`, order-insensitive asserts, [harness M4](../references/harness.md) causal waits.

### Fragile Decision Tree
1. **Compile/selector break** (*Interface Sensitivity*) → `Subcutaneous Test`, `Creation Method`, API encapsulation.
2. **Post-refactor break** (*Behavior Sensitivity*) → `Creation Method`; mock break (*Overspecified Software*) → `Front Door First` (`State Verification` / `Fake`) or `first-principles-axiomatic-design`; `toString()` break (*Sensitive Equality*) → `Expected Object` / `Custom Assertion`.
3. **Shared seed/`setUp` break** (*Data Sensitivity / Fragile Fixture*) → `Minimal` + `Fresh Fixture` or `Delta Assertion`.
4. **Clock/date/env break** (*Context Sensitivity*) → environmental `Test Stub`.

### 15 Smells → Remedies
- **Code**: *Obscure Test* (*Eager, Mystery Guest, General Fixture, Irrelevant Info, Hard-Coded Data, Indirect*) → `Minimal Fixture, Creation Method, Expected Object, Derived Value, In-line Resource` | *Conditional Test Logic* → `Guard Assertion, Parameterized Test, Stub, Automated Teardown` | *Hard-to-Test Code* → `DI, Humble Object, Test-Specific Subclass` | *Test Code Duplication* → `Creation/Custom Assertion, Parameterized, Test Helper` | *Test Logic in Production* (*Test Hook, Equality Pollution*) → `DI, Custom Comparator`.
- **Behavior**: *Assertion Roulette* → `Single-Condition, Expected Object, Assertion Message` | *Erratic* → Erratic tree | *Fragile* → Fragile tree | *Frequent Debugging* → fine-grained unit tests + `Diagnostic Assertion` | *Manual Intervention* → `Self-Checking Test, Saboteur Stub` | *Slow Tests* → in-memory `Fake, Minimal Fixture, Humble Executable, Subset Suites`.
- **Project**: *Buggy Tests* → assert every required case + test `Custom Assertions` | *Devs Not Writing Tests* → `TDD, Humble Object, Test Helpers` | *High Maintenance Cost* → `Creation/Verification Methods`, drop overspecified Mocks | *Production Bugs* (*Neverfail, Lost Test*) → `Saboteur Stub, Spy/Mock, Test Discovery, Unfinished Test Assertion`, `proof-guided-implementation`.

## 3. Pattern Callers, Doubles & Six Canonical Refactorings

- **Structure**: `Four-Phase Test`, `Simple Success Test`, `Expected Exception Test`, `Constructor Test`, `Dependency Initialization Test`, `Guard Assertion`, `Assertion Message`, `Unfinished Test Assertion`.
- **Fixture**: `Transient Fresh` + `Minimal Fixture` (default) | `Immutable Shared Fixture` (read-only ref data) | ban mutable `Shared Fixture`, `Standard Fixture`, `Chained Tests`.
- **Setup**: `Delegated Setup` + `Creation Method` (`Anonymous | Parameterized | Named State Reaching | Attachment`; name state-reaching helpers for the state attained) | `Implicit Setup` (`Testcase Class per Fixture`) | `In-line Setup` (`<= 3` lines) | ban mutating `Suite Fixture Setup` / `Setup Decorator`.
- **Values**: `Derived Value` (expectation from inputs), `One Bad Attribute` (one invalid field), `Distinct Generated Value`, `Symbolic Constant` / `Self-Describing Value`, `Dummy Object`.
- **Verify**: `State Verification` (`Expected Object | Fuzzy Equality | Custom/Domain/Diagnostic Assertion | Verification Method`) | `Delta Assertion` | `Behavior Verification` (`Spy` vs `Mock`) | `Back Door Manipulation` (last resort).
- **Teardown**: `Garbage-Collected` > `Transaction Rollback` / `Automated Teardown` (`TestObjectRegistry`, attempt each deletion and report errors) > `Table Truncation` (isolated `Database Sandbox` only).
- **DfT**: `Dependency Injection` (`Constructor | Setter | Parameter`) > `Dependency Lookup` > `Humble Object` (`Dialog | Executable | Transaction Controller | Container Adapter`) > `Test-Specific Subclass` >> temporary `Test Hook`.
- **Suites**: `Layer` / `Subcutaneous Test` (exercise application logic just below the UI), `Testcase Class per Class | Feature | Fixture`, `Parameterized` / `Data-Driven Test`, `Test Helper` (`Object Mother`) over `Testcase Superclass`, `Test Discovery`, `Subset Test Suite`.
- **Doubles**: `Configurable` / `Inner Test Double` over `Hard-Coded`. `Self Shunt`: the test implements the dependency and passes itself in. `Pseudo-Object`: unimplemented methods throw `UnsupportedOperation`; override only those needed. `Entity Chain Snipping`: stop a deep fixture graph with a Dummy or Stub.
- **Six Canonical Refactorings**: (1) `Extract Testable Component` → sync core + `Humble Object`; (2) `In-line Resource` → kills *Mystery Guest*; (3) `Setup External Resource` → kills *Resource Optimism*; (4) `Make Resource Unique` (`Distinct Generated Value`) → kills *Unrepeatable* & *Test Run Wars*; (5) `Minimize Data` → `Minimal Fixture`; (6) `Replace Dependency with Test Double`.

Route coupled production boundaries → `first-principles-axiomatic-design`, universal dynamic invariants → `proof-guided-implementation`, runner/cache/CI/host/DST/soak issues → [references/harness.md](../references/harness.md).
