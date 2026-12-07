---
name: verification-harness-design
description: Design, audit, and harden build/test/qualification harnesses, checkpoint caches, native/VM test runners, and long-horizon autonomous verification loops from first principles. Use when architecting or reviewing CI/local verification pipelines, incremental caching, cross-worktree build isolation, multi-agent qualification workflows, or running deductive pre-mortem analyses to uncover unseen false-green, resource-contention, crash-recovery, or livelock failure modes before they happen.
---

# Verification Harness Design

Design and audit verification harnesses from **first principles** so entire classes of failure become structurally impossible—including failure modes that have **not yet occurred**.

Post-mortem fixes induced from past incidents usually eliminate only yesterday's false negatives and wasted runtime, while leaving silent false greens, cross-workspace resource contention, crash-recovery corruption, and control-loop livelocks untouched. Use this skill to reason deductively across the full verification state space before writing or revising harness code, specs, or autonomous qualification workflows.

Load the companion skills and references as needed:
- `first-principles-axiomatic-design`: General methodology for First-Principles problem reduction, MIT Axiomatic Design (Suh Axiom 1 Independence + Axiom 2 Information Axiom $I \to 0$), verification proportionality, and 1-to-1 scenario-to-model grounding. Read it when structuring requirements, type models, or `FR ↔ DP` matrices broadly; this skill specializes those principles to verification and build harnesses.
- `proof-guided-implementation`: Use when verifying non-trivial code invariants via informal correctness proofs and adversarial counterexample hunting (remember: passing tests confirm concrete cases, not general correctness).
- `xunit-test-patterns`: Use when flakiness, slowness, or vacuous passes originate inside individual test cases, fixtures, Test Doubles, or SUT testability (e.g., *Erratic Tests*, *Shared Fixtures*, *Conditional Test Logic / Neverfail Tests*, *Fragile Tests*, or *Humble Object* seams) rather than in the outer build, cache, host/VM, or orchestration harness.
- `references/deductive-failure-catalog.md`: Complete deductive failure-mode matrix across M1–M6 (covering polyglot builds, checkpoint caches, native GUI/OS hosts, VMs/containers, and autonomous agent loops) plus a pre-implementation audit rubric.

## Formal Harness Model

Model any verification or qualification run as a proof-producing state machine operating inside a concurrent, noisy, finite-resource host:

$$\text{Run}(T,\; E,\; \tau,\; R) \;\longrightarrow\; \text{Verdict} \in \{\text{Pass},\; \text{Fail},\; \text{Inconclusive}\}$$

- $T$: explicitly declared source tree and build inputs.
- $E$: ambient world (toolchains, OS/SDK versions, user-global config, hardware, clock, display/locale/IME, network, neighboring processes, VM state).
- $\tau$: temporal/concurrency trajectory (async interleavings, resource contention, thermal throttling, sleep/screen-lock, `SIGTERM`/`SIGKILL` crashes).
- $R$: representation and control layer (specs, driver scripts, caches, receipts, ledgers, cross-branch schemas, agent memory).

Applying `first-principles-axiomatic-design` to this state space yields **six mutually orthogonal harness failure axes (M1–M6)**—keeping each axis independent (Axiom 1) and shrinking the System Range of harness inputs, caches, and control loops into the Design Range so invalid runs are unrepresentable or fail closed in seconds (Axiom 2, $I \to 0$).

## The Six Orthogonal Meta-Principles (M1–M6)

Use each meta-principle's **Deductive Question** during design and review to systematically enumerate failure modes that have not yet appeared in practice.

### M1. Total Input Closure & Positive Enumeration
- **Law**: A stage or test is deterministic if and only if its input domain is defined by a **closed positive allowlist and explicit capability injection**—never by a denylist (`all host env minus N keys`) or silent ambient inheritance.
- **Deductive Question**: *"Besides obvious environment variables, what implicit ambient channels does the OS, user profile, or toolchain inherit silently—and what breaks when one shifts?"*
- **Required Invariants**:
  - Hash only an explicit allowlist of semantic environment variables for cache/checkpoint keys; fail closed on unknown build-override prefixes rather than silently hashing or ignoring them.
  - Include **exact toolchain, compiler, runtime, and OS/SDK version fingerprints** in stage cache keys so minor SDK/CLT updates cannot cause stale-cache false greens or cross-host drift.
  - Isolate user-global configuration (`GIT_CONFIG_GLOBAL=/dev/null`, isolated `HOME`/`XDG_*`/`GNUPGHOME`, clean package-manager configs) and explicitly pin locale, timezone, and offline/network policy for deterministic suites.

