# Axiomatic Design Practice & Anti-Patterns

On-demand lookup for `first-principles-axiomatic-design`.

## 1. Suh Corollaries Shorthand

- **Cor. 1 (Decouple)**: split dual-purpose modules/scripts (e.g., cold seed vs incremental delta).
- **Cor. 2 (Minimize `FR`s)**: move speculative/future scope to Non-Goals/Parking Lot.
- **Cor. 3 (Integrate physically without coupling `FR`s)**: single-pass multi-metric capture (latency + RSS + exit).
- **Cor. 6 (Widen tolerance)**: noise-immune `DP`s (port `0`, private pasteboards, `--remap-path-prefix`, complete causal predicates).
- **Cor. 7 (Sparsify & cut `I`)**: prune lower-triangular `x`s and skip formal proofs for statically guaranteed facts.

## 2. Anti-Pattern -> Structural Fix

| Smell | Violated Rule | Fix |
| --- | --- | --- |
| Symptom-patch induction | First Principles | Model `(T, E, τ, R)` + check mirror-image hazard (false greens). |
| Thresholds inside `FR`s | Axiom 1 | Move all caps/bounds/bans to `C`; keep `FR`s functional & invertible. |
| Axiom-1-only prose spec | Axiom 2 (`I -> 0`) | Sum types, closed allowlists, single CLI driver + `schema_version`. |
| Paperwork wrapper layers | Axiom 2 / Ockham | After `<= 3` retries log `Accepted Coupling` + guard tests + refactor trigger. |
| Directory-path ownership | Axiom 1 | Partition by action/authority `FR` + explicit `Non-Responsibility`. |
| Reversed triangular slices | Axiom 1 (Decoupled) | Build/deliver/verify strictly along lower-triangular topological order. |
| Repeated shape workarounds | Axiom 2 (Caller-first) | Scrap and re-sketch 2 caller-first boundary shapes instead of bolting shims. |
| Bare `FR1`/`DP2` jargon | Grounding | Bind 1-to-1: `User/Failure Scenario <-> FR/DP <-> Exact Code/Schema ID`. |
