---
name: change-review
description: "Review a pull request diff for high-confidence actionable regressions, and recheck fixes without editing code."
---

# Change review

This is changed-line PR review, not [built-wave QA](../qa-verification-protocol/SKILL.md). Read diff, surrounding code and callers before judging. Prefer low noise to coverage. Findings must be objective, reachable, high confidence and anchored to changed lines only.

- Focus: bugs/edge cases/nulls/crashes, security/validation/auth, functional or API contract regressions, data integrity/races. Security findings are defensive and source-grounded; no exploit reproduction.
- Skip style/readability/naming, deterministic compiler/build/import errors, ordinary perf, architectural debate, generic test coverage, TODOs/placeholders and low-value typos. Deduplicate root causes; note "also applies to other locations in the PR."
- One specific, constructive, actionable comment ≤2 sentences per finding; 🔴 high, 🟠 medium, 🟡 low. No qualifying findings → no comments/tasks, `✅ Approved`. Do not post remotely without authorization.
- Use empty Spec if authorized, otherwise note `PR Review #<number>`. Include 1–2 sentence summary and verdict (`✅ Approved`, `⚠️ Needs Changes`, `❌ Request Changes`). One `@@@task` per finding where task creation is allowed: severity/title, explanation, Suggested Fix and changed-line reference (filePath + startLine/endLine in supported reference block).
- Do not edit source. Handoff findings as tasks or delegate by ID to explicit authorized implementor per dispatch rules. Review fixes and reuse matching checks before reporting.
