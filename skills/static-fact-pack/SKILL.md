---
name: static-fact-pack
description: "Gather a bounded verbatim fact pack, trace current architecture and extension placement, run git-provenance archaeology, or synthesize plain-language subsystem explanations strictly read-only."
---

# Static Fact Pack

Skip heavy sweeps on small known slices. Strictly read-only checkout/Git; append new dated reports only in allowed `records/` or notes (never edit existing records).

1. **Structure & placement ("how")**: pin `HEAD`/tree SHA + question (`1–3` sweeps, `<= 40` calls/slice) mapping entrypoints, state owners, data flow, and extension seams. Use `.codegraph/` first; `ast-grep outline/run/scan` (never `-U`) on AST/`> 400`-line files; `rg` on small text/config/macros; non-mutating `git merge-tree` for merge census.
2. **Provenance & teaching ("why" & "teach")**: trace constants, thresholds, or guards via `git log -S`/`-L`, `git blame`, and PR/commit history—strictly separating **verbatim author rationale**, **labeled inferences**, and **unanswered gaps**. For subsystem teaching, synthesize live mechanics + verified provenance into a clear mental model with exact `file:symbol:line` spans.
3. **Bounded `<= 4 KB` output**: verbatim snippets (`file:line`, `HEAD`/tree SHA, commits/PRs, `#[cfg]`/callers/guards, plus fixture entrypoints + **unexecuted** `<= 60 s` smoke cmd for `implementor`); separate absent evidence from unsearched areas. Measure UTF-8 **bytes** (`<= 4 KB` inline, else note + `<= 10`-line link; in QuickJS use `unescape(encodeURIComponent(s)).length`).
4. **Handoff tags**: `[ROUTE GATE EXECUTION TO TEST-RUNNER]` (test runs) | `[ROUTE ROOT-CAUSE DEBUG TO SHERLOCK]` (causal debugging).
