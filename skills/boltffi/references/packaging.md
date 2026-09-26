# Setup, configuration, and packaging

Sources: [Getting Started](https://www.boltffi.dev/docs/getting-started), [Installation](https://www.boltffi.dev/docs/installation), [Quick Start](https://www.boltffi.dev/docs/quick-start), [Tutorial](https://www.boltffi.dev/docs/tutorial), [Packaging](https://www.boltffi.dev/docs/packaging), [Configuration](https://www.boltffi.dev/docs/configuration), and [Experimental](https://www.boltffi.dev/docs/experimental). Reviewed 2026-09-08. Check [known discrepancies](documentation-discrepancies.md) before copying setup commands.

## Reproducible setup

The library dependency is `boltffi`; the executable comes from `boltffi_cli`. Match the project's versions. Installation also offers release archives with SHA-256 files: select the host architecture and verify the matching checksum when using that route.

Inspect existing build scripts first. Installation and Quick Start show a build dependency and `boltffi::build::generate()`; Getting Started and Tutorial do not. Verify availability and need in the pinned version. Preserve existing crate types: native static linking uses `staticlib`, while C#/Python shared-library flows need `cdylib`.

`boltffi check` diagnoses the environment. `check --fix` installs missing targets and is a setup action, not a read-only check. Relevant prerequisites include Xcode for Apple, NDK for Android, JDK/JAVA_HOME and a C compiler for JNI, .NET SDK for C#, and selected Python interpreters for wheels. Derive exact versions from the pinned release rather than universalizing introductory prerequisites.

## Configuration and pipeline

The base `./boltffi.toml` must exist. Global `--overlay path.toml` merges one-off settings over it; `init` rejects overlays. An overlay can select a CI architecture matrix without replacing the tracked base.

`[package].name` is public package identity; optional `crate` selects the Rust crate to scan/build. Most paths are project-root-relative, but some fields have another base: SwiftPM `wrapper_sources` is relative to the SwiftPM output directory. Consult the [normative specification](https://github.com/boltffi/boltffi/blob/main/BOLTFFI_TOML_SPEC.md) for field-level defaults and validation.

`generate <language>` writes sources; `pack <platform>` builds, generates, and assembles the platform layout. `release` runs check/build/generate/pack. Use the requested target rather than every target. `--no-build` support is target-specific and still requires matching artifacts. These pipeline commands do not authorize publishing packages.

## Apple

`boltffi pack apple --release` produces a static XCFramework, Swift bindings, and SwiftPM manifest. The documented defaults cover iOS arm64 and arm64/x86_64 Simulator; macOS needs `include_macos = true`. Select device, Simulator, and macOS architecture arrays separately. Empty arrays omit families, but at least one enabled Apple slice must remain. `macos_architectures` only applies when macOS inclusion is enabled.

| SwiftPM layout | Integration |
| --- | --- |
| `ffi-only` | Self-contained binary plus generated Swift; despite the name, not binary-only |
| `bundled` | Generated bindings join a configured wrapper source target |
| `split` | Binary-only package plus separately located generated Swift |

Match module names and FFI imports to the generated manifest. The documented `deployment_target` concerns iOS; do not infer a macOS deployment target or Catalyst support. Native macOS slices do not establish Catalyst compatibility.

Remote distribution creates binary URLs and checksums. Verify generated URL/version/zip alignment before any authorized upload. Debug-symbol archives contain unstripped libraries and a manifest; release-like profiles need Cargo debuginfo, commonly `[profile.release] debug = true` in Cargo.toml.

## Android and JVM

Android output combines Kotlin sources and `jniLibs/<abi>/` libraries. Match the app's ABIs and verify package/module/native-loading names together. Kotlin `api_style` chooses top-level functions or a module object; `factory_style` chooses constructors or companion methods. Inspect generated signatures before writing consumer calls.

Java `min_version` changes API shape: 8 uses ordinary classes and CompletableFuture; 16 enables records; 17 enables sealed data-enum interfaces; 21 uses virtual-thread blocking async calls. JVM packaging requires JAVA_HOME, compiler, and matching JNI headers. It writes `native/<host-target>/`; the docs retain a flat current-host compatibility copy.

`[targets.java.jvm].host_targets` controls the host matrix, defaults to `current`, and deduplicates resolved aliases. Cross-host packaging requires the matching Rust target, linker, and target JNI headers. Do not pass Cargo `--target` into Java pack commands. The dedicated Java section rejects `pack java --no-build`, despite an earlier example showing it; follow the explicit restriction unless the installed version proves otherwise.

Bundle matching JNI files in consumer resources or configure the runtime loader path. A source-only compile does not verify JNI loading. Symbol archives require Cargo debuginfo for release-like profiles; Windows PDB sidecars may be included.

## C#

`generate csharp` writes source directly under the output directory and leaves native distribution to the project. `pack csharp` writes sources under `src/`, native assets under `runtimes/<rid>/native/`, and a NuGet package under `packages/` (subject to overrides). It requires a Rust `cdylib`.

Choose `runtime_identifiers`, `namespace`, `package_id`, and `target_framework` for the consumer. RIDs select architectures, not Cargo `--target` passthrough. A supported RID does not guarantee the current host can cross-compile it. Test loading from the resulting package; use generated IDisposable wrappers and cancellation-aware async enumeration where relevant.

## TypeScript/WASM

Packaging produces WASM, JS/types, and selected npm entrypoints. Configure `[targets.wasm.npm].package_name` and `targets` (`bundler`, `web`, `nodejs`). The entrypoint contract describes `initialized` loaders and core `init(source)`, but some examples import default `init` from `web.js`. Inspect actual exports and await readiness before API calls; do not combine incompatible loader examples.

Release optimization uses wasm-opt. Feature flags must match the compiled module; current docs describe forwarding Cargo-derived features even if stripping removes the feature section. On failure, check version behavior and build flags before disabling optimization. Include TypeScript stream feature gating for exported streams.

## Python

Generation writes the source package; packaging stages the current-host shared library and builds wheels. `module_name` controls the import path, which can differ from the distribution name. `[targets.python.wheel].interpreters` selects installed interpreters on this host; repeated `--python` flags override it. This is not a cross-OS wheel matrix. Default interpreter fallback can vary by machine.

Install the wheel into an isolated environment for its intended interpreter; verify import, a real native call, and changed boundary behavior. Generated `.pyi` and `py.typed` alone do not establish a working wheel.

## Experimental KMP

The feature key is `kotlin_multiplatform`, with `generate kmp` and `pack kmp` commands. Output has common declarations and JVM/Android actuals backed by Kotlin/JNI, without Kotlin/Native iOS/macOS actuals.

Generation is strict by default. `preview_prune_unsupported = true` produces a diagnostic partial API and a support report. Packaging verifies `boltffi-kmp-support.json` against package, module, min SDK, platforms, and pruning policy. Do not ship pruned output under a full-API claim. KMP reuses Java's JVM host matrix even if that Java target is disabled.
