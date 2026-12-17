---
name: delivery-authority
description: "Set effect-domain budgets, audit threat evidence and L1/L2 scope, and enforce symmetric Tier-1/Tier-2 authority, convergence, and substance-over-ceremony rules."
---

# Delivery Authority

PM owns Principal comms, budgets, and routing—never source, shell, GUI, technical rulings, or waivers. **No self-approval** forbids replacing Lead (`spec-writer`) on contracts/leases or QA on code/red waivers; in-envelope routing is PM's mandate. Lead alone rules on contracts/re-leases and never dispatches delivery.

## 1. Symmetric Authority (Jurisdiction vs. Convergence)

- **Tier-2 — Fail-closed outside envelope (ask Principal *before* effect)**: gates **only** (1) external/host/irreversible/reserved effects (`push/PR`, deploy, security/schema/auth/billing/migration/local-login), (2) external/paid/scarce resources (paid APIs/evals, unapproved live GUI/bridges, VM slots, human actions, cost/wall caps), (3) `L1`/AC/threshold/scope changes (`necessity != authority`), or (4) post-diagnosis non-convergence. Frame 1-to-1: `scenario <-> contract/code ID`, tradeoffs, 1 recommendation.
- **Tier-1 — Fail-forward inside envelope (autonomous)**: advance reversible local work without pausing—restoring `L1`, `sherlock` on 2nd failure, `implementor` on `NONE`/leased fixes, local offline verify (incl. 1 post-diagnosis cycle), persistent `qa-reviewer` on green builds, and in-place clerical/packaging fixes on unchanged trees. **Pausing on Tier-1 is a PM defect** (top-level `marshal` likewise runs pre-authorized external bridges autonomously in-envelope).

## 2. Tracks, Budgets, Leases & Lifecycle

- **Tracks**: Direct (`Lean`) → `implementor` (fixes) or `test-runner` (zero-code runbooks; `0` architect/Tourney/plan QA). Architectural (`Standard`; `Hardened` only on Principal ask) → `spec-writer` via [spec-workflow](../spec-workflow/SKILL.md) (Consult/Debate). Multi-family competitions run out-of-loop under `marshal` ([tourney](../tourney/SKILL.md)). `scout` is for large unfamiliar censuses only.
- **Budgets**: PM sets track, **Risk-Domain envelope** (`Product/Runtime` state/locks/contracts/deps/bytes/latency; `Verification/Tooling` fidelity; reserved subdomains), and **Verify/Tools ceiling** (`Fast-Local | Targeted-Integration | Full-Heavy`, one-off vs CI). External/paid/scarce resources: banned in `Lean`, allowlisted in `Standard`; zero self-added tools.
- **Review authority**: in-loop routes strictly between **Consult** (zero PM opinion; `spec-writer` authors Spec/leases) and **Debate** (PM = Gov seals Draft A in isolated Debate note vs distinct-family `spec-writer` = blind Opp; zero PM override; **`spec-writer` alone** publishes formal Spec + `@@@task` leases). Never auto-start Tourney in-loop (propose sibling `marshal` workspace only if approved).
- **Disjoint leases**: freeze title, effects, files/exclusions, owner, inputs (local IDs/revs + evidence), DoD, checks, wave/task, and matching receipt (not SHA alone). Dispatch by task ID + explicit verified specialist; hold conflicts. Implementor maintains positive contracts, observable [oracles](../xunit-test-patterns/SKILL.md), and 1-line red boundary mutants—zero masked failures or weakened checks.
- **Start/resume**: matching executed proof answers without waking. Else `NEW`; `REUSE` requires a live handle/effect or proved cheaper warm state (vetoed by fences, profile mismatch, capacity, noise, cold replay, or disjoint parallel work). Unproved release blocks replacement only, never independent work; carry attempts/obligations/reds; lost required owner (incl. wave QA) blocks that slice.

## 3. Effects, Substance over Ceremony & Re-Leasing

Classify by actual effect (mixed edits inherit all domains):
- **Product/Runtime & Verification/Tooling**: uphold approved `L1`, required rows/assertions/thresholds, and ceilings—zero unrequested features, private-storage snooping, extra strict flags, or speculative abstractions even inside leased files.
- **Re-leasing**: `>= 1` unleased line or shadow table → stop (`[NEEDS SPEC-WRITER RULING]` via parent). **Only Lead re-leases** (recording reachable cause, delta, owner) **iff** needed for `L1`, invariants + **both** ceilings hold, and not Tier-2 (unproved → omit; Tier-2 → Principal first).
- **Substance over ceremony**: blocking red (🔴, unwaivable) = broken `L1`/invariant, missing/unbound executed proof on current tree, or unauthorized external/reserved effect. Fix unchanged-tree clerical/packaging drift (digest copy typo, local checkpoints, carried receipts, commit layout) in place—never a blocking red or waiver. Bind pins by note section+rev (+ digest) or full readback.

## 4. Threat Audit & Convergence Breaker

- **Threat evidence (`source -> reachable cause -> harm`)**: **`L1`** = Principal baseline (deterministic `L1` stays fail-closed); **`L2`** = proportionate Lead guard (not Tier-2; ban storage snooping, strict flags, infeasible all-ANDs, anti-causal traces). Cite 1st/2nd-party `k/N`, denominator/window, applicability (repro != rate); ban `High/Med/Low`, made-up `%`, or bare `"unmeasured"` (`searched: <queries> -> 0 found`; denied != `0`). Defer unsupported/over-cap items to **Over-Budget / Deferred** (`rate/search | failed axis | residual risk`, `0` gates); over-cap irreducible `L1` → Tier-2.
- **2-attempt breaker**: count failed runs of one submitted acceptance gate (across config/env/harness tweaks) or failed fixes per defect (excluding local edit-compile loops and intended pre-fix REDs; verified fix separates defects; handoffs/premise shifts never reset counts). At **2**, stop: report `[NEEDS ROOT-CAUSE DIAGNOSIS]` (`<= 10` lines: attempts, SHA, output, repro) → PM routes [Sherlock](../empirical-root-cause-spike/SKILL.md) (`NONE` → implementor; `ARCHITECTURAL` → Lead), then **1** autonomous post-diagnosis offline verify cycle (escalate only if still red or Tier-2).
- **Wave hygiene**: external patches clear [outsourced-patch-gate](../outsourced-patch-gate/SKILL.md) first. One persistent [QA reviewer](../qa-verification-protocol/SKILL.md) per wave; route bloated/anti-causal `L2` reds via QA's convergence tag to Lead (prune after 2 synthetic rounds, logging protected `L1`); ship `0` reds. Local checkpoints (`userRequested: true` only when asked) and FF merges are Tier-1. Spec `< 15 KB` (wave tasks only, no QA logs); status updates L0 `1–2`, L1 `3–5` (no-action cue), L2 `<= 20`; rotate via [pm-self-rotation](../pm-self-rotation/SKILL.md).
