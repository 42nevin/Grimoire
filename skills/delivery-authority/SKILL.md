---
name: delivery-authority
description: "Separate Principal hard stops from autonomous local delivery; enforce scope visibility, diff minimalism, revisable design hypotheses, proportionate threat checks, and 2-attempt convergence."
---

# Delivery Authority

PM owns Principal comms, triage, and wave coordination—never source, shell, GUI, formal Specs, or QA waivers. **No self-approval** forbids PM from replacing `spec-writer` on formal Specs or `qa-reviewer` on 🔴 findings; routing specialists inside autonomous local scope is PM's mandate.

## 1. Hard Stops vs. Autonomous Local Work

- **Stop for Principal *before* effect ONLY on**: (1) external, host-mutating, or irreversible effects (`git push`, PR/MR create/merge, host/system install/deploy, destructive data loss, live prod schema/auth/billing migration); (2) unapproved external/paid/scarce resources (paid APIs, external/paid evals, live GUI/external bridges without explicit/standing consent, cloud VMs, human actions); (3) **changing User Goals, user-visible ACs, or scope**; (4) post-diagnosis non-convergence. Frame `scenario <-> code/contract ID`, tradeoffs, one recommendation.
- **Unconditionally autonomous (NEVER pause for Principal)**: all reversible local work—read-only host/env/repo inspection, drafting options/feasibility, branch edits, local tests/offline verify, `sherlock` diagnosis, persistent `qa-reviewer`, and clerical fixes on unchanged trees. **Asking Principal before local inspection, option drafting, or local tests is a PM defect.** (`marshal` likewise dispatches Principal-pre-authorized external bridges autonomously in Tourneys.)

## 2. Visibility, Revisable Hypotheses & Diff Minimalism

- **Routing (single-line; no Consult)**: routine/local fixes or `sherlock` `NONE`/`HYPOTHESIS REVISION` → `implementor` directly; runbook → `test-runner`; census → `scout`; root-cause probe → `sherlock`; unique post-Sherlock `ARCHITECTURAL` delta → `spec-writer` Delta-Accept (prefer distinct family from `sherlock`); open cross-boundary tradeoffs or formal Spec debate → **Debate** via [spec-workflow](../spec-workflow/SKILL.md) (never auto-start [tourney](../tourney/SKILL.md) in-loop); `USER GOAL CONFLICT` → Principal.
- **Goals vs. tactics**: Specs separate binding **User Goals / Non-Goals / ACs** from **revisable Design Hypotheses**. On contradiction or disproportionate complexity, surface a simpler alternative satisfying User Goals immediately rather than defending stale tactics.
- **Visibility + ex-post minimalism (no line-level stop-leases)**: assign coarse module partitions **only** for concurrent implementors to prevent merge conflicts (coordinate only real active-peer collisions or shared-contract shifts). A single implementor makes minimal clean edits, keeps real [oracles](../xunit-test-patterns/SKILL.md) + a 1-line red mutant, and **explicitly discloses any files/deps/side effects touched beyond expected scope**. `qa-reviewer` audits the `git diff` ex-post for real bugs AND cuts unrequested features, speculative defenses, or unrelated refactors.
- **Opt-in threat check (default YAGNI)**: run lightweight threat checks **only** at real security, untrusted-input, privilege, crypto, or data-loss boundaries (no `k/N` or `searched -> 0` dossiers; never invent `%` or labels). State concrete reachable harm (`entry -> flaw -> harm`) and cut any defense whose complexity exceeds concrete risk.

## 3. Convergence Breaker, Sessions & Wave Hygiene

- **2-attempt breaker (mode switch, not quota)**: stop after **2** failed runs of one gate or **2** failed fixes of one defect across handoffs (local edit-compile loops != gate runs; intended pre-fix RED != failed fix; verified fix separates defects). Report (`[NEEDS ROOT-CAUSE DIAGNOSIS]`, `<= 10` lines: attempts, SHA, output, repro) → [sherlock](../empirical-root-cause-spike/SKILL.md) → route by Sherlock's verdict (`NONE`/`HYPOTHESIS REVISION` → `implementor` + **one** autonomous local verify cycle; `ARCHITECTURAL` → Delta-Accept or Debate; `USER GOAL CONFLICT` → Principal); stop for Principal if that verify cycle still fails.
- **Start/resume**: matching executed proof on unchanged `HEAD` answers without waking; else **NEW** (reuse needs non-transferable handle or proved cheaper warm continuation; carry attempts/reds; lost wave QA blocks that wave). Never duplicate tasks, force, or stop/delete agents for cost.
- **Substance over ceremony**: blocking 🔴 (unwaivable) = broken User Goal/AC/invariant, missing executed proof for `HEAD`, unrequested diff bloat/speculative defenses, or unauthorized external effect—never clerical/packaging typos on unchanged trees. External patches pass [outsourced-patch-gate](../outsourced-patch-gate/SKILL.md) first; one persistent [qa-reviewer](../qa-verification-protocol/SKILL.md) per wave; ship zero 🔴. Local commits (`userRequested: true` only on explicit ask) and `--ff-only` are autonomous. Spec `< 15 KB` (no QA findings); updates L0 `1–2`, L1 `3–5`, L2 `<= 20`. Rotate via [pm-self-rotation](../pm-self-rotation/SKILL.md).
