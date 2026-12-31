# Upstream Lock & Distillation Ledger (`uv`)

- **Upstream**: `https://github.com/astral-sh/uv.git` (`main` @ `21383005a9f782acf05b574b0b3e6de091d59688`, `2026-12-16T13:17:50Z`)
- **Locked Snapshot**: `1` files, `4258` bytes, `tree_sha256=be5c80fc99240dd3...`
- **Triaged Units**: `1` total (`instruction`=1)
- **Disposition Breakdown**: `distilled_into`=1

## 1. Root Instructions (1)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `AGENTS` | `distilled_into` | `none` | `skills/implementation-craft/SKILL.md`, `skills/verification-craft/references/unit.md`, `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/idioms-api-and-lints.md`, `skills/rust-craft/references/testing-snapshots-and-porting.md` | Diff-independent comment hygiene (zero prompt leakage, concrete compatibility constraint + response) and layer-owned explicit integration snapshot rules distilled into implementation-craft and xunit-test-patterns; exhaustive match over matches!, let-chains, #[expect], shape-dispatched untagged Serde enums, cargo update --precise, cargo xwin clippy, and insta CLI snapshot rules distilled into rust-craft. |
