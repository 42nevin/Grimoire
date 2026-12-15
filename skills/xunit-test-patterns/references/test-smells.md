# Test Smells Diagnostic Callers

## 1. Erratic (Flaky) Decision Tree

1. **Concurrent runners only?** → *Test Run War* → `Database Sandbox` / `Make Resource Unique` (`Distinct Generated Value`) / `verification-harness-design` M4 leases.
2. **Run 1 green, Run 2+ red?** → *Unrepeatable Test* → `Fresh Fixture` + `Fake`, or `Transaction Rollback` / `Automated Teardown` + `Distinct Generated Value`.
3. **Alone vs suite**: fails alone/passes in suite → *Lonely Test* (*Chained Tests*) → `Fresh Fixture`; passes alone/fails in suite → *Interacting Tests* → kill shared mutable state/singletons.
4. **Machine A vs B?** → *Resource Optimism* → `In-line` / `Setup External Resource` / `Stub` (or M1/M2).
5. **Degrades over N runs?** → suspect *Resource Leakage*. Trace checkouts and returns; try one slot only for serial reuse. Concurrent demand can exhaust a leak-free pool.
6. **Random even isolated?** → *Nondeterministic Test* → fixed boundary seeds, Virtual Clock `Stub`, sync `Humble Executable`, order-insensitive asserts, M4 causal waits.

## 2. Fragile Decision Tree

1. **Compile/selector break** (*Interface Sensitivity*) → `Subcutaneous Test`, `Creation Method`, API encapsulation.
2. **Post-refactor break** (*Behavior Sensitivity*) → `Creation Method`; mock break (*Overspecified Software*) → `Front Door First` (`State Verification` / `Fake`) or `first-principles-axiomatic-design`; `toString()` break (*Sensitive Equality*) → `Expected Object` / `Custom Assertion`.
3. **Shared seed/`setUp` break** (*Data Sensitivity / Fragile Fixture*) → `Minimal` + `Fresh Fixture` or `Delta Assertion`.
4. **Clock/date/env break** (*Context Sensitivity*) → environmental `Test Stub`.

## 3. 15 Smells -> Remedies

- **Code**: *Obscure Test* (*Eager, Mystery Guest, General Fixture, Irrelevant Info, Hard-Coded Data, Indirect*) → `Minimal Fixture, Creation Method, Expected Object, Derived Value, In-line Resource` | *Conditional Test Logic* → `Guard Assertion, Parameterized Test, Stub, Automated Teardown` | *Hard-to-Test Code* → `DI, Humble Object, Test-Specific Subclass` | *Test Code Duplication* → `Creation/Custom Assertion, Parameterized, Test Helper` | *Test Logic in Production* (*Test Hook, Equality Pollution*) → `DI, Custom Comparator`.
- **Behavior**: *Assertion Roulette* → `Single-Condition, Expected Object, Assertion Message` | *Erratic* → §1 | *Fragile* → §2 | *Frequent Debugging* → fine-grained unit tests + `Diagnostic Assertion` | *Manual Intervention* → `Self-Checking Test, Saboteur Stub` | *Slow Tests* → in-memory `Fake, Minimal Fixture, Humble Executable, Subset Suites`.
- **Project**: *Buggy Tests* → assert every required case + test `Custom Assertions` | *Devs Not Writing Tests* → `TDD, Humble Object, Test Helpers` | *High Maintenance Cost* → `Creation/Verification Methods`, drop overspecified Mocks | *Production Bugs* (*Neverfail, Lost Test*) → `Saboteur Stub, Spy/Mock, Test Discovery, Unfinished Test Assertion`, `proof-guided-implementation`.
