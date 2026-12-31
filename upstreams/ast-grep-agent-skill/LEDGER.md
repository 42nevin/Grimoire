# Upstream Lock & Distillation Ledger (`ast-grep-agent-skill`)

- **Upstream**: `https://github.com/ast-grep/agent-skill.git` (`main` @ `eeaf83b410a230308f611dccdb8c701c1c667e20`, `2026-12-10T11:52:48-05:00`)
- **Locked Snapshot**: `3` files, `30985` bytes, `tree_sha256=4b557c06679c6c8a...`
- **Triaged Units**: `3` total (`skill`=2, `guide`=1)
- **Disposition Breakdown**: `distilled_into`=3

## 1. Operational Skills (2)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `ast-grep` | `distilled_into` | `none` | `skills/execution-discipline/SKILL.md`, `skills/execution-discipline/references/ast-grep-rules.md` | Distilled official MIT ast-grep structural search workflow (run -p for call/AST shapes, metavariables, valid-AST zero-match traps, --debug-query inspection, strict read-only discovery with no -U rewrites, and scan inline/YAML rules) into standalone execution-discipline and references/ast-grep-rules.md. |
| `ast-grep-outline` | `distilled_into` | `none` | `skills/execution-discipline/SKILL.md`, `skills/execution-discipline/references/ast-grep-rules.md` | Distilled official MIT ast-grep outline guidance (cheap syntax-only declarations, imports/exports, direct members, argument guide, jq member filtering, and non-resolution limits) into execution-discipline and references/ast-grep-rules.md. |

## 2. Coding-Agent & Harness Guides (1)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `ast-grep-rule_reference` | `distilled_into` | `none` | `skills/execution-discipline/references/ast-grep-rules.md` | Distilled official MIT ast-grep YAML rule reference (atomic pattern/kind/regex/nthChild/range, relational inside/has/precedes/follows with stopBy/field, composite all/any/not/matches, metavariables $VAR/$$VAR/$$$ARGS/$_, constraints, and fix/transform reference) into execution-discipline/references/ast-grep-rules.md while keeping CI/repo AST gate validation in verification-harness-design. |
