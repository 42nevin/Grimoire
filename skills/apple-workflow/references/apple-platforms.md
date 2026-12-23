# Apple Platforms, AppKit/UIKit Bridges, App Intents & Signing

## 1. Multi-Platform Targets & Availability

- **Build configuration check**: inspect `Package.swift` / `.xcodeproj` `SUPPORTED_PLATFORMS`, deployment targets, `SWIFT_VERSION`, and `SWIFT_STRICT_CONCURRENCY`; verify `xcodebuild -showdestinations` (and `xcrun simctl list devices available` on Simulator tasks).
- **SDK selection vs OS version**: use `#if os(macOS)` / `#if os(iOS)` / `#if canImport(AppKit)` / `#if targetEnvironment(macCatalyst)` for target SDK differences and build **every** sibling target touching shared files. Use `@available` / `#available` per platform's own minimum (`#available(macOS 15, iOS 18, *)`) and remove unreachable fallbacks below deployment minima.
- **Main-thread UI & persistence**: mutate AppKit/UIKit, responder/focus state, and accessibility trees strictly on `@MainActor`; verify SwiftData / CoreData / CloudKit migration plans and model-context isolation before schema edits.

## 2. macOS Windowing, AppKit Interop & `.app` Bundle Execution

- **Choose the narrowest bridge**:
  1. Scene/window APIs (`Window`, `WindowGroup`, `FocusedValue`, `commands`) when native modifiers cover the behavior.
  2. `NSViewRepresentable` / `UIViewRepresentable` for single controls (`NSTextView`, `NSScrollView`); `NSViewControllerRepresentable` / `UIViewControllerRepresentable` for controller lifecycle/presentation. Guard `updateNSView`/`updateUIView` with equality checks so coordinator callbacks do not re-trigger endless layout/update loops.
  3. Direct `NSWindow` / responder-chain (`validateMenuItem`, first-responder selectors) / `NSPasteboard` (explicit UTType/file-URL validation at the boundary) / `NSOpenPanel`/`NSSavePanel` only for genuine capability gaps—never store long-lived `NSView`/`NSWindow` singletons globally.
- **Window chrome, drag regions & restoration**: when hiding title text or toolbar backgrounds (`.toolbar(removing: .title)`, `.toolbarBackgroundVisibility(.hidden, for: .windowToolbar)`), keep a meaningful logical window title for menus/VoiceOver and attach a non-stealing drag region (`WindowDragGesture()` + `.allowsWindowActivationEvents(true)`). Disable restoration and minimize on transient About/utility panels while preserving restoration on primary document windows.
- **SwiftPM GUI bundle staging**: wrap SwiftPM GUI executables in `<App>.app/Contents/{MacOS/<App>,Info.plist}` (`CFBundlePackageType=APPL`, `CFBundleExecutable`, `CFBundleIdentifier`, `LSMinimumSystemVersion`, `NSPrincipalClass=NSApplication`), kill stale instances before rebuild, launch via `/usr/bin/open -n`, and check `NSApp.setActivationPolicy(.regular)` if windows fail to foreground.

## 3. App Intents, Shortcuts, Siri, Spotlight & Widgets

- **Verb-first narrow surface**: expose 1–3 high-value actions (`AppIntent`), fixed choices via `AppEnum` (with `caseDisplayRepresentations`), and narrow display-only `AppEntity` + `EntityQuery` types (`@IntentParameterDependency` for dependent pickers)—never mirror the screen hierarchy or persistence graph.
- **Execution mode**: use `openAppWhenRun = false` (returning `ProvidesDialog` / snippet result via domain services) for background-completable actions, and `openAppWhenRun = true` writing to **one** `@MainActor` scene handoff router when landing in UI (or ship paired inline + open-app intents with aligned parameter names in `AppShortcutsProvider`).

## 4. Code Signing, Entitlements & Packaging Triage

- **Diagnostic sequence**:
  - `codesign -dvvv --entitlements :- <App.app-or-binary>` (signature, flags=`runtime`, bound entitlements)
  - `spctl -a -vv <App.app>` (Gatekeeper trust) | `security find-identity -p codesigning -v` | `plutil -p <plist/entitlements>`
- **Failure classification**: separate unsigned/ad-hoc debug builds from wrong identity/team ID, entitlement/provisioning mismatch, Hardened Runtime (`runtime` flag) library-validation/JIT/DYLD blocks, App Sandbox file/network denials, un-signed or wrong-order nested code (sign helpers/XPC/frameworks **inside-out** before outer `.app`), and distribution notarization (`xcrun notarytool submit --wait` + `xcrun stapler staple`). Never claim notarization is needed for local debug runs or infer artifact readiness without inspecting the exported `.app`/`.xcarchive`.

## 5. APFS/Sandbox Handles, `NSTextInputClient`, CoreAudio/EDR & Metal

- **APFS, `FSEvents` & `.appex` FD leases**: APFS preserves case and normalization; lookup may equate different spellings. Retain the OS path and check collisions separately; use `clonefile` for CoW snapshots, treat `FSEvents` (`kFSEventStreamEventFlagMustScanSubDirs` / `KernelDropped`) as dirty-subtree hints requiring settle windows + `stat` reconciliation (even after `FSEventStreamFlushSync`), wrap security-scoped URLs in balanced `startAccessingSecurityScopedResource()` + `defer { stopAccessingSecurityScopedResource() }`, and close generation-fenced `FileHandle`s deterministically (`try handle.close()`) across `EXHostViewController` / `.appex` / XPC boundaries.
- **AppKit IME (`NSTextInputClient`) & CoreText**: maintain distinct `markedRange()` vs `selectedRange()`; forward `Enter`/`Escape`/arrows to `inputContext.handleEvent(event)` whenever `hasMarkedText()` is true, and return accurate screen-space `firstRect(forCharacterRange:actualRange:)` for candidate windows.
- **Media, CoreAudio, `IOSurface` & EDR**: map hardware-decoded `CVPixelBuffer` / `IOSurface` planes directly into Metal via `CVMetalTextureCacheCreateTextureFromImage` (zero CPU readback); re-anchor audio-master clocks across `AVAudioEngineConfigurationChange` / CoreAudio default-device switches and macOS sleep/wake (`NSWorkspace.didWakeNotification`); configure HDR `CAMetalLayer` with `wantsExtendedDynamicRangeContent = true`, `pixelFormat = .rgba16Float`, `colorspace = CGColorSpace(name: CGColorSpace.extendedLinearDisplayP3)` (or `extendedLinearITUR_2020`), and tone-map to live `window.screen?.maximumExtendedDynamicRangeColorComponentValue ?? 1.0` (`NSWindow.didChangeScreenNotification` / `didChangeBackingPropertiesNotification`).
- **Metal frame pacing**: pace `2–3` in-flight `MTLCommandBuffer` frames via semaphore or `MTLSharedEvent` signaled inside `commandBuffer.addCompletedHandler`—never call `waitUntilCompleted()` on `@MainActor`, and verify zero Metal API/Shader Validation warnings in Debug runs.
