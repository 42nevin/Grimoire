# Upstream Lock & Distillation Ledger (`sqlite`)

- **Upstream**: `https://www.sqlite.org` (`current` @ `d020f362b6aa2654bacbd844691cf4f614396e2c`, `2026-12-14T18:32:40+00:00`)
- **Locked Snapshot**: `5` files, `233025` bytes, `tree_sha256=4aec313ba7209e4c...`
- **Triaged Units**: `5` total (`guideline`=2, `guide`=3)
- **Disposition Breakdown**: `covered_by`=1, `distilled_into`=4

## 1. Engineering & Execution Guidelines (2)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `assert` | `distilled_into` | `none` | `skills/implementation-craft/SKILL.md`, `skills/implementation-craft/references/boundary-and-migration-patterns.md`, `skills/verification-harness-design/references/deductive-failure-catalog.md` | Epistemic separation of proven assert(X) invariants from unproven defense-in-depth ALWAYS(X)/NEVER(X) (abort in functional test, constant in branch-coverage meta-test, pass-through + trivial inspectable fallback in release) and testcase(X) non-invariants; distilled into implementation-craft and verification-harness-design. |
| `qmplan` | `covered_by` | `none` | `skills/verification-harness-design/SKILL.md`, `skills/maintain-docs/SKILL.md` | Low-ceremony DO-178B quality management distillation: hash-anchored requirement traceability to tests, as-delivered multi-platform verification, and evolving release checklists; covered by verification-harness-design M3/M6 and maintain-docs. |

## 2. Coding-Agent & Harness Guides (3)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `atomiccommit` | `distilled_into` | `none` | `skills/proof-guided-implementation/SKILL.md`, `skills/proof-guided-implementation/references/proof-obligations-and-counterexamples.md`, `skills/verification-harness-design/SKILL.md`, `skills/verification-harness-design/references/deductive-failure-catalog.md` | Pessimistic mass-storage fault model (non-atomic linear sector writes, reordered OS buffers before fsync, file-size extension exposing garbage before content write, full-sector journaling, super-journal multi-file commit point, and hot-journal rename/symlink hazards) plus crash-VFS power-loss testing; distilled into proof-guided-implementation and verification-harness-design. |
| `malloc` | `distilled_into` | `none` | `skills/first-principles-axiomatic-design/references/practice-patterns-and-antipatterns.md`, `skills/defensive-code-assessment/references/ipc-and-memory-boundary-checks.md`, `skills/verification-harness-design/SKILL.md` | Robson breakdown-free memory bound N = M*(1 + log2(n)/2) - n + 1 (n=1 fixed-size page/lookaside pools require zero fragmentation headroom), SQLITE_MEMDEBUG uninit/post-free nonsense-byte poisoning with dual-end sentinels, zero-leak invariant across two-pass OOM overlays, and wide 64-bit checked arithmetic for composite N*X + M*Y + C allocation sizes; distilled across axiomatic design, defensive assessment, and verification harness skills. |
| `testing` | `distilled_into` | `none` | `skills/verification-harness-design/SKILL.md`, `skills/verification-harness-design/references/deductive-failure-catalog.md`, `skills/proof-guided-implementation/SKILL.md` | Two-pass N-th fault-counter anomaly loops (one-shot and persistent OOM and VFS I/O errors) plus compound recovery faults, automatic leak detection across error paths, gcov branch/MC/DC coverage as a meta-test followed by as-delivered release reruns and disabled-optimization differential checks, testcase(X) boundary/bitmask probes, journal-order monitor VFS, and joint input+database structure-aware fuzzing; distilled into verification-harness-design and proof-guided-implementation. |
