# Apple Platform & Build Safeguards

Detailed safeguards for multiplatform Apple domains without a dedicated plugin.

## Platform, Toolchain & Multiplatform Contract
- Inspect `Package.swift` (`platforms`, `swift-tools-version`, targets) or `.xcodeproj`/`.xcworkspace` (`SUPPORTED_PLATFORMS`, deployment targets, `SWIFT_VERSION`, `SWIFT_STRICT_CONCURRENCY`, schemes) plus `xcodebuild -version` / `xcrun --show-sdk-version` before editing.
- Keep conditional compilation (`#if os(...)`, `#if canImport(...)`, `#if targetEnvironment(macCatalyst)`) minimal; verify sibling platforms still build; never assume iOS APIs match macOS, watchOS, tvOS, visionOS, or Catalyst.

## Native UI Host, Concurrency & Data
- Enforce host framework `@MainActor`, lifecycle, responder/focus, layout, and accessibility contracts (AppKit, UIKit, Catalyst, RealityKit/visionOS); keep C/Obj-C/FFI boundaries narrow with explicit ownership, teardown, and main-thread marshaling (never mutate AppKit/UIKit off main thread).
- Match repo `SWIFT_VERSION` and `SWIFT_STRICT_CONCURRENCY` (never flip unasked). Prefer structured concurrency & explicit actor isolation over `@unchecked Sendable`/`nonisolated(unsafe)` (document the safety invariant whenever unavoidable).
- No unsolicited API migrations during unrelated work; when migrating blocking/deprecated APIs, verify runtime behavior (clean compile ≠ semantic equivalence).
- For SwiftData/Core Data/CloudKit/UserDefaults/App Groups, check schema versions, migration plans, and actor/context boundaries before modifying models.

## Build, Simulators, Testing & Distribution
- Use `xcodebuild` for Xcode schemes and `swift build`/`swift test` for SwiftPM (prefer repo scripts); query destinations via `xcrun simctl list devices available` / `xcodebuild -showdestinations` instead of guessing.
- Match repo test framework (Swift Testing vs XCTest) and scope runs to affected targets.
- **Proof limits**: headless `swift test` and Simulator runs never verify Camera, CoreBluetooth, HealthKit, Push Notifications, live StoreKit/IAP, Metal GPU parity, App Sandbox, or Gatekeeper/Notarization—report as unverified.
- **Signing & release gates**: never silently alter bundle IDs, team IDs, provisioning profiles, entitlements, `PrivacyInfo.xcprivacy`, App Sandbox, or Hardened Runtime to force a local build green. Archive exports, TestFlight/App Store uploads, notarization, and release signing require explicit authorization.
