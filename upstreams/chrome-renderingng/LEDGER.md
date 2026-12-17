# Upstream Lock & Distillation Ledger (`chrome-renderingng`)

- **Upstream**: `https://developer.chrome.com/docs/chromium` (`current` @ `3ba35c3dba461161bd91b4edb233ff3768def458`, `2021-08-24T07:00:00+00:00`)
- **Locked Snapshot**: `3` files, `451781` bytes, `tree_sha256=23c1375957accf48...`
- **Triaged Units**: `3` total (`guide`=3)
- **Disposition Breakdown**: `distilled_into`=3

## 1. Coding-Agent & Harness Guides (3)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `renderingng` | `distilled_into` | `none` | `skills/typescript-craft/SKILL.md`, `skills/typescript-craft/references/layout-and-rendering-pipeline.md` | Browser rendering pipeline stages (DOM/Style -> immutable Layout fragment tree -> Pre-paint -> Paint display lists -> Commit -> Compositor Viz/Raster/Draw), 4 sparse compositor property trees (transform, clip, effect, scroll), forced-reflow batching, layer/filter memory traps, passive scroll hit-testing, containment/stacking traps, and devicePixelContentBoxSize canvas crispness distilled into typescript-craft. |
| `renderingng-architecture` | `distilled_into` | `none` | `skills/typescript-craft/SKILL.md`, `skills/typescript-craft/references/layout-and-rendering-pipeline.md` | Browser rendering pipeline stages (DOM/Style -> immutable Layout fragment tree -> Pre-paint -> Paint display lists -> Commit -> Compositor Viz/Raster/Draw), 4 sparse compositor property trees (transform, clip, effect, scroll), forced-reflow batching, layer/filter memory traps, passive scroll hit-testing, containment/stacking traps, and devicePixelContentBoxSize canvas crispness distilled into typescript-craft. |
| `renderingng-data-structures` | `distilled_into` | `none` | `skills/typescript-craft/SKILL.md`, `skills/typescript-craft/references/layout-and-rendering-pipeline.md` | Browser rendering pipeline stages (DOM/Style -> immutable Layout fragment tree -> Pre-paint -> Paint display lists -> Commit -> Compositor Viz/Raster/Draw), 4 sparse compositor property trees (transform, clip, effect, scroll), forced-reflow batching, layer/filter memory traps, passive scroll hit-testing, containment/stacking traps, and devicePixelContentBoxSize canvas crispness distilled into typescript-craft. |
