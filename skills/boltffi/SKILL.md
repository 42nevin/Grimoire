---
name: boltffi
description: Implement and debug BoltFFI bindings from Rust to Swift, Kotlin, Java, C#, TypeScript/WASM, or Python, including exported APIs and platform packaging. Use when a project uses BoltFFI or the user asks to adopt it.
---

# BoltFFI

Build a Rust API that works through the requested target language using the [official documentation](https://www.boltffi.dev/docs/overview). This skill synthesizes all 19 documentation pages reviewed on 2026-09-08. Use the relevant reference rather than loading every topic:

- Export signatures, records, classes, constants, errors, and custom conversions: [API design](references/api-design.md).
- Futures, callback lifetimes, subscriptions, overflow, and cancellation: [Async, callbacks, and streams](references/async-callbacks-streams.md).
- Setup, configuration, platform output, and integration: [Packaging](references/packaging.md).
- Conflicting examples or unexpected behavior: [Documentation discrepancies](references/documentation-discrepancies.md).
- Authoritative page URLs and version-specific lookup: [Documentation map](references/documentation.md).

## Establish the project contract

Inspect Cargo.toml, Cargo.lock, boltffi.toml, existing exports, generated-file locations, and consumer build configuration. Check the installed CLI with `boltffi --version` and `boltffi --help` when available. Match examples and configuration to the project's crate and CLI versions; the live documentation and upstream main branch can describe newer behavior. Do not upgrade dependencies merely to match an example.

For a new integration, establish the requested languages, platforms, architectures, and deployment targets from project context. Select only the required packaging targets. Keep unrelated FFI systems intact unless migration is requested.

## Implement the boundary

- Use `#[data]` for copied values and `#[export]` for exposed functions or class impl blocks. Stateful classes retain their Rust identity; do not model resource ownership as copied records.
- Export class behavior on the impl, rather than annotating the struct as data. Default classes require `Send + Sync`, with shared `&self` methods and appropriate interior synchronization. `RefCell` alone does not provide cross-thread safety.
- Use `#[export(single_threaded)]` only with an explicit, enforced host-side thread-access contract. It removes safety checks; it does not serialize calls or move them to the main thread.
- Check the target's type mapping before exposing borrowed values, containers, custom types, callbacks, errors, or streams. Use the matching documentation for macro syntax rather than importing conventions from UniFFI or wasm-bindgen.
- Keep native artifacts and generated wrappers from the same source/configuration build. Fix source or generator configuration and regenerate instead of patching generated wrappers as the durable solution.

## Generate and integrate

For initial setup, the CLI package is `boltffi_cli`, while the Rust dependency is `boltffi`. Select crate types for the actual pipeline: Apple/JNI packaging uses `staticlib`; C# and Python flows need `cdylib`. Preserve existing required crate types. Installation and Quick Start show a build dependency and `boltffi::build::generate()`, while Getting Started and Tutorial omit them; verify the pinned version before adding a build script. `boltffi init` creates configuration; inspect existing configuration before using it.

Run commands from the directory containing boltffi.toml. Verify flags with installed command help. Documented target commands are `boltffi pack apple`, `android`, `java`, `csharp`, `wasm`, and `python`. `pack all` processes enabled targets, so use it only when that matches the requested scope.

Read the configuration and packaging references before changing output layout. For Apple, confirm macOS inclusion and SwiftPM layout explicitly; an Apple target alone does not establish those choices. For Android/JVM, check ABI coverage, generated package names, and native loading names together.

Use `generate` when the project owns the consumer layout; use `pack` when BoltFFI should assemble the platform package. Packaging and `release` pipeline commands do not by themselves authorize uploading to a registry or creating a hosted release.

## Validate the actual consumer

Compile the Rust crate, regenerate/package the changed target, then compile and run a minimal call in its consuming language. Exercise the changed boundary behavior: value round-trip, error propagation, object lifetime, or async/callback cancellation as applicable. Rust-only tests do not establish that generated bindings load or link.

For failures, identify the failing stage first: Rust export/type checking, generation, target compilation, packaging/linking, native loading, or runtime behavior. Compare configuration, versions, architecture, and generated signatures before changing business logic. Report commands run and any consumer platform that could not be tested.
