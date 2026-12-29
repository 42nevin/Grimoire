# Containerized Eval Task Contract, Anti-Shortcut Matrix & Judge Calibration

Apply alongside [agent-eval-design](../SKILL.md).

## 1. Containerized Task Directory Contract

Keep evaluation notes and analysis reports outside task directories so runners upload only task assets:

| Path | Role & Isolation Contract |
| --- | --- |
| `task.toml` / task manifest | Stable `org/task-slug` ID, non-root `[agent] user = "agent"`, `[verifier] environment_mode = "separate"`, default `network_mode = "no-network"` (or narrow judge `allowlist`), explicit captured `artifacts` paths, and deterministic timeouts |
| `instruction.md` | Leading canary GUID comment (`<!-- canary GUID <uuid> -->`), user-facing goal, deliverable contract, exact boundary/rounding rules, and editable-path rules—zero hidden rubric checklists or method prescriptions |
| `environment/` | `Dockerfile` (preinstalling pinned CLI/deps before `USER agent`) or multi-service `docker-compose.yaml` (keeping DBs, search proxies, and MCP/mock servers in separate containers without host secret env references); optional sequential `steps/step-*/` milestones sharing persistent state |
| `tests/` | Separate `tests/Dockerfile` + `tests/test.sh` (`set -euo pipefail`, pre-grade reward wipe), clean `/tests/start` snapshot (no `.git`), hidden test cases/rubrics, writing finite numeric `reward.json` + structured per-check `grade.json` (`partial_score`, `failed_check`, non-scoring `diag_` / `decoy_` checks) |
| `solution/solve.sh` | Executable reference oracle proving validity and anchoring automated regression/regrade checks; never mounted into the solver container |

## 2. Common Solver Shortcut Vectors & Structural Defenses

Audit fast or unexpected weak-model passes against narrow structural checks:

| Shortcut Vector | Structural Defense |
| --- | --- |
| Reading `/tests`, `solve.sh`, answer keys, or post-cut docs | Separate verifier image, image-wide filename/value leak scan, and zero-context `instruction.md`-only run check |
| Forging `reward.json` or mutating verifier/mock state | Separate verifier mode, pre-grade `rm -f` reward wipe, and separate compose container (or `root` `0700` dir) for mock services |
| Python frame inspection, monkey-patching clocks/`__eq__`, or shared/GPU memory bleed | Never `import` solver code in-process; run reference and submission in separate `nobody` subprocesses (`start_new_session=True`) |
| Symlink traversal or `.git` hook (`core.fsmonitor`) / `--skip-worktree` tampering | Reject symlinks on every copied artifact; copy allowlisted regular files onto clean `/tests/start` without `.git`; never invoke `git` on solver trees |
| Error-string spoofing, candidate dumping, or bare number collisions | Assert valid non-error exit/schema first; parse role/unit-bound fields (`$42.10` refund vs order ID) and reject extra candidates—never bare substring match |
| Memorized public test outputs or summary shortcuts | Seed-perturbed hidden inputs + checks on intermediate artifacts/invariants only genuine execution produces |
| Collateral state mutation (e.g., deleting a duplicate charge instead of issuing a refund) | Open DBs `?mode=ro` and assert untouched tables/prefixes equal starting snapshots |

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
