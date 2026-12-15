# Grimoire

Grimoire collects reusable instructions and tools for coding agents. A **specialist** defines a role and its authority. A **skill** explains how to perform a task. For example, the [Developer](specialists/developer.md) uses [implementation craft](skills/implementation-craft/SKILL.md) when changing code and [xUnit test patterns](skills/xunit-test-patterns/SKILL.md) when writing regression tests.

## Find what you need

| Goal | Start here |
| --- | --- |
| Choose skills for a task | [Skill index](skills/index-librorum-prohibitorum/SKILL.md) or [all skills](skills/) |
| Inspect a role's responsibilities and limits | [Specialist definitions](specialists/) |
| Measure prompt size and test agent behavior | [Skill benchmark](tools/skill-benchmark/README.md) |
| Hand off an Intent task to Gemini | [Intent Bridge setup and visual launch](mcps/intent-bridge/README.md) |
| Configure Pi workflow guards | [Pi extensions](pi-extensions/README.md) |
| Test the native Antigravity PM guard | [Offline plugin checks](#antigravity-pm-guard) |
| Run non-interactive checks or annotate MCP tools | [Headless execution](tools/headless-exec/README.md) and [stdio annotations](tools/mcp-annotate-stdio/README.md) |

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

The audit counts three separate costs: YAML frontmatter loaded on every request, `SKILL.md` loaded on activation, and `references/` read on demand. It also checks frontmatter, references, companion links and portability. A smaller prompt is useful only if agents still follow it.

- **Experiment A: cold recall.** Ask models to explain a shorthand without the skill. Keep a short definition when a model misinterprets the term or answers `UNKNOWN`.
- **Experiment B: blinded behavior.** Compare results without the skill (`no_skill`), with the Git baseline (`git_full`), with the edited skill and references (`worktree_full`), and with the edited skill alone (`worktree_skill_only`). Run both lower-capability and frontier models. A failure only in the last arm points to a rule that may need to move from a reference into `SKILL.md`.

Use [`eval_workflow.py`](tools/skill-benchmark/eval_workflow.py) for the experiments and [`benchmark.py report`](tools/skill-benchmark/benchmark.py) to inspect misses. See [AGENTS.md](AGENTS.md) for authoring rules and required checks.

## Deploy locally

Use a stable `main` checkout. Add its absolute `skills/` path to `[skill_paths].global` in the `meta_skill` (`ms`) configuration. The index reads skills directly from that checkout. Intent uses copies of the specialist definitions in `~/.intent/specialists/`.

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

[`deploy_local.py`](tools/deploy_local.py) runs offline audits before syncing specialists and refreshing the `ms` index. The check reports drift and duplicate skills. Pi extension installation and Intent Bridge builds are separate opt-ins; follow their guides above.

### Antigravity PM guard

Run `node --test tools/test-agy-pm-guard.mjs` with native TypeScript stripping. It runs the [plugin](antigravity-plugins/pm-no-file-guard/) commands in a temporary directory, not a live session. Package `plugin.json`, `hooks.json`, `guard.mjs` and the **contents** of [the shared policy](pi-extensions/pm-no-file-guard.ts) at the plugin root. Copying the relative symlink as a link breaks standalone installs. Neither `deploy_local.py` nor its Pi flags install or verify this plugin.

Before switching providers, check a fresh PM and a non-PM control in Intent. The PM needs the `PM:no-files.` role reminder, not just the Pi system prompt marker. Verify a native denial, a permitted note read and a complete handoff. User hooks can deny calls but cannot hide tools; process errors and timeouts fail open. The reminder is a workflow cue, not authentication.

Rotation uses completed responses, daemon messages and compact transcript bytes. Token counts alone do not establish a context-window percentage. For handoff receipts, use standalone direct workspace calls: the post-tool hook lacks results, so the guard pairs a single planner call with its next indexed result in the compact transcript. Missing or ambiguous results cannot confirm a successor or unlock a create. Recheck this adapter when the host exposes structured results directly.
