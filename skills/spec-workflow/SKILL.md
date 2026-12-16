---
name: spec-workflow
description: "Route PM-loop formal Specs and architectural rulings through Consult or blind Debate (PM Government vs. distinct-family spec-writer Opposition); escalates Tourney recommendations out of loop."
---

# Spec Workflow

`spec-writer` **alone** writes and publishes the formal Spec (`<= 1`-page boundary contract + disjoint `@@@task` leases) and owns causal re-leasing. **PM never writes or publishes the formal Spec or delivery leases**—not in Consult, not in Debate. PM owns Principal comms, budgets, delivery dispatch, and Consult/Debate triage; zero repo/shell/GUI edits and zero plan QA.

Load as triggered: `first-principles-axiomatic-design` for FR/DP decomposition; [delivery-authority](../delivery-authority/SKILL.md) for threat evidence, L1/L2, budgets, leases, or pre-edit admission. Hold if a needed skill is missing. Use `scout` for large static facts and `sherlock` for bounded spikes—`spec-writer` never spawns another architect. Forms: [Consult](references/consult.md), [Debate](references/debate.md), [seat](references/seat.md). Standalone multi-family competitions belong strictly outside the PM loop under [tourney](../tourney/SKILL.md) (`marshal`).

## 1. Mode Selection (PM Execution Loop Only)

PM and `spec-writer` route in-loop architectural work strictly between **Consult** and **Debate**—**never auto-start a Tourney inside the PM loop**:

1. **Consult** (formerly Solo): PM gives **no design opinion** and delegates directly to `spec-writer`, who designs and publishes the Spec/leases (PM executes Tier-1 or relays Tier-2 to Principal). Use for local/code-internal specs, runtime re-leases (`[NEEDS SPEC-WRITER RULING]`), single-owner fixes, or settled boundaries with no open cross-module/schema/security/workflow tradeoffs and no competing PM architectural thesis.
2. **Debate**: **PM = Government** (writes Government Draft A in an isolated Debate draft note—never the `spec` note) vs. one **distinct-family `spec-writer` = blind Opposition** (`<= 2` rounds). Use for cross-module contract/schema/permission/workflow changes with open tradeoffs, 2nd-attempt architectural defects, or whenever PM holds an independent product/boundary proposal needing blind cross-family falsification. Never silently downgrade Debate to Consult when an independent Opposition family is unavailable—hold for Principal.
3. **Tourney Recommendation (Advisory Only)**: when a problem exceeds 2-seat Debate—e.g. an unsettled multi-paradigm milestone without an approved local formal Spec (parent research != approval) or an irreversible global storage/engine/protocol/performance shift needing competing full designs or prototypes—`spec-writer` or PM sends Principal a concise **Tourney Recommendation Card** (why Debate is insufficient, Design-Only vs. Prototype Tourney, plus the fallback to stay in-loop via Debate). Only after Principal approves does PM propose a dedicated sibling `marshal` workspace; if Principal declines, proceed with in-loop Debate.

## 2. Decoupled Family Selection for Debate (`Method × Family × Endpoint`)

Keep **Method** (§1), **Model Family** (epistemic independence & tier eligibility), and **Endpoint/Transport** orthogonal:

- **Family pool & eligibility**: group declared native `spec-writer` options by **independently established model family** (never infer family from provider strings). Resolve eligibility from `approved workspace roster note > Principal global rules/memory > environment catalog & option hints`: **`standard`** (`Debate + Tourney`) vs. **`reserve`** (`Tourney 3rd seat or explicit Principal request only`—excluded from default Debate). Specialist `modelOptions` is a **native transport catalog**, not Debate priority.
- **Distinct Opposition & startup barrier**: select a `standard` native `spec-writer` family **distinct from PM's actual effective model family** before resolving transport (use `reserve` only on explicit Principal request). Every `spec-writer` dispatch requires **explicit-specialist startup-barrier readback** (specialist identity, actual family, binding, effort) before work; **stop any misbound seat before work** and hold for Principal. If no distinct eligible native family is available, **hold for Principal**—never silently swap to `reserve`, reuse PM's family, or downgrade to Consult. External visual bridges for architecture review (`gemini-visual-launch`) belong to top-level `marshal`, not PM-loop Debate (PM has no LCU/shell access).

## 3. Commit-Before-Read & Bounded Critique (`<= 2` Rounds)

- **Round 1 (Blind Drafts)**: PM freezes the identical common brief + `scout` pack, authors **Government Draft A** in a dedicated **Debate draft note** (never in `spec`), and **seals Draft A** by `(author, note ID, revision, full SHA-256 content digest—not Git)` **before** dispatching Opposition `spec-writer` (giving `spec-writer` common inputs only—never Draft A). `spec-writer` returns **Opposition Draft B** in its own isolated note, sealed identically before reveal. Any pre-barrier leak or post-seal edit invalidates the stage (stop, report to Principal, rerun only in a clean session with approval).
- **Round 2 (Critique, `<= 2` Rounds Max)**: reveal both verified seals; test counterexamples against shared FRs/constraints and log resolved vs. retained dissent. **PM has zero unilateral override over `spec-writer`.** Never run a 3rd Debate round.
- **Ties**: factual, timing, or novel UI/interaction ties route **one bounded `sherlock` spike** (isolated scratch **throwaway prototype** comparing 2–3 labeled variants side by side via timings/outputs/screenshots—disposable decision evidence, **never merged**). Value or unresolved architectural ties route a [five-line value tie card](references/debate.md#five-line-value-tie-card) via PM to Principal and hold Spec promotion until Principal rules.

## 4. Promotion Gate (`spec-writer` Alone)

On Consult completion, Debate convergence, or Principal tie ruling, **`spec-writer` alone** verifies exact code-level paths/symbols, applies [pre-edit admission](../delivery-authority/SKILL.md#3-effects-substance-over-ceremony--pre-edit-admission) (PM cannot approve file leases; Tier-2 goes via PM to Principal first), maps every isolated MUST to permitted definitions (exact names, closed schemas, joins, producer/consumer checks) before sealing, and publishes the `<= 1`-page (`<= 6 KB`) formal Spec boundary contract + disjoint `@@@task` leases (`effect domains | files/exclusions | owner | wave/task + receipt | inputs | DoD | verification`), plus deferred items/residual risk and Debate provenance/dissent audit trail. Hand the Spec link to PM without dispatching implementation.
