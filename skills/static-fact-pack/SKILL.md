---
name: static-fact-pack
description: "Gather a bounded verbatim fact pack and git-provenance archaeology for a large unfamiliar multi-file, archive, dependency, guard, or merge census."
---

# Static Fact Pack

Skip for small known slices. Strictly read-only checkout/Git; append new dated reports only in allowed `records/` or notes (never edit existing records).

1. **Batched search**: pin `HEAD`/tree SHA + question (`1–3` sweeps, `<= 40` calls/slice). Prefer `.codegraph/` first; use `ast-grep outline/run/scan` (never `-U`) on AST/`> 400`-line files, `rg` on small text/config/macros, and non-mutating `git merge-tree` for merge census.
2. **Provenance archaeology ("why")**: trace suspect constants, thresholds, guards, or boundaries via `git log -S` / `-L`, `git blame`, and commit/PR records—strictly separating **verbatim author rationale**, **explicitly labeled inferences**, and **what the record leaves unanswered**.
3. **Bounded output**: verbatim snippets with `file:line`, `HEAD`/tree SHA, provenance commits/PRs, `#[cfg]`/callers/guards, and (for `implementor`) fixture entry points + an **unexecuted** `<= 60 s` smoke command; separate absent evidence from unsearched areas. Cap inline output at `<= 4 KB` UTF-8 (else note + `<= 10`-line parent link). Count bytes, not characters. In QuickJS without a UTF-8 encoder use `unescape(encodeURIComponent(s)).length`, not Node APIs.
4. **No execution or root-cause rulings**: emit `[ROUTE GATE EXECUTION TO TEST-RUNNER]` for test runs and `[ROUTE ROOT-CAUSE DEBUG TO SHERLOCK]` for causal debugging.
