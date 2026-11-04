---
name: nsh
description: "Build, embed, test, and debug Native Shell (NSH) apps using TSX, Rust, native components, and signed packages. Use when a project uses nsh, nsh.json, or nsh-* crates, or the user asks to adopt Native Shell on mobile, desktop, GPUI, or the web."
---

# Native Shell

Use the [official documentation](https://nsh.dev/docs.md) and its [llms.txt index](https://nsh.dev/llms.txt) to implement Native Shell work. NSH supports Rust roots, TSX, and mixed apps. Native TSX hosts use QuickJS; the web runtime differs by version, as described in the documentation map. Components bind to a native reactive graph; TSX is not React and native targets do not provide a browser DOM.

The documentation index, site overviews and selected pages were reviewed on **2026-11-03**, with a source cross-check described in the [documentation map](references/documentation.md). The site's version selector can show a release or `main`; neither substitutes for the project's exact dependency revision and backend.

## Choose the reference

Read only the reference needed for the task, then fetch the linked official page for exact signatures and current details.

| Task | Read |
|---|---|
| Choose TSX, Rust or mixed; configure a project; select CLI commands | [Project and CLI](references/project-and-cli.md) |
| Components, reactivity, layout, input, lists, animation, assets and runtime APIs | [TSX and UI](references/tsx-and-ui.md) |
| Rust roots, exported modules/classes, native views and host lifecycle | [Rust and embedding](references/rust-and-embedding.md) |
| Backend selection, keyboard behavior, accessibility and platform limits | [Platforms and accessibility](references/platforms-and-accessibility.md) |
| Headless tests, native verification, errors, traces and performance | [Testing and debugging](references/testing-and-debugging.md) |
| Installable apps, downloaded packages, trust, sandboxing and grants | [Packaging and security](references/packaging-and-security.md) |
| Find any guide, element, component or module; resolve conflicting docs | [Documentation map](references/documentation.md) |

## Establish the project contract

Inspect `nsh.json`, the entry module, `tsconfig.json`, Cargo manifests and lockfile, host dependencies, generated declarations, and the existing build/test commands. Establish the target backend, shipped runtime version or commit, CLI version, and whether the task concerns a standalone app or an embedded module. Use `nsh --version` and the relevant `nsh <command> --help` when installed. Follow the repository's dependency and validation policies.

Keep CLI, generated types, Rust crates, native SDKs and packaged runtime compatible. NSH 0.3.0 changed imports and other APIs incompatibly from 0.2.x; consult its [migration notes](https://github.com/longbridge/nsh/releases/tag/v0.3.0) when the task actually involves migration. Do not upgrade dependencies to make a live-doc example compile. If a necessary API is missing, report the exact version and smallest reproduction before proposing a dependency change. Use existing project behavior to settle routine choices; confirm a new platform or application boundary when the task does not establish it.

## Implement in the correct layer

- TSX components run once. Read signals and reactive props where they are used; use `computed` for derived state, `effect` for side effects, and owner-bound cleanup for resources.
- Use imported PascalCase elements and put text inside `Text`. Current docs place primitives such as `View`, `Text`, `Image` and `List` in `nsh`, and base controls such as `Input` in `nsh/base`; `If` and `Each` are globals. Check the pinned version's declarations for its actual imports. Read exact contracts instead of assuming React, Solid, browser or full Node.js behavior.
- For Rust or mixed apps, use the documented component/registry/export APIs of the pinned version. Host-registered native views and Rust components exported by an app crate are different integration paths.
- Keep platform UI operations on the thread required by the host API. Establish view ownership, asset resolution, error delivery, replacement and teardown before loading an embedded app.
- Read the selected backend's differences before promising accessibility, media, input or rendering behavior. A shared prop type does not establish native support.
- Treat `.nsh/` as generated. Fix source or configuration, then regenerate. Preserve the host's localization, tuning, accessibility and persistence conventions when adapting documentation examples.

## Verify the delivered behavior

Use the project's harness where present. Choose evidence for the changed behavior: `nsh check` or the embedded host's type check for TSX contracts, focused tests for supported interactions, and a build or native host check when that boundary changed or the tests leave a relevant gap. For Rust, select the package and test target before filtering. Validate a changed native boundary in the real consuming host, including errors and teardown.

Headless tests simulate the platform and cannot establish native rendering, assistive technology or the embedding host's grants. The current test API defaults to iOS identity, permits other platform identities and enforces declared capabilities; check the pinned version before relying on those features. Development-server loads, including `--release`, can differ from hardened packaged loads.

For a signed update, verify trust and compatibility on the intended host/runtime, not only the CLI. `nsh publish` creates a local signed artifact; delivery is the host application's responsibility. Follow the user's authorized scope for signing, uploading and release operations.

Report what changed, the versions/backend checked, the commands or native interactions performed, and any unverified behavior. When docs conflict, record the conflict and resolve it against generated types, pinned source and a focused reproduction; do not turn an omission into proof that an API is unavailable.
