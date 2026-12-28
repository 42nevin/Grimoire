# Motion Choreography, Two-Phase Gestures & Mobile-Web Touch Polish

Tools & primitives: [../scripts/static_motion_scan.mjs](../scripts/static_motion_scan.mjs) (deterministic CSS/JSX/Tailwind motion anti-pattern & usage-scale scanner), [../scripts/motion_audit_probe.mjs](../scripts/motion_audit_probe.mjs) (headless CDP defect detector + 10x slow-motion contact-sheet capture), [../assets/motion-primitives.js](../assets/motion-primitives.js) (copy-as-needed WAAPI retargeting, distortion-guarded `flip()`/`morphClip()`, velocity-seeded `spring()`/`drag()`, and canvas ripple helpers).

## 1. Usage-First Timing, Curves & Symmetry Exceptions

- **Response & usage-first mapping**:
  - Keep keyboard focus, shortcuts, selection and repeated input immediate. Skip motion if it adds latency; nonblocking feedback can coexist with keyboard navigation.
  - **Match tokens by semantic usage, never by nearest millisecond**: infer what the motion does first (button press, tooltip, anchored dropdown, modal close, peer page slide, badge pop) before picking duration, scale, and travel distance; leave custom domain animations untouched if no usage role applies.
  - **Routine hover/toggle controls** $\to$ `0–140ms` subtle opacity/color/press feedback; zero spatial travel.
  - **Occasional spatial transitions** (popovers, dropdowns, drawers, modals, toast arrivals) $\to$ purposeful directional choreography encoding origin and hierarchy.
- **High-initial-velocity `cubic-bezier` vs. springs**:
  - **Discrete input & surface transitions**: prefer exponential `ease-out` **`cubic-bezier(0.22, 1, 0.36, 1)`** (or `(0.23, 1, 0.32, 1)`), which covers `~21.5%` of travel in frame 1 (`16ms`) vs `~2–5%` for zero-initial-velocity `linear()` springs (whose derivative at $t = 0$ is `0`, feeling sluggish on clicks and popovers). Keep one primary deceleration curve + one accelerated exit curve (`cubic-bezier(0.55, 0, 1, 0.45)`) per product rather than mixing five unrelated curves.
  - **Reserve physical springs for**: (a) gesture release seeded with real finger velocity $v_0 \ne 0$ (Section 3), or (b) small elastic accents (badges, switches, completion ticks).
  - **On-screen move / layout morph**: symmetric `ease-in-out` **`cubic-bezier(0.77, 0, 0.175, 1)`**; **Sheets / Drawers**: high-damping **`cubic-bezier(0.32, 0.72, 0, 1)`**; **Progress / time / marquees**: **`linear`**.
- **Duration budgets & open/close asymmetry vs. reversible symmetry**:
  - Button press tactile feedback: `90–150ms` (`scale: 0.97` on `:active` / `pointerdown`).
  - Tooltip / Popover / Context menu: `125–200ms` enter, `90–140ms` exit. **Warm handoff**: keep a `~300–400ms` warm-session timer across sibling triggers so subsequent tooltips/menus open in **`0ms` with `0ms` delay**.
  - Select / Dropdown / Modal / Sheet: `150–250ms` dropdown (`200–360ms` modal/sheet) enter, **`~30–40%` faster exit** (`100–160ms` / `150–240ms`) with **zero exit delay** and **zero exit bounce/overshoot**.
  - **Symmetric reversible exceptions (do NOT split open/close timing)**: peer side-by-side page slides (`~250ms`), sliding segmented-tab pills (`~220–250ms`), accordion disclosures (`~220–250ms`), and in-place icon/short-text swaps (`~150–220ms`).
  - **Hover-in vs. hover-out exception**: hover-in responds crisply (`<= 180–220ms` `ease-out`), while hover-out return (e.g. lifted avatar/card settling back) is the one case where exit may settle more softly than entrance.

## 2. Origin, Scale Floor, Interruptibility & Compositor Budget

