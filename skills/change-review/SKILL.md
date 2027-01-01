---
name: change-review
description: "Dual-mode read-only review: PR diff (pr-review) or built-wave QA & external gate (wave-qa)."
---

# Change Review

Checkout is **read-only** (`0` edits/commits/remote posts/live exploit repro—static only). **Dispatch alone locks mode** (never infer from external provenance); hold on missing/ambiguous/contradictory dispatch or missing/wrong entry (no sibling fallback). Relaying verified verdict/proof needs no reload.

| Dispatch | Entry (bind manifest) |
| --- | --- |
| PM/Marshal wave or Tourney pre-bench | [references/wave-qa.md](references/wave-qa.md) |
| Standalone/human PR diff | [references/pr-review.md](references/pr-review.md) |

## Mode Boundaries (S2) & Provenance
- **Built-Wave QA**: built diffs only (no plans/Specs); needs current `HEAD` proof (static pre-bench != delivery); clean approves (clerical non-blocking). **Zero** edits, `@@@task`, fix dispatch, reruns, waivers, Principal contact; return via parent. External patches cannot self-certify: need independent `local-verification-run` + applicable `gui-e2e-verification` proof before QA (green != release).
- **PR Review**: needs a diff (missing -> withhold, `0` tasks), not always a build (reachable breach suffices); clean -> approve, `0` tasks. Permitted `@@@task` stays local; delegate only by existing task ID/dispatcher (never expand `teamAgents`).

## Shared Invariants (SSOT)
- **5-rung blast radius & siblings**: grep/prose != proof; check 1–2 outside-diff invariants: `(1)` claim -> `(2)` `file:line`/dep -> `(3)` trace -> `(4)` probe/mutant -> `(5)` live repro (rung/`unproven`); on bug/security fixes check sibling variants.
- **Run-proven, suppressions & S1**: keep reachable defects; merge causes; skip compiler/future/style nits; flag bug/safety suppressions; keep `@ts-expect-error` negative tests only if removal exposes solely intended error & valid input leaves it unused, plus rationale, licenses, quirks, FP ignores, RFC links. Enforce [verification-craft](../verification-craft/SKILL.md) S1 (`verification-craft/references/unit.md`; `verification-craft/references/harness.md`; mixed->both). Companions: `delivery-authority`, `defensive-code-assessment`.
