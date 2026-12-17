---
name: index-librorum-prohibitorum
description: "Index Librorum Prohibitorum (/index): compose orthogonal multi-skill sets across Grimoire engineering, verification, security, workflow, and stack skills."
---

# Index Librorum Prohibitorum

Alias: `/index`. Load **every distinct triggered owner** (no one-skill cap). Resolve via active catalog or `meta_skill__search`/`show`/`load`; verify content, not just exit status. Never pin home/cache paths.

## 1. Admission & Portability

- **Relevance > availability**: structural declaration or call-shape mapping uses `execution-discipline` (`codegraph`, `ast-grep` outline for declarations and pattern queries for call/AST shapes, or `rg` before targeted span reads), not stack production-edit guidance or edit authority.
- **Stack (if resolved)**: `rust-craft` (Rust workspaces & libraries: ownership, App-vs-Library API/error design, Cargo/Clippy hygiene, snapshots, porting, unsafe/concurrency/zeroize/FFI soundness; `implementation-craft` still governs pure-core mock-I/O bans & owned cutovers), `cpp-craft` (ISO C++20/23 & C/C++ RAII/control-block lifetimes, TU/header/positive-guard build hygiene, compiler hardening, memory/integer/secret audit, Emscripten/Wasm/FFI ABI), `typescript-craft` (TypeScript, Node.js, Browser DOM & Wasm/Worker/OPFS interop, prototype-pollution/ReDoS/async/crypto safety, focus/IME-preserving DOM reconciliation), `python-craft` (Python 3.11+ `uv`/PEP-723/`ruff`/`ty`/`pytest` workflows, mutable-default/closure/identity traps, deserialization/subprocess/crypto safety), `apple-workflow` (Apple targets & Swift/ObjC interop, not just a Mac host), `boltffi` (BoltFFI use/adoption, not arbitrary Rust FFI), `loro` (Loro, not arbitrary CRDTs).
- **Missing skill & host bounds**: optional skill or host-specific capability unavailable → disclose once and continue under local rules (`execution-discipline` for discovery; route conditionally if unknown; never invent loads, install unapproved packages, or claim unrun leases/wakes/receipts/checks). Required-role skill missing → hold. Use host orchestration mechanics only when host contracts match; local equivalents must preserve authority and observable evidence (work count, oracle, failures) or block.
- **Scope is not authority**: answer pure routing/workflow help or prompt-framing turns without editing files or running mutating gates (`execution-discipline`); suggested checks/PRs still need authority. Skip heavy multi-agent orchestration (`tourney`, `workgraph-plan`, formal proofs) on trivial single-site edits. Isolate agent-instruction and harness maintenance in dedicated maintenance PRs, never feature diffs (`maintain-docs`, `maintenance-lanes`).

## 2. Routing Map (Combine Across Rows)

| Concern | Skill(s) | Boundary / Handoff |
| --- | --- | --- |
| Posture, prompt framing & AST discovery | `execution-discipline` | Pure help or prompt sharpening stops before edits |
| Orientation, provenance & teaching | `static-fact-pack` ("how" structure/placement, "why" git provenance archaeology, plain-language subsystem teaching) | Coupling → `first-principles-axiomatic-design` |
| Architecture, reframing & adoption | `first-principles-axiomatic-design` (`FR` vs `C`, `I -> 0`, 2-shape caller-first sketch); `evaluate-open-source` **only when explicitly invoked** (research only) | Disambiguate informal domain terms before searching or sketching |
| Specs, waves, parallel slices & ops | `spec-workflow` (PM Consult/Debate), `tourney` (top-level `marshal` blind Design-Only/Prototype competition), `delivery-authority` (envelopes & disjoint parallel slice fan-out), `workgraph-plan` → `workgraph-execute` (multi-segment DAGs & competing-prototype integration/productization), `pm-self-rotation` (capacity rotation & session catch-up/pickup), `outsourced-patch-gate` (external patches), `maintenance-lanes`, `workspace-assistance`, `gemini-visual-launch` | `tourney` compares independent architecture designs (disposable scratch prototypes are never merged); `workgraph-plan` governs competing implementation prototypes (`I -> P`) vs disjoint parallel slices |
| Prod code, codegen & FFI | `execution-discipline` + `implementation-craft` (+ stack) | Add `codegen-and-platform-hygiene` for generation, vendored snapshots, or multi-target ABI boundaries |
| Crash, hang, failed fix | `runtime-forensics-recovery` for in-turn live/binary diagnosis; `empirical-root-cause-spike` owns isolated hypothesis/trace probes and may use the former for telemetry | Don't duplicate investigations. Skip on greenfield or ordinary first assertion miss. Carry defect and gate limits across handoffs |
| Gates, unit tests & harnesses | `local-verification-run` (gate runs & append-only TSV trail); `xunit-test-patterns` (red→green behavior tests & seams); `verification-harness-design` (M1–M6 caches, sanitizers/fuzzing/mutation, DST/anomaly loops) | Runner/cache/host flakes → `verification-harness-design` |
| UI, desktop E2E & a11y | `accessible-ui-verification` (WCAG/rendered UI & visual parity); `gui-e2e-verification` (live UI exercise & repo-local `verify-<app>` authoring/maintenance); `multi-surface-ui-verification` (native modals, geometry settle, TUI, split UI protocols) | Carry M3/M4/M5 non-vacuity, causal waits & telemetry into E2E drivers |
| Proofs & formal statecharts (Tier 1 & 2) | `proof-guided-implementation` (Tier 1 code-grounded obligation proofs + counterexamples; Tier 2 TLA+/Alloy/Lean 4/Kani formal models, Mermaid statecharts, shortest counterexample traces & drift maintenance) | Counterexamples → `xunit-test-patterns`; exhausted repair budget → `first-principles-axiomatic-design` |
| Review, security, perf & coherence | `change-review` / `qa-verification-protocol` (run-proven diff critique, 5-rung outside-diff blast radius, comment/suppression hygiene); `defensive-code-assessment` (static security & CI workflow audit); `find-code-optimization-opportunities` (7-step perf mantra & 7-question benchmark audit); `codebase-coherence-audit` (drift, unfinished transitions & 5-rung structural mistake encoding) | Pair perf runs with M4/M5 host quiescence |
| Docs & instruction hygiene | `maintain-docs` **only when explicitly invoked** (WHY/HOW retention, Diátaxis, prose ablation & untrusted transcript reflection) | Reading docs is not a maintenance request |

## 3. Proportionality & Handoffs

1. **Orthogonal composition**: load every distinct triggered leaf; never invent umbrella routers or restate static compiler guarantees as dynamic obligations.
2. **3-tier verification**: **Tier 0** (compiler/types/exhaustiveness/linters = `0` proof—skip `proof-guided-implementation`) → **Tier 1** (`proof-guided-implementation` informal code-grounded proofs + counterexample hunting for dynamic invariants) → **Tier 2** (`proof-guided-implementation` machine-checked formal models & statecharts, strictly for critical concurrency, consensus, crash-recovery, or unsafe state machines).
3. **Handoffs**: design → impl → proof/tests/harness → review; carry **`FR`/`C` contracts, `REQUIRED` obligations & open counterexamples, falsification ledgers, observable oracles, touched files, verified evidence**.
