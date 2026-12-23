# Browser Layout, Property Trees & Compositor Rendering Pipeline

## 1. Main-Thread Lifecycle vs. Compositor Property Trees

Browser rendering executes `Animate -> Style -> Layout (immutable fragment tree) -> Pre-Paint (4 sparse property trees: transform, clip, effect, scroll + tile invalidation) -> Scroll -> Paint (back-to-front display lists & paint chunks) -> Commit` on the **Renderer main thread**, followed by `Layerize -> Raster/Decode -> Activate -> Aggregate & Draw (GPU Viz)` off the main thread:

- **Three mutation cost tiers**:
  1. *Layout + Paint + Composite* (`width`, `height`, `top`, `left`, `margin`, `padding`, `font-size`, DOM reflow): invalidates fragment spine, property trees, display lists, and GPU tiles on the main thread.
  2. *Paint + Composite* (`color`, `background-color`, `box-shadow`, `border-color`): skips Layout, re-records display items and re-rasters affected GPU tiles.
  3. *Compositor-only* (`transform`, `opacity`, programmatic/gesture scroll): mutates `transform`/`effect`/`scroll` property-tree nodes directly on the **Compositor thread**, holding 60/120 Hz even while >50 ms main-thread JS Long Tasks block input (INP).
- **Forced synchronous reflow (layout thrashing)**: reading geometry (`getBoundingClientRect()`, `offsetWidth`, `clientHeight`, `scrollTop`, `getComputedStyle` layout metrics) after a DOM/style write forces immediate mid-frame Style + Layout. Batch **all** DOM reads before **all** DOM writes per frame (`requestAnimationFrame`).
- **Narrow `will-change` & multi-pass effects**: `will-change: transform, opacity` pre-splits paint chunks into a dedicated composited layer (spending GPU tile VRAM); it **never** skips main-thread Layout/Paint if layout properties still change. Complex `filter` / `backdrop-filter` / blend modes force sequential **intermediate GPU render passes**—scope them to small bounds.
- **Passive scroll & input routing**: non-passive `wheel`, `touchstart`, or `touchmove` handlers force the compositor thread to block on the main thread before starting a scroll gesture to check `preventDefault()`. Use `{ passive: true }` for observation. Prefer CSS `touch-action` / `overscroll-behavior` where sufficient. If cancellation is required, attach a narrow non-passive listener and verify `defaultPrevented` on a cancelable event.

## 2. Structural CSS Layout, Stacking & Containment Traps

- **Flex & Grid intrinsic blowouts (`min-width: auto` / `min-height: auto`)**: flex items and `1fr` (`minmax(auto, 1fr)`) grid tracks refuse to shrink below their min-content size (`<pre>`, unbreakable URLs, nested scroll containers, `<canvas>`). Set `min-width: 0` / `min-height: 0` (or `minmax(0, 1fr)`) explicitly on shrinking panes and scroll wrappers.
- **Property-tree mismatch (`transform`/`filter`/`contain` trapping `position: fixed`)**: scrolling/clipping follows the **containing-block chain**, whereas visual effects (`transform != none`, `filter`, `backdrop-filter`, `perspective`, `contain: paint/layout`, `will-change: transform`) apply to the **entire DOM subtree** and therefore turn the ancestor into the containing block for all `position: fixed` and `position: absolute` descendants—clipping modals/menus/popovers inside ancestor `overflow` scrollers! Mount overlays at a top-level portal or `<dialog>` top layer (`showModal()` / Popover API).
- **Offscreen skipping & atomic stacking**: stacking contexts (`isolation: isolate`, positioned `z-index`) paint atomically so unchanged subtrees copy display items directly. On long virtual/feed lists, apply `content-visibility: auto; contain-intrinsic-size: auto <est-px>;` to skip offscreen Layout/Paint without scrollbar jumping.

## 3. `ResizeObserver` Loops & HiDPI `<canvas>` Crispness

- **Feedback loops**: never mutate an observed container's own external layout box (or toggle scrollbars without `scrollbar-gutter: stable`) inside its `ResizeObserver` callback without a pixel-quantized hysteresis guard.
- **Subpixel / Retina `<canvas>`**: CSS size != backing-store pixel grid. Size backing stores from `entry.devicePixelContentBoxSize[0]` (fallback `Math.round(rect.width * devicePixelRatio)`), keep CSS `style.width`/`height` in logical px, and set `ctx.setTransform(dpr, 0, 0, dpr, 0, 0)` (or draw in device pixels for WebGL/WebGPU/2D pixel art) on every resize/display-change event.
