# Headless Execution Boundary (`headless-exec`)

Bounded-liveness, non-interactive execution supervisor for autonomous verification commands—even when invoked from a PTY-backed supervisor or alongside interactive shell tools.

Provides a single stripped offline-LTO Rust binary (`tools/headless-exec/rust/`, `headless-exec`, built on a single-threaded `current_thread` Tokio reactor with `libc`, `memchr`, and `serde_json`, plus relative `headless-run` and `headless-hook` aliases and a zero-Tokio synchronous `headless-hook` path). The legacy Python scripts (`headless_exec.py` and `headless_hook.py`) remain in the repository as historical reference only; byte-for-byte Python/shell parity and file-path receipts are retired from the v2 contract.

## Structural Guarantees

1. **Zero controlling TTY and FD isolation**: Spawns the workload in a new session (`PID = SID = PGID`), with `stdin=/dev/null`, piped `stdout`/`stderr`, and no inherited descriptors above `2` (so direct `open("/dev/tty")` fails immediately with `ENXIO`).
   - **Launch model (`1B`)**: Unleased macOS launches use direct `posix_spawn` (`POSIX_SPAWN_SETSID | POSIX_SPAWN_CLOEXEC_DEFAULT`) with a last cancellable check immediately before spawn (no retroactive cancellation inside spawn) and record `t_go` on successful return. Leased macOS and all Linux workloads use a pre-Tokio single-threaded gated `fork` before any worker threads start (requiring a live OS thread count of `1`, failing closed with exit `126` otherwise), async-signal-safe child setup, and a one-byte grant gate (`G`) that fixes `t_go` only after setup and durable lease publication. A `5 s` preparation fuse from validated prep aborts with exit `126` and zero workload execution if setup stalls before admission.
   - **Linux descriptor sealing**: On Linux, entry seals inherited descriptors with `SYS_close_range(3, u32::MAX, CLOSE_RANGE_CLOEXEC)` without `/proc/self/fd` fallback; unsupported, denied, or incomplete sealing fails closed with exit `126` in `headless-exec` and fails open without spawning in `headless-hook`.
