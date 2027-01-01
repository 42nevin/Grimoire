# Axiomatic Design Practice Appendix

Unique operational tactics complementing [first-principles-axiomatic-design](../SKILL.md) (see `SKILL.md` for Axiom 1/2, Occam's razor, `FR`/`C`/`DP` separation, Rule of 2, and cross-process idempotency/retry rules).

## 1. Unique Suh Corollary Tactics

- **Cor. 3 (Physical integration without `FR` coupling)**: share one physical pass when `FR`s remain independent—e.g. single-pass latency+RSS capture, or fixed-size object pools where uniform block size eliminates external fragmentation headroom.
- **Cor. 6 (Widen tolerance & isolate ambient state)**: bind ephemeral port `0`, isolate pasteboards/caches, strip build-path variance (`--remap-path-prefix`), use causal waits over fixed sleeps, and prefer explicit `AbsPath` witnesses + bounded pull batching.

## 2. Concrete Overload, Data-Layout & Boundary Recipes

- **Overload shedding & cold restarts**: prefer LIFO or CoDel queue shedding by criticality with client-side adaptive throttling (`reqs > K * accepts`), `1%` gradual cold-cache ramp with exit hysteresis, and proactive push or continuous constant-work failover instead of cold fallback paths.
- **Data layout & resilient boundaries**: replace parallel arrays with structs-of-elements; emit `(T, Vec<Error>)` partial outputs on malformed user artifacts rather than fail-first aborts; keep core domain types non-serializable (translate wire DTOs strictly at outer adapters) and isolate crash-prone plugins in separate worker processes.
- **Grounding trace format**: bind each design item as `Scenario <-> FR/DP <-> Code ID` (`<= 1` page), linking SSOT source files directly instead of copying tables.
