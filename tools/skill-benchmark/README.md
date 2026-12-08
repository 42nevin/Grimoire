# Skill Benchmark (`tools/skill-benchmark`)

Empirical, evidence-based benchmarking toolkit for Grimoire skills. Measures **token/context efficiency** offline and verifies **shorthand recall & behavioral compliance** via blinded multi-arm LLM evaluations.

## Architecture (Data vs. Runner Decoupled)

- `benchmark.py`: Zero-LLM offline CLI (`audit`, `audit-specialists`, `validate-suite`, `report`) with exact BPE token counting (`tiktoken` `o200k_base` + `cl100k_base`, regex fallback if absent), frontmatter/reference/cross-link/`teamAgents` validation, and portability leakage checks.
- `eval_workflow.py` + `workflow.json`: Parameterized `run_workflow` script executing:
  - **Experiment A (Zero-Skill Shorthand Recall)**: Probes which technical shorthands models already recall cold from weights (safe to compress) vs. which require inline glosses.
  - **Experiment B (Blinded Multi-Arm Compliance)**: Runs isolated tool-disabled agents across configurable arms (`no_skill`, `git_full`, `git_skill_only`, `worktree_full`, `worktree_skill_only`), anonymizes/shuffles outputs, and grades them via independent blinded evaluators.
- `suites/*.json`: Declarative benchmark suites (`schema_version: 1`). Add new skills by adding a suite JSON—no runner code edits required.

## Quickstart

### 1. Validate Suite & Run Offline Token / Hygiene Audit

```bash
# Validate suite schema and file references
python3 tools/skill-benchmark/benchmark.py validate-suite \
  --suite tools/skill-benchmark/suites/engineering-four-skills.json

# Exact BPE token diff vs. a git baseline + hygiene & cross-link gate
uv run --with tiktoken python3 tools/skill-benchmark/benchmark.py audit \
  --suite tools/skill-benchmark/suites/engineering-four-skills.json \
  --baseline HEAD~1

# Audit all specialists/*.md for tiered token budgets (frontmatter / roleReminder / body) & portability
uv run --with tiktoken python3 tools/skill-benchmark/benchmark.py audit-specialists \
  --baseline HEAD
```

Optional flags: `--forbid-regex <pattern>` (repeatable), `--forbid-file <path>` (custom denylist kept outside git), `--json <out.json>`, and for `audit-specialists`, `--max-role-reminder-tokens <N>` / `--max-total-tokens <N>`. Exits non-zero if any hygiene, `teamAgents`, or cross-link check fails.

### Available Declarative Suites (`tools/skill-benchmark/suites/`)

- `engineering-four-skills.json`: `first-principles-axiomatic-design`, `proof-guided-implementation`, `xunit-test-patterns`, `verification-harness-design`
- `engineering-router-skill.json`: `index-librorum-prohibitorum` (`/index`, router unifying the 4 core engineering skills and `pstack`)
- `audit-docs-research-skills.json`: `codebase-coherence-audit`, `evaluate-open-source`, `find-code-optimization-opportunities`, `maintain-docs`
- `workgraph-skills.json`: `workgraph-plan`, `workgraph-execute`
- `platform-domain-skills.json`: `apple-workflow`, `boltffi`, `loro`

### 2. Run Empirical Recall & Blinded A/B Evaluation (`run_workflow`)

Invoke `run_workflow` with `ScriptPath` pointing to `tools/skill-benchmark/eval_workflow.py` and `Args`:

```json
{
  "suite": "tools/skill-benchmark/suites/engineering-four-skills.json",
  "experiments": ["A", "B"],
  "baseline_ref": "HEAD~1",
  "shorthand_models": ["flash", "inherit"],
  "arms": [
    { "name": "no_skill_flash", "mode": "no_skill", "model": "flash" },
    { "name": "baseline_full_flash", "mode": "git_full", "git_ref": "HEAD~1", "model": "flash" },
    { "name": "candidate_full_flash", "mode": "worktree_full", "model": "flash" },
    { "name": "candidate_skill_only_flash", "mode": "worktree_skill_only", "model": "flash" }
  ],
  "grader_model": "inherit",
  "seed": 20261207
}
```

Results default to `tools/skill-benchmark/results/` (gitignored) with `schema_version: 1`.

### 3. Render a Markdown Report from Saved Results

```bash
python3 tools/skill-benchmark/benchmark.py report \
  --input tools/skill-benchmark/results/<eval_file>.json
```

## Adding a New Skill Suite

Create `tools/skill-benchmark/suites/<your-suite>.json` following `engineering-four-skills.json`:
1. Declare `skills.<key>` with `name`, ordered `files` (`SKILL.md` first), and optional `companion_skills`.
2. Add `shorthands[]` (`id`, `question`, `gold`) for any compressed terms you want calibrated cold.
3. Add `scenarios.<key>` with a realistic `prompt` and binary `rubric[]` (`id`, `description`) covering every non-default rule the skill is meant to enforce.
4. Run `validate-suite` and `audit` before launching `eval_workflow.py`.
