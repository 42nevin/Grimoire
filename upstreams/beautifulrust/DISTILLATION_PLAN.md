# Distillation Plan: `morganlinton/BeautifulRust` (`skills/` + `lints/`)

- **Upstream**: `https://github.com/morganlinton/BeautifulRust.git` (`main` @ `355776404b0a115df476401f86e3cbe2bc9cd15d`)
- **Partition Axis**: Replace external `rust-best-practices` references in `/index` by absorbing all idiomatic Rust writing, App-vs-Library API/error design, drop-in `[workspace.lints]` + `clippy.toml`, Bevy ECS overrides, and C/C++/Python/Go/JS-to-Rust porting workflows into Grimoire's self-maintained `skills/rust-craft/`, while placing cross-language porting & review-intent principles in Public Skills.

## 1. Public Skills Distillation
- **`skills/implementation-craft/SKILL.md`**: Cross-language porting principle—port observable behavior and tests first rather than transliterating source-language mechanics, preserving and flagging uncomprehended quirks rather than silently changing behavior.
- **`skills/change-review/SKILL.md`**: Respect documented deliberate intent/trade-offs (comments, docs, tests) instead of misclassifying documented behavior as a blocking defect.

## 2. Self-Maintained Rust Skill (`skills/rust-craft/`)
- **`SKILL.md` + `references/idioms-api-and-lints.md`**: Synthesizes Rust API Guidelines, Effective Rust, Google Rust Style Guide, Microsoft Pragmatic Rust Guidelines, and Rust Design Patterns while reconciling library rules with `rust-analyzer`/`uv` internal-workspace rules; includes borrow-checker ladder, `[workspace.lints]` + `clippy.toml` (`rust-version >= 1.81`), and Bevy ECS convention overrides + `B0001`/ordering/deferred-`Commands` runtime bug checks.
- **`references/testing-snapshots-and-porting.md`**: Full C/C++/Python/Go/JS -> idiomatic Rust translation rules (especially observable Python `dict` insertion order -> `Vec`/`IndexMap` rather than `HashMap`), proportionality rules (never reimplementing foreign stdlib runtimes), and `PORTING.md` deliverables.
- **`references/unsafe-concurrency-and-ffi-audit.md`**: Rule-cited Rust review hierarchy (`Must fix` / `Should fix` / `Consider`) harmonized with Trail of Bits security clusters.
