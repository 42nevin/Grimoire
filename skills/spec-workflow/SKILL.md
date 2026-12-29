---
name: spec-workflow
description: "Govern PM-loop formal Specs via blind Debate (PM Government vs. distinct-family spec-writer Opposition), post-Sherlock Spec Delta-Accept, and Principal-in-the-loop proposal alignment; separate binding User Goals from revisable Design Hypotheses and escalate Tourneys out of loop."
---

# Spec Workflow

`spec-writer` **alone** writes and publishes the formal Spec (`<= 1`-page contract + `@@@task` blocks). **PM never writes or publishes `spec`.** PM owns Principal comms, triage, and waves; zero repo/shell/GUI edits and zero plan QA.

Load as triggered: `first-principles-axiomatic-design` (FR/DP); [delivery-authority](../delivery-authority/SKILL.md) (hard stops, diff minimalism, YAGNI). Hold if missing. Ground Specs in read-only repo/host facts (`scout` for large censuses, `sherlock` for disposable code/GUI probes—never ship blind "host capability unknown" docs; never spawn another architect). Forms: [Debate](references/debate.md), [seat](references/seat.md). Major multi-paradigm designs belong outside PM's loop under [tourney](../tourney/SKILL.md) (`marshal`).

## 1. Single-Line PM Loop (Never Auto-Start Tourney)

Major designs come from top-level **Tourney** (`marshal`); PM implements the approved plan. During execution, route across three paths (no Consult mode):

