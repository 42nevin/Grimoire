---
name: proof-guided-implementation
description: Apply code-grounded informal correctness proofs and adversarial counterexample hunting to non-trivial dynamic invariants (algorithms, state machines, concurrency, retries, partial failures, auth/integrity, cache soundness) beyond static compiler guarantees yet below full machine-checked formal verification. Enforces pre-coding REQUIRED/ADVISORY obligations, orthogonal Conclusion x Freshness tracking with transitive staleness, counterexample retention, and anti-laundering repair budgets.
---

# Proof-Guided Implementation

Middle tier between static compiler guarantees and machine-checked provers: **code-grounded informal proof + adversarial counterexample hunting**. Goal: better code, not proof bureaucracy (apply Ockham's razor).

**References & companion skills** (load only when needed):
- `references/proof-obligations-and-counterexamples.md`: Technique callers, compact record schema, attack surfaces, `Conclusion x Freshness` transitions.
- `first-principles-axiomatic-design`: Upstream `FR <-> DP`, `Side Effects`/`Failure Behavior` contracts, and type-level `I -> 0` narrowing.
- `xunit-test-patterns`: Downstream oracle-backed regression tests for contracts and discovered counterexamples.
- `verification-harness-design`: Outer build/cache/host/VM harness soundness and budget-preserving orchestration.

## Scope Filter & Epistemic Laws

- **Proportionality exclusion**: NEVER create proof obligations for facts already proved statically (type system, ownership/borrow check, exhaustiveness, `const` asserts, visibility, dep-graph, build validators). Target ONLY non-trivial dynamic invariants: pre/postconditions, state invariants, termination/progress, concurrency/re-entrancy/retry interleavings, partial-failure/crash recovery, auth/integrity, caller/callee compatibility, cache soundness.
- **Law 1 (`green tests != proof`)**: Tests sample concrete paths; neither passing tests nor failing to find a counterexample proves a general invariant. Link tests separately via `tested_by`, never as proof support.
- **Law 2 (`informal != machine-checked`)**: Explicitly state material assumptions and qualify arguments as informal—never claim formal or machine-checked proof.

## 6-Step Proof-Guided Loop

1. **Pre-coding obligations**: Derive material obligations from requirements/contracts and classify **before coding** as `REQUIRED` (AC, core contracts, security/integrity, material risk) or `ADVISORY`. Log intentional exclusions. **NEVER silently downgrade `REQUIRED` -> `ADVISORY`** without an approved spec/contract change.
2. **Code-grounded argument**: After coding, argue each affected obligation **strictly from actual code** (never comments/intended design) across branches, boundaries, failure paths, state mutations, and caller/callee compatibility (use direct proof, case split, loop invariant + termination variant, structural induction, or compositional check). Re-verify combined integration/release diffs.
3. **Adversarial counterexample hunt**: Actively try to falsify your argument across boundaries, duplicate/out-of-order retries, concurrent interleavings, partial writes, crashes mid-transition, and unstated assumptions.
4. **Counterexample -> regression test -> repair**: On any valid counterexample: identify violated contract & root cause -> add minimal regression test with an **explicit observable oracle** (`xunit-test-patterns`) -> repair within approved scope (**NEVER weaken a confirmed requirement**) -> re-verify affected proofs & tests.
5. **Orthogonal `Conclusion x Freshness` state**:
   - `Conclusion`: `SUPPORTED` | `CONDITIONAL` (unverified material assumption) | `DISPROVEN` (valid counterexample) | `UNPROVEN` | `UNSPECIFIED` | `NOT_REVIEWED`.
   - `Freshness` (independent): `CURRENT` | `STALE` (init: `NOT_REVIEWED / STALE`).
   - **Transitive staleness + counterexample retention**: When code, contracts, assumptions, env, or upstream proofs change, traverse dependencies transitively (cycle-safe visited set) and mark affected obligations **`STALE` WITHOUT overwriting prior `Conclusion` or clearing `open_counterexamples`**. An open counterexample stays open across edits until its trigger is proved impossible under the unchanged contract or the repair is verified on the final diff.
6. **Correctness Gate & anti-laundering repair budget**:
   - **Gate (completion/merge)**: All affected `REQUIRED` obligations `SUPPORTED / CURRENT` on final candidate diff, `0` open counterexamples, `0` unverified material assumptions. Blocked work = WIP only.
   - **Bounded repair**: Persist finite attempts (default **3**) + enforceable time/tool budget per unresolved issue. **Resume the SAME budget across interrupts, task renames, task splits, or handoffs**—never reset by spawning a related task; only explicit approved replanning extends it. On exhaustion or out-of-scope blocker -> **STOP** and route back to `first-principles-axiomatic-design`.

## Risk-Scaled Depth

- **Light** (small helpers/scripts): inline boundary & counterexample pass in review notes; no separate doc.
- **Standard** (product modules/APIs/caches): `REQUIRED`/`ADVISORY` obligations + `Conclusion x Freshness` on core contracts & module boundaries.
- **Strict** (concurrency, crash recovery, auth/money/data-loss, cache soundness): full system invariants, adversarial concurrency/fault audit, transitive staleness re-check on final diff, independent adversarial review.
