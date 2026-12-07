# xUnit Pattern & Refactoring Caller Index (Meszaros Ch. 18–27, App. A)

Shorthand pattern selector; use exact Meszaros names to anchor implementation without boilerplate prose.

## 1. Decision -> Pattern Callers

- **Test structure**: `Four-Phase Test`, `Simple Success Test`, `Expected Exception Test`, `Constructor Test`, `Dependency Initialization Test`, `Guard Assertion`, `Assertion Message`, `Unfinished Test Assertion`.
- **Fixture strategy**: `Transient Fresh Fixture` + `Minimal Fixture` (default) | `Immutable Shared Fixture` (slow read-only ref data only) | avoid mutable `Shared Fixture`, bloated `Standard Fixture`, `Chained Tests`.
- **Fixture setup**: `Delegated Setup` + `Creation Method` (`Anonymous` / `Parameterized` / `Named State Reaching` / `Attachment`) | `Implicit Setup` (`Testcase Class per Fixture`) | `In-line Setup` (`<=3` lines) | avoid `Suite Fixture Setup`/`Setup Decorator` when mutating state.
- **Data values**: `Derived Value` (`Input`/`Expectation`), `One Bad Attribute`, `Distinct Generated Value`, `Symbolic Constant` / `Self-Describing Value`, `Dummy Object`.
- **Verification**: `State Verification` (`Expected Object` / `Fuzzy Equality` / `Custom`, `Domain`, `Diagnostic Assertion`, `Verification Method`) | `Delta Assertion` (shared store) | `Behavior Verification` (`Spy` procedural vs. `Mock` expectation) | `Back Door Manipulation` (only when front door infeasible).
- **Teardown**: `Garbage-Collected Teardown` > `Transaction Rollback Teardown` / `Automated Teardown` (`TestObjectRegistry`, catch per item) > `Table Truncation` (`Lazy Teardown` in `Database Sandbox`) >> avoid multi-delete `In-line Teardown`.
- **Testability (DfT)**: `Dependency Injection` (`Constructor`/`Setter`/`Parameter`) > `Dependency Lookup` (`Service Locator`/`Object Factory`) > `Humble Object` (`Dialog`/`Executable`/`Transaction Controller`/`Container Adapter`) > `Test-Specific Subclass` (`State-Exposing`/`Behavior-Exposing`/`Behavior-Modifying`/`Substituted Singleton`) >> temporary `Test Hook`.
- **Suite organization**: `Layer Test` / `Subcutaneous Test`, `Testcase Class per Class | Feature | Fixture`, `Parameterized` (`Tabular`) / `Data-Driven Test`, domain `Test Helper` (`Object Mother`) over `Testcase Superclass`, `Test Discovery` (over manual `Enumeration`), `Named`/`Subset Test Suite` (`Test Selection`).

## 2. Test Doubles — Non-Default Nuances

- `Dummy` / `Stub` (`Responder`, `Saboteur`, `Entity Chain Snipping`) / `Spy` (post-assert indirect outputs; safe across async/threads) / `Fake` (fast in-memory substitute avoiding SQL-call coupling) / `Mock` (strict outgoing boundary only; avoid *Overspecified Software*).
- Prefer `Configurable` or `Inner Test Double` (inline visibility, avoids *Mystery Guest*) over external `Hard-Coded Test Double`.
- Wide DOC interfaces: `Self Shunt` or `Pseudo-Object` (base class throws `UnsupportedOperation`, test subclass overrides 1 method).

## 3. Six Canonical Test Refactorings (Appendix A)

1. **`Extract Testable Component` (Sprout Class)**: Move logic out of UI/thread/tx host -> sync pure class + thin `Humble Object`.
2. **`In-line Resource`**: Pull hidden external fixture file inline into test builder -> kills *Mystery Guest*.
3. **`Setup External Resource`**: Create & tear down required files/dirs in test -> kills *Resource Optimism*.
4. **`Make Resource Unique`**: Embed `Distinct Generated Value` in persistent keys/paths -> kills *Unrepeatable* & *Test Run Wars*.
5. **`Minimize Data`**: Strip unused fields/entities from *General Fixture* -> `Minimal Fixture`.
6. **`Replace Dependency with Test Double`**: Add DI/Lookup seam -> install Stub/Spy/Mock/Fake in Setup.
