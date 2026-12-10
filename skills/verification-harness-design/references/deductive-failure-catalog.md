# Deductive Harness Failure Catalog & Audit Rubric

## Failure-Trigger Matrix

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
| **M4** | Host RAM/disk/GUI contention | Distinct ports/scratch, shared RAM -> OOM 137, `ENOSPC`, focus clash | Namespace names; shared capacity needs host-wide exclusion lease **and** pre/post host quiescence | Lease+Stage-0 |
| **M4** | Thermal/sleep/lock-screen | Overnight sleep/App Nap/throttling/indexing skews GUI or latency | Record load/RAM/disk/thermal/AC/lock; dirty -> Inconclusive, not product failure | Telemetry |
| **M4** | Crash orphan/half-write | `SIGKILL`/restart leaves stale lock, orphan VM/tree or lost wake | PGID fate-sharing; external `flock`+start identity (multi-PGID: cgroups/LaunchJobs); `boot_id` reconciliation + durable outbox; `temp -> fsync -> rename` | **Crash test** |
| **M5** | Cost-inverted / tail blindspot | Slow perf/VM before fast lint/signing; tail cert/VM check fails at min 40 | `<=10s` Stage-0 covers tail stage; order by `P(fail)/C` (slowest last) | Pipeline |
| **M5** | Metric re-runs / stage loss | Re-run per metric; crash at item `k/N` loses `k-1`; coupled heavy phases | Lossless single-pass telemetry; per-item resume; `0 < affected < total` gate | Driver |
| **M6** | Wrapper / schema drift | Hand-written per-run scripts; unversioned cross-branch receipts | Single tested CLI driver + `schema_version` on all artifacts | Static/unit |
| **M6** | **Livelock & budget laundering** | Edit/verify ping-pong creates new SHAs OR rename/split/handoff resets budget | Per-family + per-SHA + task-level caps; **persist budget across renames/splits/handoffs** | Control |
| **M6** | PTY/backpressure/timeout | Closed stdin leaves `/dev/tty`; slow reader blocks watchdog; chatty stall defeats idle | `setsid()` + pipes + `/dev/null` -> `ENXIO`; bounded async forwarding; idle + fixed wall across both stages. Atomic winner; timeout signals group, waits for waitable child and verifies group termination, independently of helper reap | **Crash/PTY test** |

## Long-run gate checks

- **Hang capture (M4/M6)**: CLI > named parent env > defaults; validate before isolation/spawn. Budget 0–5 s (default 2; 0 disables); both loops lead `min(budget, interval/2)`, one live helper, one launch per budget interval. Workload output invalidates idle capture: cancel/reap its helper; arm fresh probe before next idle/wall expiry. No capture on success, external signal, parent death, pre-exec failure, stale reap. Verify leader start; rank live same-UID/PGID targets by CPU%, depth, lowest PID; recheck PGID/start before sample, no elevation. Census: PID/PPID/PGID, UID, UTC start, state, CPU%, elapsed, basename. Label procfs stack kernel-only. Atomic usable evidence: unique 0700 dir, exclusive 0600 files, no symlinks, caps 256 members/256 KiB incl. partials. Timeout locator + compatible receipt status/reason, PID/start, method, elapsed, actual paths; retain filtered private process tree (ps), output tail and drops. Document sensitivity/cleanup. Fake clock: hung/missing/denied sampler, PID reuse, ENOSPC; real TERM-ignoring grandchild: unchanged deadline/exit, waitable child collected, group dead, helper reaped separately, evidence or reason. Group death is not `waitpid` on arbitrary grandchildren.
- **Latency buckets (M5)**: Latency/step = monotonic elapsed/count. Flush start (empty range, 0 completions, zero duration, latency N/A); reject mid-run zero-count timer ticks. Warmups `30,20`, calibration `8,10,12` -> frozen baseline 10 ms; `9,10,11` continue; `21,20,21` reset; `21,22` abort, retain both + baseline/host. Partials count toward neither streak nor checkpoints: `21,25(partial)` cannot trip and has only one comparable full bucket -> Inconclusive, no tail. Dirty host likewise.
- **Stage-0 count (M5)**: Reset fixed-seed `24/48/96/192` inputs; assert expected output values and cardinality at each size for both variants. Count inner visits: `W(n)=n` passes exact doubling; rescan `W(n)=n²` fails. Predeclare `+2` slack only if justified, e.g. two extra boundary probes at the larger size. Finite doubling detects regressions, not Big-O.

## Pre-Launch Audit Gate

Check applicable rows; keep static controls static. Dynamic: invalidation mutation, causal transitions, `SIGKILL` lease/checkpoint atomicity and long-run gates. Route architecture -> `first-principles-axiomatic-design`, code invariants -> `proof-guided-implementation`, test smells -> `xunit-test-patterns`.
