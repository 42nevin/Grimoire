# Containerized Eval Task Contract, Anti-Shortcut Matrix & Judge Calibration

Apply alongside [agent-eval-design](../SKILL.md). Validate static directory/manifest/verifier structure on demand via `python3 skills/agent-eval-design/scripts/check_eval_task_contract.py <task-dir>` ([../scripts/check_eval_task_contract.py](../scripts/check_eval_task_contract.py); static scan only—never proves runtime isolation).

## 1. Containerized Task Directory Contract

Keep evaluation notes and analysis reports outside task directories so runners upload only task assets:

| Path | Role & Isolation Contract |
| --- | --- |
| `task.toml` | Stable `org/task-slug` ID, non-root `[agent] user = "agent"`, `[verifier] environment_mode = "separate"`, default `network_mode = "no-network"` (or narrow `allowlist`), explicit relative captured `artifacts` paths, deterministic timeouts |
| `instruction.md` | Leading canary GUID comment (`<!-- harbor-canary GUID <uuid> -->`), user-facing goal, deliverable contract, exact boundary/rounding and editable-path rules—zero hidden rubric checklists or method prescriptions |
| `environment/` | `Dockerfile` (preinstalling pinned deps before non-root `USER agent`; never `COPY`/`ADD` `tests/` or `solution/`) or multi-service `docker-compose.yaml` (separate DB/proxy/MCP containers without host secret env refs or `network_mode: host`); optional `steps/step-*/` milestones |
| `tests/` | Separate `tests/Dockerfile` + `tests/test.sh` (`set -euo pipefail`, pre-grade `rm -f` reward wipe, no `git` on solver trees, no in-process solver `import`), clean `/tests/start` snapshot (no `.git`), writing finite `reward.json` + structured `grade.json` (`partial_score`, `failed_check`, non-scoring `diag_`/`decoy_` checks) |
| `solution/solve.sh` | Executable reference oracle proving validity and anchoring regression/regrade checks; never mounted into solver container |

## 2. Unique Runtime & Image Anti-Shortcut Checks

Beyond static `check_eval_task_contract.py` checks, verify at build/run time:
- **Image & prompt leak probes**: scan built solver images for leaked filenames/answer keys, and run a zero-context `instruction.md`-only probe to confirm `0.0`.
- **Execution & state isolation**: run reference and submission out-of-process as `nobody` (`start_new_session=True`), reject Python frame inspection / clock or `__eq__` monkey-patching, open DBs `?mode=ro` to diff untouched tables against starting snapshots, and use seed-perturbed hidden inputs + intermediate-artifact invariants against memorized outputs.
- **Role-bound parsing**: assert valid non-error exit/schema first, parse field/unit-bound values (`$42.10` refund vs order ID), and reject extra candidate dumps (never bare substring checks).

## 3. Worked scoring examples

Treat a 20–30 point swing after a harness swap or >95% success on self-written criteria as reasons to check for confounding, not expected effect sizes. With 15–30 criteria, an all-or-nothing gate can obscure progress: even independent 90% successes give only `0.9^20 ≈ 12%` across 20 checks.

Use the [scoring and calibration rules](../SKILL.md). For one criterion, send `(criterion_id, binary_rule, minimal_source_evidence, capped_submission)` and require JSON such as `{"id":"amount","critique":"Ledger confirms the requested refund.","verdict":"pass"}`.

| Observation | Result |
| --- | --- |
| Binary task: 19 of 20 required checks pass | `reward=0`, `partial_score=0.95` |
| Weighted memo: 18/20 points | 0.90 if every dealbreaker passes; otherwise 0 |
| Optimization: 500 rows scanned vs 1,000 baseline | Valid result: 0.50. At 1,500 rows: −0.50 |
| Submission exceeds `MAX_JUDGE_CHARS` | Deterministic length failure, 0 |
| Judge returns `unknown` | No reward file; regrade |

With 45 of 50 human passes accepted and 40 of 50 human fails rejected, TPR = 0.90 and TNR = 0.80. An observed rate of 0.55 corrects to 0.35 / 0.70 = 0.50. At 0.10 the raw estimate is −1/7: flag the mismatch, report the bounded estimate 0 and recheck calibration.
