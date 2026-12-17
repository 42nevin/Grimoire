---
name: apple-workflow
description: "Route macOS, iOS/iPadOS, watchOS, tvOS and visionOS work: AppKit, UIKit, RealityKit, Swift interop, Xcode/SwiftPM builds, testing, simulator debugging, profiling, signing and distribution."
---

# Apple Workflow

Route API workflows to installed plugins. Upstream contract audit: [references/upstream-contracts.md](references/upstream-contracts.md).

## 1. Dynamic Plugin Routing & Missing-Tool Honesty

Discover installed plugins via skill listing / `meta_skill` (never pin versions or cache paths). If a plugin or MCP server (e.g., **`XcodeBuildMCP`** for `build-ios-apps:ios-debugger-agent`) is missing, **disclose the missing capability explicitly—never claim the plugin ran**—and fall back to `xcodebuild`, `swift`, `xcrun simctl`, or `xctrace` under local safeguards:
- **macOS (`build-macos-apps`)**: window chrome/placement → `:window-management` | AppKit/`NSWindow`/responder/menus → `:appkit-interop` | Xcode build/run/crash → `:build-run-debug` | pure SwiftPM → `:swiftpm-macos` | test failures → `:test-triage` | signing/entitlements/sandbox/Hardened Runtime/Gatekeeper → `:signing-entitlements` | archive/notarization → `:packaging-notarization` | `Logger`/signposts → `:telemetry`.
- **iOS/iPadOS (`build-ios-apps`)**: simulator build/run/debug (`XcodeBuildMCP`) → `:ios-debugger-agent` | ETTrace → `:ios-ettrace-performance` | memgraph leaks → `:ios-memgraph-leaks` | App Intents/Shortcuts → `:ios-app-intents`.
- **Cross-platform & uncovered**: UIKit/Catalyst/RealityKit/WidgetKit, Swift 6 concurrency/C-ObjC FFI, SwiftData/CoreData/CloudKit/StoreKit/Metal, watchOS/tvOS/visionOS, or non-MCP iOS builds/signing/App Store → installed plugins + [references/apple-platforms.md](references/apple-platforms.md).
- **Profiling & build speed (ONLY when explicitly requested)**: Instruments / `.trace` / `xctrace` → installed plugin + [references/instruments.md](references/instruments.md); build-time tuning → `xcode-build-orchestrator` (`xcode-build-benchmark`, `xcode-compilation-analyzer`, `xcode-project-analyzer`, `spm-build-analysis`).

## 2. Safeguards

1. **Compose without unrequested diagnostics**: carry verified targets, Swift mode, and evidence across `setup -> fix -> build/test -> requested profile`; keep profiling/build-speed plugins off during normal fixes.
2. **Target inspection**: check platforms, deployment minima, Swift language/concurrency settings in `Package.swift`/`.xcodeproj`, Xcode/SDK versions, `xcodebuild -showdestinations`, and (for simulator tasks only) `xcrun simctl list devices available`.
3. **Platform ≠ OS version**: use `#if os(...)`, `canImport`, or `targetEnvironment` per target (verify shared files across all sibling targets); gate newer APIs with `@available` / `#available` and drop unreachable fallbacks.
4. **Zero security/concurrency/layout regressions**: never weaken Hardened Runtime, App Sandbox, entitlements, team/bundle IDs, `PrivacyInfo.xcprivacy`, or `SWIFT_STRICT_CONCURRENCY`; avoid `@unchecked Sendable`/`nonisolated(unsafe)` (document invariants if unavoidable); never reshape repo folders to plugin templates.
5. **`xctrace`**: quote `.trace` paths, gate `xctrace export` on `xctrace record` exit status (never pipe stdout), require approval before system-wide capture, and treat hot frames/stalls as **leads, not proven causes**.
6. **Simulator/headless honesty**: mark Camera, CoreBluetooth, HealthKit, Push, live StoreKit/IAP, Metal GPU parity, App Sandbox, and Gatekeeper/Notarization **`unverified`** on Simulator / `swift test`.
