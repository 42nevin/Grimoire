---
name: verification-harness-design
description: Design and audit build/test/qualification harnesses, checkpoint caches, native/VM runners, and autonomous verification loops (M1–M6). Use for false greens (under-invalidation, masked exits), cross-worktree caches, host/VM contention, crash orphans, hang forensics, bucket latency and work-count gates, or multi-revision livelocks.
---

# Verification Harness Design

Audit `Run(T, E, τ, R) -> Pass | Fail | Inconclusive`: tree, environment, concurrency/crash trajectory, control contract.

**On demand**: `references/deductive-failure-catalog.md` (failure matrix and fixtures).

**Companion routing**: Name applicable skills in reviews/handoffs; load on demand.
- `first-principles-axiomatic-design`: upstream design, Axiom 1/2 (`I -> 0`), proportionality.
- `proof-guided-implementation`: code invariants and counterexamples; passing tests are not proof.
- `xunit-test-patterns`: test smells, fixtures, doubles, SUT seams.

## Six Orthogonal Meta-Principles (M1–M6)

### M1. Total Input Closure & Positive Enumeration
- Hash a **positive env allowlist**, never a denylist; reject unknown build-override prefixes. Key stages on exact compiler/runtime/OS/SDK fingerprints.
- Isolate dotfiles (`GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, isolated `HOME`/`GNUPGHOME`/pkg configs). Direct `execve`/`--norc` + allowlisted `PATH`/env; human shims in `~/.zshrc`, not `~/.zshenv`. Pin `LC_ALL`/`TZ` and network/offline policy.

### M2. Coordinate-Invariant & Content-Addressed Purity
- What path/time/PID/host/FS assumption survives reuse? Isolate non-relocatable caches (`.pcm`, `.pch`, `.d`, `DerivedData`, `.tsbuildinfo`) by checkout-path hash. Remap paths for transferable binaries (`--remap-path-prefix`, `-fdebug-prefix-map`); verify byte parity.
- Short scratch paths (`<104B` BSD/macOS `sun_path`); Stage-0 case parity on case-insensitive FSs; scrub VM/container bases (host-absolute shares, stale `known_hosts`, `/tmp`, clock drift).

### M3. Epistemic Soundness & Witness Non-Vacuity (Anti-False-Green Mirror)
- What breaks yet exits `0`? Narrow input closures fail closed on uncategorized non-doc files; mutate indirect inputs (`build.rs`, `include_bytes!`, shaders, manifests, fixtures) to prove invalidation.
- `set -euo pipefail`; forbid `local x=$(cmd)` masking; check every child PID and assert `executed_test_count > 0`. Require observable oracles bound to actual SUT PIDs, never bare smoke exits or empty-loop asserts. Route universal invariants to `proof-guided-implementation`.
- Reuse verdicts only if `(binary, dynamic assets, env, OS/SDK)` match.

### M4. Temporal-Causal Invariants & Resource Exclusivity Leases
- What breaks under parallel load, lock, crash or restart? Wait for complete causal post-conditions or make transitions atomic; no sleeps/indirect `settled()`.
- Namespace partitionable names (pasteboard, port `0`, scratch); shared physical capacity needs host-wide exclusion lease (`flock`/PID+TTL) **and** pre/post quiescence (`loadavg`, RAM/disk, thermal/AC/lock); dirty -> Inconclusive.
- `write-temp -> fsync -> atomic rename`; isolated PGID + parent-death fate-sharing (`kqueue`/`PR_SET_PDEATHSIG`/liveness pipe), external `flock`+start-time lease recovery (cgroups/LaunchJobs for `setsid` escape), `boot_id` startup reconciliation + durable wake outbox.
- **Pre-deadline forensics**: Arm one cancellable separate-group helper before next idle/wall expiry, no workload/lease FDs, one monotonic census/sample/disk budget. Real workload output invalidates stale idle capture: cancel/reap helper and schedule fresh probe before next idle/wall expiry; helper bytes reset neither clock. At expiry TERM workload PGID without waiting for evidence/logs/disk/join; KILL after unchanged grace; cancel/reap helper independently. Capture cannot change workload/timeout exits or lease semantics. Filter identity-checked evidence; store bounded private evidence or report absence; discard on success.

### M5. Monotonic Progress & Telemetry Conservation
- What finished work is lost on crash or new metrics? Stage-0 (`<=10 s`, fail-closed) checks external preconditions for **all** selected stages including tail (cert `OU`, keychain, VM checksums, entitlements, RAM/disk).
- **Stage-0 work-count gate**: Within preflight cap, reset fixed-seed fixtures at each doubled size (`N,2N,4N,8N`); assert expected output values/cardinality at every size; count positive inner visits/hops, not outer calls. Check every adjacent pair against predeclared justified bound/slack (linear: `W(2n) <= 2W(n)+2` if two extra boundary visits at `2n`). Empty witness/overrun/breach blocks stress. Require known-linear control pass AND repeated-full-scan mutant fail. Finite doubling detects regressions, not asymptotic Big-O.
- Order by `P(fail)/C` (fast lint/signing first, VM soak last). Single-pass lossless structured telemetry (time, per-item peak RSS, counts, host) -> offline verdict; checkpoint every item; `0 < affected_stages < total_stages` gates between heavy phases.
- **Bucket latency gate**: Short sizing probe fixes `K` completions so healthy buckets fit idle TTL. Flush start (0 completions, latency N/A), every `K`, nonempty final remainder: phase/step range/count/monotonic duration/latency per step. Ban mid-run zero-count ticks, not start. Per homogeneous phase skip 2 full warmups, freeze median of next 3 full buckets; 2 consecutive full buckets strictly `>2x` baseline -> persist both, abort nonzero. Reset on recovery. Tail needs positive baseline and ≥2 comparable post-calibration full buckets; partials count toward neither streak nor admission. One full + partial, other insufficient evidence, or dirty host -> Inconclusive, no tail. Sustained slowdown stops spend, not a Big-O proof.

### M6. Single Executable Truth & Bounded Cybernetic Control
- One tested CLI driver; `schema_version` on checkpoints/receipts/ledgers; persist claim-dedup ledger and falsified paths.
- **Three caps (no budget laundering)**: per family; heavy runs per revision across all causes; task/workspace heavy runs + wall time. Same unresolved issue, same budget across interrupts/renames/splits/handoffs; extend only by explicit approved replanning.
- **Headless boundary**: Redirecting stdin alone leaves controlling terminal `/dev/tty` accessible. `setsid()` + pipes + `/dev/null` stdin -> `/dev/tty` `ENXIO`. Clean env: `CI=1`, `TERM=dumb`, `GIT_TERMINAL_PROMPT=0`, `PAGER=cat`, SSH `BatchMode=yes`. Bound forwarding off watchdog/receipt path; coalesce wakes. Finite monotonic idle/wall bound both stages; workload progress resets idle only. Atomic exit/idle/wall winner; only timeout winner signals workload `-PGID`. Reap waitable child, verify group dead; reap helper separately. Retain filtered private process tree (ps) + output tail off signal path.

## Verification Proportionality Split

- Static controls (allowlists, fingerprints, shell flags, counters, bounds, schemas): no formal proofs or mutant tests.
- Dynamic checks by hazard: M3 cache under-invalidation mutation, M4 async state-transition concurrency, M4/M5 `SIGKILL` lease/checkpoint atomicity. Deadline races, bucket transitions and work-count mutation only for corresponding hazards.