2. **Hermetic non-interactive environment**: Baseline mode injects `CI=1`, `NONINTERACTIVE=1`, `TERM=dumb`, `GIT_TERMINAL_PROMPT=0`, `PAGER=cat`, `GIT_PAGER=cat`, `MANPAGER=cat`, `LESS=-FRX`, `SSH_ASKPASS_REQUIRE=never`, `DEBIAN_FRONTEND=noninteractive`, and `HOMEBREW_NO_AUTO_UPDATE=1`. Under `--env-mode clean`, strips ambient variables, pins `PATH` (`--clean-path` or `/usr/bin:/bin:/usr/sbin:/sbin`), isolates `HOME`/`ZDOTDIR` in a private `0700` temp directory (removed only after confirmed stop, otherwise reported as retained), disables shell/git startup hooks (`GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, `BASH_ENV=""`, `ENV=""`), resolves bare `cmd[0]` against the pinned `PATH`, and passes byte-exact `--set-env` values.
3. **Single-clock outcome priority, `--kill-grace`, and caller watch**:
   - Starting from `t_go`, one monotonic outcome wins per run: `WrapperSignal` (`128+sig`) > `CallerDied` (`129`) > `WallTimeout` (`125`) > `IdleTimeout` (`124`) > `Completed` (child exit status). Expiry is decided before read credit; only positive workload `stdout`/`stderr` bytes advance the idle timer (never EOF, sink progress, probe activity, or diagnostics).
   - On abort, the wrapper sends `SIGTERM` to `-PGID` immediately with zero added wait for disk, probe, output, or receipt, waits `--kill-grace` (default **`250 ms`**, `0.25 s`), and escalates to `SIGKILL` if needed. A single `ChildAnchor` (`waitid(..., WNOHANG | WNOWAIT)` through final group delivery, reaped once via `waitpid(pid, WNOHANG)`) prevents premature leader reuse or post-reap signaling.
   - Caller death is monitored via macOS `kqueue(EVFILT_PROC | NOTE_EXIT)` or Linux `pidfd` + bounded PPID fallback with four synchronous checkpoints (post-registration, pre-admission, exec-error EOF/direct return, and pre-completion latch). Setting wrapper-only `HEADLESS_EXPECTED_PPID` (positive ASCII integer) fails with exit `2` if malformed or exit `129` with zero workload if entry `ppid` already differs; it is retained only across same-PID alias re-exec and stripped from helpers and workloads.
4. **Decoupled forwarding, regular-file backpressure, and `S`-relative settlement limits**:
   - Inherited `stdout`/`stderr` destinations are classified at startup (`same_file_identity`). Proven-distinct destinations use independent lazy writers; shared or ambiguous pipes use one ordered arbiter emitting `<= 512 B` chunks with a single reserved chunk-boundary priority alert slot. Inherited OFD flags (`O_NONBLOCK`) are never mutated.
   - Regular-file (`S_ISREG`) redirects reuse the actual FD/offset/append semantics with in-process read-pause backpressure (`<= 16 KiB` read reservation, zero eviction on healthy files; `ENOSPC`/`EIO` wakes and drains to counted discard). Live independent stderr warns on incomplete output even at exit `0` and surfaces both timeout and loss alerts despite a full stdout pipe.
   - Settlement is measured from **`S = t_reaped`** (after group teardown, never `t_go` or `SIGTERM`):
     - Failed/cancelled bulk drain cutoff: **`S + 20 ms`**
     - Normal `Completed` bulk drain cutoff (including nonzero child exit and `S_ISREG`): **`S + 50 ms`**
     - Receipt admission cutoff: **`S + 90 ms`** (no receipt admitted at or after `S + 90 ms`)
     - Hard `_exit` request deadline: **`S + 100 ms`**
   - **Physical kernel boundary (`TH_UNINT` / `TASK_UNINTERRUPTIBLE`)**: These bounds are userspace request deadlines. Under uninterruptible kernel I/O stalls on redirected files, lease directories, isolated `HOME`, or forensic storage, the kernel may defer physical process exit (`wait4`), lock release, or late filesystem visibility.
5. **Private stream receipt (`--receipt-fd N` only)**:
   - Only `--receipt-fd N` (`N >= 3`) is supported. Passing legacy `--receipt PATH` (or a malformed, out-of-range, `< 3`, or unopened FD) fails immediately with exit code **`2`** before starting any workload.
   - At entry, `N` is `fstat`-verified and duplicated `CLOEXEC`; only writable non-stdio `S_IFIFO` (pipe/FIFO) or connected `S_ISSOCK` (Unix socket) descriptors are admitted. Regular files (offset and contents left untouched), devices, directories, read-only ends, and `dup(0/1/2)` stdio aliases are rejected with zero receipt bytes, no FD flag or socket-shutdown mutations, and a stderr warning without altering the workload exit code.
   - Transport emits one compact JSON object + `\n`, **`<= 512 B` including `\n`**, identical on pipes and sockets (`schema_version: 1`, `outcome`, `exit_code`, and bounded frozen accounting counters without variable-length argv or path fields). Delivery is a single off-reactor non-blocking attempt; kernel acceptance is not a durability promise, and the caller owns any persistence to disk.
6. **Gated `flock` leases and startup `quarantine/`**:
   - Wrapper-owned `LeaseNameLock` stages and publishes exclusive `0600` `flock`ed lease records (`boot_id`, UID, `PID = PGID > 1`, live `birth_us`) and pins the locked open file description through verified cleanup.
   - `--reap-stale-leases` leaves active locked leases untouched and freshly revalidates boot, UID, PGID, and live **non-zombie** leader `(pid, birth_us)` before *each* `SIGTERM` and `SIGKILL`. Ambiguous or recycled identities are never signaled.
   - On `headless-run` startup only, positively verified leaderless orphan leases are moved under lock (without replacement) into `0700` `<lease-dir>/quarantine/` so later startups skip them without signaling surviving descendants. Explicit `headless-run --reap` / `headless-exec --reap-stale-leases` never moves entries into or out of quarantine, counts quarantined and other unresolved entries, and returns exit code **`1`** whenever unresolved entries remain.

## Scope Limits and Platform Verification Status

- **Linux runtime is `UNTESTED`**: Building or validating on macOS—including warnings-denied cross-checks (`cargo check --target aarch64-unknown-linux-gnu`)—is **not** linking or runtime proof. Linux runtime behavior remains explicitly **`UNTESTED`** until separately authorized native GNU and musl `cargo test` plus neutral verification pass on Linux, covering session/TTY isolation, sparse high FDs, denied/unsupported `close_range`, `pidfd` denial/fallback and adoption, `hidepid=2`, grace/`ESRCH`/PID reuse, lease retention, and denied `/proc/<pid>/stack`.
- **Caller death vs. wrapper crash**: In-process caller-watch fate-sharing triggers when the **caller** dies while the wrapper survives; if the **wrapper itself** receives `SIGKILL`, run `headless-run --reap` or `headless-exec --reap-stale-leases --lease-dir <dir>` to recover orphaned groups.
- **Leaderless orphans**: If a direct child (PGID leader) exits early leaving surviving descendants and the wrapper crashes before cleanup, `--reap-stale-leases` never signals without positive leader proof, retains the lease (`quarantine/` on startup), and exits `1` on explicit reap for operator inspection.
- **Self-detaching trees**: Single-`PGID` signaling cannot reach descendants that deliberately call `setsid()`/`setpgid()` to join a new group; containing arbitrary self-detaching trees requires OS process containers (Linux cgroups / macOS LaunchJobs).
- **Alias binary lookup**: When invoked via the `headless-run` alias without a colocated `headless-exec`, executable resolution uses `HEADLESS_EXEC_BIN` if non-empty and otherwise `$HOME/.local/bin/headless-exec`.

## Usage

The Rust binary unifies direct execution, subcommands (`run`, `reap-stale-leases`, `hook`), and `argv[0]` aliases (`headless-run`, `headless-hook`):

```sh
# Direct execution (also accepts explicit `run` subcommand)
headless-exec \
  --idle-timeout 120 \
  --wall-timeout 600 \
  --kill-grace 0.25 \
  --env-mode clean \
  --clean-path /usr/bin:/bin \
  --lease-dir /tmp/headless-leases \
  -- <command> [args...]

# Reap stale leases (also accepts `reap-stale-leases --lease-dir ...`)
headless-exec --reap-stale-leases --lease-dir /tmp/headless-leases

# Wrapper alias (defaults: idle 180s, wall 900s, baseline env, startup stale-lease reap)
headless-run <command> [args...]
headless-run --idle-timeout 60 -- <command> [args...]
headless-run --reap

# Hook adapter (also accepts `headless-exec hook ...`)
headless-hook rewrite --cmd "cargo test"
headless-hook auto < payload.json
```

### Private `--receipt-fd` usage and caller-owned persistence

Callers that want a structured result create a private pipe (or connected Unix socketpair), pass the write end via `--receipt-fd N`, validate the single `<= 512 B` `\n`-terminated JSON frame, and persist it themselves if durable storage is needed:

```python
import json, os, subprocess

r_fd, w_fd = os.pipe()
os.set_inheritable(w_fd, True)
proc = subprocess.Popen(
    ["headless-exec", "--receipt-fd", str(w_fd), "--", "pytest", "-q"],
    pass_fds=(w_fd,),
)
os.close(w_fd)
chunks = []
while chunk := os.read(r_fd, 4096):
    chunks.append(chunk)
os.close(r_fd)
rc = proc.wait()

raw = b"".join(chunks)
assert 0 < len(raw) <= 512 and raw.endswith(b"\n") and raw.count(b"\n") == 1
receipt = json.loads(raw.decode("utf-8"))
assert receipt["schema_version"] == 1 and receipt["exit_code"] == rc
# Caller owns optional persistence (e.g., atomic write to a caller-chosen path).
```

Passing `--receipt /path/to/file.json` is rejected with exit code `2` before any workload starts.

Exit codes: child exit code (`completed`), `124` (`idle_timeout`), `125` (`wall_timeout`), `129` (`caller_died`), `128+sig` (`signal`), `126`/`127` (`spawn_error` or `5 s` prep fuse / FD seal failure), `2` (CLI usage error).

## Timeout Evidence (`hx-probe`)

CLI settings override the named parent variables before `--env-mode clean` isolates the child:

| CLI | Parent variable | Default |
| --- | --- | --- |
| `--forensics {auto,off}` | `HEADLESS_FORENSICS` | `auto` |
| `--forensic-budget SECONDS` | `HEADLESS_FORENSIC_BUDGET` | `0.25`; finite `0..5`, zero disables |
| `--forensic-dir DIR` | `HEADLESS_FORENSIC_DIR` | system temp directory |

Use an existing, writable base directory with no symlink components (macOS system `/tmp` and `/var` aliases are normalized). A lazy in-process `64 KiB` `hx-probe` thread arms only when remaining time drops below `min(250 ms, relevant timeout / 2)` (honoring smaller budgets or `off`) and never delays `SIGTERM`. Only workload output resets idle time and invalidates stale idle probe generations.

On matching timeout, the probe publishes a private `0700` `headless-forensics-*` directory containing `0600` `tree.json` (up to 256 same-UID group members, no argv) and `stack.txt` (up to `256 KiB`; macOS `/usr/bin/sample` call graph in its own group, or Linux unprivileged `/proc/<pid>/stack`). Completion, cancellation, or stale generations discard staging without advertising unverified paths. Keep captured files private; the owner is responsible for cleaning retained timeout directories.

## Agent Hook Integration (`headless-hook`)

Zero-Tokio synchronous fail-open `PreToolUse` adapter (`rewrite`, `antigravity`, `codex`, `auto` modes) that wraps allowed batch build/test commands (e.g., `cargo test`, `pytest`, `python3 -m unittest`, `swift test`, `npm test`, `go test`) in `headless-run` while skipping already-wrapped calls, fast non-batch commands, help/version probes, and compound shell expressions (`|`, redirects, `;`, arbitrary `&&`).

When `rtk` is installed, `headless-hook` composes `rtk` *inside* `headless-run` idempotently, normalizes CRLF and CR to LF, and bumps timeouts to `900`/`900` for buffered `rtk` output. `rtk rewrite` exit codes `0` and `3` are accepted **only** when complete stdout reaches EOF by `min(1.5 s deadline, observed exit + 25 ms)`. If a descendant holds `rtk` stdout open past the **`25 ms` post-exit EOF cap** (or output overflows), the hook kills and reaps the anchored `rtk` group and fails open without using the partial prefix. Opt out per invocation via `HEADLESS_DISABLED=1 <cmd>`.

A portable Pi extension package is provided in `pi-package/` (`package.json` + `z-headless-exec.ts`); Antigravity and Codex wire directly to `headless-hook antigravity` / `headless-hook codex` (or `headless-hook auto`).

## Build, Opt-In Staging, and Conformance

### Portable offline release build

```sh
cargo build --manifest-path tools/headless-exec/rust/Cargo.toml --release --locked --offline
```

### Opt-in staging and drift verification (`tools/deploy_local.py`)

Staging is strictly opt-in via `--headless-bin-dir DIR` on `deploy` and `check`. Omitting `--headless-bin-dir` preserves default behavior with zero Cargo probing or binary writes. `--headless-bin-dir` cannot be combined with `--skip-audit` or `--intent-bridge-only`.

```sh
# Preview build/reuse plan and report destination conflicts without writing
python3 tools/deploy_local.py deploy --dry-run --headless-bin-dir <dir>

# Run repo audits, build offline in isolated scratch, smoke-test over --receipt-fd, and stage atomically
python3 tools/deploy_local.py deploy --headless-bin-dir <dir>

# Read-only drift check (verifies inputs, toolchain, exact raw binary SHA-256, modes, and relative aliases)
python3 tools/deploy_local.py check --headless-bin-dir <dir>
```

A managed staging directory contains four entries:
- `headless-exec` (regular file, `0755`)
- `headless-run` (relative symlink `-> headless-exec`)
- `headless-hook` (relative symlink `-> headless-exec`)
- `.headless-exec-build.json` (regular file, `0600`, published last; closed schema v1 covering sorted crate inputs including inactive `cfg` files, toolchain identity, exact raw artifact SHA-256, and literal alias targets)

Unrelated neighbor files in `<dir>` are left untouched. Read-only `check` never rebuilds, repairs, or executes an untrusted installation; any byte change, mode change, non-relative symlink, missing entry, or leftover staging file fails closed.

### Migration from unmanaged legacy installs

`deploy_local.py` refuses to overwrite unmanaged legacy `headless-exec` / `headless-hook` symlinks, shell `headless-run` wrappers, locally modified binaries, or interrupted installs (there is no `--force` flag). To migrate an existing directory:

1. Stage and verify the Rust binary in a clean temporary directory first (using `HEADLESS_EXEC_BIN` for nonstandard prefixes, or an isolated `HOME` with `HOME/.local/bin` to test default resolution).
2. Explicitly back up and remove the legacy unmanaged `headless-exec`, `headless-run`, and `headless-hook` entries from the target directory once ready.
3. Run `python3 tools/deploy_local.py deploy --headless-bin-dir <dir>` followed by `python3 tools/deploy_local.py check --headless-bin-dir <dir>`.

### Conformance Inventory, Neutral Supplement, and Audit

`tools/headless-exec/conformance/` preserves the full legacy inventory and extends verification for v2 without altering the frozen base 18-case / 9-series contract:

- [`v2_inventory_map.json`](conformance/v2_inventory_map.json): Fail-closed 126-entry mapping of every entry in [`cases.json`](conformance/cases.json) (99 test cases, 7 release controls, 20 wrapper/CLI extras) to `preserved_v2`, `replaced_v2` (named v2 replacement), or `retired_ratified` (zero silent skips).
- [`product_manifest.template.json`](conformance/product_manifest.template.json): Product manifest schema (`receipt_mode: "fd"`, `receipt_fd_flag: "--receipt-fd"`, `shared_pipe_arbiter: true`, `qa10_contract: "stream_commit"`, explicit aliases, separate fault image).
- [`v2_supplement.py`](conformance/v2_supplement.py): Separately versioned (`schema_version: 2`) compulsory supplement implementing `V11b`, `V15b`, `V16_unconditional`, `V19`, `V20`, and the 3-window quiescent serial `B4_timed` protocol.
- [`v2_audit.py`](conformance/v2_audit.py): Independent fail-closed auditor enforcing strict duplicate-key/non-finite rejection, inventory bijection, non-vacuous base + supplement verification checks, paired telemetry conservation (`<= 1e-6`), and SHA-256 artifact sealing.

## Tests

```sh
cargo test --manifest-path tools/headless-exec/rust/Cargo.toml --locked --offline
python3 -B -m unittest discover -s tools/headless-exec/conformance -p 'test_*.py' -v
python3 -B -m unittest tools.test_deploy_local -v
```
