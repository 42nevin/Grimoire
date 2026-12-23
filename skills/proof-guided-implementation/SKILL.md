---
name: proof-guided-implementation
description: "Check dynamic invariants with code-grounded obligations and counterexamples. Escalate difficult concurrent, distributed, crash-recovery or unsafe protocols to mapped formal checks and deterministic replay."
---

# Proof-Guided Implementation

Dynamic correctness above static types: **Tier 1** code-grounded obligation proofs + counterexample hunting by default; **Tier 2** machine-checked models for protocols beyond inspection. Refs & companions: [references/proof-obligations-and-counterexamples.md](references/proof-obligations-and-counterexamples.md), [references/formal-models-and-statecharts.md](references/formal-models-and-statecharts.md) | `first-principles-axiomatic-design` (upstream `FR×DP` / `I -> 0`) | `xunit-test-patterns` (oracle tests) | `verification-harness-design` (M1–M6 harnesses).

## Scope & Epistemic Laws

- **Tier-0 static exclusion (`0` obligations)**: never create obligations or formal models for compiler-enforced facts (types, unsigned `u64 >= 0`, borrow check, exhaustiveness, `const` asserts, visibility, acyclic crate deps, schema/shell flags). Target **only** dynamic invariants: state transitions, loop/queue bounds, concurrency/retry races, OOM/I/O/`SIGKILL` recovery, conservation/idempotence, auth/cache soundness.
- **Law 1 (`green tests != proof`)**: passing tests sample paths and link only via `tested_by`, never as proof support.
- **Law 2 (`informal != machine-checked`)**: state hardware/OS/storage assumptions explicitly; never claim formal verification unless a Tier-2 solver ran and passed non-vacuity checks.

## 6-Step Tier-1 Loop & Anti-Laundering Gate

1. **Pre-coding obligations**: classify `REQUIRED` (AC, core contracts, integrity/security) vs `ADVISORY` upfront (note static exclusions). **Never silently downgrade `REQUIRED -> ADVISORY`** without an approved spec change.
2. **Code-grounded argument & paired assertions**: argue strictly from live code across all branches, non-fatal error paths, self-aliasing (`from == to`), overflows, and callee contracts; enforce proven invariants via **paired positive/negative-space assertions** (e.g., pre-write & post-read) and re-verify combined diffs.
3. **Counterexample hunt**: attack boundary crossings, TOCTOU/concurrent duplicate `req_id` races, out-of-order/post-timeout/late-after-delete retries (verifying ACID `(client_token, params_hash, mutation)` recording and same-token/different-params rejection), **`await` suspension-point reentrancy** (actor/shared state mutating between read and write) and **future-cancellation drops** (buffered bytes or half-mutated state lost when a race branch drops), partial writes/crashes between multi-step mutations, pessimistic storage faults (torn sectors, reordered writes, garbage appends before `fsync`), and **compound faults during recovery**.
4. **Counterexample → oracle test → repair**: convert every valid counterexample into a minimal explicit-oracle regression test (`xunit-test-patterns`) or deterministic seed/fault replay (`verification-harness-design`), repair within scope (never weaken requirements), and re-check.
5. **Orthogonal `Conclusion x Freshness`**:
   - `Conclusion`: `SUPPORTED | CONDITIONAL | DISPROVEN | UNPROVEN | UNSPECIFIED | NOT_REVIEWED`; `Freshness`: `CURRENT | STALE` (init: `NOT_REVIEWED / STALE`).
   - **Transitive staleness & counterexample retention**: on code, contract, assumption, env, or upstream-proof change, mark affected/dependent obligations **`STALE` transitively without overwriting `Conclusion` (never reset `DISPROVEN` to `NOT_REVIEWED`) and never clear `open_counterexamples`** until proved unreachable under the unchanged contract or verified fixed on the final diff.
6. **Correctness Gate & repair budget**:
   - **Gate**: PASS iff all affected `REQUIRED` obligations are `SUPPORTED + CURRENT` on the final diff with `0` open counterexamples and `0` unverified material assumptions (otherwise BLOCK merge / WIP).
   - **Anti-laundering budget**: finite repair budget (default **`3`**; tighter role/gate caps win) persisted across **interrupts, ticket renames, task splits, and handoffs** (splitting a ticket never resets retries). On exhaustion → **STOP** and escalate to `first-principles-axiomatic-design` or approved replanning.

## Tier 2: when requested or interleavings exceed inspection

Keep the gate blocked on a live witness. After a change, keep a refuted claim **`DISPROVEN / STALE`**, retain the open trace and mark **all dependent proofs stale** until rechecked. An exhausted repair allowance means stop and return to the parent for replanning, not another attempt under a new label.

1. **Map** model state and actions one-to-one to actual code and atomic steps. Expose crash windows, lost volatile state and competing actors. Separate model drift (approved contract change → revise map and model) from implementation failure (keep contract).
2. **Check** the invariant with an appropriate solver and establish non-vacuity: exercise every action, reach a successful execution, show a seeded fault fails. State bounds, assumptions and any unrun checks.
3. **Replay** the counterexample deterministically against the implementation, including fault timing, recovery and observable postcondition. For requested statecharts or shortest traces use the [formal playbook](references/formal-models-and-statecharts.md) (TLA+/TLC, Alloy, Lean 4, Kani; Mermaid). Presentation isn't proof.

**Depth**: Light (inline) | Standard (obligations and status) | Strict (transitive final-diff review) | Tier 2 (mapped model, solver and replay).
