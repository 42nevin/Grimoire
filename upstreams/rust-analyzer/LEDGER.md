# Upstream Lock & Distillation Ledger (`rust-analyzer`)

- **Upstream**: `https://github.com/rust-lang/rust-analyzer.git` (`master` @ `db130ae0da07ba15026514812b6110f71eeb2b2b`, `2026-12-16T14:09:48Z`)
- **Locked Snapshot**: `10` files, `179414` bytes, `tree_sha256=8dadeffc7fccd7ca...`
- **Triaged Units**: `9` total (`instruction`=1, `guideline`=1, `guide`=7)
- **Disposition Breakdown**: `covered_by`=2, `distilled_into`=4, `excluded`=2, `reference_only`=1

## 1. Root Instructions (1)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `CLAUDE` | `distilled_into` | `none` | `skills/implementation-craft/SKILL.md`, `skills/codegen-and-platform-hygiene/SKILL.md`, `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/testing-snapshots-and-porting.md` | Treating new pub items/re-exports/Cargo deps as architectural changes, never panicking on malformed user input (stdx::never!/always! fallbacks), editing generators over generated code, narrow-first cargo test/clippy validation, and inspecting UPDATE_EXPECT diffs; distilled into public craft/codegen skills and rust-craft. |

## 2. Engineering & Execution Guidelines (1)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `book-src-contributing-style` | `distilled_into` | `none` | `skills/first-principles-axiomatic-design/SKILL.md`, `skills/implementation-craft/SKILL.md`, `skills/xunit-test-patterns/SKILL.md`, `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/idioms-api-and-lints.md`, `skills/rust-craft/references/testing-snapshots-and-porting.md` | 3-tier boundary change scale, precondition co-location, splitting literal bool/Option functions, plain functions over single-action Doer objects, cov_mark, no #[ignore]/#[should_panic], and Rust anti-monomorphization/ownership/allocation/ascription style; partitioned across public skills and rust-craft. |

## 3. Coding-Agent & Harness Guides (7)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `book-src-contributing-architecture` | `distilled_into` | `none` | `skills/first-principles-axiomatic-design/SKILL.md`, `skills/first-principles-axiomatic-design/references/practice-patterns-and-antipatterns.md`, `skills/xunit-test-patterns/SKILL.md`, `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/testing-snapshots-and-porting.md` | Explicit API Boundaries vs internal data-oriented crates, non-serializable domain types, (T, Vec<Error>) resilient analysis, out-of-process proc-macro crash isolation, closed event-loop enums, non-bootstrapping codegen, AbsPath witnesses, and #[track_caller] fn check signature-insulating boundary tests; split cleanly between public architecture/testing skills and rust-craft. |
| `book-src-contributing-debugging` | `covered_by` | `none` | `skills/runtime-forensics-recovery/SKILL.md` | rust-analyzer developer logging, hierarchical profiler env vars (RA_PROFILE, RA_LOG), and editor debugging instructions; repo-specific details excluded while live profiling/diagnostics are covered by runtime-forensics-recovery. |
| `book-src-contributing-guide` | `reference_only` | `none` | `skills/index-librorum-prohibitorum/references/rust-corpora-map.md` | Historical background notes explicitly marked outdated by architecture.md; retained only as provenance context in the upstream lock. |
| `book-src-contributing-lsp-extensions` | `excluded` | `none` | — | Product-specific LSP custom JSON-RPC message wire catalog for rust-analyzer editor clients; not portable across general engineering workspaces. |
| `book-src-contributing-setup` | `excluded` | `none` | — | Project-specific local editor installation steps (`cargo xtask install`) for working on rust-analyzer itself. |
| `book-src-contributing-syntax` | `covered_by` | `none` | `skills/codegen-and-platform-hygiene/SKILL.md`, `skills/first-principles-axiomatic-design/SKILL.md` | Rowan lossless red-green value syntax trees and ungrammar AST codegen notes; codegen source-of-truth and lossless partial-parse invariants are covered by codegen-and-platform-hygiene and first-principles-axiomatic-design. |
| `book-src-contributing-testing` | `distilled_into` | `none` | `skills/xunit-test-patterns/SKILL.md`, `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/testing-snapshots-and-porting.md` | expect-test snapshot testing, UPDATE_EXPECT=1 review workflow, cursor/range fixture annotations, and stdlib-free minicore minimal fixtures; distilled into xunit-test-patterns and rust-craft. |
