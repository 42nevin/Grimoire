---
name: apple-workflow
description: "Route Apple-ecosystem engineering tasks across macOS, iOS, iPadOS, watchOS, tvOS, and visionOS—covering AppKit, UIKit, RealityKit, Swift/Obj-C/C interop, system frameworks, Xcode/SwiftPM builds, simulator debugging, testing, Instruments/ETTrace/memgraph profiling, signing, entitlements, notarization, and distribution—between installed Apple plugins with dynamic discovery and local scope/evidence safeguards."
---

# Apple Workflow

Coordination router across macOS, iOS, iPadOS, watchOS, tvOS, and visionOS. Select the smallest matching installed plugin workflow; keep API tutorials in plugins and enforce local scope/platform/evidence safeguards here.

## Plugin Resolution & Routing

Route by requested outcome and target platform (not merely presence of Swift/Obj-C/Xcode files):
1. Resolve matching installed skill via skill listing (or `meta_skill` when available); load only needed references. Never pin plugin versions or cache paths.
2. Prefer a specific installed domain plugin; dynamically discover plugins for uncovered domains before falling back.
3. **Missing plugin / MCP honesty**: if an explicitly requested workflow or required MCP server (e.g., `XcodeBuildMCP`) is unavailable, report the missing capability—never claim the plugin ran. Fall back to local SDK/developer tools (`xcodebuild`, `swift`, `xcrun`, `simctl`, `xctrace`) with the safeguards below when viable.

### Known Plugin Routes

**macOS (`build-macos-apps`)**:
- Window chrome/dragging/placement/restoration → `build-macos-apps:window-management`
- AppKit views/controllers, `NSWindow`/panels, responder chain, menus → `build-macos-apps:appkit-interop`
- Xcode build/run, startup, crash, runtime debug → `build-macos-apps:build-run-debug`
- SwiftPM build/run/test without Xcode project → `build-macos-apps:swiftpm-macos`
- Failing macOS test triage → `build-macos-apps:test-triage`
- Signing, entitlements, sandbox, Hardened Runtime, Gatekeeper → `build-macos-apps:signing-entitlements`
- Packaging, archiving, notarization → `build-macos-apps:packaging-notarization`
- `Logger` events / timing signposts → `build-macos-apps:telemetry`

**iOS & iPadOS (`build-ios-apps`)**:
- Simulator build/run/view/log/debug (`XcodeBuildMCP`) → `build-ios-apps:ios-debugger-agent`
- Symbolicated ETTrace simulator profiles → `build-ios-apps:ios-ettrace-performance`
- iOS memory-graph leak diffs → `build-ios-apps:ios-memgraph-leaks`
- App Intents / App Entities / App Shortcuts → `build-ios-apps:ios-app-intents`

### Dynamic Discovery & Safeguards Fallback

| Domain | Workflow / Safeguards |
| --- | --- |
| UIKit, Mac Catalyst, RealityKit/visionOS, WidgetKit, Live Activities, watchOS complications | Installed plugin + [Platform & Build safeguards](references/apple-platforms.md) |
| Swift 6 concurrency/actors/`Sendable`, macros, C/C++/Obj-C/FFI, multiplatform SwiftPM | Installed plugin + [Platform & Build safeguards](references/apple-platforms.md) |
| Persistence & frameworks (SwiftData, Core Data, CloudKit, StoreKit, Metal, AVFoundation, CoreML) | Installed plugin + [Platform & Build safeguards](references/apple-platforms.md) |
| watchOS/tvOS/visionOS or non-MCP iOS builds, simulators, XCTest/Swift Testing | Installed plugin + [Platform & Build safeguards](references/apple-platforms.md) |
| Instruments / `.trace` / `xctrace` profiling (Time Profiler, Allocations, Leaks, Hangs, Launch, CA, Metal, Network, Energy) | Installed plugin + [Trace safeguards](references/instruments.md) |
| Explicit Xcode/SwiftPM build-time benchmarking/optimization | `xcode-build-orchestrator` (or `xcode-build-benchmark`, `xcode-compilation-analyzer`, `xcode-project-analyzer`, `spm-build-analysis`) |
| Cross-platform signing, provisioning, entitlements, privacy manifests, TestFlight, App Store | Installed plugin + [Platform & Build safeguards](references/apple-platforms.md) |

- **Diagnostic boundaries**: ordinary implementation/build fixes do **not** activate profiling, API currency audits, or build-time optimization. Match exact tool to ask (`telemetry` vs `ios-ettrace-performance` vs `ios-memgraph-leaks` vs `xctrace` vs `xcode-build-orchestrator`).

## Coordination & Non-Negotiable Safeguards

- **One primary skill per slice**: never load overlapping platform references simultaneously; switch at clean boundaries (setup → implementation → build/test → requested profiling), carrying forward platforms, deployment targets, constraints, and evidence. Respect explicit user skill choices.
- **Verify toolchain & targets first**: inspect `Package.swift`/`.xcodeproj` (`SUPPORTED_PLATFORMS`, deployment targets, `SWIFT_VERSION`, `SWIFT_STRICT_CONCURRENCY`), `xcodebuild -version`, `xcrun --show-sdk-version`, and available destinations (`xcrun simctl list devices available`, `xcodebuild -showdestinations`). Never infer cross-platform API availability from another platform or plugin heading.
- **Single path within deployment target**: add `#available`/`@available`/`#if os(...)` only for OS versions/platforms the product actually supports (no fallback branches below minimum deployment target); reconcile plugin fallbacks with repo hard-cut policy.
- **No silent contract/security/concurrency/template churn**: never silently disable Hardened Runtime, App Sandbox, entitlements, signing/team IDs, or `PrivacyInfo.xcprivacy`, flip `SWIFT_STRICT_CONCURRENCY`, spray `@unchecked Sendable`/`nonisolated(unsafe)` (prefer structured concurrency; document invariants for any escape hatch), or reorganize repo folders to match plugin templates.
- **`xctrace` hygiene**: quote all `.trace`/output paths (spaces break whitespace parsing), gate `xctrace export` strictly on `xctrace record` exit status (never pipe stdout), require explicit authorization for system-wide capture, and treat hot symbols/stalls as leads (not proven causes).
- **Honest environment proof limits**: Simulator and headless `swift test` do **not** verify hardware/OS-gated behavior (Camera, CoreBluetooth, HealthKit, Push Notifications, live StoreKit/IAP, Metal GPU parity, App Sandbox, Gatekeeper/Notarization)—report those as **unverified**.

Maintenance & upstream contract tracking: [upstream contracts](references/upstream-contracts.md).
