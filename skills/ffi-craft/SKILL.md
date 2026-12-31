---
name: ffi-craft
description: "Design, implement, audit, and package hand-written C ABI and generated FFI bindings across Rust, C/C++, Swift, Kotlin/Java, C#, TypeScript/Wasm, and Python, including BoltFFI. Use on any cross-language ABI or foreign boundary; not for single-language native refactors."
---

# FFI Craft

Generic hand-written C ABI and generated FFI boundaries across Rust, C/C++, Swift, Kotlin/Java, C#, JS/Wasm, and Python. Refs: [Target boundaries](references/target-boundaries.md) | [BoltFFI appendix](references/boltffi-appendix.md) (load only when using BoltFFI). Companions: `implementation-craft`, `rust-craft`, `cpp-craft`, `swift-craft`, `typescript-craft`, `python-craft`.

## 1. Boundary Architecture, Ownership & Lifetimes

- **Thin firewall**: keep core APIs in idiomatic native types behind thin `ffi_`/`wasm_` export and import adapters taking checked spans/slices (`// SAFETY:` on remaining `unsafe`/`UNSAFE_BUFFERS`).
- **Ownership & allocating-side free**: expose stateful resources as opaque handles with RAII deleters (`Drop`, C++ deleter, Swift `Unmanaged`, C# `SafeHandle`/`IDisposable`, Python/JVM explicit close). Always free memory on the **allocating side** and pair every raw ownership transfer (`into_raw`/retain) 1-to-1 with reclamation.
- **Buffer & callback lifetimes**: never retain borrowed pointers, slices, or Wasm heap views past call return; copy borrowed and shared-memory buffers synchronously before return or parsing. Manage callback context lifetimes explicitly and break host↔native reference cycles.

## 2. ABI Layout, Padding & String Marshaling

- **Layout & discriminants**: use stable C layouts (`#[repr(C)]`/`#[repr(transparent)]`/`#[repr(C, packed)]`—never bare `#[repr(packed)]`), fixed-width integers, and explicit endianness; `{}`-zero struct padding before wire/IPC writes. Validate every incoming `bool` or enum discriminant (`TryFrom`/range check, never unchecked `transmute`).
- **Strings, NULs & bounds**: pass explicit encodings (`UTF-8`/`UTF-16`/`UTF-32`) and code-unit lengths (never assume `wchar_t` width—4B on Linux/macOS/Emscripten vs. 2B on Windows/JS; forbid `-fshort-wchar` mismatch against 32-bit SDK `libc++`/Embind). Preserve embedded NULs (`(ptr, len)` over NUL-terminated when binary/NULs are possible; bind `CString` before `.as_ptr()`), distinguish `null`/`undefined` absence from empty `""`, and validate pointer+length/span bounds via overflow-safe subtraction.

## 3. Error & Panic Containment (Both Directions)

- **Zero cross-ABI unwinding**: never let a Rust panic, C++ exception, ObjC `NSException`, or JS/host throw cross any export or import boundary. Catch native failures in every export shim (`catch_unwind` / `noexcept try/catch` / ObjC `@try/@catch`) and host throws in every import/callback shim, returning structured status/error codes (with clear allocating-side free for error strings). Never rely on `panic=abort` or foreign unwinding.

## 4. Concurrency, Callbacks, Reentrancy & Async

- **Thread affinity & synchronization**: stateful cross-thread handles require `Send + Sync` / synchronized interior mutability (`Mutex`/`RwLock`—never unsynchronized `RefCell`). Suppressing safety checks (`single_threaded`, `@unchecked Sendable`) does **not** serialize calls or dispatch onto the UI/main thread—enforce the host thread contract explicitly.
- **Reentrancy, runtimes & streams**: assume foreign callbacks may reenter (release locks before calling foreign code). Keep async runtime ownership explicit (never assume a binding supplies a Tokio reactor), wire cooperative cancellation with `Drop` cleanup, keep stream subscriptions independent (subscribe per consumer; document bounded-buffer drop/backpressure and explicit unsubscribe), and retain strong handle/`Worker` refs across async initialization.

## 5. Packaging, Generator Discipline & Consumer Proof

- **Generators & artifacts**: pin generator/CLI versions and never hand-patch generated wrappers (fix source/config and regenerate). Preserve per-target crate/artifact types (`staticlib` vs. `cdylib` for C#/Python; intact `.mjs`/`.worker.js`/`.wasm`), validate all packaging inputs upfront before writing outputs, and never treat `pack`/`release` as publish authorization.
- **Real-consumer proof**: native-only tests (`cargo test`/C++ unit tests) are insufficient—compile and execute round-trip, malformed/error, lifetime/free, and cancellation/reentrancy calls in **each actual target consumer language** (`export -> codegen -> target compile -> link/pack -> load -> runtime`). Report only executed OS/arch/engine targets (`untested` otherwise).

## 6. BoltFFI Mandatory Stops (BoltFFI Projects Only)

Load [references/boltffi-appendix.md](references/boltffi-appendix.md) for full tables, config keys, discrepancies, and doc slugs:
- Pin installed `boltffi` crate + `boltffi_cli` (`Cargo.lock`, `boltffi.toml`, `boltffi --version/--help`); never upgrade deps to chase live docs or hand-patch wrappers.
- **Copied `#[data]` vs. retained `#[export] impl`**: `#[data]` copies values (`&mut self` on `#[data(impl)]` mutates in Swift, **returns an updated copy** in Kotlin/Java/C#/TS); use retained `#[export] impl` (`Send + Sync`, `&self` + interior sync—never `RefCell` alone) for stateful objects.
- **`#[export(single_threaded)]`** only disables safety checks (no serialization or main-thread dispatch); **`CustomFfiConvertible::try_from_ffi`** failure **panics** (not a typed error—accept primitives/records and validate untrusted user inputs inside an exported `Result` / `#[error]` function).
- **Async & streams**: BoltFFI supplies **no Tokio reactor** (`reqwest`/`tokio::fs` need an explicit runtime); cancellation is cooperative (`Drop`). For `#[ffi_stream(item = T)] -> Arc<EventSubscription<T>>`: cloning `Arc` shares one buffer (call `StreamProducer::subscribe()` per subscriber), bounded buffers **drop new events when full** (not lossless), and TypeScript skips streams unless `typescript.async_streams = true`.
- **Packaging**: `staticlib` Apple/JNI, **`cdylib` required for C#/Python** (preserve existing types; check pinned CLI before adding `boltffi::build::generate()`); run targeted `generate <lang>` or `pack apple|android|java|csharp|wasm|python` from the `boltffi.toml` dir (avoid unasked `pack all`; `pack`/`release` never authorize publishing); Apple macOS requires **`include_macos = true`** and **never implies Mac Catalyst** (verify SwiftPM `ffi-only | bundled | split`).
