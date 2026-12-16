---
name: proof-guided-implementation
description: "Apply code-grounded informal correctness proofs and adversarial counterexample hunting to non-trivial dynamic invariants (algorithms, state machines, concurrency, retries, partial failures, storage crash/OOM recovery, auth/integrity, cache soundness) beyond static compiler guarantees yet below full machine-checked formal verification."
---

# Proof-Guided Implementation

Middle tier between static types and machine-checked provers: **code-grounded informal proof + adversarial counterexample hunting**. Refs & companions: `references/proof-obligations-and-counterexamples.md` | `first-principles-axiomatic-design` (upstream `FR×DP` / `I -> 0`) | `xunit-test-patterns` (oracle regression tests) | `verification-harness-design` (M1–M6 harness soundness).

## Scope & Epistemic Laws

- **Static exclusion**: **0 obligations** for properties already enforced statically (types, ownership/borrow check, exhaustiveness, `const` asserts, visibility, acyclic dep-graph, schema/build validators). Target **only** dynamic invariants: pre/postconditions, state transitions, termination/progress (explicit loop/queue upper bounds), concurrency/retry interleavings, OOM/I/O/partial-failure/`SIGKILL` recovery, auth/integrity, cache soundness.
- **Law 1 (`green tests != proof`)**: tests and fuzzers prove bug presence on sampled paths, never universal absence; link via `tested_by`, never as proof support.
- **Law 2 (`informal != machine-checked`)**: state material hardware/OS/storage assumptions explicitly; never claim formal proof.

## 6-Step Loop & Anti-Laundering Gate

1. **Pre-coding obligations**: classify as `REQUIRED` (AC, core contracts, security/data integrity) or `ADVISORY` before coding (log static exclusions). **Never silently downgrade `REQUIRED -> ADVISORY`** without approved contract change.
2. **Code-grounded argument & paired assertions**: argue strictly from actual code (never comments/intent) across branches, non-fatal error handlers, mutations, and caller/callee contracts; encode proven invariants as **paired positive- and negative-space assertions** across independent paths (e.g., pre-write and post-read) and re-check combined diffs.
3. **Counterexample hunt**: attack valid/invalid boundary crossings, duplicate/out-of-order/post-timeout retries, concurrent/nested-pump interleavings, pessimistic storage faults (torn sectors, reordered unsynced writes, garbage-extended appends before `fsync`, silent corruption/gray slowdowns), and **compound recovery faults** (OOM or I/O failure *while* rolling back or recovering a prior crash).
4. **Counterexample -> oracle test -> repair**: turn every valid counterexample into a minimal explicit-oracle regression test (`xunit-test-patterns`) or deterministic seed/fault-counter replay (`verification-harness-design`), fix within scope (**never weaken confirmed requirements**), and re-verify.
5. **Orthogonal `Conclusion x Freshness`**:
   - `Conclusion`: `SUPPORTED | CONDITIONAL | DISPROVEN | UNPROVEN | UNSPECIFIED | NOT_REVIEWED`; `Freshness`: `CURRENT | STALE` (init: `NOT_REVIEWED / STALE`).
   - **Transitive staleness + counterexample retention**: on code, contract, assumption, env, or upstream-proof change, traverse dependencies cycle-safely and mark affected obligations **`STALE` without overwriting `Conclusion` or clearing `open_counterexamples`**. Open counterexamples persist until proved unreachable under the unchanged contract or fixed and verified on the final diff.
6. **Correctness Gate & repair budget**:
   - **Gate**: PASS iff all affected `REQUIRED` obligations are `SUPPORTED + CURRENT` on final diff with `0` open counterexamples and `0` unverified material assumptions (else BLOCK / WIP).
   - **Anti-laundering budget**: finite attempts (default **`3`**; stricter role or gate limits always win) + time/tool cap persisted across **interrupts, task renames, task splits, and handoffs** (never reset by spawning a sibling task). On exhaustion or scope breach → **STOP** and escalate to `first-principles-axiomatic-design`.

**Depth**: **Light** (inline review pass) | **Standard** (`REQUIRED`/`ADVISORY` + `Conclusion x Freshness` on module boundaries) | **Strict** (concurrency/crash/storage/auth/cache: full invariants + transitive final-diff recheck + adversarial review).
