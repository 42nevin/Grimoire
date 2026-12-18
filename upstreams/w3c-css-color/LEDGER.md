# Upstream Lock & Distillation Ledger (`w3c-css-color`)

- **Upstream**: `https://www.w3.org/TR` (`current` @ `c4faaa7c2dee344bee430e9fbb316ecde5ba8732`, `2026-12-17T00:22:24+00:00`)
- **Locked Snapshot**: `1` files, `1294427` bytes, `tree_sha256=75e9cb9d5b1b127c...`
- **Triaged Units**: `1` total (`guide`=1)
- **Disposition Breakdown**: `distilled_into`=1

## 1. Coding-Agent & Harness Guides (1)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `css-color-4` | `distilled_into` | `none` | `skills/media-and-color-pipeline/SKILL.md`, `skills/media-and-color-pipeline/references/av-sync-codecs-and-color-spaces.md` | Premultiplied linear-light interpolation/compositing, OKLab/OKLCH perceptual factor separation, achromatic missing-hue handling, and binary-search chroma gamut mapping (deltaE_OK < 0.02 without RGB channel-clipping hue skew) distilled into media-and-color-pipeline. |
