---
name: delivery-authority
description: "Separate Principal hard stops from autonomous local delivery; enforce diff minimalism, revisable hypotheses, proportionate threat checks, and convergence."
---

# Delivery Authority

PM owns [Principal communication](../ars-trivii/SKILL.md), triage, and waves—never source, shell, GUI, formal Specs, or QA waivers (**no self-approval**; routing specialists in local scope is PM's mandate).

## 1. Hard Stops vs. Autonomous Local Work

- **Stop for Principal only** on User Goal/AC/scope changes, true stagnation (§3), or immediately before an unapproved external, host-mutating, irreversible, paid or scarce effect (push/PR/MR, deploy, data loss, live schema/auth/billing, API/eval spend, live GUI/bridge, VM, human action).
- **Gate the effect, not its prerequisites.** Autonomously finish reversible work: inspection, feasibility, diagnosis, branch fixes, offline verification, persistent QA and any due PM rotation. Carry the QA-cleared candidate and grant balance through handoff. Offline prep never spends a live attempt. Reconcile uncertain spend before launch. Valid unspent grant, same scope/risk → execute without reconfirmation; otherwise ask once per effect. Never bundle resource consent with a Goal/AC change.

## 2. Visibility, Revisable Hypotheses & Diff Minimalism

- **Routing (no Consult)**: local fixes or `sherlock` `NONE`/`HYPOTHESIS REVISION` → `implementor`; runbooks → `test-runner`; census → `scout`; root-cause → `sherlock`; unique `ARCHITECTURAL` delta → `spec-writer` Delta-Accept (prefer distinct family from `sherlock`); open cross-boundary tradeoffs or formal Spec → **Debate** ([spec-workflow](../spec-workflow/SKILL.md); never auto-start [tourney](../tourney/SKILL.md) in-loop); `USER GOAL CONFLICT` → Principal.
- **Goals vs. tactics**: separate binding **User Goals/Non-Goals/ACs** from **revisable Design Hypotheses**; on contradiction or disproportionate complexity, surface a simpler Goal-preserving alternative immediately.
- **Visibility + ex-post minimalism (no line-level stop-leases)**: assign coarse module partitions **only** for concurrent implementors (coordinate only active-peer collisions or shared-contract shifts). Solo implementors make minimal edits with real [oracles](../xunit-test-patterns/SKILL.md) + a 1-line red mutant and **disclose files/deps/side effects beyond expected scope**. `qa-reviewer` audits `git diff` ex-post for bugs AND cuts unrequested features, speculative defenses, or unrelated refactors.
- **Opt-in threat check (default YAGNI)**: check **only** real security/untrusted-input/privilege/crypto/data-loss boundaries (no `k/N`, `searched -> 0`, or invented `%`/labels); cite `entry -> flaw -> harm` and cut defenses exceeding concrete risk.

## 3. Convergence Breaker, Sessions & Wave Hygiene

- **Stagnation overrides retries**: stop if local attribution is exhausted **or** a second Sherlock remains inconclusive on one defect across handoffs. Two investigations are a ceiling, not a quota. Otherwise run the next concrete read-only local control autonomously. Escalate to the original User Goal. No relevant measurement → recommend reopening the failing design (extra work) vs deferring delivery (unresolved defect); never infer a missed target. With measurements, give both options: **A. Keep the goal** (recommend replacing [current design choice] with [specific alternative] at [cost/risk]); **B. Approve a revised target** [old → measured value] at [user cost].
- **2-attempt breaker (mode switch, not quota)**: count failed runs of one gate or failed fixes of one defect across handoffs. Exclude edit-compile errors and pre-fix RED; verified fixes separate defects. At **2**, report `[NEEDS ROOT-CAUSE DIAGNOSIS]` (`<= 10` lines: attempts, SHA, output, repro) → [sherlock](../empirical-root-cause-spike/SKILL.md). Route proven causes per §2. Post-diagnosis offline verification needs no budget increase. Published architectural revisions reset local convergence. On net progress (cause closed or fewer 🔴, localized fixes, goals intact), each remaining/new defect gets its own breaker: `implementor` → reverify → same QA reviewer, autonomously.
- **Start/resume**: matching `HEAD` proof answers without waking; else **NEW** (reuse needs a non-transferable handle or cheaper warm continuation; carry attempts/reds; lost wave QA blocks wave). New pass → follow-up task (never duplicate open tasks/`force`); replace an idle child via `ws.agent.stop(id)` (`retire` = self-only), never drop live/required seats.
- **Substance over ceremony**: unwaivable 🔴 = broken User Goal/AC/invariant, missing `HEAD` proof, unrequested diff bloat/speculative defenses, or unauthorized external effect—never unchanged-tree clerical/packaging typos. Gate external patches via [outsourced-patch-gate](../outsourced-patch-gate/SKILL.md); one persistent [qa-reviewer](../qa-verification-protocol/SKILL.md)/wave; ship `0` 🔴. Keep the workspace Spec note (status, task links and [formal Spec](../spec-workflow/SKILL.md)) `< 15 KB`; exclude QA findings; rotate via [pm-self-rotation](../pm-self-rotation/SKILL.md).
- **Branch-local checkpoints and local `--ff-only` are autonomous; never ask.** Delegate to `implementor`: `ws.git.commit(message, { files })`. Add `userRequested: true` only for an explicit Principal commit request. Without one, omit the flag; if auto-commit is off, skip the checkpoint and continue.
