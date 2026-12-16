# Rust Testing, Snapshot Conventions, and Cross-Language Porting

On-demand testing and porting reference for `rust-craft` (distilled from `rust-analyzer` `testing.md`/`style.md`/`CLAUDE.md`, `astral-sh/uv` `AGENTS.md`, and `BeautifulRust` `rust-port`).

## 1. Data-Driven Boundary Helpers & Snapshot Discipline

1. **Insulate test suites from API churn (`#[track_caller] fn check`)**:
   - Concentrate tests on stable subsystem boundaries (`ide`, `hir`, CLI command boundary) through a single `#[track_caller] fn check(fixture: &str, expect: Expect)` helper. Hundreds of tests pass compact input/output fixtures while only `check` calls the Rust API—refactoring signatures edits 1 helper instead of 200 tests.
2. **Minimal unindented raw-string fixtures**:
   - Strip every import, field, trait, or stdlib dependency unrelated to the behavior under test (e.g., `minicore`-style minimal stubs or focused temp dirs). Format multiline fixtures as unindented `r#"..."#` strings so byte/line offsets correlate directly with editor selection counts.
3. **Explicit per-scenario snapshots (`expect-test` & `insta`)**:
   - Follow the nearest existing test module and helper conventions; check whether an existing test already covers the behavior before adding a new test.
   - **Never** run independent integration scenarios inside a loop sharing snapshots via `insta::allow_duplicates!`; write separate named test functions with explicit inputs and snapshots so failures pinpoint the scenario immediately.
   - **Layer-owned option testing**: do not multiply slow integration tests across every CLI quiet level, flag alias, or unrelated option combination; test flag parsing/formatting in its owning unit layer and add integration variants only when they exercise distinct end-to-end behavior.
   - Use deterministic snapshot filters (normalizing temp paths, ports, timestamps) without masking the behavior under test; when updating expectations (`UPDATE_EXPECT=1` or `cargo insta review`), inspect every diff hunk line-by-line rather than accepting updates blindly.
4. **Canonical branch marks & banned test anti-patterns**:
   - Pair subtle corner-case branches 1-to-1 with their canonical test via hit/check marks (`cov_mark::hit!` / `cov_mark::check!`, never reusing one mark across multiple branches or tests).
   - **Avoid `#[ignore]`**: if a non-crashing bug is not yet fixed, assert the current observable fallback behavior with a `FIXME` comment so fixing it visibly flips the test and guarantees no panic regresses in the interim.
   - **Avoid `#[should_panic]`** for input/domain validation: return and assert typed `None` / `Err(...)` values instead (reserve `#[should_panic]` strictly for published-library contract-misuse guard tests).
   - Check feature-gated tests (`#[cfg(feature = "test-...")]`), doc-test compilation (`cargo test --doc`), `cargo fuzz` on untrusted parsers, and `cargo miri test` on `unsafe` modules.

## 2. Porting C, C++, Python, Go, or JS/TS to Idiomatic Rust

Port **observable behavior**, never line-by-line source structure (`C-in-Rust` raw pointers/out-params or `Python-in-Rust` `Box<dyn Any>` stringly dicts):

1. **Inventory observable contract & quirks first**:
   - List public inputs, outputs, failure modes, and quiet edge cases (iteration/output ordering, tie-breaking, empty/whitespace/Unicode handling, integer overflow bounds).
   - Separate **behavioral contracts** (must match) from **incidental source-language mechanics** (drop manual `malloc`/`free`, sentinel `-1`/`NULL`, `&mut` out-params, fixed-buffer truncation unless truncation *is* the spec, global mutable state, or stateless class wrappers).
   - Preserve and flag mysterious bugs or quirks in the original rather than silently changing behavior mid-port.
2. **Port tests before writing production Rust**:
   - Translate original tests 1-to-1 with traceable names (or write characterization tests from the step-1 inventory if the source lacks tests) so `"same behavior"` has an executable oracle before implementation starts.
3. **Source-to-Rust construct mapping**:
   - **C / C++**: `malloc`/`free` & `create`/`destroy` -> owned `Vec`/`String`/`Box` + `Drop`; `NULL` -> `Option<T>`; `errno` / `-1` / `ERR_*` + out-params -> `Result<Output, DomainError>`; bitmask `uint32_t` flags -> `bitflags` or named-field options struct; `(T*, len)` -> `&[T]` / `&mut [T]`; `strtol` -> `str::parse` mapped to `DomainError`. Zero `unsafe` unless crossing live FFI.
   - **Python**: exception hierarchy -> domain error `enum` (exception attributes become variant fields); closed string literals (`"build" | "test"`) -> `enum` + `FromStr`/`Display`; dicts-as-records -> named-field `struct`s; **observable `dict` insertion order -> `Vec` or `IndexMap` (never plain `HashMap`, which silently randomizes output!)**; unbounded `int` -> deliberately sized integer with `checked_*` arithmetic on large inputs; check `splitlines()` / `strip()` `\r\n` & Unicode parity.
   - **Go / JS / TS**: `(val, err)` / thrown errors -> `Result<T, E>`; `nil` / `null` / `undefined` -> `Option<T>`; duck-typed interfaces/unions -> Rust `enum`s or traits; JS `number` -> explicit integer or `f64`.
4. **Proportionality & `PORTING.md` handoff**:
   - Do **not** reimplement the source language's standard library runtime for exotic inputs that never occur in domain traffic—use `std` (`str::lines`, `trim`, `parse`) and document edge divergences; do not inflate the public API beyond the original surface + standard Rust traits (`Debug`, `Clone`, `Display`, `Error`, `FromStr`, `Default`); keep the original algorithm unless fixing a proven pathology (e.g., `O(n^2)` on realistic inputs). Sanity-check LOC (~1x C/C++, ~2–3x Python/JS).
   - Deliver a concise `PORTING.md`: **API mapping table**, **Test mapping**, **Deliberate differences**, **Preserved quirks**, and **Executed verification commands** (`cargo test`, `cargo clippy --all-targets -- -D warnings`, plus differential test runs where both runtimes exist).
