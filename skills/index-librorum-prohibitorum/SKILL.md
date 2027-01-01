---
name: index-librorum-prohibitorum
description: /index only for standalone or cross-domain discovery
---
# Index Librorum Prohibitorum

What could make this result look right when it is wrong?
Load known owners directly. Default abstain (trivial rename); 0-1 procedure + live hazards; no cap/noun match. Keep boots, role limits, tool/closed-book bans. Skip orchestration/proofs on typos only (not partial-write retries).
Nontrivial prod: execution-discipline + implementation-craft + stack.
Design->build->proof/tests/harness->review: pass FR/C, REQUIRED, open counterexamples, falsification ledger, observable oracles, touched files, verified evidence.

Read-only lookup across ms roots. Even cold /index, meta_skill__load(canonical_id) is candidate: verify exact ID, declared name, trusted Grimoire origin_root/skill_dir, pin, current body. Miss/mismatch/dupes/ambiguity: search exact name -> show each ID -> load unique trusted ID; recheck all. Invalidate cached IDs on origin/catalog change.
Only after verified load, match companion path (`references/<entry>.md`), kind, size, executable in live manifest (page meta_skill__list_files) before meta_skill__read_file(ID,path); no blind-parallel/wrong kind. Finish truncated pages via start_line to EOF. Inspect scripts before runs.
Missing/ambiguous/wrong-kind/unverified owner/entry/tool: disclose once; optional continue keeping authority/counts/oracles (or block); required hold dependent branch only; no sibling/cache guesses, installs, pin/cache writes, fake evidence. Verified: proceed.

## Daily Spine
- execution-discipline: AST outline/run: codegraph->ast-grep->rg + spans; help/framing stops before edits/gates
- implementation-craft: overrides stack: no core mock I/O; 1-wave cutover; codegen/snapshots/depfiles
- static-fact-pack: read-only how/placement, git why/tradeoffs, teaching
- first-principles-axiomatic-design: FR vs C, decouple; resolved 2-shape sketch needs no tourney
- proof-guided-implementation: NOT static types (0); dynamic retry/crash (1) proof+counterexamples -> verification-craft (references/unit.md); critical (2: distributed lock/concurrency/consensus/crash recovery/unsafe state machines) references/formal-models-and-statecharts.md: TLA+/Alloy/Lean 4/Kani, Mermaid stateDiagram-v2, shortest traces, drift vs bugs; exhausted -> first-principles-axiomatic-design
- verification-craft: unit sleeps/mocks/fixtures -> references/unit.md; CI/gate/solver M1-M6 caches/exits/non-vacuity/sanitizers/perf -> references/harness.md (both on mixed)
- local-verification-run: gate runs/TSV/receipts
- agent-eval-design: evals, oracle/nop, (TPR, TNR) judges
- empirical-root-cause-spike: capture crash/hang/leak/DWARF/unexplained failures/1st failed fix (NOT greenfield/1st assertion miss) -> references/capture.md (+ native-crash-and-hang-triage.md); authorized spike (2 fails or 0-fail mystery/factual/timing/UI tie) -> references/spike.md
- change-review: PR diff (5-rung blast radius) -> references/pr-review.md; built-wave QA & external-patch local build/test/GUI gate (0 edits/tasks/fix dispatch) -> references/wave-qa.md
- defensive-code-assessment: static security/CI
- ars-trivii: Principal replies/progress, cold handoffs (incl. subagents), authored prose (draft/edit/review, memos/releases) via channel/style/language/playbooks; skip routine returns/copies/relay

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
- interface-design-craft: DTCG OKLCH tokens/motion/ARIA -> references/design.md; WCAG/pre-edit parity -> references/verify.md
- data-visualization-craft: chart 0-baseline/LTTB
- gui-e2e-verification: live LCU/verify-<app> authoring & Feature-Map drift (M3-M5/causal waits); modals/split/TUI -> references/modal-tui-and-remoting-playbooks.md

## Explicit & Role Protocols
### Explicit only
- workgraph: plan DAG/disjoint or competing same-brief prototypes (Integration -> Productization; no dispatch); run 1 approved mission
- codebase-audit: bottom-up coherence drift/types/tests -> references/coherence.md; perf 7-Q/hillclimb -> references/performance.md
- evaluate-open-source: OSS research only
- maintain-docs: top-down prose ablation, NOT README reads

### Role triggers
- spec-workflow: Spec alignment/deltas
- tourney: top-level marshal blind contest; never merge prototypes
- delivery-authority: grants/stops; fan out disjoint writes, drain to 1 verification report; rotation -> references/pm-rotation.md
- maintenance-lanes: bug/dep/flake/chore; worktree; merge
- gemini-visual-launch: visual launch
