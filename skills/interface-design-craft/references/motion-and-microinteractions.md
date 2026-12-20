# Motion Choreography, Two-Phase Gestures & Mobile-Web Touch Polish

## 1. Frequency Gate, Timing & Easing Curves

- **Frequency & input-modality gate**:
  - **`100+/day` or ANY keyboard-initiated action** (global shortcuts, command palette open/step, arrow-key list/menu/tree/tab movement, inline focus ring jumps) $\to$ **`0ms` instant state update**. Animating keyboard navigation makes high-proficiency users feel input latency behind every keystroke.
  - **`10–50/day` routine hover/toggle controls** $\to$ `0–140ms` subtle opacity/color/press feedback; zero spatial travel.
  - **Occasional spatial transitions** (popovers, dropdowns, drawers, modals, toast arrivals) $\to$ purposeful directional choreography encoding origin and hierarchy.
- **Easing selection (`0` `ease-in` on UI)**:
  - **Enter / Exit / Popover / Dropdown**: strong custom `ease-out` **`cubic-bezier(0.23, 1, 0.32, 1)`** (fast immediate response at $t = 0$ confirming input receipt, smooth asymptotic settle). **Never** use `ease-in` on user-triggered UI (sluggish initial velocity reads as lag).
  - **On-screen move / layout morph**: symmetric `ease-in-out` **`cubic-bezier(0.77, 0, 0.175, 1)`**.
  - **Sheets / Drawers**: high-damping curve **`cubic-bezier(0.32, 0.72, 0, 1)`**.
  - **Continuous progress / time indicators / marquees**: **`linear`**.
- **Duration budgets (exits faster than entrances)**:
  - Button press tactile feedback: `100–160ms` (`transform: scale(0.97)` on `:active` / `pointerdown`).
  - Tooltip / Popover / Context menu: `125–200ms` enter, `90–140ms` exit. **Warm handoff**: keep a `~300–400ms` warm-session timer across sibling triggers so moving across a toolbar/menubar opens subsequent tooltips/menus in **`0ms` with `0ms` delay**.
  - Select / Dropdown / Combobox popup: `150–250ms` enter, `100–160ms` exit.
  - Modal / Sheet / Drawer: `200–360ms` (`<= 500ms` hard ceiling on large viewport sheets).

## 2. Origin, Scale Floor, Interruptibility & Choreography

- **Scale floor & `transform-origin`**: **never** animate from or to `scale(0)` (collapses elements into a mathematical point with jarring angular velocity). Enter anchored overlays from **`scale(0.93–0.97)` + `opacity: 0`** with `transform-origin` computed from the **trigger-to-popup placement** (`top start`, `bottom center`, etc.); keep centered viewport modals at `transform-origin: center`.
- **Mid-flight interruptibility**: state updates immediately on every pointer/key event—**never** guard handlers with `if (isAnimating) return;` or sequential exit-before-enter blocking queues (`mode="wait"` on rapid tab/route switches). Prefer **CSS transitions** (using `@starting-style` + `[data-open]` attribute toggles or persistent mounted containers during short exits) or retargetable WAAPI/spring engines over declarative `@keyframes` (re-triggering `@keyframes` at `40%` progress snaps back to `0%` instead of reversing smoothly from current computed pose & velocity).
- **Single-stage choreography**: animate **one spatial level per entrance**—either move/fade the container as one cohesive surface **or** reveal `<= 4–6` distinct groups with `20–40ms` capped delay (`total stagger <= 150ms`). **Never** slide a parent container while also staggering its children, and **never** apply uniform metronome stagger across long data rows, tables, or menu items.
- **Compositor & `prefers-reduced-motion` budget**:
  - Animate **`transform` and `opacity`** (`clip-path` only when masking requires it). **Never** use `transition: all`, animate `width`/`height`/`top`/`left`/`margin`/`padding`/`grid-template-*` per frame (use FLIP inverse-transform projection when layout bounds change), or animate `blur()` / `backdrop-filter` radius over large areas.
  - Apply `will-change: transform, opacity` **only** just before/during active motion and clear on `transitionend` (permanent `will-change` across lists exhausts GPU tile memory). Pause off-screen infinite loops (`IntersectionObserver` / `document.hidden`).
  - Under `@media (prefers-reduced-motion: reduce)`, strip spatial translation, zoom, parallax, and auto-play motion while **preserving state-change clarity** via instant updates or `<= 120ms` non-moving opacity crossfades (do not hide loading/active feedback completely).

## 3. Two-Phase Pointer Gestures (Track vs. Release)

Model every swipe, sheet drag, drawer pull, or reorder gesture as a strict two-phase state machine via Pointer Events (`setPointerCapture(e.pointerId)` + `pointercancel` recovery):

1. **Phase 1 — `Track` (pointer down $\to$ move)**:
   - Write **`element.style.transform = translate3d(...)` directly 1:1** with pointer delta inside the event/rAF path (**`0ms` transition**, **no** spring lag chasing the finger, **no** React/framework component re-render per `pointermove`, and **never** write per-frame drag coordinates to a root/parent CSS custom property where style recalculation cascades across hundreds of descendants).
   - Apply asymptotic **rubber-band resistance** past non-dismissable bounds: $\Delta' = d_{\max} \cdot \left(1 - \frac{1}{1 + c \cdot |\Delta| / d_{\max}}\right)$ (or `~0.15–0.25` damping factor) so boundaries feel physical rather than frozen.
   - Lock axis intent after a `4–8px` slop threshold so vertical scrolling never triggers accidental horizontal swipe actions.
2. **Phase 2 — `Release` (`pointerup` / `pointercancel`)**:
   - Compute release velocity $v_0$ (`px/ms`) over a sliding `50–100ms` sample ring buffer (never first-to-last total average, which zeroes out when the user pauses before flicking).
   - Commit dismiss/snap if **either** displacement exceeds threshold (`e.g. > 35–45%` of extent) **or** directional flick velocity exceeds threshold (`e.g. |v_0| >= 0.4–0.6 px/ms` in the dismiss direction; cancel dismiss if user flicks *back* toward open even past midpoint).
   - Hand off to a **velocity-seeded low-bounce spring** (e.g. `duration ~ 0.4–0.5s, bounce <= 0.15–0.2` or critically/slightly-underdamped mass-spring-damper seeded with initial velocity $v_0$) so release trajectory is $C^1$-continuous with finger velocity. On `pointercancel`, revert cleanly to the last committed snap point without firing destructive actions.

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
