---
name: boltffi
description: Implement and debug BoltFFI bindings from Rust to Swift, Kotlin, Java, C#, TypeScript/WASM, or Python, including exported APIs and platform packaging. Use when a project uses BoltFFI or the user asks to adopt it.
---

# BoltFFI

Build and debug Rust FFI bindings via [BoltFFI](https://www.boltffi.dev/docs/overview) (docs reviewed 2026-09-08). Load only the reference needed:
- Signatures, records, classes, constants, errors, custom types: [API design](references/api-design.md)
- Futures, callbacks, streams, cancellation: [Async, callbacks, and streams](references/async-callbacks-streams.md)
- Setup, `boltffi.toml`, platform packaging: [Packaging](references/packaging.md)
- Conflicting docs examples: [Documentation discrepancies](references/documentation-discrepancies.md)
- Page URLs & version lookup: [Documentation map](references/documentation.md)

## 1. Contract & Boundary Rules (Non-Negotiable)

- Inspect `Cargo.toml`, `Cargo.lock`, `boltffi.toml`, existing exports, generated outputs, and `boltffi --version` / `--help`. Match pinned crate/CLI versions (never upgrade deps just to match live docs); preserve unrelated FFI systems unless migration is requested.
- **Values vs retained classes**: `#[data]` copies value structs/enums across FFI; `#[data(impl)]` `&mut self` mutates in Swift but **returns an updated copy** in Kotlin/Java/C#/TS. Use **`#[export] impl`** for stateful/resource-owning classes (retaining Rust identity). Default exported classes require `Send + Sync` with `&self` + thread-safe interior synchronization (`RefCell` alone is not thread-safe).
- **`#[export(single_threaded)]` trap**: removes safety checks **only**—it does **not** serialize calls or dispatch them to the main thread; use only with an explicitly enforced host-side thread contract.
- **Custom conversions (`try_from_ffi`)**: failed `CustomFfiConvertible::try_from_ffi` **panics** (not a recoverable error). For invalid user input, accept primitives/records and validate in an exported function returning `Result` (or `#[error]`).
- **Async & streams**: BoltFFI supplies **no Tokio reactor** (runtime-dependent I/O like `reqwest`/`tokio::fs` requires an explicit runtime available); cancellation is cooperative (use drop-based cleanup). For `#[ffi_stream(item = T)]` returning `Arc<EventSubscription<T>>`: cloning `Arc` **shares one buffer**—call `StreamProducer::subscribe()` per independent subscriber; bounded buffers **drop new events when full** (increasing capacity is not lossless); TypeScript skips stream methods unless `typescript.async_streams` is enabled.
- **Regenerate, don't hand-patch**: fix Rust exports or `boltffi.toml` and regenerate; never hand-patch generated wrappers as a durable fix. Use BoltFFI macro syntax (not UniFFI/wasm-bindgen).

## 2. Generate, Package & Validate Consumer

- Crate `boltffi` + CLI `boltffi_cli`. Crate types: `staticlib` for Apple/JNI; **`cdylib`** required for C#/Python (preserve existing types). Verify pinned version before adding `boltffi::build::generate()` build scripts.
- Run from `boltffi.toml` dir: `generate <lang>` when project owns layout; `pack apple|android|java|csharp|wasm|python` to assemble packages. Avoid `pack all` unless all enabled targets are requested; `pack`/`release` never authorize registry/hosted publishing.
- Apple requires explicit `include_macos = true` for macOS slices and **never implies Mac Catalyst**; confirm SwiftPM layout (`ffi-only` | `bundled` | `split`).
- **Validate the real consumer**: compile Rust, regenerate/package the target, then **compile and run a minimal call in each consuming language** (round-trip, errors, lifetimes, cancellation). Rust-only `cargo test` does not prove bindings link or load. Isolate failing stage first (Rust export → codegen → target compile → link/package → native load → runtime) and report any untested platform.
