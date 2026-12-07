---
name: xunit-test-patterns
description: Apply Gerard Meszaros's xUnit Test Patterns to write, review, diagnose, and refactor automated unit, component, and integration tests, or to refactor hard-to-test production code for testability. Use whenever the user asks to write clean unit tests, diagnose or fix test smells (flaky, erratic, fragile, slow, or obscure tests), eliminate test code duplication, choose between Test Doubles (Dummy, Stub, Spy, Mock, Fake), design test fixtures, or decouple legacy code for testing.
---
# xUnit Test Patterns

Apply the pattern language from Gerard Meszaros's *xUnit Test Patterns: Refactoring Test Code* to design, diagnose, and refactor automated tests and testable production code across any programming language. Focus on achieving Defect Localization, Tests as Documentation, and Tests as Safety Net while keeping test maintenance costs low.

## When to Use

- Write clean, maintainable unit tests, component tests, or subcutaneous integration tests for new or existing code
- Review or refactor test suites suffering from test smells such as verbose setup, conditional test logic, cut-and-paste duplication, fragile breakages, flaky runs, or slow execution
- Select and implement the right Test Double (Dummy Object, Test Stub, Test Spy, Mock Object, or Fake Object) to isolate the System Under Test (SUT)
- Decouple production or legacy code tightly bound to databases, UI frameworks, system clocks, singletons, or asynchronous threads using Design-for-Testability (DfT) patterns

Load supplementary reference files when deeper lookup or root-cause analysis is needed:

- `references/test-smells.md`: Full diagnostic guide for all 15 Test Smells (Code, Behavior, and Project smells) and 40+ underlying causes, including decision trees for troubleshooting *Erratic Tests* and *Fragile Tests*. Read when auditing test quality or diagnosing flaky/fragile failures.
- `references/patterns-catalog.md`: Complete catalog of all 68 xUnit Test Patterns, a Problem-to-Pattern index, the authoritative Test Doubles comparison matrix, 6 canonical Test Refactorings, cross-language framework mappings, and a full Before/After refactoring walkthrough. Read when selecting specialized patterns or executing multi-step test refactorings.

Related companion skills when the root cause sits above individual test methods:

- `first-principles-axiomatic-design`: Load when recurring *Fragile Tests*, *Overspecified Software*, or testability friction stem from coupled production architecture (Axiom 1) or overly permissive types/dual-representation state (Axiom 2, `I -> 0`) that should be fixed structurally rather than worked around with mocks or defensive assertions.
- `proof-guided-implementation`: Load when concrete tests are insufficient to guarantee non-trivial algorithmic, state-machine, concurrency, or failure-path invariants—use it to derive material proof obligations, hunt for counterexamples, and feed every discovered counterexample back here as an oracle-backed regression test.
- `verification-harness-design`: Load when *Erratic Tests*, *Test Run Wars*, *Slow Tests*, or silent false greens originate above individual test cases—at the build/test runner, incremental checkpoint cache, cross-worktree build isolation, host/VM resource contention, crash recovery, or autonomous qualification-loop layer.

## Steps

### Step 1: Diagnose Test Smells Before Editing

Before writing or refactoring tests, inspect the code and execution behavior for core Test Smells (see `references/test-smells.md` for full decision trees):

- **Obscure Test**: Tests exceed 10-15 statements, bury intent under noisy constructor arguments (*Irrelevant Information*) or magic literals (*Hard-Coded Test Data*), or rely on unseen external files/records (*Mystery Guest*) that hide how inputs drive expected outputs.
- **Conditional Test Logic**: Test methods contain `if/else`, `switch`, or `for/while` loops. Because tests do not have automated tests of their own, branching logic hides bugs and risks creating *Neverfail Tests*.
- **Fragile Test**: Unrelated production changes break dozens of tests at compile time or runtime due to the Four Sensitivities (*Interface*, *Behavior*, *Data*, or *Context Sensitivity*) or over-mocked internal interactions (*Overspecified Software*).
- **Erratic Test (Flaky Test)**: Tests pass and fail intermittently without code changes, usually caused by a *Shared Fixture* leading to *Interacting Tests*, *Unrepeatable Tests*, *Lonely Tests*, *Test Run Wars*, or *Nondeterministic Tests* (random values or real system clocks).
- **Slow Tests**: Unit tests touch real databases, networks, filesystems, or thread `sleep` delays, discouraging developers from running suites after every change.

### Step 2: Structure Tests with Four-Phase Test and Single-Condition Scope

Verify one test condition per Test Method (*Single-Condition Test*) to maximize *Defect Localization* when an assertion fails. Structure every test sequentially as a **Four-Phase Test**:

