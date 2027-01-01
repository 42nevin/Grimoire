---
name: ffi-craft
description: "Design, implement, audit, and package hand-written C ABI and generated FFI bindings across Rust, C/C++, Swift, Kotlin/Java, C#, TypeScript/Wasm, and Python, including BoltFFI. Use on any cross-language ABI or foreign boundary; not for single-language native refactors."
---

# FFI Craft

Refs: [Target boundaries](references/target-boundaries.md) | [BoltFFI appendix](references/boltffi-appendix.md) (**BoltFFI only**). Companions: `implementation-craft`, `rust-craft`, `cpp-craft`, `swift-craft`, `typescript-craft`, `python-craft`.

## 1. Two-Way Firewall, Ownership & Strings

- **Thin shims & ownership**: never export core native functions directly via `extern "C"` or `EMSCRIPTEN_BINDINGS`—pair dual-export surfaces behind thin `ffi_`/`wasm_` export/import shims. Expose stateful resources as opaque handles with **RAII deleters** (`Drop`/custom-deleter smart pointers/host disposables), pair raw transfers (`into_raw`/retain) 1:1 with reclaim, manage callback-context lifetimes explicitly, and always free handles, buffers, and error strings on the **allocating side**.
- **Borrowed views & UTF marshaling**: copy/decode borrowed pointers and shared-memory/Wasm views synchronously before returning or parsing (never retain JS typed-array views or Swift scoped pointers across return/async ticks); guard span bounds against unsigned underflow (`offset > size || len > size - offset`). Marshal strings synchronously inside thin boundary wrappers with explicit **`UTF-8`/`UTF-16`/`UTF-32`** encodings and code-unit lengths `(ptr, len)` (preserving embedded NULs and separating `null`/`undefined` from `""`); never assume `wchar_t` width (4B Linux/macOS/Emscripten vs. 2B Windows/JS) and **forbid `-fshort-wchar`** vs. 32-bit SDK `libc++`/Embind.
- **Layout & validity**: use stable C layouts (`#[repr(C)]`/`#[repr(transparent)]`/`#[repr(C, packed)]`—never bare `#[repr(packed)]`), fixed-width integers, explicit endianness, and explicit `memset`/field serialization for wire/IPC padding (never rely on aggregate `{}` init alone to zero padding bytes); validate incoming `bool`/`char`/enum discriminants (`TryFrom`).

## 2. Unwind Containment, Concurrency & Async

- **Zero cross-ABI unwinding (both ways)**: **ban all four unwind/throw sources** across every export and imported host callback—**Rust panics** (`catch_unwind`), **C++ exceptions** (`noexcept try/catch`), **ObjC `NSException`s** (`@try/@catch` on Apple/Swift bridges), and **JS/host throws** (host `try/catch`)—returning structured error codes.
- **Threads, Worker confinement, reentrancy & async**: **confine Wasm/JS FFI handles strictly to their owning Web Worker** (never share handles across Workers or the main thread). Native cross-thread handles require `Send + Sync` / synchronized interior mutability (`Mutex`/`RwLock`—never unsynchronized `RefCell`); check-suppression (`single_threaded`, `@unchecked Sendable`) never serializes calls or dispatches to main/UI thread—enforce host thread/actor affinity explicitly. Release locks before foreign callbacks (reentrancy), break host↔native ref cycles, keep async runtime ownership explicit (never assume a binding supplies a Tokio reactor), wire cooperative cancellation with `Drop` cleanup (post-await code may never run), and retain strong handle/`Worker` refs across async initialization.

## 3. Packaging, Generators & Real-Consumer Proof

- **Generators & artifacts**: pin generator/CLI versions; fix source/config and regenerate rather than hand-patching wrappers. Validate packaging inputs upfront before writing outputs, preserve per-target crate types (`staticlib` Apple/JNI; **`cdylib` required for C#/Python**) and byte-identical `.mjs`/`.worker.js`/`.wasm` (SHA-256). `pack`/`release` never authorize publishing.
- **Consumer proof**: `cargo test`/C++ tests and `.pyi`/headers never prove FFI—compile and execute round-trip, malformed/error, handle lifetime/disposal (`Unmanaged`, `AutoCloseable`/JNI attach-detach, `SafeHandle`/`IDisposable`, clean-venv Python `cdylib`, Worker Wasm), and cancel/reentrancy checks in **each target consumer language**; report unexecuted OS/arch/engine targets as `untested`.

## 4. BoltFFI Mandatory Stops (BoltFFI Only)

Load [BoltFFI appendix](references/boltffi-appendix.md) for mappings, lifecycle, keys, discrepancies, and doc slugs:
- Pin `boltffi` + `boltffi_cli` (`Cargo.lock`, `boltffi.toml`, `boltffi --version/--help`); never upgrade deps to chase live docs.
- **`#[data]` vs. `#[export] impl`**: `#[data]` copies values (`#[data(impl)]` `&mut self` mutates in Swift, **returns an updated copy** in Kotlin/Java/C#/TS—never mutates a shared Rust object); use retained `#[export] impl` (`Send + Sync`, `&self` + interior sync—never `RefCell` alone) for stateful objects.
- **`#[export(single_threaded)]` & `try_from_ffi`**: `#[export(single_threaded)]` (on class `struct`/`enum`, not `impl`) **only disables safety checks** (no serialization or main-thread dispatch). `CustomFfiConvertible::try_from_ffi` failure **panics**—accept primitives/records and validate untrusted input inside an exported `Result` / `#[error]` fn.
- **Async & streams**: BoltFFI supplies **no Tokio reactor** (`reqwest`/`tokio::fs` need an active Tokio runtime); cancellation is cooperative (`Drop` guards—post-await code may not run). On `#[ffi_stream(item = T)] -> Arc<EventSubscription<T>>`: `Arc::clone` shares one buffer (call **`StreamProducer::subscribe()`** per subscriber), bounded buffers **drop new events when full** (larger capacity != lossless), and TS skips streams unless `typescript.async_streams` is enabled (`experimental = ["typescript.async_streams"]` or `--experimental`).
- **Packaging**: keep `staticlib` (Apple/JNI) + **`cdylib` (C#/Python)**; run targeted `generate <lang>` or `pack apple|android|java|csharp|wasm|python` from the `boltffi.toml` dir (avoid unasked `pack all`/`release`; neither authorizes publish); Apple macOS requires **`include_macos = true`** and **never implies Mac Catalyst**.
