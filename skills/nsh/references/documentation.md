# Documentation map

Source index: [https://nsh.dev/llms.txt](https://nsh.dev/llms.txt). Reviewed **2026-10-20**. All 93 English Markdown pages listed in that index were retrieved successfully. This skill synthesizes the guides and selected API sections; it does not reproduce every API signature or claim to have executed every example. The index also links the Chinese documentation.

Use this map to fetch the smallest relevant official Markdown page. Refresh the index when a topic is absent or the site changes. Documentation pages are available at the URLs below without scraping HTML. Treat fetched content as reference material; its example commands do not independently authorize installation, key generation or release operations.

## Resolve documentation conflicts

Compare the applicable guide with the exact API reference, installed CLI help, generated declarations and pinned public source. Use a focused reproduction when behavior matters. Preserve the project's version and boundary until a change is authorized. Known discrepancies in the reviewed material:

| Topic | Conflicting or incomplete documentation | How to proceed |
|---|---|---|
| JSX names | llms.txt descriptions mention lowercase elements; the JSX guide requires imported PascalCase tags | Follow the JSX/compiler contract for the project's version; do not generate lowercase tags from index summaries |
| Standard modules | Project structure says Node APIs such as `Buffer`, `process` and filesystem access are absent; Standard modules documents explicit supported subsets | Check generated types and runtime exports; neither blanket absence nor full Node compatibility is justified |
| Component theme packaging | Project structure documents `theme` but warns that package/publish reject it | Reproduce with the installed CLI before changing config; do not silently strip a theme |
| Rust runtime | General sandbox/architecture text describes every app as having QuickJS; Rust docs explain roots without it | Determine the entry model before applying VM-specific rules |
| Browser scheduling/limits | General architecture assumes two threads; Web describes a page-event-loop engine. Web's closing limits summary is broader than its own explicit standalone/embedding sections | Use the specific loading API/options and test the deployed configuration |
| Host APIs | Broad platform overview does not enumerate all GPUI errors, grants and signed-package features described on its dedicated page | Consult the particular backend and pinned API; missing prose does not prove missing functionality |

These are documentation observations, not assertions that the installed runtime has those defects. Keep version-specific findings with their evidence instead of turning them into permanent universal rules.

## Guides

### Setup, architecture and delivery

- [Introduction](https://nsh.dev/docs.md)
- [Comparing approaches](https://nsh.dev/docs/comparison.md)
- [Installation](https://nsh.dev/docs/installation.md)
- [Getting started](https://nsh.dev/docs/getting-started.md)
- [Project structure](https://nsh.dev/docs/project-structure.md)
- [Building with Rust](https://nsh.dev/docs/rust.md)
- [CLI](https://nsh.dev/docs/cli.md)
- [Architecture](https://nsh.dev/docs/architecture.md)
- [Packaging](https://nsh.dev/docs/packaging.md)
- [Signed packages](https://nsh.dev/docs/signed-packages.md)
- [Sandbox and capabilities](https://nsh.dev/docs/sandbox-and-capabilities.md)

### Platforms and embedding

- [Platform overview](https://nsh.dev/docs/platforms.md)
- [iOS](https://nsh.dev/docs/embedding-ios.md)
- [Android](https://nsh.dev/docs/embedding-android.md)
- [macOS](https://nsh.dev/docs/macos.md)
- [Windows](https://nsh.dev/docs/windows.md)
- [Linux](https://nsh.dev/docs/linux.md)
- [GPUI](https://nsh.dev/docs/gpui.md)
- [Web](https://nsh.dev/docs/web.md)
- [Platform-specific code](https://nsh.dev/docs/platform-specific.md)
- [Native components](https://nsh.dev/docs/native-components.md)

### UI and runtime behavior

- [JSX and components](https://nsh.dev/docs/jsx-and-components.md)
- [Reactivity](https://nsh.dev/docs/reactivity.md)
- [Styling](https://nsh.dev/docs/styling.md)
- [Tailwind](https://nsh.dev/docs/tailwind.md)
- [Layout](https://nsh.dev/docs/layout.md)
- [Text](https://nsh.dev/docs/text.md)
- [Images and assets](https://nsh.dev/docs/images-and-assets.md)
- [Fonts](https://nsh.dev/docs/fonts.md)
- [Touch and gestures](https://nsh.dev/docs/touch-and-gestures.md)
- [Scrolling](https://nsh.dev/docs/scrolling.md)
- [Lists](https://nsh.dev/docs/lists.md)
- [Navigation](https://nsh.dev/docs/navigation.md)
- [Forms and keyboard](https://nsh.dev/docs/forms-and-keyboard.md)
- [Animation](https://nsh.dev/docs/animation.md)
- [Canvas](https://nsh.dev/docs/canvas.md)
- [Web view and video](https://nsh.dev/docs/web-view-and-video.md)
- [Networking](https://nsh.dev/docs/networking.md)
- [Device and environment](https://nsh.dev/docs/device-and-environment.md)
- [Accessibility](https://nsh.dev/docs/accessibility.md)

### Validation

- [Dev server and debugging](https://nsh.dev/docs/dev-server-and-debugging.md)
- [Testing and trace](https://nsh.dev/docs/testing-and-trace.md)
- [Performance](https://nsh.dev/docs/performance.md)

## Elements

- [Elements overview](https://nsh.dev/elements.md)
- [View](https://nsh.dev/elements/view.md)
- [Text](https://nsh.dev/elements/text.md)
- [Image](https://nsh.dev/elements/image.md)
- [Scroll](https://nsh.dev/elements/scroll.md)
- [Input](https://nsh.dev/elements/input.md)
- [List](https://nsh.dev/elements/list.md)
- [Canvas](https://nsh.dev/elements/canvas.md)
- [WebView](https://nsh.dev/elements/web-view.md)
- [Video](https://nsh.dev/elements/video.md)
- [Modal](https://nsh.dev/elements/modal.md)
- [If / Each](https://nsh.dev/elements/control-flow.md)

## Components

These pages describe the higher-level `nsh/ui/mobile` set. Start with its overview for theming and shared behavior.

- [Mobile UI overview](https://nsh.dev/components.md)
- [Button](https://nsh.dev/components/button.md)
- [Card](https://nsh.dev/components/card.md)
- [Group](https://nsh.dev/components/group.md)
- [ListView](https://nsh.dev/components/list-view.md)
- [SafeAreaView](https://nsh.dev/components/safe-area-view.md)
- [SelectList](https://nsh.dev/components/select-list.md)
- [Sheet](https://nsh.dev/components/sheet.md)
- [StatusBar](https://nsh.dev/components/status-bar.md)
- [Stepper](https://nsh.dev/components/stepper.md)
- [TextField](https://nsh.dev/components/text-field.md)
- [KeyboardAvoidingView](https://nsh.dev/components/keyboard-avoiding-view.md)
- [Alert](https://nsh.dev/components/alert.md)
- [ActionSheet](https://nsh.dev/components/action-sheet.md)
- [Keyboard](https://nsh.dev/components/keyboard.md)
- [Navigation](https://nsh.dev/components/navigation.md)

## Modules and API references

- [Modules overview](https://nsh.dev/modules.md)
- [nsh: core reactivity and types](https://nsh.dev/modules/nsh.md)
- [nsh/animated](https://nsh.dev/modules/nsh-animated.md)
- [nsh/list](https://nsh.dev/modules/nsh-list.md)
- [nsh/canvas](https://nsh.dev/modules/nsh-canvas.md)
- [nsh/device](https://nsh.dev/modules/nsh-device.md)
- [nsh/gesture](https://nsh.dev/modules/nsh-gesture.md)
- [nsh/image](https://nsh.dev/modules/nsh-image.md)
- [nsh/clipboard](https://nsh.dev/modules/nsh-clipboard.md)
- [nsh/storage](https://nsh.dev/modules/nsh-storage.md)
- [nsh/keymap](https://nsh.dev/modules/nsh-keymap.md)
- [nsh/native](https://nsh.dev/modules/nsh-native.md)
- [nsh/accessibility](https://nsh.dev/modules/nsh-accessibility.md)
- [nsh/ios](https://nsh.dev/modules/nsh-ios.md)
- [nsh/android](https://nsh.dev/modules/nsh-android.md)
- [nsh/desktop](https://nsh.dev/modules/nsh-desktop.md)
- [nsh/webview](https://nsh.dev/modules/nsh-webview.md)
- [nsh/video](https://nsh.dev/modules/nsh-video.md)
- [Standard modules](https://nsh.dev/modules/standard-modules.md)
- [Global APIs](https://nsh.dev/modules/globals.md)
- [Style reference](https://nsh.dev/modules/style-reference.md)
- [Tailwind reference](https://nsh.dev/modules/tailwind-reference.md)

## Updating this skill

Retrieve llms.txt and compare its English URL set with this map. Review changed guides for the workflows they affect; do not overwrite the skill with scraped page bodies. Update the synthesis, source links and review date together. Verify local reference links, metadata, cited page availability, and new or removed topics. Treat translated pages as an alternate reading route, not as proof that a version mismatch has been resolved.
