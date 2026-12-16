# Distillation Plan: `rust-analyzer` (`CLAUDE.md` + `docs/book/src/contributing/`)

- **Upstream**: `https://github.com/rust-lang/rust-analyzer.git` (`master` @ `db130ae0da07ba15026514812b6110f71eeb2b2b`)
- **Partition Axis**: Separate language-agnostic compiler/server architecture, precondition co-location, and data-driven boundary testing (distilled into Grimoire's Public Skills) from Rust-specific workspace anti-monomorphization, ownership/borrow style, and `expect-test`/`cov_mark` practices (distilled into Grimoire's self-maintained `skills/rust-craft/`).

## 1. Public Skills Distillation
- **`skills/first-principles-axiomatic-design/`**: Explicit **API Boundaries** vs. internal data-oriented engines (`hir-*`); 3-tier change scale (internal vs. `pub` surface vs. cross-component re-export/dependency); keeping internal domain types free of wire `Serialize` derives; `(T, Vec<Error>)` partial outputs on broken user input + out-of-process plugin isolation; closed sum-type server event loops; non-bootstrapping codegen; root-anchored `AbsPath` witnesses (zero implicit `cwd`).
- **`skills/implementation-craft/`**: Co-locating precondition checks with usage via narrowing parsers; splitting literal `bool`/`Option` mode functions (`foo()` + `foo_with_bar(b)`) to eliminate false sharing; packing `>= 3` evolving flags into caller-supplied `Config` structs; plain outward functions over single-action `ThingDoer` objects.
- **`skills/xunit-test-patterns/`**: Signature-insulating boundary `check(fixture, expected)` helpers; minimal stripped fixtures; 1-to-1 corner-case branch marks; no silent `#[ignore]` skips on non-crashing bugs.

## 2. Self-Maintained Rust Skill (`skills/rust-craft/`)
- **`SKILL.md` + `references/idioms-api-and-lints.md`**: Internal/App vs. Published Library reconciliation (concrete `&Path`/`&str`/`&[T]` + thin `impl FnMut()` -> `&mut dyn FnMut()` shims across crate boundaries, passive POD public fields vs. invariant-enforcing private fields with borrowed getters and zero setters, `&mut Acc` recursive accumulators, `return Err(e)` `!` typing, concrete `let v: Vec<T>` ascription over turbofish, `FxHashMap` for trusted keys, conservative dependencies).
- **`references/testing-snapshots-and-porting.md`**: `#[track_caller] fn check`, unindented raw-string `minicore` fixtures, `expect-test` (`UPDATE_EXPECT=1` diff inspection), `cov_mark::hit!/check!`, and avoiding `#[should_panic]` on normal input handling.
