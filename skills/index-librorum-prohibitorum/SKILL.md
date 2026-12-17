---
name: index-librorum-prohibitorum
description: "Index Librorum Prohibitorum (/index): compose orthogonal multi-skill sets across Grimoire engineering, verification, security, workflow, and self-maintained stack skills, plus pstack, GacUI, and Trail of Bits."
---

# Index Librorum Prohibitorum

Alias: `/index`. Load **every distinct triggered owner** (no one-skill cap). Resolve via active catalog or `meta_skill__search`/`show`/`load`; verify content, not just exit status. Never pin home/cache paths. Upstream catalogs: [references/pstack-map.md](references/pstack-map.md), [references/gacui-map.md](references/gacui-map.md), [references/systems-corpora-map.md](references/systems-corpora-map.md), [references/rust-corpora-map.md](references/rust-corpora-map.md), [references/trailofbits-map.md](references/trailofbits-map.md).

## 1. Admission & Portability

- **Relevance > availability**: mapping Rust declarations → `execution-discipline` + structural search (`ast-grep-code-search` shapes, `use-ast-grep-outline` declarations), not Rust prod guidance or edit rights.
- **Stack (if resolved)**: `rust-craft` (self-maintained Rust writing, App-vs-Library API/error design, Cargo/Clippy hygiene, snapshots, porting, and unsafe/concurrency/zeroize/FFI soundness; `implementation-craft` still owns pure-core mock-I/O bans & owned cutovers), `cpp-craft` (self-maintained ISO C++20/23 & C/C++ craft: RAII/control-block lifetimes, TU/header/positive-guard build hygiene, compiler hardening, C/C++ memory/integer/secret audit, and Emscripten/Wasm/FFI ABI), `typescript-craft` (self-maintained TypeScript, Node.js, Browser DOM & Wasm/Worker/OPFS interop, prototype-pollution/ReDoS/async/crypto safety, and focus/IME-preserving DOM reconciliation), `python-craft` (self-maintained Python 3.11+ `uv`/PEP-723/`ruff`/`ty`/`pytest` workflows, mutable-default/closure/identity traps, and deserialization/subprocess/crypto safety), `apple-workflow` (Apple targets & Swift/ObjC interop, not just a Mac host), `boltffi` (BoltFFI use/adoption, not arbitrary Rust FFI), `loro` (Loro, not arbitrary CRDTs).
- **Missing skill**: optional → disclose a confirmed miss once and continue locally (follow `execution-discipline` for discovery; route conditionally if unknown; no install/invented load). Required-role → hold.
- **Host bounds**: disclose unavailable Cursor features (Custom Modes, `/loop`, Bugbot, `pstack-models.mdc`, `cursor-team-kit` `/deslop`/`control-ui`/`control-cli`). Use Intent mechanics only when host contracts match; equivalents must keep authority & evidence (work count, oracle, failures) or block. Never claim unrun leases/wakes/receipts/checks.
- **Scope is not authority**: answer pure routing help without edits/gates (`/poteto-help`); suggested checks/PRs still need authority. Skip heavy orchestration (`poteto-mode`, `/arena`, `/swarm`, `/interrogate`, proofs) on trivial typos. Isolate agent-env upkeep (`/reflect`, `/correct`, `/no-prose`) in dedicated maintenance PRs, never feature diffs.

## 2. Routing Map (Combine Across Rows)

| Concern | Skill(s) | Boundary / Handoff |
| --- | --- | --- |
| Posture & AST discovery | `execution-discipline` | `/sharpen`, `/reframe` for prompt framing |
| Orientation & provenance | `static-fact-pack`; `pstack` `/how` (now/where), `/why` (rationale/origin), `/teach` (plain synthesis) | Coupling → `first-principles-axiomatic-design` |
| Architecture & adoption | `first-principles-axiomatic-design` (`FR` vs `C`, `I -> 0`); `evaluate-open-source` **only when explicitly invoked** (research only) | For an open API choice, compare caller-facing shapes here or with `/architect`, not both |
| Specs, waves & ops | `spec-workflow` (PM Consult/Debate), `tourney` (top-level `marshal` Design-Only/Prototype), `delivery-authority`, `workgraph-plan` → `workgraph-execute`, `pm-self-rotation` (capacity), `outsourced-patch-gate` (external patches), `maintenance-lanes`, `workspace-assistance`, `gemini-visual-launch` | `tourney` compares independent architecture designs (with optional disposable scratch prototypes) and never merges/grafts code branches—never co-load `pstack /arena` for the same Spec/Tourney decision |
| Prod code, codegen & FFI | `execution-discipline` + `implementation-craft` (+ stack) | Add `codegen-and-platform-hygiene` for generation or platform boundaries |
| Crash, hang, failed fix | `runtime-forensics-recovery` for in-turn diagnosis; `empirical-root-cause-spike` owns isolated probes and may use the former for telemetry | Don't duplicate investigations. Skip on greenfield or ordinary first assertion miss. Carry defect and gate limits across handoffs |
| Gates, unit tests & harnesses | `local-verification-run`; `xunit-test-patterns` (+ `/tdd`); `verification-harness-design` (M1–M6) | Runner/cache/host flakes → `verification-harness-design` |
| UI, desktop E2E & a11y | `accessible-ui-verification` (WCAG/rendered UI); `gui-e2e-verification` (`/create-verification-skill` for `verify-*`); `multi-surface-ui-verification` (modals/geometry/TUI/split UI) | Carry M3/M4/M5 non-vacuity, causal waits & telemetry into E2E drivers |
| Proofs (Tier 1 & 2) | Tier 1: `proof-guided-implementation`; Tier 2: `/create-formal-verification-skill`, `/maintain-formal-verification-skill`, `/statechart` (TLA+/Lean 4 + Mermaid) | Counterexamples → `xunit-test-patterns`; exhausted budget → axiomatic |
| Parallel work | `pstack` `/arena` (competing prototypes on same brief → graft winner); `/swarm` (disjoint slices → one report) | Long-run evidence → `local-verification-run` (`/show-me-your-work` TSV) |
| Review, security, perf & coherence | `change-review` / `qa-verification-protocol` (`/interrogate` run-proven diff attack, `/blast-radius` outside-diff proof, `/no-comments`); `defensive-code-assessment` (static security); `find-code-optimization-opportunities` (`/benchmark-checklist`); `codebase-coherence-audit` (`/correct` encode recurring-mistake fixes) | Pair perf runs with M4/M5 host quiescence |
| Docs & catch-up | `maintain-docs` **only when explicitly invoked**; `pstack` `/ketchup`, `/recall`, `/bro` | Reading docs is not a maintenance request |

## 3. Deduplication, Proportionality & Handoffs

1. **Deduplicate**: never co-load `poteto-mode` or overlapping `pstack` `principle-*` (`principle-boundary-discipline`, `principle-migrate-callers-then-delete-legacy-apis`, `principle-type-system-discipline`, `principle-redesign-from-first-principles`) with active leaves.
2. **3-tier verification**: **Tier 0** (compiler/types/exhaustiveness/linters = `0` proof—skip `proof-guided-implementation` & `/create-formal-verification-skill`) → **Tier 1** (`proof-guided-implementation`, dynamic invariants) → **Tier 2** (`/create-formal-verification-skill` + `/statechart`, critical concurrency/protocol/crash/unsafe only).
3. **Handoffs**: design → impl → proof/tests/harness → review; carry **`FR`/`C` contracts, `REQUIRED` obligations & open counterexamples, falsification ledgers, observable oracles, touched files, verified evidence**.
