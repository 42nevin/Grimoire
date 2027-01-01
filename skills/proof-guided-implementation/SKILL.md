---
name: proof-guided-implementation
description: "Check dynamic invariants with code-grounded obligations and counterexamples. Escalate difficult concurrent, distributed, crash-recovery or unsafe protocols to mapped formal checks and deterministic replay."
---

# Proof-Guided Implementation

Dynamic correctness above static types: **Tier 1** code-grounded obligation proofs + counterexamples by default; **Tier 2** machine-checked models when interleavings exceed inspection. Refs: [obligations](references/proof-obligations-and-counterexamples.md), [formal models](references/formal-models-and-statecharts.md) | `first-principles-axiomatic-design` (`FR×DP`, `I -> 0`) | `verification-craft` (`verification-craft/references/unit.md` oracles, `verification-craft/references/harness.md` M1–M6).

## Scope & Epistemic Laws

- **Tier-0 static exclusion (`0` obligations)**: skip obligations or formal models for compiler-enforced facts (types, `u64 >= 0`, borrow check, exhaustiveness, `const` asserts, visibility, acyclic crate deps, schema/shell flags). Target **only** dynamic invariants: state transitions, loop/queue bounds, concurrency/retry races, OOM/I/O/`SIGKILL` recovery, conservation/idempotence, auth/cache soundness.
- **Law 1 (`green tests != proof`)**: passing tests sample paths and link via `tested_by` only, never proof support.
- **Law 2 (`informal != machine-checked`)**: state hardware/OS/storage assumptions and bounded solver scopes explicitly (Alloy checks only up to scope, Kani is sound only if unwinding assertions pass, TLC explores finite models); claim formal verification only after a Tier-2 solver ran and passed non-vacuity checks. A solver or negative-control pass covers only its modeled propositions, bounds, and mapped live target—never unmodeled arithmetic, metering, wiring, or unported legacy paths; port affected obligations and mutant targets in the same path/slice change.

## 6-Step Tier-1 Loop & Anti-Laundering Gate

1. **Pre-coding obligations**: classify `REQUIRED` (AC, core contracts, integrity/security) vs `ADVISORY` upfront (note static exclusions). **Never silently downgrade `REQUIRED -> ADVISORY`** without an approved spec change.
2. **Code-grounded argument & paired assertions**: argue from live code across all branches, non-fatal error paths, self-aliasing (`from == to`), overflows and callee contracts; enforce proven invariants via **paired positive/negative-space assertions** (e.g. pre-write & post-read) and re-verify combined diffs. **Independent pre-commit expectations**: derive required mutations, absences, and survivors from accepted inputs and authenticated prior state, checking fresh post-write reads *before* commit/ACK—never writer-volunteered deltas, planned counts, or observed DML. Neither crash atomicity nor replay sharing the writer's planner proves semantic completeness; negative controls must attack both upstream planning omissions and downstream same-count key-swap/value faults (requiring rollback, no ACK, unchanged reopen state, and valid-neighbor commit).
3. **Counterexample hunt**: attack boundary crossings, TOCTOU/concurrent duplicate `req_id` races, out-of-order/post-timeout/late-after-delete retries (verifying ACID `(client_token, params_hash, mutation)` recording and same-token/different-params rejection), **`await` suspension-point reentrancy** (actor/shared state mutating between read and write), **future-cancellation drops** (buffered bytes or half-mutated state lost when a race branch drops), partial writes/crashes between multi-step mutations, pessimistic storage faults (torn sectors, reordered writes, garbage appends before `fsync`), and **compound faults during recovery**.
4. **Counterexample → oracle test → repair**: convert every valid counterexample into a minimal explicit-oracle regression test (`verification-craft/references/unit.md`) or deterministic seed/fault replay (`verification-craft/references/harness.md`), repair in scope (never weaken requirements) and recheck.
5. **Orthogonal `Conclusion x Freshness`**:
   - `Conclusion`: `SUPPORTED | CONDITIONAL | DISPROVEN | UNPROVEN | UNSPECIFIED | NOT_REVIEWED`; `Freshness`: `CURRENT | STALE` (init: `NOT_REVIEWED / STALE`).
   - **Transitive staleness & counterexample retention**: on code, contract, assumption, env or upstream-proof change, mark affected/dependent obligations **`STALE` transitively without overwriting `Conclusion` (never reset `DISPROVEN` to `NOT_REVIEWED`) and never clear `open_counterexamples`** until proved unreachable under the unchanged contract or verified fixed on the final diff.
6. **Correctness Gate & repair budget**:
   - **Gate**: PASS iff all affected `REQUIRED` obligations are `SUPPORTED + CURRENT` on final diff with `0` open counterexamples and `0` unverified material assumptions (else BLOCK merge/WIP).
   - **Anti-laundering budget**: finite repair budget (default **`3`**; tighter role/gate caps win) persisted across **interrupts, ticket renames, task splits and handoffs** (splits never reset retries). On exhaustion → **STOP** and escalate to `first-principles-axiomatic-design` or approved replanning.
   - **Mechanical gate check**: before claiming gate `PASS` or Tier-2 verified, run `python3 skills/proof-guided-implementation/scripts/validate_obligations.py <ledger-path>` ([scripts/validate_obligations.py](scripts/validate_obligations.py); add `--previous <prev.json>` for transitions; exit `0` pass, `1` gate/contract fail, `2` malformed/missing; zero hooks). If `python3` or a structured JSON ledger is absent, keep gate `BLOCKED` and record unvalidated—never claim `PASS`.

## Tier 2: when requested or interleavings exceed inspection

Keep gate blocked on any live witness: after edits, a refuted claim stays **`DISPROVEN / STALE`** with its open trace retained and **all dependent proofs stale** until rechecked; exhausted repair budget → stop and return to parent for replanning (never retry under a new label).

1. **Map** model state and actions one-to-one to code and atomic steps, exposing crash windows, lost volatile state and competing actors. Split model drift (approved contract change → update map and model) from implementation failure (keep contract).
2. **Check** invariant with an appropriate solver and prove non-vacuity: exercise every action, reach a successful execution, show a seeded fault fails. State bounds, assumptions and unrun checks.
3. **Replay** counterexample deterministically against implementation (fault timing, recovery, observable postcondition). For statecharts or shortest traces use [formal playbook](references/formal-models-and-statecharts.md) (TLA+/TLC, Alloy, Lean 4, Kani; Mermaid); presentation != proof.

**Depth**: Light (inline) | Standard (obligations + status) | Strict (transitive final-diff) | Tier 2 (mapped model, solver, replay).