1. **Fixture Setup**: Construct the **Minimal Fixture** (pre-conditions) required to exhibit the target behavior.
2. **Exercise SUT**: Invoke the single target operation on the SUT. Avoid alternating "exercise - verify - exercise - verify" sequences (*Eager Test*).
3. **Result Verification**: Assert the expected outcome so the test is a fully **Self-Checking Test**.
4. **Fixture Teardown**: Restore the environment, relying on **Garbage-Collected Teardown** for in-memory objects or framework teardown hooks for persistent resources.

Choose one of three standard Test Method templates so readers immediately recognize the scenario:

- **Simple Success Test**: Keep control flow strictly linear with **no `try/catch` blocks**. Let unexpected exceptions bubble up to the Test Runner as test errors so the stack trace pinpoints the exact failure line inside the SUT.
- **Expected Exception Test**: Exercise a single invalid input or error condition using the framework's native exception assertion (such as `assertThrows`, `pytest.raises`, or `expect().toThrow()`) and assert relevant exception attributes rather than brittle message prose.
- **Constructor Test**: Test non-trivial object construction and default production dependency wiring (*Dependency Initialization Test*) in dedicated tests rather than re-asserting initialized fields across every business test.

### Step 3: Build Fresh, Minimal, Intent-Revealing Fixtures

Follow the rule: *If a detail is not important to understanding the test outcome, keep it out of the Test Method.* Default to a **Transient Fresh Fixture** so every test starts from a clean slate (*Keep Tests Independent*):

- **Prefer Delegated Setup with Creation Methods**: Encapsulate object construction behind **Creation Methods** with **Intent-Revealing Names** (for example, `createCreditworthyCustomer()` or `createCustomerWithDiscount(30)`). Hide irrelevant mandatory fields and assign **Distinct Generated Values** for unique keys inside **Anonymous Creation Methods**, passing only outcome-affecting attributes as parameters (*Parameterized Creation Method*).
- **Reserve Implicit Setup (`setUp` / `beforeEach`) for Identical Fixtures**: Move setup into `setUp` only when every test in the Testcase Class shares the exact same pre-conditions (*Testcase Class per Fixture*). Never build a catch-all *General Fixture* in `setUp` that individual tests only partially use or override.
- **Express Cause and Effect with Value Patterns**:
  - **Derived Value**: Compute expected outputs from named input constants using explicit expressions (for example, `expectedTotal = unitPrice * quantity - discount`) rather than opaque hand-calculated literals.
  - **One Bad Attribute**: For input-validation tests on complex objects, call a Creation Method to build a valid object and overwrite only the single invalid attribute under test.
  - **Dummy Object**: Pass a zero-behavior placeholder (or an object whose methods throw if called) for mandatory parameters that the SUT should never touch in the current scenario.

### Step 4: Verify Outcomes Resiliently

Follow **Use the Front Door First**: verify behavior through public API return values and observable state whenever possible before reaching for interaction checks.

- **Require an Explicit Observable Oracle**: Before implementing code, define the exact observable outcome (return value, persisted state, emitted event, or typed error) that decides pass vs. fail. A smoke test that merely runs code without an oracle cannot verify correctness, and passing tests establish concrete cases rather than a universal correctness proof (use `proof-guided-implementation` when reasoning over all paths).
- **Default to State Verification**: Compare multi-field outcomes using an **Expected Object** or extract test-specific equality into a **Custom Assertion** / **Domain Assertion** (for example, `assertContainsExactlyOneLineItem(invoice, expected)`). Never alter production `equals()` solely to satisfy a test's partial comparison (*Equality Pollution*).
- **Replace Branches with Guard Assertions**: Eliminate defensive `if/else` checks before element assertions so the test fails cleanly on unmet prerequisites without introducing *Conditional Test Logic*:

```java
// Bad: Conditional Test Logic obscures execution path
if (items != null && items.size() == 1) {
    assertEquals(expectedItem, items.get(0));
} else {
    fail("Expected exactly 1 line item");
}

// Good: Guard Assertions keep execution linear and diagnostics clear
assertNotNull("items should not be null", items);
assertEquals("item count", 1, items.size());
assertEquals("line item", expectedItem, items.get(0));
```

- **Use Delta Assertions in Shared Stores**: When testing against an unavoidable shared data store, capture a pre-exercise snapshot and assert the **difference** (added items and count delta) after exercising the SUT.
- **Guard Incomplete Skeletons**: Place an **Unfinished Test Assertion** (`fail("Unfinished Test")`) inside newly roughed-in test skeletons so empty tests never pass silently.

### Step 5: Isolate the SUT with the Right Test Double

When a Depended-On Component (DOC) is slow, unavailable, non-deterministic, or has undesirable side effects, choose the exact **Test Double** role needed (full matrix in `references/patterns-catalog.md`):

