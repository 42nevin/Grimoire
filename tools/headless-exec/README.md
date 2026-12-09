# Headless Execution Boundary (`headless_exec.py`)

Zero-dependency Python 3.9+ wrapper that enforces non-interactive, bounded-liveness execution for autonomous verification commands—even when invoked from a PTY-backed supervisor or alongside human interactive shell tools.

## Structural Guarantees (`M1` / `M4` / `M6`)

1. **Zero controlling TTY (`DP1`)**: Spawns the command with `start_new_session=True` (`setsid()`), `stdin=/dev/null`, and piped `stdout`/`stderr`. Direct `open("/dev/tty")` fails immediately with `ENXIO` instead of stalling in a TUI or prompt.
2. **Hermetic non-interactive environment (`DP2`)**: Always injects `CI=1`, `NONINTERACTIVE=1`, `TERM=dumb`, `GIT_TERMINAL_PROMPT=0`, `PAGER=cat`, `GIT_PAGER=cat`, `MANPAGER=cat`, `LESS=-FRX`, `SSH_ASKPASS_REQUIRE=never`, `DEBIAN_FRONTEND=noninteractive`, and `HOMEBREW_NO_AUTO_UPDATE=1`. Under `--env-mode clean`, strips ambient variables, pins `PATH` (`--clean-path` or `/usr/bin:/bin:/usr/sbin:/sbin`), isolates `HOME`/`ZDOTDIR` in a fresh `0700` temp directory, disables shell/git startup hooks (`GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, `BASH_ENV=""`, `ENV=""`), and resolves `cmd[0]` against the pinned `PATH` before `Popen`.
3. **Decoupled non-blocking forwarding + dual-clock `-PGID` reaping (`DP3`)**: Bounded daemon `AsyncForwarder` threads (512 KiB queue cap per stream) prevent a slow or paused log reader from blocking deadline enforcement. Separates `--idle-timeout` (`stdout`/`stderr` byte progress) from `--wall-timeout`; on expiry, captures `ps` diagnostics before reaping `-PGID` (`SIGTERM` -> `--kill-grace` -> `SIGKILL`), records `stdout_dropped_bytes`/`stderr_dropped_bytes` in the receipt, and cleans up pipe-holding grandchildren after direct child exit.
4. **Caller-death watch + gated external `flock` lease recovery (`DP3`)**: Watches caller `ppid` via `kqueue(EVFILT_PROC | NOTE_EXIT)` on macOS/BSD (or `PR_SET_PDEATHSIG` when `--lease-dir` is omitted, plus `ppid` checks on Linux). With `--lease-dir`, Linux skips `PR_SET_PDEATHSIG` so wrapper loss preserves verifiable PGID leader identity (matching macOS); forks the child with `close_fds` allowlist isolation (via kernel FD-table enumeration in `/proc/self/fd`, `/dev/fd`, or macOS `proc_pidinfo(PROC_PIDLISTFDS)`, or kernel close-to-end `close_range(..., ~0U)`/`closefrom`; failing closed before `execve` when complete descriptor coverage cannot be established) behind a pre-exec gate pipe, verifies `wall_timeout` and directory `fsync` fail-closed before releasing the workload, and atomically publishes an exclusive `flock`ed `<pid>-<id>.lease.json` (`boot_id` via macOS `kern.bootsessionuuid` / Linux `/proc/sys/kernel/random/boot_id`, `pgid`, and `child_lstart_utc`). `--reap-stale-leases --lease-dir <dir>` enforces `LC_ALL=C TZ=UTC` census, requires positive leader identity (retaining leaderless or unverified groups as `unresolved` with exit code `1`), skips prior-boot/recycled PIDs, and verifies group disappearance before unlinking.
5. **Atomic receipt**: Optional `--receipt <path>` writes `schema_version: 1` JSON via `write-temp -> fsync -> os.replace`.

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

## Agent Hook Integration (`headless_hook.py`)

Optional fail-open `PreToolUse` adapter (`rewrite`, `antigravity`, `codex`, `auto` modes) that wraps allowed batch build/test commands (e.g., `cargo test`, `pytest`, `python3 -m unittest`, `swift test`, `npm test`, `go test`) in `headless-run` while skipping already-wrapped calls, fast non-batch commands, help/version probes, and compound shell expressions (`|`, redirects, `;`, arbitrary `&&`). When an `rtk` compressor rewriter is also installed, `headless_hook.py` keeps `rtk` *inside* `headless-run` idempotently and raises `--idle-timeout` to match `--wall-timeout` (`900`) so `rtk` stdout buffering does not trigger premature idle kills. Opt out per invocation via `HEADLESS_DISABLED=1 <cmd>`.

Portable plugin manifests for centralized agent distribution are provided in `magpie-plugin/` (`.claude-plugin/plugin.json` + `hooks/hooks.json` targeting `Bash|run_command|Execute` via `headless-hook auto`) and `pi-package/` (`package.json` + `z-headless-exec.ts`).

## Tests

```sh
python3 -m unittest discover -s tools/headless-exec -p 'test_*.py' -v
```
