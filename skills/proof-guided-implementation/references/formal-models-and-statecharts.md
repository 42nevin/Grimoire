# Tier-2 Formal Models, Statecharts, and Drift Maintenance

On-demand protocol for `proof-guided-implementation` when critical distributed consensus, concurrent state machines, crash-recovery journals, or `unsafe` memory protocols require machine-checked formal verification.

## 1. Tool Selection & 1-to-1 Code Mapping

| Problem Shape | Tooling Fit | Required 1-to-1 Mapping Artifact |
| --- | --- | --- |
| Asynchronous message reordering, leases, leader election, WAL/crash recovery | **TLA+ / TLC** (or **Alloy** for relational bounds) | Table binding each spec variable & action (`Next` disjunct) to exact `file:symbol` state fields & atomic transition points |
| Algebraic data invariants, functional transformations, security state lattices | **Lean 4** | Theorem signatures + correspondence table linking inductive definitions to production sum types & constructors |
| Bounded bit-precise `unsafe` Rust / C memory & arithmetic invariants | **Kani** / bounded model checking | Proof harnesses exercising real production functions under bounded symbolic inputs (`#[kani::proof]`) |

- **Abstraction discipline**: abstract away pure payload bytes while keeping **every real concurrency/failure seam** (process restart losing volatile RAM, duplicate/dropped/reordered messages, split-brain timers, partial disk writes before `fsync`). Hiding an atomic gap inside one coarse TLA+ action produces a false formal pass.

## 2. Non-Vacuity, Statechart Extraction & Shortest Counterexamples

1. **Three non-vacuity checks before trusting `0 errors`**:
   - *Action coverage*: every transition action in `Next` has `> 0` distinct enablements in the explored state graph (dead actions mean over-constrained guards).
   - *Reachability witness*: check a negated goal property (`~CanCompleteCleanly`) once to confirm TLC/Alloy emits a valid happy-path trace, then remove the witness check.
   - *Mutation red-proof*: temporarily weaken one guard or drop one fence in the model and confirm the checker emits a counterexample.
2. **Statechart & counterexample rendering**:
   - Export or summarize the quotient state graph into a **Mermaid `stateDiagram-v2`** (quoting labels with parentheses/colons) highlighting reachable states, recovery edges, and forbidden deadlocks/invariant breaches.
   - Minimize any counterexample to a **shortest trace** (`BFS` / TLC default breadth-first search), annotating each step with `(Step #, Actor, Action, Mutated State Delta, Production file:symbol)` and converting the schedule directly into a deterministic unit or simulator test (`xunit-test-patterns` / `verification-harness-design`).

## 3. Maintaining Formal Models Across Code Evolution

When production code in a formally modeled subsystem changes:
1. Diff the changed production symbols against the model's **1-to-1 correspondence table** (`state variables`, `atomic transitions`, `assumptions`).
2. Classify each divergence before editing the spec:
   - **Implementation regression**: code split an atomic step, reordered a durability barrier, or weakened a guard without an approved contract change → keep the formal invariant intact, capture the counterexample trace, and fix the production code.
   - **Approved contract evolution (model drift)**: an authorized feature/spec change added a state or transition → update the correspondence table and formal model, re-run all three non-vacuity checks, and regenerate any affected statechart documentation.
   - **Unverified solver environment**: if `tlc` / `lean` / `kani` is not installed locally, author or update the spec and correspondence table cleanly, mark machine checking **`unexecuted`**, and never claim the solver passed.
