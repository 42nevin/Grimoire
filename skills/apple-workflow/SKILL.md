---
name: apple-workflow
description: "Build, debug, profile, sign, ship macOS/iOS/iPadOS/watchOS/tvOS/visionOS apps: AppKit/UIKit/windowing/App Intents, Xcode/Simulator workflows, Hardened Runtime/Sandbox/Notarization, Instruments/memgraph/ETTrace, Xcode build-speed tuning."
---

# Apple Workflow

Refs: [Apple platforms](references/apple-platforms.md) | [Instruments & builds](references/instruments.md). Companions: `swift-craft` (Swift 6/concurrency/FFI/Swift Testing), `filesystem-and-vfs-craft` (APFS/`FSEvents`/FD leases), `media-and-color-pipeline` (A/V sync, HDR/EDR), `text-shaping-and-i18n-craft` (`NSTextInputClient`/CoreText), `gpu-rendering-craft` (Metal).

## 1. Targets, Destinations & Conditional Compilation

- **Inspect before building**: check `.xcworkspace`/`.xcodeproj`/`Package.swift` schemes (`xcodebuild -list`), `SUPPORTED_PLATFORMS`, deployment minima, Xcode/SDK versions (`xcodebuild -version`, `xcrun --show-sdk-version`) and `xcodebuild -showdestinations` (`xcrun simctl list devices available` for Simulator—reuse suitable `Booted` simulator; never auto-boot unrequested simulators or apply mobile/simulator workflows to macOS).
- **Platform != OS version**: select SDKs via `#if os(macOS)`, `#if canImport(AppKit)` or `#if targetEnvironment(macCatalyst)` and compile-check **every** sibling target sharing the file. Gate newer OS APIs per platform minimum (`#available`/`@available`—one OS minimum never implies another); delete dead fallbacks below deployment floor.
- **Tooling & MCP honesty**: if an Xcode/Simulator MCP server (e.g. `XcodeBuildMCP`) is requested, inspect UI (`describe_ui`) before semantic `id`/`label` taps; if unavailable, **disclose its absence explicitly—never claim MCP or external tools ran**—and run `xcodebuild`, `swift`, `xcrun simctl`, `lldb`, `log stream` and `xctrace` directly.

## 2. macOS `.app` Bundles, AppKit/UIKit Bridges & System Surfaces

- **GUI `.app` bundle vs raw CLI**: **never** launch a SwiftPM AppKit/SwiftUI GUI app as a raw CLI binary (missing bundle ID, no Dock icon, backgrounded windows). Stage `Contents/MacOS/<App>` + `Contents/Info.plist` (`CFBundlePackageType=APPL`, `CFBundleIdentifier`, `NSPrincipalClass=NSApplication`), launch via `/usr/bin/open -n <App>.app` (check `NSApp.setActivationPolicy(.regular)` if unfocused); reserve raw binaries for CLI tools.
- **`HOME` env vs. `NSHomeDirectory()` / `getpwuid` split**: a scratch `HOME` env override does **not** isolate macOS Foundation/account lookups—`NSHomeDirectory()`, `FileManager.homeDirectoryForCurrentUser`, `urls(for:in:.userDomainMask)`, `NSString.expandingTildeInPath`, and `getpwuid(getuid()).pw_dir` still resolve to the login account home (mixing `HOME`-based config/locks with Foundation paths silently splits state or touches real `~/Library/...`). Inspect which API each path uses, never assume a scratch `HOME` lock excludes a real-home process, and pass explicit absolute paths; when `HOME` matches `pw_dir`, both resolve identically (no split).
- **Smallest AppKit/UIKit bridge**: keep one state SSOT; push values into `NSViewRepresentable`/`UIViewRepresentable` **only when changed** (avoids update loops); hold delegates in `Coordinator`; never stash `NSView`/`NSWindow` globally. Drop to `NSWindow`, responder-chain/`validateMenuItem`, or `NSPasteboard` only where scene APIs fall short, keeping a drag region + logical accessibility window title when chrome is hidden ([references/apple-platforms.md](references/apple-platforms.md)).
- **App Intents & system surfaces**: expose 1–3 verb-first intents (never mirror screen tree), narrow display-only `AppEntity`/`AppEnum` types, explicit `openAppWhenRun` (`false` inline vs `true` single main-scene router) and `AppShortcutsProvider` verification. For APFS spelling/FSEvents, `.appex`/security-scoped FD leases, `NSTextInputClient` IME, `CVPixelBuffer`/EDR headroom, and Metal `3`-slot frame pacing (no main-thread `waitUntilCompleted()`), see [references/apple-platforms.md](references/apple-platforms.md) and the companion domain skills.

## 3. Signing, Sandbox, Notarization & Proof Honesty

- **Signing triage & zero weakening**: inspect real artifacts via `codesign -dvvv --entitlements :-`, `spctl -a -vv`, `security find-identity -p codesigning -v` and `plutil -p`. Separate local dev/ad-hoc signing from distribution notarization (`xcrun notarytool` + inside-out nested framework/helper signing). **Never** disable Hardened Runtime, App Sandbox, entitlements, team/bundle IDs, `PrivacyInfo.xcprivacy` or `SWIFT_STRICT_CONCURRENCY` to pass a build, never reshape repo folders to boilerplate templates, and require explicit authorization for archives, notarization or TestFlight/App Store uploads.
- **Simulator/headless proof limits**: mark Camera, CoreBluetooth, HealthKit, Push Notifications, live StoreKit/IAP, Metal GPU parity, App Sandbox and Gatekeeper/Notarization **`unverified`** on Simulator or `swift test`.
- **Telemetry**: verify `OSLog.Logger` via `log stream --style compact --predicate 'subsystem == "..." && category == "..."'` (`privacy: .public` on non-sensitive IDs only; zero secrets/PII/doc payloads; strip temp logs before finishing).

## 4. Profiling & Xcode Build-Speed Tuning (Explicit Request Only)

Keep profiling and build-speed tuning **off** on ordinary fixes; when requested, follow [references/instruments.md](references/instruments.md) + zero-dependency helpers in `scripts/`:
- **`xctrace`**: quote `.trace` paths with spaces, gate `xctrace export --toc` on `xctrace record` exit status (never pipe stdout), require explicit authorization for system-wide capture, and treat hot frames/stalls as **leads, not proven causes**.
- **Memgraph & ETTrace**: prove retain-cycle fixes with `leaks --traceTree` / `--groupByType` before/after on the same simulator flow (`scripts/capture_sim_memgraph.sh`, `scripts/summarize_memgraph_leaks.py`); for ETTrace flamegraphs, link simulator `ETTrace.xcframework` into the app target with UUID-matched `.dSYM`s (`scripts/collect_app_dsyms.sh`, `scripts/analyze_ettrace_flamegraph.py`, one instrumented simulator app at a time) and clean up afterward.
- **Xcode build-speed audit**: measure clean, cached-clean, incremental and zero-change builds separately (`-showBuildTimingSummary` via `scripts/xcode_build_diagnostics.py`), auditing Debug vs Release settings, Run Script inputs/outputs/`.xcfilelist`, cross-target SPM module-variant drift, asset-catalog serialization and type-check hotspots; never edit project files until approved.
