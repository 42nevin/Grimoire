# TSX and UI

Primary sources: [JSX](https://nsh.dev/docs/jsx-and-components.md), [Reactivity](https://nsh.dev/docs/reactivity.md), [Elements](https://nsh.dev/elements/) and [Modules](https://nsh.dev/modules/). The links below route detailed UI work to its guide and reference.

## Preserve reactive reads and ownership

Components run once; their bodies do not subscribe. A signal read in JSX, `computed`, or an effect participates in tracking. Read `props.title` where it is used; destructuring props in a component parameter or body captures a value once. `split` preserves reactive prop forwarding. Read `props.children` once where children belong: reading it repeatedly can construct duplicate native views.

Use `signal(initial)`, call it to read, and use `.set` or `.update` to change it. Default equality is `===`; mutating an array/object in place does not notify. Produce a new value unless deliberately using a different equality policy. Use `computed` for derived values and `effect` for side effects. `batch` groups reactive notifications; the renderer's commit batching does not mean event-handler writes automatically batch effects.

Only synchronous reads are tracked. Read dependencies before starting async work. `resource` manages loading/error state and cancels superseded requests where the pinned version supplies it; otherwise preserve explicit cancellation and stale-result handling. Attach timers, subscriptions and external resources to `cleanup`. Effects created in callbacks without a reactive owner can outlive their screen.

`context` is read while constructing a component, not later in a timer or handler. A provider reads its value once; provide a signal or object of signals when consumers need changing values.

## Use NSH elements and control flow

Current docs import `View`, `Text`, `Scroll`, `Image`, `List` and `Overlay` from `nsh`, and `Input` and other unstyled controls from `nsh/base`. Import mobile and desktop APIs from `nsh/mobile` and `nsh/desktop`. The checked 0.3.0 runtime rejects retired paths such as `nsh/image` and `nsh/list`; older pinned versions may differ. Check generated declarations before choosing imports. Use PascalCase JSX; place visible strings inside `Text`.

`If` and `Each` are globals. Prefer `If` for substantial conditional branches to retain a branch while its truthiness stays the same. `Each` retains rows by key (item identity by default); its row callback receives item/index accessors. Use stable domain keys when reordering objects. See [control flow](https://nsh.dev/elements/control-flow.md).

For long or unbounded collections use [List](https://nsh.dev/docs/lists.md), not a large `Each` inside `Scroll`. List cells are recycled; derive row content from `item()` and keep item-owned state keyed by item rather than accidentally attaching it to a reused cell. Give the viewport a size. Review [List API](https://nsh.dev/modules/nsh-list.md) for identity, estimated size, sticky headers, inversion, loading and viewability contracts.

## Choose the UI surface

| Concern | Implementation guidance and source |
|---|---|
| Layout | [Layout](https://nsh.dev/docs/layout.md): Taffy flex/grid, column default and no shrinking by default. `display: "flex"` keeps the column default; Tailwind's `flex` class selects a row. Inspect sizing before changing event code. |
| Styling | [Styling](https://nsh.dev/docs/styling.md), [style keys](https://nsh.dev/modules/style-reference.md), [Tailwind](https://nsh.dev/docs/tailwind.md), [utility reference](https://nsh.dev/modules/tailwind-reference.md): use supported native values, not arbitrary browser CSS. Preserve application theme/tuning conventions. |
| Text and fonts | [Text](https://nsh.dev/docs/text.md), [Fonts](https://nsh.dev/docs/fonts.md): nested text forms spans; preserve scaling, wrapping, selection and font imports. Measure on the target text engine. |
| Images | [Images and assets](https://nsh.dev/docs/images-and-assets.md): import bundled files, size remote images, handle loading/failure and check network grants. |
| Forms | [Forms and keyboard](https://nsh.dev/docs/forms-and-keyboard.md), [Input](https://nsh.dev/elements/input.md): choose controlled/uncontrolled state deliberately; verify selection, composition, submit behavior, focus and keyboard avoidance. Do not reconstruct the field unnecessarily. |
| Scrolling | [Scrolling](https://nsh.dev/docs/scrolling.md): `Scroll` for bounded content, `List` for long data. Use native `scrollValue` for visual effects rather than JS work on every scroll event. |
| Navigation | [Navigation](https://nsh.dev/docs/navigation.md): keep navigator state stable. Current `NavPage` uses `popOnBack` set before a gesture plus `onBackPress` to protect unsaved edits; check the pinned version's contract. |
| Gestures | [Touch and gestures](https://nsh.dev/docs/touch-and-gestures.md): use presses first, native pan/pinch/rotation for direct manipulation, raw responders only when needed. `PanResponder` velocity is points/ms; spring/decay and native pan velocity use points/s. |
| Animation | [Animation](https://nsh.dev/docs/animation.md), [core API](https://nsh.dev/modules/nsh.md): choose transitions, keyframes, animated values or layout animation. Interpolation clamps by default. Account for reduced motion and backend support. |
| Custom drawing | [Canvas](https://nsh.dev/docs/canvas.md), [Canvas API](https://nsh.dev/modules/nsh-canvas.md): use the supported 2D subset; do not assume a full browser canvas, especially for text and composition. |
| Media | [Web view and video](https://nsh.dev/docs/web-view-and-video.md): check native dependencies, capability grants, loading/error events and overlay behavior on the actual backend. |
| Base controls | [Elements](https://nsh.dev/elements/), [`nsh/base`](https://nsh.dev/modules/nsh-base.md): choose behavior-owning, unstyled controls for inputs, navigation, overlays, menus, documents and workspace layouts; the application supplies their design. Charts use `nsh/base/plot`. Read each control's contract and check that it exists in the pinned runtime. |

## Runtime APIs

[Networking](https://nsh.dev/docs/networking.md) and [Globals](https://nsh.dev/modules/globals.md) describe `fetch`, streams, cancellation, URL, encoding, events, timers and `Intl`. Handle HTTP status separately from transport failures. Cancel obsolete work and retain useful failure state.

[Device/environment](https://nsh.dev/docs/device-and-environment.md) exposes reactive window size, appearance, font scale and locale. Use these inside bindings; preserve safe areas and right-to-left layout. [Desktop](https://nsh.dev/modules/nsh-desktop.md) and the [core API](https://nsh.dev/modules/nsh.md) cover window/menu integration and shortcuts. Avoid intercepting editing or OS-owned shortcuts without checking their priority and backend rules.

The [core API](https://nsh.dev/modules/nsh.md) documents per-app key/value `Storage` and system `Clipboard`; clipboard access is subject to its grant. Read their exact async and failure contracts before adapting a browser or Node implementation.

[Standard modules](https://nsh.dev/modules/standard-modules.md) documents eleven exact bare import names: `buffer`, `crypto`, `path`, `url`, `zlib`, `os`, `console`, `fs/promises`, `process`, `net`, `websocket`. They are supported subsets, not full Node compatibility; do not substitute `node:` imports or `child_process` without verifying support. Files and processes have explicit grants and bounded operations. `process.run` resolves even for a nonzero child exit, so inspect `code`; launch failures reject. Browser apps use private OPFS files and browser WebSockets, while process execution and raw TCP report platform errors. Consult the source for limits and error properties instead of copying Node assumptions.
