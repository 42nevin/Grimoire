---
name: execution-discipline
description: "Enforce repository authority, structural AST discovery, prompt-framing/help-only boundaries, reversible autonomy vs. cross-module stop-lines, check honesty, and non-vacuous completion."
---

# Execution Discipline

1. **Authority, help-only & prompt framing**: local `AGENTS.md`, role boundaries, and repo rules override skill defaults; resolve skill assets relative to the skill dir—never pin home/cache paths. When asked only for workflow/routing help or to sharpen an underspecified prompt without executing, answer directly or restate the concrete objective, constraints, non-goals, edge cases, and acceptance oracle—**zero file edits or mutating gates**.
2. **Discovery**: sealed packet → supplied spans only. Read a known, current span directly if local rules permit. For unknown or stale locations, map via indexed code graph, structural AST tools (`ast-grep` outline for declarations, pattern search for call/AST shapes), or `rg` before targeted span reads.
3. **Autonomy vs stop-line**: execute reversible in-scope choices autonomously. **Stop before editing** on unapproved structural (including cross-module or cross-crate) or public-contract changes, or unsettled domain boundaries. No workaround that violates the contract. State the obstacle, required change and tradeoff; wait for direction.
4. **Honest non-vacuous completion**: static evidence can settle static claims (e.g. exhaustiveness). Runtime completion requires nonempty relevant work on the real artifact and an observable oracle, not `"it compiles"`. Report command and exit code. Lead with outcome and uncertainty; state failed, skipped, blocked and unrun checks.
