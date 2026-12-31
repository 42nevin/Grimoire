# BoltFFI Appendix (On-Demand — BoltFFI Projects Only)

Load only when a project uses `boltffi` / `boltffi_cli` ([overview](https://www.boltffi.dev/docs/overview)). See §4 for observed documentation discrepancies and [BOLTFFI_TOML_SPEC.md](https://github.com/boltffi/boltffi/blob/main/BOLTFFI_TOML_SPEC.md).

## 1. Exported API Design

- **Surfaces**: `#[data]` struct/enum (copied value) | `#[data(impl)] impl T` (`&mut self` mutates in Swift, returns updated copy in Kotlin/Java/C#/TS) | `#[export] impl T` (retained Rust object: `Send + Sync`, `&self` + mutex/RwLock; `#[export(single_threaded)]` strips checks without serializing/dispatching) | `#[export] pub fn` | `#[error]` struct/enum (`Result<T, String|&'static str>` also valid; Java/C# wrap structured errors/`BoltException`).
- **Signatures & types**: borrow `&str`/slices in, return owned `String`/`Vec<T>`; `Option<T>` = nullable, `Result<T, E>` = fallible; nested `Vec` ok, **exported generics unsupported**, sets → `Vec`, `#[skip]` hides methods, `#[boltffi::default(...)]` = ctor convenience only.
- **Mappings** (verify language tab): Bytes → `Data | ByteArray | byte[] | Uint8Array`; `Duration` → Swift/Python `sec` float, JVM `Duration`, TS `{secs, nanos}`, C# `long` (check unit); `SystemTime` → `Date | Instant | epoch float`.
- **Custom types & constants**: external `custom_type!`, local `#[custom_ffi] impl CustomFfiConvertible` (**`try_from_ffi` failure panics**—accept primitives/records and validate untrusted inputs inside exported `Result` / `#[error]` functions). Constants: global `#[export]` or associated in `impl` (non-literals emit native accessors requiring library load).

## 2. Async, Callbacks, and Streams

- **Futures (`#[export] pub async fn`)**: bindings poll Rust futures with **no built-in Tokio reactor** (provide explicit runtime for `tokio::fs`/`reqwest`). Surfaces: Swift `async`, Kotlin `suspend`, C# `Task`, TS `Promise`, Java 8 `CompletableFuture` vs Java 21 virtual-thread blocking (`min_version`). Cancellation is cooperative (sets flag + wakes continuation; post-await code may not run → use `Drop` guards). Internals: atomic continuation wake + mutex-guarded poll/result (`entry -> poll -> MaybeReady|Ready -> complete -> free`).
- **Callbacks**: `impl Fn|FnMut|FnOnce` (sync, non-escaping) | `#[export]` trait (`Box<dyn T>` / `Arc<dyn T>`; no generics/assoc types, default impls ignored; watch Rust↔foreign reference cycles) | `#[async_trait]` above `#[export]` (`Send + Sync` for cross-thread; no auto UI-thread marshaling).
- **Streams (`#[ffi_stream(item = T)] -> Arc<EventSubscription<T>>`)**: modes `async|callback|batch`; Swift `AsyncStream`, Kotlin `Flow`, Java `StreamSubscription`, C# `IAsyncEnumerable`, TS `AsyncIterable` (**skipped unless `typescript.async_streams = true`**). `Arc::clone` shares one buffer—call **`StreamProducer::subscribe()`** per independent consumer. Bounded buffers **drop new events when full** (never lossless without explicit flow control); `unsubscribe()` closes stream.

## 3. Setup, Configuration, and Packaging

- **Pipeline**: match pinned `boltffi` + `boltffi_cli` (`staticlib` Apple/JNI; **`cdylib` C#/Python**; preserve existing types). `boltffi check` (read-only) vs `check --fix` (installs targets). Run `generate <lang>` | `pack <platform>` | `release` from the `./boltffi.toml` dir (+ optional `--overlay`; root-relative paths except SwiftPM `wrapper_sources`; none authorize publishing).
- **Apple** (`pack apple --release`): XCFramework + SwiftPM (`ffi-only | bundled | split`). Defaults to iOS + Sim; **macOS requires `include_macos = true`** (`deployment_target` = iOS only; macOS slices never imply Catalyst; symbols need `[profile.release] debug = true`).
- **Android & Java**: Kotlin + `jniLibs/<abi>/`; Java `min_version` `8|16|17|21`, `[targets.java.jvm].host_targets` (omit Cargo `--target` and `--no-build`; test JNI load).
- **C# (`cdylib`)**: `runtime_identifiers` (not Cargo `--target`), `namespace`, `package_id`, `target_framework`; test native load + `IDisposable`/cancel.
- **TS/WASM**: `[targets.wasm.npm]` (`bundler|web|nodejs`); inspect generated `init`/`initialized` export & await readiness; match `wasm-opt` features; set `typescript.async_streams`.
- **Python (`cdylib`)**: current-host wheel (`module_name` vs dist name, `interpreters`/`--python`); install in clean venv and execute a real native call (`.pyi` alone != working wheel).
- **Experimental KMP** (`generate|pack kmp`): common + JVM/Android only (no Kotlin/Native Apple); never ship `preview_prune_unsupported = true` output as full API.

## 4. Documentation Discrepancies (Observed 2026-09-08)

Verify against pinned `boltffi --help`, crate source, or a minimal consumer build:
- **Build script**: `Installation`/`Quick Start` add `boltffi::build::generate()`, `Getting Started`/`Tutorial` omit it → check pinned version first.
- **CLI target names**: `Quick Start` shows `pack ios`, `Packaging` uses `apple` → check `boltffi --help`.
- **Crate types**: intro uses `staticlib`, C#/Python require `cdylib` → keep per-target types.
- **Class `&mut self`**: `Types` shows class `&mut self`, `Classes` rejects it → use `&self` + interior sync on `#[export] impl`.
- **String errors & callback traits**: `Errors` allows `Result<T, String|&'static str>` alongside `#[error]`; `Callbacks` allows `Box`/`Arc<dyn ExportedTrait>` despite general `dyn` ban.
- **Stream subscribers**: `Streaming` example clones one `Arc<EventSubscription>` (shares buffer) → use `StreamProducer::subscribe()` per consumer.
- **Java `--no-build` / WASM init / Catalyst / Async lock**: Java rejects `--no-build`; inspect generated WASM `init` vs `initialized`; macOS slices never imply Catalyst; async execution/result uses a mutex (not purely lock-free); Tutorial counter needs atomic CAS/lock and explicit Tokio runtime for Tokio I/O.

## 5. Official Documentation Map

Base: `https://www.boltffi.dev/docs/<slug>` (append `.md` for raw Markdown, e.g. `classes.md`; select exact target-language tab; fallback: [`boltffi/boltffi` `docs/src/content/docs`](https://github.com/boltffi/boltffi/tree/main/docs/src/content/docs) at pinned tag).

- **Onboarding**: `overview`, `getting-started`, `installation` *(unlisted)*, `quick-start` *(unlisted)*, `tutorial`
- **API surfaces**: `types`, `records`, `classes`, `functions`, `constants`, `errors`, `custom-types`
- **Async & events**: `async`, `async-internals` *(unlisted)*, `callbacks`, `streaming`
- **Build & config**: `packaging`, `configuration`, `experimental`, [`BOLTFFI_TOML_SPEC.md`](https://github.com/boltffi/boltffi/blob/main/BOLTFFI_TOML_SPEC.md), [`docs.rs/boltffi`](https://docs.rs/boltffi/latest/boltffi/)
