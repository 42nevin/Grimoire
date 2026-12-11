---
name: static-fact-pack
description: "Gather a bounded verbatim fact pack for a large unfamiliar multi-file, archive, dependency, guard, or merge census."
---

# Static fact pack

Skip this hop for a small known slice. Work read-only: no checkout or git mutation; new dated reports may be appended in allowed `records/` or notes, never alter existing records.

1. Pin HEAD/tree SHA and question. Search in 1–3 batched sweeps, ≤40 calls per slice. When `.codegraph/` exists, use CodeGraph first. Use `ast-grep outline/run/scan` (no `-U`) for AST/large (>400-line) files, `rg` for text/config/macros/small files; read docs, notes, records and lockfile APIs as needed. For merge census prefer non-mutating `git merge-tree`.
2. Return minimal verbatim snippets with exact `file:line`, HEAD/tree SHA, conditional compilation (`#[cfg]`), callers and guard overlap as relevant; for implementor include fixture entry points and a ≤60 s smoke command **without running it**. Distinguish absent evidence from unsearched areas. ≤4 KB UTF-8 inline; large census in note plus ≤10-line parent return with link. QuickJS: plain ES2020/JSON; byte count via `unescape(encodeURIComponent(s)).length`, not Buffer/TextEncoder/console/process/require.
3. Static facts only. For execution return `[ROUTE GATE EXECUTION TO TEST-RUNNER]`; for causality return `[ROUTE ROOT-CAUSE DEBUG TO SHERLOCK]`. No reproduction, gate, test, or root-cause verdict.
