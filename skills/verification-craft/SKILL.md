---
name: verification-craft
description: "Write/audit unit/integration tests and CI/VM/solver/perf harnesses (M1–M6): oracles, fixtures, doubles, teardown, caches, non-vacuity, AST/SARIF, DST/crash-VFS, watchdogs, soak."
---

# Verification Craft

Match controls to hazards (no soak/watchdog/formal proof on focused tests or static flags).

| Mode / Risk | Required Entry (bind live manifest) |
| --- | --- |
| Unit/integration tests, smells, fixtures, doubles, teardown | [references/unit.md](references/unit.md) |
| CI/build/VM/solver/perf/DST/soak harnesses (M1–M6) | [references/harness.md](references/harness.md) |
| Failure matrix, DST/anomaly playbook & long-run traces | [catalog](references/deductive-failure-catalog.md) |
| AST/SAST rules & SARIF (`scripts/static_scan_guard.py`) | [ast-lint](references/mechanical-ast-lint-authoring.md) |

Mixed risks require **both** `references/unit.md` + `references/harness.md`; missing required entry -> hold branch (no sibling fallback).

## S1 Floor
- Independently expected IDs reach prod assertions (`executed > 0`, distinct `A,B`; reject empty matrices, `A,A` for `A,B`, unasserted rows, 24,640 histories with `<= 1,290` distinct).
- Prove oracle bites via seeded disagreement / 1-line red mutant (defeating `opt_b=opt_a`); accept valid `A,B`.
- Intended RED -> smallest fix -> same GREEN on real artifact (trivial fixes may use floor alone; characterizations stay green; report blocked baseline, never fabricate RED).

## Stops & Bans
- Ban flake-masking retries, `sleep`, `settled()`, swallowed errors, skipped assertions, shared mutable fixtures, `0`-item passes.
- Fail closed on uncategorized files, unknown env overrides, masked exits (`set -euo pipefail`; split `local x`/`x=$(cmd)`), wrong-PID verdicts, missing summary, leak/sanitizer dumps; rerun coverage on release binary.
- Persist retry caps across splits/renames/handoffs; `setsid()`+`/dev/null` + atomic `exit|idle|wall` `-PGID` kill (output never extends wall TTL).

Companions: `first-principles-axiomatic-design`, `proof-guided-implementation`, `local-verification-run`; SQLite WAL/SHM sidecar lifetime -> both `sqlite-storage-craft` + `filesystem-and-vfs-craft`.
