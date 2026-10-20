# Project and CLI

Reviewed 2026-10-20. Sources: [Installation](https://nsh.dev/docs/installation.md), [Getting started](https://nsh.dev/docs/getting-started.md), [Project structure](https://nsh.dev/docs/project-structure.md), [CLI](https://nsh.dev/docs/cli.md), [Rust](https://nsh.dev/docs/rust.md), [Architecture](https://nsh.dev/docs/architecture.md), [Comparing approaches](https://nsh.dev/docs/comparison.md).

## Select the app model

| Model | Entry and configuration | Development behavior |
|---|---|---|
| TSX | `App.tsx` calls `mount`; optional `nsh.json` beside it | QuickJS runs app code; TSX hot updates |
| Rust | Cargo crate; `nsh.json` sets `rust` and `root` | Native Rust root without QuickJS; Rust edits rebuild and restart |
| Mixed | TSX entry plus `rust` crate paths | TSX imports Rust exports; TSX hot updates, Rust rebuilds |

Documented scaffolding is `nsh init my-app --template ts`, `--template rust`, or `--template mixed`. Use a new directory for scaffolding; inspect an existing project before running `init`. Rust/mixed templates depend on NSH crates at the CLI's version. `--nsh-source` selects source-path dependencies and is appropriate only when the project's dependency policy allows that checkout.

An installed distribution supplies the CLI and prebuilt runtimes for supported targets. A TSX app can use it without Rust. An app with its own Rust crate needs Rust and builds its runners. iOS/Catalyst require macOS and Xcode; Android needs the SDK and JDK. Check installation instructions for host architectures, OS versions and native libraries rather than treating a prebuilt archive as universal.

## Keep configuration and generated output separate

The TSX entry's directory is the app root: it determines `nsh.json`, relative assets and `.nsh/`. A directory entry normally selects `App.tsx`; a Rust project with `root` mounts its Rust root. Explicitly naming `App.tsx` selects TSX in a mixed project.

`nsh.json` contains identity (`name`, `id`, `version`, `build`), assets/icon, `appearance`, `theme`, `tailwind`, `capabilities`, `resolve`, and Rust integration (`rust`, `root`). `minRuntime` controls signed-package compatibility. Consult the page for each key's consumer and accepted shape. In a list of Rust crates, each needs a distinct package name and native-module specifier; `root` belongs to the first listed crate.

The documented TypeScript setup is:

```json
{
  "extends": "./.nsh/tsconfig.json",
  "include": ["**/*.ts", "**/*.tsx"]
}
```

Build-related commands refresh `.nsh/types` and `.nsh/tsconfig.json`. Do not edit or commit those generated files. Use their declarations to check what the actual toolchain exports. NSH compiles JSX itself; other build commands strip TypeScript types, while `nsh check` performs type checking. Its compiler may download on first use; `--tsc` or `NSH_TSC` selects an existing compiler when needed.

The project-structure page currently both documents `theme` and warns that packaging/publishing may reject it. Treat this as a version-specific issue to reproduce. Do not silently remove an application's theme to make packaging succeed; see [documentation conflicts](documentation.md#resolve-documentation-conflicts).

## Select an explicit command and backend

Run from the intended app root, or supply its entry/path. Check installed command help before using optional flags.

| Intent | Documented command example |
|---|---|
| Check TSX types | `nsh check App.tsx` |
| Run one test file | `nsh test App.test.tsx --filter "adds"` |
| Trace headless interactions | `nsh test App.test.tsx --trace` |
| Build a bundle for a host | `nsh build App.tsx --release -o out` |
| Run an AppKit development host | `nsh run App.tsx --target macos` |
| Serve hosts started separately | `nsh dev App.tsx` |
| Produce an installable Mac app | `nsh package App.tsx --target macos` |
| Produce a static web app | `nsh package App.tsx --target web` |

On macOS, the documented default `nsh run` target is **Mac Catalyst**, not AppKit. Use `--target macos` to verify a native Mac backend. Other run targets include `ios`, `android`, `linux`, `windows`, `gpui` and `web`. Packaging uses `ios-simulator` for a simulator bundle; `catalyst` is a development target, not a listed package target.

`nsh build` of TSX produces JS, bytecode, a source map and imported assets, plus capability metadata when declared. Rust-root builds describe the crates and copy assets without making a JS bundle. Keep the host's complete expected output set together; a code file alone may omit assets or metadata.

## Imports and assets

Runtime-provided imports (`nsh`, `nsh/*`) remain native module imports. Application modules and compatible npm packages are bundled. NSH needs no npm packages for its own runtime, but resolves installed packages when used. Check package export conditions and `resolve.alias` against actual runtime APIs. `solid-js` imports are rejected; use NSH's reactivity.

NSH provides a defined subset of Node-shaped standard modules; see [Standard modules](https://nsh.dev/modules/standard-modules.md). The general project guide's older claim that `Buffer`, `process` and filesystem APIs are absent conflicts with that reference. Neither full Node.js nor a browser DOM is implied.

Import every packaged image/font/asset. Development serving can make a literal `asset:/...` path work even when the file will not ship. A font used only by family name needs a side-effect import so import elision does not remove it. Check the generated bundle and native packaged result for missing assets.
