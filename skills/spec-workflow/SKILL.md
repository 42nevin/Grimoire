---
name: spec-workflow
description: "Route formal Specs and architectural rulings through Solo, blind Debate, or independent Arena; governs family enumeration, sealing, critique, and Spec promotion."
---

# Spec Workflow

Named Lead owns the boundary contract and alone publishes the final Spec (Solo: author; Debate: Government; Arena: Examiner/synthesizer, never candidate). Bench/external seats return drafts/critiques only in assigned notes—never patches, final Specs, or delivery dispatches. PM routes to Principal and coordinates delivery; zero plan QA.

Load as triggered: `first-principles-axiomatic-design` for FR/DP decomposition; [delivery-authority](../delivery-authority/SKILL.md) for threat evidence, L1/L2, budgets, leases, or pre-edit admission. Hold if a needed skill is missing. Use `scout` for large static facts and `sherlock` for spikes—never spawn a second architect. Forms: [Solo](references/solo.md), [Debate](references/debate.md), [Arena](references/arena.md), [seat](references/seat.md).

## 1. Tier Selection (Evaluate in Order)

Lead alone picks the tier (1 → 2 → 3). If PM dispatch/notes conflict (e.g. Solo, “Work alone”, “no panel/dispatch” without all 5 Solo proofs), **hold** and ask PM to lift it; never downgrade silently. Only Principal may waive Debate or Arena.

1. **Arena**: workspace/milestone lacks an approved local formal Spec (parent research != approval) OR irreversible global architecture/schema/paradigm shift. Propose 2–3 distinct-family candidates with **genuinely distinct structural/interaction designs**, order, separate Examiner, and critique depth. Require Principal approval via PM before dispatch; seal all drafts before reveal; never downgrade/shrink unattended.
2. **Solo**: approved local baseline AND all 5 hold: unchanged cross-module contracts, schemas, permission/security/specialist boundaries; not a 2nd-attempt architectural defect; zero open tradeoffs. Unproven whitelist forbids Solo.
3. **Debate**: all other cases (Lead = Government + 1 distinct-family Opposition; never replace unavailable Opposition with Solo).

## 2. Family Enumeration, Roster & Binding

Before proposing Arena candidates or Debate Opposition, enumerate **every independently established model family** available—declared native specialist options and configured external bridge adapters (e.g., installed visual/external bridge skills like `gemini-visual-launch`), deduplicating same-family endpoints (never infer family from provider strings; Examiner excluded from Arena candidates). **Approval gates govern execution, never candidate visibility**: never omit an external/bridge family from Arena option cards or Debate Opposition options because it needs approval; list it explicitly as an option requiring Principal external-send/consent approval before dispatch.

When an approved roster note fixes the lineup, select and judge by **participant ID, eligibility, independent family, and approved order before resolving adapters** (transport-independent). Verify availability and binding/effort from declared specialist defaults/options via explicit-specialist startup-barrier readback before work. External adapters map to an isolated note (owned by active Lead receiving the wake; external worker alone claims/settles). On unknown/mismatched binding, quota/route loss, or missing grant: **hold via PM**—no silent substitute, downgrade, proxy, or standing Send approval.

## 3. Commit-Before-Read & Bounded Critique (`<= 2` Rounds)

- **Round 1 (blind drafts)**: freeze identical brief + scout pack across isolated contexts (no shared history or peer notes). Seal each draft by `(author, note ID, revision, full SHA-256 content digest—not Git)` before reveal. In Debate, if the host cannot prove peer-wake buffering, **freeze Government Draft A before dispatching Opposition B** (common inputs only). External bridge reveal requires canonical report + full SHA-256 marker on the exact note + received matching Lead wake (not status/queued). Any pre-barrier leak or post-seal edit invalidates the stage (report to PM; rerun only in a clean session with approval).
- **Round 2 (critique)**: reveal after barrier; test counterexamples against shared FRs/constraints and log resolved vs retained dissent. External Round 2 keeps the same Lead, fresh tagged handoff note, fresh single-Send approval, and fresh Task (unless Principal directs reusing the verified Round-1 Task); never reopen Round 1. **Two rounds max.**
- **Ties**: factual, timing, or novel UI/interaction ties route **one bounded Sherlock spike** (isolated scratch **throwaway prototype** comparing 2–3 labeled variants side by side via timings/outputs/screenshots—disposable decision evidence, **never merged**). Value ties route a 5-line scenario-to-codename card via PM to Principal and hold promotion. Synthesis never alters approved scope, FRs, ACs, or thresholds.

## 4. Promotion Gate

On convergence or Principal ruling, Lead applies [pre-edit admission](../delivery-authority/SKILL.md#3-effects-substance-over-ceremony--pre-edit-admission) (PM cannot approve leases for Lead; Tier-2 goes via PM to Principal first). For isolated/restricted leases, map every MUST to permitted definitions (exact names, closed schemas, joins, producer/consumer checks) before sealing; unresolved definitions block dispatch. Publish a `<= 1`-page (`<= 6 KB`) boundary contract + disjoint `@@@task` leases (`effect domains | files/exclusions | owner | wave/task + receipt | inputs | DoD | verification`), plus deferred items/residual risk and provenance/dissent audit trail. Hand Spec link to PM without dispatching implementation.
