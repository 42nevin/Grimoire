---
name: static-fact-pack
description: "Gather a bounded verbatim fact pack, trace current architecture and extension placement, run git-provenance archaeology, or synthesize plain-language subsystem explanations strictly read-only."
---

# Static Fact Pack

**Read-only checkout and Git.** Answer a known, current span directly: cite revision, location and fact, then stop. Don't infer intent.

- **Unknown path**: pin revision and scope. Map entrypoints, owners, data flow and seams using the existing code index first. Confirm exact `file:symbol:line` spans, guards, callers and fixture entrypoints. Use `ast-grep outline/run/scan` (never `-U`) for structure or large files, `rg` for text/config/macros. Distinguish absent from unsearched.
- **Why, if asked**: check `git log -S`/`-L`, blame and PR history. Separate verbatim rationale, labeled inference and unknowns. Teach from verified mechanics; don't invent a history.
- **Handoff**: measure UTF-8 bytes (QuickJS: `unescape(encodeURIComponent(s)).length`). Up to `4 KB` inline; for overflow retain the verbatim pack in an authorized **new dated** note or record and return a short pointer (`<= 10` lines). Never overwrite an existing note. Identify any proposed smoke as **unrun**.
- **During actual collection**: batch discovery (`1–3` sweeps, `<= 40` calls/slice), use isolated scratch for `git merge-tree` census, keep smoke suggestions short (`<= 60 s`). Only route actual requests to run gates (`[ROUTE GATE EXECUTION TO TEST-RUNNER]`) or diagnose causes (`[ROUTE ROOT-CAUSE DEBUG TO SHERLOCK]`). Planning a check isn't an execution request.
