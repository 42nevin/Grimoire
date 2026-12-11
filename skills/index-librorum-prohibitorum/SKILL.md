---
name: index-librorum-prohibitorum
description: "Index Librorum Prohibitorum (/index): compose multi-skill sets across Grimoire's micro-leaves (execution-discipline, implementation-craft, runtime-forensics-recovery), deductive engineering skills (first-principles-axiomatic-design, proof-guided-implementation, xunit-test-patterns, verification-harness-design), Intent workflow skills, tech-stack skills, and pstack."
---

# Index Librorum Prohibitorum (`/index`)

Compose **all relevant skills whose triggers match the task**—freely combining multiple engineering, workflow, verification, and tech-stack skills on a single task while pruning redundant duplicate copies and untriggered failure/diagnostic workflows. Resolve via active catalog or `meta_skill__search`/`show`/`load` (never home/cache paths; read-only mirror: `upstreams/cursor-plugins/pstack/`; map: [references/pstack-map.md](references/pstack-map.md)).

## 1. Multi-Skill Composition, Tech-Stack Discovery & Portability

- **Core micro-leaves (combine all that apply)**:
  1. *Posture/discovery/stop-line* → `execution-discipline` (AST: `ast-grep-code-search` shapes, `use-ast-grep-outline` declarations, then span read).
  2. *Prod boundaries/cutovers* → `implementation-craft` (FCIS pure core, single-boundary parsing, 1-wave owned cutover vs Semver).
  3. *Live/post-mortem failures* → `runtime-forensics-recovery` (trigger on crashes, hangs, unexplained failures, or `>= 1` failed fix—skip on clean greenfield edits).
- **Tech-stack discovery**: combine matching stack skills alongside core/workflow leaves—e.g. **Rust** adds `rust-best-practices` (with `implementation-craft` governing core mock-I/O bans & owned cutovers), **Apple/Swift/Xcode/AppKit/UIKit** adds `apple-workflow`, **Rust FFI** adds `boltffi`, **Loro CRDT** adds `loro`, **TypeScript** adds `typescript-best-practices`.
- **Portability & scope**: report unavailable Cursor-only features (Custom Modes, `/loop`, Bugbot, `pstack-models.mdc`, `cursor-team-kit` `/deslop`/`control-ui`/`control-cli`) honestly, use Grimoire/Intent equivalents, and **never claim an unavailable workflow ran**. Pure `"which skill?"` questions advise without editing (`/poteto-help`). Skip heavy orchestration (`poteto-mode`, `/arena`, `/swarm`, `/interrogate`, proofs) on trivial 1-variable typo edits. Isolate agent-env upkeep (`/reflect`, `/correct`, `/no-prose`) in dedicated PRs—never inside feature diffs.

## 2. Capability & Domain Routing Map (Combine Across Rows as Needed)

| Concern | Skill(s) to Compose | Boundary / Handoff |
| --- | --- | --- |
| Posture, AST discovery, stop-line | `execution-discipline` | Pair `/sharpen` or `/reframe` for prompt framing |
| Read-only code orientation | `static-fact-pack` (`pstack`: `/how` what/where, `/why` git provenance, `/teach` plain synthesis) | Escalate coupling to `first-principles-axiomatic-design` |
| Architecture, `FR` vs `C`, `I -> 0`, 2-shape sketch | `first-principles-axiomatic-design` (absorbs `/architect` & `/reframe`) | Contested spec forks → `spec-workflow`; coding → `implementation-craft` |
| Multi-segment branch DAG & Intent leases | `workgraph-plan` → `workgraph-execute` | Composes with `spec-workflow` & `delivery-authority` |
| Prod coding, boundary parsing, API cutover | `implementation-craft` (+ matching tech-stack skills) | FCIS core, 1-pass parse, owned cutover vs Semver |
| Crash, hang, mystery failure, `>= 1` failed fix | `runtime-forensics-recovery` / `empirical-root-cause-spike` | Live/binary telemetry + 2-failure premise breaker |
| Dynamic invariants (Tier 1) | `proof-guided-implementation` | Counterexamples → `xunit-test-patterns`; exhausted budget → axiomatic |
| Machine-checked proofs (Tier 2) | `pstack`: `/create-formal-verification-skill`, `/maintain-formal-verification-skill`, `/statechart` | TLA+/Lean 4 + Mermaid failure traces beyond Tier 1 |
| Unit/integration tests, smells, doubles | `xunit-test-patterns` (+ `/tdd` when cheap local test exists) | Runner/cache/host flakes → `verification-harness-design` |
| Build/test/cache/VM harnesses (M1–M6) | `verification-harness-design` | App E2E drivers (`verify-*`) → `gui-e2e-verification` (`/create-verification-skill`) |
| Parallel branches & long runs | `spec-workflow` Arena / `pstack` `/arena` (same brief → graft) vs `/swarm` (disjoint slices → 1 report); `local-verification-run` (`/show-me-your-work` TSV) | Prefer targeted Grimoire leaves over monolithic `poteto-mode` |
| Review, blast radius, perf & coherence | `change-review` / `qa-verification-protocol` (`/interrogate` + `/blast-radius` + `/no-comments`); `find-code-optimization-opportunities` (`/benchmark-checklist`); `codebase-coherence-audit` (`/correct`) | Pair perf runs with M4/M5 host quiescence |
| Docs, prose & catch-up | `maintain-docs` (`/technical-writing`, `/unslop`, `/no-prose`, `/reflect`); `pstack` `/ketchup`, `/recall`, `/bro` | Full catalog: [references/pstack-map.md](references/pstack-map.md) |

## 3. Deduplication, Proportionality & Handoff Chain

1. **Deduplicate redundant copies (not distinct capabilities)**: combine as many distinct skills as the task needs, while skipping redundant umbrella/raw-principle duplicates (`poteto-mode` and distilled `pstack` `principle-*` files such as `principle-boundary-discipline`, `principle-migrate-callers-then-delete-legacy-apis`, `principle-subtract-before-you-add`, `principle-fix-root-causes`, `principle-attack-the-premise`, `principle-never-block-on-the-human`, `principle-prove-it-works`, `principle-type-system-discipline`, `principle-model-the-domain`, `principle-redesign-from-first-principles`) whose rules already live inside active Grimoire leaves. Settle `FR` vs `C` and coupling in `first-principles-axiomatic-design` *before* `/architect` signature sketches.
2. **3-tier verification proportionality**: **Tier 0** (compiler/types/exhaustiveness/linters = `0` extra proof—skip `proof-guided-implementation` and `/create-formal-verification-skill`) → **Tier 1** (`proof-guided-implementation`) → **Tier 2** (`/create-formal-verification-skill` + `/statechart` for critical concurrency/protocol/crash/unsafe).
3. **Phase chain**: `first-principles-axiomatic-design -> (/architect) -> execution-discipline + implementation-craft (+ tech-stack skills; + runtime-forensics-recovery on failure) -> proof-guided-implementation -> xunit-test-patterns -> verification-harness-design -> change-review / qa-verification-protocol`, carrying forward **`FR`/`C` contracts, `REQUIRED` obligations & counterexamples, falsification ledgers, explicit oracles, touched files, and verified receipts**.
