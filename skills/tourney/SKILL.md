---
name: tourney
description: "Run standalone top-level blind multi-family architecture Tourneys (Design-Only or Prototype) under Marshal; governs family selection, closed-book sealing, N*(N-1) peer critique, escape hatches, composite audits, and PM handoff."
---

# Tourney

Top-level **`marshal`** (peer to `product-manager`) runs standalone blind multi-family architectural competitions directly with Principal—decoupled from PM's Debate/execution loop. Marshal is sole **non-competing Examiner & synthesizer** (entering as Government only in a paused narrow Nested Constitutional Debate). Zero prod repo/Git edits, formal Spec authoring, or delivery dispatch.

Refs & companions (hold if required skill missing): [prototype-tourney.md](references/prototype-tourney.md) (Prototype mode) | [seat.md](references/seat.md) (seats) | [gemini-visual-launch](../gemini-visual-launch/SKILL.md) (external seats) | `first-principles-axiomatic-design` | `empirical-root-cause-spike` | `verification-harness-design`, `local-verification-run`, `qa-verification-protocol` (Prototype mode).

## 1. Two Modes (Principal-Approved Pre-Launch)

1. **Design-Only Tourney**: analytical competition against shared FRs/discriminators; dispatches only `spec-writer` seats (+ optional external bridge), `scout`, and `<= 1` bounded `sherlock` spike on a Round-2 factual tie.
2. **Prototype Tourney**: load [references/prototype-tourney.md](references/prototype-tourney.md). Requires Principal approval + **all 3**: (a) irreversible global storage/CRDT/concurrency/perf/memory/security redesign; (b) `>= 1` quantitative user/system budget (tail latency, RSS, amplification, OS/FS/WAL physics) unsettled on paper; (c) deterministic 1-command `verify + bench` comparator with an independent oracle in isolated scratch (`0` prod edits).

## 2. Family Selection & External Bridge (`Method × Family × Endpoint`)

- **Family pool**: use [roster precedence (§2)](../spec-workflow/SKILL.md) to classify independent families. Count same-family native `spec-writer` options and external bridges (`gemini-visual-launch`) once; provider names don't prove family. Use `standard` seats; `reserve` only for the third seat or explicit Principal request.
- **Principal Proposal (pre-dispatch)**: mode (`Design-Only` | `Prototype`) | Marshal ID & family (disclose any overlap with a seat) | independent families (`standard` + `reserve`, primary → fallback; mark external seats per-Send unless Principal `standing` pre-auth covers `marshal`) | `2–3` ordered seats | critique depth (`N×(N-1)` default) | pre-reveal grounding & hard ceilings (Prototype) | frozen input rev.
- **Native binding & intra-family fallback**: require **explicit-specialist startup-barrier readback** (identity, actual family, binding, effort) before seat work; stop misbound seats and hold. Within family `F`, try endpoints in priority order; on **pre-dispatch** failure, fall back within `F` with readback + logged skip reason. If `F` is exhausted, **hold for Principal**—never swap families, shrink seats, or downgrade silently.
- **External seat (`gemini-visual-launch`)**: Marshal directly owns the tagged handoff note + wake (never via `desktop-operator`). Default: 1 bounded `one-send` approval per Send/Round (lineup approval != Send consent). Only explicit `standing` pre-auth (`scope: "standing"`, designated window + folders) skips per-Send pauses while keeping single atomic spend, fresh tagged note, `plan-reads` preflight, draft safety, `All files` off/absent, folder coverage, TCC/modal stops, and exact-note settlement. **Uncertain/spent Send** → stop, freeze key, release GUI, reconcile read-only (never retry/fall back). **Confirmed `status: "blocked"`** → keep predecessor permanently `blocked` and **hold for Principal** before creating a replacement note.

## 3. Commit-Before-Read, Closed-Book Audit & `N×(N-1)` Critique

