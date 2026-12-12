---
name: xunit-test-patterns
description: "Apply Gerard Meszaros's xUnit Test Patterns (15 Test Smells, 68 Patterns, Test Doubles, Design-for-Testability) to write, diagnose, and refactor unit, component, and integration tests."
---

# xUnit Test Patterns

Decision-caller over Meszaros's *xUnit Test Patterns*. Refs & companions: `references/test-smells.md` (15 smells + decision trees) | `references/patterns-catalog.md` (68 patterns + 6 refactorings) | `first-principles-axiomatic-design` (coupled SUT / Axiom 2) | `proof-guided-implementation` (universal invariants -> oracle regression tests) | `verification-harness-design` (M1–M6 runner/cache/host layer).

## Non-Negotiable Rules

1. **Smell before edit**: trace Project → Behavior → Code smell via Five Whys (`references/test-smells.md`); **never mask *Erratic* or *Fragile* tests with retries or `sleep`s**.
2. **Pre-coding Explicit Observable Oracle**: declare exact pass/fail return value, persisted state, event, or typed error before coding; ban oracle-less smoke runs, empty-loop asserts, and bare `assertNotNull`/exit-`0` checks. For an uncovered credible behavior change, extend the owning test first where suitable. Observe the intended failure on the pre-fix baseline before fixing, or report why that proof is blocked. Do not force a correct characterization red.
3. **Linear `Single-Condition` `Four-Phase Test`**: `<= 10–15` statements, **zero `if/else/for/try`** in test bodies (*Conditional Test Logic* → *Neverfail Test*); use `Guard Assertion` before dereferences and `Unfinished Test Assertion` on stubs.
4. **Fixtures**: default `Transient Fresh` + `Minimal Fixture`.
   - Varying inputs → `Delegated Setup` + `Creation Method` (`Anonymous` / `Parameterized` / `Named State Reaching`) + `Distinct Generated Value` (`Make Resource Unique` / `Database Sandbox` for *Test Run Wars*) + `Derived Value` / `One Bad Attribute`.
   - Shared preconditions → `Implicit Setup` (`Testcase Class per Fixture`; avoid *General Fixture*).
   - Unavoidable shared store → `Immutable Shared Fixture` or `Delta Assertion`; **ban `Chained Tests`**.
5. **Front Door First**: prefer `State Verification` (`Expected Object` / `Custom` / `Domain Assertion`) over interaction mocks; ban *Sensitive Equality* (`toString()`), *Equality Pollution* (prod `equals()` hacks), and *Assertion Roulette*.
6. **Minimum-coupling Test Doubles**: `Dummy < Stub (Responder/Saboteur, e.g. Virtual Clock for Context Sensitivity) < Spy (async/audit) < Fake (in-memory) < Mock (strict outgoing edge only—avoid Overspecified Software)`. Prefer `Configurable` / `Inner Test Double` over external *Hard-Coded Test Double* (*Mystery Guest*).
7. **DfT & Teardown**:
   - Seams: `Dependency Injection > Dependency Lookup > Test-Specific Subclass >> temporary Test Hook` (never ship *Test Dependency in Production*).
   - Untestable UI/thread/tx hosts → `Extract Testable Component` behind a thin **`Humble Object`** (`Humble Dialog | Executable | Transaction Controller`).
   - Cleanup: `Garbage-Collected` > `Transaction Rollback` / registry **`Automated Teardown`** (never multi-delete `try/finally` where exception 1 leaks remaining items).
   - **Leak detector**: set test connection/resource **pool size = `1`** to surface *Resource Leakage* immediately.
   - Layout: split `Testcase Class per Feature | Fixture`, `Parameterized`/`Data-Driven Test` for matrices, domain `Test Helper` over deep `Testcase Superclass`, fast vs slow `Subset Suites`.