### M2. Coordinate-Invariant & Content-Addressed Purity
- **Law**: Any build artifact, cache entry, checkpoint, binary, or VM/container base image reused across checkouts, directories, runs, or hosts must be **invariant under coordinate transforms**: absolute checkout path, wall-clock timestamp, PID, hostname, and mount point.
- **Deductive Question**: *"For every cached, shared, or transferred artifact, what absolute paths, symlinks, timestamps, host IDs, or filesystem assumptions are baked inside it?"*
- **Required Invariants**:
  - Isolate non-relocatable caches (e.g., language module caches, precompiled headers, incremental compiler databases, IDE derived data, build-info files) per checkout path hash, or enforce relocatable path remapping (`--remap-path-prefix`, debug-prefix maps) for content-addressed/transferable binaries.
  - Never share mutable incremental state across concurrent worktrees unless every embedded path is proven coordinate-invariant; silent cross-worktree reads are worse than crashes because they yield false greens.
  - Guard against host filesystem limits: Unix domain socket path limits (e.g., 104-byte `sun_path` on BSD/macOS) via short managed scratch paths, and case-insensitive vs. case-sensitive filesystem mismatches.
  - Keep sealed VM/container base images free of host-absolute shared-folder paths, stale SSH host keys, transient `/tmp` state, and NVRAM/snapshot clock drift.

### M3. Epistemic Soundness & Witness Non-Vacuity
- **Law**: A green verdict is valid if and only if (a) the harness actually executed the intended target invariant with non-zero sensitivity to breakage, (b) no child failure signal was masked or truncated, and (c) every cache hit or evidence-transfer claim proves behavioral equivalence rather than superficial similarity.
- **Deductive Question**: *"If someone deliberately broke the product or a transitive build asset today, what defect in our harness, cache, or assertions would still return `EXIT 0`?"*
- **Required Invariants**:
  - **Defend against cache under-invalidation**: Whenever narrowing a dependency closure to prevent over-invalidation (e.g., excluding docs), fail closed on any uncategorized non-doc file rather than silently skipping it, and verify transitive build inputs (`build.rs`, `include_bytes!`, shaders, project manifests, fixtures) trigger invalidation.
  - **Eliminate silent exit-code masking**: Enforce strict shell error propagation (`set -euo pipefail`; never mask failures via `local x=$(cmd)` or unchecked background subshells) and assert **`executed_test_count > 0`** so mis-filtered or empty suites cannot exit `0` vacuously.
  - **Require explicit observable oracles & keep witnesses non-vacuous**: Every gate or test must declare an explicit observable pass/fail oracle (never accept smoke execution or mere `exit 0` as proof). Reject tautological assertions (e.g., asserting inside a loop over a potentially empty collection without asserting non-emptiness), verify telemetry/probes attach to the real target process rather than an outer wrapper, and never mistake passing tests for a general correctness proof (`proof-guided-implementation`).
  - **Bound evidence transfer**: Reuse a prior run's verdict across revisions/checkouts only when the entire semantic input closure (binary digest + dynamic assets + runtime/OS fingerprint) is proven identical.

### M4. Temporal-Causal Invariants & Resource Exclusivity Leases
- **Law**: Every cross-boundary synchronization must wait on the **complete causal post-condition** (or execute the transition atomically), never on wall-clock sleeps or indirect queue-drain side effects; every shared physical host resource must use either **full namespace isolation** or a **machine-enforced exclusivity lease + host quiescence gate** with crash-safe reentrant recovery.
- **Deductive Question**: *"What breaks when multiple workspaces, VMs, background OS daemons, screen locks, or a sudden `SIGKILL` hit this host simultaneously?"*
- **Required Invariants**:
  - **Complete causal predicates**: Wait until every component of the asserted state invariant holds (e.g., both committed output present AND transient pre-commit buffer cleared), or expose both in a single atomic state frame.
  - **Isolate or lease shared physical resources**: Use private namespaces where possible (unique pasteboards, ephemeral port `0`, per-run scratch dirs). Where exclusivity is irreducible (GUI focus, per-document input source, VM RAM budgets on OSes without cgroup memory containment, hardware accelerators), enforce kernel/PID+TTL leases (`flock` + liveness check) and pre-run headroom checks (free RAM, free disk space, load average, thermal/power state).
  - **Crash-safe persistence and orphan hygiene**: Persist checkpoints, receipts, and ledgers via write-temp → `fsync` → atomic `rename`. Bind child processes and ephemeral VMs to process groups/tags and run stale-lock / orphan-resource reclamation before startup.

### M5. Monotonic Progress & Work/Telemetry Conservation
- **Law**: Expensive compute must be (a) ordered by expected information gain per unit cost ($P(\text{fail}) / C$), (b) **information-lossless** in a single pass, and (c) **monotonically checkpointable** at fine enough granularity that an interrupt at minute $T-1$ discards at most $\Delta t \ll T$.
- **Deductive Question**: *"If a long run dies one minute before completion, or if a new acceptance metric is added tomorrow, how much finished compute gets thrown away?"*
- **Required Invariants**:
  - **Fail-closed Stage-0 preflight**: Validate all external preconditions—including those of the final, slowest stage (signing identity `OU`, locked toolchains, VM image checksums, virtualization entitlements, keychain unlock state, disk/RAM headroom)—in `< 10 s` before starting expensive stages.
  - **Cost-ordered staging**: Place fast deterministic checks (preflight, static/type checks, unit tests, packaging/signing) ahead of long performance, soak, or VM-matrix runs.
  - **Single-pass lossless telemetry**: Capture all required observables (timings, per-item peak RSS, exit codes, host quiescence snapshot) once into structured artifacts; derive pass/fail gates via millisecond offline evaluators instead of re-running suites per metric.
  - **Fine-grained resumability and phase decoupling**: Checkpoint inside long multi-item stages so daemon restarts or interrupts resume at the last completed item, and decouple consecutive heavy phases (e.g., baseline seed vs. incremental delta) behind an explicit checkpoint-verification boundary.

