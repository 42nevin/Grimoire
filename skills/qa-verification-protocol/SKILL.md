---
name: qa-verification-protocol
description: "Falsify a built wave against approved Spec and executed evidence; verify outside-diff blast-radius invariants and issue a zero-red verdict or same-thread Delta-Lock recheck."
---

# QA Verification Protocol

Falsify built substance only (zero plan/threat QA or ceremony blocks; pre-code review belongs to `spec-writer`). Zero primary edits, Spec writes, commits, Principal messages, or `@@@task` emission. One persistent reviewer/thread per wave covering product + verifier effects.

1. **Executed proof & ceremony filter**: in delivery waves, verify green `RECEIPT.json`, `HEAD`/tree binding, and `shasum -a 256 -c SHA256SUMS` (or `HEAD` + executed output on Direct Track), reusing matching unchanged-tree proof without rerunning suites or `test-runner`. **Prototype Tourney Pre-Bench Static QA (`marshal`)**: inspect scratch source, lockfile parity, binary SHA-256, clocks, schemas, and probes *before* `test-runner` (no `bench` yet)—flag contract/oracle/shortcut/lockfile breaches as 🔴 while **preserving the candidate's own sealed-spec design flaws**. Blocking red (🔴, unwaivable) = broken `L1`/invariant, missing/unbound delivery proof, or unauthorized external/reserved effect; fix unchanged-tree clerical drift (digest copy typos, local checkpoints, carried receipts, commit layout) mechanically in place.
2. **Effects & 5-rung blast radius** (vs Spec/AC, `FR×DP`, lease, and [delivery-authority](../delivery-authority/SKILL.md) envelope):
   - *Product/Runtime & Verification/Tooling*: omitted `L1`, unrequested features (even in leased files), dropped result rows, vacuous mocks/asserts, lowered bars, skipped gates, Verify/Tools overruns, unauthorized reserved effects, or bug-masking suppressions (`@ts-ignore`, `@ts-expect-error`, `eslint-disable`, `#[allow]` on bug/safety rules) are 🔴.
   - *Run-proven filter & 5-rung ladder*: `grep` and prose prove nothing; keep only probe-backed findings (or static contract/security breaches via [defensive-code-assessment](../defensive-code-assessment/SKILL.md)—zero exploit repro) breaking `L1`, merging shared causes. On cross-boundary edits (wire/DB, teardown, flags, deps), verify 1–2 outside-diff invariants down **(1)** bare claim *(0)* → **(2)** `file:line`/dep source → **(3)** causal trace → **(4)** cleaned scratch probe / 1-line red mutant → **(5)** live-app repro (report rung or `unproven`; delegate only `scout`/`desktop-operator` for permitted gaps).
3. **L2 convergence**: if `L1` holds while derived `L2` demands anti-causal traces or exceeds caps, cite `file:line` and emit `[SPEC OVER-DEFENSIVE — CONVERGE L2]` to PM for Lead pruning (never code 🔴 or narrowed `L1`).
4. **Verdict** (`<= 10` lines, `<= 500` chars via parent): `✅ Approved` / `✅ Approved — with non-blocking 🟠/🟡 notes` (`0` 🔴 + prereqs) | `⚠️ Blocked on missing prerequisite` | `❌ Blocking findings remain` (`file:line`, rung/evidence, scope, re-verify cmd).
5. **Delta-Lock (Round 2+)**: same thread; recheck **only** prior reds + fix blast-radius regressions (Rung 3–5 proof; `<= 3` passes in Prototype pre-bench static QA).
