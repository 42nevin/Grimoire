---
name: delivery-authority
description: "Separate Principal hard stops from autonomous local delivery; enforce diff minimalism, revisable hypotheses, proportionate threat checks, and convergence."
---

# Delivery Authority

PM owns [Principal communication](../ars-trivii/SKILL.md), triage, and waves—never source, shell, GUI, formal Specs, or QA waivers (**no self-approval**; routing specialists in local scope is PM's mandate).

## 1. Authority by effect

- **Local**: unless explicitly held, proceed with read-only inspection, feasibility drafts and offline work. After two failed runs (§3): `sherlock` diagnoses → `implementor` repairs → `test-runner` verifies offline. Before requesting or starting a live retry, require the same independent wave reviewer’s **pass**. Findings → repair locally, no request. Pass → rotate if due → PM checks consent, runner executes. Scoped checkpoints (`implementor`: `ws.git.commit(message, { files })`) and local `--ff-only` are autonomous. Skip disabled automatic checkpoints without prompting.
- **Single effect**: publication (push/PR), paid or scarce resources, external, irreversible and live host changes require single-use consent. Dedicated protocols retain their limits. Use valid, unspent grants within scope, risk and window without reconfirmation. Offline prep spends none; reconcile uncertain launches before retry. Ask once for missing authority at launch. Changes to binding constraints or scope require a separate Principal decision.
- **Campaign**: one explicit grant for an isolated local VM or dedicated GUI session only. Bind runner, workload, permitted fixes, run cap, deadline and rollback. No shared desktop, paid runs or external effects.
  - Serialize: verify clean baseline → reserve → debit at live start (`remaining after = remaining before − 1`, failures included). Verify rollback after every run; restore state, never credit. Suspend on uncertain spend, failed restore or isolation loss.
  - End live runs on expiry, cap, proven product defect or two identical unresolved failures across handoffs. Continue authorized offline work. For harness faults within budget: fix → verify → QA → rerun.

## 2. Visibility, Revisable Hypotheses & Diff Minimalism

- **Routing**: [spec-workflow](../spec-workflow/SKILL.md) §§1,4 own provenance and routing. No Consult or in-loop [Tourney](../tourney/SKILL.md). Prefer simpler goal-preserving tactics. Runbooks → `test-runner`; census → `scout`; attribution → [sherlock](../empirical-root-cause-spike/SKILL.md).
- **Visibility + ex-post minimalism (no line-level stop-leases)**: assign coarse module partitions **only** for concurrent implementors (coordinate only active-peer collisions or shared-contract shifts). Solo implementors make minimal edits with real [oracles](../xunit-test-patterns/SKILL.md) + a 1-line red mutant and **disclose files/deps/side effects beyond expected scope**. `qa-reviewer` audits `git diff` ex-post for bugs AND cuts unrequested features, speculative defenses, or unrelated refactors.
- **Opt-in threat check (default YAGNI)**: check **only** real security/untrusted-input/privilege/crypto/data-loss boundaries (no `k/N`, `searched -> 0`, or invented `%`/labels); cite `entry -> flaw -> harm` and cut defenses exceeding concrete risk.

## 3. Convergence Breaker, Sessions & Wave Hygiene

- **Breaker, not quota**: unless attribution is exhausted, two failures of one gate or two failed fixes per defect across handoffs → `[NEEDS ROOT-CAUSE DIAGNOSIS]` (<= 10 lines: attempts, SHA, output, repro) → Sherlock. Exclude edit-compile and pre-fix RED. Verified fixes separate defects. On net progress (cause closed or fewer blockers, localized fixes, goals intact) repair → reverify → same QA autonomously. Architectural publication resets local convergence only. Diagnosis never restores spent grants.
- **Stagnation overrides retries**: route proven causes per §2. Otherwise pursue concrete read-only local controls autonomously until exhausted or second inconclusive Sherlock per defect. Then stop and escalate; no further Sherlock. Hold missing evidence, not unrelated work. For exhaustion, binding conflicts or pivots give Principal both options: **Keep the goal** (recommend replacing [current tactic] with [specific alternative] at [cost/risk]) vs **approve a changed target** [old → measured value] at [user cost]. Without measurements recommend redesign vs deferral; don't infer a miss.
- **Start/resume**: reuse matching `HEAD` proof without reruns; dispatch any pending review to persistent QA. For new work default **NEW** (reuse needs a non-transferable handle or cheaper warm continuation; carry attempts/reds; lost wave QA blocks wave). New pass → follow-up task (never duplicate open tasks/`force`); replace an idle child via `ws.agent.stop(id)` (`retire` = self-only), never drop live/required seats.
- **Wave**: gate external patches via [outsourced-patch-gate](../outsourced-patch-gate/SKILL.md). One persistent [qa-reviewer](../qa-verification-protocol/SKILL.md); ship zero blockers (constraints, current targets, `HEAD` proof, scope and authority), never hold for unchanged-tree clerical errors. Workspace Spec note < 15 KB: status, task links, [formal Spec](../spec-workflow/SKILL.md), no QA findings. Rotate via [pm-self-rotation](../pm-self-rotation/SKILL.md).
