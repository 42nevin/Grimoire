# Rust and embedding

Sources: [Building with Rust](https://nsh.dev/docs/rust.md), [Native components](https://nsh.dev/docs/native-components.md), [Core API](https://nsh.dev/modules/nsh.md), [Architecture](https://nsh.dev/docs/architecture.md), and the platform guides linked below.

## Choose the integration boundary

| Boundary | What is registered | Use when |
|---|---|---|
| Rust root | A Rust component named by `nsh.json` `root` | The application runs without QuickJS |
| App crate exports | `#[native_module]` registry with components, modules and classes | TSX and Rust ship together and generated types describe the exports |
| Host module | Host registers a UI set; TSX calls `nativeModule<T>(specifier)` | Independently built modules use functions/classes supplied at runtime |
| Host native view | Platform factory registered by name; TSX uses `nativeComponent(name, spec)` | Existing host controls such as maps or players must appear in the NSH layout |

A Rust component from a linked application crate is not the same as an arbitrary `NSView` or `UIView` registered by an embedding host. Stock development hosts do not supply application-specific native view factories.

## Rust roots and exports

Current Rust examples use `nsh_core::prelude::*`, `#[component]`, typed element builders and signals; check the pinned crate's exports. A Rust root uses the same reactive/layout machinery as TSX. Use NSH's services (`fetch`, timers, clock and tasks) for portable code; native-only background/blocking work is not a browser execution model.

`#[native_module("app/native")]` registers the app's exports and generates the crate's `registry()`. Register components with `register`, function modules with `module`, and classes with `class`. Follow the pinned version's macro rules: `#[module]` and `#[class]` expose visible methods; generated declarations in `.nsh/types` should agree with the Rust signature. Document exported items at the source item that names the TypeScript export.

Call behavior follows the Rust signature:

- A plain synchronous function computes and returns within the call.
- An `async fn` returns a promise and runs as a task.
- An operation using `&mut ModuleCx` runs in order with UI changes. `()` has no reply and returns `undefined` to JS; `Result<(), E>` yields `Promise<void>`, and a returned value yields a promise of that value.
- Invalid argument types throw or reject. A Rust `Err` becomes an exception or rejection according to the call path.
- `Callback` can call within a call or post later; establish the caller's ownership and teardown contract. A class object owns its Rust value; `dispose()`/`using` releases it explicitly, otherwise collection releases it.

Use the version-matched upstream `examples/rust-exports`, `examples/gallery-rs` and embedding examples as navigation aids. Do not copy their dependency versions or architecture into an existing project without checking its contract.

## Host modules and native components

`nativeModule<T>(specifier)` obtains the host's registered exports at runtime. Its TypeScript interface is authored by the app, so it is not proof that the host agrees; validate the native boundary. A missing specifier throws `ReferenceError`. Register host sets before starting views using the supported platform API or `EngineConfig::ui_sets`; preserve required built-in sets when a setter replaces the defaults.

For a native component, declare the exact prop names and event names in `nativeComponent`. Props, event payloads and command arguments cross as JSON; send data/identifiers, not native pointers or platform objects. Event `regionChange` maps to handler `onRegionChange`. `ref.command(name, args)` is ordered after prior prop changes. NSH owns the surrounding layout container; intrinsic size comes from the host component when a dimension is not fixed.

Register factories before loading the app. If a component name is absent, the documented result is an empty view and a warning. Decide an intentional unsupported-host behavior rather than mistaking that result for successful integration. Native registered code executes with host authority and is not made safe merely by the module's capability declaration.

## Host lifecycle and errors

| Host | Primary integration and lifecycle |
|---|---|
| [iOS](https://nsh.dev/docs/ios.md) | `NshAppView` from `NativeShell.xcframework`, main-actor isolated. Set limits, grants, storage and `onError` before loading. Release the view to stop it; release SDKs do not connect to the dev server. |
| [Android](https://nsh.dev/docs/android.md) | `NshView` from `nsh.aar`. Configure before loading, check grant/load return values, connect `setErrorListener`, and call `destroy()` at teardown. A destroyed view cannot be reused. |
| [macOS](https://nsh.dev/docs/macos.md) | `nsh-platform-macos::AppView`, created with a main-thread marker and retained while its `NSView` is displayed. Set the asset base, register components, load, then stop on the owning lifecycle event. |
| [Windows](https://nsh.dev/docs/windows.md) | `nsh-platform-windows::AppView` within a Win32 host; follow the backend's window/message-loop ownership. |
| [Linux](https://nsh.dev/docs/linux.md) | `nsh-platform-linux::AppView` within GTK; follow GTK thread and widget ownership. |
| [GPUI](https://nsh.dev/docs/gpui.md) | `Entity<AppView>` in the host tree. The guide documents `on_app_error` with kind/fatality/message/stack/package and `on_error` for text, plus verified-package loading and later acceptance. |
| [Web](https://nsh.dev/docs/web.md) | The guide documents `createPlayer` for TSX and an iframe for a published Rust app. Check the loading API and options for the pinned version. The engine advances on the page event loop; do not assume the native two-thread scheduling model. |

Do not generalize one platform's error callback, signing API or limits setter to all `AppView` types. Verify the actual dependency's public API and observe the delivery path. Distinguish immediate load/refusal errors, runtime exceptions, unhandled promise rejections and fatal VM stops. A development error overlay or logger is not evidence that an application's callback received the error. Documentation omission alone is not evidence that a callback is absent.

Loading again generally replaces the running app; establish how the host preserves authored data and handles a refused update. Test late callbacks and tasks after replacement or close. For macOS standalone sessions, the documented `keep_alive_on_close` option changes close into hide/reopen; `quit_app()` ends that retained session. Apply that policy only if it matches the host's requested behavior.

Set asset resolution deliberately and keep compiled code, assets, metadata and maps from the same build. Raw QuickJS bytecode is trusted input; see [Packaging and security](packaging-and-security.md) before loading downloaded code. Use target-host tests for lifecycle, keyboard, native view interaction and accessibility, in addition to [headless tests](testing-and-debugging.md).
