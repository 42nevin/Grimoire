# Deductive Failure-Mode Catalog & Audit Rubric

Use this reference alongside `SKILL.md` to systematically deduce unseen failure modes when designing, reviewing, or hardening build harnesses, incremental checkpoint systems, native/VM test runners, and autonomous verification workflows.

## Deductive Failure-Mode Matrix (M1–M6)

### M1 — Total Input Closure & Positive Enumeration

| Failure Class | Concrete Trigger Mechanism | Impact | Fail-Closed Structural Fix | Enforcement |
| --- | --- | --- | --- | --- |
| **Toolchain / SDK silent drift** | OS updates Xcode CLT, system SDK, compiler minor version, or runtime while cache keys hash only repo source files | False green (stale cache masks breakage) or unexplained cross-host failure | Include exact compiler, runtime, and OS/SDK version fingerprints in stage input digests | Static / build-time |
| **User-global config leakage** | Host `~/.gitconfig` (`commit.gpgsign=true`, `core.autocrlf`, custom hooks), `~/.cargo/config.toml`, or `~/.npmrc` inherited by test subprocesses | Sudden hang on signing prompt or linker/registry mismatch across machines | Set `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, isolated `HOME`/`XDG_CONFIG_HOME`, explicit package configs | Static / structural |
| **Denylist cache busting** | Hashing `os.environ` minus a short blacklist includes transient vars (`TMPDIR`, terminal session IDs, CI metadata) | Silent 100% cache miss across invocations or inconsistent digest between drivers | Hash only an explicit allowlist of semantic env vars; fail closed on unknown build-override prefixes | Static schema |
| **Desktop display / locale leakage** | Host locale (`,` vs `.`), timezone, Dark/Light appearance, Retina scale factor, or installed font set leaks into rendering/formatting tests | Flaky formatting/layout regressions on different user profiles or guests | Explicitly pin `LC_ALL`/`TZ`, deterministic render scale/theme, and bundled test fonts | Static / structural |
| **Hidden network / proxy reliance** | Build or test quietly fetches packages, fonts, or schemas via host proxy | Passes on connected dev machine; hangs or fails offline or in restricted VMs | Disable network in offline lanes, pre-validate vendored lockfiles/assets in Stage-0 | Static / Stage-0 |

### M2 — Coordinate-Invariant & Content-Addressed Purity

| Failure Class | Concrete Trigger Mechanism | Impact | Fail-Closed Structural Fix | Enforcement |
| --- | --- | --- | --- | --- |
| **Non-relocatable module / incremental caches** | Sharing language module caches (`.pcm`), precompiled headers (`.pch`), `.d` depfiles, `DerivedData`, or `.tsbuildinfo` across worktrees | Compiler crashes (SIGSEGV on mismatched paths) OR silent cross-worktree reads (false green) | Isolate non-relocatable caches per checkout path hash; never share mutable incremental DBs across worktrees | Static / build-time |
| **Baked absolute paths breaking binary parity** | Macros/debuginfo (`file!()`, manifest dir env macros, DWARF paths) embed worktree paths into release binaries | Cross-worktree byte-identical binary verification/transfer always fails | Apply path remapping (`--remap-path-prefix`, `-fdebug-prefix-map`) and deterministic archive/linker flags | Static / build-time |
| **Unix socket path length overflow** | Deep worktree or temp paths exceed 104-byte `sun_path` limit (macOS/BSD) or 108-byte limit (Linux) | Cryptic `ENAMETOOLONG`/`EINVAL` failures in IPC/socket tests | Manage a short, deterministic per-worktree scratch root for sockets and `TMPDIR` | Static / Stage-0 |
| **Case-sensitivity mismatch** | Case-insensitive default filesystem (macOS APFS / Windows NTFS) hides wrong-case imports or filename collisions | Passes locally, breaks on Linux CI or case-sensitive volumes | Add a fast Stage-0/CI static check verifying exact path-case parity and zero case-colliding filenames | Static validator |
| **VM / container base-image coordinate coupling** | Base VM image retains host-absolute shared-folder paths, stale SSH `known_hosts`, `/tmp` state, MAC/NVRAM state, or snapshot clock drift | Cloned guests behave inconsistently across worktrees or hosts | Scrub transient guest state before sealing, inject mounts dynamically at launch, verify clean-base digest | Stage-0 + clean-base protocol |

### M3 — Epistemic Soundness & Witness Non-Vacuity

| Failure Class | Concrete Trigger Mechanism | Impact | Fail-Closed Structural Fix | Enforcement |
| --- | --- | --- | --- | --- |
| **Cache under-invalidation (false green)** | Narrowing stage file closures misses indirect inputs (`build.rs`, `include_bytes!`, shaders, project manifests, external fixtures) | Real code/asset breakage returns instant green cache hit | Fail closed on uncategorized non-doc files; add mutation/adversarial tests proving indirect edits invalidate target stages | **Adversarial / property test** |
| **Silent shell exit-code masking** | Unchecked pipe (`cmd \| tee`), `local x=$(failing_cmd)`, or unwaited background child masks non-zero exit | Broken stage reports `EXIT 0` | Enforce `set -euo pipefail`, forbid `local x=$(...)` assignment-masking, check every child PID explicitly | Static linter / shellcheck |
| **Zero-test vacuous pass** | Typo in `--filter` / test selector runs 0 tests while runner exits `0` | Entire suite silently skipped as green | Require `executed_test_count > 0` (or explicit expected count/manifest match) in runner receipt validation | Static / runner assertion |
| **Oracle-less / smoke-only check** | Gate or test merely invokes code and checks `exit 0` without asserting an explicit observable oracle tied to the target invariant | Semantic corruption passes as green ("didn't crash") | Require every check/test to declare its exact observable pass/fail oracle before implementation; treat passing tests as case evidence, not universal proof | Static / review gate |
| **Tautological / vacuous witness** | Refactor stops emitting events/states; test asserts inside `for item in items` on an empty list or measures wrapper PID instead of SUT | Broken invariant passes indefinitely | Assert non-empty target observations, verify PID/metric binding, periodically run negative-control mutations | **Mutation / negative controls** |
| **Invalid evidence reuse** | Reusing a prior receipt based only on binary hash when external assets, GPU drivers, OS version, or runtime config changed | Legitimate-looking false green via over-broad transfer | Bind transfer eligibility to the full semantic closure `(binary_digest, asset_tree_digest, env_digest, os_sdk_digest)` | Static schema / ledger check |

### M4 — Temporal-Causal Invariants & Resource Exclusivity Leases

| Failure Class | Concrete Trigger Mechanism | Impact | Fail-Closed Structural Fix | Enforcement |
| --- | --- | --- | --- | --- |
| **Incomplete async synchronization** | Test sleeps fixed duration or waits on queue drain (`settled()`) instead of full state post-condition | Passes on idle host, flakes under high CPU/I/O load | Make multi-field transitions atomic where feasible; wait strictly on the complete asserted state predicate | **Concurrency / stress verification** |
| **Multi-workspace RAM / swap thrashing** | Concurrent builds, perf suites, and VMs run simultaneously on hosts without cgroup memory containment (e.g., macOS/Windows) | Kernel OOM `SIGKILL (137)`, swap storms, false p99 latency regressions | Enforce host headroom preflight (free RAM, free disk, loadavg) and exclusive leases for perf/VM lanes | Stage-0 + runtime lease |
| **Disk exhaustion mid-run** | Accumulated build targets, derived data, results bundles, and VM clones fill disk deep into a long run | Late `ENOSPC` failure or corrupted partial state files | Enforce minimum free-disk gate in Stage-0 plus automatic retention/GC of disposable scratch artifacts | Stage-0 + cleanup policy |
| **Shared desktop / port / IPC collisions** | Parallel suites fight over global clipboard, foreground window focus, per-document input source, or hardcoded `localhost` ports | Unreproducible cross-suite flakiness | Use private pasteboards, ephemeral port `0`, isolated IPC namespaces; require exclusive host lease for irreducible GUI tests | Static / runtime lease |
| **Screen lock, App Nap, or thermal throttling** | Unattended overnight runs trigger display sleep, power saving, thermal throttling, or OS indexing spikes | GUI focus loss, stalled frame callbacks, skewed latency gates | Record pre/post host telemetry (`loadavg`, RAM, disk, thermal, AC power, session lock); inhibit sleep where permitted; classify host-dirty runs separately from product failures | Runtime telemetry + classification |
| **Crash / `SIGTERM` orphan & half-write corruption** | Daemon restart or `SIGKILL` mid-run leaves stale lockfile, zombie subprocess/VM, or truncated JSON checkpoint | All subsequent runs deadlock or crash parsing corrupted state | Use `flock` or PID+TTL leases, process-group/tag cleanup on start, and write-temp → `fsync` → atomic `rename` for all state files | **Crash-injection / protocol test** |

### M5 — Monotonic Progress & Work/Telemetry Conservation

| Failure Class | Concrete Trigger Mechanism | Impact | Fail-Closed Structural Fix | Enforcement |
| --- | --- | --- | --- | --- |
| **Cost-inverted stage ordering** | Slow release perf traces or VM matrices execute before fast type/lint/signing/preflight checks | Trivial errors burn tens of minutes before surfacing | Order stages by $P(\text{fail}) / C$; put Stage-0 preflight first and heavy perf/soak/VM matrices last | Static pipeline topology |
| **Tail-stage precondition blindspot** | Final slow stage requires external resource (keychain unlock, signing `OU`, VM image checksum, entitlement) unchecked until the end of the pipeline | Full pipeline runs only to fail on a 1-second setup mismatch | Hoist ALL selected stages' external preconditions into `< 10 s` fail-closed Stage-0 preflight | Stage-0 preflight |
| **Metric-multiplication re-runs** | Running a heavy suite once for pass/fail, again for peak RSS, again for latency/coverage | Multiplies compute cost linearly per acceptance metric | Emit complete structured telemetry in one lossless pass; evaluate multiple acceptance predicates offline | Driver architecture |
| **Intra-stage crash rollback** | Interrupt near the end of a long multi-item stage (e.g., item $k$ of $N$) discards all $k-1$ completed items | Repeated full restarts on flaky power/daemons | Persist per-item atomic checkpoints inside long multi-item stages so `--resume` continues from item $k$ | Driver architecture |
| **Coupled heavy phases** | Chaining two `> 15 min` phases (e.g., cold seed + incremental delta) in one uninterruptible script | Misconfigured second phase invalidates or obscures valid first-phase checkpoints | Decouple heavy phases behind an explicit checkpoint-verification and `0 < affected < total` invalidation gate | Driver + Stage-0 |

### M6 — Single Executable Truth & Bounded Cybernetic Control

| Failure Class | Concrete Trigger Mechanism | Impact | Fail-Closed Structural Fix | Enforcement |
| --- | --- | --- | --- | --- |
| **Ad-hoc wrapper drift** | Operators or agents hand-write one-off shell wrappers re-implementing env parsing, signing discovery, and timing | Recurring subtle bugs (wrong team ID, random `TMPDIR`, wrong flags) | Provide one version-controlled, unit-tested CLI driver covering all qualification modes | Static + unit tests |
| **Cross-branch schema drift** | Parallel feature branches modify receipts/ledgers/checkpoints without versioning | Merge conflicts and silent misparsing of historical receipts | Stamp every machine artifact with explicit `schema_version` and strict parser validation | Static schema |
| **Multi-revision livelock & budget laundering** | Per-SHA retry cap is bypassed via edit/verify ping-pong creating new SHAs, OR an exhausted budget is silently reset by renaming, splitting, or handing off the same unresolved issue into a fresh task | Burns hours of compute while staying "under" local counters | Enforce orthogonal caps (per-family + per-SHA + task-level total cap) and **persist/resume the same budget across renames, splits, interruptions, and handoffs**; only approved replanning may extend it | Agent policy / orchestrator |
| **Silent interactive / modal hang** | Process waits indefinitely on Keychain prompt, SSH host confirmation, git credential prompt, or unexpected GUI/VM modal dialog | Zero error output; stalls for hours until external timeout kills everything | Force non-interactive flags everywhere + attach per-stage silent-output idle watchdogs capturing live diagnostics before aborting | Runtime watchdog |
| **Compaction amnesia & wake storms** | Long sessions lose rejected paths/completed claims across compaction, or repeated monitor wakes flood context | Re-running already-verified claims or revisiting falsified dead ends | Externalize a machine-readable evidence ledger and run manifest on disk; coalesce/deduplicate async monitor notifications | Ledger + orchestrator backpressure |

---

## Pre-Implementation & Pre-Qualification Audit Rubric

Run this checklist before approving a new verification harness spec or launching an expensive qualification campaign:

- [ ] **M1 (Input Closure)**: Are stage cache keys computed from a positive env allowlist + toolchain/SDK version fingerprints + isolated global configs (zero denylist ambiguity)?
- [ ] **M2 (Coordinate Purity)**: Can every cached artifact, transferable binary, and VM base image be relocated to a different worktree path or host without crashes, parity drift, or cross-worktree reads?
- [ ] **M3 (Epistemic Soundness)**: Is under-invalidation guarded by fail-closed defaults + indirect-dependency mutation tests? Are `set -euo pipefail`, non-zero test counts, and non-vacuous assertions enforced?
- [ ] **M4 (Concurrency & Crash Recovery)**: Do async waits check the complete causal post-condition? Are shared host resources either isolated or protected by `flock`/PID+TTL leases + headroom telemetry, with atomic `temp -> fsync -> rename` persistence?
- [ ] **M5 (Monotonic Conservation)**: Does `< 10 s` Stage-0 preflight cover every stage including the slowest tail stage? Are slow perf/VM stages ordered last, lossless in telemetry, and resumable at fine granularity?
- [ ] **M6 (Contract & Control Bounds)**: Is there a single tested CLI driver, `schema_version` on all receipts/ledgers, externalized claim deduplication, non-interactive flags + silent-hang watchdogs, and both per-SHA and task-level total budget circuit-breakers?
- [ ] **Verification Proportionality**: Are static properties handled structurally (zero formal-proof bloat), while mutation/concurrency/crash-injection proofs target only the non-trivial dynamic invariants?
