---
name: apple-workflow
description: "Route Apple-ecosystem engineering tasks across macOS, iOS, iPadOS, watchOS, tvOS, and visionOS—covering AppKit, UIKit, RealityKit, Swift/Obj-C/C interop, system frameworks, Xcode/SwiftPM builds, simulator debugging, testing, Instruments/ETTrace/memgraph profiling, signing, entitlements, notarization, and distribution—between installed Apple plugins with dynamic discovery and local scope/evidence safeguards."
---

# Apple Workflow

Use this coordination layer to select the smallest relevant plugin workflow across
the Apple ecosystem (macOS, iOS, iPadOS, watchOS, tvOS, and visionOS). Keep
framework tutorials and profiling/debugging tooling in installed plugins;
maintain only routing, discovery rules, and local safeguards here.

## Plugin resolution and task routing

Select by requested outcome and target platform, not merely by the presence of a
Swift, Objective-C, Xcode, or SwiftPM file.

1. Check the installed skill listing (or `meta_skill` search/load when available)
   to resolve a named or matching skill's current directory; read its entrypoint
   and only the references needed for this task. Never pin a plugin version or
   cache path.
2. Prefer a specific installed plugin/skill for the requested domain and platform.
   For domains not pinned to a named plugin below, dynamically discover any
   matching Apple-ecosystem skill before falling back.
3. If the user explicitly requests a plugin workflow or the task depends on a
   bundled script or MCP server (such as `XcodeBuildMCP`) that is unavailable,
   report the missing capability before dependent work; do not claim a plugin
   workflow ran. When no dedicated plugin is installed for a domain that can be
   handled directly with installed SDKs, Apple documentation, and local developer
   tools (`xcodebuild`, `swift`, `xcrun`, `simctl`, `xctrace`), proceed using the
   local safeguards below.

### Known plugin routes

#### macOS (`build-macos-apps`)

| Requested outcome | Primary workflow |
| --- | --- |
| macOS window chrome, dragging, placement, restoration, or launch behavior | `build-macos-apps:window-management` |
| AppKit views/controllers, `NSWindow`/panels, responder chain, or menu validation | `build-macos-apps:appkit-interop` |
| macOS Xcode build/run, startup, crash, or runtime debugging | `build-macos-apps:build-run-debug` |
| macOS SwiftPM build/run/test without an Xcode project | `build-macos-apps:swiftpm-macos` |
| Investigating failing macOS tests | `build-macos-apps:test-triage` |
| macOS signing, entitlements, sandbox, hardened runtime, or Gatekeeper failures | `build-macos-apps:signing-entitlements` |
| macOS packaging, archiving, or notarization | `build-macos-apps:packaging-notarization` |
| Adding/verifying `Logger` events or timing signposts (macOS) | `build-macos-apps:telemetry` |

#### iOS & iPadOS (`build-ios-apps`)

| Requested outcome | Primary workflow |
| --- | --- |
| iOS Simulator build, run, view/log inspection, or runtime debugging (`XcodeBuildMCP`) | `build-ios-apps:ios-debugger-agent` |
| Capturing symbolicated ETTrace simulator profiles for iOS app flows | `build-ios-apps:ios-ettrace-performance` |
| Capturing and comparing iOS memory graphs to root-cause leaks | `build-ios-apps:ios-memgraph-leaks` |
| Designing App Intents, App Entities, and App Shortcuts (Siri, Spotlight, system surfaces) | `build-ios-apps:ios-app-intents` |

### Dynamic discovery and ecosystem fallback

For tasks outside the named routes above, first check the installed skill listing
for a matching domain plugin; if none is installed, apply the linked local
safeguards directly:

