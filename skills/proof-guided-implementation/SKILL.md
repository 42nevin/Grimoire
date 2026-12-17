---
name: proof-guided-implementation
description: "Apply Tier-1 code-grounded informal correctness proofs and counterexample hunting to dynamic invariants, and escalate highest-stakes concurrency, consensus, crash-recovery, or unsafe state machines to Tier-2 formal models (TLA+/Alloy/Lean 4/Kani) with Mermaid statecharts and shortest counterexample traces."
---

# Proof-Guided Implementation

Dynamic correctness verification above static types: **Tier 1** code-grounded informal proof + adversarial counterexample hunting by default, escalating to **Tier 2** machine-checked formal models & statecharts only for highest-stakes protocols. Refs & companions: [references/proof-obligations-and-counterexamples.md](references/proof-obligations-and-counterexamples.md), [references/formal-models-and-statecharts.md](references/formal-models-and-statecharts.md) | `first-principles-axiomatic-design` (upstream `FR×DP` / `I -> 0`) | `xunit-test-patterns` (oracle regression tests) | `verification-harness-design` (M1–M6 harness soundness).

## Scope & Epistemic Laws

- **Static exclusion (Tier 0 = `0` obligations)**: never write obligations or formal models for properties already enforced statically (types, ownership/borrow check, exhaustiveness, `const` asserts, visibility, acyclic dep-graph, schema/build validators). Target **only** dynamic invariants: pre/postconditions, state transitions, termination/progress (explicit loop/queue upper bounds), concurrency/retry interleavings, OOM/I/O/partial-failure/`SIGKILL` recovery, auth/integrity, cache soundness.
- **Law 1 (`green tests != proof`)**: tests and fuzzers prove bug presence on sampled paths, never universal absence; link via `tested_by`, never as proof support.
- **Law 2 (`informal != machine-checked`)**: state material hardware/OS/storage assumptions explicitly; never claim machine-checked formal proof unless a Tier-2 solver/prover actually checked the model and passed with non-vacuous reachability.

## 6-Step Tier-1 Loop & Anti-Laundering Gate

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

## Tier-2 Escalation: Machine-Checked Formal Models & Statecharts

Activate [references/formal-models-and-statecharts.md](references/formal-models-and-statecharts.md) **only** when explicitly requested or when subtle concurrent/distributed interleavings, lock-free reclamation, or multi-step crash-recovery protocols exceed reliable Tier-1 inspection:
- Author a minimal bounded model (TLA+/TLC, Alloy, Lean 4, or Kani) mapped **1-to-1** to production state variables and atomic step boundaries, proving non-vacuity first (every action fires; terminal/goal states are reachable; seeding one known invariant break fails red).
- Render reachable state graphs as **Mermaid state/sequence diagrams** alongside **shortest counterexample traces** (`Init -> Action_1 -> ... -> ViolatedInvariant`), translating every counterexample trace into an executable deterministic regression test.
- **Model drift maintenance**: when production state transitions evolve, re-run the formal check and explicitly separate **model drift** (spec lags an approved contract change → update spec + mapping table) from **implementation regressions** (code violates a still-valid invariant → fix code).

**Depth**: **Light** (inline review pass) | **Standard** (`REQUIRED`/`ADVISORY` + `Conclusion x Freshness` on module boundaries) | **Strict** (concurrency/crash/storage/auth/cache: full invariants + transitive final-diff recheck + adversarial review) | **Tier-2 Formal** (machine-checked model + statechart + 1-to-1 code correspondence).
