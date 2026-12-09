# Deductive Harness Failure Catalog & Audit Rubric

Compact unseen-failure lookup for M1–M6. Check every row whose axis touches the harness under review.

## M1–M6 Unseen Failure-Trigger Matrix

| Axis | Failure Class | Hidden Trigger | Fail-Closed Structural Fix | Proof Type |
| --- | --- | --- | --- | --- |
| **M1** | Toolchain/SDK drift | OS/CLT/compiler minor update while cache hashes source only | Hash exact compiler/runtime/OS-SDK version fingerprints | Static |
| **M1** | Dotfile & shell-shim leakage | `~/.gitconfig` (`gpgsign`, hooks), `~/.zshenv` interactive shims, `~/.cargo`, `~/.npmrc` inherited | `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, isolated `HOME`, direct `execve`/`--norc` + human shims in `~/.zshrc` only | Static |
| **M1** | Denylist cache bust | `os.environ - blacklist` hashes `TMPDIR`/session vars | Positive semantic env allowlist; reject unknown override prefixes | Static |
| **M1** | Display/locale/net leak | Host `LC_ALL`/TZ/theme/DPI/fonts or proxy leaks into tests | Pin `LC_ALL`/`TZ`/scale/fonts; disable net in offline lanes | Static |
| **M2** | Cross-worktree cache poison | Shared `.pcm`/`.pch`/`.d`/`DerivedData`/`.tsbuildinfo` | Isolate per checkout-path hash (stops crashes & silent stale reads) | Static |
| **M2** | Baked path parity break | `file!()`/manifest dir/DWARF breaks cross-worktree binary SHA | `--remap-path-prefix` / `-fdebug-prefix-map` + deterministic link | Static |
| **M2** | Socket length / case bug | Path > 104B BSD/macOS `sun_path`; APFS/NTFS hides wrong-case imports | Short managed scratch root; Stage-0 case-parity validator | Static |
| **M2** | VM base coord coupling | Host share paths, stale `known_hosts`, `/tmp`, clock drift in base image | Scrub before seal; inject mounts dynamically; verify base digest | Stage-0 |
| **M3** | **Cache under-invalidation** | Narrowed closure misses `build.rs`/`include_bytes!`/shaders/manifests/fixtures | Fail closed on uncategorized non-doc files + indirect-dep mutation tests | **Mutation** |
| **M3** | Silent exit-code mask | `cmd \| tee` without `pipefail`, `local x=$(cmd)`, unwaited child | `set -euo pipefail`, ban `local x=$(...)`, wait all child PIDs | Static lint |
| **M3** | 0-test / oracle-less green | Bad `--filter` runs 0 tests (`exit 0`); smoke run asserts no oracle | Assert `executed_test_count > 0` + explicit observable oracle | Static/gate |
| **M3** | Vacuous witness / bad reuse | Empty-loop assert; wrong PID probed; binary reuse ignores asset/OS drift | Assert non-empty target + SUT PID; bind transfer to full semantic closure | **Mutation** |
| **M4** | Incomplete async wait | `sleep` or `settled()` passes idle, flakes under load | Atomic multi-field transition OR wait on complete causal predicate | **Stress** |
| **M4** | Host RAM/disk/GUI contention | Parallel workspaces/VMs on OSes without cgroup box -> OOM 137 / `ENOSPC` / focus clash | Private namespaces OR `flock`/PID+TTL lease + pre/post host telemetry | Lease+Stage-0 |
| **M4** | Thermal/sleep/lock-screen | Overnight sleep/App Nap/throttling/indexing skews GUI or latency | Record load/RAM/disk/thermal/AC/lock; classify `HOST_DIRTY` separately | Telemetry |
| **M4** | `SIGKILL` / restart orphan & half-write | Crash or supervisor/wrapper `SIGKILL` leaves stale lock, orphan VM/process tree, or silent idle waiter | `PGID` fate-sharing + external `flock`+start-time lease recovery (or cgroups/LaunchJobs for multi-`PGID`) + `boot_id` reconciliation + durable outbox + `temp -> fsync -> atomic rename` | **Crash test** |
| **M5** | Cost-inverted / tail blindspot | Slow perf/VM before fast lint/signing; tail cert/VM check fails at min 40 | `<10s` Stage-0 covers tail stage; order by `P(fail)/C` (slowest last) | Pipeline |
| **M5** | Metric re-runs / stage loss | Re-run per metric; crash at item `k/N` loses `k-1`; coupled heavy phases | Lossless single-pass telemetry; per-item resume; `0 < affected < total` gate | Driver |
| **M6** | Wrapper / schema drift | Hand-written per-run scripts; unversioned cross-branch receipts | Single tested CLI driver + `schema_version` on all artifacts | Static/unit |
| **M6** | **Livelock & budget laundering** | Edit/verify ping-pong creates new SHAs OR rename/split/handoff resets budget | Per-family + per-SHA + task-level caps; **persist budget across renames/splits/handoffs** | Control |
| **M6** | PTY/TUI hang, backpressure & stall | Batch job on PTY lets CLI/TUI/SSH open `/dev/tty` even with closed stdin; paused log reader stalls watchdog; unbounded wall clock hides stall | Decouple batch exec from PTY (`setsid()` + pipes + `/dev/null` -> `/dev/tty` `ENXIO`) + bounded async forwarding + dual-clock (`idle`+`wall`) `-PGID` reaper with `ps`/tail diagnostics | **Crash/PTY test** |

## Pre-Launch Audit Gate

Verify every axis (`M1`–`M6`) against the matrix above and enforce Proportionality: static controls stay static; reserve mutation/concurrency/crash proofs strictly for the 3 dynamic targets (`M3` under-invalidation mutation, `M4` async concurrency, `M4/M5` `SIGKILL` lease/checkpoint atomicity). Route upstream architecture/matrix issues -> `first-principles-axiomatic-design`, code-level invariants -> `proof-guided-implementation`, and test-internal smells -> `xunit-test-patterns`.
