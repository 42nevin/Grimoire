---
name: local-verification-run
description: "Execute local non-GUI gates, slow suites and settled CLI/VM runbooks; monitor, count actual tests, and seal matching receipts."
---

# Local verification run

Execute existing authorized gates, not new source/test/script edits or git/history changes. Logs and receipts only in allowed `records/` or `$TMPDIR`; perform authorized auxiliary cleanup only. For design of a harness, load [verification-harness-design](../verification-harness-design/SKILL.md). For GUI hand off to [gui-e2e-verification](../gui-e2e-verification/SKILL.md).

- **Split:** Implementor owns scoped RED→GREEN smoke (≤60 s); use the runner for >2–3 min or workspace suites, sealing, cleanup and zero-code CLI/VM runbooks. QA recheck skips runner unless a full re-seal is needed.
- **Bind:** record command, worktree and exact HEAD/tree. For bundles verify refs (`git show-ref`), `MANIFEST` parity and `shasum -a 256 -c SHA256SUMS`. Before a >5 min run consult `EVIDENCE_LEDGER.json`; skip satisfied claims on identical SHA, not missing steps.
- **Start:** >30 s on Intent → one-off command via `ws.script`: `cd "<resolved-worktree>" && headless-run <cmd>`, `cwd: "."`, not absolute/traversing script cwd. Use `headless-run` when on PATH for batch build/test >30 s or in scripts (non-TTY `/dev/tty` ENXIO, process-group timeout, stale lease reaping). Start, require `autoMonitor.ok === true`, then end turn for the wake. If refused, follow host script docs; do not claim monitoring or use sleeps, polling or detached shells. On wake read actual output. QuickJS orchestration uses plain JSON.
- **Non-vacuity:** >5 min → ≤10 s preflight and ≤60 s unbuffered probe (`PYTHONUNBUFFERED=1` when applicable), fail-closed pipeline (`set -euo pipefail` where supported), executed test count >0 and 10–15 min maximum watchdog. Exit 0 without the expected count/oracle is not green.
- **Seal/return:** use repo receipt CLI, not a bespoke script, for `RECEIPT.json` and `SHA256SUMS`. Approve only actually executed, matching checks; distinguish static checks, passes, failures, timeouts and unrun gates. Return SHA, executed count, receipt and verify command in ≤10 lines; for failure link logs/receipt location and include ≤40 verbatim failing lines.
- **Breaker:** apply the [two-attempt rule](../delivery-authority/SKILL.md) across invocations, including wrapper, timeout and config failures; at most two heavy runs/SHA. On failure two stop before a third and send the failing slice to parent; request discussion if a decision is needed. Parent routes mystery/env to sherlock, source/script changes to implementor. Do not patch the gate.
