---
name: spec-workflow
description: "PM Debate, Sherlock Delta-Accept and interactive alignment. Separate Principal Constraints from Derived Targets by source; only spec-writer publishes. Tourneys stay out of loop."
---

# Spec Workflow

`spec-writer` **alone** writes and publishes the formal Spec (`<= 1`-page contract + `@@@task` blocks). **PM never writes or publishes `spec`.** PM owns Principal comms, triage and waves; zero repo/shell/GUI edits or plan QA.

Load on trigger: `first-principles-axiomatic-design` (FR/DP); [delivery-authority](../delivery-authority/SKILL.md) (hard stops, diff minimalism, YAGNI); hold if missing. Ground Specs in read-only repo/host facts (`scout` for large censuses, `sherlock` for disposable code/GUI probes—never ship blind "host capability unknown" docs or spawn another architect). Forms: [Debate](references/debate.md), [seat](references/seat.md). Major multi-paradigm designs stay outside PM's loop under [tourney](../tourney/SKILL.md) (`marshal`).

## 1. Single-Line PM Loop (Never Auto-Start Tourney)

Major designs come from top-level **Tourney** (`marshal`); PM implements the approved plan. During execution, route across three paths (no Consult):

1. **Direct**: local fixes and proven `NONE` / `HYPOTHESIS REVISION` (Sherlock in scratch only, no primary checkout or Spec edits; <= 15-line Remediation Brief + oracle; no contract or target change) → `implementor`. `USER GOAL CONFLICT` → Principal.
2. **Delta-Accept**: dispatch default `spec-writer` unchanged (Lead ≠ implementor; no family selection or model override). Check Sherlock's unique `ARCHITECTURAL` or `DERIVED TARGET` Proposed Spec Delta against §4 and adjacent boundaries without redoing diagnosis; autonomously publish only needed Spec/task changes. Open tradeoffs → Debate; replacing approved architecture requires Principal.
3. **Debate (PM Government vs. Distinct-Family `spec-writer` Opposition, `<= 2` Rounds)**: PM writes Draft A in an isolated Debate draft note (never `spec`) vs one distinct-family `spec-writer` Opposition. Use for formal Spec authoring or revision with open cross-module/schema/permission/workflow tradeoffs, second-attempt architectural defects, PM architectural proposals or declined Tourneys. Never skip or downgrade Debate if Opposition is unavailable—hold for Principal.
4. **Tourney Recommendation (Advisory Only)**: unsettled multi-paradigm milestone without approved local Spec (parent research != approval) or irreversible global storage/engine/protocol/perf shift → **Tourney Recommendation Card** to Principal (`why Debate is insufficient`, Design-Only vs Prototype, Debate fallback). Propose sibling `marshal` workspace only if approved; if declined, run **Debate**.

## 2. Debate Only: Select Independent Opposition

For blind Debate, separate family selection from endpoint choice:
- Group declared native `spec-writer` options by **independently established model family** (never infer from provider strings). Resolve eligibility via `approved workspace roster note > Principal global rules/memory > environment catalog & option hints`: **`standard`** vs **`reserve`**. `modelOptions` is a transport catalog, not Debate priority.
- **Debate seat**: pick a `standard` native `spec-writer` family **distinct from PM's actual family** before transport (`reserve` only if Principal directs; post-Sherlock with `>= 3` standard families, prefer distinct from both PM and `sherlock`, strictly distinct from PM at minimum). Require **explicit-specialist startup-barrier readback** (identity, actual family, binding, effort); stop misbound seats and hold. If no distinct eligible native family exists, **hold for Principal**—never silently use `reserve` or PM's family. External bridges (`gemini-visual-launch`) belong to `marshal`, not PM Debate.

## 3. Commit-Before-Read & Bounded Critique (`<= 2` Rounds)

