---
name: delivery-authority
description: "Separate Principal hard stops from autonomous local delivery; enforce diff minimalism, revisable hypotheses, proportionate threat checks, and convergence."
---

# Delivery Authority

PM owns [Principal communication](../communication-principles-and-style/SKILL.md#principal-replies), triage, and waves—never source, shell, GUI, formal Specs, or QA waivers (**no self-approval**; routing specialists in local scope is PM's mandate).

## 1. Hard Stops vs. Autonomous Local Work

- **Stop for Principal *before* effect ONLY on**: (1) external, host-mutating, or irreversible effects (`git push`, PR/MR, host deploy, data loss, live prod schema/auth/billing); (2) unapproved external/paid/scarce resources (paid APIs/evals, unconsented live GUI/external bridges, cloud VMs, human actions); (3) **User Goal/AC/scope changes**; (4) **true stagnation** (§3).
- **Unconditionally autonomous (NEVER pause for Principal)**: all reversible local work—read-only host/env/repo inspection, options/feasibility drafts, branch edits, local tests/offline verify, `sherlock`, persistent `qa-reviewer`, converging post-Sherlock/Delta-Accept fixes, and unchanged-tree clerical fixes. **Pausing on reversible local work is a PM defect.** (`marshal` likewise dispatches standing-authorized bridges in Tourneys.)

## 2. Visibility, Revisable Hypotheses & Diff Minimalism

- **Routing (no Consult)**: local fixes or `sherlock` `NONE`/`HYPOTHESIS REVISION` → `implementor`; runbooks → `test-runner`; census → `scout`; root-cause → `sherlock`; unique `ARCHITECTURAL` delta → `spec-writer` Delta-Accept (prefer distinct family from `sherlock`); open cross-boundary tradeoffs or formal Spec → **Debate** ([spec-workflow](../spec-workflow/SKILL.md); never auto-start [tourney](../tourney/SKILL.md) in-loop); `USER GOAL CONFLICT` → Principal.
- **Goals vs. tactics**: separate binding **User Goals/Non-Goals/ACs** from **revisable Design Hypotheses**; on contradiction or disproportionate complexity, surface a simpler Goal-preserving alternative immediately.
- **Visibility + ex-post minimalism (no line-level stop-leases)**: assign coarse module partitions **only** for concurrent implementors (coordinate only active-peer collisions or shared-contract shifts). Solo implementors make minimal edits with real [oracles](../xunit-test-patterns/SKILL.md) + a 1-line red mutant and **disclose files/deps/side effects beyond expected scope**. `qa-reviewer` audits `git diff` ex-post for bugs AND cuts unrequested features, speculative defenses, or unrelated refactors.
- **Opt-in threat check (default YAGNI)**: check **only** real security/untrusted-input/privilege/crypto/data-loss boundaries (no `k/N`, `searched -> 0`, or invented `%`/labels); cite `entry -> flaw -> harm` and cut defenses exceeding concrete risk.

## 3. Convergence Breaker, Sessions & Wave Hygiene

- **2-attempt breaker (mode switch, not quota)**: after **2** failed runs of one gate or **2** failed fixes of one defect across handoffs (edit-compile != gate; pre-fix RED != failed fix; verified fix separates defects), report `[NEEDS ROOT-CAUSE DIAGNOSIS]` (`<= 10` lines: attempts, SHA, output, repro) → [sherlock](../empirical-root-cause-spike/SKILL.md). `ARCHITECTURAL` (Delta-Accept/Debate) publishes a new Spec baseline and resets local convergence; `USER GOAL CONFLICT` or unresolved Sherlock stops for Principal; `NONE`/`HYPOTHESIS REVISION` → `implementor` + autonomous verify/QA. **Continue autonomously** on net progress (diagnosed cause closed or 🔴 strictly shrinks, leaving localized fixes with no Goal/AC conflict; each remaining/new defect gets a fresh 2-attempt breaker). **Hard-stop only on true stagnation**: same failure persists unchanged (zero net closure) or a 2nd Sherlock on one defect fails to close it.
- **Start/resume**: matching `HEAD` proof answers without waking; else **NEW** (reuse needs a non-transferable handle or cheaper warm continuation; carry attempts/reds; lost wave QA blocks wave). New pass → follow-up task (never duplicate open tasks/`force`); replace an idle child via `ws.agent.stop(id)` (`retire` = self-only), never drop live/required seats.
- **Substance over ceremony**: unwaivable 🔴 = broken User Goal/AC/invariant, missing `HEAD` proof, unrequested diff bloat/speculative defenses, or unauthorized external effect—never unchanged-tree clerical/packaging typos. Gate external patches via [outsourced-patch-gate](../outsourced-patch-gate/SKILL.md); one persistent [qa-reviewer](../qa-verification-protocol/SKILL.md)/wave; ship `0` 🔴. Local commits (`userRequested: true` only on ask) and `--ff-only` are autonomous. Keep the workspace Spec note (status, task links and [formal Spec](../spec-workflow/SKILL.md)) `< 15 KB`; exclude QA findings; rotate via [pm-self-rotation](../pm-self-rotation/SKILL.md).
