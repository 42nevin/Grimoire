# Upstream Lock & Distillation Ledger (`gridlines`)

- **Upstream**: `https://github.com/pritamux/gridlines.git` (`main` @ `ae393199f0adcc1e09fec3f916444b03bf721d15`, `2026-11-22T17:32:55+05:30`)
- **Locked Snapshot**: `3` files, `25550` bytes, `tree_sha256=bd87605431d7fc67...`
- **Triaged Units**: `3` total (`skill`=1, `helper`=2)
- **Disposition Breakdown**: `distilled_into`=3

## 1. Operational Skills (1)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `gridlines` | `distilled_into` | `none` | `skills/interface-design-craft/SKILL.md` | <=1px visible ink-bound alignment tolerance, two-rail box_rail = text_rail - control_inline_padding geometry, sidebar/toolbar guide rails, and negative-space-first grouping. |

## 2. Build & Execution Wrapper Helpers (2)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `gridlines-audit.mjs` | `distilled_into` | `P1` | `skills/interface-design-craft/scripts/gridline-ink-probe.js`, `skills/interface-design-craft/SKILL.md` | Distilled SVG getBBox+CTM+strokeWidth ink-edge measurement, two-rail lead/box/label/trailing alignment histogram, >=2px outlier detector, and optional Playwright capture CLI into skills/interface-design-craft/scripts/gridline-ink-probe.js. |
| `gridlines-probe.js` | `distilled_into` | `P1` | `skills/interface-design-craft/scripts/gridline-ink-probe.js`, `skills/interface-design-craft/SKILL.md` | Distilled SVG getBBox+CTM+strokeWidth ink-edge measurement, two-rail lead/box/label/trailing alignment histogram, >=2px outlier detector, and optional Playwright capture CLI into skills/interface-design-craft/scripts/gridline-ink-probe.js. |