1. **PM Direct / Sherlock Bypass (Zero `spec-writer` Hop)**: routine fixes, local internal adjustments, and `sherlock`-verified `NONE` or `HYPOTHESIS REVISION` fixes (revisable Design Hypothesis changed while User Goals/ACs & cross-module contracts hold; attach Sherlock's `<= 15`-line Remediation Brief) go directly to `implementor`. `USER GOAL CONFLICT` goes directly to Principal.
2. **Post-Sherlock Spec Delta-Accept (`spec-writer`, No Re-Derivation)**: when `sherlock` returns `ARCHITECTURAL` with a unique verified `Proposed Spec Delta` (zero open tradeoff), `spec-writer` verifies **only** consistency with binding User Goals/Non-Goals/ACs and adjacent boundaries—never re-investigating root cause—and publishes the minimal Spec/`@@@task` delta (flag real conflicts for Debate). **Prefer a declared `standard` `spec-writer` family distinct from `sherlock`'s actual family when available** (cross-family sanity check vs. same-family echo; fall back to default `spec-writer` Delta-Accept without holding if unavailable).
3. **Debate (PM Government vs. Distinct-Family `spec-writer` Opposition, `<= 2` Rounds)**: PM writes Draft A in an isolated Debate draft note (never `spec`) vs. one distinct-family `spec-writer` Opposition. Use for formal Spec authoring/revision with open cross-module/schema/permission/workflow tradeoffs, 2nd-attempt architectural defects, PM architectural proposals, or declined Tourneys. Never skip/downgrade Debate when Opposition is unavailable—hold for Principal.
4. **Tourney Recommendation (Advisory Only)**: unsettled multi-paradigm milestone without an approved local Spec (parent research != approval) or irreversible global storage/engine/protocol/perf shift → **Tourney Recommendation Card** to Principal (`why Debate is insufficient`, Design-Only vs. Prototype, Debate fallback). Propose sibling `marshal` workspace only if approved; if declined, run **Debate**.

## 2. Decoupled Family Selection (`Method × Family × Endpoint`)

Keep **Method** (§1), **Model Family**, and **Endpoint** orthogonal:
- Group declared native `spec-writer` options by **independently established model family** (never infer from provider strings). Resolve eligibility from `approved workspace roster note > Principal global rules/memory > environment catalog & option hints`: **`standard`** vs. **`reserve`**. `modelOptions` is a transport catalog, not Debate priority.
- **Debate seat**: pick a `standard` native `spec-writer` family **distinct from PM's actual family** before transport (`reserve` only if Principal directs; post-Sherlock with `>= 3` standard families, prefer distinct from both PM and `sherlock`, strictly distinct from PM at minimum). Require **explicit-specialist startup-barrier readback** (identity, actual family, binding, effort); stop misbound seats and hold. If no distinct eligible native family is available, **hold for Principal**—never silently use `reserve` or PM's family. External bridges (`gemini-visual-launch`) belong to `marshal`, not PM Debate.

## 3. Commit-Before-Read & Bounded Critique (`<= 2` Rounds)

- **Round 1 (Blind Drafts)**: PM freezes common brief + `scout`/Sherlock pack, writes **Draft A** in an isolated **Debate draft note** (never `spec`), and **seals Draft A** `(author, note ID, rev, full SHA-256—not Git)` **before** dispatching Opposition `spec-writer` (common inputs only, never Draft A). Seal **Draft B** identically before reveal. Pre-barrier leaks or post-seal edits invalidate the stage (stop, notify Principal, rerun clean).
- **Round 2 (`<= 2` Rounds Max)**: reveal verified seals; exchange counterexamples against shared User Goals/constraints; log resolved vs. retained dissent. **PM has zero unilateral override over `spec-writer`.** No 3rd round.
- **Ties**: factual/timing/UI ties → **one bounded `sherlock` spike** (isolated scratch throwaway prototype comparing 2–3 labeled variants—never merged). Value/unresolved ties → [five-line value tie card](references/debate.md#five-line-value-tie-card) to Principal and hold promotion.

## 4. Promotion Gate (`spec-writer` Alone — Goals vs. Revisable Tactics)

For event sampling or prototype comparisons, apply `verification-harness-design` M5 in drafts, Debate and promotion. Name the independent source of expected events. Replacing a binding incremental cost cap with an absolute budget changes the AC; it doesn't prove compliance.

For changes to global limits, admission or wire rules, or acceptance metrics, check the delta against every mandatory case and invariant in the prior binding contract. Can earlier rejection mask a required error or rollback? Record evidence or why unaffected. Hold conflicts or omissions. Once design compatibility is established, assign pending runtime checks to the earliest owning task; don't require a build to publish the Spec.

On verified Delta-Accept, Debate convergence, or Principal ruling, **`spec-writer` alone** checks code/host boundaries and publishes the formal Spec body (`<= 1` page, `<= 6 KB`, within the [workspace note](../delivery-authority/SKILL.md)) separating:
1. **User Goals, Non-Goals & Acceptance Criteria (Binding)**: only Principal may relax or change these.
2. **Design Hypotheses / Approach (Revisable)**: internal tactics explicitly revisable on contradiction or disproportionate complexity (default YAGNI; proportionate threat checks only at real security/untrusted-input/privilege/data-loss boundaries).
3. **Tasks (`@@@task`)**: concise slices (`outcome | verification | expected area`), coarse module/dir hints **only** for concurrent implementors—never line-level stop-gates. Include Debate/Sherlock provenance; return Spec link to PM without dispatching delivery.

## 5. Interactive Proposal Alignment (Principal-in-the-Loop)

When Principal asks to align on a multi-decision plan interactively before Spec promotion or coding (outside blind 2-seat Debate):
- **Research before asking**: inspect repository code and boundaries until further reading stops improving proposals; never ask Principal what repo or host inspection answers.
- **Blast-radius-ordered proposals**: present `4–10` numbered opinionated proposals (`1..N`) per round (defer downstream minutiae until structural choices settle), ordered **highest plan blast-radius if rejected first**. Pair each recommended position with concise rationale and lettered alternatives (`A, B, C`); put bulky rationale or visual comparisons in a workspace note/companion doc—never emit raw HTML or `<details>` tags in chat.
- **Terse shorthand loop**: accept compact replies (`accept` = lock `1..N`; `3b` = lock `1..2` as proposed, select `3B`, and treat `4..N` as **unread** so follow-up proposals reshape around `3B`; `implement` = lock remaining open proposals as recommended and proceed to Spec promotion or authorized execution). Open follow-up rounds with a 1-line locked-decision delta and open-proposal count.
