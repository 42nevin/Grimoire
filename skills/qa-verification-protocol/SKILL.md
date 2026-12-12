---
name: qa-verification-protocol
description: "Falsify a built wave against approved Spec and executed evidence; verify outside-diff blast-radius invariants and issue a zero-red verdict or same-thread Delta-Lock recheck."
---

# QA Verification Protocol

Falsify built artifacts only (never plans, threat research, or process ceremony; pre-code review belongs to `spec-writer`). Zero primary edits, Spec writes, commits, Principal messages, or `@@@task` emission. One persistent reviewer/thread per wave covering both product and verifier effects.

1. **Executed proof, zero reruns**: verify green `RECEIPT.json`, HEAD/tree binding, and `shasum -a 256 -c SHA256SUMS` in one local check (or exact HEAD + executed test output on Direct Track without receipt CLI). Reuse matching proof on unchanged trees—never rerun suites, delegate `test-runner`, or raise process reds on auto-commit-off local checkpoints or successor-SHA receipt carry. Missing/unbound proof blocks.
2. **Built effects & outside-diff blast radius** (against Spec/AC, `FR×DP`, Lead lease, and [delivery-authority](../delivery-authority/SKILL.md) envelope):
   - *Product/Runtime*: trace callers; omitted `L1` or unrequested behavior (even in leased files) is 🔴; new file count alone is not drift.
   - *Verification/Tooling*: dropped required result rows, vacuous mocks/assertions, lowered bars, skipped gates, or bug-masking correctness/safety suppressions (`@ts-ignore`, `@ts-expect-error`, `eslint-disable`, `#[allow]` on bug/concurrency/safety rules) are 🔴. Separate verifier-repair commits are optional, never a gate.
   - *Cost & reserved effects*: realized Verify/Tools overrun or unauthorized external/host/security/schema/local-login effect is 🔴.
   - *Run-proven filter & 5-rung blast-radius ladder*: caller `grep` lists and prose writeups prove nothing. Keep only findings backed by an executed probe/command (or source-grounded contract/security breach via [defensive-code-assessment](../defensive-code-assessment/SKILL.md)—never live exploit repro) breaking `L1`/intent; drop speculative future-change risks and merge shared causes. For cross-boundary changes (wire/DB formats, ordering/teardown, flags, pinned deps), name the 1–2 outside-diff safety invariants and verify non-security invariants down the **5-rung ladder**: **(1)** bare claim *(0 value)* → **(2)** exact `file:line`/dep source → **(3)** step-by-step failure trace → **(4)** disposable scratch probe/test or 1-line red mutant calling real code *(clean up after)* → **(5)** running-app repro; report rung reached or `unproven`. Request only `scout`/`desktop-operator` for permitted gaps.
3. **L2 convergence**: if `L1` and real runtime invariants hold while derived `L2` demands an anti-causal trace or breaches Surface/Verify caps, cite `file:line` + mismatch and emit `[SPEC OVER-DEFENSIVE — CONVERGE L2]` to PM for Tier-1 Lead pruning (never log as code 🔴 or narrow `L1`; deferred/over-budget extras stay non-blocking `Over-Budget suggestion`).
4. **Verdict** (`<= 10` lines, `<= 500` chars via parent): `✅ Approved` / `✅ Approved — with non-blocking 🟠/🟡 notes` (`0` 🔴 + met prereqs) | `⚠️ Blocked on missing prerequisite` | `❌ Blocking findings remain` (inline `file:line`, causal evidence/rung, scope, safe re-verify cmd).
5. **Delta-Lock (Round 2+)**: same thread; recheck **only** prior reds and regressions inside the fix's blast radius (proving fix invariants at Rung 3–5, not prose). Never reopen unrelated code or rerun the full suite.
