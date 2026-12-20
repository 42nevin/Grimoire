---
name: index-librorum-prohibitorum
description: "Index Librorum Prohibitorum (/index): compose orthogonal multi-skill sets across Grimoire engineering, verification, security, workflow, and stack skills."
---

# Index Librorum Prohibitorum

Alias: `/index`. Load **every distinct triggered owner** (no 1-skill cap) via active catalog or `meta_skill__search`/`show`/`load`; verify content, never pin home/cache paths.

## Companion resources through `meta_skill`

`meta_skill__show` and `meta_skill__load` keep progressive disclosure intact: use
their returned `skill_dir` plus relative `files`, `references`, and `scripts`
manifest to choose the smallest needed companion. Read that companion with
`meta_skill__read_file(skill, path, start_line?, max_lines?)`; do not inline a
whole reference bundle or construct a host path from `origin_path`. The read is
bounded and server-side path checked, so a sandboxed Agent can use it without
Shell access. If the manifest or read tool is unavailable, report the missing
capability and stop the dependent branch rather than guessing a cache/archive
path. Treat scripts as source to inspect first; execution still requires the
normal task authority and safety gates.

## 1. Admission & Portability

- **Relevance > availability**: declaration/call-shape discovery uses `execution-discipline` (`codegraph`, `ast-grep` outline/pattern queries, or `rg` before span reads)—not stack edit skills or edit authority.
- **Stack & physical-domain skills (when resolved)**: `rust-craft` (Rust workspaces/libraries: App-vs-Lib API/errors, ownership/compact layouts, Clippy, snapshots, porting, `unsafe`/Tokio-async/zeroize/FFI; `implementation-craft` still owns pure-core mock-I/O bans & owned cutovers), `cpp-craft` (C++20/23 RAII/control blocks, flat/SBO layouts, TU/header/positive guards, hardening, memory/int/secret safety, Emscripten/FFI ABI), `typescript-craft` (TS/Node/DOM/Wasm/Worker/OPFS, prototype-pollution/ReDoS/async/crypto, focus/IME/BiDi DOM updates, browser layout/compositor rendering pipeline), `python-craft` (Python 3.11+ `uv`/PEP-723/`ruff`/`ty`/`pytest`, mutable-default/closure/identity/security traps), `swift-craft` (cross-platform Swift 6 concurrency/actor reentrancy, value/CoW/ARC/UTF-16 safety, C/ObjC/Rust FFI lifetimes, SwiftPM, Swift Testing/XCTest), `apple-workflow` (Apple OS/SDK targets—AppKit/UIKit/windowing/App Intents, APFS/`.appex`/`NSTextInputClient`/CoreAudio/EDR/Metal integration, Xcode/Simulator, signing/notarization, Instruments/memgraph/ETTrace & Xcode build-speed tuning; not merely a Mac host), `interface-design-craft` (UI/UX design, W3C DTCG 3-tier `OKLCH` tokens, optical geometry, vertical ink-bound gridlines, resilient forms/microcopy/zero-CLS async states, interruptible motion/gestures, mobile-web touch polish, WAI-ARIA widget state machines), `data-visualization-craft` (graphical integrity/`0` bar baselines, layered grammar of graphics, shared-domain small multiples, direct labeling, colorblind-safe `OKLCH` scales, accessible table/keyboard fallbacks, `LTTB`/min-max Canvas high-density charts), `sqlite-storage-craft` (SQLite/embedded WAL/connection pragmas, `BEGIN IMMEDIATE`, 12-step migrations, `STRICT`/FTS5/query plans, CRDT projection seams, hostile DB hardening), `filesystem-and-vfs-craft` (file watchers/`FSEvents`/`inotify` dirty-subtree & cookie/settle sync, NFD/NFC & case-folding identity, atomic `fsync`+`rename`+dir-`fsync`, `fcntl` vs `flock`/`F_OFD_SETLK`, generation-fenced FD leases), `media-and-color-pipeline` (rational `time_base` clocks, codec `send`/`receive`/drain/seek-generation state machines, audio-master A/V sync, SAR/DAR/rotation, premultiplied linear color, `OKLCH` gamut mapping, HDR/EDR), `text-shaping-and-i18n-craft` (5-coordinate UTF-8/UTF-16/scalar/grapheme/glyph-cluster spans, `UAX #9` BiDi + `HarfBuzz` `UNSAFE_TO_BREAK` + `UAX #14` shaping pipeline, Western/CJK/RTL typography, IME preedit state machines), `gpu-rendering-craft` (WebGPU/`wgpu`/Metal async frame pipelining, `256B` row-pitch & WGSL `vec3` `16B` alignment, `StagingBelt`/indirect batching, `*Srgb` linear output, `ErrorScope`s & `device.lost`, headless golden readback), `boltffi` (BoltFFI only, not generic Rust FFI), `loro` (Loro CRDTs only).
- **Missing skills & host bounds**: optional skill or host feature unavailable → disclose once and continue under local rules (`execution-discipline` for discovery; route conditionally if unknown; never fake loads, install unapproved packages, or claim unrun leases/wakes/receipts/checks). Required-role skill missing → hold. Local equivalents must preserve authority and observable evidence (work count, oracle, failures) or block.
- **Scope != authority**: answer pure routing/help or prompt-sharpening turns without editing files or running mutating gates (`execution-discipline`). Skip heavy orchestration (`tourney`, `workgraph-plan`, formal proofs) on trivial single-site edits. Isolate agent-instruction/harness hygiene in dedicated maintenance PRs (`maintain-docs`, `maintenance-lanes`), never feature diffs.

