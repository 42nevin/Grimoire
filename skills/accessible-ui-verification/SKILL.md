---
name: accessible-ui-verification
description: "Design or verify accessible responsive UI against existing tokens, primitives, interaction states and rendered evidence."
---

# Accessible UI verification

Inspect theme tokens (color/spacing/radius etc.), primitives (Button/Input/Card), package/CSS stack and nearby typography, layout and motion before coding. Stay in one design system; reuse semantic tokens and existing primitives, transitions and spacing scale (8 px fallback only). No hardcoded substitutes for tokens.

- **Accessibility:** WCAG AA contrast (4.5:1 normal text, 3:1 large text and essential UI), visible `:focus-visible` on all interactive elements, semantic HTML before ARIA, heading hierarchy, accessible names, keyboard operability per component pattern, no color-only meaning.
- **States/layout:** default/hover/active/focus/disabled/loading/actionable error; empty/sparse/dense/success. Mobile touch targets, no overlap/nested-scroll traps on narrow layouts, explicit image dimensions. Preserve focus, drafts, scroll and context across updates. Visible interaction feedback ≤100 ms; actionable inline explanations over tooltips.
- **Visual discipline:** content first, compact chrome/generous padding, precise alignment and neutral dual-theme surfaces. Hierarchy via size/space/contrast; restrained layered shadows; nested radius ≤ parent radius minus padding. Avoid conflicting libraries, arbitrary accents, warm grays, decorative left borders, bottom borders on rounded controls, heavy outlines and redundant labels/counters. Prefer inline edit/action over more buttons and dialogs where clear.
- **Motion:** list specific transition properties, never `transition: all`; honor `prefers-reduced-motion`. Prefer CSS compositor transforms/opacity to JS animation; directional transitions must not disrupt focus.
- **Proof:** inspect rendered result, keyboard/focus/labels/contrast, viewport widths, both supported themes, component/token consistency and high-risk states. Reuse exact matching evidence. Authorized live CU goes to [gui-e2e-verification](../gui-e2e-verification/SKILL.md); non-GUI verification goes to [local-verification-run](../local-verification-run/SKILL.md) when required; no new permission from this leaf. Prefer repeatable E2E evidence for complex flows; isolated tests target failure modes/branching/data contracts, not CSS class or implementation mirrors. Report observed state, evidence, limitations and tradeoffs via parent; before/after screenshots when helpful.
