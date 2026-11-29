# Test Smells Diagnostic Guide

Distilled from Chapters 2 and 15-17 of Gerard Meszaros's *xUnit Test Patterns: Refactoring Test Code*. Use this guide to trace observable test symptoms back to their root causes and select targeted refactoring patterns.

## Three-Tier Smell Propagation and Five Whys

Test smells surface at three distinct levels, where project-level pain is almost always driven by underlying behavior and code smells:

- **Code Smells**: Structural defects visible while reading or editing test source code (such as verbosity, duplication, or branching logic).
- **Behavior Smells**: Execution or compilation symptoms observed when running tests (such as intermittent failures, widespread breakages, or slow runs).
- **Project Smells**: Macro-level symptoms noticed by tech leads, managers, or CI metrics (such as skyrocketing maintenance effort, escaping production bugs, or developers abandoning tests).

Apply **Five Whys** root-cause analysis to peel back symptoms before applying a fix. For example: *High Test Maintenance Cost* (Project Smell) -> traced to 40 tests failing to compile whenever a constructor signature changes, i.e., *Fragile Test: Interface Sensitivity* (Behavior Smell) -> traced to raw constructor calls copied across every test, i.e., *Test Code Duplication* via *In-line Setup* (Code Smell) -> cured by extracting **Creation Methods**.

---

## Decision Trees for High-Friction Behavior Smells

### 1. Troubleshooting an Erratic Test (Flaky Test)

When tests pass and fail inconsistently without code changes, follow these diagnostic questions in order:

1. **Does the failure happen ONLY when multiple developers or CI workers run tests concurrently?**
   - Yes -> **Test Run War**: Multiple Test Runners are mutating or locking the same shared database rows, files, or network ports simultaneously.
   - Fix: Provision a dedicated **Database Sandbox** per runner, or apply *Make Resource Unique* using runner-scoped **Distinct Generated Values**.
2. **When run repeatedly on a single isolated runner, does Run 1 pass and Run 2+ fail (or vice versa)?**
   - Yes -> **Unrepeatable Test**: The test mutates persistent state (database rows, files, static fields) without cleaning up, colliding with itself on subsequent runs.
   - Fix: Move to an in-memory **Fresh Fixture** (with a *Fake Database*), or enforce **Transaction Rollback Teardown** / **Automated Teardown** plus **Distinct Generated Values** for unique keys.
3. **Does running the test alone produce a different result than running it inside a Test Suite?**
   - Fails alone, passes in suite -> **Lonely Test**: The test depends on state left behind by an earlier test (*Chained Tests*) or a suite-level wrapper (*Setup Decorator*). Fix: Convert to a self-contained **Fresh Fixture** or add **Lazy Setup**.
   - Passes alone, fails inside a suite or *Suite of Suites* -> **Interacting Tests / Interacting Test Suites**: An earlier test polluted a *Shared Fixture*, mutated a global Singleton/Registry, or leaked uncleaned records. Fix: Eliminate mutable shared state, reset Singletons in `setUp`/`tearDown`, and adopt **Fresh Fixtures** or an **Immutable Shared Fixture**.
4. **Does the test pass consistently in one environment (e.g., local laptop) but fail consistently in another (e.g., CI container)?**
   - Yes -> **Resource Optimism**: The test assumes an external file, directory, network service, locale, or pre-seeded database record already exists.
   - Fix: Apply **In-line Resource** or **Setup External Resource** so the test creates its own prerequisites, or replace the external dependency with a **Test Stub / Fake Object**.
5. **Do tests get progressively slower or start failing en masse after many runs until the runner or server is restarted?**
   - Yes -> **Resource Leakage**: Either the SUT or test setup allocates finite resources (DB connections, file handles, threads, memory) without releasing them.
   - Fix: Set connection/resource pool sizes to `1` in the test environment to expose the leaking test immediately; fix the SUT leak or switch test cleanup to **Automated Teardown**.
6. **Does a single test fail randomly even when run alone in a clean, isolated environment?**
   - Yes -> **Nondeterministic Test**: Caused by random test inputs hitting different equivalence boundaries, dependency on the real system clock/date, race conditions in asynchronous threads, or assertions on unordered collections.
   - Fix: Replace random values with deterministic boundary-value tests; inject a Virtual Clock **Test Stub**; refactor async threads to a synchronous **Humble Executable**; sort or use order-insensitive collection assertions.