- **Scale floor & `transform-origin`**: **never** animate from or to `scale(0)` (collapses elements into a mathematical point with jarring angular velocity). Enter anchored overlays from **`scale(0.93–0.98)` + `opacity: 0`** with `transform-origin` computed from **trigger-to-popup placement** (`top start`, `bottom center`, etc.); keep centered viewport modals at `transform-origin: center`.
- **Mid-flight interruptibility**: state updates immediately on every pointer/key event—**never** guard handlers with `if (isAnimating) return;` or sequential exit-before-enter blocking queues (`mode="wait"` on rapid tab/route switches). Prefer **CSS transitions** (`@starting-style` + `[data-open]` toggles or persistent mounted containers during short exits) or retargetable WAAPI/spring engines over declarative `@keyframes` (re-triggering `@keyframes` at `40%` progress snaps back to `0%` instead of reversing smoothly from current computed pose & velocity).
- **Single-stage choreography**: animate **one spatial level per entrance**—either move/fade the container as one cohesive surface **or** reveal `<= 4–6` distinct groups with `20–40ms` capped delay (`total stagger <= 150–280ms`). **Never** slide a parent container while also staggering its children, and **never** apply uniform metronome stagger across long data rows, tables, or menu items.
- **Compositor, area-gated `blur()` & `prefers-reduced-motion`**:
  - Animate **`transform` / `translate` / `scale` and `opacity`** (`clip-path` only when masking requires it). **Never** use `transition: all` or animate `width`/`height`/`top`/`left`/`margin`/`padding`/`grid-template-columns` per frame.
  - **Area-gated blur**: **never** animate `filter: blur()` or `backdrop-filter` across large containers, modals, backdrops, or lists; permit transient `<= 3px -> 0` (`filter: none` at rest) blur strictly on small inline swaps (icons, short status labels, digit drums).
  - Apply `will-change: transform, opacity` **only** just before/during active motion and clear on `transitionend`. Pause off-screen infinite loops (`IntersectionObserver` / `document.hidden`).
  - Under `@media (prefers-reduced-motion: reduce)`, strip spatial translation, zoom, parallax, and auto-play motion while **preserving state-change clarity** via instant updates or `<= 120–150ms` non-moving opacity crossfades (**never** use blanket `animation-duration: 0.01ms !important`, and disable `:active` press scaling with `scale: none; transform: none`—**never** `scale: 1`, which Chromium still transitions from `none -> 1`).

## 3. Two-Phase Pointer Gestures (Track vs. Release)

Model every swipe, sheet drag, drawer pull, or reorder gesture as a strict two-phase state machine via Pointer Events (`setPointerCapture(e.pointerId)` + `pointercancel` recovery):

1. **Phase 1 — `Track` (pointer down $\to$ move)**:
   - Write **`element.style.transform = translate3d(...)` (or `style.translate`) directly 1:1** with pointer delta inside the event/rAF path (**`0ms` transition**, **no** spring lag chasing the finger, **no** React/framework component re-render per `pointermove`, and **never** write per-frame drag coordinates to a root/parent CSS custom property where style recalculation cascades across hundreds of descendants).
   - Apply asymptotic **rubber-band resistance** past non-dismissable bounds: $\Delta' = d_{\max} \cdot \left(1 - \frac{1}{1 + c \cdot |\Delta| / d_{\max}}\right)$ (or `~0.15–0.25` damping factor) so boundaries feel physical rather than frozen.
   - Lock axis intent after a `4–8px` slop threshold so vertical scrolling never triggers accidental horizontal swipe actions.
2. **Phase 2 — `Release` (`pointerup` / `pointercancel`)**:
   - Compute release velocity $v_0$ (`px/ms`) over a sliding `50–100ms` sample ring buffer (zeroing $v_0$ if the finger paused `> 80ms` before release; never use first-to-last total average).
   - Commit dismiss/snap if **either** displacement exceeds threshold (`e.g. > 35–45%` of extent) **or** directional flick velocity exceeds threshold (`e.g. |v_0| >= 0.4–0.6 px/ms` in the dismiss direction; cancel dismiss if user flicks *back* toward open even past midpoint).
   - Hand off to a **velocity-seeded low-bounce spring** (e.g. `response ~ 0.35–0.45s, bounce <= 0.15` seeded with initial velocity $v_0$) so release trajectory is $C^1$-continuous with finger velocity. On `pointercancel`, revert cleanly to the last committed snap point without firing destructive actions.

## 4. Mobile-Web Native Touch & Viewport Polish

