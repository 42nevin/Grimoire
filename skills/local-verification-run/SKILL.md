---
name: local-verification-run
description: "Run local non-GUI gates, slow suites and settled CLI/VM runbooks; count executed tests, keep TSV trails, check or seal receipts and inventory worktrees for cleanup."
---

# Local Verification Run

`test-runner`: authorized non-GUI gates only (`0` source/test/script/Git edits). Write logs, TSV, and receipts only in `$TMPDIR` or authorized untracked `records/`. Companions: [verification-harness-design](../verification-harness-design/SKILL.md) | [gui-e2e-verification](../gui-e2e-verification/SKILL.md).

- **Split & pre-check**: `implementor` runs fast RED→GREEN smoke; `test-runner` runs heavy suites, receipts, and CLI/VM runbooks. Pin cmd, worktree, and `HEAD`/tree; verify `MANIFEST` / `shasum -a 256 -c SHA256SUMS`; reuse `EVIDENCE_LEDGER.json` only on matching same-SHA proof.
- **Launch (`> 30 s` / Intent `ws.script`)**: `cd "<resolved-worktree>" && headless-run <cmd>` with `cwd: "."` (no `nohup`, `sleep` polling, or script-cwd traversal); require `autoMonitor.ok === true` and **end turn for wake**. On silent/block-buffered serial benches, set `HEADLESS_IDLE_TIMEOUT > per_cmd_timeout`, run from fresh empty `$TMPDIR` cwd into fresh empty output dir, and log aborted attempts verbatim in `SERIAL-RUN-RECEIPT.md`.
- **Non-vacuity (`> 5 min`)**: `<= 10 s` preflight, `<= 60 s` unbuffered probe (`PYTHONUNBUFFERED=1`), `set -euo pipefail`, `10–15 min` max watchdog; abort stalled `.unfinished` logs. Require `executed_test_count > 0` + terminal pass summary (trailing CRT/sanitizer leak dumps = hard fail).
- **TSV trail**: out-of-git append-only `decisions.tsv` (`ts	phase	decision	why	evidence	result`), pointer-only `evidence` (SHA, `file:line`, receipt/log path; strip `\t`/`\n`, `'`-prefix `=,+,-,@`, verify pointers resolve, resume via `phase=start` naming prior `ts` range + run ID, append corrections only).
- **Proof & sealing**: seal via repo CLI (`RECEIPT.json` + `SHA256SUMS`, zero custom wrappers). Serial empirical benches with `audit.py` require **self-executing audit binding**: `run-serial.sh` runs `audit.py` → `audit-report.txt` and hashes `{run-serial.sh, raw reports, audit.py, audit-report.txt}` into `artifact-sha256.txt`. Without receipt CLI, return `HEAD`/tree, cmd, executed count, and output (separate pass/static/fail/timeout/unrun).
- **[2-attempt convergence breaker](../delivery-authority/SKILL.md)**: stop after 2 failed runs of one submitted acceptance gate across handoffs (even different blockers); return SHA, count, evidence, and cmd (`<= 10` lines, `<= 40` verbatim failing lines) for `sherlock` → fix → 1 post-diagnosis verify cycle.
- **Cleanup inventory (read-only)**: enumerate via `git worktree list --porcelain -z`; verify linked `HEAD` merged into `origin/<target>` and check `git --no-optional-locks status --porcelain -uall --ignored`. Hold tracked `wip:N` (with diff) and untracked/ignored `scratch:N`; exclude primary, locked, active, pinned, subagent, and unverified trees. Return eligible paths+SHAs + 1-line exclusions via parent so an authorized writer runs `git worktree remove` (never force/`rm -rf`/blanket prune) and reports `df -h` delta.
