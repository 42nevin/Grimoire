---
name: proof-guided-implementation
description: Apply informal correctness proofs and adversarial counterexample hunting to implement and review non-trivial code invariants—algorithms, state machines, concurrency, retries, partial failures, authorization/integrity boundaries, and cache soundness—that sit beyond static type guarantees yet do not warrant full machine-checked formal verification. Use when deriving pre-coding material proof obligations, reasoning rigorously from actual code, tracking orthogonal Conclusion x Freshness state with transitive staleness propagation, turning counterexamples into oracle-backed regression tests, or enforcing anti-laundering repair budgets.
---

# Proof-Guided Implementation

Use **code-grounded informal correctness proofs and adversarial counterexample hunting** to eliminate subtle logic, state-transition, concurrency, and failure-path defects before delivery—without pretending that passing tests are a proof or paying the cost of machine-checked formal verification where it is unnecessary.

The objective is **better code, not proof bureaucracy**. Apply Ockham's razor: write obligations only where reasoning materially reduces risk.

Load the companion reference and related skills as needed:
- `references/proof-obligations-and-counterexamples.md`: Proof technique selector, minimal obligation record schema, adversarial counterexample checklist, and `Conclusion x Freshness` gate rules.
- `first-principles-axiomatic-design`: Use upstream to design decoupled `FR <-> DP` boundaries, explicit `Side Effects` / `Failure Behavior` contracts, and type-level `I -> 0` invariants before deriving proof obligations.
- `xunit-test-patterns`: Use downstream to encode contract checks and discovered counterexamples as clean, independent regression tests with explicit observable oracles.
- `verification-harness-design`: Use for the outer build, cache, host/VM, and autonomous verification pipeline (ensuring harnesses execute non-vacuously and preserve repair budgets across runs).

## Verification Proportionality Filter (What NOT to Prove)

This skill occupies the **middle tier** between static compiler guarantees and full machine-checked formal verification (SMT/model checkers/theorem provers):

- **Exclude statically proved properties**: Do NOT create proof obligations for invariants already guaranteed by the type system, ownership/borrow rules, pattern exhaustiveness, `const` assertions, module visibility, or build-time validators.
- **Target non-trivial dynamic invariants**: Focus strictly on properties static checks cannot establish—pre/postconditions, data/state-machine invariants, loop termination and progress, concurrency/re-entrancy/retry interleavings, partial-failure/crash recovery, authorization/integrity boundaries, caller/callee contract compatibility, and cache-invalidation soundness.

## Two Hard Epistemic Rules

1. **Passing tests are NOT a proof**: Tests check concrete sample paths; neither green tests nor failing to think of a counterexample establishes a universal invariant. Record test results as separate supporting evidence (`tested_by`), never as proof that an obligation is `SUPPORTED`.
2. **Informal proofs are NOT machine-checked verification**: State every material assumption explicitly and never represent an informal logical argument as formal, machine-checked verification.

## The Six-Step Proof-Guided Loop

### 1. Derive & Classify Material Proof Obligations Before Coding
Before writing implementation code for a non-trivial slice, derive material obligations from confirmed requirements, acceptance criteria, and interface contracts (preconditions, postconditions, invariants, failure behavior, termination/progress).
- Classify each obligation **before coding** as **`REQUIRED`** (necessary for confirmed acceptance criteria, core contracts, security, data integrity, or material risk) or **`ADVISORY`** (secondary robustness).
- Review coverage as new obligations emerge during implementation and note why any relevant property was intentionally excluded (e.g., already statically guaranteed).
- **No silent downgrading**: Never downgrade or defer a `REQUIRED` obligation to `ADVISORY` merely to pass the gate without an approved specification or contract change.

### 2. Argue Correctness Directly From Actual Code
After implementation, construct a concise logical argument **directly from the actual code** (never from the intended design or comments) for each affected obligation:
- Cover all relevant branches, boundary values, error/failure paths, state mutations, and cross-module interactions.
- Pick the lightest valid reasoning form: direct derivation, exhaustive case split, loop invariant + termination variant, structural induction, or compositional caller/callee contract check.
- At integration or release, explicitly verify caller/callee contract compatibility and system-wide invariants across the combined diff.

