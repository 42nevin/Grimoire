# Headless Execution Boundary (`headless_exec.py`)

Zero-dependency Python 3.9+ wrapper that enforces non-interactive, bounded-liveness execution for autonomous verification commands—even when invoked from a PTY-backed supervisor or alongside human interactive shell tools.

## Structural Guarantees (`M1` / `M4` / `M6`)

1. **Zero controlling TTY (`DP1`)**: Spawns the command with `start_new_session=True` (`setsid()`), `stdin=/dev/null`, and piped `stdout`/`stderr`. Direct `open("/dev/tty")` fails immediately with `ENXIO` instead of stalling in a TUI or prompt.
2. **Hermetic non-interactive environment (`DP2`)**: Always injects `CI=1`, `NONINTERACTIVE=1`, `TERM=dumb`, `GIT_TERMINAL_PROMPT=0`, `PAGER=cat`, `GIT_PAGER=cat`, `MANPAGER=cat`, `LESS=-FRX`, `SSH_ASKPASS_REQUIRE=never`, `DEBIAN_FRONTEND=noninteractive`, and `HOMEBREW_NO_AUTO_UPDATE=1`. Under `--env-mode clean`, strips ambient variables, pins `PATH` (`--clean-path` or `/usr/bin:/bin:/usr/sbin:/sbin`), isolates `HOME`/`ZDOTDIR` in a fresh `0700` temp directory, disables shell/git startup hooks (`GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, `BASH_ENV=""`, `ENV=""`), and resolves `cmd[0]` against the pinned `PATH` before `Popen`.
3. **Decoupled forwarding + dual-clock `-PGID` reaping (`DP3`)**: Bounded daemon `AsyncForwarder` threads (512 KiB queue cap per stream) prevent a slow or paused log reader from blocking deadline enforcement. Separates `--idle-timeout` (`stdout`/`stderr` byte progress) from `--wall-timeout`. A separate group may collect evidence before expiry; the watchdog sends `SIGTERM` to the workload without waiting for diagnostics, then `SIGKILL` after `--kill-grace` if needed. Forwarding does not change inherited sink flags. If a sink stalls or closes, unsent and unacknowledged bytes are retired once; an unreadable sink cannot guarantee delivery. The receipt records `stdout_dropped_bytes`/`stderr_dropped_bytes`; pipe-holding grandchildren are cleaned up after direct child exit.
4. **Caller-death watch + gated external `flock` lease recovery (`DP3`)**: Watches caller `ppid` via `kqueue(EVFILT_PROC | NOTE_EXIT)` on macOS/BSD (or `PR_SET_PDEATHSIG` when `--lease-dir` is omitted, plus `ppid` checks on Linux). With `--lease-dir`, Linux skips `PR_SET_PDEATHSIG` so wrapper loss preserves verifiable PGID leader identity (matching macOS); forks the child with `close_fds` allowlist isolation (via kernel FD-table enumeration in `/proc/self/fd`, `/dev/fd`, or macOS `proc_pidinfo(PROC_PIDLISTFDS)`, or kernel close-to-end `close_range(..., ~0U)`/`closefrom`; failing closed before `execve` when complete descriptor coverage cannot be established) behind a pre-exec gate pipe, verifies `wall_timeout` and directory `fsync` fail-closed before releasing the workload, and atomically publishes an exclusive `flock`ed `<pid>-<id>.lease.json` (`boot_id` via macOS `kern.bootsessionuuid` / Linux `/proc/sys/kernel/random/boot_id`, `pgid`, and `child_lstart_utc`). `--reap-stale-leases --lease-dir <dir>` enforces `LC_ALL=C TZ=UTC` census, requires positive leader identity (retaining leaderless or unverified groups as `unresolved` with exit code `1`), skips prior-boot/recycled PIDs, and verifies group disappearance before unlinking.
5. **Bounded settlement and private receipt**: Both watchdogs preserve the settled workload status, including after TERM/INT during cleanup. Ordinary output and cleanup share a cutoff; priority stderr has a separate 50 ms window. The optional v1 receipt uses an exclusive same-directory temporary file (0600 or stricter), fsync, and atomic replacement. Failed or stalled publication does not change the workload exit. A rename already in flight may leave the old or new receipt. The wrapper releases the lease lock but retains the record if the process group is not provably gone.

## Scope Limits (No Over-Claiming)

- In-process `kqueue`/ppid fate-sharing triggers when the **caller** dies while the wrapper survives; if the **wrapper itself** receives `SIGKILL`, run `--reap-stale-leases` against `--lease-dir` (e.g., on supervisor startup or next launch).
- If a workload's direct child (PGID leader) exits early leaving surviving descendants in a leaderless PGID and the wrapper dies before cleaning them up, `--reap-stale-leases` preserves the no-signal safety invariant (`unverified_group_identity`), retains the lease file, and exits `1` for manual inspection.
- Single-`PGID` signaling cannot reach descendants that deliberately call `setsid()`/`setpgid()` to join a new group; containing arbitrary self-detaching trees requires OS process containers (Linux cgroups / macOS LaunchJobs).

## Usage

```sh
python3 tools/headless-exec/headless_exec.py \
  --idle-timeout 120 \
  --wall-timeout 600 \
  --env-mode clean \
  --clean-path /usr/bin:/bin \
  --lease-dir /tmp/headless-leases \
  --receipt /tmp/run-receipt.json \
  -- <command> [args...]

python3 tools/headless-exec/headless_exec.py \
  --reap-stale-leases \
  --lease-dir /tmp/headless-leases
```

Exit codes: child exit code (`completed`), `124` (`idle_timeout`), `125` (`wall_timeout`), `129` (`parent_died`), `128+sig` (`signal_terminated`), `126`/`127` (`spawn_error`).

## Timeout evidence

CLI settings override the named parent variables before `--env-mode clean` isolates the child:

| CLI | Parent variable | Default |
| --- | --- | --- |
| `--forensics {auto,off}` | `HEADLESS_FORENSICS` | `auto` |
| `--forensic-budget SECONDS` | `HEADLESS_FORENSIC_BUDGET` | `2`; finite 0–5, zero disables |
| `--forensic-dir DIR` | `HEADLESS_FORENSIC_DIR` | receipt's parent, or the system temp directory |

Use an existing, writable base directory with no symlink components (macOS system `/tmp` and `/var` aliases are normalized). The helper starts up to its budget or half the expiring clock's interval before expiry, whichever is shorter. Only workload output resets idle time and discards evidence from the superseded idle probe. The probe starts behind a revocable control socket. Before reaping the helper, the wrapper stops its entire process group so a sampler child cannot outlive it. A completed run allows up to 650 ms, clipped to the remaining wall budget, to discard speculative files; timeout and signal paths do not wait on that cleanup before signalling the workload.

On timeout, stderr and the optional v1 receipt's `diagnostics.forensics` give the capture status, reason and paths to published files. `captured` means both files were saved; `partial` means a tree or a clipped stack was saved. `unavailable`, `timed_out` and `disabled` can have no files. An elapsed budget, missing evidence directory or sampler, uncertain process identity, or I/O failure does not change the workload's timeout exit. Disabling capture skips the default evidence directory lookup. The v1 `pgid_ps` field remains but may be empty; its evidence rows contain basenames instead of arguments.

The private `headless-forensics-*` directory (`0700`) can contain `tree.json` (up to 256 same-UID group members, no argv) and `stack.txt` (up to 256 KiB; Darwin call graph or Linux **kernel-only** stack, no elevation). Symbols, process names, and queue labels can still be sensitive; legacy receipts can also contain command arguments and output. Keep these files private. The owner is responsible for removing retained timeout directories and any directories left after an abrupt wrapper kill or stalled filesystem cleanup. If cleanup cannot settle within the bounded reporting window, the wrapper reports it as pending and does not advertise unverified paths.

## Agent Hook Integration (`headless_hook.py`)

Optional fail-open `PreToolUse` adapter (`rewrite`, `antigravity`, `codex`, `auto` modes) that wraps allowed batch build/test commands (e.g., `cargo test`, `pytest`, `python3 -m unittest`, `swift test`, `npm test`, `go test`) in `headless-run` while skipping already-wrapped calls, fast non-batch commands, help/version probes, and compound shell expressions (`|`, redirects, `;`, arbitrary `&&`). When an `rtk` compressor rewriter is also installed, `headless_hook.py` keeps `rtk` *inside* `headless-run` idempotently and raises `--idle-timeout` to match `--wall-timeout` (`900`) so `rtk` stdout buffering does not trigger premature idle kills. Opt out per invocation via `HEADLESS_DISABLED=1 <cmd>`.

A portable Pi extension package is provided in `pi-package/` (`package.json` + `z-headless-exec.ts`); Antigravity and Codex wire directly to `headless-hook antigravity` / `headless-hook codex` (or `headless-hook auto`).

## Tests

```sh
python3 -m unittest discover -s tools/headless-exec -p 'test_*.py' -v
```
