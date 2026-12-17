---
name: index-librorum-prohibitorum
description: "Index Librorum Prohibitorum (/index): compose orthogonal multi-skill sets across Grimoire engineering, verification, security, workflow, and stack skills."
---

# Index Librorum Prohibitorum

Alias: `/index`. Load **every distinct triggered owner** (no 1-skill cap) via active catalog or `meta_skill__search`/`show`/`load`; verify content, never pin home/cache paths.

## 1. Admission & Portability

- **Relevance > availability**: declaration/call-shape discovery uses `execution-discipline` (`codegraph`, `ast-grep` outline/pattern queries, or `rg` before span reads)—not stack edit skills or edit authority.
- **Stack (when resolved)**: `rust-craft` (Rust workspaces/libraries: App-vs-Lib API/errors, ownership, Clippy, snapshots, porting, `unsafe`/Tokio-async/zeroize/FFI; `implementation-craft` still owns pure-core mock-I/O bans & owned cutovers), `cpp-craft` (C++20/23 RAII/control blocks, TU/header/positive guards, hardening, memory/int/secret safety, Emscripten/FFI ABI), `typescript-craft` (TS/Node/DOM/Wasm/Worker/OPFS, prototype-pollution/ReDoS/async/crypto, focus/IME DOM updates, browser layout/compositor rendering pipeline), `python-craft` (Python 3.11+ `uv`/PEP-723/`ruff`/`ty`/`pytest`, mutable-default/closure/identity/security traps), `swift-craft` (cross-platform Swift 6 concurrency/actor reentrancy, value/ARC/UTF-16 safety, C/ObjC/Rust FFI lifetimes, SwiftPM, Swift Testing/XCTest), `apple-workflow` (Apple OS/SDK targets—AppKit/UIKit/windowing/App Intents, Xcode/Simulator, signing/notarization, Instruments/memgraph/ETTrace & Xcode build-speed tuning; not merely a Mac host), `sqlite-storage-craft` (SQLite/embedded WAL/connection pragmas, `BEGIN IMMEDIATE`, 12-step migrations, `STRICT`/FTS5/query plans, CRDT projection seams, hostile DB hardening), `boltffi` (BoltFFI only, not generic Rust FFI), `loro` (Loro CRDTs only).
- **Missing skills & host bounds**: optional skill or host feature unavailable → disclose once and continue under local rules (`execution-discipline` for discovery; route conditionally if unknown; never fake loads, install unapproved packages, or claim unrun leases/wakes/receipts/checks). Required-role skill missing → hold. Local equivalents must preserve authority and observable evidence (work count, oracle, failures) or block.
- **Scope != authority**: answer pure routing/help or prompt-sharpening turns without editing files or running mutating gates (`execution-discipline`). Skip heavy orchestration (`tourney`, `workgraph-plan`, formal proofs) on trivial single-site edits. Isolate agent-instruction/harness hygiene in dedicated maintenance PRs (`maintain-docs`, `maintenance-lanes`), never feature diffs.

## 2. Routing Map (Combine Orthogonally)

| Concern | Skill(s) | Boundary / Handoff |
| --- | --- | --- |
| Posture, prompt framing & AST discovery | `execution-discipline` | Pure help / prompt sharpening stops before edits |
| Orientation, provenance & teaching | `static-fact-pack` ("how" structure/placement, "why" git provenance, plain-language subsystem teaching) | Coupling → `first-principles-axiomatic-design` |
| Architecture, reframing & adoption | `first-principles-axiomatic-design` (`FR` vs `C`, `I -> 0`, 2-shape caller-first sketch, retry/idempotency/anti-fallback laws); `evaluate-open-source` **explicit invocation only** (research only) | Disambiguate domain terms before searching/sketching |
| Specs, waves, parallel slices & ops | `spec-workflow` (PM Debate & post-Sherlock Spec delta), `tourney` (top-level `marshal` blind Design/Prototype competition), `delivery-authority` (hard stops, diff minimalism & disjoint parallel slice fan-out), `workgraph-plan` → `workgraph-execute` (DAGs & competing-prototype `I -> P`), `pm-self-rotation`, `outsourced-patch-gate`, `maintenance-lanes`, `workspace-assistance`, `gemini-visual-launch` | `tourney` never merges scratch prototypes; `workgraph-plan` distinguishes `prototype -> I -> P` vs disjoint slices |
| Prod code, storage, codegen & FFI | `execution-discipline` + `implementation-craft` (+ stack / `sqlite-storage-craft`) | Add `codegen-and-platform-hygiene` for codegen, vendored snapshots, build-graph/depfile hygiene, or multi-target ABIs |
| Crash, hang, leak, DWARF, failed fix | `runtime-forensics-recovery` (in-turn live/binary/DWARF/leak triage & action telemetry); `empirical-root-cause-spike` (isolated causal/trace probes; may use former for telemetry) | Skip on greenfield or 1st assertion miss; carry defect/gate caps across handoffs |
| Gates, unit tests, AST rules & harnesses | `local-verification-run` (gate runs & TSV trail); `xunit-test-patterns` (red→green behavior tests/seams); `verification-harness-design` (M1–M6 caches, sanitizers/fuzz/mutation, Semgrep/ast-grep/CodeQL rule gates, DST/anomaly loops) | Runner/cache/host flakes → `verification-harness-design` |
| UI, desktop E2E & a11y | `accessible-ui-verification` (WCAG/rendered UI); `gui-e2e-verification` (live UI & repo-local `verify-<app>` authoring/drift maintenance); `multi-surface-ui-verification` (native modals, geometry, TUI, split UI) | Pair browser layout/compositor authoring with `typescript-craft` and Apple app bundles/windows with `apple-workflow` |
| Proofs & formal models (Tier 1 & 2) | `proof-guided-implementation` (Tier 1 code-grounded proofs + counterexamples incl. `await` reentrancy & cancellation drops; Tier 2 TLA+/Alloy/Lean 4/Kani models, Mermaid statecharts, shortest traces & drift maintenance) | Counterexamples → `xunit-test-patterns`; exhausted budget → `first-principles-axiomatic-design` |
| Review, security, perf & coherence | `change-review` / `qa-verification-protocol` (run-proven diff critique, 5-rung outside-diff blast radius, comment/suppression hygiene); `defensive-code-assessment` (static security & CI audit); `find-code-optimization-opportunities` (7-step perf mantra & 7-question benchmark audit); `codebase-coherence-audit` (drift & 5-rung mistake encoding) | Pair perf runs with M4/M5 host quiescence |
| Docs & instruction hygiene | `maintain-docs` **explicit invocation only** (WHY/HOW retention, Diátaxis, prose ablation & untrusted transcript reflection) | Reading docs != maintenance request |

## 3. Proportionality & Handoffs

1. **3-tier verification**: **Tier 0** (compiler/types/exhaustiveness/linters = `0` proof—skip `proof-guided-implementation`) → **Tier 1** (`proof-guided-implementation` code-grounded obligation proofs + counterexamples) → **Tier 2** (`proof-guided-implementation` machine-checked models & statecharts, strictly for critical concurrency, consensus, crash-recovery, or unsafe state machines).
2. **Handoffs**: design → impl → proof/tests/harness → review; carry **`FR`/`C` contracts, `REQUIRED` obligations & open counterexamples, falsification ledgers, observable oracles, touched files, verified evidence**.
