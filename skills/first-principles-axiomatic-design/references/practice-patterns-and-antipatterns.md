# Practice Patterns, Corollaries & Anti-Patterns

Concrete software-engineering translations of First Principles + MIT Axiomatic Design (Suh Axiom 1 & Axiom 2) distilled from real systems, specifications, verification pipelines, and multi-agent architectures.

## 1. Before / After Engineering Playbook

### Pattern A — Type-Driven `I -> 0` (Shrinking System Range into Design Range)
- **Before (High $I$, coupled runtime checks)**: A workflow state object carries `{ started: bool, completed: bool, error: Option<String>, output: Option<Artifact> }`. Sixteen boolean/null combinations exist in the System Range while only four are legal in the Design Range; every caller adds defensive `if` branches and logs unexpected states.
- **After ($I \to 0$, unrepresentable illegal states)**: Replace with an algebraic sum type `enum StageState { Pending, Running { lease_id }, Failed { error }, Succeeded { artifact } }`. Illegal combinations cannot compile; downstream exhaustiveness checking replaces runtime assertions with zero formal-verification overhead.

### Pattern B — Eliminating Dual-Representation Drift
- **Before (High $I$, drift surface)**: A prose runbook specifies how to resolve signing identities, set scratch paths, and run qualification phases, while operators or agents hand-write ad-hoc shell wrappers per run. Every hand-written script re-introduces subtle parsing/environment bugs.
- **After ($I \to 0$, Single Executable Truth)**: Collapse all modes into one version-controlled, unit-tested CLI driver with typed subcommands and explicit `schema_version` on all outputs. The runbook links to the driver rather than duplicating its logic.

### Pattern C — Separating Constraints (`C`) from Functional Requirements (`FR`)
- **Before (Polluted Axiom 1 matrix)**: Listing `FR1: Compile product`, `FR2: Run tests`, `FR3: Stay under 4 GB peak RSS`, `FR4: Finish preflight in under 10 s`. `FR3` and `FR4` couple to every `DP`, making the matrix non-square and un-invertible.
- **After (Clean `FR ↔ DP` + `C`)**: Keep `FR`s strictly as independent functional capabilities (`FR1: Validate preconditions`, `FR2: Verify functional correctness`, `FR3: Measure resource footprint`) mapped 1-to-1 to orthogonal `DP`s; declare `C1: Preflight <= 10 s`, `C2: Peak RSS <= 4 GB`, `C3: Read-only on source tree` as global Constraints bounding acceptable `DP` designs.

### Pattern D — Sparsifying Lower-Triangular Couplings (Suh Corollary 7)
- **Before (Dense lower-triangular invalidation)**: A cache dependency closure uses a catch-all negation rule (`not in local_dirs`), pulling documentation files into every compiled/runtime stage. Editing one Markdown line invalidates the entire build and benchmark suite.
- **After (Sparse matrix + fail-closed soundness)**: Isolate documentation exclusively to the documentation/tooling stage (`0` coupling to compiled stages), while failing closed on any *uncategorized non-doc file* and verifying indirect build inputs via adversarial mutation tests (preventing the mirror-image *under-invalidation* false green).

### Pattern E — Authority-Based vs. Path-Based Ownership (Modules & Multi-Agent Roles)
- **Before (Path-coupled roles)**: Splitting read-only research and verification sign-off by directory ("Role A cannot access `artifacts/` because Role B writes receipts there"). Role A is blinded from historical audits/logs it legitimately needs to read.
- **After (Authority-orthogonal FRs)**: Partition strictly by independent action authority:
  - *Mapping / Analysis FR*: 100% read-only on source and existing archives; zero gate execution, zero causal guessing.
  - *Gate Execution / Sign-Off FR*: deterministic execution of declared checks and receipt sealing; 100% read-only on source.
  - *Root-Cause Investigation FR*: isolated-worktree experiments, profiling, bisect, and minimal repro shrinking; zero edits to primary checkout.
  - *Mutation FR*: sole owner of source/test/doc edits.
  - *Adversarial Review FR*: blocks solely on concrete severity-1 defects; never spawns work backlogs; locks re-review rounds to prior defect closures and delta regressions.

### Pattern F — Triangular Execution Order & Two-Speed Control Loops
- **Before (Inverted order + unbounded retry)**: Running 30-minute benchmarks before 2-second type/signing/preflight checks, and retrying successive "different-looking environment errors" indefinitely under a single per-error-family counter.
- **After (Triangular cost-order + orthogonal circuit-breakers)**: Align runtime order to the lower-triangular dependency chain and $P(\text{fail})/C$ (Stage-0 preflight `< 10 s` → fast checks → slow perf/VM runs last). Pair two-speed escalation (fast direct fix on attempts 1–2; mandatory switch to isolated root-cause investigation on attempt 3) with orthogonal caps (per-family, per-revision, and task-level total budget).

---

## 2. Suh's Corollaries Translated for Software Engineering

Only apply the corollaries that carry real engineering leverage in software:

