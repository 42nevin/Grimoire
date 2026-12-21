---
name: accessible-ui-verification
description: "Design or verify accessible, experience-first responsive UI and pixel-exact visual-parity migrations against existing tokens, primitives, interaction states and rendered evidence."
---

# Accessible UI Verification

Inspect existing semantic tokens, primitives (`Button`/`Input`/`Card`), CSS stack, typography, and motion before coding; stay in one design system (8 px fallback only; **`0` hardcoded hex/px token substitutes**).

- **Experience & variants**: optimize core-loop clarity and `<= 100 ms` feedback (inline guidance over tooltips; fewer polished controls over toggle sprawl). Compare **2–3 throwaway variants** only on novel unsettled interactions (not settled patterns).
- **WCAG AA**: `>= 4.5:1` text contrast (`>= 3:1` large text/controls), semantic HTML before ARIA, heading hierarchy, accessible icon names, full keyboard + `:focus-visible`, `0` color-only cues.
- **States, layout & motion**: cover `default/hover/active/focus/disabled/loading/actionable-error` + `empty/sparse/dense/success`; touch targets, explicit media sizes, `0` overlap/nested-scroll traps; preserve focus/drafts/scroll on update; animate `transform`/`opacity` only (never `transition: all`) honoring `prefers-reduced-motion`.
- **Visual-parity migrations**: capture an **immutable reference screenshot baseline across states/themes/viewports before editing** (missing baseline blocks parity claims). Migrate primitives first, then 1 component/owner, asserting **automated `pixel-diff == 0`** (never eyeball, regenerate baselines, loosen thresholds, or bend semantics to pass—stop and ask on suspect baselines).
- **Proof & routing**: verify rendered UI across viewports, themes, and keyboard/focus (using `interface-design-craft` probes [gridline-ink-probe.js](../interface-design-craft/scripts/gridline-ink-probe.js) for `<= 1px` ink rails and [viewport-sweep-probe.js](../interface-design-craft/scripts/viewport-sweep-probe.js) for `320..1920px` overflow/`@container` sweeps when running headless Playwright checks); route UI/UX tokens, optical geometry, forms, motion choreography, and WAI-ARIA widget state machines to [interface-design-craft](../interface-design-craft/SKILL.md), charts/tables/small multiples to [data-visualization-craft](../data-visualization-craft/SKILL.md), browser layout/compositor mechanics to [typescript-craft](../typescript-craft/SKILL.md), live desktop E2E to [gui-e2e-verification](../gui-e2e-verification/SKILL.md), and non-GUI suites to [local-verification-run](../local-verification-run/SKILL.md); test contracts/failure modes over CSS-class mirrors.