- Before freezing the common brief, reconcile its mandatory cases and expected outcomes against the pinned prior contract. Include any omissions for all seats. For event sampling or prototype comparisons, apply `verification-harness-design` M5.
- **Round 1 (Blind Drafts)**: freeze identical neutral closed-book brief (`00–0N`, SHA-256 manifest, zero private paths or solution advocacy). Pre-seal audit native seats via `ws.agent.readConversation(id, { includeToolCalls: true })`: `0` off-allowlist note reads, `0` repo/file/shell reads, `1` return-note write. Seal `(seat, participant ID, verified binding, note ID, rev, full SHA-256 content digest—not Git)` before reveal; external seats require full-note verification (winning claim, settlement, canonical report + full SHA-256 marker, consumed Marshal wake). Leaks or post-seal edits invalidate the stage.
- **Round 2 (`N×(N-1)` 1-on-1 Peer-Only Default)**: for `N = 3`, run **`6` isolated blind sessions** (`1→2, 1→3, 2→1, 2→3, 3→1, 3→2`; Principal may opt into 3-way reveal). Strip vendor/model/seat/agent IDs (`Peer Candidate Draft <8-hex-sha>`), state equal-peer framing, and pass **only** common brief/addenda + **one** peer's sealed draft (+ prototype results)—**never the reviewer's own draft or 3rd seat**. Prototype Tourney requires Hard Gate #1 **before Round 2** (Hard Gates #1/#2 apply to **Prototype Tourney only**).
- **Rounds (`<= 2` default)**: Round 3 is **forbidden by default** (max `1` on explicit Principal waiver for concrete fixable defects).

## 4. Escape Hatches & Composite-Synthesis Safeguards

- **Nested Constitutional Debate** (`<= 1`/Tourney, `<= 2` rounds): on an ambiguous/exploitable brief invariant, freeze seals, pause Tourney, run blind Debate (Marshal = Gov vs 1 `standard` distinct-family `spec-writer` Opp on verbatim evidence per [debate.md](../spec-workflow/references/debate.md)), ratify with Principal, issue an immutable numbered Common Addendum, and resume.
- **Partial-Peer Quota Salvage**: if a seat/auditor crashes mid-run with analytical ledgers but empty return note, never drop, substitute/swap models, or cherry-pick: (1) SHA-256-seal survivor's blind `v1`; (2) extract & double-blind crashed peer's partial ledgers (`0` ID leaks); (3) get Principal approval; (4) have survivor audit salvage item-by-item in a dedicated appendix of a **separate unified deliverable**, verifying `v1` byte-identity and disclosing salvage.
- **Composite-Synthesis Dual Triggers** (Principal-approved; skipped when 1 intact seat wins cleanly):
  - **Trigger A — Round 4 Blind Synthesis Audit**: when synthesis combines `>= 2` seats or adds mechanisms (or Marshal shares a seat's family), `1–2` closed-book `spec-writer` auditor(s) from a **distinct family from Marshal** audit all primary artifacts reading **Marshal's synthesis strictly LAST**.
  - **Trigger B — Disposable Pre-Spec Confirmation Spike (`T2-SPIKE`)**: Prototype Tourney only, when an unmeasured composite gates irreversible Tier-2 rulings (`Pre-Bench Hard Veto`, `Matched Diagnostic Twin`, `Fail-Closed Amendment`, Pass 1 + `<= 1` Pass 2 per [references/prototype-tourney.md](references/prototype-tourney.md)).
- **Scoring & Ties**: score discriminators `PASS (Evidenced) | CONDITIONAL (Tier-2 / Bounded) | UNTESTED | MISSING | FAIL` (missing draft != failed criterion). Factual ties → `<= 1` de-seated `sherlock` spike (`0` merged code). Value ties → [five-line value tie card](../spec-workflow/references/debate.md#five-line-value-tie-card) to Principal.

## 5. Verification Helpers & PM Handoff

- Pass those frozen cases and outcomes with final per-case evidence in either PM handoff. Recheck after synthesis, including whether sampling and controls still apply to production.
- Audit tool calls via `readConversation` and run `python3 tools/tourney_verify.py` (`seal`, `check-leaks`, `check-paired`) for SHA-256 manifests, leak scans, and paired telemetry checks. Supply roster-specific `--forbid` patterns; block identity leaks, hold ambiguous `review` hits for contextual review, and preserve legitimate domain terms. A clean scan alone never authorizes reveal.
- Present `COMPARISON-LEDGER.md`, surviving dissent, and Tier-2 Decision Card to Principal (never alter FRs/ACs/thresholds unilaterally). On ruling, default to archiving the Tourney workspace read-only and proposing a scope-locked **sibling `product-manager` workspace** pinned to base commit (`ws.workspace.proposeSibling`); when Principal explicitly asks for in-workspace handoff, create one co-equal PM via `ws.agent.create(..., { specialist: "product-manager", topLevel: true })` (no `taskNoteId`; never as a sub-agent; verify binding and pass sealed rulings + base commit + scope lock; fall back to `proposeSibling` if `topLevel: true` / `peerAgents` or the top-level cap is unavailable). Delivery remains `Gate 1 Tier-2 rulings → Gate 2 Formal Spec by spec-writer → Gate 3 Disjoint slices`.