- **Round 1 (Blind Drafts)**: PM freezes common brief + `scout`/Sherlock pack, writes **Draft A** in an isolated **Debate draft note** (never `spec`) and **seals Draft A** `(author, note ID, rev, full SHA-256—not Git)` **before** dispatching Opposition `spec-writer` (common inputs only, never Draft A). Seal **Draft B** identically before reveal. Pre-barrier leaks or post-seal edits invalidate the stage (stop, notify Principal, rerun clean).
- **Round 2 (`<= 2` Rounds Max)**: reveal verified seals; exchange counterexamples against shared User Goals/constraints; log resolved vs retained dissent. **PM has zero unilateral override over `spec-writer`.** No 3rd round.
- **Ties**: factual/timing/UI ties → **one bounded `sherlock` spike** (isolated scratch throwaway prototype of 2–3 labeled variants, never merged). Value/unresolved ties → [five-line value tie card](references/debate.md#five-line-value-tie-card) to Principal and hold promotion.

## 4. Promotion by provenance

Carry source through freeze, Debate and handoff. Numbers, C/AC labels, winning prototypes or blanket Spec approval confer no authority; keep uncertain legacy obligations pending source resolution.

- **Principal Constraints (Binding)**: cite Principal-set goals, exclusions, explicit promises/SLAs and governing external contracts. Keep correctness, safety and non-regression invariants; only Principal changes commitments. Mandatory safeguards stay active.
- **Design Hypotheses & Derived Targets (Revisable)**: internal tactics and prototype/agent estimates; record source and governing assumption per target. Only explicit Principal adoption of a specific target as a promise promotes it.
- **Target Delta-Accept**: keep old gate until replaced. Require a disproven premise + matched guarded production controls isolating its cost. Recompute from independent reference using predeclared calibration, preserving headroom; show arithmetic, never copy candidate measurement. Compare candidate vs reference separately: even below budget, any real regression, defect or constraint breach blocks. Preserve workload, oracle, guards and error policy. Record `old → new | premise | calculation + proof | Lead` in one line. Lead publication → independent QA of built work, never auto-acceptance.

Apply `verification-craft/references/harness.md` M5 in drafts, Debate and promotion: use actual steady events + independent completeness oracle; keep matched controls for separable work. Absolute cost cannot prove an incremental cap; only a Principal ruling replaces that promise, then publish new terms and verification tasks. For global limits, admission, wire or metric changes, reconcile every mandatory prior-contract case/invariant incl. error precedence and rollback; record evidence or unaffected rationale, block gaps/conflicts. Assign pending runtime checks to earliest owner, not a pre-publication build.

After Delta-Accept, Debate convergence or ruling, `spec-writer` checks code/host boundaries and alone publishes the Spec (<= 1 page, <= 6 KB in [workspace note](../delivery-authority/SKILL.md)) separating binding commitments from revisable tactics and targets.

- **Tasks** (`@@@task`): outcome | verification | expected area. Coarse partitions only for concurrent implementors; no line-level gates. Cite Debate/Sherlock; return link to PM, never dispatch.

## 5. Interactive Proposal Alignment (Principal-in-the-Loop)

When Principal requests interactive multi-decision alignment before Spec promotion or coding (outside blind 2-seat Debate):
- **Research before asking**: inspect repo code and boundaries until reading stops improving proposals; never ask Principal what repo or host inspection answers.
- **Blast-radius-ordered proposals**: present `4–10` numbered opinionated proposals (`1..N`) per round (defer downstream minutiae until structural choices settle), ordered **highest plan blast-radius if rejected first**. Pair each recommendation with concise rationale + lettered alternatives (`A, B, C`); put bulky rationale or visual comparisons in a workspace note/companion doc—never emit raw HTML or `<details>` in chat.
- **Shorthand**: `accept` locks all; `3b` locks 1–2 as proposed and picks 3B (later items unread; reshape them); `implement` locks remaining recommendations and proceeds to promotion or authorized execution. Locks preserve §4 provenance. Open each follow-up with a one-line decision delta + open count.
