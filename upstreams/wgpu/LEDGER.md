# Upstream Lock & Distillation Ledger (`wgpu`)

- **Upstream**: `https://github.com/gfx-rs/wgpu.git` (`trunk` @ `531cba5c8f7e8739b9243d8df7769bb6b3ff6778`, `2026-12-17T15:12:36Z`)
- **Locked Snapshot**: `7` files, `36308` bytes, `tree_sha256=bef912d59e2b8649...`
- **Triaged Units**: `6` total (`guide`=6)
- **Disposition Breakdown**: `distilled_into`=3, `reference_only`=3

## 1. Coding-Agent & Harness Guides (6)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `managing-cargo-dependencies` | `reference_only` | `P3` | `skills/gpu-rendering-craft/SKILL.md` | Repository-internal wgpu Cargo/merge-queue/release maintenance workflow kept as reference. |
| `merge-queue` | `reference_only` | `P3` | `skills/gpu-rendering-craft/SKILL.md` | Repository-internal wgpu Cargo/merge-queue/release maintenance workflow kept as reference. |
| `release-checklist` | `reference_only` | `P3` | `skills/gpu-rendering-craft/SKILL.md` | Repository-internal wgpu Cargo/merge-queue/release maintenance workflow kept as reference. |
| `review-checklist` | `distilled_into` | `none` | `skills/gpu-rendering-craft/SKILL.md`, `skills/gpu-rendering-craft/references/uploads-alignment-and-readback.md` | Offscreen GPU validation, 256B-padded readback golden-image tolerance checks, backend validation layers, and zero-initialization verification distilled into gpu-rendering-craft. |
| `running-tests-on-android-and-ios` | `distilled_into` | `none` | `skills/gpu-rendering-craft/SKILL.md`, `skills/gpu-rendering-craft/references/uploads-alignment-and-readback.md` | Offscreen GPU validation, 256B-padded readback golden-image tolerance checks, backend validation layers, and zero-initialization verification distilled into gpu-rendering-craft. |
| `testing` | `distilled_into` | `none` | `skills/gpu-rendering-craft/SKILL.md`, `skills/gpu-rendering-craft/references/uploads-alignment-and-readback.md` | Offscreen GPU validation, 256B-padded readback golden-image tolerance checks, backend validation layers, and zero-initialization verification distilled into gpu-rendering-craft. |
