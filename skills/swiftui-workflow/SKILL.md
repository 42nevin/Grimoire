---
name: swiftui-workflow
description: "Route SwiftUI implementation, API modernization, Instruments profiling, and macOS engineering tasks between SwiftUI Expert and Build macOS Apps, with local scope and evidence safeguards."
---

# SwiftUI Workflow

Use this coordination layer to select the smallest relevant plugin workflow.
Keep API catalogs, framework tutorials, and trace tooling in the plugins; maintain
only routing and local safeguards here.

## Task routing

Select by the requested outcome, not merely by the presence of a Swift file.
Use the installed skill listing to resolve the named skill's current directory;
read its entrypoint and only the references needed for this task. Do not pin a
plugin version or cache path. If a required skill or resource is unavailable,
report the missing capability before dependent work; do not restore the retired
local implementations or claim a plugin workflow ran.

| Requested outcome | Primary workflow |
| --- | --- |
| SwiftUI implementation/review, state, layout, animation, accessibility, or view-update performance | `swiftui-expert:swiftui-expert-skill` |
| Explicit API modernization/currency review, or a deprecation blocking the task | SwiftUI Expert plus [API safeguards](references/api-modernization.md) |
| Instruments recording, supplied `.trace`, or trace analysis | SwiftUI Expert plus [Trace safeguards](references/instruments.md) |
| macOS scenes, commands, toolbars, settings, split views, inspectors, or desktop scaffolding | `build-macos-apps:swiftui-patterns` |
| macOS window chrome, dragging, placement, restoration, or launch behavior | `build-macos-apps:window-management` |
| AppKit representables, `NSWindow`/panels, responder chain, or menu validation | `build-macos-apps:appkit-interop` |
| macOS scene/view restructuring and narrowing existing AppKit bridges | `build-macos-apps:view-refactor` |
| Requested macOS Liquid Glass adoption or glass-specific review | `build-macos-apps:liquid-glass`; use Expert for non-macOS glass work |
| Xcode build/run, startup, crash, or runtime debugging | `build-macos-apps:build-run-debug` |
| SwiftPM build/run/test without an Xcode project | `build-macos-apps:swiftpm-macos` |
| Investigating failing macOS tests | `build-macos-apps:test-triage` |
| Signing, entitlements, sandbox, hardened runtime, or Gatekeeper failures | `build-macos-apps:signing-entitlements` |
| Packaging, archiving, or notarization | `build-macos-apps:packaging-notarization` |
| Adding/verifying `Logger` events or timing signposts | `build-macos-apps:telemetry` |

For overlapping UI tasks, prefer Expert for component correctness and SwiftUI
semantics; prefer the named Build skill for desktop scene/window/platform
behavior. Ordinary SwiftUI work does not activate API review or profiling.
Telemetry adds/verifies events; Instruments records/analyzes performance evidence.

## Coordination

- Use one primary topic-specific skill per work slice, with this layer supplying
  local constraints. Do not read both plugins' overlapping UI references by
  default. A mixed task can switch workflows at a concrete boundary: desktop
  setup → component implementation → build verification → requested profiling.
  Carry forward the target, scope, constraints, changed files, and evidence.
- Respect the user's explicit skill choice. Add another workflow only for a
  genuinely uncovered part of the authorized task; broad plugin mentions do not
  require loading every contained skill.
- Determine platform, deployment target, and installed SDK before adopting APIs.
  Verify availability and semantic fit against SDK declarations or current Apple
  documentation. Plugin version headings alone are not availability evidence.
- Preserve the user's scope and repository contracts when plugin conventions
  differ. Glass adoption requires an explicit request; unrelated work preserves
  the existing visual treatment. Build's folder templates and file-size guidance
  are scaffolding heuristics, not reasons to reorganize an existing repository.
- Use one implementation path within the supported deployment target. Add
  availability branches only where the product actually supports older systems;
  reconcile a plugin's generic fallback advice with the repository's hard-cut
  policy. Confirm unresolved product behavior before dependent changes.
- Select validation from the repository's harness and the changed behavior.
  Plugin example commands do not replace repository build/test contracts or its
  Computer Use completion gate for user-perceptible changes.

## Provenance

The API and trace safeguards retain selected guidance adapted from
AvdLee/SwiftUI-Agent-Skill under the MIT License; see [LICENSE.avdlee](LICENSE.avdlee).
SwiftUI Expert and Build macOS Apps supply their own maintained workflows and
resources. This skill does not vendor their API catalogs or executable tooling.
