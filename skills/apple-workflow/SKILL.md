---
name: apple-workflow
description: "Route macOS, iOS/iPadOS, watchOS, tvOS and visionOS work: AppKit, UIKit, RealityKit, Swift interop, Xcode/SwiftPM builds, testing, simulator debugging, profiling, signing and distribution."
---

# Apple Workflow

Use installed plugins for API workflows. Upstream audit: [references/upstream-contracts.md](references/upstream-contracts.md).

## 1. Plugin Routing & Missing-Tool Honesty

Resolve installed plugins dynamically via skill listing / `meta_skill` (never pin versions or cache paths). If a required plugin or MCP server (e.g., **`XcodeBuildMCP`** for `build-ios-apps:ios-debugger-agent`) is unavailable, **report the missing capability explicitly—never claim the plugin workflow ran**—and fall back to local tools (`xcodebuild`, `swift`, `xcrun simctl`, `xctrace`) under local safeguards:

- **macOS (`build-macos-apps`)**: window chrome/placement → `:window-management` | AppKit views/`NSWindow`/responder/menus → `:appkit-interop` | Xcode build/run/crash debug → `:build-run-debug` | pure SwiftPM → `:swiftpm-macos` | test failures → `:test-triage` | signing/entitlements/sandbox/Hardened Runtime/Gatekeeper → `:signing-entitlements` | archive/notarization → `:packaging-notarization` | `Logger`/signposts → `:telemetry`.
- **iOS/iPadOS (`build-ios-apps`)**: simulator build/run/debug (`XcodeBuildMCP`) → `:ios-debugger-agent` | symbolicated ETTrace → `:ios-ettrace-performance` | memgraph leaks → `:ios-memgraph-leaks` | App Intents/Shortcuts → `:ios-app-intents`.
- **Uncovered & cross-platform**: UIKit/Catalyst/RealityKit/WidgetKit, Swift 6 concurrency/C-ObjC FFI, SwiftData/CoreData/CloudKit/StoreKit/Metal, watchOS/tvOS/visionOS or non-MCP iOS builds/simulators/signing/App Store → discover installed plugins + [references/apple-platforms.md](references/apple-platforms.md).
- **Profiling & build-time opt (activate ONLY when requested—never during ordinary bug fixes)**: Instruments / `.trace` / `xctrace` → installed plugin + [references/instruments.md](references/instruments.md); Xcode/SwiftPM build-speed tuning → `xcode-build-orchestrator` (`xcode-build-benchmark`, `xcode-compilation-analyzer`, `xcode-project-analyzer`, `spm-build-analysis`).

## 2. Non-Negotiable Safeguards

1. **Multi-skill composition (no unrequested diagnostics)**: combine all Apple and general engineering skills relevant to the task, carrying forward verified targets, Swift mode, and evidence across phases (`setup -> fix -> build/test -> requested profile`); keep unrequested profiling/build-speed workflows off during ordinary fixes.
2. **Inspect the affected targets**: check supported platforms, deployment minima, Swift mode and strict concurrency in `Package.swift`/`.xcodeproj`; verify relevant Xcode and SDK versions. For destination selection use `xcodebuild -showdestinations`; list available simulators (`xcrun simctl list devices available`) only for simulator work.
3. **Platform ≠ version**: use `#if os(...)`, `canImport` or `targetEnvironment` for target-specific code, even at the minimum OS. Check shared sources against every affected sibling target. Gate newer APIs per platform (`@available` declarations, `#available` at runtime); omit fallbacks unreachable on all supported versions.
4. **Zero silent security/concurrency/layout churn**: never disable Hardened Runtime, App Sandbox, entitlements, team/bundle IDs, or `PrivacyInfo.xcprivacy`, downgrade `SWIFT_STRICT_CONCURRENCY`, spray `@unchecked Sendable`/`nonisolated(unsafe)` (use structured concurrency/actor isolation; document invariants on unavoidable escapes), or reshape repo folders to plugin templates.
5. **`xctrace` safety**: quote `.trace` paths (spaces break parsing), gate `xctrace export` strictly on `xctrace record` exit status (never pipe stdout), require explicit authorization before system-wide capture, and treat hot symbols/stalls as **leads, not proven causes**.
6. **Honest Simulator/headless limits**: Simulator and `swift test` **do not** verify Camera, CoreBluetooth, HealthKit, Push Notifications, live StoreKit/IAP, Metal GPU parity, App Sandbox, or Gatekeeper/Notarization—report those as **`unverified`**.
