---
name: execution-discipline
description: "Repository authority, read-only AST discovery (ast-grep outline/run/scan), help-only stops, scope stops, check honesty, non-vacuity."
---

# Execution Discipline

1. **Authority & non-executing**: local `AGENTS.md`, role boundaries and repo rules win; resolve assets relative to skill dir (no home/cache pins). Project-evidence read leases limit repo files, **not** trusted `meta_skill` procedure reads (no repo/memory discovery via them); explicit Tourney closed-book or tool-ban allowlists win (supply procedures in packet or hold). For routing/help, [prompt sharpening](../ars-trivii/SKILL.md) or pre-coding [proposal alignment](../spec-workflow/SKILL.md#5-interactive-proposal-alignment-principal-in-the-loop) alone, answer only (**no edits/mutating gates**).
2. **Read-only discovery**: sealed packet -> supplied spans only. Read known current spans directly when allowed; for unknown/stale sites map via code graph first, then `ast-grep`, then `rg` (disclose missing binaries once, fall back) before targeted reads. Never ask Principal what repo/host inspection answers; read until it stops improving decisions.
   - `ast-grep outline`: syntax-only declarations, imports/exports, direct members (no refs/types/call graph); `ast-grep run -p '<PAT>' --lang <LANG>`: call/AST shapes.
   - Metavars (sole node): `$VAR` (1 named; repeated `$A` = structural), `$$$ARGS` (0+), `$_` (non-capturing), `$$OP` (also unnamed). Valid-AST trap (0 hits != absent): qualified paths (`env::var` misses `std::env::var`), Go `os.Exit($$$)` (`context`+`selector`), bodyless TS `function` (`function_signature`), lang `kind`s—check a known snippet via `--debug-query=pattern|cst|sexp --lang <LANG>`.
   - **Never `-U`/`--update-all` during discovery.** YAML rules (`inside`/`has`/`not`/`all`/`any`, `stopBy: end`, `fix`): [references/ast-grep-rules.md](references/ast-grep-rules.md); AST CI gates stay in `verification-craft/references/harness.md`.
3. **Scope**: expected files are hints; fix private owner in scope (incl. adjacent file) and disclose extra files/effects. **Stop before editing** on exclusions, ownership collisions, unapproved structural/module/crate edges, public/shared contracts or unsettled boundaries—give owner 2 choices + tradeoff (authorize vs defer/revise).
4. **Evidence & non-vacuity floor**:
   - Check *which independently expected items reached a production assertion*: `executed > 0`, distinct expected `A,B` (reject empty matrices, `A,A` for `A,B`, unasserted rows, collapsed 24,640 histories with `<= 1,290` distinct).
   - Prove oracle bites via seeded disagreement / 1-line red boundary mutant (defeating aliased `opt_b=opt_a`).
   - Static checks settle static claims (exhaustiveness); runtime claims run intended RED -> smallest fix -> same GREEN on real artifact (compile != runtime proof). Report exact commands, exits and failed/skipped/blocked/unrun checks.
