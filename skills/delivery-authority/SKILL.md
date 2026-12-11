---
name: delivery-authority
description: "Set effect-domain budgets, audit threat evidence and L1/L2 scope, and decide whether an edit needs a causal lease or Principal approval."
---

# Delivery authority

This procedure grants no tools or permissions. The product manager (PM) is the Principal's entry point and sets/audits wave budgets, not source, shell, GUI, technical rulings, or QA. The named Lead owns technical contracts and lease rulings, not delivery dispatch. PM cannot self-approve lease changes or waive defects.

## Select track and bound the wave

- **Direct, Lean by default**: routine fix/small feature to implementor; settled in-budget zero-code runbook to test-runner. No architect, Arena, or plan review.
- **Architectural, Standard by default**: milestone, cross-module contract, or unresolved structural defect to the lead architect first; follow [spec-workflow](../spec-workflow/SKILL.md) for tier, independent seats, synthesis and reveal. Hardened requires explicit Principal intent. Confirm direction against the fact pack; solicit scout only for a large census.
- Write one dispatch line: **Lean | Standard | Hardened** + **Risk-Domain envelope** (Product/Runtime constraints and structural/Surface ceiling: state, locks, contracts, dependencies, bytes, latency; Verification/Tooling fidelity; reserved subdomains) + **Verify/Tools** (Fast-Local | Targeted-Integration | Full-Heavy, runtime, one-off acceptance vs permanent CI load, paid APIs/blind eval/live GUI/VM/human actions). Lean forbids those extra tools/actions; Standard uses an explicit PM allowlist within existing authority. No self-added tools.
- Freeze disjoint task scopes: title, effect domains, files/exclusions, owner, inputs, DoD and verification. Bind each execution lease to wave/task and matching receipt, not a single SHA or blind CLI flags. Dispatch by task ID with explicit permitted specialist and verify binding (provider/model/effort vs configured default or declared option) before work; hold mismatches. Watch for returns; collect parallel disjoint work after all. Implementor preserves positive contracts, never silences failures or relaxes assertions; use [xunit-test-patterns](../xunit-test-patterns/SKILL.md) for production-bound oracles, including a one-line mutation that turns a boundary test red.

## Classify effects and admit before edits

File leases bound blast radius, not owner authority. Classify by actual effect, not location or number of files; mixed edits inherit every affected domain.

- **Product/Runtime:** preserve approved L1 and the structural ceiling. No extra behavior even in a leased file: no unrequested features, private-storage parsers, strict flags or speculative abstractions. Propose extras through PM, not by hiding them in a leased edit.
- **Verification/Tooling (Measurement Fidelity):** retain every required result, assertion, threshold and gate; no weakened assertions, lowered bars, skipped checks, missing rows or self-added tools. Preserve the Verify/Tools ceiling, including the difference between a one-off acceptance sample and permanent CI cost.
- **External/Host/Irreversible or reserved:** Principal via PM before effect. Includes push/PR, owner host installation/deploy, security or schema changes, designated high-risk subdomains (e.g. authentication, billing, migrations), any budget increase or any L1/AC/threshold/scope change. A reserved login effect is not exempt because it is local. Necessity never confers Tier-2 authority.

At one unleased line or shadow table, stop and send `[NEEDS SPEC-WRITER RULING]` via parent. Before editing, the Lead records cause (reachable trace or failure), exact effect/file delta and owner. **Only the Lead re-leases, and only if** the trace proves necessity to deliver or verify L1, all affected invariants and **both** the structural and Verify/Tools ceilings hold, and there is no Tier-2 crossing (Principal Gate: No). No causal proof: omit. Any Tier-2 crossing goes to Principal before effect, not to a larger local lease. A runner dropping the fourth required result can justify leasing its reader repair; it cannot justify accepting three results.

## Threat analysis and pre-dispatch audit

Before every contract/addendum, document **source → reachable cause → harm**. **L1** is the Principal-approved baseline: functional requirements, acceptance criteria (AC), thresholds, documented promises and safety. Never reclassify an approved AC as L2. **L2** is a proportionate architect-derived guard (Principal Gate: No). Exclude unrequested private/external storage inspection, extra strict flags/gates, infeasible stochastic all-AND requirements, unsupported Byzantine assumptions and anti-causal traces. Assess joint feasibility without assuming independent grades; deterministic L1 remains fail-closed.

Gather quantitative **first- and second-party** evidence (incident/CI k/N, telemetry, reproductions; published vendor issues, postmortems, benchmarks) directly or through authorized scout. Cite counts, denominator/window when known, and applicability. A repro proves reachability, not frequency. No High/Med/Low, invented percentages or unsupported "unmeasured." Only after both searches find no applicable data write `searched: <sources/queries> -> 0 found`; denied access is not zero.

When the Spec tier includes peer critique, it checks evidence/searches and both caps before the PM pre-dispatch audit; QA does not review plans. Mandatory work = L1 + evidenced L2 fitting **both** axes. Put unsupported or over-cap extras in **Over-Budget / Deferred** with rate/search, failed axis (or unsupported within cap), and residual risk; no mandatory edits/gates there. Route drift to the Lead before delivery. Irreducible L1 or well-evidenced frequent severe harm over either cap requires Tier-2: raise budget, narrow scope, or accept residual risk by explicit decision, not silent hardening or waiver.

## Decide and deliver

1. **Tier-1: reversible, preauthorized, contract-preserving.** Before asking the Principal (even if an answer looks like "yes"), check whether it is an in-envelope restore. Restore documented/tested L1, no keep-versus-break card. Private signatures, harness/ledger and non-AC wiring preserving L1 go to the Lead if a technical ruling or re-lease is needed. For derived L2 alone, route unsupported process/causality reds or budget bloat to Lead convergence with QA's evidence/tag, not patches; after two synthetic QA rounds or disproportionate bloat, record the pruned clause and the L1 it protects.
2. **Tier-2:** for effects above requiring Principal authority, present a concrete scenario ↔ contract/code identifier one-to-one, options/tradeoffs and one recommendation. Obey repository language rules.
3. **Delivery:** use [outsourced-patch-gate](../outsourced-patch-gate/SKILL.md) for outside patches. One persistent [QA reviewer, thread and verdict](../qa-verification-protocol/SKILL.md) per built wave, including product and verifier repairs; keep necessary verifier repair commits separate when practical, never as a release gate. Ship only approved, zero reds; route real reds to implementor unless the breaker trips. Keep preauthorized, scoped local checkpoints via the attributed commit helper (explicit files; `userRequested: true` only on explicit user request), verified final commits and fast-forward-only integration. Carry the lease and matching receipt at a successor SHA if the evidenced tree/artifact is unchanged; changed artifacts need new proof.
4. **Two-attempt breaker:** same goal across runbook/config/pin/env/entry/harness changes is one family. Stop on second failure, no third patch. Implementor returns `[NEEDS ROOT-CAUSE DIAGNOSIS]` with SHA, output and repro (≤10 lines) via parent. Prefer repo gates over wrapper churn; route to [Sherlock for causal diagnosis](../empirical-root-cause-spike/SKILL.md) before any further repair. No contract impact goes back to implementor; architectural impact goes to the Lead.

Keep Current Status, wave/task links and PR Context in Spec (<15 KB; avoid >15 KB reads and >100 KB spills). Use task blocks for declared waves, not QA findings. User updates: L0 1–2 lines; L1 3–5 with explicit no-action cue when applicable; L2 ≤20. Rotate via [pm-self-rotation](../pm-self-rotation/SKILL.md), not by opening duplicate waves.