- **Hover gating**: wrap every `:hover` visual rule in **`@media (hover: hover) and (pointer: fine)`** so touch taps never latch sticky hover highlights until the user taps elsewhere.
- **Instant tactile press**: set `html { -webkit-tap-highlight-color: transparent; }` **only** when every interactive control defines explicit `:active` / `[data-pressed]` feedback triggered on `pointerdown` (plus `:focus-visible` for hardware keyboards).
- **Dynamic viewport units**: size full-height app shells, split panes, and sticky footers with **`100dvh`** (adapts cleanly to mobile browser URL/toolbar collapse and virtual keyboard chrome) and static marketing/hero sections with **`100svh`** (prevents jumpiness as address bars animate); **never** use raw `100vh` on mobile web.
- **iOS auto-zoom prevention without breaking pinch-zoom**: on `@media (pointer: coarse)`, keep `<input>`, `<textarea>`, and `<select>` computed `font-size >= 16px` (`1rem`). **Never** add `user-scalable=no` or `maximum-scale=1` to `<meta name="viewport">` (violates `WCAG 1.4.4` resize/zoom accessibility).
- **Touch action, overscroll & safe areas**:
  - Set `touch-action: manipulation` on buttons/toggles (eliminates double-tap delay while keeping pan/pinch), `touch-action: pan-y` on horizontal swipe carousels/rows, and `touch-action: none` strictly on dedicated 2D canvas/drag handles.
  - Set `overscroll-behavior: none` on fixed app-shell roots and `overscroll-behavior: contain` on modals, drawers, and scrollable popovers so hitting inner scroll bounds never chains pull-to-refresh or background page scroll.
  - Pair `<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">` with `padding-bottom: max(var(--space-3), env(safe-area-inset-bottom, 0px))` (and inline safe areas in landscape) on bottom bars, sheets, and FABs.
  - Set `user-select: none` on buttons, tabs, drag handles, and chrome icons (**never** on readable prose, code, tables, IDs, or error messages), and declare dual `<meta name="theme-color" media="(prefers-color-scheme: light|dark)" ...>` tags matching top chrome surfaces.

## 5. Concrete CSS, DOM & Scroll Choreography Sharp Edges

- **Cross-aspect-ratio morphs (`ratio > 1.25x`)**: never transition container `width`/`height` (exposes blank gutters) or apply non-uniform FLIP `scale(sx, sy)` to cards/previews containing text, images, or iframes (squashes content); transition uniform `scale(0.96 -> 1)` + `clip-path: inset(... round ...)` (`flip()` / `morphClip()` in [../assets/motion-primitives.js](../assets/motion-primitives.js)), and on shape-only View Transitions hide `::view-transition-old(name)` (`display: none`) to avoid double-exposure crossfade ghosting.
- **Collapsible sidebars & `0fr -> 1fr` accordions**: keep inner sidebar content at a fixed width clipped by `overflow: hidden` / `transform` or fade text out in `80–120ms` before collapsing (never crush live text with `grid-template-columns`). On `grid-template-rows: 0fr -> 1fr` disclosures, put padding on the **inner** wrapper (padding on the `0fr` track leaves a permanent strip), and flip symmetric chevrons via `transform: scaleY(-1)` + `vector-effect: non-scaling-stroke` (CSS `d: path(...)` interpolation is Chromium-only).
- **3D pointer tilt, SVG transforms & overlay `transitionend`**: bind `pointermove` for 3D card tilt to a **flat outer wrapper** rather than the rotating card (prevents edge-slip hover flicker); never animate CSS `transform` on an SVG element carrying an inline `transform="..."` attribute (wrap in an outer `<g>` or use independent `translate`/`scale`); finish overlay dismissal on target-property `transitionend` with a cancellable fallback timer—never a fixed `setTimeout` that truncates slow frames or jams on rapid clicks.
- **Marquees, synchronous scroll pre-hide, FLIP grid filtering & step-wheel cooldowns**: translate seamless marquees by `calc(-50% - var(--gap) / 2)` using pure CSS `animation-play-state` or pure `rAF` (never mix WAAPI `playbackRate` with CSS `paused`, and place the Pause/Play button outside `:focus-within` pause scope); synchronously pre-hide scroll-triggered reveals (`opacity: 0`) before first paint so already-visible elements never flash away (`scroll-flash-replay`), firing reveals once without replaying on upward scroll; on FLIP grid filtering with container `min-height` transitions, set `align-content: start`, toggle visibility and read `lastRects` **before** locking old `min-height`, and write exit-clone `position: absolute; margin: 0; pointer-events: none` inline; on discrete wheel/trackpad section paging, enforce a one-gesture-one-step inertia cooldown and suppress scroll triggers during programmatic `scrollTo` navigation.
