---
name: boltffi
description: "Implement and debug BoltFFI bindings from Rust to Swift, Kotlin, Java, C#, TypeScript/WASM, or Python, including exported APIs and platform packaging. Use when a project uses BoltFFI or the user asks to adopt it."
---

# BoltFFI

Rust FFI bindings across Swift/Kotlin/Java/C#/TS-WASM/Python ([overview](https://www.boltffi.dev/docs/overview)). Refs: [API design](references/api-design.md) | [Async, callbacks & streams](references/async-callbacks-streams.md) | [Packaging](references/packaging.md) | [Doc discrepancies](references/documentation-discrepancies.md) | [Doc map](references/documentation.md).

## 1. Non-Negotiable Boundary Rules

- Pin to installed `boltffi` crate + `boltffi_cli` (`Cargo.lock`, `boltffi.toml`, `boltffi --version/--help`); never upgrade deps just to match live docs or hand-patch generated wrappers (fix Rust/`boltffi.toml` and regenerate).
- **Copied `#[data]` vs retained `#[export] impl`**: `#[data]` copies values across FFI (`&mut self` on `#[data(impl)]` mutates in Swift, **returns an updated copy** in Kotlin/Java/C#/TS). Use **`#[export] impl`** (`Send + Sync`, `&self` + synchronized interior mutability—never `RefCell` alone) for stateful/resource-owning objects.
- **`#[export(single_threaded)]` trap**: **only disables safety checks**—does **not** serialize calls or dispatch to the main thread; requires an enforced host-side thread contract.
- **`try_from_ffi` panics**: failed `CustomFfiConvertible::try_from_ffi` **panics** (not a typed error); accept primitives/records and validate untrusted user input inside an exported `Result` / `#[error]` function.
- **Async & streams**: BoltFFI provides **no Tokio reactor** (`reqwest`/`tokio::fs` need an explicit runtime in context); cancellation is cooperative (use `Drop` cleanup). For `#[ffi_stream(item = T)] -> Arc<EventSubscription<T>>`: **(a)** cloning `Arc` **shares one buffer**—call `StreamProducer::subscribe()` per independent subscriber; **(b)** bounded buffers **drop new events when full** (raising capacity is not lossless); **(c)** TypeScript skips streams unless `typescript.async_streams` is enabled.

## 2. Packaging & Real-Consumer Verification

- Crate types: `staticlib` for Apple/JNI; **`cdylib` required for C#/Python** (preserve existing types; check pinned CLI before adding `boltffi::build::generate()`).
- Run `generate <lang>` or `pack apple|android|java|csharp|wasm|python` from `boltffi.toml` dir (avoid `pack all` unasked; `pack`/`release` never authorize publishing). Apple macOS slices require explicit **`include_macos = true`** and **never imply Mac Catalyst** (verify SwiftPM `ffi-only | bundled | split` layout).
- **Consumer proof**: `cargo test` alone is insufficient—compile and execute a minimal round-trip/error/lifetime/cancel call in **each target consumer language** (isolating failures along `Rust export -> codegen -> target compile -> link/pack -> load -> runtime`).
