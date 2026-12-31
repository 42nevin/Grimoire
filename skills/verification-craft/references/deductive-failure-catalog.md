# Deductive Harness Failure Catalog, Simulation & Long-Run Gate Checks

## 1. Failure-Trigger Matrix

| Axis | Failure Class | Trigger → Structural Fix | Proof |
| --- | --- | --- | --- |
| **M1** | Toolchain / dotfile / env leak | Unhashed SDK, `~/.gitconfig`/`~/.zshenv` shims, denylist `TMPDIR` bust, locale/net leak → positive env allowlist + compiler/OS-SDK fingerprints, `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, isolated `HOME`, `execve`/`--norc` (shims in `~/.zshrc`), pinned `LC_ALL`/`TZ`/offline | Static |
| **M2** | Path / cache / VM poison | Shared `.pcm`/`.pch`/`.d`/`DerivedData`/`.tsbuildinfo`, baked `file!()`/DWARF, `>104B` `sun_path`, APFS case drift, dirty VM → checkout-hash cache dirs, `--remap-path-prefix`/`-fdebug-prefix-map`, `<104B` scratch, Stage-0 case & VM digest | Static / Stage-0 |
| **M3** | Under-invalidation & false green | Omitted `build.rs`/`include_bytes!`/shaders/fixtures, `cmd\|tee` or `local x=$(...)` mask, `0`-test filter, `gcov`-only proof, wrong-PID reuse → fail closed on uncategorized files + indirect-dep mutation, `set -euo pipefail`, `executed_test_count > 0` + PID oracle, as-delivered release + opt-on/off parity | Mutation / Diff |
| **M4** | Async, storage, OOM & crash races | `sleep`/`settled()`, untested OOM/I/O/recovery faults, atomic-sector/safe-append assumptions, host contention, `SIGKILL` half-write → causal predicates, `(git_sha, seed)` DST, 2-pass $N$-th OOM/VFS loops + crash-VFS (`0` leaks + `integrity_check`), host lease + quiescence, PGID + `temp->fsync->rename` | DST / Anomaly |
| **M5** | Cost inversion & false coverage | Unchecked target IDs/budget, late preflight, multi-pass metrics → pre-check expected IDs (`0 < affected < total` for subset proofs) + per-ID oracles, `<=10s` Stage-0 incl. tail, `P(fail)/C` order, single-pass metrics + checkpoints | Pipeline |
| **M6** | Wrapper drift, livelock, `/dev/tty` | Per-PR scripts, unversioned receipts, split/rename retry reset, `/dev/tty` hang → 1 CLI driver + `schema_version`, persisted anti-laundering caps, `setsid()`+`/dev/null` (`ENXIO`) + atomic `exit/idle/wall` `-PGID` reap | Unit / PTY / Crash |

## 2. Deterministic Simulation & Anomaly Testing Playbook

- **Seed-driven DST**: virtualize clock/net/storage on a `(git_sha, seed)` bus (zero sleeps; packet drop/reorder, partitions, disk corruption) checked by active assertions + replica byte-convergence.
- **Two-pass $N$-th fault loop**: step $N = 1, 2, \dots$ until fault-free completion in **Pass 1** (fail $N$ only) and **Pass 2** (fail $\ge N$), plus **compound faults** during crash/journal recovery; assert clean rollback, **`0` memory/FD/lock leaks**, and `integrity_check` at each $N$.
- **Crash-VFS & journal monitor**: snapshot VFS per write $N$ and inject unsynced write reordering, torn sectors, and garbage-extended appends before `fsync`; reopen and assert atomic state, paired with a VFS monitor proving journal/WAL sync precedes main-file writes.
- **MC/DC & state+input fuzzing**: test `ALWAYS(X)`/`NEVER(X)` across 3 builds (`assert` / constant `1`/`0` coverage / release pass-through), `testcase(X)` on boundary equalities + bitmasks, `/*OPTIMIZATION-IF-TRUE/FALSE*/` on fast paths, and dual query+disk-image fuzzing.

## 3. Long-Run Gate Reference Examples

- **Hang capture (M4/M6)**: `CLI > env > default` pre-spawn; shared monotonic budget `0–5 s` (default `2`, `0` off), lead `min(budget, interval/2)`, `<= 1` helper/window. Workload output cancels/reaps stale idle helper; `0` capture on success/external signal. Rank live same-UID/PGID targets by `CPU% -> depth -> PID`, re-verify `(PID, PGID, start_time)` pre-sample (reject PID-reused samples!), store in exclusive `0700`/`0600` (`<= 256` entries / `256 KiB`, zero symlinks). Test fake-clock hangs, `ENOSPC`, PID change, and `TERM`-ignoring grandchildren.
- **Bucket latency trace (M5)**: warmups `30,20`, calibration `8,10,12` → frozen baseline `10 ms`. `[21,20,21]` resets at `20` (`== 2x` does not trip); `[21,22]` aborts at `22` persisting both records; `[21, 25(partial)]` does not trip; Phase B `[30,20,8]`, `[10]` (`< 2` post-cal full buckets), `0 ms` baseline, or competing-VM dirty host → `Inconclusive`, refuse tail.
- **Stage-0 work-count trace (M5)**: independent reset fixtures at `24/48/96/192` + exact output oracle (`a,b,c`) + inner visits `W(n) > 0` + adjacent bound `W(2n) <= 2W(n)+2` (linear control passes; quadratic rescan mutant fails). Under ceiling `40` + oracle `a,b,c`: `40` and `32` (`a,b,c`) pass; `28` (`a,c`), `32` (`a,b,c,c`), and `41` (`a,b,c`) fail.

Routing: [references/harness.md](../references/harness.md) | [references/unit.md](../references/unit.md) | `first-principles-axiomatic-design` | `proof-guided-implementation`.
