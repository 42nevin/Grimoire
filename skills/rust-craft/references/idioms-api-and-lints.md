# Rust Idioms, App-vs-Library API Design, and Lint Baseline

## 1. Workspace/Application Crates vs. Published Libraries

Examples for new APIs, subject to project conventions, SemVer and measured needs. Preserve valid Boolean data; name opaque modes.

| Axis | Workspace-Internal / Application Crate | Published External Library Crate |
| --- | --- | --- |
| **Params** | Concrete `&Path`, `&str`, `&[T]` (curbs monomorphization bloat); 1-line generic shim → `fn inner(f: &mut dyn FnMut())` | `impl AsRef<Path>` / `impl IntoIterator` on ergonomic hot entrypoints (never on struct fields) |
| **Fields** | `pub` on invariant-free PODs; private + borrowed getters (`fn name(&self) -> &str`, **zero** setters) when invariants exist | Private by default; `#[non_exhaustive]` on evolving structs/enums; builder (`Foo::builder()`) past 2 optional args |
| **Zero-arg init** | `Default` over boilerplate `new()` (never invent invalid dummy `Default`) | Provide both `new()` and `Default` when a valid empty state exists |
| **Collections** | Concrete `Vec<T>` or caller `&mut FxHashSet<T>` / `&mut Vec<u8>` accumulators | Return `impl Iterator<Item = T>` or named iterator newtypes (`Iter`, `Keys`) |
| **Errors** | `anyhow::Result` / `eyre::Result` + `.context("action")` or narrow `pub(crate)` enums | Domain `Error + Display + Send + Sync + 'static` (`VerbObjectError`, `source()`, no `anyhow`/`String`/`Box<dyn Error>`) |
| **Exports & order** | Skip `pub use` re-exports (`use crate::...` over `super::`); public entrypoints/types top-down above private helpers | Explicit root re-exports (no globs); re-export 3rd-party crates appearing in public signatures |

## 2. Borrow-Checker & Naming Conventions

- **Before `.clone()`**: shorten `&mut` via `{ ... }` or `let`; move via `mem::take`/`replace`/`Option::take`; split structs (`state.index` vs `state.arena`) or pass disjoint fields to associated helpers; use `u32` newtype arena indices instead of self-referential `&'a T`.
- **Naming (`C-CONV`)**: `as_foo(&self) -> &Foo` (free borrow) | `to_foo(&self) -> Foo` (allocating/converting) | `into_foo(self) -> Foo` (consuming; return consumed input in `Err` on failure). Pair `len` + `is_empty`; drop `Manager`/`Service`/`Helper`/`Util` and module stuttering (`user::Id`, not `user::UserId`); full names (`requires_python`, `krate`/`ty`/`func`/`strukt` over `r#type`); real-line bounds (`lo <= x && x <= hi`); `format!`/`write!` over `+`.

## 3. `[workspace.lints]` & `clippy.toml` Baseline

Optional opt-in policy for new setups (never auto-edit target configs): tailor [Cargo lints](../assets/cargo-lints.toml) and [Clippy settings](../assets/clippy.toml) to MSRV and project conventions, then opt workspace members in via `[lints] workspace = true`.

- **Mechanical coverage already in Clippy / bundled assets**: `unsafe_op_in_unsafe_fn`, `undocumented_unsafe_blocks`, `multiple_unsafe_ops_per_block`, `allow_attributes` / `allow_attributes_without_reason`, `clippy::repr_packed_without_abi` (catches bare `#[repr(packed)]`), and `clippy::transmute_int_to_bool`.
- **Published-library additions**: add `missing_docs`, `exhaustive_enums`, `missing_errors_doc`, `missing_panics_doc`, `print_stdout`, `print_stderr = "warn"`.
- **Test overrides & judgment**: `clippy.toml` can allow unwraps or printing in tests. A parameter count is not proof of ambiguity; avoid zero-Boolean limits. If `cargo`/`clippy` is unavailable, report the lint gate as blocked—never claim clean.

## 4. Bevy ECS Override (`bevy` / `bevy_ecs`)

Do not apply generic signature lints that break Bevy's DI scheduler:
- **Preserve**: by-value system params (`Res<T>`, `ResMut<T>`, `Query<...>`, `Commands`), `use bevy::prelude::*;`, `pub` fields on POD `#[derive(Component)]`, and targeted `type_complexity` / `too_many_arguments` / `needless_pass_by_value` allows on systems.
- **Audit compile-clean ECS runtime bugs**: (1) `B0001` conflicting `&mut T` (or `&mut T` + `&T`) queries without `Without<M>` or `ParamSet`; (2) unordered cross-system read-after-write without `.chain()`/`.after(A)`; (3) reading deferred `Commands` spawns/inserts before buffer flush; (4) `.single().unwrap()` panics when zero or multiple entities match. Handle the `Result` or iterate if any count is valid.
