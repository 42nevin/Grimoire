# Upstream Lock & Distillation Ledger (`beautifulrust`)

- **Upstream**: `https://github.com/morganlinton/BeautifulRust.git` (`main` @ `355776404b0a115df476401f86e3cbe2bc9cd15d`, `2026-12-10T18:04:43-08:00`)
- **Locked Snapshot**: `11` files, `120078` bytes, `tree_sha256=a52de4b5709e709c...`
- **Triaged Units**: `11` total (`skill`=3, `guideline`=2, `guide`=6)
- **Disposition Breakdown**: `distilled_into`=11

## 1. Operational Skills (3)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `rust-best-practices` | `distilled_into` | `none` | `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/idioms-api-and-lints.md` | Core idiomatic Rust synthesis superseded inside Grimoire by self-maintained skills/rust-craft/ (reconciled with rust-analyzer, uv, and Trail of Bits rust-review so /index has zero external rust-best-practices dependency). |
| `rust-port` | `distilled_into` | `none` | `skills/implementation-craft/SKILL.md`, `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/testing-snapshots-and-porting.md` | Cross-language behavior-first & test-first porting discipline distilled into implementation-craft; C/C++/Python/Go/JS-to-Rust construct tables (including Python dict order -> Vec/IndexMap, non-reimplementation of source runtimes, and PORTING.md) distilled into rust-craft. |
| `rust-review` | `distilled_into` | `none` | `skills/change-review/SKILL.md`, `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/unsafe-concurrency-and-ffi-audit.md` | Respecting documented intent as non-blocking trade-offs distilled into change-review; edition/MSRV + App-vs-Library review scoping, Ord/PartialEq/Hash consistency checks, and rule-cited Must-fix/Should-fix/Consider hierarchy distilled into rust-craft. |

## 2. Engineering & Execution Guidelines (2)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `lints-clippy` | `distilled_into` | `none` | `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/idioms-api-and-lints.md` | Tested clippy.toml thresholds (max-fn-params-bools = 0, allow-unwrap-in-tests = true, allow-print-in-tests = true); embedded into rust-craft lint baseline. |
| `lints-lints` | `distilled_into` | `none` | `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/idioms-api-and-lints.md` | Drop-in [workspace.lints] table separating universal safety/idiom warnings (unsafe_op_in_unsafe_fn, undocumented_unsafe_blocks, allow_attributes_without_reason, lossy casts) from library-only lints; distilled into rust-craft. |

## 3. Coding-Agent & Harness Guides (6)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `rust-best-practices-bevy` | `distilled_into` | `none` | `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/idioms-api-and-lints.md` | Bevy ECS scheduler convention exemptions (by-value Res/Query/Commands, prelude, plain-data public Component fields) and compile-clean runtime hazards (B0001 aliasing queries, unordered cross-system state, deferred Commands readback, panicking .single()); distilled into rust-craft. |
| `rust-best-practices-effective-rust` | `distilled_into` | `none` | `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/idioms-api-and-lints.md` | Effective Rust type-system encoding, trait bounds on impls (not structs), generics vs dyn trade-offs, borrow-checker tactics, and additive feature hygiene; distilled into rust-craft. |
| `rust-best-practices-google-rust-style-guide` | `distilled_into` | `none` | `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/idioms-api-and-lints.md` | Google Rust Style Guide naming, accessor conventions, import grouping, and application-vs-library simplicity guidance; reconciled with rust-analyzer in rust-craft. |
| `rust-best-practices-microsoft-rust-guidelines` | `distilled_into` | `none` | `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/idioms-api-and-lints.md` | Microsoft Pragmatic Rust Guidelines on Send/Sync auto-trait static assertions, opaque/structured library errors, panic-on-bug vs Result, async yield/executor neutrality, and flat workspace crate layout; distilled into rust-craft. |
| `rust-best-practices-rust-api-guidelines` | `distilled_into` | `none` | `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/idioms-api-and-lints.md` | Rust API Guidelines C-CONV cost prefixes (as_/to_/into_), C-GETTER, eager standard trait derives, sealed traits, #[non_exhaustive], and ?-based rustdoc examples with # Errors/# Panics/# Safety; distilled into rust-craft. |
| `rust-best-practices-rust-design-patterns` | `distilled_into` | `none` | `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/idioms-api-and-lints.md` | Newtypes, RAII named drop guards (let _guard vs immediate let _), mem::take/replace enum transitions, non-consuming builders, and Deref polymorphism anti-pattern ban; distilled into rust-craft. |
