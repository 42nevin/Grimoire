# Upstream Lock & Distillation Ledger (`lucas-skills`)

- **Upstream**: `https://github.com/lucasmeijer/lucas-skills.git` (`main` @ `fef030e782c9acc4304d5bbbf185610fb03f0bd9`, `2026-11-18T12:49:55+00:00`)
- **Locked Snapshot**: `2` files, `10096` bytes, `tree_sha256=f5c74a57a07652bc...`
- **Triaged Units**: `2` total (`skill`=1, `helper`=1)
- **Disposition Breakdown**: `distilled_into`=1, `excluded`=1

## 1. Operational Skills (1)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `lplan` | `distilled_into` | `none` | `skills/spec-workflow/SKILL.md`, `skills/execution-discipline/SKILL.md`, `skills/index-librorum-prohibitorum/SKILL.md` | Clean-room protocol mechanics only (no verbatim prose or unlicensed HTML): research-before-asking discovery rule, blast-radius-ordered opinionated proposals with lettered alternatives, and terse shorthand feedback semantics (3b unread-tail reshaping, accept, implement). |

## 2. Build & Execution Wrapper Helpers (1)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `lplan-fallback-render.html` | `excluded` | `none` | — | Upstream repository lacks an OSI open-source LICENSE file (all-rights-reserved default) and Grimoire forbids vendoring unlicensed HTML viewers or emitting raw HTML/<details> markup in chat replies. |
