---
name: verification-harness-design
description: "Design and audit build/test harnesses, deterministic simulators, anomaly/crash fault-injection loops, user-flow verifiers, caches, native/VM runners, long-run qualification and autonomous verification loops."
---

# Verification Harness Design

Audit `Run(T, E, τ, R) -> Pass | Fail | Inconclusive` across tree, environment, concurrency/crashes and control loop. Match controls to hazards; no soak or watchdog gates for an unrelated focused check. [Failure catalog](references/deductive-failure-catalog.md) | `first-principles-axiomatic-design` (boundaries) | `proof-guided-implementation` (green tests don't prove invariants) | `xunit-test-patterns` (tests).

## M1. Total Input Closure & Positive Allowlists
- Hash a **positive env allowlist** (never a denylist) + exact compiler/runtime/OS-SDK fingerprints; reject unknown build-override prefixes.
- Isolate dotfiles (`GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, isolated `HOME`/`GNUPGHOME`/pkg configs); `execve`/`--norc` + allowlisted `PATH` (human shims in `~/.zshrc`, never `~/.zshenv`); pin `LC_ALL`/`TZ` and offline policy.

## M2. Coordinate-Invariant & Content-Addressed Purity
- Key non-relocatable caches (`.pcm`, `.pch`, `.d`, `DerivedData`, `.tsbuildinfo`) by checkout-path hash; remap baked paths (`--remap-path-prefix`, `-fdebug-prefix-map`) and verify cross-worktree byte parity.
- Keep scratch paths `< 104 B` (BSD/macOS `sun_path`); enforce Stage-0 case parity on APFS/NTFS; scrub VM/container bases (host mounts, `known_hosts`, `/tmp`, clock drift).

## M3. Epistemic Soundness, Meta-Testing & Non-Vacuity (Anti-False-Green)
- Fail closed on uncategorized non-doc files; mutate indirect deps (`build.rs`, `include_bytes!`, shaders, manifests, fixtures) to prove cache invalidation.
- Runtime claims require `executed_test_count > 0` and passing SUT-PID-bound oracles for every required target. Use `set -euo pipefail`, split `local x` from `x=$(cmd)` to preserve status and reap every child. Stream logs to `<log>.unfinished`; rename atomically on exit. Fail on missing terminal summaries or trailing leak/sanitizer dumps even after passing totals. Diff scheduling-sensitive goldens byte-for-byte. Reuse verdicts only for identical `(binary, dynamic assets, env, OS/SDK)`.
- **Coverage meta-test vs. as-delivered binary & differential oracles**: coverage-instrumented (`gcov`/profile) runs test the *test suite* (using boundary/bitmask `testcase` probes for MC/DC independent condition effects and 3-mode `ALWAYS`/`NEVER` assert/pass-through/coverage parity)—always re-verify on the **as-delivered release configuration** and compare **optimizations-on vs. optimizations-off** outputs (and debug-allocator uninit/post-free poison + sentinel overlays) to expose UB or compiler miscompiles.
- **App/service verifier non-vacuity**: *ready* = usable from an empty data dir (migrations/seeds done, never a shallow port ping); drive real entry points via stable semantic handles (never internal setters); observe actual file/net/git touches of `--dry-run`; kill **only** owned PIDs/PGIDs (never by process name) so **proof artifacts survive cleanup**; mark stand-in env steps `unverified`.

## M4. Temporal-Causal Invariants, Deterministic Simulation & Anomaly Loops
- Wait on complete causal postconditions or atomic transitions (ban `sleep` / indirect `settled()`).
- **Deterministic Simulation & Anomaly Fault Loops (when testing consensus, storage, codecs, or recovery)**:
  - **Seed-driven simulation (DST / VOPR)**: stub clock, network, and disk I/O behind a deterministic `(git_sha, seed)` simulator to compress virtual time and inject packet drop/reorder, partitions, and read/write corruption against real production assertions plus global state/replica-convergence checkers.
  - **Two-pass $N$-th fault counter & crash-VFS loops**: step fault point $N = 1, 2, \dots$ until fault-free completion across allocator OOM and VFS I/O errors in **both** *one-shot* (fail at $N$ only) and *persistent* (fail at $\ge N$) passes—including **compound faults during crash/rollback recovery**—enforcing **`0` resource/memory leaks** and post-fault `integrity_check` at every $N$. Simulate crash/power-loss via VFS snapshots + unsynced-write reordering, torn sectors, and garbage-extended appends, verifying all-or-nothing transaction state on reopen.
- Namespace ports (`0`), pasteboards, and scratch; gate shared host capacity with host-wide exclusion leases (`flock`/PID+TTL) **plus** pre/post host quiescence (`loadavg`, RAM/disk, thermal/AC/lock; dirty → `Inconclusive`).
- Atomic `temp -> fsync -> rename`; PGID + parent-death fate-sharing (`kqueue`/`PR_SET_PDEATHSIG`/pipe), external `flock`+start-time recovery (cgroups/LaunchJobs for `setsid`), `boot_id` reconciliation + durable wake outbox.
- **Long-run timeout forensics**: before the earlier idle/wall deadline arm one cancellable separate-group helper (no workload/lease FDs; one monotonic budget for census, sampling and disk). Helper output resets neither clock. Workload output resets only idle: invalidate stale idle capture, cancel/reap and re-arm before next expiry. Capture never delays timeout signals (M6) or changes exit/lease semantics. Keep bounded, private, filtered, identity-checked timeout evidence or report absence; discard on success.

## M5. Monotonic Progress & Telemetry Conservation
- **Scope**: check selection against independently expected target IDs and approved budget before heavy work; verify actual results by ID (M3), not just count. One or all targets can be required. Only a proper-subset claim also needs `0 < affected < total`. An authorized no-op is not a runtime pass.
- **Qualification Stage-0 (`<= 10 s`, fail closed)**: validate external prerequisites for all selected stages including tail (cert `OU`, keychain, VM digests, entitlements, RAM/disk). Order independent stages by decreasing `P(fail)/C`; emit lossless single-pass metrics and per-item checkpoints.
- **Ceilings** allow less work, never omitted requirements. Enforce exact cardinality where specified.
- **Work-count gate before stress**: within Stage-0 reset fixed-seed fixtures at `N,2N,4N,8N`. At every size require **correct output values and cardinality** plus **inner visits/hops `W(n) > 0`**. Outer calls can hide rescans; a dead counter satisfies an upper bound. Predeclare a justified doubling bound with slack (e.g. `W(2n) <= 2W(n)+2`). Require linear control pass and rescan-mutant failure. Missing proof, breach or overrun blocks stress; finite counts don't prove Big-O.
- **Paired sub-stage telemetry conservation**: for empirical latency/resource benchmarks, retain raw uncompacted per-sample arrays (`sub_stages`, `total`, resource counters, original index) and mechanically verify `sum(sub_stages) == total` plus exact rank (`p95 == sorted(samples)[rank]`). Never subtract marginal quantiles (`T_p95 - q_p95`) to infer residuals and never filter host-jitter outliers—attribute spikes via paired sub-stage breakdown.
- **Latency-gated soak**: probe for `K` completions fitting idle TTL. Flush start (0, latency N/A), each `K` and nonempty remainder with phase, range, count, monotonic elapsed and latency/step; no empty ticks. Per phase skip two full warmups, freeze median of next three full buckets. On a clean host with positive baseline, two consecutive full buckets strictly `> 2x` baseline → persist both and abort nonzero; reset on recovery. Partials are telemetry only. Missing/nonpositive baseline, fewer than two post-calibration full buckets or dirty host → `Inconclusive`, block tail. Stops spend, not Big-O proof.

## M6. Single Executable Truth & Bounded Control
- Single tested CLI driver + `schema_version` artifacts + persisted claim-dedup/falsified-path ledger. A hook claiming the same check must match the driver's inputs, scope and verdict; a hook pass against a driver fail is drift. A subset check cannot attest the full lane.
- **Build the lever**: for recurring or easy-to-miss work, check one unit manually, build the smallest idempotent driver, rerun it on that unit and preserve it for reviewers. Commit only when authorized. For unavoidable fan-out, freeze recipe/checks/write fences in a read-only spec.
- **3 anti-laundering caps**: per-family, heavy runs/SHA, and task/workspace runs + wall time—**persisted across interrupts/renames/splits/handoffs** (extend only via approved replanning).
- **Headless jobs**: `setsid()` + pipes + `/dev/null` stdin → `/dev/tty` `ENXIO`; `CI=1`, `TERM=dumb`, `GIT_TERMINAL_PROMPT=0`, `PAGER=cat`, SSH `BatchMode=yes`. Bound forwarding off-watchdog. For supervised jobs, atomically choose exit/idle/wall; only a winning timeout sends `TERM` to workload `-PGID` immediately (never wait on capture, disk or joins), then `KILL` survivors after grace. Reap waitable child, verify group death and reap helper independently.

**Proportionality**: no formal or mutant proofs for static allowlists, fingerprints, shell flags, counters or schemas. Exercise dynamic hazards: M3 invalidation mutations, M4 concurrency/DST/anomaly loops, M4/M5 `SIGKILL` atomicity and applicable long-run gate transitions.
