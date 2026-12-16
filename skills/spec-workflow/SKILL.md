---
name: spec-workflow
description: "Route PM-loop formal Specs through Consult or blind Debate (PM Government vs. distinct-family spec-writer Opposition); separate binding User Goals from revisable Design Hypotheses and escalate Tourneys out of loop."
---

# Spec Workflow

`spec-writer` **alone** writes and publishes the formal Spec (`<= 1`-page contract + `@@@task` blocks). **PM never writes or publishes the formal Spec**—not in Consult, not in Debate. PM owns Principal comms, triage, and wave coordination; zero repo/shell/GUI edits and zero plan QA.

Load as triggered: `first-principles-axiomatic-design` (FR/DP); [delivery-authority](../delivery-authority/SKILL.md) (hard stops, diff minimalism, YAGNI). Hold if missing. Ground Specs in read-only repo/host facts (`scout` for large censuses, `sherlock` for spikes—never ship blind "host capability unknown" docs; never spawn another architect). Forms: [Consult](references/consult.md), [Debate](references/debate.md), [seat](references/seat.md). Multi-family competitions belong strictly outside PM's loop under [tourney](../tourney/SKILL.md) (`marshal`).

## 1. Mode Selection (PM Execution Loop Only)

Route in-loop architecture strictly between **Consult** and **Debate**—**never auto-start a Tourney in-loop**:

1. **Consult**: PM gives **no design opinion** and delegates to `spec-writer`, who designs and publishes the Spec (PM executes local work or escalates Principal hard stops). Use for local/code-internal designs, single-owner changes, or settled paths with no open cross-module/schema/security/workflow tradeoffs and no competing PM thesis.
2. **Debate**: **PM = Government** (writes Draft A in an isolated Debate draft note—never `spec`) vs. one **distinct-family `spec-writer` = blind Opposition** (`<= 2` rounds). Use for cross-module contract/schema/permission/workflow changes with open tradeoffs, 2nd-attempt architectural defects, or when PM holds an independent proposal needing cross-family challenge. Never silently downgrade Debate to Consult when Opposition is unavailable—hold for Principal.
3. **Tourney Recommendation (Advisory Only)**: beyond 2-seat Debate (unsettled multi-paradigm milestone without an approved local Spec—parent research != approval—or irreversible global storage/engine/protocol/perf shift), emit a **Tourney Recommendation Card** to Principal (`why Debate is insufficient`, Design-Only vs. Prototype, plus in-loop Debate fallback). Propose a sibling `marshal` workspace only after Principal approves; if declined, run Debate.

## 2. Decoupled Family Selection for Debate (`Method × Family × Endpoint`)

Keep **Method** (§1), **Model Family**, and **Endpoint** orthogonal:
- Group declared native `spec-writer` options by **independently established model family** (never infer from provider strings). Resolve eligibility from `approved workspace roster note > Principal global rules/memory > environment catalog & option hints`: **`standard`** (`Debate + Tourney`) vs. **`reserve`** (`Tourney 3rd seat or explicit Principal request only`, excluded from default Debate). `modelOptions` is a transport catalog, not Debate priority.
- Pick a `standard` native `spec-writer` family **distinct from PM's actual model family** before resolving transport (`reserve` only if Principal directs). Require **explicit-specialist startup-barrier readback** (identity, actual family, binding, effort) before work; stop misbound seats and hold for Principal. If no distinct eligible native family is available, **hold for Principal**—never silently pull in `reserve`, reuse PM's family, or downgrade to Consult. External visual bridges (`gemini-visual-launch`) belong to top-level `marshal`, not PM-loop Debate.

## 3. Commit-Before-Read & Bounded Critique (`<= 2` Rounds)

- **Round 1 (Blind Drafts)**: PM freezes identical common brief + `scout` pack, writes **Draft A** in an isolated **Debate draft note** (never `spec`), and **seals Draft A** `(author, note ID, rev, full SHA-256—not Git)` **before** dispatching Opposition `spec-writer` (common inputs only, never Draft A). Seal **Draft B** identically before reveal. Any pre-barrier leak or post-seal edit invalidates the stage (stop, notify Principal, rerun only in a clean session).
- **Round 2 (Critique, `<= 2` Rounds Max)**: reveal both verified seals; exchange counterexamples against shared User Goals/constraints and log resolved vs. retained dissent. **PM has zero unilateral override over `spec-writer`.** No 3rd round.
- **Ties**: factual/timing/UI ties → **one bounded `sherlock` spike** (isolated scratch throwaway prototype comparing 2–3 labeled variants—disposable evidence, **never merged**). Value/unresolved ties → [five-line value tie card](references/debate.md#five-line-value-tie-card) to Principal and hold promotion.

## 4. Promotion Gate (`spec-writer` Alone — Goals vs. Revisable Tactics)

On Consult completion, Debate convergence, or Principal ruling, **`spec-writer` alone** verifies code/host boundaries and publishes a `<= 1`-page (`<= 6 KB`) formal Spec separating:
1. **User Goals, Non-Goals & Acceptance Criteria (Binding)**: what the user asked for—only Principal may relax or change these.
2. **Design Hypotheses / Approach (Revisable)**: internal tactics explicitly marked revisable—if code or evidence contradicts a tactic or causes disproportionate complexity, surface a simpler alternative satisfying User Goals (default YAGNI; proportionate threat checks only at real security/untrusted-input/privilege/data-loss boundaries).
3. **Tasks (`@@@task`)**: concise slices (`outcome | verification | expected area`), with coarse module/dir hints **only** for concurrent implementors to avoid merge conflicts—never a line-level stop-gate. Include Debate dissent/provenance; hand Spec link to PM without dispatching delivery.