### 2. Troubleshooting a Fragile Test (The Four Sensitivities)

When previously passing tests break after a seemingly unrelated change, classify the sensitivity:

1. **Do tests fail to compile, or throw missing-method / signature / missing-UI-widget errors at runtime?**
   - **Interface Sensitivity**: Tests are tightly coupled to volatile UI controls (common in *Recorded Tests*) or call raw SUT constructors and methods directly across dozens of tests.
   - Fix: Bypass the UI with **Subcutaneous Tests** against a Service Facade; encapsulate constructor and API calls behind **Creation Methods** and **SUT Encapsulation Methods**.
2. **Do tests compile and run, but fail assertions right after a production refactoring or localized feature change?**
   - **Behavior Sensitivity**:
     - If unrelated tests fail during Setup or Verify: too many tests rely on a modified SUT method just to maneuver objects into a starting state. Fix: Isolate setup in **Creation Methods** or *State-Exposing Subclasses*.
     - If internal refactoring breaks tests even though external behavior is unchanged: **Overspecified Software** from excessive *Mock Objects*. Fix: Follow *Use the Front Door First* and replace over-specific Mocks with **State Verification** or **Fake Objects**.
     - If formatting or `toString()` tweaks break domain tests: **Sensitive Equality**. Fix: Compare structured **Expected Objects** or **Custom Assertions**, never stringified representations of domain objects.
3. **Did tests start failing when no code changed, right after shared seed data or a common `setUp` method was edited?**
   - **Data Sensitivity / Fragile Fixture**: Many tests share a monolithic **Standard Fixture** or **Prebuilt Fixture**; adding or editing records for a new test violated implicit assumptions (such as row counts) in older tests.
   - Fix: Migrate to per-test **Minimal Fixtures + Fresh Fixtures**, or use **Delta Assertions** and test-specific data partitions when a shared database is unavoidable.
4. **Did tests suddenly start failing with zero code or test-data changes (e.g., at midnight, on leap day, at month-end, or when an external server changed)?**
   - **Context Sensitivity**: The SUT reads environmental state (system clock, OS settings, external services) outside the test's control.
   - Fix: Follow *Isolate the SUT* and inject a **Test Stub** for every environmental dependency.

---

## Complete Catalog of 15 Test Smells and Root Causes

### A. Code Smells (Chapter 15)

| Smell | Named Causes & Variants | Observable Symptoms | Target Patterns & Refactorings |
| --- | --- | --- | --- |
| **Obscure Test** | *Eager Test*, *Mystery Guest*, *General Fixture*, *Irrelevant Information*, *Hard-Coded Test Data*, *Indirect Testing* | Cannot tell at a glance what behavior the test verifies or how fixture values relate to expected outputs | **Minimal Fixture**, **Delegated Setup** (*Creation Method*), **Expected Object**, **Custom Assertion**, **Derived Value**, **Symbolic Constant**, **In-line Resource**, **Layer Test** |
| **Conditional Test Logic** | *Flexible Test*, *Conditional Verification Logic*, *Production Logic in Test*, *Complex Teardown*, *Multiple Test Conditions* | Test method contains `if`, `switch`, `for`, `while`, or computes expected values by duplicating SUT branching logic | **Guard Assertion**, **Custom Assertion** (with *Custom Assertion Tests* for loops), **Parameterized Test** (with precalculated rows), **Test Stub** (eliminates *Flexible Test*), **Automated Teardown** |
| **Hard-to-Test Code** | *Highly Coupled Code* (*Hard-Coded Dependency*), *Asynchronous Code*, *Untestable Test Code* | Instantiating or exercising the SUT pulls in heavy frameworks, databases, singletons, or requires `sleep()` delays | **Dependency Injection**, **Dependency Lookup**, **Humble Object** (*Extract Testable Component*), **Test-Specific Subclass**, **Test Utility Method** |
| **Test Code Duplication** | *Cut-and-Paste Code Reuse*, *Reinventing the Wheel* | Identical setup, invocation, or field-by-field assertion blocks repeated across multiple tests | **Creation Method**, **Implicit Setup**, **Custom Assertion** / **Verification Method**, **Parameterized Test**, **Data-Driven Test**, **Test Helper** |
| **Test Logic in Production** | *Test Hook*, *For Tests Only*, *Test Dependency in Production*, *Equality Pollution* | Production classes contain `if (testing)` flags, import test libraries, expose unsafe public setters, or implement test-only `equals()` | **Dependency Injection** (Null Object / Strategy), **Test-Specific Subclass** (in test package), **Custom Assertion** or **Comparator** |

