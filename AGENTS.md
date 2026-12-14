# Grimoire Agent Instructions

Keep committed content portable and project-agnostic. Never include private project codenames, internal ticket or milestone IDs, user-specific paths, or assumptions about a particular host.

## Author skills and specialists

- Optimize for behavior per token. Use canonical pattern names for concepts models reliably recall. Spend words on non-default rules, failure modes, decision boundaries, state transitions and companion-skill routing.
- Keep YAML frontmatter compact and specific about triggers. Make `SKILL.md` sufficient for all mandatory rules and routing, even without references. Put dense lookup tables and catalogs in `references/`.
- Anti-entropy burden of proof: adding a specialist, skill, guard branch, or benchmark check requires evidence of a recurring failure that simplifying or removing the boundary cannot solve; deleting rules proven redundant under blinded `no_skill` or baseline ablation is encouraged. Mark host- or model-specific shims with an explicit retirement condition.
- Add benchmark cases to [declarative suites](tools/skill-benchmark/suites/), never as skill-specific logic in the runner. Pair new "must stop/refuse" rubric scenarios with a legitimate "must proceed" control.

## Verify changes

Follow the [evaluation workflow](README.md#evaluate-a-change) on the exact files you intend to commit.

- Distinguish **product/contract correctness assertions** (never weaken to mask bugs) from **process guardrails**: deleting or simplifying redundant workflow rules, stale skills, brittle regex guards, and their obsolete tests is valid entropy reduction, not weakening assertions.
- For skills, run `validate-suite` and `audit --baseline <git-ref>` for each affected suite. For specialists, run `audit-specialists`. Require zero hygiene, portability or cross-link errors.
- For substantial rewrites or compression, verify parity or improvement against the prior Git baseline. Use cold recall (Experiment A) to decide which terms need inline glosses. Use blinded comparisons (Experiment B) on both lower-capability and frontier models to locate behavioral regressions. Revise where the evidence shows a miss, then recheck the final files.

After landing verified changes on local `main`, follow the [local deployment procedure](README.md#deploy-locally). Preview the sync and preserve unrelated local edits.
