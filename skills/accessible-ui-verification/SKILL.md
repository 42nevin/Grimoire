---
name: accessible-ui-verification
description: "Design or verify accessible, experience-first responsive UI and pixel-exact visual-parity migrations against existing tokens, primitives, interaction states and rendered evidence."
---

# Accessible UI Verification

Inspect existing semantic tokens (color/spacing/radius), primitives (`Button`/`Input`/`Card`), CSS stack, typography, and motion before coding. Stay in one design system (8 px spacing fallback only; **zero** hardcoded hex/px substitutes for tokens).

- **Experience-first & design space**: optimize end-user core-loop clarity and responsiveness (`<= 100 ms` feedback; inline actionable guidance over tooltips)—fewer justified, polished controls beat rough toggle sprawl. For a novel, unsettled interaction, compare **2–3 distinct throwaway variants** side by side before production code. First use of an already specified pattern is not a design fork.
- **WCAG AA & semantics**: `>= 4.5:1` text contrast (`>= 3:1` large text/UI controls), semantic HTML before ARIA, heading order, accessible names on icon controls, full keyboard operability + visible `:focus-visible`, zero color-only meaning.
- **States, layout & motion**: cover `default/hover/active/focus/disabled/loading/actionable-error` and `empty/sparse/dense/success`; mobile touch targets, explicit media dimensions, zero overlap or nested-scroll traps; preserve focus/drafts/scroll across updates. Animate explicit compositor properties (`transform`/`opacity`)—never `transition: all`—and honor `prefers-reduced-motion`.
- **Visual-parity migrations**: capture an **immutable reference screenshot baseline across states/themes/viewports before editing code** (missing baseline blocks parity claims). Migrate shared primitives first, then one component per isolated owner, verifying via **automated image diff (`pixel-diff == 0`)**—never by eye, and **never tamper with/regenerate baselines, loosen diff thresholds, or alter semantics to force green** (stop and ask if a baseline looks defective).
- **Proof & routing**: inspect rendered UI across viewports, both themes, and keyboard/focus flows. Route authorized live desktop flows to [gui-e2e-verification](../gui-e2e-verification/SKILL.md) and non-GUI gates to [local-verification-run](../local-verification-run/SKILL.md). Test failure modes/data contracts rather than CSS-class mirrors.
