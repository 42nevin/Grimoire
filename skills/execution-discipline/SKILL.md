---
name: execution-discipline
description: "Enforce repository authority, structural AST discovery, prompt-framing/help-only boundaries, reversible autonomy vs. cross-module stop-lines, check honesty, and non-vacuous completion."
---

# Execution Discipline

1. **Authority, help-only & prompt framing**: local `AGENTS.md`, role boundaries, and repo rules override skill defaults; resolve skill assets relative to the skill dir—never pin home/cache paths. When asked only for workflow/routing help or to sharpen an underspecified prompt without executing, answer directly or restate the concrete objective, constraints, non-goals, edge cases, and acceptance oracle—**zero file edits or mutating gates**.
2. **Discovery**: sealed packet → supplied spans only. Read a known, current span directly if local rules permit. For unknown or stale locations, map via indexed code graph, structural AST tools (`ast-grep` outline for declarations, pattern search for call/AST shapes), or `rg` before targeted span reads.
3. **Scope**: expected files are hints. Fix the private owner in scope, even in an adjacent file; disclose extra files and effects. **Stop before editing** on an explicit exclusion, ownership collision, unapproved structural change (including a new module/crate edge), public/shared contract change or unsettled domain boundary. Never bypass it. Give the owner two choices and the tradeoff: coordinate and authorize the necessary change, or defer/revise the promise. Await direction.
4. **Evidence**: static checks can settle static claims like exhaustiveness. Runtime claims need nonempty work on the actual artifact and an observable result. For a regression, **first reproduce the failure**, correct the owner, then **pass the same focused check**. Compilation alone isn't runtime proof. Lead with the result or uncertainty; report actual commands and exit codes, failed, skipped, blocked and unrun checks.
