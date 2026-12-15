---
name: execution-discipline
description: "Enforce repository authority, AST discovery, reversible autonomy vs. cross-module stop-lines, check honesty, and non-vacuous completion on engineering turns."
---

# Execution Discipline

1. **Authority & portability**: local `AGENTS.md`, role boundaries, and repo rules override external skill defaults; resolve skill assets relative to the skill dir—never pin home/cache paths.
2. **Discovery**: sealed packet → supplied spans only. Read a known, current span directly if local rules permit. For unknown or stale locations, map via graph, AST (`ast-grep-code-search` shapes, `use-ast-grep-outline` declarations) or `rg` before targeted reads.
3. **Autonomy vs stop-line**: execute reversible in-scope choices autonomously. **Stop before editing** on unapproved structural (including cross-module or cross-crate) or public-contract changes, or unsettled domain boundaries. No workaround that violates the contract. State the obstacle, required change and tradeoff; wait for direction.
4. **Honest non-vacuous completion**: static evidence can settle static claims (e.g. exhaustiveness). Runtime completion requires nonempty relevant work on the real artifact and an observable oracle, not `"it compiles"`. Report command and exit code. Lead with outcome and uncertainty; state failed, skipped, blocked and unrun checks.
