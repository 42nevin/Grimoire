---
name: accessible-ui-verification
description: "Design or verify accessible, experience-first responsive UI and pixel-exact visual-parity migrations against existing tokens, primitives, interaction states and rendered evidence."
---

# Accessible UI Verification

Start from the product’s semantic tokens, primitives, typography and motion. Reuse that system; do not introduce a second kit or hardcoded token substitutes.

- **Experience & variants**: optimize core-loop clarity and prompt feedback (inline guidance over tooltips; fewer polished controls over toggle sprawl). Compare **2–3 throwaway variants** only on novel unsettled interactions (not settled patterns).
- **WCAG AA**: `>= 4.5:1` text contrast (`>= 3:1` large text/controls), semantic HTML before ARIA, heading hierarchy, accessible icon names, full keyboard + `:focus-visible`, `0` color-only cues.
- **States, layout & motion**: cover `default/hover/active/focus/disabled/loading/actionable-error` + `empty/sparse/dense/success`; touch targets, explicit media sizes, `0` overlap/nested-scroll traps; preserve focus/drafts/scroll on update; prefer `transform`/`opacity` (never `transition: all`) honoring `prefers-reduced-motion`.
- **Explicit parity migrations only**: freeze reference renders across required states, themes and viewports **before editing**. Migrate shared primitives first, then one component per owner. Match the agreed oracle (`pixel-diff == 0` for exact parity); never regenerate, loosen tolerances or break semantics to pass. Missing or suspect reference blocks parity claims, not ordinary redesign.
- **Proof & routing**: name the expected targets and states; wait for real readiness and verify populated renders, keyboard/focus and themes. Missing targets or unresolved misses preclude a pass. [Gridlines](../interface-design-craft/scripts/gridline-ink-probe.js) diagnose layout, not glyph ink. [Overflow](../interface-design-craft/scripts/viewport-sweep-probe.js) samples widths; include breakpoints and neighbors. Neither exit proves coverage. Route UI/UX tokens, optical geometry, forms, motion choreography, and WAI-ARIA widget state machines to [interface-design-craft](../interface-design-craft/SKILL.md), charts/tables/small multiples to [data-visualization-craft](../data-visualization-craft/SKILL.md), browser layout/compositor mechanics to [typescript-craft](../typescript-craft/SKILL.md), live desktop E2E to [gui-e2e-verification](../gui-e2e-verification/SKILL.md), and non-GUI suites to [local-verification-run](../local-verification-run/SKILL.md); test contracts/failure modes over CSS-class mirrors.
