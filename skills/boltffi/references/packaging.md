# Setup, Configuration, and Packaging

See [discrepancies](documentation-discrepancies.md) & [BOLTFFI_TOML_SPEC.md](https://github.com/boltffi/boltffi/blob/main/BOLTFFI_TOML_SPEC.md).

- **Pipeline**: match pinned `boltffi` + `boltffi_cli` (`staticlib` Apple/JNI; **`cdylib` C#/Python**). `boltffi check` (read-only) vs `check --fix` (installs targets). `./boltffi.toml` + optional `--overlay` (root-relative paths except SwiftPM `wrapper_sources`). `generate <lang>` | `pack <platform>` | `release` (none publish).
- **Apple** (`pack apple --release`): XCFramework + SwiftPM (`ffi-only | bundled | split`). Defaults to iOS + Sim; **macOS requires `include_macos = true`** (`deployment_target` = iOS only; macOS slices never imply Catalyst; symbols need `[profile.release] debug = true`).
- **Android & Java**: Kotlin + `jniLibs/<abi>/`; Java `min_version` `8|16|17|21`, `[targets.java.jvm].host_targets` (omit Cargo `--target` and `--no-build`; test JNI load).
- **C# (`cdylib`)**: `runtime_identifiers` (not Cargo `--target`), `namespace`, `package_id`, `target_framework`; test native load + `IDisposable`/cancel.
- **TS/WASM**: `[targets.wasm.npm]` (`bundler|web|nodejs`); inspect generated `init`/`initialized` export & await readiness; match `wasm-opt` features; set `typescript.async_streams`.
- **Python (`cdylib`)**: current-host wheel (`module_name` vs dist name, `interpreters`/`--python`); install in clean venv and execute a real native call (`.pyi` alone != working wheel).
- **Experimental KMP** (`generate|pack kmp`): common + JVM/Android only (no Kotlin/Native Apple); never ship `preview_prune_unsupported = true` output as full API.
