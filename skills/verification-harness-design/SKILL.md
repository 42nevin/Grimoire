---
name: verification-harness-design
description: Design, audit, and harden build/test/qualification harnesses, checkpoint caches, native/VM runners, and autonomous verification loops from first principles (M1–M6). Use to deductively uncover unseen false greens (under-invalidation, masked exits), cross-worktree cache corruption, host/VM contention, crash orphans, and multi-revision agent livelocks before they occur.
---

# Verification Harness Design

Model any verification run as `Run(T, E, τ, R) -> Verdict ∈ {Pass, Fail, Inconclusive}` over declared tree `T`, ambient world `E`, concurrency/crash trajectory `τ`, and contract/control layer `R`. Specializes `first-principles-axiomatic-design` into **six orthogonal deductive axes (M1–M6)** covering both false negatives/waste AND silent false greens.

**References & companion skills** (load only when needed):
- `references/deductive-failure-catalog.md`: M1–M6 unseen failure-trigger -> structural-fix matrix & audit rubric.
- `first-principles-axiomatic-design`: Upstream First-Principles reduction, Axiom 1/2 (`I -> 0`), and verification proportionality.
- `proof-guided-implementation`: Code-level informal proofs & counterexample hunting (passing tests confirm cases, not general correctness).
- `xunit-test-patterns`: Individual test smells, fixtures, Test Doubles, and SUT testability seams inside test code.

## Six Orthogonal Meta-Principles (M1–M6)

Ask each **Deductive Question** during design/review to expose unseen failure classes proactively:

### M1. Total Input Closure & Positive Enumeration
- *Deduce*: "What implicit host/OS/toolchain channel is inherited without asking, and what breaks when it shifts?"
- Hash ONLY an explicit **positive env allowlist** (never `os.environ - blacklist`); fail closed on unknown build-override prefixes.
- Include exact **compiler, runtime, and OS/SDK version fingerprints** in stage cache keys (stops stale-cache false greens after minor SDK/CLT updates).
- Isolate user dotfiles (`GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, isolated `HOME`/`GNUPGHOME`/pkg configs), separate human interactive shell shims (`~/.zshrc`) from non-interactive agent execution profiles (direct `execve` / `--norc` + positive-allowlist `PATH`/env; never inherit interactive shims from `~/.zshenv`), pin `LC_ALL`/`TZ`, and enforce offline/network policy explicitly.

### M2. Coordinate-Invariant & Content-Addressed Purity
- *Deduce*: "What absolute path, timestamp, PID, host ID, or FS assumption is baked into any reused artifact?"
- Isolate non-relocatable caches (`.pcm`, `.pch`, `.d`, `DerivedData`, `.tsbuildinfo`) per checkout-path hash—silent cross-worktree reads are worse than crashes (false greens).
- Apply path remapping (`--remap-path-prefix`, `-fdebug-prefix-map`) for transferable/content-addressed binaries so cross-worktree byte-parity never breaks silently.
- Use short managed scratch roots (`< 104B` BSD/macOS `sun_path` socket limit); add Stage-0 case-parity checks on case-insensitive FSs; scrub VM/container base images (0 host-absolute share paths, stale `known_hosts`, `/tmp`, clock drift).

### M3. Epistemic Soundness & Witness Non-Vacuity (Anti-False-Green Mirror)
- *Deduce*: "If the product or an indirect build asset broke today, what harness/cache flaw would still exit `0`?"
- **Guard against under-invalidation**: When narrowing closures (e.g., excluding docs), **fail closed** on any uncategorized non-doc file; add mutation tests proving indirect build inputs (`build.rs`, `include_bytes!`, shaders, manifests, fixtures) invalidate affected stages.
- **Zero exit-code masking & non-zero execution**: Enforce `set -euo pipefail`, forbid `local x=$(cmd)` masking, check every child PID, and assert **`executed_test_count > 0`** (blocks mis-filtered 0-test green runs).
- **Explicit observable oracle**: Never accept smoke runs or bare `exit 0`; bind probes to real SUT PIDs; reject empty-collection loop assertions; pair with `proof-guided-implementation` for universal invariants.
- **Semantic transfer closure**: Reuse prior verdicts only when `(binary, dynamic assets, env, os/sdk)` all match.

### M4. Temporal-Causal Invariants & Resource Exclusivity Leases
- *Deduce*: "What breaks under parallel workspaces, VMs, OS background daemons, screen-lock, or mid-run `SIGKILL`?"
- Wait strictly on the **complete causal post-condition** (or make multi-field state transitions atomic)—never wall-clock sleeps or indirect `settled()` side effects.
- Isolate via private namespaces (unique pasteboards, port `0`, isolated scratch) OR enforce `flock`/PID+TTL exclusivity leases + **pre/post host quiescence telemetry** (`loadavg`, free RAM/disk, thermal/AC/screen-lock—critical on OSes without cgroup memory containment) and classify host-dirty runs separately from product bugs.
- Persist state via `write-temp -> fsync -> atomic rename`; bind every child tree to an isolated process group (`PGID`) with **parent-death fate-sharing** (`kqueue`/`PR_SET_PDEATHSIG`/liveness pipe), external `flock`+start-time lease recovery for wrapper loss (or cgroups/LaunchJobs when descendants may `setsid`), and **boot-epoch startup reconciliation** (`boot_id` ledger + durable wake outbox) so neither crashes nor supervisor restarts can leave a running orphan or silent idle waiter.

### M5. Monotonic Progress & Telemetry Conservation
- *Deduce*: "If a run dies at minute `T-1`, or a new metric is added tomorrow, how much finished compute is lost?"
- **Stage-0 preflight (`<= 10 s`, fail-closed)**: Hoist external preconditions for **ALL selected stages including the slowest tail stage** (signing cert `OU`, keychain unlock, VM checksums, entitlements, RAM/disk headroom).
- Order stages by `P(fail)/C` (heavy perf/soak/VM matrices last); emit **single-pass lossless structured telemetry** (timings, per-item peak RSS, counts, host snapshot) and derive acceptance verdicts via offline evaluators.
- Checkpoint per-item inside long multi-item stages; decouple consecutive heavy phases behind a `0 < affected_stages < total_stages` verification gate.

### M6. Single Executable Truth & Bounded Cybernetic Control
- *Deduce*: "What breaks when branches evolve in parallel, a hidden dialog hangs silently, or an agent loops past compaction?"
- Consolidate qualification modes into **one tested CLI driver**; stamp every checkpoint/receipt/ledger with explicit **`schema_version`**; externalize claim-dedup ledger + falsified paths on disk.
- **Orthogonal 3-level circuit-breakers + anti-budget-laundering**: Stack (1) per-family cap, (2) per-revision heavy-run cap across *all* causes, and (3) **task/workspace-level total heavy-run & wall-clock caps** (anti multi-revision ping-pong). **Resume the SAME budget across interrupts, renames, task splits, or handoffs** for the same unresolved issue; only explicit approved replanning extends it.
- **Headless non-interactive execution boundary (zero PTY coupling)**: Never run autonomous batch jobs on a PTY or rely on per-CLI prompt rules—closing stdin (`</dev/null`) alone cannot block `/dev/tty` opens. Launch batch jobs through one OS-level boundary that detaches the controlling terminal (`setsid()` + pipes + `/dev/null` stdin -> `/dev/tty` fails `ENXIO`), applies a clean non-interactive baseline (`CI=1`, `TERM=dumb`, `GIT_TERMINAL_PROMPT=0`, `PAGER=cat`, SSH `BatchMode=yes`), decouples bounded output forwarding from watchdog timers (so a paused reader never stalls timeouts or receipts), enforces atomic dual-clock timeouts (`idle` output progress + `wall` ceiling) that reap `-PGID` with live diagnostics (`ps`/tail) before settling fail-closed, and coalesces async wakes.

## Verification Proportionality Split

- **Static/structural (0 formal overhead)**: allowlists, SDK hashes, `--remap-path-prefix`, `set -euo pipefail`, `executed_test_count > 0`, `schema_version`, `0 < affected < total`, budget counters, idle timeouts.
- **Dynamic / mutation / formal proofs (3 targets only)**: (1) M3 cache under-invalidation mutation tests, (2) M4 async state-transition concurrency, (3) M4/M5 `SIGKILL` lease & checkpoint atomicity.
