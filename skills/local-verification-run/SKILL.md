---
name: local-verification-run
description: "Execute local non-GUI gates, slow suites, settled CLI/VM runbooks, and authorized worktree cleanup; maintain append-only TSV trails, count actual tests, and seal matching receipts."
---

# Local Verification Run

Run existing authorized non-GUI gates only—zero source/test/script edits or Git/history mutations. Write logs, TSV trails, and receipts only to `$TMPDIR` or allowed `records/`. Harness design: [verification-harness-design](../verification-harness-design/SKILL.md); GUI gates: [gui-e2e-verification](../gui-e2e-verification/SKILL.md).

- **Role split & binding**: `implementor` runs `<= 60 s` RED→GREEN smoke; runner handles `> 2–3 min` suites, receipt sealing, cleanup, and zero-code CLI/VM runbooks. Pin command, worktree, and exact `HEAD`/tree (`git show-ref`, `MANIFEST`, `shasum -a 256 -c SHA256SUMS`); check `EVIDENCE_LEDGER.json` before `> 5 min` runs to skip already-satisfied same-SHA claims.
- **Launch (`> 30 s` / Intent `ws.script`)**: run `cd "<resolved-worktree>" && headless-run <cmd>` with `cwd: "."` (never detached `nohup`, `sleep` polling, or traversing script cwd). Require `autoMonitor.ok === true` and **end turn for wake** (if refused, follow host docs without faking monitoring).
- **Non-vacuity (`> 5 min`)**: `<= 10 s` preflight, `<= 60 s` unbuffered probe (`PYTHONUNBUFFERED=1`), `set -euo pipefail`, `executed_test_count > 0` (`exit 0` with `0` tests != green), `10–15 min` max watchdog.
- **Append-only TSV trail** (unattended/multi-step runs): out-of-git single-line `decisions.tsv` (`ts	phase	decision	why	evidence	result`; commit only if requested). Keep `evidence` pointer-only (SHA, `file:line`, receipt/log path—never prose), strip tabs/newlines, prefix leading `=`, `+`, `-`, `@` with `'`, open resumed stretches with `phase=start` naming prior `ts` range + run ID, append new rows to supersede mistakes (never edit/delete history), and verify pointers resolve before returning.
- **Seal & 2-attempt breaker**: seal `RECEIPT.json` + `SHA256SUMS` via the repo receipt CLI (never bespoke wrappers), separating passes, static checks, failures, timeouts, and unrun gates. Enforce the [2-attempt family breaker](../delivery-authority/SKILL.md) (`<= 2` heavy runs/SHA): stop after failure 2 and return SHA, test count, receipt/verify command (`<= 10` lines; `<= 40` verbatim failing lines) to parent (`sherlock` for mystery/env; `implementor` for code).
- **Safe worktree/disk cleanup**: snapshot `df -h` before/after; read paths **only** from `git worktree list` (never hand-typed `rm -rf`) checked against `-b origin/<branch>`; let active/pinned sessions **and** their background-subagent trees override automated `"safe"` buckets; **pause with diff on tracked `wip:N` edits** (naming untracked `scratch:N`); prune confirmed clean/merged/unused trees (`git worktree remove` + `git worktree prune`) and report reclaimed space + 1-line hold-back reasons.
