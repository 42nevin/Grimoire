---
name: xunit-test-patterns
description: "Write, diagnose and refactor unit, component and integration tests with Meszaros's xUnit Test Patterns: oracles, fixtures, doubles and teardown."
---

# xUnit Test Patterns

Trace symptoms to causes via [test smells](references/test-smells.md) and [pattern catalog](references/patterns-catalog.md). Never mask flakiness with retries or sleeps; wait for observable completion.

- **Oracle first.** Specify exact return value, persisted state, event or typed error before coding; non-null or exit zero alone proves too little. For uncovered changes extend the owning test first where suitable. Regression proof: **observe intended failure in behavior under test before fix → same test green after**; predictions, setup failures or later passes can't establish red (report blocked baseline). Correct characterizations stay green.
- **Four-Phase Test.** Every required case exercises SUT and asserts outcome (keep named subtests and loops that do). Check against required rows, not merely loaded ones; fail on omissions or unexpected empty matrix; never skip assertions or swallow unexpected exceptions. Use a Guard Assertion before dereferencing; fail unfinished tests explicitly.
- **Size-sensitive fixtures.** Preserve logical boundaries; measure real bytes incl. framing for storage claims. Challenge assumed compression with reproducible valid inputs (e.g. real digests of distinct records)—repeated fill tests length, not diverse legal payloads.
- **Isolation.** Fresh minimal fixtures (strip unrelated syntax/config) and unique resources or DB sandboxes for parallel runs; never chain tests. Share immutable data or assert isolated changes from a snapshot (Delta Assertion); review snapshot diffs line-by-line (no blind refreshes); never share snapshots across distinct integration scenarios in loops or multiply E2E suites across orthogonal flags belonging to owning-layer unit tests.
- **Front Door First.** Concentrate tests on stable subsystem boundaries via one signature-insulating `check(fixture, expected)` helper to prevent call-site churn on internal refactors. Assert diagnostic domain values, not `toString()`, production equality hacks or internal calls; never silence non-crashing bugs with `ignore`/skip (pin fallback with `FIXME` so fix flips visibly); use 1-to-1 branch hit marks pairing corner cases with canonical tests. Inject clock or Stub (Responder supplies data, Saboteur raises errors); spy on async outputs; mock contractual interactions only. Extract logic from UI, thread or transaction hosts into a testable component behind a thin Humble Object. Never ship test deps.
- **Teardown.** Roll back covered writes or register cleanup on acquisition; run every cleanup even if one fails, reporting errors without masking original failure. For overlapping checkouts supply capacity for all and verify every lease returned after completion; for serial leaks test a one-slot pool and re-checkout after release is due.

Route coupled production boundaries → `first-principles-axiomatic-design`, universal invariants → `proof-guided-implementation`, runner/cache/host issues → `verification-harness-design`.
