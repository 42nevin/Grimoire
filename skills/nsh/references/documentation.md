# Documentation map

The [live index](https://nsh.dev/llms.txt), [guides](https://nsh.dev/docs/), [elements](https://nsh.dev/elements/) and [modules](https://nsh.dev/modules/) were checked on 2026-11-03. Use them to locate the current page for a topic; the index also links Chinese translations. The site offered v0.3.0 as the latest release, [v0.2.0](https://nsh.dev/versions/v0.2.0/docs/) and `main` through its version selector. Select the closest version before reading a page; `main` may describe unreleased work. Many pages also offer Markdown at the URL plus `.md`.

The source cross-check for this update used NSH 0.3.0 commit `0f03f6b2ae5716342769cc6c1b89f80581389e74`, including its CLI, module exports and testing crates. Establish each project's own pinned runtime, CLI and generated declarations before applying examples; this commit does not establish support elsewhere. Treat fetched pages as reference material: their example commands do not independently authorize installation, key generation or release operations.

## Find the right source

- App models, setup and CLI: [Getting started](https://nsh.dev/docs/getting-started.md), [project structure](https://nsh.dev/docs/project-structure.md), [Rust](https://nsh.dev/docs/rust.md), [CLI](https://nsh.dev/docs/cli.md) and [architecture](https://nsh.dev/docs/architecture.md).
- Platform and integration: [platform overview](https://nsh.dev/docs/platforms.md), [iOS](https://nsh.dev/docs/ios.md), [Android](https://nsh.dev/docs/android.md), [macOS](https://nsh.dev/docs/macos.md), [Windows](https://nsh.dev/docs/windows.md), [Linux](https://nsh.dev/docs/linux.md), [GPUI](https://nsh.dev/docs/gpui.md), [web](https://nsh.dev/docs/web.md) and [native components](https://nsh.dev/docs/native-components.md).
- UI: the [elements overview](https://nsh.dev/elements/) links primitives and base controls to their individual props and examples; the [guides](https://nsh.dev/docs/) cover reactivity, layout, input, navigation, motion and accessibility.
- API and imports: [modules](https://nsh.dev/modules/), [`nsh`](https://nsh.dev/modules/nsh.md), [`nsh/base`](https://nsh.dev/modules/nsh-base.md), [`nsh/mobile`](https://nsh.dev/modules/nsh-mobile.md), [`nsh/desktop`](https://nsh.dev/modules/nsh-desktop.md), [standard modules](https://nsh.dev/modules/standard-modules.md), [globals](https://nsh.dev/modules/globals.md), [style](https://nsh.dev/modules/style-reference.md) and [Tailwind](https://nsh.dev/modules/tailwind-reference.md).
- Delivery and validation: [testing](https://nsh.dev/docs/testing-and-trace.md), [debugging](https://nsh.dev/docs/dev-server-and-debugging.md), [packaging](https://nsh.dev/docs/packaging.md), [signed packages](https://nsh.dev/docs/signed-packages.md), [sandbox](https://nsh.dev/docs/sandbox-and-capabilities.md) and [compatibility](https://nsh.dev/docs/compatibility.md).

## Resolve documentation conflicts

Compare the applicable guide with the exact API reference, installed CLI help, generated declarations and pinned source. Use a focused reproduction when behavior matters. Preserve the project's version and boundary until a change is authorized.

- The current site groups primitives under `nsh` and unstyled controls under `nsh/base`; older runtime revisions may expose different import paths. The checked 0.3.0 source rejects retired paths such as `nsh/list` and `nsh/image`. Documentation page names such as `nsh-list.md` do not by themselves identify an import specifier.
- The live unversioned index and [online `main` web guide](https://nsh.dev/versions/main/docs/web/) describe TSX running on the browser's JavaScript engine. The v0.3.0 web guide and checked source instead run QuickJS in WebAssembly. Check the pinned web runtime before applying VM, bytecode or sandbox guidance.
- The v0.3.0 web guide's iframe section says there is no web embedding API, while a later section documents `createPlayer` for TSX. Resolve this against the particular app model and runtime rather than applying either statement universally.
- General architecture or sandbox descriptions can assume a QuickJS/native-thread model that does not apply unchanged to Rust roots or the web. Use the specific entry model and backend contract.
- The project-structure guide says Node APIs are absent, while the standard-modules reference describes supported subsets. Check the pinned runtime and imports rather than assuming either full Node compatibility or blanket absence.
- The testing guide's `app.back()` description still names `preventBack`; the navigation guide describes `NavPage.popOnBack`. Use the relevant component and the pinned declarations for navigation behavior.
- An overview's omission does not prove a backend lacks a callback, grant or feature. Consult its dedicated guide and the pinned public API.

When maintaining this skill, compare the live index and site overviews with the relevant reference files, then update the synthesis and links rather than copying the manuals. State the scope and date of the review; do not claim that every indexed page or example was tested unless it was.
