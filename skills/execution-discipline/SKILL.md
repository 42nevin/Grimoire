---
name: execution-discipline
description: "Enforce repository authority, structural AST discovery, prompt-framing/help-only boundaries, reversible autonomy vs. cross-module stop-lines, check honesty, and non-vacuous completion."
---

# Execution Discipline

1. **Authority & non-executing modes**: local `AGENTS.md`, role boundaries and repo rules override skill defaults; resolve skill assets relative to skill dir (never pin home/cache paths). For workflow/routing help, [prompt sharpening](../ars-trivii/SKILL.md) or pre-coding [proposal alignment](../spec-workflow/SKILL.md#5-interactive-proposal-alignment-principal-in-the-loop) alone, answer without executing: **no file edits or mutating gates** until implementation is authorized.
2. **Discovery**: sealed packet → supplied spans only. Read known current spans directly when local rules allow; for unknown or stale locations map via indexed code graph, structural AST (`ast-grep` outline for declarations, pattern search for call/AST shapes) or `rg` before targeted reads. Never ask Principal what repo or host inspection answers; read until inspection stops improving decisions or proposals.
3. **Scope**: expected files are hints; fix the private owner in scope (even an adjacent file) and disclose extra files and effects. **Stop before editing** on explicit exclusions, ownership collisions, unapproved structural changes (incl. new module/crate edges), public/shared contract changes or unsettled domain boundaries—never bypass. Give owner two choices + tradeoff (coordinate and authorize change vs defer/revise promise) and await direction.
4. **Evidence**: static checks settle static claims (e.g. exhaustiveness); runtime claims require nonempty work on the actual artifact + observable result. For regressions, **reproduce failure first**, fix owner, then **pass the same focused check** (compile != runtime proof). Report actual commands, exit codes and failed, skipped, blocked or unrun checks.
