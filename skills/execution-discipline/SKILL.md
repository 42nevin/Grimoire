---
name: execution-discipline
description: "Enforce repository authority, AST discovery, reversible autonomy vs. cross-module stop-lines, check honesty, and non-vacuous completion on engineering turns."
---

# Execution Discipline

1. **Authority & portability**: local `AGENTS.md`, role boundaries, and repo rules override external skill defaults; resolve skill assets relative to the skill dir—never pin home/cache paths.
2. **Structured discovery first**: map symbols via code-graph, AST (`ast-grep-code-search` for shapes, `use-ast-grep-outline` for declarations), or `rg` before reading targeted spans.
3. **Autonomy vs stop-line**: execute reversible in-scope choices autonomously; **stop before coding** on unapproved cross-module/cross-crate/public-contract refactors or unsettled domain boundaries (state obstacle, required refactor, tradeoffs, and wait).
4. **Honest non-vacuous completion**: lead with outcome + uncertainty; never omit or downplay failed/skipped/unrun checks; `"done"` requires executed real-artifact oracle proof (never `"it compiles"`).
