---
name: verification-harness-design
description: "Design and audit build/test harnesses, sanitizer/fuzz/mutation matrices, deterministic simulators, anomaly/crash fault-injection loops, user-flow verifiers, caches, native/VM runners, and autonomous verification loops."
---

# Verification Harness Design

Audit `Run(T, E, τ, R) -> Pass | Fail | Inconclusive` across tree, env, concurrency/crashes, and control loop. Match controls to hazards (no soak/watchdog gates on an ordinary focused test). [Failure catalog](references/deductive-failure-catalog.md) | `first-principles-axiomatic-design` | `proof-guided-implementation` | `xunit-test-patterns`.

## M1. Total Input Closure & Positive Allowlists
- Hash a **positive env allowlist** (never a denylist) + exact compiler/runtime/OS-SDK fingerprints; fail closed on unknown build-override prefixes.
- Isolate dotfiles (`GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, isolated `HOME`/`GNUPGHOME`/pkg configs); `execve`/`--norc` + allowlisted `PATH` (human shims in `~/.zshrc` only, never `~/.zshenv`); pin `LC_ALL`/`TZ` and offline policy.

## M2. Coordinate-Invariant & Content-Addressed Purity
- Key non-relocatable caches (`.pcm`, `.pch`, `.d`, `DerivedData`, `.tsbuildinfo`) by checkout-path hash; remap baked paths (`--remap-path-prefix`, `-fdebug-prefix-map`) for cross-worktree byte parity.
- Keep scratch `< 104 B` (BSD/macOS `sun_path`); enforce Stage-0 case parity on APFS/NTFS; scrub VM/container bases (mounts, `known_hosts`, `/tmp`, clock drift).

## M3. Epistemic Soundness, Meta-Testing & Non-Vacuity (Anti-False-Green)
- Fail closed on uncategorized non-doc files; mutate indirect deps (`build.rs`, `include_bytes!`, shaders, manifests, fixtures) to verify cache invalidation.
- Require `executed_test_count > 0` and passing SUT-PID-bound oracles per required target—**any enumerator/audit/report script inspecting `0` items must exit non-zero**. Enforce `set -euo pipefail`, split `local x` from `x=$(cmd)` to preserve exit codes, reap children, stream to `<log>.unfinished` + atomic rename, fail on missing terminal summaries or trailing leak/sanitizer dumps, diff scheduling-sensitive goldens byte-for-byte, and reuse verdicts only on matching `(binary, dynamic assets, env, OS/SDK)`.
- **Coverage meta-tests, sanitizers, property/fuzz & mutation**: `gcov`/coverage builds meta-test the *suite* (via MC/DC `testcase` boundary/bitmask probes and 3-mode `ALWAYS`/`NEVER` parity)—always re-run on the **as-delivered release binary** plus **optimizations-on vs. optimizations-off** differential parity and debug-allocator poison/sentinels. Split incompatible native sanitizers into separate lanes (`ASan+UBSan -fno-sanitize-recover=all`, `TSan`, Clang `MSan`). Use property shrinking (`roundtrip`/`idempotence`/`invariant`/`differential`), coverage-guided fuzzing (`libFuzzer`/`AFL++`/`cargo-fuzz`/`Atheris` + dictionaries), and mutation testing (`mewt`/`cargo-mutants`, classifying survivors into equivalent vs. missing assertion vs. bug).
- **Mechanical AST/SAST rule gates**: encode recurring defects or security sinks into test-first `semgrep` / `ast-grep` / CodeQL rules with mandatory positive + near-miss negative fixtures and non-vacuous DB/SARIF checks via [scripts/static_scan_guard.py](scripts/static_scan_guard.py) ([references/mechanical-ast-lint-authoring.md](references/mechanical-ast-lint-authoring.md)).
- **App/service verifiers**: *ready* = usable from empty data dir (migrations/seeds done, not shallow port ping); drive real entrypoints via semantic handles; observe `--dry-run` file/net/git touches; kill **only** owned PIDs/PGIDs (never by name) so proof artifacts survive; mark stand-in env steps `unverified`.

## M4. Temporal-Causal Invariants, DST & Anomaly Loops
- Wait on complete causal postconditions or atomic transitions (ban `sleep` / indirect `settled()`).
- **Consensus/storage/codec/recovery simulation**:
  - **Seed-driven DST**: stub clock/net/disk behind a `(git_sha, seed)` simulator compressing virtual time while injecting packet drop/reorder, partitions, and disk corruption against active assertions + replica-convergence checkers.
  - **Two-pass $N$-th fault & crash-VFS loops**: step $N = 1, 2, \dots$ to completion across allocator OOM and VFS I/O faults in *one-shot* ($N$ only) and *persistent* ($\ge N$) passes—plus **compound faults during crash/rollback recovery**—requiring **`0` memory/FD/lock leaks** and `integrity_check` at every $N$. Replay power-loss via VFS snapshots + unsynced write reordering, torn sectors, and garbage-extended appends before `fsync` (+ journal-order monitor).
- Namespace ports (`0`), pasteboards, scratch; enforce host exclusion leases (`flock`/PID+TTL) **plus** pre/post host quiescence (`loadavg`, RAM/disk, thermal/AC/lock; dirty → `Inconclusive`).
- Atomic `temp -> fsync -> rename`; PGID + parent-death fate-sharing (`kqueue`/`PR_SET_PDEATHSIG`/pipe), `flock`+start-time/cgroup/LaunchJob recovery, `boot_id` reconciliation + durable wake outbox.
- **Timeout forensics**: pre-arm one cancellable separate-group helper before the earlier idle/wall deadline (no workload/lease FDs; **one shared monotonic budget** covering census, sampling, and disk I/O). Helper output resets neither clock; genuine workload output resets idle only (invalidating/cancelling stale idle capture and re-arming). Capture never delays timeout `TERM` (M6) or alters exit/lease semantics. Retain only bounded, private, filtered, PID-identity-verified evidence (or report explicit absence); discard on success.

## M5. Monotonic Progress & Telemetry Conservation
- **Scope**: verify selected IDs against independently expected target IDs and budget pre-run, then verify passing oracles by ID (M3), not count alone (`0 < affected < total` required only for proper-subset selectivity claims; authorized docs-only no-op != runtime pass). Ceilings allow less work, never missing/duplicate required outputs.
- **When the qualification contract requires Stage-0 (`<= 10 s`, fail closed; `10.0 s` valid, `> 10.0 s` blocks)**: check all prerequisites incl. tail (cert `OU`, keychain, VM digests, entitlements, RAM/disk); order stages by decreasing `P(fail)/C`; single-pass metrics + per-item checkpoints.
- **Work-count qualification**: reset fixed-seed fixtures independently at `N,2N,4N,8N`; assert exact output values + cardinality and **required inner visits `W(n) > 0`** (outer calls hide rescans). Test every adjacent pair against a predeclared doubling bound (e.g. `W(2n) <= 2W(n)+2`); require linear control pass and rescan-mutant failure. Finite counts != Big-O proof. For metadata-only lookups, hold keys and metadata fixed while scaling cold bytes: require positive lookup work but zero payload reads.
- **Event sampling**: for implementation-dependent triggers, fix the workload **or** the steady event count, never both. For a count target, drive input until reached under a preset work/time limit; shortfalls never pass. After predeclared warmup, match timings one-to-one against independent event records. Report cadence and actual count `m`; nearest rank is `ceil(p*m)` (one-based, `m >= 1`).
- **Sub-stage telemetry**: retain raw per-sample arrays (`sub_stages`, `total`, counters, index), verifying `sum(sub_stages) == total` and the value at the exact rank; never subtract marginal quantiles (`T_p95 - q_p95`) or drop jitter outliers.
- **Production comparators**: inherit prototype ON/OFF ratios or skip gates only if OFF removes just the measured work on matched inputs with baseline checks intact. Never add redundant work to manufacture a difference. For fused checks propose fault injection against an independent oracle and absolute performance limits; these do not prove incremental cost.
- **Latency-gated soak**: probe healthy steps to fix `K` completions fitting idle TTL. Flush start (`0` count, latency N/A), every `K`, and nonempty final partial (phase, range, count, monotonic duration, duration/step; zero empty ticks). Per homogeneous phase: skip `2` full warmups, freeze median of next `3` full buckets (never reuse across phases). Clean host + positive baseline: `2` consecutive full buckets strictly `> 2x` baseline (`== 2x` recovers/resets) → persist both offending records and abort nonzero. Partials are telemetry only. Nonpositive baseline, `< 2` post-calibration full buckets, or dirty host → `Inconclusive`, block tail.

## M6. Single Executable Truth & Bounded Control
- For a shared gate, use one tested CLI driver + `schema_version` + disk ledger. Same-claim hooks must route through the driver with matching inputs/scope/verdict (disagreement = drift; smoke hooks attest subset only).
- **Recurring or easy-to-miss work** (not a short, fully enumerated edit list): verify 1 unit manually → build smallest idempotent driver → rerun on that unit → preserve for reviewers (commit when authorized); freeze unavoidable fan-out recipes/fences in a read-only spec.
- **Anti-laundering caps**: per-family, heavy runs/SHA, and task/workspace runs + wall TTL—persisted across interrupts/renames/splits/handoffs.
- **Headless watchdog**: `setsid()` + pipes + `/dev/null` stdin (`/dev/tty` → `ENXIO`), `CI=1`, `TERM=dumb`, `GIT_TERMINAL_PROMPT=0`, `PAGER=cat`, SSH `BatchMode=yes`. Atomically pick one `exit | idle | wall` winner (wall TTL never extended by output); winning timeout sends `TERM` to workload `-PGID` immediately (unblocked by capture/disk/helper), `KILL`s group survivors after grace, reaps waitable child, verifies group death, and reaps capture helper independently.

**Proportionality**: skip formal/mutant proofs on static allowlists, shell flags, or schemas; test dynamic hazards (M3 invalidation mutants, M4 concurrency/DST/anomaly loops, M4/M5 `SIGKILL` atomicity, long-run gate edges).