| Requested outcome | Workflow / safeguards |
| --- | --- |
| UIKit, Mac Catalyst, AppKit outside `build-macos-apps`, RealityKit/visionOS spatial UI, WidgetKit, Live Activities, or watchOS complications | Installed domain plugin if present, plus [Platform & Build safeguards](references/apple-platforms.md) |
| Swift language, Swift 6 concurrency/actors/`Sendable`, macros, C/C++/Obj-C/FFI interop, or multiplatform SwiftPM | Installed Swift/concurrency plugin if present, plus [Platform & Build safeguards](references/apple-platforms.md) |
| Persistence, data, and system frameworks (SwiftData, Core Data, CloudKit, StoreKit, Metal, AVFoundation, CoreML, etc.) | Installed framework plugin if present, plus [Platform & Build safeguards](references/apple-platforms.md) |
| watchOS, tvOS, visionOS, or non-MCP iOS builds, simulators, XCTest/Swift Testing, or test triage | Installed Xcode/simulator/testing plugin if present, plus [Platform & Build safeguards](references/apple-platforms.md) |
| Instruments recording, supplied `.trace`, or `xctrace` profiling (Time Profiler, Allocations, Leaks, Hangs, App Launch, Core Animation, Metal, Network, Energy) | Installed profiling plugin if present, plus [Trace safeguards](references/instruments.md) |
| Explicit Xcode/SwiftPM build-time benchmarking or build-speed optimization | `xcode-build-orchestrator` (or focused `xcode-build-benchmark`, `xcode-compilation-analyzer`, `xcode-project-analyzer`, `spm-build-analysis` when installed) |
| Cross-platform signing, provisioning, entitlements, privacy manifests, TestFlight, or App Store distribution | Installed distribution plugin if present, plus [Platform & Build safeguards](references/apple-platforms.md) |

### Diagnostic boundaries

Ordinary implementation or build-fix work does not activate profiling, API
currency audits, or build-time optimization. Choose the exact diagnostic tool
requested: `build-macos-apps:telemetry` adds/verifies `Logger` and signpost
instrumentation; `build-ios-apps:ios-ettrace-performance` captures iOS ETTrace
simulator profiles; `build-ios-apps:ios-memgraph-leaks` captures/diffs iOS
memory graphs; `xctrace` (with [Trace safeguards](references/instruments.md))
records and analyzes Instruments `.trace` bundles; and `xcode-build-orchestrator`
handles explicit Xcode/SwiftPM build-time optimization while
`build-macos-apps:build-run-debug` / `swiftpm-macos` and
`build-ios-apps:ios-debugger-agent` handle routine build, run, and debugging.

## Coordination

- Use one primary topic-specific skill per work slice, with this layer supplying
  local constraints. Do not load overlapping platform references from multiple
  plugins by default. A mixed task can switch workflows at a concrete boundary:
  platform/project setup → core or UI implementation → build/test verification →
  requested profiling. Carry forward target platform(s), deployment target(s),
  constraints, changed files, and evidence.
- Respect the user's explicit skill choice. Add another workflow only for a
  genuinely uncovered part of the authorized task; broad plugin mentions do not
  require loading every contained skill.
- Establish target platform(s), deployment target(s), Swift language mode, and
  installed Xcode/SDK before adopting APIs or altering build settings. Verify
  availability and semantic fit against installed SDK declarations or current
  Apple documentation. Another platform's availability annotations or plugin
  version headings are not cross-platform availability evidence.
- Preserve the user's scope and repository contracts when plugin conventions
  differ. Plugin folder templates and file-size guidelines are scaffolding
  heuristics, not reasons to reorganize an existing repository.
- Use one implementation path within the supported deployment target. Add
  `#available`, `@available`, or `#if os(...)` branches only for OS versions and
  platforms the product actually supports; reconcile a plugin's generic fallback
  advice with the repository's hard-cut policy. Confirm unresolved product
  behavior before dependent changes.
- Select validation from the repository's harness and the changed behavior across
  affected platforms and destinations. Plugin example commands do not replace
  repository build/test contracts or visual/UI verification gates for
  user-perceptible changes.

## Maintenance

Installed plugins supply their own maintained workflows and resources; this skill
does not vendor their API catalogs or executable tooling. For tracking and
auditing upstream skill contracts, see
[upstream contracts](references/upstream-contracts.md).
