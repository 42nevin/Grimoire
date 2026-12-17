---
name: xunit-test-patterns
description: "Write, diagnose and refactor unit, component and integration tests with Meszaros's xUnit Test Patterns: oracles, fixtures, doubles and teardown."
---

# xUnit Test Patterns

Trace symptoms to causes with [test smells](references/test-smells.md) and the [pattern catalog](references/patterns-catalog.md). Never hide flakiness with retries or sleeps; wait for observable completion.

- **Oracle first.** Specify the exact return value, persisted state, event or typed error before coding. Non-null or exit zero alone proves too little. For an uncovered change, extend the owning test first where suitable. Regression evidence: **observe the intended failure in the behavior under test before the fix → same test green afterward**. A prediction, setup failure or later pass can't establish red; report a blocked baseline. Correct characterizations stay green.
- **Four-Phase Test.** Every required case must exercise the SUT and assert its outcome. Keep named subtests and loops that do so. Check against the required rows, not just those loaded. Fail on omissions or an unexpectedly empty matrix; never skip assertions or swallow unexpected exceptions. Use a Guard Assertion before dereferencing; fail unfinished tests explicitly.
- **Isolation.** Fresh minimal fixtures (strip syntax/config unrelated to the behavior under test), unique resources or database sandboxes for parallel runs; never chain tests. Share immutable data or assert the isolated change from a snapshot (Delta Assertion); inspect snapshot updates line-by-line rather than accepting blind refreshes, and never share snapshots across distinct integration scenarios in loops or multiply end-to-end suites across orthogonal flags whose parsing belongs in unit tests for their owning layer.
- **Front Door First.** Concentrate tests on stable subsystem boundaries through a single signature-insulating `check(fixture, expected)` helper where refactoring internal APIs would otherwise churn call sites. Assert diagnostic domain values, not `toString()`, production equality hacks or internal calls; never silence broken non-crashing behavior with `ignore`/skip (pin the current fallback with a `FIXME` so the fix flips visibly), and use 1-to-1 branch hit marks when pairing subtle corner cases with canonical tests. Inject a clock or Stub (Responder supplies data, Saboteur raises errors); spy on async outputs, mock only contractual interactions. Extract logic from UI, thread or transaction hosts into a testable component behind a thin Humble Object. Never ship test dependencies.
- **Teardown.** Roll back covered writes or register cleanup on acquisition. Attempt every cleanup even if one fails; report errors without masking the original failure. For overlapping checkouts provide capacity for all, then verify every lease returned after completion. For serial leaks, try a one-slot pool and re-checkout after release is due.

Route coupled production boundaries to `first-principles-axiomatic-design`, universal invariants to `proof-guided-implementation` and runner/cache/host issues to `verification-harness-design`.
