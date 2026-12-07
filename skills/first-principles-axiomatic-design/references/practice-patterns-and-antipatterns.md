# Axiomatic Design Practice Reference

## 1. Suh Corollaries — Software Shorthand

- **Cor. 1 (Decouple)**: Split one script/module serving conflicting `FR`s (e.g., cold baseline seed vs. incremental delta) behind a verification boundary.
- **Cor. 2 (Minimize `FR`s)**: Prune speculative `FR`s early; move future scope to Parking Lot / Non-Goals.
- **Cor. 3 (Integrate without coupling `FR`s)**: Physical integration that preserves `FR` independence lowers `I` (e.g., emit latency + peak RSS + exit status in one pass instead of two runs).
- **Cor. 6 (Maximize tolerance)**: Prefer `DP`s insensitive to host noise (private pasteboards, port `0`, `--remap-path-prefix`, complete causal waits).
- **Cor. 7 (Sparsify & cut `I`)**: Strip unnecessary lower-triangular `x`s and eliminate redundant formal proofs for statically proved invariants.

## 2. Field-Observed Anti-Patterns

| Smell | Violated Rule | Structural Fix |
| --- | --- | --- |
| **Symptom-patch induction** | First Principles | Model full `(T, E, τ, R)` state space; run deductive mirror-image check (e.g., false-green risk). |
| **Axiom-1-only spec** | Axiom 2 (`I -> 0`) | Replace parallel booleans/string flags/dual state with sum types, schemas, single CLI driver. |
| **Thresholds as `FR`s** | First Principles / Axiom 1 | Move all bounds/caps/prohibitions to Constraints (`C`); keep `FR`s functional and invertible. |
| **Fake decoupling** | Axiom 2 / Ockham | Stop inventing wrapper layers for a diagonal matrix; after `<= 3` retries log `Accepted Coupling` + guard tests + refactor trigger. |
| **Directory-based ownership** | Axiom 1 | Partition roles/modules by independent action/authority `FR` + explicit `Non-Responsibility`. |
| **Inverted triangular order** | Axiom 1 (Decoupled) | Order builds, slices, and test stages along lower-triangular deps & `P(fail)/C`. |
| **Synthetic formal-proof bloat** | Axiom 2 / Cor. 7 | Leave compiler/type/visibility facts static; reserve formal/mutation proofs for dynamic invariants. |
| **Single-axis retry cap** | Axiom 2 (Control) | Stack per-family + per-revision + task-level caps; pair with two-speed escalation. |
| **Codename-only discourse** | 1-to-1 Grounding | Bind every `FR`/`DP`/slice 1-to-1 to concrete scenario + exact code/schema symbol. |

## 3. Pre-Approval Audit Checklist

- [ ] State space explicit; thresholds/prohibitions isolated in `C` / Non-Goals; mirror-image failure checked.
- [ ] Single-level 1-to-1 `FR <-> DP`; 0 upper-diagonal `x`s (or explicit `Accepted Coupling` after `<= 3` retries, 0 fake decoupling); lower triangle sparsified (Cor. 7) and order-bound.
- [ ] Hidden ambient/runtime couplings audited; authority-based ownership + `Non-Responsibility` + `Side Effects` / `Failure Behavior` explicit.
- [ ] Illegal states unrepresentable in types/schemas; 0 dual-representation drift; `schema_version` on machine outputs; 5-question Ockham filter passed.
- [ ] Verification proportional: static -> types/build; non-trivial code logic -> `proof-guided-implementation`; high-stakes dynamic -> formal/mutation/crash proofs.
- [ ] Every `FR`/`DP`/slice paired 1-to-1 with concrete scenario and exact code/schema boundary.
