# Rust Idioms, App-vs-Library API Design, and Lint Baseline

On-demand reference for `rust-craft` (synthesizing `rust-analyzer`, `astral-sh/uv`, and `BeautifulRust` digests of Rust API Guidelines, Effective Rust, Google Rust Style Guide, Microsoft Pragmatic Rust Guidelines, Rust Design Patterns, and Bevy ECS exceptions).

## 1. Reconciling Workspace/Application Crates vs. Published Libraries

Upstream Rust guides disagree only when library rules are applied blindly to internal crates or vice versa. Resolve every conflict by crate boundary:

| Decision Axis | Workspace-Internal / Application Crate (`rust-analyzer`, `uv`) | Published External Library Crate (Rust API Guidelines, Effective Rust) |
| --- | --- | --- |
| **Parameter polymorphism** | Concrete `&Path`, `&str`, `&[T]` to prevent per-crate monomorphization compile-time bloat; wrap `impl FnMut()` in a 1-line shim calling `fn inner(f: &mut dyn FnMut())` | `impl AsRef<Path>` / `impl IntoIterator<Item = T>` where caller ergonomics outweigh monomorphization on hot entrypoints (never on struct fields) |
| **Struct field visibility** | Public fields on passive invariant-free POD/view-model structs; private fields + borrowed getters (`fn name(&self) -> &str`, `Option<&str>`, **never** setters) when invariants exist | Private fields by default; `#[non_exhaustive]` on public structs/enums that may gain fields/variants; builders (`Foo::builder() -> FooBuilder`, `build() -> Result<Foo, E>`) past 2 optional args |
| **Zero-arg construction** | `#[derive(Default)]` (or manual `Default`) preferred over boilerplate `new()`; never invent dummy `Default` states when no valid empty state exists | Provide both `new()` and `Default` (one delegating to the other) whenever a sensible default exists |
| **Return collections** | Concrete `Vec<T>` or caller-supplied `&mut FxHashSet<T>` / `&mut Vec<u8>` accumulators | Return `impl Iterator<Item = T>` (internal) or dedicated named iterator newtypes (`Iter`, `Keys`) rather than collecting just to return |
| **Error types** | Single `anyhow::Result` / `eyre::Result` with `.context("action")` or focused `pub(crate)` enums | Domain-scoped `std::error::Error + Display + Send + Sync + 'static` (`VerbObjectError` naming, `source()` chaining, no `anyhow` / `String` / `Box<dyn Error>`) |
| **Re-exports & item order** | Avoid `pub use` re-exports (keep one import path; `use crate::...` over `super::`); put public entrypoints & top-down parent types at top of file, private helpers below | Re-export public surface intentionally at crate root without globs; re-export any third-party crate whose types appear in public signatures |

## 2. Borrow-Checker, Ownership & Naming Tactics

1. **Borrow-checker ladder (before `.clone()`)**:
   - Shorten mutable borrows with lexical blocks `{ ... }` or bind temporaries to a named `let`.
   - Extract values across enum state transitions with `std::mem::take`, `std::mem::replace`, or `Option::take`.
   - Split monolithic structs into sub-structs (`state.index` vs `state.arena`) so methods don't borrow the whole `self`, or pass disjoint fields to private associated helpers.
   - Store arena/vector indices (`u32` newtype IDs) instead of self-referential `&'a T` graphs.
2. **Cost-signaling naming (`C-CONV`) & hygiene**:
   - `as_foo(&self) -> &Foo` (`O(1)` borrow-to-borrow) | `to_foo(&self) -> Foo` (allocating/converting) | `into_foo(self) -> Foo` (consuming ownership transfer; return consumed payload inside `Err` on fallible conversions).
   - Pair `len(&self)` with `is_empty(&self)`; avoid weasel suffixes (`Manager`, `Service`, `Helper`, `Util`) and module stuttering (`user::Id`, not `user::UserId`); use full descriptive variable names (`requires_python`, not `rp`) and standard mangled identifiers (`krate`, `ty`, `func`, `strukt`) instead of `r#type`.
   - Ordering comparisons along the real line (`lo <= x && x <= hi`); named local booleans over multi-line `match` guards; `format!("{a}: {b}")` or `write!(buf, ...)` over `+` string concatenation.

## 3. Drop-In `[workspace.lints]` & `clippy.toml` Baseline

Configure once in root `Cargo.toml` (`[workspace.lints]`, inherited via `[lints] workspace = true`) with `rust-version >= "1.81"`, enforcing `-D warnings` in CI rather than `#![deny(warnings)]` in source:

```toml
[workspace.lints.rust]
unsafe_op_in_unsafe_fn = "warn"
missing_debug_implementations = "warn"
unreachable_pub = "warn"
rust_2018_idioms = { level = "warn", priority = -1 }
# Libraries add: missing_docs = "warn"

[workspace.lints.clippy]
all = { level = "warn", priority = -1 }
pedantic = { level = "warn", priority = -1 }
unwrap_used = "warn"
panic_in_result_fn = "warn"
missing_assert_message = "warn"
allow_attributes = "warn"
allow_attributes_without_reason = "warn"
undocumented_unsafe_blocks = "warn"
multiple_unsafe_ops_per_block = "warn"
fn_params_excessive_bools = "warn"
struct_excessive_bools = "warn"
clone_on_ref_ptr = "warn"
redundant_clone = "warn"
rc_buffer = "warn"
string_add = "warn"
wildcard_imports = "warn"
dbg_macro = "warn"
todo = "warn"
as_conversions = "warn"
cast_possible_truncation = "warn"
cast_sign_loss = "warn"
# Noise / deliberate-style overrides:
module_name_repetitions = "allow"
must_use_candidate = "allow"
module_inception = "allow"
enum_glob_use = "allow"
# Libraries add: exhaustive_enums = "warn", missing_errors_doc = "warn", missing_panics_doc = "warn", print_stdout = "warn", print_stderr = "warn"
```

Companion `clippy.toml`: `max-fn-params-bools = 0`, `allow-unwrap-in-tests = true`, `allow-print-in-tests = true`.

## 4. Framework Convention Override: Bevy ECS (`bevy` / `bevy_ecs`)

When a crate depends on `bevy` or `bevy_ecs`, **do not** apply generic signature lints that break Bevy's dependency-injected system scheduler:
- **Preserve**: by-value system parameters (`Res<Time>`, `ResMut<Assets<_>>`, `Query<...>`, `Commands`), `use bevy::prelude::*;`, public fields on plain-data `#[derive(Component)]` structs, and `clippy::type_complexity` / `clippy::too_many_arguments` / `clippy::needless_pass_by_value` allows on system functions.
- **Audit for compile-clean ECS runtime bugs instead**:
  1. **Conflicting mutable queries (`B0001` first-frame panic)**: two `Query` params in one system that can access `&mut T` (or `&mut T` + `&T`) on the same entity without `Without<Marker>` or `ParamSet`.
  2. **Unordered cross-system data hazards**: System B reading state mutated by System A without `.chain()` or `.after(A)`.
  3. **Deferred `Commands` read-before-apply**: expecting `commands.spawn(...)` / `insert(...)` to be visible to queries in the same schedule step before command buffers flush.
  4. **Panicking `.single()` / `.unwrap()` on dynamic entity sets**: crashes as soon as `0` or `>= 2` entities match (use `iter()` or `get_single()`).
