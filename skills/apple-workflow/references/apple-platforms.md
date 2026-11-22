# Apple Platform & Build Safeguards

Read when working across Apple platforms (macOS, iOS, iPadOS, watchOS, tvOS,
visionOS) or in Apple-ecosystem domains not covered by a dedicated plugin
(AppKit, UIKit, Mac Catalyst, RealityKit, Swift/Obj-C/C/FFI interop,
concurrency, persistence, system frameworks, Xcode/SwiftPM builds, simulators,
testing, signing, and distribution).

## Platform and toolchain contract

Inspect the project before editing code or build settings:

- **Targets & platforms**: Read `Package.swift` (`platforms`, `swift-tools-version`,
  targets) or the `.xcodeproj`/`.xcworkspace` build settings (`SUPPORTED_PLATFORMS`,
  deployment targets, `SWIFT_VERSION`, `SWIFT_STRICT_CONCURRENCY`, schemes).
- **Installed toolchain**: Verify the active Xcode and SDK versions
  (`xcodebuild -version`, `xcrun --show-sdk-version`) rather than assuming latest
  OS SDKs are installed.
- **Multiplatform discipline**: When a target builds for multiple Apple
  platforms, keep conditional compilation (`#if os(...)`, `#if canImport(...)`,
  `#if targetEnvironment(macCatalyst)`) minimal and verify that edits do not
  break sibling platforms. Do not assume iOS APIs exist identically on macOS,
  watchOS, tvOS, visionOS, or Mac Catalyst.

## Native UI host and interop

- Preserve the host framework's main-thread (`@MainActor`), lifecycle,
  responder/focus, layout, and accessibility contracts across AppKit, UIKit,
  Mac Catalyst, and RealityKit/visionOS.
- Keep native host and C/Obj-C/FFI boundaries narrow with explicit ownership,
  teardown, and main-thread marshaling; do not mutate AppKit/UIKit views or
  windows from background threads.
- Respect platform interaction idioms (pointer/hover, keyboard shortcuts, menu
  validation, touch, Digital Crown, Siri Remote focus engine, spatial gestures)
  only for platforms the product actually targets.

## Swift language, concurrency, API currency, and data

- Match the repository's Swift language mode and concurrency checking level; do
  not flip `SWIFT_VERSION` or strict-concurrency flags unless requested.
- Prefer structured concurrency and explicit actor isolation over unchecked
  overrides (`@unchecked Sendable`, `nonisolated(unsafe)`); when an unsafe
  escape hatch is genuinely necessary, document the invariant it relies on.
- Distinguish hard-deprecated or target-incompatible APIs from APIs that are
  merely older. Do not perform unsolicited API migrations during unrelated
  feature or bug-fix work; when migrating explicitly requested or blocking APIs,
  verify affected runtime behavior rather than treating a clean compile as
  semantic equivalence.
- For persistence and sync (SwiftData, Core Data, CloudKit, UserDefaults/App
  Groups), check existing schema versions, migration plans, and background
  context/actor boundaries before altering models or store configuration.

## Build, simulators, and testing

- Use `xcodebuild` for `.xcodeproj`/`.xcworkspace` schemes and `swift build` /
  `swift test` for SwiftPM packages; follow the repository's existing build/test
  commands or scripts when present.
- Check available destinations (`xcrun simctl list devices available`,
  `xcodebuild -showdestinations`) instead of guessing simulator names or runtime
  versions.
- Match the repository's test framework (Swift Testing vs XCTest) and keep test
  execution scoped to the affected targets.
- Distinguish what a test environment can actually prove: headless `swift test`
  and Simulator runs do not verify hardware- or OS-gated behavior such as Camera,
  CoreBluetooth, HealthKit, Push Notifications, live StoreKit/In-App Purchase,
  Metal GPU parity, App Sandbox, or Gatekeeper/Notarization. Report unverified
  device/platform behavior explicitly.

## Signing, entitlements, and distribution

- Never silently change bundle identifiers, development team IDs, provisioning
  profiles, entitlements, `PrivacyInfo.xcprivacy` manifests, App Sandbox, or
  Hardened Runtime settings just to make a local build pass.
- Treat archive exports, TestFlight/App Store Connect uploads, notarization
  submissions, and release-signing operations as explicitly authorized actions;
  confirm scope and destination before running them.
