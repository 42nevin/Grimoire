---
name: interface-design-craft
description: "Design or implement interfaces: existing primitives vs new tokens, optical alignment and hit areas, resilient forms, pending states, motion, touch and accessible keyboard/focus behavior."
---

# Interface Design, Optical Geometry & Interaction Craft

Refs: [Motion choreography, two-phase gestures & mobile-web touch polish](references/motion-and-microinteractions.md); [WAI-ARIA composite widget focus & keyboard state machines](references/aria-widget-state-machines.md). Probes: [scripts/gridline-ink-probe.js](scripts/gridline-ink-probe.js) (layout boxes, estimated SVG geometry; set `CONTAINERS` and `EXPECTED_CONTAINERS`; review `MISS`, `STRICT=1` to fail on offsets), [scripts/viewport-sweep-probe.js](scripts/viewport-sweep-probe.js) (sampled overflow and container crossings; use `--ready` for a visible target, `--at` for transitions ±1px). Companions: `accessible-ui-verification`, `data-visualization-craft`, `typescript-craft`, `text-shaping-and-i18n-craft`, `media-and-color-pipeline`, `apple-workflow`.

## 1. Existing product vs new visual system

- **Existing**: use the active primitive, icon and token kit; do not restyle it to fit a recipe. **Greenfield**: choose a coherent direction grounded in the product and content. Check readability, hierarchy and interactive states in each supported theme.
- **DTCG 2025.10 interchange**: give tokens a type and structured `$value`. Color `components` follow `colorSpace`: `oklch` → `[L, C, h]`, `srgb` → `[R, G, B]`; keep alpha separate. Dimensions use `{ "value": N, "unit": "rem" | "px" }`. Resolve variants consistently across consumers.
- **One possible hierarchy**: primitive scales → semantic roles → component exceptions. Distinguish structural separators from interactive borders and action prominence from brand accent. This layering is a design choice, not a DTCG requirement.

## 2. Optical alignment

- For concentric corners with uniform inset, `r_outer = r_inner + padding + borderWidth`; clamp `r_inner = max(0, r_outer - padding - borderWidth)`. Check actual visual balance; trim icon-side padding only when needed.
- Keep control and surface boundaries legible in light, dark and forced colors. Flat products can use borders or stepped surface contrast; do not rely on shadows alone.
- Match icon weight and size to adjacent type. Under `dir="rtl"` mirror reading-flow arrows and indentation once, not logos, checkmarks, clocks, physical tools or playback controls.
- Compare intended rails (labels, control boxes and icon centers). For aligned text, offset the box by its text inset, including borders. Fix shared drift at the owning inset. DOM ranges measure text layout; inspect rendered pixels when claiming glyph or stroke alignment. Distinguish deliberate optical offsets from defects.
- Keep sidebar labels steady across icon widths. Align related toolbar controls; use space, tint or separators to express grouping without redundancy. Use logical layout properties and align numeric columns with `tabular-nums`.

## 3. Hit Areas, Resilient Forms, Microcopy & Zero-CLS Async States

- **Targets**: WCAG 2.2 AA 2.5.8 calls for at least `24×24` CSS px or a qualifying exception (spacing, equivalent, inline, user-agent control or essential). Use larger touch targets where practical; avoid overlapping hit areas. Keep decorative layers from intercepting input.
- **Form ergonomics & submit validation**: bind every field to a visible `<label>` (never placeholder-only); **never** block `onPaste` or reject characters mid-keystroke; strip incidental spaces/hyphens from OTPs, postcodes, and card numbers before validating. Validate on **submit** (use `novalidate` with custom error UI, avoiding premature first-blur scolding; clear or re-validate inline once an invalid field is edited), preserve all user input on failure, prepend `"Error: "` to `document.title` on page-level submit errors, move focus to a linked **Error Summary** (or the first invalid control), and bind inline messages via `aria-invalid="true"` + `aria-describedby` (`0` red-border-only errors).
- **Input types & unsaved guards**: pair `type`, `inputmode`, and `WCAG 1.3.5` `autocomplete` accurately—use `type="text" inputmode="numeric" autocomplete="one-time-code"` (or `"cc-number"`) for digit codes/cards (**never** `type="number"`, which strips leading zeros and scrolls values accidentally), `inputmode="decimal"` for currency, and `spellcheck="false"` + `autocapitalize="off"` on emails, usernames, and tokens. Guard dirty forms against accidental route/tab unload.
- **Pending buttons & zero-CLS layout**: lock submit button width/height by stacking idle label and pending spinner+verb in one CSS Grid cell (`grid-area: 1 / 1`, toggling `visibility: hidden`—never `display: none`) so neighboring `Cancel` buttons shift **`0px`**. Use `aria-disabled="true"` + click/submit handler short-circuit instead of native `disabled` on focused buttons (preserving keyboard focus instead of dropping to `<body>`), delay spinner appearance `~150ms` to avoid fast-action flicker, and never hold completed UI open waiting for decorative animations. Eliminate CLS with intrinsic `width`/`height` or `aspect-ratio` on `<img>`/`<svg>`/embeds, metric-matched `@font-face` fallbacks (`size-adjust`, `ascent-override`, `descent-override`), `min-w-0` on flex children for `text-overflow: ellipsis`, `scroll-margin-top` on anchored headings, and `keepPreviousData` during sort/filter refetches.
- **Microcopy & locale safety**: write verb-object button labels (`"Delete workspace"`, never `"OK"`/`"Yes"`), destination-specific link text (never `"Click here"` or bare repeated `"Learn more"`), whole-sentence ICU/locale messages + `Intl` formatters (**never** `"Selected " + n + " items"` string concatenation), sentence case by default, toggle labels stating the **ON** condition, real `…` (`U+2026`), and non-breaking spaces in quantities/shortcuts (`10\u00A0MB`, `⌘\u00A0K`).

## 4. Motion Gate, Touch Polish & Composite ARIA State Machines

- **Motion** ([references/motion-and-microinteractions.md](references/motion-and-microinteractions.md)): update focus, keyboard navigation and frequent actions immediately. Choose durations for the product; never block input on animation. Prefer interruptible `transform`/`opacity` transitions, avoid stacked delays, retarget from the current state and honor reduced motion.
- **Gestures & touch**: pair drags with a single-pointer alternative (e.g. Close button for swipe-to-dismiss) unless exempt. Track the pointer directly without per-move layout churn, then settle using distance and velocity. Scope hover to capable inputs; preserve zoom, readable input sizes and safe areas. Choose viewport units and gesture containment for the actual surface.
- **Navigation** ([widget patterns](references/aria-widget-state-machines.md)): use native `<nav>` links and disclosure buttons for collapsible groups, not a menubar. A tablist or tree is one Tab stop; arrows navigate within. In a tree, rove `tabindex`; only parents get `aria-expanded`. Right opens or enters the first child, Left closes or goes to the parent, Up/Down traverse visible nodes.
- **Focus**: a combobox keeps focus for listbox/tree/grid options; update `aria-activedescendant` and scroll the active option into view. Listbox focus need not select. Move DOM focus **into** a dialog popup. A modal cycles Tab/Shift+Tab with the background inert. Consume Escape at the innermost open layer only; restore focus to the invoker or logical successor.

Route rendered checks to `accessible-ui-verification`, charts to `data-visualization-craft`, DOM updates to `typescript-craft`, BiDi/IME to `text-shaping-and-i18n-craft`, HDR pipelines to `media-and-color-pipeline`, native Apple UI to `apple-workflow`.
