# xUnit Pattern & Refactoring Caller Index

## 1. Pattern Callers

- **Structure**: `Four-Phase Test`, `Simple Success Test`, `Expected Exception Test`, `Constructor Test`, `Dependency Initialization Test`, `Guard Assertion`, `Assertion Message`, `Unfinished Test Assertion`.
- **Fixture**: `Transient Fresh` + `Minimal Fixture` (default) | `Immutable Shared Fixture` (read-only ref data) | ban mutable `Shared Fixture`, `Standard Fixture`, `Chained Tests`.
- **Setup**: `Delegated Setup` + `Creation Method` (`Anonymous | Parameterized | Named State Reaching | Attachment`; name state-reaching helpers for the state attained) | `Implicit Setup` (`Testcase Class per Fixture`) | `In-line Setup` (`<= 3` lines) | ban mutating `Suite Fixture Setup` / `Setup Decorator`.
- **Values**: `Derived Value` (expectation from inputs), `One Bad Attribute` (one invalid field), `Distinct Generated Value`, `Symbolic Constant` / `Self-Describing Value`, `Dummy Object`.
- **Verify**: `State Verification` (`Expected Object | Fuzzy Equality | Custom/Domain/Diagnostic Assertion | Verification Method`) | `Delta Assertion` | `Behavior Verification` (`Spy` vs `Mock`) | `Back Door Manipulation` (last resort).
- **Teardown**: `Garbage-Collected` > `Transaction Rollback` / `Automated Teardown` (`TestObjectRegistry`, attempt each deletion and report errors) > `Table Truncation` (isolated `Database Sandbox` only).
- **DfT**: `Dependency Injection` (`Constructor | Setter | Parameter`) > `Dependency Lookup` > `Humble Object` (`Dialog | Executable | Transaction Controller | Container Adapter`) > `Test-Specific Subclass` >> temporary `Test Hook`.
- **Suites**: `Layer` / `Subcutaneous Test` (exercise application logic just below the UI), `Testcase Class per Class | Feature | Fixture`, `Parameterized` / `Data-Driven Test`, `Test Helper` (`Object Mother`) over `Testcase Superclass`, `Test Discovery`, `Subset Test Suite`.

## 2. Doubles & Six Canonical Refactorings

- **Doubles**: `Configurable` / `Inner Test Double` over `Hard-Coded`. `Self Shunt`: the test implements the dependency and passes itself in. `Pseudo-Object`: unimplemented methods throw `UnsupportedOperation`; override only those needed. `Entity Chain Snipping`: stop a deep fixture graph with a Dummy or Stub.
- **Refactorings**: (1) `Extract Testable Component` → sync core + `Humble Object`; (2) `In-line Resource` → kills *Mystery Guest*; (3) `Setup External Resource` → kills *Resource Optimism*; (4) `Make Resource Unique` (`Distinct Generated Value`) → kills *Unrepeatable* & *Test Run Wars*; (5) `Minimize Data` → `Minimal Fixture`; (6) `Replace Dependency with Test Double`.
