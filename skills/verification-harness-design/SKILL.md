---
name: verification-harness-design
description: "Design and audit build/test/qualification harnesses, repo-local user-flow verifiers, deterministic verification levers, checkpoint caches, native/VM runners, and autonomous verification loops (M1–M6)."
---

# Verification Harness Design

Audit `Run(T, E, τ, R) -> Pass | Fail | Inconclusive` across tree, env, concurrency/crash trajectory, and control loop. Refs & companions: `references/deductive-failure-catalog.md` | `first-principles-axiomatic-design` (Axiom 1/2, `I -> 0`) | `proof-guided-implementation` (dynamic invariants; green tests != proof) | `xunit-test-patterns` (smells/fixtures/doubles).

## Six Meta-Principles (M1–M6)

### M1. Total Input Closure & Positive Allowlists
- Hash a **positive env allowlist** (never a denylist) + exact compiler/runtime/OS-SDK fingerprints; reject unknown build-override prefixes.
- Isolate dotfiles (`GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, isolated `HOME`/`GNUPGHOME`/pkg configs); `execve`/`--norc` + allowlisted `PATH` (human shims in `~/.zshrc`, never `~/.zshenv`); pin `LC_ALL`/`TZ` and offline policy.

### M2. Coordinate-Invariant & Content-Addressed Purity
- Key non-relocatable caches (`.pcm`, `.pch`, `.d`, `DerivedData`, `.tsbuildinfo`) by checkout-path hash; remap baked paths (`--remap-path-prefix`, `-fdebug-prefix-map`) and verify cross-worktree byte parity.
- Keep scratch paths `< 104 B` (BSD/macOS `sun_path`); enforce Stage-0 case parity on APFS/NTFS; scrub VM/container bases (host mounts, `known_hosts`, `/tmp`, clock drift).

### M3. Epistemic Soundness & Non-Vacuity (Anti-False-Green)
- Fail closed on uncategorized non-doc files; mutate indirect deps (`build.rs`, `include_bytes!`, shaders, manifests, fixtures) to prove cache invalidation.
- `set -euo pipefail`, ban `local x=$(cmd)` exit masking, reap every child PID, assert `executed_test_count > 0` + SUT-PID-bound observable oracles. Stream wrapper logs to `<log>.unfinished` and rename atomically on exit; fail on missing terminal summary lines (mid-run crash under fail-fast) or trailing Debug memory-leak/sanitizer dumps appended after passing totals, and diff scheduling-sensitive golden snapshots byte-for-byte. Reuse verdicts only on identical `(binary, dynamic assets, env, OS/SDK)`.
- **App/service verifier non-vacuity**: *ready* = usable from an empty data dir (migrations/seeds done, never a shallow port ping); drive real entry points via stable semantic handles (never internal setters); observe actual file/net/git touches of `--dry-run`; kill **only** owned PIDs/PGIDs (never by process name) so **proof artifacts survive cleanup**; mark stand-in env steps `unverified`.

### M4. Temporal-Causal Invariants & Resource Leases
- Wait on complete causal postconditions or atomic transitions (ban `sleep` / indirect `settled()`).
- Namespace ports (`0`), pasteboards, and scratch; gate shared host capacity with host-wide exclusion leases (`flock`/PID+TTL) **plus** pre/post host quiescence (`loadavg`, RAM/disk, thermal/AC/lock; dirty → `Inconclusive`).
- Atomic `temp -> fsync -> rename`; PGID + parent-death fate-sharing (`kqueue`/`PR_SET_PDEATHSIG`/pipe), external `flock`+start-time recovery (cgroups/LaunchJobs for `setsid`), `boot_id` reconciliation + durable wake outbox.
- **Pre-deadline forensics**: arm one cancellable separate-group helper before idle/wall expiry (zero workload/lease FDs, one monotonic census/sample/disk budget; helper bytes reset neither clock). Real workload output invalidates idle capture (cancel/reap helper, re-arm before next expiry). At expiry `TERM` workload `-PGID` immediately without waiting on capture/disk/join, `KILL` after grace, reap helper independently; capture never alters exit/lease semantics; store filtered identity-checked private evidence or discard on success.

### M5. Monotonic Progress & Telemetry Conservation
- **Stage-0 (`<= 10 s`, fail-closed)**: validate external preconditions for **all** selected stages including tail (cert `OU`, keychain, VM digests, entitlements, RAM/disk). Order stages by `P(fail)/C`; emit single-pass lossless telemetry + per-item checkpoints (`0 < affected < total` gates heavy phases).
- **Stage-0 work-count gate**: within preflight cap, reset fixed-seed fixtures across doublings (`N,2N,4N,8N`), assert output values/cardinality at every size, and count positive inner visits/hops (not outer calls) against predeclared justified bound/slack (`W(2n) <= 2W(n)+2`). Empty witness/overrun/breach blocks stress; require linear control pass + rescan-mutant fail (detects regressions, not asymptotic Big-O).
- **Ceiling vs. completeness**: allow less work under a ceiling; check required items separately so omissions fail. Keep exact cardinality where the contract requires it.
- **Bucket latency gate**: sizing probe picks `K` completions fitting idle TTL; flush start (`0` completions, latency `N/A`), every `K`, and final partial remainder (`phase, range, count, monotonic elapsed, latency/step`; ban mid-run `0`-count ticks). Skip `2` full warmups, freeze median of next `3` full buckets; `2` consecutive full buckets strictly `> 2x` baseline → persist both + abort nonzero (reset on recovery). Tail requires positive baseline + `>= 2` post-calibration full buckets (partials excluded from streaks/admission; insufficient full buckets or dirty host → `Inconclusive`, block tail; stops spend, not Big-O proof).

### M6. Single Executable Truth & Bounded Control
- Single tested CLI driver + `schema_version` artifacts + persisted claim-dedup/falsified-path ledger. A hook claiming the same check must match the driver's inputs, scope and verdict; a hook pass against a driver fail is drift. A subset check cannot attest the full lane.
- **Build the lever**: beyond 1–2 obvious edits, verify 1 unit manually, build the smallest idempotent rerunnable script/codemod/verifier, rerun on that unit, and commit durable levers (for unavoidable worker fan-out, freeze recipe/checks/write fences in a read-only spec).
- **3 anti-laundering caps**: per-family, heavy runs/SHA, and task/workspace runs + wall time—**persisted across interrupts/renames/splits/handoffs** (extend only via approved replanning).
- **Headless boundary**: `setsid()` + pipes + `/dev/null` stdin → `/dev/tty` `ENXIO`; `CI=1`, `TERM=dumb`, `GIT_TERMINAL_PROMPT=0`, `PAGER=cat`, SSH `BatchMode=yes`; bounded off-watchdog forwarding; atomic exit/idle/wall winner where only timeout winner signals `-PGID`, reaps waitable child, verifies group death, and reaps helper separately.

**Proportionality**: static controls (allowlists, fingerprints, shell flags, counters, schemas) need `0` formal/mutant proofs; apply dynamic tests strictly by hazard (M3 invalidation mutation, M4 concurrency, M4/M5 `SIGKILL` atomicity, V9–V11 gate transitions).
