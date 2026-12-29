# Grimoire Agent Instructions

Keep committed content portable and project-agnostic: no private codenames, internal ticket or milestone IDs, personal paths, or host assumptions. Keep upstream provenance in sync tooling and audit records, not skills or specialists.

## Author skills and specialists

- Optimize for behavior per token. Use canonical pattern names for concepts models reliably recall. Spend words on non-default rules, failure modes, decision boundaries, state transitions and companion-skill routing.
- SSOT: define each shared rule once (DRY). Link to its owner instead of copying it across skills or specialists. Load skills on demand; a link alone is not a trigger. Keep role-specific authority, stop conditions, required evidence and fixed output formats local.
- Use compact YAML frontmatter with specific triggers. State each skill’s own mandatory rules and routing in `SKILL.md`, even when references are unavailable. Put dense lookup tables and catalogs in `references/`, zero-dependency mechanical verifiers or probes in `scripts/`, and plain-text config templates in `assets/`—never binaries, vendored bundles, or host-coupled hooks and workflows.
- Distill external skills and companion files from pinned official upstreams ([`tools/sync_upstream.py`](tools/sync_upstream.py)), never from local `meta_skill` copies.
- Anti-entropy burden of proof: adding a specialist, skill, companion script, guard branch, or benchmark check requires evidence of a recurring failure that simplifying or removing the boundary cannot solve; deleting rules proven redundant under blinded `no_skill` or baseline ablation is encouraged. Mark host- or model-specific shims with an explicit retirement condition.
- Add benchmark cases to [declarative suites](tools/skill-benchmark/suites/), never as skill-specific logic in the runner. Pair new "must stop/refuse" rubric scenarios with a legitimate "must proceed" control.

## Verify changes

Follow the [evaluation workflow](README.md#evaluate-a-change) on the exact files you intend to commit.

- Distinguish **product/contract correctness assertions** (never weaken to mask bugs) from **process guardrails**: deleting or simplifying redundant workflow rules, stale skills, brittle regex guards, and their obsolete tests is valid entropy reduction, not weakening assertions.
- For skills, run `validate-suite` and `audit --baseline <git-ref>` for each affected suite. For specialists, run `audit-specialists`. For upstream or distilled changes, run `python3 tools/sync_upstream.py verify`. Require zero hygiene, portability or cross-link errors.
- For substantial rewrites or compression, verify parity or improvement against the prior Git baseline. Use cold recall (Experiment A) to decide which terms need inline glosses. Use blinded comparisons (Experiment B) on both lower-capability and frontier models to locate behavioral regressions. Revise where the evidence shows a miss, then recheck the final files.

After landing verified changes on local `main`, follow the [local deployment procedure](README.md#deploy-locally). Preview the sync and preserve unrelated local edits.
