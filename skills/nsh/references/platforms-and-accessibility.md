# Platforms and accessibility

Sources: [Platform overview](https://nsh.dev/docs/platforms.md), [Platform-specific code](https://nsh.dev/docs/platform-specific.md), [Accessibility](https://nsh.dev/docs/accessibility.md), [Core API](https://nsh.dev/modules/nsh.md), [Device and environment](https://nsh.dev/docs/device-and-environment.md), and each backend below.

## Select the backend explicitly

| Backend | Documented baseline and integration | Important distinction |
|---|---|---|
| [iOS](https://nsh.dev/docs/ios.md) | iOS 15+, UIKit/CoreText; Swift `NshAppView` | Mac Catalyst uses this backend on a Mac; it does not test AppKit behavior |
| [Android](https://nsh.dev/docs/android.md) | Android 9/API 28+, Android views/StaticLayout; `NshView` | Check activity back handling, keyboard and SDK/ABI requirements |
| [macOS](https://nsh.dev/docs/macos.md) | macOS 14+, AppKit/Core Animation/CoreText; Rust `AppView` | `nsh run --target macos`; custom accessibility actions and scroll zoom are listed as unsupported/different |
| [Windows](https://nsh.dev/docs/windows.md) | Windows 10 1809+/11, Win32/Direct2D/DirectWrite; Rust `AppView` | WebView2 requires its runtime; its child window can appear above NSH overlays |
| [Linux](https://nsh.dev/docs/linux.md) | GTK 4.14+/Pango; Rust `AppView` | Media needs native libraries; accessibility grouping/custom actions are listed as limitations |
| [GPUI](https://nsh.dev/docs/gpui.md) | GPUI on macOS, Windows and Linux; Rust `Entity<AppView>` | Separate renderer with its own clipping, transforms, media and AccessKit limitations |
| [Web](https://nsh.dev/docs/web.md) | Modern browser, HTML/CSS host and WASM engine | Browser network, permissions, autoplay and iframe restrictions still apply |

These are documentation baselines, not a tested support matrix. Confirm the selected release and host architecture. Desktop packaging is performed on the corresponding OS; GPUI does not turn a Mac build into a Windows/Linux package.

Current docs use `platform.os` and `platform.select` for behavioral choices; use `ios`, `android`, `desktop` and `web` prop objects for supported platform-only props. Check the pinned version's API. GPUI reports its host OS, not `"gpui"`. Distinguish backend identity from OS identity when debugging.

In current releases, `nsh/mobile` and `nsh/desktop` can be imported across platforms; calls outside their supported platforms generally do nothing. Check each API's availability rather than treating a successful import as proof that it took effect. Catalyst reports `platform.os === "ios"`; desktop browsers report `"web"` with a desktop idiom.

On desktop, verify resizing, pointer/trackpad interaction, keyboard traversal, text editing, IME composition, menu commands and window close/reopen. Base components can adapt their interactions by platform; verify their behavior and the app's design on the intended target. For browser targets, verify CORS, redirects, secure-context features and history behavior in the deployed form.

## Preserve accessibility semantics

Use labels for icon-only actions, semantic roles, state and value for toggles/ranges, and announcements for changes away from the focus. Avoid putting a role word into the label when the screen reader already announces it. `testID` identifies a view for automation; it is not its spoken label.

Grouping with `accessible` changes which descendants are exposed. Hiding decorations is different from hiding actionable descendants. Verify the resulting hierarchy, especially around nested controls, lists, modal layers and custom native views.

Use reactive `screenReaderEnabled()` and `reduceMotion()` where the target supports them. NSH does not automatically remove all application animation when reduced motion is requested. Let text scale and wrap; adapt layouts rather than disabling scaling to preserve a fixed height. Keep display strings localized and follow the application's registered sizing and animation policies.

The general accessibility guide primarily explains VoiceOver on iOS/Catalyst and TalkBack on Android. Do not treat accepting a prop in shared types as proof that a desktop backend exposes it. The GPUI guide describes AccessKit activation, focus, value changes and scrolling, but says custom actions/context-menu actions are not passed on. The macOS guide lists custom accessibility actions as unsupported/different. Check those claims against the pinned runtime when the feature matters.

## Verify on the actual platform

Inspect the native accessibility tree for labels, roles, values, states, grouping and focus. Exercise activation, keyboard navigation and relevant assistive actions. Use screenshots for appearance, not as proof that assistive technology can see or operate a control.

For UI changes, test the relevant large-text, appearance, reduced-motion and directionality states using the project's validation policy. Retain repeatable evidence of the actual backend and artifact. Headless tests simulate a platform identity; they do not certify desktop accessibility or OS text input.
