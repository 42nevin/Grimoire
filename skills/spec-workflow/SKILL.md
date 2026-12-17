---
name: spec-workflow
description: "Route PM-loop formal Specs and architectural rulings through Consult or blind Debate (PM Government vs. distinct-family spec-writer Opposition); escalates Tourney recommendations out of loop."
---

# Spec Workflow

`spec-writer` **alone** writes and publishes the formal Spec (`<= 1`-page boundary contract + disjoint `@@@task` leases) and owns causal re-leasing. **PM never writes or publishes the formal Spec or leases** (neither in Consult nor Debate). PM owns Principal comms, budgets, delivery dispatch, and Consult/Debate triage; zero repo/shell/GUI edits or plan QA.

Companions & forms (hold if missing): `first-principles-axiomatic-design` | [delivery-authority](../delivery-authority/SKILL.md) | [Consult](references/consult.md), [Debate](references/debate.md), [seat](references/seat.md). Use `scout` for large static facts and `sherlock` for bounded spikes (never nested `spec-writer`). Multi-family competitions run out-of-loop under [tourney](../tourney/SKILL.md) (`marshal`).

## 1. Mode Selection (PM Loop Only — Never Auto-Start Tourney)

1. **Consult**: PM states **zero design opinion** and delegates to `spec-writer` to author/publish Spec + leases (PM executes Tier-1 or relays Tier-2). Fit: code-internal specs, runtime re-leases (`[NEEDS SPEC-WRITER RULING]`), single-owner fixes, or settled boundaries with no cross-module/schema/security/workflow tradeoff or competing PM thesis.
2. **Debate**: **PM = Government** (seals Draft A in an isolated Debate draft note—never `spec`) vs. 1 **distinct-family `spec-writer` = blind Opposition** (`<= 2` rounds). Fit: cross-module contract/schema/permission/workflow tradeoffs, 2nd-attempt architectural defects, or any independent PM boundary thesis needing blind cross-family falsification. Never silently downgrade Debate to Consult if a distinct family is unavailable—hold for Principal.
3. **Tourney Recommendation (Advisory)**: when scope exceeds 2-seat Debate (unsettled multi-paradigm milestone without an approved Spec, or irreversible global storage/engine/protocol/perf shift), send Principal a **Tourney Recommendation Card** (why Debate is insufficient, Design-Only vs Prototype, plus in-loop Debate fallback). Propose a sibling `marshal` workspace only after Principal approves; if declined, run Debate.

## 2. Debate Family Selection (`Method × Family × Endpoint`)

- **Pool & tiers**: group native `spec-writer` options by **independent model family** (never infer from provider strings). Resolve via `workspace roster note > Principal rules/memory > catalog/hints`: **`standard`** (`Debate + Tourney`) vs **`reserve`** (`Tourney 3rd seat / explicit Principal ask only`—excluded from default Debate). `modelOptions` is a transport list, not Debate priority.
- **Distinct Opposition & startup barrier**: pick a `standard` native `spec-writer` family **distinct from PM's actual effective family** (`reserve` only on Principal ask). Require **explicit-specialist startup-barrier readback** (identity, actual family, binding, effort) before work; stop misbound seats and hold for Principal if no distinct eligible family exists (never reuse PM's family, auto-pick `reserve`, or downgrade to Consult). External visual bridges (`gemini-visual-launch`) belong to `marshal`, not PM Debate.

## 3. Commit-Before-Read & Critique (`<= 2` Rounds)

- **Round 1**: PM freezes common brief + `scout` pack, writes **Gov Draft A** in an isolated Debate note (never `spec`), and **seals Draft A** `(author, note ID, rev, full SHA-256 content digest—not Git)` **before** dispatching Opposition `spec-writer` with common inputs only. `spec-writer` seals **Opp Draft B** in its own note before reveal. Pre-barrier leaks or post-seal edits invalidate the stage.
- **Round 2 (`<= 2` rounds max)**: verify both seals unchanged, exchange drafts, test counterexamples against shared FRs/constraints, and log resolved vs retained dissent (**zero PM unilateral override**; no Round 3).
- **Ties**: factual/timing/UI ties → `1` bounded `sherlock` scratch throwaway prototype comparing `2–3` variants (`0` merged code). Value/architectural ties → [five-line value tie card](references/debate.md#five-line-value-tie-card) to Principal and hold promotion.

## 4. Promotion Gate (`spec-writer` Alone)

After Consult, Debate convergence, or Principal ruling, **`spec-writer` alone** verifies code paths/symbols, runs [pre-edit admission](../delivery-authority/SKILL.md#3-effects-substance-over-ceremony--pre-edit-admission) (Tier-2 via PM first), proves isolated MUSTs derivable from closed definitions/schemas/joins, and publishes the `<= 1`-page (`<= 6 KB`) formal Spec + disjoint `@@@task` leases (`effects | files/exclusions | owner | wave/task + receipt | inputs | DoD | verification`), deferred risk, and Debate dissent trail—returning the Spec link to PM without dispatching delivery.
