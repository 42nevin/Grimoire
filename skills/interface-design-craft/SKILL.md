---
name: interface-design-craft
description: "Design, build, or verify UI, tokens, motion, ARIA, parity."
---

# Interface Design Craft

Abstain non-UI. Bind manifest: design/UI Designer->[references/design.md](references/design.md); WCAG 2.2 AA/parity->[references/verify.md](references/verify.md); mixed->both; missing->hold branch (no sibling).

- **System/stops**: reuse product tokens/primitives/motion (0 hardcoded/2nd kit); conflict-inventory stop before rewriting conflicting shared tokens; redesign stops round 1 for confirmation before round 2; settled micro-edits run directly (0 boards); 2-3 throwaway variants only on novel unsettled UI.
- **WCAG 2.2 AA/motion**: >=4.5:1 text, >=3:1 large (18pt/14pt bold) & controls, >=24x24px (2.5.8), 2.4.11 Focus Not Obscured, 3.3.7 Redundant Entry, 3.3.8 Auth (no paste block), semantic HTML, :focus-visible, 0 color-only, full states, transform/opacity (no transition:all), reduced-motion (scale:none;transform:none, keep opacity).
- **Parity (explicit only)**: freeze immutable refs (states/themes/viewports) **before editing**; primitives first, 1 component/owner; pixel-diff==0 by contract; never regenerate, loosen tolerances, or break semantics. Missing/suspect ref blocks parity, not ordinary redesign.
- **Proof**: verify populated renders, keyboard/focus, themes, responsive widths (or gui-e2e-verification); missing/unexecuted probe or miss never passes. [Gridlines](scripts/gridline-ink-probe.js) layout!=glyph ink; [overflow](scripts/viewport-sweep-probe.js) samples breakpoints+neighbors; exit 0!=coverage.
- **Lints (0 hooks)**: OTP/card/PIN (type=text inputmode=numeric + autocomplete, allow paste): `ast-grep scan --rule skills/interface-design-craft/assets/sg-rules.yml <target>` ([assets/sg-rules.yml](assets/sg-rules.yml); warn exit `0`; .vue/.svelte or missing CLI->manual check, never clean); `node skills/interface-design-craft/scripts/static_motion_scan.mjs <target> --min-score 80` (--strict; missing node->unavailable).

Routes: `data-visualization-craft`, `ars-trivii`, `typescript-craft`, `text-shaping-and-i18n-craft`, `media-and-color-pipeline`, `apple-workflow`, `gui-e2e-verification`, `local-verification-run`.
