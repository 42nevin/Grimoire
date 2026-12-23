---
name: apple-workflow
description: "Build, debug, profile, sign, and ship macOS, iOS/iPadOS, watchOS, tvOS, and visionOS apps: AppKit/UIKit/windowing/App Intents, Xcode & Simulator workflows, Hardened Runtime/Sandbox/Notarization, Instruments/memgraph/ETTrace, and Xcode build-speed tuning."
---

# Apple Workflow

Refs: [Apple SDKs, AppKit/UIKit & App Intents](references/apple-platforms.md) | [Instruments, memgraph, ETTrace & Xcode build optimization](references/instruments.md). Pair with `swift-craft` (Swift 6/concurrency/FFI/Swift Testing), `filesystem-and-vfs-craft` (APFS/`FSEvents`/FD leases), `media-and-color-pipeline` (A/V sync & HDR/EDR), `text-shaping-and-i18n-craft` (`NSTextInputClient`/CoreText), and `gpu-rendering-craft` (Metal).

## 1. Targets, Destinations & Conditional Compilation

- **Inspect before building**: check `.xcworkspace` / `.xcodeproj` / `Package.swift` schemes (`xcodebuild -list`), `SUPPORTED_PLATFORMS`, deployment minima, Xcode/SDK versions (`xcodebuild -version`, `xcrun --show-sdk-version`), and `xcodebuild -showdestinations` (`xcrun simctl list devices available` for Simulator work—use an already-`Booted` simulator when suitable; never auto-boot unrequested simulators or apply mobile/simulator workflows to macOS).
- **Platform != OS version**: select SDKs with `#if os(macOS)` / `#if canImport(AppKit)` / `#if targetEnvironment(macCatalyst)` and compile-check **every** sibling target sharing the file. Gate newer OS APIs per platform's own minimum (`#available` / `@available`—one OS minimum never implies another) and delete dead fallbacks below the deployment floor.
- **Tooling & MCP honesty**: if an Xcode/Simulator MCP server (e.g., `XcodeBuildMCP`) is requested, inspect UI (`describe_ui`) before semantic `id`/`label` taps; if unavailable, **disclose its absence explicitly—never claim MCP or external tools ran**—and use `xcodebuild`, `swift`, `xcrun simctl`, `lldb`, `log stream`, and `xctrace` directly.

## 2. macOS `.app` Bundles, AppKit/UIKit Bridges & System Surfaces

- **GUI `.app` bundle vs raw CLI**: **never** launch a SwiftPM AppKit/SwiftUI GUI app as a raw CLI executable (causes missing bundle-ID errors, no Dock icon, and backgrounded windows). Stage `Contents/MacOS/<App>` + `Contents/Info.plist` (`CFBundlePackageType=APPL`, `CFBundleIdentifier`, `NSPrincipalClass=NSApplication`) and launch via `/usr/bin/open -n <App>.app` (checking `NSApp.setActivationPolicy(.regular)` if windows stay unfocused); reserve raw binary execution for true CLI tools.
- **Smallest AppKit/UIKit bridge**: keep one state source of truth; push values into `NSViewRepresentable`/`UIViewRepresentable` **only when changed** to avoid infinite update loops; hold delegates/target-action in `Coordinator`; never stash `NSView`/`NSWindow` in globals. Drop to `NSWindow`, responder-chain/`validateMenuItem`, or `NSPasteboard` only where scene/focus APIs fall short, and preserve a usable drag region + logical accessibility window title whenever titlebar/toolbar chrome is hidden ([references/apple-platforms.md](references/apple-platforms.md)).
- **App Intents & system surfaces**: expose 1–3 verb-first intents (never mirror the screen tree), narrow display-only `AppEntity` / fixed `AppEnum` types, explicit `openAppWhenRun` (`false` inline dialog/snippet vs `true` single main-scene router handoff), and `AppShortcutsProvider` verification.
- **APFS, `.appex` handles, IME, Media/EDR & Metal**: preserve APFS filename spelling (normalization-insensitive lookup need not change stored bytes) and treat `FSEvents` (`MustScanSubDirs`, post-`FlushSync` lag) as dirty-subtree hints; pair `startAccessingSecurityScopedResource` with `defer` stop and close generation-fenced `FileHandle`s deterministically across `.appex`/XPC; honor `NSTextInputClient` `hasMarkedText()` guards; bind `CVPixelBuffer`/`IOSurface` zero-copy to Metal with `CAMetalLayer` `.rgba16Float` EDR headroom and CoreAudio route/sleep-wake re-anchoring; and pace `MTLCommandBuffer`s via `3`-slot semaphore/`MTLSharedEvent` without main-thread `waitUntilCompleted()` ([references/apple-platforms.md](references/apple-platforms.md)).

## 3. Signing, Sandbox, Notarization & Proof Honesty

- **Signing triage & zero weakening**: inspect real artifacts via `codesign -dvvv --entitlements :-`, `spctl -a -vv`, `security find-identity -p codesigning -v`, and `plutil -p`. Separate local development/ad-hoc signing from distribution notarization (`xcrun notarytool` + inside-out nested framework/helper signing). **Never** disable Hardened Runtime, App Sandbox, entitlements, team/bundle IDs, `PrivacyInfo.xcprivacy`, or `SWIFT_STRICT_CONCURRENCY` to pass a build, never reshape repo folders to boilerplate templates, and require explicit authorization for archives, notarization, or TestFlight/App Store uploads.
- **Simulator/headless proof limits**: mark Camera, CoreBluetooth, HealthKit, Push Notifications, live StoreKit/IAP, Metal GPU parity, App Sandbox, and Gatekeeper/Notarization **`unverified`** on Simulator or `swift test`.
- **Telemetry**: verify `OSLog.Logger` events via `log stream --style compact --predicate 'subsystem == "..." && category == "..."'` (`privacy: .public` only on non-sensitive IDs; zero secrets/PII/document payloads; strip temporary logs before finishing).

## 4. Profiling & Xcode Build-Speed Tuning (Explicit Request Only)

Keep profiling and build-time optimization **off** during ordinary fixes; when requested, follow [references/instruments.md](references/instruments.md) (and its zero-dependency CLI helpers under `scripts/`):
- **`xctrace`**: quote `.trace` paths with spaces, gate `xctrace export --toc` strictly on `xctrace record` exit status (never pipe stdout), require explicit authorization before system-wide capture, and treat hot frames/stalls as **leads, not proven causes**.
- **Memgraph & ETTrace**: prove retain-cycle fixes with `leaks --traceTree` / `--groupByType` before/after on the identical simulator flow (`scripts/capture_sim_memgraph.sh`, `scripts/summarize_memgraph_leaks.py`); for ETTrace flamegraphs, link simulator `ETTrace.xcframework` into the app target with UUID-matched `.dSYM`s (`scripts/collect_app_dsyms.sh`, `scripts/analyze_ettrace_flamegraph.py`, one instrumented simulator app at a time) and clean up afterward.
- **Xcode build-speed audit**: measure clean, cached-clean, incremental, and zero-change builds separately (`-showBuildTimingSummary` via `scripts/xcode_build_diagnostics.py`), audit Debug vs Release settings, Run Script inputs/outputs/`.xcfilelist`, cross-target SPM module-variant drift, asset-catalog serialization, and type-check hotspots without touching project files until approved.
