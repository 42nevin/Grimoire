# Grimoire Agent Instructions

Grimoire is the repository for reusable agent-environment engineering: cross-project skills (`skills/`), specialist definitions (`specialists/`), and empirical evaluation tooling (`tools/skill-benchmark/`). Everything committed here must remain strictly portable and project-agnostic—never include private project codenames, internal ticket or milestone identifiers, machine-specific user paths, or host-bound assumptions.

## Empirical Token & Context Efficiency

Author and refine skills and specialist prompts for maximum behavioral signal per token, not textbook completeness. Replace well-known concepts that frontier and fast models already recall reliably from pretraining with exact canonical pattern names and terse shorthands, and reserve context budget for non-default practiced rules, failure modes, decision boundaries, state-transition invariants, and cross-skill routing that models routinely miss.

Structure every skill for progressive disclosure. Keep always-loaded YAML frontmatter compact yet trigger-rich, keep `SKILL.md` self-sufficient for all non-negotiable rules and companion-skill routing so single-file activation preserves compliance, and offload dense lookup matrices or catalogs into on-demand `references/` files.

Treat every optimization as an empirical, evidence-based experiment rather than intuition:

1. **Measure tiered token budgets and hygiene offline** with [tools/skill-benchmark/benchmark.py](tools/skill-benchmark/benchmark.py) (`validate-suite` and `audit --baseline <git-ref>`), tracking always-loaded frontmatter, on-activation `SKILL.md`, and on-demand `references/` separately via `tiktoken` (`o200k_base` / `cl100k_base`) while enforcing frontmatter, reference-link, companion cross-link, and portability checks fail-closed.
2. **Calibrate compressed shorthands cold (`Experiment A`)** using [tools/skill-benchmark/eval_workflow.py](tools/skill-benchmark/eval_workflow.py). Any term that models misdefine or answer `UNKNOWN` without the skill loaded (such as obscure pattern names or subtle teardown semantics) must keep a concise inline gloss; prose explaining concepts already recalled accurately across models should be compressed to a shorthand caller.
3. **Verify behavioral compliance under blinding (`Experiment B`)** across controlled arms (`no_skill`, `git_full` baseline, `worktree_full`, and `worktree_skill_only` progressive-disclosure stress test) on both weaker lower-bound and frontier models, then inspect diagnostics with `benchmark.py report`. Restore or sharpen wording strictly where blinded evidence reveals a miss or attention drop, and re-verify the exact edited files before committing.

## Extending & Verifying Changes

Benchmark data stays decoupled from runner code: add or update declarative suites under `tools/skill-benchmark/suites/` (see [suites/engineering-four-skills.json](tools/skill-benchmark/suites/engineering-four-skills.json) and [tools/skill-benchmark/README.md](tools/skill-benchmark/README.md)) rather than hardcoding skills into the workflow script. Before committing edits to any skill or specialist, run `benchmark.py audit` / `audit-specialists` and confirm zero hygiene or cross-link errors; for substantial rewrites or compression passes, run the empirical workflow to verify parity or improvement against the prior git baseline.

## Local Deployment (`tools/deploy_local.py`)

Keep your stable `main` checkout as the local Single Source of Truth for both `skills/` (indexed directly by `meta_skill` / `ms` without intermediate copies) and `specialists/` (synced with `~/.intent/specialists/`). After landing verified changes on `main`, run `python3 tools/deploy_local.py deploy` to run the offline audit gate, sync specialists, and refresh the `ms` index (`check` verifies sync/dedup state; `pull-specialists` pulls local specialist edits back into the repo and audits them).
