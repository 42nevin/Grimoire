# Grimoire

Grimoire collects reusable instructions and tools for coding agents. A **specialist** defines a role and its authority. A **skill** explains how to perform a task. For example, the [Developer](specialists/developer.md) uses [implementation craft](skills/implementation-craft/SKILL.md) when changing code and [verification craft](skills/verification-craft/SKILL.md) when writing regression tests or verification harnesses.

## Find what you need

| Goal | Start here |
| --- | --- |
| Choose skills for a task | [Skill index](skills/index-librorum-prohibitorum/SKILL.md) (standalone or cross-domain discovery) or [all skills](skills/) |
| Inspect a role's responsibilities and limits | [Specialist definitions](specialists/) |
| Measure prompt size and test agent behavior | [Skill benchmark](tools/skill-benchmark/README.md) |
| Hand off an Intent task to Gemini | [Intent Bridge setup and visual launch](mcps/intent-bridge/README.md) |
| Configure Pi workflow guards | [Pi extensions](pi-extensions/README.md) |
| Run non-interactive checks or annotate MCP tools | [Headless execution](tools/headless-exec/README.md) and [stdio annotations](tools/mcp-annotate-stdio/README.md) |

## Bootstrap standalone sessions

Codex, Pi, Antigravity, and Intent sessions do not mount Grimoire skills at Turn 0. Bootstrap skills on demand without a mandatory `/index` detour:

1. **Admit by failure risk.** Ask *"What could make this result look right when it is wrong?"* Abstain by default when repository or role rules suffice. Load 0–1 procedure plus every live intersecting domain hazard (no hard numeric cap). Open [`index-librorum-prohibitorum`](skills/index-librorum-prohibitorum/SKILL.md) only for unfamiliar or cross-domain discovery.
2. **Load directly and verify package identity.** Treat `meta_skill__load(canonical_id)` as a candidate (including cold `index-librorum-prohibitorum`). Verify exact returned ID, declared `name`, trusted Grimoire `origin_root`/`skill_dir`, required pin (if any), and current body before trusting content.
3. **Fall back read-only on miss, mismatch, or ambiguity.** When an indexed ID differs from the declared name or multiple roots hold copies, run `meta_skill__search` → match exact `name` → `meta_skill__show` by returned ID → `meta_skill__load` by that verified ID and recheck identity and body. Invalidate cached IDs if the catalog or origin changes.
4. **Bind companion reads to the live manifest.** Only after verified `load`, check `references/<entry>.md` path and `kind` in the returned manifest (`meta_skill__list_files` when large; never blind-parallel `read_file` beforehand or accept wrong-kind entries), read via `meta_skill__read_file` by that verified ID, and complete paginated reads whenever `truncated` is true. Disclose absent optional skills/tools once and continue locally; hold the dependent branch if a required skill, entry, or companion tool is missing or unverified.

## Evaluate a change

Use a trusted checkout. Specialist audits exercise Pi hooks and need Node.js with native TypeScript stripping. Exact counts require `tiktoken` and cached `o200k_base` and `cl100k_base` encodings. See the [benchmark guide](tools/skill-benchmark/README.md) for setup and model evaluation commands.

From the repository root, validate the [example engineering suite](tools/skill-benchmark/suites/engineering-four-skills.json), then compare your working tree with `HEAD`:

```sh
suite=tools/skill-benchmark/suites/engineering-four-skills.json
python3 tools/skill-benchmark/benchmark.py validate-suite --suite "$suite"
python3 tools/skill-benchmark/benchmark.py audit --suite "$suite" --baseline HEAD
python3 tools/skill-benchmark/benchmark.py audit-specialists --baseline HEAD
```

Choose the [suite](tools/skill-benchmark/suites/) that covers your change. Use the last known good Git revision as the baseline if your edits are already committed. Add scenarios and grading criteria to suite JSON, not to the runner.

### What the measurements mean

The audit reports YAML frontmatter (part of `SKILL.md`, not an extra charge), the full entry and on-demand companions. Hosts vary in what they load. Repeated paths in scenario totals are not distinct library costs. It also checks frontmatter, references, companion links and portability. A smaller prompt is useful only if agents still follow it.

- **Experiment A: cold recall.** Ask models to explain a shorthand without the skill. Keep a short definition when a model misinterprets the term or answers `UNKNOWN`.
- **Experiment B: blinded behavior.** Compare results without the skill (`no_skill`), with the Git baseline (`git_full`), with the edited skill and references (`worktree_full`), and with the edited skill alone (`worktree_skill_only`). Run both lower-capability and frontier models. A failure only in the last arm points to a rule that may need to move from a reference into `SKILL.md`.

Use [`eval_workflow.py`](tools/skill-benchmark/eval_workflow.py) for the experiments and [`benchmark.py report`](tools/skill-benchmark/benchmark.py) to inspect misses. See [AGENTS.md](AGENTS.md) for authoring rules and required checks.

## Deploy locally

Use a stable `main` checkout. Add its absolute `skills/` path to `[skill_paths].global` in the `meta_skill` (`ms`) configuration. The catalog indexes that checkout; a matching path does not guarantee a fresh body. Treat direct `meta_skill__load(canonical_id)` as a candidate—verify exact ID, declared name, trusted directory, and current body, falling back to `search` → `show` → `load` by verified returned ID on miss, mismatch, or ambiguity, and bind companion reads to that verified ID and live manifest. Intent uses copies of the specialist definitions in `~/.intent/specialists/`.

Preview changes first. Deployment can overwrite local specialist edits:

```sh
python3 tools/deploy_local.py deploy --dry-run
```

If the installed specialists contain changes you want to keep, preview the reverse sync with `python3 tools/deploy_local.py pull-specialists --dry-run`. Remove `--dry-run` to copy them into the checkout and audit them. Review the Git diff before proceeding.

Once the preview shows the intended changes, deploy and verify:

```sh
python3 tools/deploy_local.py deploy
python3 tools/deploy_local.py check
```

[`deploy_local.py`](tools/deploy_local.py) runs offline audits before syncing specialists and refreshing the `ms` index. The check reports drift and duplicate skills. After refreshing, load each changed entry by ID and verify the edited text, not just the companion manifest. Pi extension installation and Intent Bridge builds are separate opt-ins; follow their guides above.
