# Distillation Plan: `astral-sh/uv` (`AGENTS.md`)

- **Upstream**: `https://github.com/astral-sh/uv.git` (`main` @ `21383005a9f782acf05b574b0b3e6de091d59688`)
- **Partition Axis**: Separate cross-language snapshot/integration test design and diff-independent comment hygiene (Public Skills) from Rust/Cargo-specific patterns (`#[expect]` over `#[allow]`, exhaustive `match` without `_` over `matches!`, `let`-chains, shape-dispatched Serde untagged enums, `cargo update --precise`, `cargo xwin clippy`, and debug-default builds) in `skills/rust-craft/`.

## 1. Public Skills Distillation
- **`skills/implementation-craft/SKILL.md`**: Diff-independent comments and PR prose—never leak prompt, conversation, or iteration history; re-read edited comments in the finished file *without* the diff; explain the specific compatibility constraint and how the code responds rather than writing `"preserve existing behavior"`.
- **`skills/xunit-test-patterns/SKILL.md`**: Never run independent integration scenarios inside loops sharing snapshots; never multiply slow integration tests across orthogonal CLI verbosity/alias flags whose parsing belongs in unit tests for their owning layer; check existing test coverage before adding duplicate tests.

## 2. Self-Maintained Rust Skill (`skills/rust-craft/`)
- **`SKILL.md` + `references/idioms-api-and-lints.md` + `references/testing-snapshots-and-porting.md`**: Exhaustive `match` without `_` wildcards on owned enums (over `matches!`), `let`-chains, `#[expect(..., reason)]` over `#[allow]`, shape-dispatched untagged Serde deserialization (avoiding `#[serde(untagged)]` buffering traps), `cargo update -p <pkg> --precise`, `cargo xwin clippy` cross-checks, avoiding unrequested `--release` builds, and never dismissing `main` warnings/failures as pre-existing.