- **Dummy Object**: Satisfies parameter signatures; never dereferenced or invoked.
- **Test Stub**: Acts as a control point to feed **Indirect Inputs** into the SUT. Use a **Responder** to return happy-path or boundary values (such as a fixed timestamp from a virtual clock) and a **Saboteur** to raise exceptions or errors that exercise fault-handling paths.
- **Test Spy**: Acts as an observation point that quietly records **Indirect Outputs** (outgoing calls and arguments) so the Test Method can assert on them afterward (*Procedural Behavior Verification*). Prefer Spies over Mocks when assertions cannot throw across threads or when post-exercise assertions read more naturally.
- **Mock Object**: Configured during setup with an *Expected Behavior Specification* (expected method calls, arguments, and cardinality) and fails the test upon unexpected interactions. Reserve Mocks for true outgoing architectural boundaries where State Verification cannot observe required side effects.
- **Fake Object**: Replaces a heavy DOC with a lightweight, working implementation (such as an in-memory **Fake Database** backed by hash maps). Fakes run orders of magnitude faster than real databases while avoiding the brittleness of per-call Mock expectations.

Configure Test Stubs and Mock Objects inline via a **Configurable Test Double** so input/output values remain visible inside the test rather than hidden inside external **Hard-Coded Test Double** classes (*Mystery Guest*).

### Step 6: Refactor for Testability and Organize Suites

Apply Design-for-Testability (DfT) and suite organization patterns to keep both production and test code modular:

- **Introduce Seams for Substitutable Dependencies**: Prefer **Dependency Injection** (Constructor, Setter, or Parameter Injection) for unit tests; use **Dependency Lookup** (*Service Locator* or *Object Factory* with test registration hooks) when wiring fakes across broader **Subcutaneous Tests**.
- **Extract Humble Objects from Hard-to-Test Hosts**: When business logic is trapped inside GUI widgets, active threads/processes, or transaction controllers, apply *Extract Testable Component* to move all decision and calculation logic into a synchronous, framework-free class. Leave behind a thin **Humble Object** (*Humble Dialog*, *Humble Executable*, *Humble Transaction Controller*) that merely delegates.
- **Break Legacy Dependencies Safely**: When retrofitting tests onto legacy code whose signatures cannot yet change, use a **Test-Specific Subclass** in the test package to expose state or override self-calls. Treat production `if (TESTING)` **Test Hooks** strictly as a temporary last resort.
- **Isolate and Clean Up Database Tests**: Run business-logic tests in memory without a database whenever possible. For necessary data-access and **Stored Procedure Tests**, give each developer and CI runner a dedicated **Database Sandbox**, and clean up persistent data via **Transaction Rollback Teardown** or registry-based **Automated Teardown**.
- **Organize Classes and Suites**:
  - Start with **Testcase Class per Class**; split growing classes into **Testcase Class per Feature** (grouping boundary cases per method/story) or **Testcase Class per Fixture** (grouping all transitions from a shared starting state).
  - Factor identical test workflows with varying data into **Parameterized Tests** (Tabular/Row Tests) or external **Data-Driven Tests**.
  - Place reusable Creation Methods, Finder Methods, and Custom Assertions on domain-scoped **Test Helpers** (or **Object Mothers**) rather than deep **Testcase Superclass** hierarchies, and separate slow integration/DB suites from fast in-memory **Subset Suites**.

## Gotchas

- **Over-Mocking Implementation Details (Overspecified Software)**: Setting strict Mock expectations on internal collaborators couples tests to *how* the SUT works rather than *what* it achieves, breaking tests on every refactoring. Prefer *State Verification* or *Fake Objects* unless outgoing calls are the externally required behavior.
- **Solving Slow Tests with Mutable Shared Fixtures**: Sharing mutable fixtures or sequencing **Chained Tests** causes cascading false positives and *Lonely Tests* that cannot run in isolation. Speed up suites with in-memory *Fake Objects* instead, or strictly separate an **Immutable Shared Fixture** (read-only reference data) from per-test *Fresh Fixtures*.
- **Naive or Nested Inline Teardown**: Calling `delete()` at the end of a test skips cleanup whenever an assertion fails, while multi-resource `try/finally` blocks leak subsequent resources if an early `delete()` throws. Delegate cleanup to *Transaction Rollback Teardown* or a fault-tolerant *Automated Teardown* registry in `tearDown`.
- **Assertion Roulette**: Packing multiple unlabelled assertions into one test makes CI failure logs ambiguous. Keep one condition per test, assert against an *Expected Object* or *Custom Assertion*, and include descriptive **Assertion Messages** when multiple assertions coexist.
- **Test Logic in Production**: Never ship production binaries that depend on test packages (*Test Dependency in Production*), pollute domain `equals()` with test-only comparison rules (*Equality Pollution*), or leave active test branches inside production methods.