- **Corollary 1 (Decoupling of Coupled Designs)**: When one module, script, or API serves two conflicting `FR`s (e.g., coupling baseline checkpoint seeding and incremental delta execution into one uninterruptible script), physically separate them behind an explicit verification boundary.
- **Corollary 2 (Minimization of FRs)**: Keep the `FR` set as small as possible. Every extra `FR` demands an independent `DP` and widens the verification surface; prune speculative features and non-goals early.
- **Corollary 3 (Integration of Physical Parts without Coupling FRs)**: Combining mechanisms into one artifact (e.g., emitting latency, peak RSS, and exit status from a single test pass instead of running the binary twice) is *desirable* when it satisfies Axiom 1 and reduces operational cost/information—do not confuse physical separation with functional independence.
- **Corollary 6 (Largest Allowable Tolerance / Operational Robustness)**: Prefer `DP`s that tolerate wider ambient host variation (e.g., private pasteboards, ephemeral ports, coordinate-invariant `--remap-path-prefix` builds, complete causal wait predicates instead of fragile timing margins) so $p_i \to 1$ even under high host load.
- **Corollary 7 (Uncoupled Design with Less Information)**: Actively eliminate off-diagonal `x` entries even in the lower triangle, and remove redundant proof layers for invariants already enforced statically.

---

## 3. Field-Observed Anti-Pattern Diagnostic Table

| Smell / Anti-Pattern | Violated Principle | Why It Fails in Practice | Structural Fix |
| --- | --- | --- | --- |
| **Symptom-patch induction** | First Principles | Fixes yesterday's false red while leaving unseen mirror-image false greens, hangs, or contention intact | Model full state space $(T, E, \tau, R)$; run deductive inversion check |
| **Axiom-1-only spec** | Axiom 2 ($I \to 0$) | Clean `FR ↔ DP` table on paper, but stringly-typed APIs, parallel booleans, and dual state drift in code | Shrink static types/schemas into Design Range; delete duplicate mutable state |
| **Thresholds as FRs** | First Principles / Axiom 1 | Quantitative limits couple to every `DP` and destroy matrix invertibility | Move all bounds/limits/prohibitions to Constraints (`C`) |
| **Directory-based ownership** | Axiom 1 | Blocks legitimate cross-boundary reads and creates unnecessary handoffs | Partition modules/roles by independent action/authority `FR` |
| **Inverted triangular execution** | Axiom 1 (Decoupled order) | Late discovery of trivial upstream errors wastes hours of compute/rework | Enforce lower-triangular order in builds, delivery slices, and test stages |
| **Synthetic formal-proof bloat** | Axiom 2 / Corollary 7 | Proves compiler-checked exhaustiveness/visibility with expensive formal harnesses | Push static facts to types/compiler/build validators; keep formal proofs for dynamic/concurrency/soundness invariants |
| **Single-axis retry cap** | Axiom 2 (Control bounds) | Different env failures bypass per-family caps; multi-revision ping-pong bypasses per-revision caps | Stack orthogonal caps: per-family + per-revision + task-level total budget |
| **Fake decoupling (paperwork splits)** | Axiom 2 / Ockham's razor | Splitting modules into trivial wrappers solely to make a matrix diagonal adds indirection and failure modes without real independence | Retry real decoupling up to 3 times; if coupling is irreducible, record an explicit `Accepted Coupling` with risks, guard tests, and refactor trigger |
| **Codename-only discourse** | Grounded Communication | Reviewers rubber-stamp abstract `FR`/`DP`/slice IDs while missing concrete failure scenarios | Require 1-to-1 Concrete Scenario ↔ `FR`/`DP` ↔ Code/Schema mapping |

---

## 4. Pre-Approval Architecture & Spec Audit Checklist

Run this rubric before approving any architecture spec, refactor plan, or workflow design:

- [ ] **First-Principles Reduction**: Is the system's irreducible state space explicit? Are quantitative thresholds and prohibitions separated into Constraints (`C`) and Non-Goals rather than disguised as `FR`s?
- [ ] **Deductive Mirror Check**: Did we check the opposite failure direction (e.g., false greens when fixing false reds, livelocks when bounding single-revision retries, crash orphans when adding locks)?
- [ ] **Axiom 1 Matrix Hygiene & Honest Coupling**: Is every `FR ↔ DP` mapping 1-to-1 at a single abstraction level, with zero upper-diagonal `x`s (or, if genuinely irreducible after ≤ 3 retries, an explicit `Accepted Coupling` record with guard tests and zero fake-decoupling wrappers), sparsified lower-triangular `x`s (Corollary 7), and execution/slice order matching the lower triangle?
- [ ] **Ambient, Authority & Contract Cleanliness**: Are implicit host/environment/runtime couplings audited, are module/agent boundaries split by action/authority with explicit `Non-Responsibility`, and do public interfaces declare `Side Effects` and `Failure Behavior`?
- [ ] **Axiom 2 (`I -> 0`) Type, State & Bloat Closure**: Are illegal states unrepresentable via static types/schemas? Has every dual-representation state (derived copies, prose-vs-script duplication, chat-memory-only ledgers) been collapsed to one versioned Single Source of Truth? Did all spec prose pass the 5-question Ockham's razor filter (future ideas moved to Non-Goals/Parking Lot)?
- [ ] **Verification Proportionality**: Are static invariants left to types/compiler/build validators, non-trivial logic/state invariants routed to `proof-guided-implementation`, and formal/mutation/stress proofs targeted strictly at high-stakes dynamic, concurrency, crash-atomicity, or cache-soundness invariants?
- [ ] **Scenario ↔ Model 1-to-1 Grounding**: Does every `FR`, `DP`, and delivery slice pair 1-to-1 with a concrete real-world scenario and exact code/schema symbols?
