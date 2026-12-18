# Upstream Lock & Distillation Ledger (`abseil-fast`)

- **Upstream**: `https://github.com/abseil/abseil.github.io.git` (`master` @ `e9e24835cb889fe25251cb9ec6d51b79233e358d`, `2026-02-10T12:13:13-05:00`)
- **Locked Snapshot**: `2` files, `210351` bytes, `tree_sha256=8d6fb4fa72e35f3b...`
- **Triaged Units**: `1` total (`guideline`=1)
- **Disposition Breakdown**: `distilled_into`=1

## 1. Engineering & Execution Guidelines (1)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `fast-hints` | `distilled_into` | `none` | `skills/find-code-optimization-opportunities/SKILL.md`, `skills/find-code-optimization-opportunities/references/data-layout-and-allocation-tactics.md`, `skills/implementation-craft/SKILL.md`, `skills/rust-craft/SKILL.md`, `skills/cpp-craft/SKILL.md`, `skills/swift-craft/SKILL.md` | Public vs stack split: flat-profile compounding, hardware latency anchors, bulk APIs, thread-compatible defaults, u32 indices over 64-bit pointers, flat open-addressed/compound-key maps, SBO/arena/scratch-clear reuse, 0/1 fast paths, cold failure outlining, and false-sharing rules distilled across public optimization/craft skills and Rust/C++/Swift stack leaves. |
