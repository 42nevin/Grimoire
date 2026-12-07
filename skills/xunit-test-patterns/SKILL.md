---
name: xunit-test-patterns
description: Apply Gerard Meszaros's xUnit Test Patterns (15 Test Smells, 68 Patterns, Test Doubles, Design-for-Testability) to write, diagnose, and refactor unit, component, and integration tests. Use when fixing erratic/fragile/slow/obscure tests, choosing Test Doubles, designing minimal fixtures, enforcing explicit test oracles, or extracting Humble Objects.
---

# xUnit Test Patterns

Compact decision-caller over Gerard Meszaros's *xUnit Test Patterns* for defect localization, readable tests, and low maintenance cost.

**References & companion skills** (load only when needed):
- `references/test-smells.md`: Diagnostic trees for *Erratic* & *Fragile* tests + 15-smell -> pattern lookup.
- `references/patterns-catalog.md`: Problem -> pattern caller index, Test Doubles selector, 6 canonical refactorings.
- `first-principles-axiomatic-design`: Escalate here when *Fragile Tests* / *Overspecified Software* stem from coupled production architecture (Axiom 1) or wide/dual state (Axiom 2, `I -> 0`).
- `proof-guided-implementation`: Escalate here when concrete tests cannot establish universal dynamic invariants; feed every discovered counterexample back here as an oracle-backed regression test.
- `verification-harness-design`: Escalate here when flakiness, *Test Run Wars*, slowness, or false greens originate in build/cache/host/VM/orchestration layers above individual tests.

## Non-Negotiable Rules & Pattern Callers

1. **Diagnose smell before editing**: Map symptoms via Five Whys (Project -> Behavior -> Code smell; see `references/test-smells.md`). Never treat *Erratic* or *Fragile* symptoms with retries or sleeps.
2. **Explicit Observable Oracle (pre-coding)**: Name the exact observable pass/fail outcome (return value, persisted state, emitted event, typed error) before coding. Reject smoke runs, empty-loop assertions, and bare `assertNotNull`/exit-0 checks without an oracle; passing tests check concrete cases, not universal proofs (`proof-guided-implementation`).
3. **Structure**: `Single-Condition` `Four-Phase Test`, linear flow (`<= 10–15` statements), **no `if/else/for/try`** in test bodies (`Conditional Test Logic` -> *Neverfail Tests*). Use `Guard Assertions` to replace conditional `if` checks before main assertions/dereferences; fail stubs with `Unfinished Test Assertion`.
4. **Fixtures**: Default to `Transient Fresh` + `Minimal Fixture`.
   - Varying preconditions -> `Delegated Setup` + `Creation Methods` (`Anonymous`, `Parameterized`, `Named State Reaching`) + `Distinct Generated Value` (`Make Resource Unique` / `Database Sandbox` for *Test Run Wars*) + `Derived Value` / `One Bad Attribute`.
   - Identical preconditions across class -> `Implicit Setup` (`Testcase Class per Fixture`); avoid *General Fixture*.
   - Unavoidable shared store -> `Immutable Shared Fixture` or `Delta Assertion`; **never `Chained Tests`**.
5. **Verification**: **Front Door First** (`State Verification` via `Expected Object` or `Custom`/`Domain Assertion`) before interaction checks; avoid *Sensitive Equality* (`toString()`), *Equality Pollution* (polluting production `equals()`), and *Assertion Roulette*.
6. **Test Doubles (minimum coupling)**: `Dummy` < `Stub` (`Responder`/`Saboteur`, e.g., Virtual Clock for *Context Sensitivity*) < `Spy` (cross-thread/audit) < `Fake` < `Mock` (strict outgoing boundary only—avoid *Overspecified Software*). Prefer `Configurable`/`Inner` over external *Hard-Coded Test Double* (*Mystery Guest*).
7. **Testability (*Hard-to-Test Code*) & Teardown**:
   - Seams: `Dependency Injection` > `Dependency Lookup` > `Test-Specific Subclass` (legacy) >> temporary `Test Hook` (never ship *Test Dependency in Production* or active test hooks).
   - Untestable UI/thread/tx hosts -> `Extract Testable Component` leaving a thin **`Humble Object`** (`Humble Dialog` / `Humble Executable` / `Humble Transaction Controller`).
   - Persistent cleanup: `Garbage-Collected Teardown` (in-memory) > `Transaction Rollback Teardown` / registry-based **`Automated Teardown`** (never multi-delete `try/finally` where first exception leaks the rest).
   - Leak finder trick: set test connection/resource pool size to **`1`** to expose *Resource Leakage* immediately.
   - Suite layout: `Testcase Class per Class` -> split `per Feature` or `per Fixture`; `Parameterized`/`Data-Driven Test` for matrix cases; domain `Test Helpers` over deep `Testcase Superclass`; separate fast vs. slow `Subset Suites`.