### 3. Actively Hunt for Counterexamples
Switch from author mindset to adversary mindset and try to break your own argument:
- Probe boundary/empty/overflow inputs, duplicate retries, out-of-order messages, concurrent interleavings, partial writes, crash/restart mid-transition, and unstated ambient assumptions.
- Surface every unverified material assumption explicitly instead of hiding it inside a hand-wavy step.

### 4. Close Counterexamples With Oracle-Backed Regression Tests
When a valid counterexample is found:
1. Identify the violated contract and root cause (code bug, missing precondition, or underspecified requirement).
2. Add a minimal regression test with an **explicit observable oracle** (`xunit-test-patterns`) where practical.
3. Repair strictly within approved scope; never weaken a confirmed requirement to make a proof pass.
4. Re-verify all affected proof obligations and tests. Route genuine contract/requirement changes through design approval.

### 5. Track Orthogonal `Conclusion x Freshness` State
Maintain two strictly independent axes for every material obligation (see `references/proof-obligations-and-counterexamples.md` for transitions):

- **`Conclusion`**:
  - `SUPPORTED` — complete informal argument from actual code under justified assumptions.
  - `CONDITIONAL` — argument depends on material assumptions not yet verified.
  - `DISPROVEN` — a valid counterexample exists.
  - `UNPROVEN` — argument is incomplete or contains gaps.
  - `UNSPECIFIED` — underlying requirement/contract is missing or contradictory.
  - `NOT_REVIEWED` — not yet evaluated.
- **`Freshness`** (independent of `Conclusion`): `CURRENT` | `STALE` (initialize new obligations as `NOT_REVIEWED / STALE`).

**Transitive staleness & counterexample retention**:
- Whenever code, contracts, assumptions, environment, or an upstream proof's conclusion changes, traverse dependency links transitively (tracking visited IDs to handle cycles) and mark affected obligations **`STALE` WITHOUT overwriting their prior `Conclusion` or clearing open counterexamples**.
- An open counterexample remains open across edits until its trigger is proved impossible under the unchanged contract or the repaired behavior is re-verified against the final candidate diff.

### 6. Enforce the Correctness Gate & Anti-Laundering Repair Budget
- **Correctness Gate (for completion/merge)**: Every affected `REQUIRED` obligation must be **`SUPPORTED / CURRENT`** against the final candidate revision/diff, with **zero open counterexamples**, **zero unverified material assumptions**, and **zero known contract violations**. Re-check combined candidates at integration/merge whenever base or upstream dependencies move.
- **Bounded repair (anti-budget-laundering)**: Persist a finite repair attempt limit (default **3 attempts**) plus an enforceable time/tool budget per unresolved obligation or defect. **Resume the same budget across interruptions, task renames, task splits, or handoffs** for the same unresolved issue—never reset an exhausted budget by spawning a fresh related task. Only explicit approved replanning may extend the budget. When exhausted or out of scope, **STOP** and route the blocker back to specification or architecture design (`first-principles-axiomatic-design`).

## Risk-Scaled Depth

Scale ceremony strictly to risk—never impose heavy paperwork on trivial changes:
- **Light** (small helpers, isolated refactors, low-risk scripts): brief inline case/boundary check and counterexample pass in review notes; no separate artifact required.
- **Standard** (product modules, APIs, state transitions, caches): explicit `REQUIRED`/`ADVISORY` obligations for core contracts and module interactions, with `Conclusion x Freshness` tracked on the slice/spec.
- **Strict** (concurrency, persistence/crash recovery, security/permissions, financial/data-loss boundaries, cache soundness): full system invariants, adversarial concurrency/partial-failure counterexample audit, transitive staleness re-check on final diff, and independent adversarial review.
