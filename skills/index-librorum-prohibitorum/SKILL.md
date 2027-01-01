---
name: index-librorum-prohibitorum
description: /index only for standalone or cross-domain discovery
---
# Index Librorum Prohibitorum

What could make this result look right when it is wrong?
Known owners load directly. Default abstain (trivial rename); 0-1 procedure + intersecting live hazards; no cap/noun match. Keep required boots, role limits, explicit tool/closed-book bans. Skip orchestration/proofs for typos only (not partial-write retries).
Nontrivial prod: execution-discipline + implementation-craft + stack.
Design -> build -> proof/tests/harness -> review: pass FR/C, REQUIRED, open counterexamples, falsification ledger, observable oracles, touched files, verified evidence.

Read-only lookup across both ms roots. Even cold /index, meta_skill__load(canonical_id) is a candidate: verify exact ID, declared name, trusted Grimoire origin_root/skill_dir, pin, current body. Miss/mismatch/duplicates/ambiguity: search exact name -> show each returned ID -> load same unique trusted ID; recheck all. Invalidate cached IDs on origin/catalog change.
After verified load only, match companion relative path (`references/<entry>.md`), kind, size, executable in live manifest (page meta_skill__list_files) before meta_skill__read_file(ID,path); no blind-parallel or wrong kind. Finish truncated pages via start_line to EOF. Inspect scripts before authorized runs.
Missing/ambiguous/wrong-kind/unverified owner/entry/tool: disclose once; optional continue keeping authority/work counts/oracles (or block); required hold dependent branch only; no sibling/cache guesses, installs, pin/cache writes, fake evidence. Verified: proceed.

## Daily Spine
- execution-discipline: AST declaration/call outline/run: codegraph -> ast-grep -> rg + spans; help/framing stops before edits/gates
- implementation-craft: overrides stack: no core mock I/O; one-wave owned caller cutover; codegen/snapshots/depfiles
- static-fact-pack: read-only how/placement, git why/tradeoffs, plain teaching
- first-principles-axiomatic-design: FR vs C, decouple first; resolved caller-first 2-shape sketch suffices w/o tourney
- proof-guided-implementation: NOT static types (0); dynamic retry/crash (1) proof+counterexamples -> verification-craft (references/unit.md); critical (2: distributed lock/concurrency/consensus/crash recovery/unsafe state machines) references/formal-models-and-statecharts.md: TLA+/Alloy/Lean 4/Kani, Mermaid stateDiagram-v2, shortest traces, drift vs bugs; exhausted -> first-principles-axiomatic-design
- verification-craft: unit sleeps/mocks/fixtures -> references/unit.md; CI/gate/solver M1-M6 caches/exits/non-vacuity/sanitizers/perf -> references/harness.md (both on mixed)
- local-verification-run: gate runs/TSV/receipts
- agent-eval-design: agent benchmarks, oracle/nop, (TPR, TNR)-calibrated judges
- runtime-forensics-recovery: capture crash/hang/leak/DWARF, unexplained runtime failure, or 1st failed fix; NOT greenfield or ordinary 1st assertion misses
- empirical-root-cause-spike: authorized diagnosis after 2 fails/defect or gate, or factual tie; carry caps, no 3rd try/probes past stops
- change-review: read-only PR diff critique (run/contract) + 5-rung outside-diff caller/schema/cache/config safety
- qa-verification-protocol: read-only built-wave QA needs executed proof, no edits/tasks/fix dispatch
- defensive-code-assessment: static security/CI
- ars-trivii: Principal replies/progress, authored cold handoffs (incl. subagents), authored prose (draft/edit/review, memos/releases) via channel/style/language/playbooks; skip routine subagent returns/copies/relay

## Domain Physics
- rust-craft: ownership
- cpp-craft: lifetime
- swift-craft: actors
- typescript-craft: TS/DOM layout
- python-craft: uv/ty/typing/security
- apple-workflow: AppKit/signing/.app, HOME vs NSHomeDirectory()/getpwuid, NOT Mac host
- sqlite-storage-craft: WAL/BEGIN IMMEDIATE/FTS5; pair filesystem-and-vfs-craft on WAL/SHM sidecar lifetime
- filesystem-and-vfs-craft: watchers/NFD-NFC/atomic rename/locks
- ffi-craft: hand C ABI & generated FFI (BoltFFI appendix for BoltFFI only); NOT native refactors w/o foreign boundary
- crdt-craft: generic/custom CRDT design, sync & local-first (Loro appendix for Loro only); NOT non-CRDT CRUD/SQLite/local state
- media-and-color-pipeline: timebases/codecs/HDR/OKLCH
- text-shaping-and-i18n-craft: UTF/graphemes/BiDi/IME
- gpu-rendering-craft: WebGPU/Metal/shaders/sRGB
- interface-design-craft: DTCG OKLCH tokens/motion/ARIA
- data-visualization-craft: chart 0-baseline/LTTB
- accessible-ui-verification: rendered WCAG; exact parity frozen before edits
- gui-e2e-verification: live verify-<app> authoring/Feature-Map drift, M3-M5 non-vacuity + causal waits
- multi-surface-ui-verification: modal/split/TUI geometry

## Explicit & Role Protocols
### Explicit only
- workgraph-plan: DAG/disjoint or competing same-brief prototypes (Integration -> Productization)
- workgraph-execute: run approved mission
- find-code-optimization-opportunities: perf 7-Q benchmark audit + harness
- codebase-coherence-audit: bottom-up recurring defects into types/tests
- evaluate-open-source: OSS research only
- maintain-docs: top-down prose ablation, NOT README reads

### Role triggers
- spec-workflow: Spec alignment/deltas
- tourney: top-level marshal blind design/scratch contest; never merge prototypes
- delivery-authority: grants/stops; fan out disjoint writes, drain to 1 verification report
- pm-self-rotation: rotation
- outsourced-patch-gate: external patches: independent matching local build/tests + applicable GUI before QA
- maintenance-lanes: bug/dep/flake/chore; worktree; merge
- workspace-assistance: app help
- gemini-visual-launch: visual launch