### B. Behavior Smells (Chapter 16)

| Smell | Named Causes & Variants | Observable Symptoms | Target Patterns & Refactorings |
| --- | --- | --- | --- |
| **Assertion Roulette** | *Eager Test*, *Missing Assertion Message* | Failure log cannot identify which of several assertions in the same Test Method failed without interactive debugging | Split into **Single-Condition Tests**, assert on a single **Expected Object** / **Custom Assertion**, add unique **Assertion Messages** |
| **Erratic Test** | *Interacting Tests*, *Interacting Test Suites*, *Lonely Test*, *Unrepeatable Test*, *Test Run War*, *Resource Optimism*, *Resource Leakage*, *Nondeterministic Test* | Tests intermittently pass or fail depending on run order, repeat execution, concurrency, machine, or time | **Fresh Fixture**, **Database Sandbox**, **Automated Teardown**, **Transaction Rollback Teardown**, **Distinct Generated Value**, **Test Stub** |
| **Fragile Test** | *Interface / Behavior / Data / Context Sensitivity*, *Overspecified Software*, *Sensitive Equality*, *Fragile Fixture* | Minor, localized SUT or fixture updates cause cascading compilation errors or false-positive test failures | **SUT API Encapsulation** (*Creation / Verification Method*), **Subcutaneous Test**, **State Verification**, **Fake Object**, **Minimal Fixture**, **Delta Assertion** |
| **Frequent Debugging** | Missing fine-grained unit tests, *Eager Test*, *Infrequently Run Tests* | Developers must launch an interactive debugger on most test failures to locate the defect | Drive code with fine-grained unit tests for **Defect Localization**, write **Diagnostic Assertions**, run fast suites after every edit |
| **Manual Intervention** | *Manual Fixture Setup*, *Manual Result Verification*, *Manual Event Injection* | Running tests requires human setup scripts, manual button clicks/cable pulls mid-run, or reading console output | **Fully Automated Test**, **Self-Checking Test** (*Assertion Method*), **Saboteur Test Stub** to simulate faults programmatically |
| **Slow Tests** | *Slow Component Usage*, *General Fixture*, *Asynchronous Test*, *Too Many Tests* | Suite takes long enough (>10-30s for unit tests) that developers skip running tests before commits | Replace real DB/network I/O with in-memory **Fake Objects** (*Fake Database*), trim to **Minimal Fixture**, apply **Humble Executable**, split fast/slow **Subset Suites** |

### C. Project Smells (Chapter 17)

| Smell | Named Causes & Variants | Observable Symptoms | Target Patterns & Refactorings |
| --- | --- | --- | --- |
| **Buggy Tests** | *Obscure Test*, *Conditional Test Logic*, *Fragile Test*, *Hard-to-Test Code* | Automated tests frequently raise false alarms or allow real regressions through due to bugs inside test code | Keep Test Methods linear and under ~10 statements, eliminate *Conditional Test Logic*, extract complex checks into **Custom Assertions** covered by **Custom Assertion Tests** |
| **Developers Not Writing Tests** | *Hard-to-Test Code*, *Not Enough Time*, *Wrong Test Automation Strategy* | Test coverage stagnates and test debt grows because writing tests feels slower than coding | Adopt **Write the Tests First (TDD)** so code emerges testable, refactor legacy pain points with **Humble Object / DI**, build domain **Test Helpers** |
| **High Test Maintenance Cost** | *Fragile Test*, *Test Code Duplication*, *Obscure Test*, *Hard-to-Test Code* | Modifying existing tests consumes more time than implementing new production features | Encapsulate SUT APIs via **Creation & Verification Methods**, remove *Overspecified Software* Mocks, eliminate cut-and-paste setup |
| **Production Bugs** | *Untested Code*, *Untested Requirement*, *Missing Unit Test*, *Lost Test*, *Neverfail Test*, *Infrequently Run Tests* | Defects regularly escape to QA or production despite an automated test suite | Use **Test Stubs (Saboteurs)** to cover error branches, **Test Spies / Mock Objects** to verify indirect outputs, **Test Discovery** to prevent *Lost Tests*, and **Unfinished Test Assertions** |
