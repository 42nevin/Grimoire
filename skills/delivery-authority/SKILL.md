---
name: delivery-authority
description: "Set effect-domain budgets, audit threat evidence and L1/L2 scope, and decide whether an edit needs a causal lease or Principal approval."
---

# Delivery Authority

PM alone handles Principal communication and wave budgets/routing in this flow; no source, shell, GUI, technical rulings, self-approval or waivers. Named Lead (`spec-writer`) alone rules on contracts/re-leases; never dispatches delivery.

## Select Track & Bound Wave

- **Direct (`Lean` default)**: routine fix/small feature → `implementor`; settled zero-code runbook → `test-runner`. No architect, Arena, or plan QA.
- **Architectural (`Standard` default; `Hardened` only on explicit Principal intent)**: milestone, cross-module contract, or recurring structural defect → Lead via [spec-workflow](../spec-workflow/SKILL.md). Solicit `scout` only for large unfamiliar census.
- **Dispatch line**: PM sets only the delivery track (`Lean | Standard | Hardened`), **Risk-Domain envelope** (`Product/Runtime` state/locks/contracts/deps/bytes/latency ceiling; `Verification/Tooling` fidelity; reserved subdomains) and **Verify/Tools ceiling** (`Fast-Local | Targeted-Integration | Full-Heavy`, runtime, one-off acceptance vs permanent CI load). Paid APIs, external or paid blind evals, live GUI, VM and human actions: forbidden in `Lean`, explicit PM allowlist in `Standard`, zero self-added tools.
- **Review authority**: the named Lead (`spec-writer`) alone selects Solo / Debate / Arena and orchestrates internal `spec-bench` review under `spec-workflow`. PM must never prescribe or restrict the tier in dispatch messages or task notes (no “Work alone” or “no panel/dispatch”). The blind eval allowlist cannot block internal cross-family blind review. For review approval, route only Arena escalation or external/paid evaluations to the Principal via PM.
- **Disjoint leases**: freeze title, effects, files/exclusions, owner, inputs (list required/triggered trusted local process IDs/revs with permitted evidence), DoD, checks, wave/task and matching receipt (not SHA alone). No implicit discovery or memory. Dispatch by task ID and explicit specialist; verify provider/model/effort against defaults or declared options before work; hold conflicts. Implementor preserves positive contracts with real [oracles](../xunit-test-patterns/SKILL.md) and a one-line boundary mutant turning red. Never silence failures or weaken assertions.
- **Start/resume**: matching executed proof answers without waking. Otherwise NEW from task evidence by default. REUSE requires a non-transferable live effect/handle or proved warm continuation cheaper than fresh replay. Independence/read fence, profile (lease/tools/model/effort) mismatch, capacity, noise, costly cold replay, concurrent or disjoint work each veto reuse. Unproved release blocks replacement, not independent work; never duplicate tasks, force, or stop/delete for cost. Carry attempts, obligations and reds. Lost required owner (including same-wave QA) blocks that work.

## Classify effects and admit before edits

Classify by actual effect, not file count/location; mixed edits inherit all affected domains:
- **Product/Runtime**: preserve approved `L1` and structural ceiling. Zero unrequested features, private-storage parsers, strict flags, or speculative abstractions even inside leased files.
- **Verification/Tooling (Measurement Fidelity)**: retain every required result row, assertion, threshold, and gate within the Verify/Tools ceiling (distinguish one-off sample vs permanent CI load).
- **External/Host/Irreversible or reserved (Tier-2)**: Principal via PM **before** effect—push/PR, host install/deploy, security/schema/auth/billing/migration/local-login effects, hard budget/attempt increases, or any `L1`/AC/threshold/scope change (necessity != authority). **Coordination-only idle reset** inside an approved live hard cap (same phase/owner, zero intervening work/run/exposure, wall clock unchanged, new expiry `min(release + window, deadlines)`) = `Principal Gate: No`; ambiguous clocks or runner timeouts never reset.

**Re-leasing**: on `>= 1` unleased line or shadow table, stop and emit `[NEEDS SPEC-WRITER RULING]` via parent. **Only Lead re-leases**, recording reachable cause, exact effect/file delta, and owner—**iff** necessary for `L1`, all invariants and **both** ceilings hold, and Principal Gate = No (no causal proof → omit; Tier-2 → Principal first).

## Threat Analysis & Pre-Dispatch Audit

Document `source -> reachable cause -> harm` before contracts/addenda:
- **`L1`** = Principal-approved baseline (FRs, AC, thresholds, promises, safety; deterministic `L1` stays fail-closed—never reclassify as `L2`).
- **`L2`** = proportionate architect-derived guard (`Principal Gate: No`; exclude private/external storage snooping, extra strict flags, infeasible stochastic all-ANDs, unsupported Byzantine/anti-causal traces).
- **Quantitative evidence**: cite 1st/2nd-party `k/N`, denominator/window, and applicability (incident/CI telemetry, repros, vendor postmortems/benchmarks; repro proves reachability, not frequency). Ban `High/Med/Low`, invented `%`, or bare `"unmeasured"`; only after searching both write `searched: <sources/queries> -> 0 found` (denied access != `0`).
- Peer critique (when active) checks evidence and both caps before PM audit; QA never reviews plans. Mandatory scope = `L1` + evidenced in-cap `L2`; log unsupported/over-cap items under **Over-Budget / Deferred** (`rate/search | failed axis | residual risk`, zero mandatory gates). Over-cap irreducible `L1` or frequent severe harm → Tier-2 decision.
- **Authoritative pins**: bind source/contract pins by immutable note section+rev (+ required digest), or verbatim raw transfer with full ordered readback—never hand-transcribe OIDs; copy mismatch fixes the packet, source drift or missing required digest holds.

## Decide & Deliver

1. **Tier-1 (reversible, in-envelope, contract-preserving)**: restore documented/tested `L1` directly without keep-vs-break prompts. Route unsupported/bloated derived `L2` reds with QA's tag to Lead convergence (prune after 2 synthetic rounds or disproportionate bloat, recording protected `L1`).
2. **Tier-2**: 1-to-1 `concrete scenario <-> contract/code ID`, options/tradeoffs, one recommendation.
3. **Wave execution**: external patches pass [outsourced-patch-gate](../outsourced-patch-gate/SKILL.md) first. One persistent [QA thread/verdict](../qa-verification-protocol/SKILL.md) per built wave (product + verifier repairs; separate verifier commit when practical, never a release gate); ship zero reds. Attributed local checkpoints (`userRequested: true` only on explicit user ask), fast-forward integration, carry receipt across successor SHAs iff evidenced tree/artifact is unchanged.
4. **2-attempt breaker**: Count every failed run of the same acceptance gate (live or offline), even across runbook/config/pin/env/entry/harness changes. Outside acceptance, count failed fixes per unresolved defect. An intended pre-fix RED is not a failed fix; a verified fix separates an independent defect. Changed premises and handoffs never reset counts; tighter caps win. At two, **stop; no third try**. Workers report via parent (`[NEEDS ROOT-CAUSE DIAGNOSIS]`, `<= 10` lines: all attempts, SHA, output, repro). PM routes the evidence to [Sherlock](../empirical-root-cause-spike/SKILL.md) before repair (`NONE` → implementor; `ARCHITECTURAL` → Lead).
5. **Hygiene**: Spec `< 15 KB` (status, wave/task links, PR context; task blocks for waves only, never QA findings). Updates: L0 `1–2` lines, L1 `3–5` (with no-action cue), L2 `<= 20`. Rotate via [pm-self-rotation](../pm-self-rotation/SKILL.md).