## 2. Routing Map (Combine Orthogonally)

| Concern | Skill(s) | Boundary / Handoff |
| --- | --- | --- |
| Posture, prompt framing & AST discovery | `execution-discipline` | Pure help / prompt sharpening stops before edits |
| Orientation, provenance & teaching | `static-fact-pack` ("how" structure/placement, "why" git provenance, plain-language subsystem teaching) | Coupling → `first-principles-axiomatic-design` |
| Architecture, reframing & adoption | `first-principles-axiomatic-design` (`FR` vs `C`, Occam's razor, `I -> 0`, 2-shape caller-first sketch, retry/idempotency/anti-fallback laws); `evaluate-open-source` **explicit invocation only** (research only) | Disambiguate domain terms before searching/sketching |
| Specs, waves, parallel slices & ops | `spec-workflow` (PM Debate & post-Sherlock Spec delta), `tourney` (top-level `marshal` blind Design/Prototype competition), `delivery-authority` (hard stops, diff minimalism & disjoint parallel slice fan-out), `workgraph-plan` → `workgraph-execute` (DAGs & competing-prototype `I -> P`), `pm-self-rotation`, `outsourced-patch-gate`, `maintenance-lanes`, `workspace-assistance`, `gemini-visual-launch` | `tourney` never merges scratch prototypes; `workgraph-plan` distinguishes `prototype -> I -> P` vs disjoint slices |
| Prod code, storage, VFS, media, i18n, GPU & FFI | `execution-discipline` + `implementation-craft` (+ stack / `sqlite-storage-craft` / `filesystem-and-vfs-craft` / `media-and-color-pipeline` / `text-shaping-and-i18n-craft` / `gpu-rendering-craft`) | Add `codegen-and-platform-hygiene` for codegen, vendored snapshots, build-graph/depfile hygiene, or multi-target ABIs |
| Crash, hang, leak, DWARF, failed fix | `runtime-forensics-recovery` (in-turn live/binary/DWARF/leak triage & action telemetry); `empirical-root-cause-spike` (isolated causal/trace probes; may use former for telemetry) | Skip on greenfield or 1st assertion miss; carry defect/gate caps across handoffs |
| Gates, unit tests, AST rules & harnesses | `local-verification-run` (gate runs & TSV trail); `xunit-test-patterns` (red→green behavior tests/seams); `verification-harness-design` (M1–M6 caches, sanitizers/fuzz/mutation, Semgrep/ast-grep/CodeQL rule gates, DST/anomaly loops) | Runner/cache/host flakes → `verification-harness-design` |
| UI, motion, dataviz, desktop E2E & a11y | `interface-design-craft` (UI/UX tokens, optical geometry, gridlines, forms, motion, WAI-ARIA widgets); `data-visualization-craft` (charts, tables, maps, small multiples, `LTTB` dataviz); `accessible-ui-verification` (WCAG/rendered UI & `pixel-diff == 0` parity); `gui-e2e-verification` (live UI & repo-local `verify-<app>` authoring/drift maintenance); `multi-surface-ui-verification` (native modals, geometry, TUI, split UI) | Pair browser layout/compositor with `typescript-craft`, Unicode/BiDi/CJK/IME with `text-shaping-and-i18n-craft`, `OKLCH`/HDR/media with `media-and-color-pipeline`, GPU shaders with `gpu-rendering-craft`, and Apple `.app`s with `apple-workflow` |
| Proofs & formal models (Tier 1 & 2) | `proof-guided-implementation` (Tier 1 code-grounded proofs + counterexamples incl. `await` reentrancy & cancellation drops; Tier 2 TLA+/Alloy/Lean 4/Kani models, Mermaid statecharts, shortest traces & drift maintenance) | Counterexamples → `xunit-test-patterns`; exhausted budget → `first-principles-axiomatic-design` |
| Review, security, perf & coherence | `change-review` / `qa-verification-protocol` (run-proven diff critique, 5-rung outside-diff blast radius, comment/suppression hygiene); `defensive-code-assessment` (static security & CI audit); `find-code-optimization-opportunities` (7-step perf mantra & 7-question benchmark audit); `codebase-coherence-audit` (drift & 5-rung mistake encoding) | Pair perf runs with M4/M5 host quiescence |
| Docs & instruction hygiene | `maintain-docs` **explicit invocation only** (WHY/HOW retention, Diátaxis, prose ablation & untrusted transcript reflection) | Reading docs != maintenance request |

## 3. Proportionality & Handoffs

1. **3-tier verification**: **Tier 0** (compiler/types/exhaustiveness/linters = `0` proof—skip `proof-guided-implementation`) → **Tier 1** (`proof-guided-implementation` code-grounded obligation proofs + counterexamples) → **Tier 2** (`proof-guided-implementation` machine-checked models & statecharts, strictly for critical concurrency, consensus, crash-recovery, or unsafe state machines).
2. **Handoffs**: design → impl → proof/tests/harness → review; carry **`FR`/`C` contracts, `REQUIRED` obligations & open counterexamples, falsification ledgers, observable oracles, touched files, verified evidence**.
