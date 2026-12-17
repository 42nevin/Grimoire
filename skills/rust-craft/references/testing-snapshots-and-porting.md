# Rust Testing, Snapshot Conventions, and Cross-Language Porting

## 1. Boundary Test Helpers & Snapshot Discipline

1. **Single boundary driver (`#[track_caller] fn check(fixture: &str, expect: Expect)`)**: target stable subsystem/CLI boundaries so signature refactors touch 1 helper instead of hundreds of tests.
2. **Minimal raw fixtures**: strip unrelated imports/fields/stdlib (`minicore`-style stubs or isolated temp dirs); use unindented `r#"..."#` strings so byte/line offsets match directly.
3. **Per-scenario snapshots (`expect-test` / `insta`)**:
   - Match local module conventions and extend existing tests before adding duplicates.
   - **Never** loop distinct integration scenarios under `insta::allow_duplicates!`; give each scenario a named test function and dedicated full-output snapshot (with deterministic temp-path/port/timestamp filters, not brittle manual line-splitting).
   - **Layer-owned flags**: test `-q`/`--quiet`/`-v`/`--no-color` aliases and formatting in unit tests; add integration tests only for distinct end-to-end behavior. Review `UPDATE_EXPECT=1` / `cargo insta review` diffs hunk-by-hunk.
4. **Branch marks & anti-patterns**:
   - Pair subtle branches 1-to-1 with canonical tests (`cov_mark::hit!` / `check!`, never reused across multiple branches/tests).
   - **Ban `#[ignore]`**: on unfixed non-crashing bugs, assert current fallback output with `FIXME` so fixing flips the test while guarding against panics.
   - **Ban `#[should_panic]`** on input/domain validation (assert `None`/`Err(...)`; reserve `#[should_panic]` for library API contract-misuse guards). Use `#[tokio::test(start_paused = true)]` + mock `AsyncRead`/`AsyncWrite` builders for deterministic zero-sleep async timeout/protocol tests; run feature-gated tests, `cargo test --doc`, `cargo fuzz`, and `cargo miri test` where applicable.

## 2. Porting C/C++, Python, Go, or JS/TS to Idiomatic Rust

Port **observable behavior**, never source mechanics (`C-in-Rust` raw ptrs/out-params or `Python-in-Rust` `Box<dyn Any>` string dicts):

1. **Contract & quirk inventory**: record inputs, outputs, error cases, and subtle semantics (ordering, tie-breaks, whitespace/Unicode, integer bounds). Drop incidental source mechanics (`malloc`/`free`, `-1`/`NULL` sentinels, `&mut` out-params, fixed buffers unless truncation *is* the spec, mutable globals). **Preserve and flag** undocumented quirks rather than silently "fixing" them mid-port.
2. **Port tests first**: translate source tests 1-to-1 (or write characterization tests from the inventory) before writing production Rust.
3. **Construct mapping**:
   - **C/C++**: `malloc`/`destroy` → owned RAII + `Drop`; `NULL` → `Option<T>`; `errno`/out-params → `Result<T, DomainError>`; bitmasks → `bitflags`/options struct; `(T*, len)` → `&[T]`/`&mut [T]`; `0` `unsafe` unless crossing live FFI.
   - **Python**: exception hierarchy → domain error `enum` carrying fields; closed string tags → `enum` + `FromStr`/`Display`; record dicts → `struct`s; **observable `dict` insertion order → `IndexMap` or `Vec` (never `HashMap`!)**; unbounded `int` → sized int + `checked_*` math; verify `
`/Unicode parity.
   - **Go/JS/TS**: `(v, err)` / throws → `Result<T, E>`; `nil`/`null`/`undefined` → `Option<T>`; unions/duck types → `enum`/traits; JS `number` → explicit int or `f64`.
4. **Proportionality & `PORTING.md`**: use Rust `std` (`lines`, `trim`, `parse`) instead of reimplementing foreign runtimes for exotic unused cases; keep public surface minimal (`Debug`, `Clone`, `Display`, `Error`, `FromStr`, `Default`) and preserve algorithms unless fixing proven `O(n^2)` pathology (~1x C/C++ LOC, ~2–3x Python/JS). Deliver `PORTING.md`: **API map**, **Test map**, **Deliberate differences**, **Preserved quirks**, and **Executed verification commands**.
