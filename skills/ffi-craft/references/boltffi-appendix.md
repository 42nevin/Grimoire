# BoltFFI Appendix (On-Demand — BoltFFI Only)

Load only for `boltffi` / `boltffi_cli` ([overview](https://www.boltffi.dev/docs/overview), [BOLTFFI_TOML_SPEC.md](https://github.com/boltffi/boltffi/blob/main/BOLTFFI_TOML_SPEC.md)). Mandatory stops: [SKILL.md](../SKILL.md#4-boltffi-mandatory-stops-boltffi-only).

## 1. API Surfaces & Type Mappings

- **Attributes & setup**: `boltffi::scaffolding!()` once in `src/lib.rs`. Surfaces: `#[data]`, `#[data(impl)]`, `#[export]` / `#[export(single_threaded)]` on class `struct`/`enum` + bare `#[export] impl`, `#[export] pub fn`, `#[error]` struct/enum (`Result<T, String | &'static str>` valid; Java/C# wrap `BoltException`), `#[skip]`, `#[boltffi::default(...)]` (ctor only).
- **Signatures, customs & constants**: borrow `&str`/`&[T]` in, return owned `String`/`Vec<T>`; `Option<T>` nullable, `Result<T, E>` fallible; nested `Vec` ok, **no exported generics**, sets → `Vec`. Builtins `Duration`, `SystemTime`, `Uuid`, `Url` match by name (avoid colliding `#[data]` names). External `custom_type!`, local `#[custom_ffi] impl CustomFfiConvertible`. Constants: standalone global `#[export] pub const` (module/class scope) vs. associated `pub const` in exported `impl` blocks (owner-type scope); simple literals emit inline, while non-literal/data constants emit native accessors requiring library load.
- **Type map**: `Vec<u8>` → Swift `Data`, Kotlin `ByteArray`, Java/C# `byte[]`, TS `Uint8Array`, Python `bytes`, C `*BytesView/*Bytes` | `Duration` → Swift `TimeInterval`/Python `float` (s), Kotlin/Java `Duration`, C# `long` *(check unit)*, TS `{ secs: bigint, nanos: number }`, C `*Duration` | `SystemTime` → Swift/TS `Date`, Kotlin/Java `Instant`, C# `long` *(check unit)*, Python `float` (epoch), C `*SystemTime`.

## 2. Async Lifecycle, Callbacks & Streams

- **Futures (`#[export] pub async fn`)**: surfaces Swift `async`, Kotlin `suspend`, C# `Task`, TS `Promise`, Java 8 `CompletableFuture` vs. Java 21 virtual-thread blocking (`min_version`); C has no async yet. **Lifecycle (`RustFuture<T>`)**: bindings call `entry` → `poll(handle, continuation)` → Rust wakes continuation with `MaybeReady` (re-poll) or `Ready` (exit) → `complete` → `free` (atomic CAS continuation wake + mutex-guarded future state/result). Cancellation sets the cancel flag and wakes continuation with `Ready`, then runs `free`—**post-await code may never run**, so attach cleanup to `Drop` guards.
- **Callbacks**: `impl Fn|FnMut|FnOnce` (sync, non-escaping) | `#[export]` trait via `Box`/`Arc<dyn T>` (no generics/assoc types; default impls ignored) | `#[async_trait]` above `#[export]` (`Send + Sync`; no auto UI-thread marshaling).
- **Streams (`#[ffi_stream(item = T)] -> Arc<EventSubscription<T>>`)**: modes `async|callback|batch`; default buffer `256` (`StreamProducer::new(cap)` / `subscribe_with_capacity`); Swift `AsyncStream`, Kotlin `Flow`, Java `StreamSubscription`, C# `IAsyncEnumerable`, TS `AsyncIterable` (`experimental = ["typescript.async_streams"]` or `--experimental`); `unsubscribe()` closes.

## 3. CLI & Target Config Keys

- **CLI**: `boltffi check` reports only unless narrowed (`--android`, `--wasm` exit non-zero if unready); `check --fix` installs targets. Run `generate`/`pack`/`release` from `./boltffi.toml` dir (+ `--overlay`; base `boltffi.toml` required; paths root-relative except SwiftPM `wrapper_sources`).
- **Apple**: XCFramework + SwiftPM (`ffi-only|bundled|split`); `include_macos`, `ios_architectures`/`simulator_architectures`/`macos_architectures`, `deployment_target` (iOS only), `[profile.release] debug = true` (`.xcframework.symbols.zip`).
- **Android / Java**: `jniLibs/<abi>/`, `[targets.android.link] export_c_symbols = false`; Java `min_version` `8|16|17|21`, `[targets.java.jvm].host_targets` (never pass Cargo `--target` via `--cargo-arg`).
- **C# / WASM / Python / KMP**: C# `runtime_identifiers`, `namespace`, `package_id`, `target_framework` | WASM `[targets.wasm.npm]` (`bundler|web|nodejs`; `web` exports `init()`, `bundler`/`nodejs` export `initialized`—calls pre-resolution throw), `wasm-opt` flags | Python current-host wheel, `module_name` vs. dist name, `[targets.python.wheel].interpreters`/`--python` | KMP (`generate|pack kmp`) common + JVM/Android only (no Kotlin/Native Apple); `preview_prune_unsupported = true` writes `boltffi-kmp-support.json` and fails strict pack.

## 4. Doc Discrepancies (Re-verified 2026-12-31)

Check against pinned `boltffi --help`, crate source, or minimal consumer build:
- `quick-start.md` shows `build/pack ios` vs. `packaging.md` `pack apple`.
- `packaging.md` skip-build summary lists `pack java --release --no-build`, while its Java section marks it unsupported.
- `installation.md` starts with `["staticlib"]`; C#/Python need `cdylib`, C needs both.
- `streaming.md` mixes `Arc::clone(&self.subscription)` examples with `self.producer.subscribe()`.
- `configuration.md` claims `include_macos = true` covers Mac Catalyst, though it emits `macos-*` slices.
- `async.md` calls polling lock-free while `async-internals.md` notes future state/result use a mutex; `tutorial.md` calls `tokio::fs` without Tokio setup.
- Resolved live (recheck older pins): `installation.md` uses `boltffi::scaffolding!()` (no `boltffi::build::generate()`), and `types.md` puts `#[export(single_threaded)]` on `struct Counter`.

## 5. Official Doc Map

Base: `https://www.boltffi.dev/docs/<slug>` (append `.md`; select language tab; fallback: [`boltffi/boltffi` `docs/src/content/docs`](https://github.com/boltffi/boltffi/tree/main/docs/src/content/docs) at pinned tag, [`docs.rs/boltffi`](https://docs.rs/boltffi/latest/boltffi/)).
Slugs: `overview`, `getting-started`, `installation`, `quick-start`, `tutorial`, `types`, `records`, `classes`, `functions`, `constants`, `errors`, `custom-types`, `async`, `async-internals`, `callbacks`, `streaming`, `packaging`, `configuration`, `experimental`, `c`.
