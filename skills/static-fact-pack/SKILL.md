---
name: static-fact-pack
description: "Gather a bounded verbatim fact pack, trace current architecture and extension placement, run git-provenance archaeology, or synthesize plain-language subsystem explanations strictly read-only."
---

# Static Fact Pack

Skip heavy sweeps for small known slices. Strictly read-only checkout/Git; append new dated reports only in allowed `records/` or notes (never edit existing records).

1. **Structure, placement & batched search ("how")**: pin `HEAD`/tree SHA + question (`1–3` sweeps, `<= 40` calls/slice) to trace how code works now and where new code belongs (entrypoints, state owners, data flow, extension seams). Prefer `.codegraph/` first; use `ast-grep outline/run/scan` (never `-U`) on AST/`> 400`-line files, `rg` on small text/config/macros, and non-mutating `git merge-tree` for merge census.
2. **Provenance archaeology & plain-language teaching ("why" & "teach")**: trace suspect constants, thresholds, guards, or boundaries via `git log -S` / `-L`, `git blame`, and commit/PR records—strictly separating **verbatim author rationale**, **explicitly labeled inferences**, and **what the record leaves unanswered**. When asked to explain or teach a subsystem or change, synthesize current mechanics and verified provenance into a clear, jargon-free mental model grounded in exact symbols and spans.
3. **Bounded output**: verbatim snippets with `file:line`, `HEAD`/tree SHA, provenance commits/PRs, `#[cfg]`/callers/guards, and (for `implementor`) fixture entry points + an **unexecuted** `<= 60 s` smoke command; separate absent evidence from unsearched areas. Cap inline output at `<= 4 KB` UTF-8 (else note + `<= 10`-line parent link). Count bytes, not characters. In QuickJS without a UTF-8 encoder use `unescape(encodeURIComponent(s)).length`, not Node APIs.
4. **No execution or root-cause rulings**: emit `[ROUTE GATE EXECUTION TO TEST-RUNNER]` for test runs and `[ROUTE ROOT-CAUSE DEBUG TO SHERLOCK]` for causal debugging.
