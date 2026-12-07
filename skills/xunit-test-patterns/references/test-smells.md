# Test Smells Diagnostic Callers (Meszaros Ch. 15–17)

Trace macro Project Smells -> Behavior Smells -> Code Smells (Five Whys) before refactoring.

## 1. Erratic Test (Flaky) Decision Tree

1. **Fails ONLY under concurrent runners?** -> *Test Run War* -> `Database Sandbox` / `Make Resource Unique` (`Distinct Generated Value`) / `verification-harness-design` (M4 leases).
2. **Single runner: Run 1 passes, Run 2+ fails?** -> *Unrepeatable Test* -> `Fresh Fixture` + `Fake Object`, or `Transaction Rollback` / `Automated Teardown` + `Distinct Generated Value`.
3. **Alone vs. suite differs?**
   - Fails alone, passes in suite -> *Lonely Test* (*Chained Tests* / *Setup Decorator*) -> `Fresh Fixture` or `Lazy Setup`.
   - Passes alone, fails in suite -> *Interacting Tests / Suites* -> kill mutable shared state, reset singletons, use `Fresh` or `Immutable Shared Fixture`.
4. **Passes on machine A, fails on machine B?** -> *Resource Optimism* -> `In-line Resource` / `Setup External Resource` / `Stub` (or `verification-harness-design` M1/M2).
5. **Degrades over many runs until restart?** -> *Resource Leakage* -> set pool size = `1` to pinpoint leaker; fix SUT or use `Automated Teardown`.
6. **Random failures even alone & isolated?** -> *Nondeterministic Test* -> replace random with boundary values, inject Virtual Clock `Stub`, extract sync `Humble Executable`, sort/order-insensitive asserts (or check async causal wait in `verification-harness-design` M4).

## 2. Fragile Test Decision Tree (Four Sensitivities)

1. **Compile / missing-method / UI-selector breaks?** -> *Interface Sensitivity* -> `Subcutaneous Test` (Service Facade), `Creation Methods`, `SUT API Encapsulation`.
2. **Assertion breaks right after local refactor?** -> *Behavior Sensitivity*:
   - Setup breaks on modified SUT helper -> `Creation Method` / `State-Exposing Subclass`.
   - Internal refactor breaks mocks -> *Overspecified Software* -> `Front Door First` (`State Verification` / `Fake Object`) or check coupling in `first-principles-axiomatic-design`.
   - `toString()`/format tweak breaks test -> *Sensitive Equality* -> `Expected Object` / `Custom Assertion`.
3. **Breaks right after shared seed / `setUp` edit?** -> *Data Sensitivity / Fragile Fixture* -> `Minimal` + `Fresh Fixture` or `Delta Assertion`.
4. **Breaks at midnight / leap-day / external API shift?** -> *Context Sensitivity* -> inject environmental `Test Stub`.

## 3. All 15 Smells -> Pattern Callers

| Tier | Smell | Named Causes | Target Patterns |
| --- | --- | --- | --- |
| **Code** | **Obscure Test** | *Eager*, *Mystery Guest*, *General Fixture*, *Irrelevant Info*, *Hard-Coded Data*, *Indirect Testing* | `Minimal Fixture`, `Creation Method`, `Expected Object`, `Custom Assertion`, `Derived Value`, `Symbolic Constant`, `In-line Resource`, `Layer Test` |
| **Code** | **Conditional Test Logic** | *Flexible Test*, *Conditional Verify*, *Prod Logic in Test*, *Complex Teardown*, *Multi-Condition* | `Guard Assertion`, `Custom Assertion` (+ its own tests), `Parameterized Test`, `Stub`, `Automated Teardown` |
| **Code** | **Hard-to-Test Code** | *Hard-Coded Dep*, *Async Code*, *Untestable Test Code* | `DI`, `Dependency Lookup`, `Humble Object`, `Test-Specific Subclass`, `Test Utility` |
| **Code** | **Test Code Duplication** | *Cut-and-Paste*, *Reinventing Wheel* | `Creation Method`, `Implicit Setup`, `Custom Assertion`, `Parameterized`/`Data-Driven Test`, `Test Helper` |
| **Code** | **Test Logic in Production** | *Test Hook*, *For Tests Only*, *Test Dep in Prod*, *Equality Pollution* | `DI` (Null Object/Strategy), `Test-Specific Subclass`, `Custom Assertion`/Comparator |
| **Behav** | **Assertion Roulette** | *Eager Test*, *Missing Assertion Message* | `Single-Condition Test`, `Expected Object`/`Custom Assertion`, `Assertion Message` |
| **Behav** | **Erratic Test** | *Interacting*, *Lonely*, *Unrepeatable*, *Test Run War*, *Resource Optimism/Leak*, *Nondeterministic* | Decision tree §1 above |
| **Behav** | **Fragile Test** | *Interface/Behavior/Data/Context Sensitivity*, *Overspecified*, *Sensitive Equality*, *Fragile Fixture* | Decision tree §2 above |
| **Behav** | **Frequent Debugging** | Missing unit tests, *Eager*, *Infrequent Runs* | Fine-grained unit tests (`Defect Localization`), `Diagnostic Assertion`, fast `Subset Suite` |
| **Behav** | **Manual Intervention** | *Manual Setup / Verify / Event Injection* | `Fully Automated Test`, `Self-Checking Test`, `Saboteur Stub` |
| **Behav** | **Slow Tests** | *Slow DOC*, *General Fixture*, *Async*, *Too Many Tests* | In-memory `Fake Object`, `Minimal Fixture`, `Humble Executable`, fast/slow `Subset Suites` |
| **Proj** | **Buggy Tests** | *Obscure*, *Conditional Logic*, *Fragile*, *Hard-to-Test* | Linear `<=10`-line tests, 0 branches, tested `Custom Assertions` |
| **Proj** | **Devs Not Writing Tests** | *Hard-to-Test*, *Wrong Strategy* | TDD, `Humble Object`/`DI`, domain `Test Helpers` |
| **Proj** | **High Maintenance Cost** | *Fragile*, *Duplication*, *Obscure*, *Hard-to-Test* | `Creation`/`Verification Methods`, delete over-specified Mocks |
| **Proj** | **Production Bugs** | *Untested Code/Req*, *Lost Test*, *Neverfail Test* | `Saboteur Stub` (error paths), `Spy`/`Mock` (indirect outputs), `Test Discovery`, `Unfinished Test Assertion`, `proof-guided-implementation` |
