---
name: spec-workflow
description: "Route formal Specs and architectural rulings through Solo, blind Government/Opposition Debate, or independent-candidate Arena. Use as Lead or assigned bench seat; governs roster selection, draft sealing, critique and Spec promotion, not delivery or plan QA."
---

# Spec Workflow

Named Lead owns the boundary contract and alone publishes the final Spec (Solo: author; Debate: Government; Arena: Examiner/synthesizer, never candidate). Bench/external seats return drafts/critiques only in assigned notes—never patches, final Specs, or delivery dispatches. PM routes to Principal and coordinates delivery; zero plan QA.

Load by assignment: `first-principles-axiomatic-design` for FR/DP decomposition and open design choices; [delivery-authority](../delivery-authority/SKILL.md) for threat evidence, L1/L2, budgets, leases or pre-edit admission. Hold if a required skill is missing. Use `scout` for large static facts and `sherlock` for empirical/prototype spikes—never spawn a second architect. Forms: [Solo](references/solo.md), [Debate](references/debate.md), [Arena](references/arena.md), [seat](references/seat.md).

## 1. Tier Selection (Evaluate in Order)

The Lead alone selects the tier (1 → 2 → 3). If a PM dispatch or task note conflicts with the result (e.g. Solo, “Work alone” or “no panel/dispatch” without proof of all 5 Solo conditions), **hold** and ask PM to lift the restriction. Never downgrade silently. Only the Principal may waive Debate or Arena.

1. **Arena**: workspace/milestone lacks an approved local formal Spec (parent research != approval) OR irreversible global architecture/schema/paradigm shift. Propose 2–3 distinct-family candidates exploring **genuinely distinct structural or interaction designs** (never cosmetic rewordings), order, separate Examiner, and critique depth. Require Principal approval via PM before dispatch; seal all drafts before reveal; never downgrade/shrink unattended.
2. **Solo**: approved local baseline exists AND all 5 hold: unchanged cross-module contracts, persistent schemas, permission/security/specialist boundaries; not a 2nd-attempt architectural defect; zero open design tradeoffs. Unproven whitelist forbids Solo.
3. **Debate**: all other cases (Lead = Government + 1 different-family Opposition; never replace unavailable Opposition with Solo).

## 2. Roster Selection & Binding Verification

Select from a trusted workspace roster note by **participant ID, eligibility, independently established family, and approved order before resolving adapters** (never infer family from provider strings or treat two endpoints of one family as independent; Examiner excluded from Arena candidates).

Verify session availability and effective binding/effort from declared specialist defaults/options via startup-barrier readback before substantive work. External adapters map the seat to an isolated note (visual bridge: `gemini-visual-launch`, owned by active Lead who receives the wake; external worker alone claims/settles). On any unknown/mismatched binding, quota/route loss, or missing grant: **hold via PM**—no silent substitute, downgrade, proxy, or standing Send approval.

## 3. Commit-Before-Read & Bounded Critique (`<= 2` Rounds)

- **Round 1 (blind drafts)**: freeze identical brief + scout pack across fresh isolated contexts (zero shared history or peer notes). Seal every draft by `(author, note ID, revision, full SHA-256 content digest—not Git commit)` before reveal. In Debate, if the host cannot prove peer-wake buffering, **freeze Government Draft A before dispatching Opposition B** (giving B only the common inputs). External bridge reveal requires canonical report + full SHA-256 marker on the exact note + received matching Lead wake (not status/queued notice). Any pre-barrier leak or post-seal edit invalidates the stage (report to PM; rerun only in a clean session with approval).
- **Round 2 (critique)**: reveal after barrier; test counterexamples against shared FRs/constraints and log resolved vs retained dissent. External Round 2 keeps the same Lead, a fresh tagged handoff note, fresh single-Send approval, and a fresh Task (unless Principal directs reusing the verified Round-1 Task); never reopen Round 1. **Two rounds max—never a third.**
- **Ties**: factual, timing, or novel UI/interaction ties route **one bounded Sherlock spike** (including an isolated scratch **throwaway prototype** comparing 2–3 labeled variants side by side via timings/outputs/screenshots—disposable decision evidence only, **never merged into production**). Value ties route a 5-line scenario-to-codename card via PM to Principal and hold promotion. Synthesis never alters approved scope, FRs, ACs, or thresholds.

## 4. Promotion Gate

On stage convergence or Principal ruling, Lead applies [pre-edit admission](../delivery-authority/SKILL.md#classify-effects-and-admit-before-edits) (PM cannot approve leases for Lead; Tier-2 goes via PM to Principal first). For isolated/restricted leases, map every MUST to permitted definitions (exact names, closed schemas, joins, producer/consumer checks) before sealing; unresolved definitions block dispatch. Publish a `<= 1`-page (`<= 6 KB`) boundary contract + disjoint `@@@task` leases (`effect domains | files/exclusions | owner | wave/task + receipt | inputs | DoD | verification`), plus separate deferred items/residual risk and provenance/dissent audit trail. Hand Spec link to PM without dispatching implementation.