### M6. Single Executable Truth & Bounded Cybernetic Control
- **Law**: Maintain **one versioned executable contract** and **one external machine-readable state ledger** across specs, runners, branches, and autonomous agents; treat long-horizon verification orchestration as a **bounded feedback controller** with authority separation, liveness watchdogs, event backpressure, and multi-level budget circuit-breakers.
- **Deductive Question**: *"What happens when multiple branches evolve the harness in parallel, an external dialog hangs without error, or an autonomous agent loops across 100 turns and context compaction?"*
- **Required Invariants**:
  - **Single authoritative entry point & versioned schemas**: Consolidate multi-step qualification flows into a tested, version-controlled driver rather than ad-hoc per-run shell wrappers; stamp every checkpoint, receipt, and evidence ledger with an explicit `schema_version` so parallel branches cannot silently misparse each other's artifacts.
  - **Externalized proof ledger**: Persist claim satisfaction (`claim_id -> { input_digest, binary_digest, metrics, receipt_path, status }`) and rejected approaches on disk so context compaction never causes redundant re-execution or repeated dead ends.
  - **Orthogonal multi-level circuit breakers (anti-budget-laundering)**: Combine (1) per-failure-family retry cap, (2) per-revision heavy-run cap across *all* causes (preventing self-classified env-retry loops), and (3) **task/workspace-level total heavy-run and wall-clock caps** (preventing multi-revision ping-pong livelocks that evade per-revision limits). **Persist and resume the same budget across interruptions, task renames, task splits, or agent handoffs** for the same unresolved issue—never reset an exhausted budget by spawning a fresh related task without explicit approved replanning.
  - **Non-interactive liveness watchdogs**: Force non-interactive flags everywhere (`GIT_TERMINAL_PROMPT=0`, SSH `BatchMode=yes`, non-interactive tool flags) and attach per-stage silent-output idle timeouts that capture live diagnostics (process tree, recent logs, window/VM state) and fail closed instead of hanging indefinitely.
  - **Event backpressure**: Coalesce/deduplicate repeated async monitor notifications so stale wake storms cannot crowd out active working context.

## Enforcement Boundary: Static Guards vs. Dynamic/Formal Verification

Do **not** spend formal verification effort on properties already guaranteed statically by types, schemas, compiler flags, or build-time validators. Split enforcement cleanly:

- **Enforce statically / structurally (zero formal-proof overhead)**:
  - Positive env allowlists, toolchain/SDK version fingerprints, `--remap-path-prefix`, isolated `HOME`/`TMPDIR`, non-interactive flags.
  - `set -euo pipefail`, `executed_test_count > 0`, `schema_version` validation, pre-launch `0 < affected_stages < total_stages` slice-invalidation checks, multi-level budget counters, idle timeouts.
- **Reserve property-based, adversarial/mutation, or formal verification for non-trivial dynamic invariants**:
  - **Cache under-invalidation soundness (M3)**: Mutation/adversarial tests tampering with indirect build dependencies (build scripts, embedded assets, shaders, project manifests, fixtures) to prove no build-affecting edit produces a false cache hit.
  - **Async state-transition & concurrency invariants (M4)**: Cross-thread/cross-process state-machine transitions (e.g., atomic commit/clear semantics, lock ordering) under high host load or interleaved scheduling.
  - **Crash-recovery & lease atomicity protocols (M4/M5)**: Fault-injection or state-machine verification proving that `SIGKILL` at any boundary leaves no orphaned deadlocks, half-written checkpoints, or leaked exclusive resources.

## Design & Audit Workflow

1. **Map the state space**: Inventory every declared input ($T$), implicit host/OS/toolchain channel ($E$), concurrent/crash boundary ($\tau$), and contract/ledger representation ($R$).
2. **Run the M1–M6 deductive sweep**: Ask all six Deductive Questions against the current or proposed harness, consulting `references/deductive-failure-catalog.md` to uncover unseen failure modes—explicitly checking both **false negatives/waste** and **false positives/false greens**.
3. **Assign orthogonal DPs (`I -> 0`)**: For each discovered failure class, choose the cheapest structural invariant that makes the failure unrepresentable or fails closed in Stage-0 (`< 10 s`). Do not patch single symptoms when a structural boundary eliminates the whole class.
4. **Verify the non-trivial boundary**: Add unit/build-time guards for static invariants, and targeted mutation, concurrency, or crash-injection tests for the few dynamic invariants that cannot be proved statically.
