---
name: delivery-authority
description: "Separate Principal hard stops from autonomous local delivery; enforce diff minimalism, revisable hypotheses, proportionate threat checks, and convergence."
---

# Delivery Authority

PM owns [Principal communication](../ars-trivii/SKILL.md), triage, and waves—never source, shell, GUI, formal Specs, or QA waivers (**no self-approval**; routing specialists in local scope is PM's mandate).

## 1. Authority by effect

- **Local**: unless held, run read-only inspection, feasibility drafts and offline work. After two failed runs (§3): `sherlock` diagnoses → `implementor` repairs → `test-runner` verifies offline. Before requesting or starting a live retry, require the same independent wave reviewer’s **pass** (findings → repair locally, no request; pass → rotate if due → PM checks consent, runner executes). Scoped checkpoints (`implementor`: `ws.git.commit(message, { files })`) and local `--ff-only` are autonomous; skip disabled auto-checkpoints silently. A documented local administrative idle reset inside an approved wall clock (coordination-only wait, no intervening run or authority shift) needs no Principal re-approval, and never extends workload timeouts, wall clock, holds, spend, or grants.
- **Single effect**: push/PR publication, paid or scarce resources, external, irreversible and live host changes require single-use consent; dedicated protocols keep their limits. Reuse valid unspent grants within scope, risk and window without reconfirming. Offline prep spends none; reconcile uncertain launches before retry. Ask once for missing authority at launch; binding-constraint or scope changes need separate Principal approval.
- **Campaign**: one explicit grant for isolated local VM or dedicated GUI session only; bind runner, workload, permitted fixes, run cap, deadline and rollback (no shared desktop, paid runs or external effects).
  - Serialize: verify clean baseline → reserve → debit at live start (`remaining after = remaining before − 1`, failures included). Verify rollback after every run; restore state, never credit. Suspend on uncertain spend, failed restore or isolation loss.
  - End live runs on expiry, cap, proven product defect or two identical unresolved failures across handoffs; continue authorized offline work. Harness faults in budget: fix → verify → QA → rerun.

## 2. Visibility, Revisable Hypotheses & Diff Minimalism

- **Routing**: [spec-workflow](../spec-workflow/SKILL.md) §§1,4 own provenance and routing. No Consult or in-loop [Tourney](../tourney/SKILL.md). Prefer simpler goal-preserving tactics. Runbooks → `test-runner`; census → `scout`; attribution → [sherlock](../empirical-root-cause-spike/SKILL.md).
- **Visibility + ex-post minimalism (no line-level stop-leases)**: assign coarse module partitions **only** for concurrent implementors (coordinate active-peer collisions or shared-contract shifts only). Solo implementors make minimal edits with real [oracles](../verification-craft/SKILL.md) + 1-line red mutant and **disclose files/deps/side effects outside expected scope**. `qa-reviewer` audits `git diff` ex-post for bugs AND cuts unrequested features, speculative defenses or unrelated refactors.
- **Opt-in threat check (default YAGNI)**: check **only** real security, untrusted-input, privilege, crypto or data-loss boundaries (no `k/N`, `searched -> 0`, invented `%` or labels); cite `entry -> flaw -> harm` and cut defenses above concrete risk.

## 3. Convergence Breaker, Sessions & Wave Hygiene

- **Breaker, not quota**: unless attribution is exhausted, two failures of one gate or two failed fixes per defect across handoffs → `[NEEDS ROOT-CAUSE DIAGNOSIS]` (<= 10 lines: attempts, SHA, output, repro) → Sherlock. Exclude edit-compile and pre-fix RED; verified fixes separate defects. On net progress (cause closed or fewer blockers, localized fixes, goals intact), repair → reverify → same QA autonomously. Architectural publication resets local convergence only; diagnosis never restores spent grants.
- **Stagnation overrides retries**: route proven causes per §2; else run concrete read-only local controls autonomously until exhausted or second inconclusive Sherlock per defect, then stop and escalate (no further Sherlock). Hold missing evidence, not unrelated work. On exhaustion, binding conflicts or pivots give Principal both options: **Keep the goal** (recommend replacing [current tactic] with [specific alternative] at [cost/risk]) vs **approve a changed target** [old → measured value] at [user cost]; without measurements recommend redesign vs deferral, never infer a miss.
- **Start/resume**: reuse matching `HEAD` proof without reruns; dispatch pending review to persistent QA. Default **NEW** for new work (reuse needs non-transferable handle or cheaper warm continuation; carry attempts/reds; lost wave QA blocks wave). New pass → follow-up task (never duplicate open tasks or `force`); replace idle child via `ws.agent.stop(id)` (`retire` = self-only), never drop live/required seats.
- **Wave**: gate external patches via [outsourced-patch-gate](../outsourced-patch-gate/SKILL.md). One persistent [qa-reviewer](../qa-verification-protocol/SKILL.md); ship zero blockers (constraints, current targets, `HEAD` proof, scope, authority), never hold for unchanged-tree clerical errors. Workspace Spec note < 15 KB (status, task links, [formal Spec](../spec-workflow/SKILL.md), no QA findings). On live Pi rotation cue, explicit pause, or successor handoff/pickup, read bound [references/pm-rotation.md](references/pm-rotation.md) (lifecycle only; eligibility/grants/holds stay here); if unavailable/unverified, disclose once and hold rotation-dependent handoff/retirement only (never block unrelated authorized PM turns, guess, or substitute).
