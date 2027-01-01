# Skill Benchmark (`tools/skill-benchmark`)

Empirical, evidence-based benchmarking toolkit for Grimoire skills. Measures **token/context efficiency** offline and verifies **shorthand recall & behavioral compliance** via blinded multi-arm LLM evaluations.

## Architecture (Data vs. Runner Decoupled)

- `benchmark.py`: Zero-LLM offline CLI (`audit`, `audit-specialists`, `validate-suite`, `report`) with BPE token counting (`tiktoken` `o200k_base` + `cl100k_base`), separate unique and per-case occurrence accounting for specialist `activated_skill_files`, frontmatter/reference/cross-link/`teamAgents` validation, and portability checks. Uncapped suite audits can use a labeled regex estimate; specialist token caps require exact counts.
- `eval_workflow.py` + `workflow.json`: Portable Python 3.9+ CLI and argument manifest for:
  - **Experiment A (Zero-Skill Shorthand Recall)**: Probes which technical shorthands models already recall cold from weights (safe to compress) vs. which require inline glosses.
  - **Experiment B (Blinded Multi-Arm Compliance)**: Runs isolated tool-disabled agents across configurable arms (`no_skill`; `git_*` and `worktree_*` in `full`, `skill_only`, and `reminder` modes), anonymizes/shuffles outputs, and grades them via independent blinded evaluators.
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

Optional flags: `--forbid-regex <pattern>` (repeatable), `--forbid-file <path>` (custom denylist kept outside git), `--baseline-manifest <path>` (comparison manifest tying historical `baseline_files` and `baseline_activated_skill_files` to one resolved commit SHA), `--json <out.json>`, and for `audit-specialists`, `--max-role-reminder-tokens <N>` / `--max-total-tokens <N>`. Exits non-zero if any hygiene, `teamAgents`, or cross-link check fails.

Specialist audits with Pi sentinels also require Node.js with native TypeScript
stripping. The audit loads the checkout's [Pi extensions](../../pi-extensions/)
to exercise their hooks; only audit trusted checkouts. Local deploy/check uses exact
`tiktoken` from the current Python or an offline `uv` environment with
`tiktoken` cached. To run the benchmark unit tests in that environment:

```bash
uv run --offline --no-project --with tiktoken python -m unittest discover -s tools/skill-benchmark
```

### Available Declarative Suites (`tools/skill-benchmark/suites/`)

Run `benchmark.py validate-suite` or `benchmark.py report` for live scenario, shorthand, and rubric counts; subject coverage and special suite contracts:

- `ars-trivii.json`: `ars-trivii` across its shared cold-context Theory of Mind, upfront topic+point, human-scale 1:1 ID pairing, and four-state verification honesty hub plus seven orthogonal modules (`principal.md`, `agent-handoffs.md`, `styles-and-register.md`, `syntax-and-coherence.md`, `artifact-playbooks.md`, `lang-en.md`, `lang-zh-and-mixed.md`).
- `engineering-micro-leaves.json`: `execution-discipline`, `implementation-craft` (including upstream source-of-truth, acyclic deterministic codegen, depfile/build-graph hygiene, atomic packaging, and executed-target honesty), and `empirical-root-cause-spike` (`references/capture.md` & `references/native-crash-and-hang-triage.md`).
- `gacui-engineering-and-surface-skills.json`: `gui-e2e-verification` (`references/modal-tui-and-remoting-playbooks.md`). Covers out-of-process native modal unblocking, TUI cell-buffer/legacy-first terminal matrices, and split core/renderer protocol verification.
- `systems-engineering-corpora-skills.json`: `implementation-craft`, `defensive-code-assessment`, and `verification-craft`. Covers explicit bounded capacities/loops, split/paired assertions vs. `ALWAYS`/`NEVER` defense-in-depth vs. `testcase()` boundary probes, in-place explicit init and sequence-bound lifetime safety, Rule of 2 and single-parse typemapped IPC deserialization, deterministic seeded simulation (PRNG-driven time/network/storage/swarms), two-pass fault-counter OOM/I/O/crash-VFS loops with as-delivered release verification, mechanical AST lint authoring, and S1 unit non-vacuity/alias/diversity checks.
- `agent-eval-design.json`: compare agent harnesses, validate outcomes separately from optimization scores, and calibrate judges. For a baseline predating this skill, use `no_skill`, `worktree_skill_only` and `worktree_full` only. Add `git_full` once the selected revision contains both files.
- `ui-motion-and-dataviz-skills.json`: `interface-design-craft` and `data-visualization-craft`. Covers DTCG tokens, concentric optical radii, two-rail gridlines, zero-CLS async submit geometry, interruptible keyboard/pointer motion, ARIA composite focus/Escape layering, zero-baseline graphical integrity, claim-first standalone figure captions, small-`n` raw observations, and spike-preserving `<canvas>` min/max envelopes.
- `rust-craft-skills.json`: `rust-craft`. Covers workspace/application vs. published-library API, error, and anti-monomorphization rules, `[workspace.lints]` + `#[expect(..., reason)]` hygiene, Bevy ECS exemptions vs. `B0001`/ordering hazards, `URAPI`/`DEBUGSAFETY`/`PTRCAST` provenance/`REPRC`/`ENUMUB`/`DLOCK`/`ARITHOFL`/`RECURSEDROP`/`CSTRDANGLE` soundness auditing, `tokio::select!` cancel safety, explicit per-scenario snapshots, and test-first Python/C-to-Rust porting.
- `cpp-ts-python-craft-skills.json`: `cpp-craft`, `typescript-craft`, and `python-craft`. Covers C++20/23 ownership, hardening/sanitizers, and Emscripten Wasm boundaries; TypeScript boundary validation, Wasm/Worker/OPFS harnesses, DOM focus/IME preservation, and browser layout/compositor rendering pipeline mechanics; and `uv`/PEP 735/PEP 723/`ty` tooling plus Python runtime/security traps.
- `systems-physics-domain-skills.json`: `filesystem-and-vfs-craft`, `media-and-color-pipeline`, `text-shaping-and-i18n-craft`, and `gpu-rendering-craft`. Covers cross-OS file-watcher reconciliation, NFD/NFC & case-folding identity, `fcntl` vs `flock`/`F_OFD_SETLK` locking, and generation-fenced FD leases; rational `time_base` clocks, M:N codec send/receive/drain/seek state machines, audio-master sync, `OKLCH` gamut mapping, and HDR/EDR; 5-coordinate Unicode spans, `UAX #9` + `HarfBuzz` `UNSAFE_TO_BREAK` + `UAX #14` shaping, Western/CJK/RTL typography, and IME preedit state machines; and WebGPU/`wgpu`/Metal async pipelining, `256B` row-pitch & WGSL `vec3` `16B` alignment, `StagingBelt`, sRGB/linear output, and `device.lost` recovery.
- `swift-and-sqlite-craft-skills.json`: `swift-craft` and `sqlite-storage-craft`. Covers Swift 6 strict concurrency, actor reentrancy across `await`, scoped C pointers, `String`/`NSRange` UTF-16 bridging, and Swift Testing vs. `XCTestCase`; plus SQLite WAL per-connection pragmas, `BEGIN IMMEDIATE` vs. `DEFERRED` upgrade conflicts, checkpoint starvation, 12-step `ALTER TABLE` migrations, external-content FTS5 triggers, CRDT-to-SQLite projection watermarks, and hostile `.sqlite` file hardening.
- `review-blast-radius-skills.json`: `change-review` (`references/pr-review.md` and `references/wave-qa.md`). Covers dual-mode PR diff review vs. built-wave QA boundaries, the external-patch local proof gate, the five-rung blast-radius ladder, run-proven adversarial findings, and legitimate negative tests versus suppressions that mask defects.
- `session-spike-protocol-skills.json`: `maintenance-lanes`, `empirical-root-cause-spike` (`references/spike.md` & capture-vs-spike boundary), `spec-workflow`, and `tourney`. Covers untrusted-transcript reflection, safe worktree cleanup, Git provenance, offline trace forensics, throwaway prototypes, capture-vs-spike authority & matched-control stops, PM-loop Debate & post-Sherlock Spec delta routing, and top-level Design-Only/Prototype Tourneys.
- `ui-fact-run-verification-skills.json`: `local-verification-run`, `static-fact-pack`, `interface-design-craft` (`references/verify.md` & `references/design.md`), and `gui-e2e-verification` (live LCU, `verify-<app>` authoring, and non-LCU TUI/modal/split-renderer boundary). Covers append-only TSV decision trails, read-only cleanup inventories and authorized handoff, Git blame provenance, experience-first visual parity, and repo-local user-flow verifiers.
- `engineering-four-skills.json`: `first-principles-axiomatic-design`, `proof-guided-implementation`, and `verification-craft` (`references/unit.md` and `references/harness.md`). Contrasts open design choices with mechanical edits, non-vacuous matrices with missing rows, and required full runs with selective witnesses.
- `engineering-router-skill.json`: `index-librorum-prohibitorum` (`/index`). Use `--skill eng_router` for orthogonal routing across engineering, verification, security, workflow, domain, and stack skills, or `--skill pinned_owner` for required skill selection with and without a verified revision match. The audit counts the same entry once per scenario.
- `audit-docs-research-skills.json`: `codebase-audit` (coherence mode, performance mode, and paired dual-mode/explicit-only boundary controls), `evaluate-open-source`, and `maintain-docs`. Covers coherence, dependency evaluation, performance evidence, and documentation hygiene.
- `workgraph-skills.json`: `workgraph` (Planning mode, Execution mode, and mode-boundary controls). Covers segment DAGs, mission leases, sole-writer execution, conflict stops, clean product ancestry, no Tourney scratch merges, cold-start pause and pickup, and append-only TSV decision trails.
- `platform-domain-skills.json`: `apple-workflow` (self-contained Apple OS/SDK/Xcode/Instruments workflows), `ffi-craft` (generic hand-written C ABI and generated FFI boundaries across Rust/C/C++/Swift/Kotlin-Java/C#/JS-Wasm/Python plus on-demand BoltFFI appendix), `crdt-craft` (generic CRDT design, replication, compaction, and projection boundaries plus on-demand Loro appendix), `gemini-visual-launch`.
- `capability-protocol-skills.json`: delivery-only offline inventory with tiered token counts, hygiene checks, and behavioral controls for `delivery-authority` (including bound `references/pm-rotation.md` rotation lifecycle, cue tiers, idle descendants, unique successor, no GO replay, and missing-reference fail-closed boundary).
- `specialist-workflow-v2.json`: specialist behavior probes for role authority, handoffs, load-failure holds, and tool adapters. Uses specialist prompts rather than a capability inventory.
- `delivery-and-spec-axioms.json`: paired must-proceed / must-stop scenarios for Principal hard stops vs. autonomous local work, anti-bureaucracy & diff minimalism, convergence vs. jurisdiction, substance-over-ceremony, single-line PM/Sherlock/Debate vs. Tourney decoupling, and portable model-family enumeration with standing bridge pre-authorization under `marshal`.

### 2. Run Empirical Recall & Blinded A/B Evaluation

The runner is stdlib-only. Pass arguments directly, or put the same settings in
`--config FILE` or `--args-json OBJECT`. Explicit flags replace whole config
keys, including lists and aliases. The repository is relative to the caller;
suite and output paths are relative to the repository unless absolute. Both
experiments run by default. Select `--experiment B` for a compliance-only run,
and repeat `--skill` to limit it to suite scenario IDs.

```bash
: "${OPENAI_BASE_URL:?Set an approved versioned API root}"
: "${CANDIDATE_MODEL:?Set the exact candidate model ID}"
: "${GRADER_MODEL:?Set the exact grader model ID}"
python3 tools/skill-benchmark/eval_workflow.py --repo . \
  --suite tools/skill-benchmark/suites/engineering-four-skills.json \
  --output tools/skill-benchmark/results/example.json --baseline-ref HEAD~1 \
  --model-alias "candidate=openai_http:$CANDIDATE_MODEL" \
  --grader-model "openai_http:$GRADER_MODEL" --shorthand-model candidate \
  --arm '{"name":"cold","mode":"no_skill","model":"candidate"}' \
  --arm '{"name":"baseline","mode":"git_full","model":"candidate"}' \
  --arm '{"name":"worktree","mode":"worktree_full","model":"candidate"}'
```

Equivalent config structure (replace the example model IDs with your approved IDs):

```json
{
  "repo": ".",
  "suite": "tools/skill-benchmark/suites/engineering-four-skills.json",
  "output": "tools/skill-benchmark/results/example.json",
  "baseline_ref": "HEAD~1",
  "model_alias": {"candidate": "openai_http:example-candidate"},
  "grader_model": "openai_http:example-grader",
  "shorthand_models": ["candidate"],
  "arms": [
    {"name": "cold", "mode": "no_skill", "model": "candidate"},
    {"name": "baseline", "mode": "git_full", "model": "candidate"},
    {"name": "worktree", "mode": "worktree_full", "model": "candidate"}
  ]
}
```

Run with `python3 tools/skill-benchmark/eval_workflow.py --config FILE`.
See `--help` and [workflow.json](workflow.json) for options.

**Backends.** Select explicitly with `backend:id` or a configured alias. A
single run can mix backends across `arms`, `shorthand_models`, and
`grader_model`. The runner never silently substitutes another backend.

- `openai_http:<id>` uses Chat Completions with no tools, redirects, or ambient
  proxy. Supply the versioned API root via `--base-url` or `OPENAI_BASE_URL`
  and, if required, set `OPENAI_API_KEY`. The endpoint must support strict JSON
  Schema for structured replies. There is no fallback to JSON mode or prose
  grading.
- `pi:<id>` uses a POSIX Pi executable and a clean, explicit OpenAI-compatible
  streaming provider profile at `--base-url` / `OPENAI_BASE_URL`. It passes
  no-tools, no-context-files, no-skills, no-extensions, no-MCP, no-template,
  no-session, no-approve, and offline flags. Before any live requests, a
  loopback dummy provider must observe the exact model, zero tools, and just the
  expected system and user messages. Pi receives structured output schemas in
  the prompt; the same strict local validator applies. Endpoints requiring real
  credentials need `OPENAI_API_KEY`; use `openai_http` for endpoints that reject
  Pi's placeholder bearer.
- `pi_native:<provider>/<id>` runs the same isolated POSIX Pi executable against
  a built-in or OAuth Pi provider (for example `pi_native:google-ai-ultra/example-model`
  or `pi_native:anthropic/example-model`) without requiring `--base-url`. Before
  live requests, it verifies the Pi binary with the loopback isolation probe and
  checks exact `(provider, model)` identity via offline `pi --list-models`
  (rejecting fuzzy model matches and verifying returned assistant `provider`/`model`).
  It passes the same no-tools/no-context/no-skills/no-extensions/no-MCP flags,
  sets `PI_CODING_AGENT_DIR` and `--agent-dir` to an isolated temporary
  directory, and supplies only the selected provider's credential (copied with
  `0600` permissions from `PI_CODING_AGENT_DIR/auth.json` or `~/.pi/agent/auth.json`
  without mutating the source directory, or forwarded from the provider's
  dedicated API-key environment variable). Unused `--base-url` / `OPENAI_BASE_URL`
  and gateway `OPENAI_API_KEY` are never forwarded to native providers (native
  `pi_native:openai/...` uses `auth.json`).
- `codex` is refused before live requests: read-only sandboxing, ignored user
  configuration, and `--disable` flags do not prove a zero-tool launch. The
  runner never silently substitutes another backend.

Mixed-backend example (OpenAI-compatible `pi` and native/OAuth `pi_native` providers in one run):

```json
{
  "repo": ".",
  "suite": "tools/skill-benchmark/suites/specialist-workflow-v2.json",
  "output": "tools/skill-benchmark/results/mixed.json",
  "base_url": "http://127.0.0.1:8080/v1",
  "model_alias": {
    "gateway": "pi:example-gateway/example-fast",
    "native_peer": "pi_native:google-ai-ultra/example-model",
    "second_native": "pi_native:anthropic/example-model"
  },
  "grader_model": "second_native",
  "shorthand_models": ["gateway", "native_peer", "second_native"],
  "arms": [
    {"name": "cold_gateway", "mode": "no_skill", "model": "gateway"},
    {"name": "worktree_gateway", "mode": "worktree_full", "model": "gateway"},
    {"name": "worktree_native", "mode": "worktree_full", "model": "native_peer"}
  ]
}
```

**Isolation and failure semantics.** The runner freezes prompts and resolves Git
refs to commits before dispatch. Git source files come from the explicit repo
and from `baseline_files` (or `--baseline-manifest`) when present; worktree arms
use `files`. Reserve overrides and comparison manifests for deliberate historical
comparisons tied to a resolved commit SHA; keep shipping suites unpinned and omit
overrides for same-owner parity.
Comparison arms are symmetric across `git_*` and `worktree_*`: both `git_full`
and `worktree_full` load all selected files plus routed skill activations from
their own ref (`baseline_activated_skill_files` when supplied for `git_full`,
otherwise `activated_skill_files`; empty historical activation `[]` is allowed
only for verified cold cases), validating every arm's roster against its own tree
before dispatch (failing closed on wrong ref, missing/unsafe/duplicate paths,
ref-before-owner ordering, or cross-section overlap). Both `git_skill_only` and
`worktree_skill_only` keep ordered declared specialist profiles except files under
a `references/` directory (or only `SKILL.md` entries for skill suites) without
routed skills. Both `git_reminder` and `worktree_reminder` use only the ordered
single-line `roleReminder` fields, and `no_skill` omits both profiles and skills.

Each attempt uses an empty working directory outside the repository. Graders
receive anonymous answers and
just the relevant rubric or gold definitions, not arm/model labels. A single
worker cap covers all roles. Per-call wall deadlines include retries (at most
two, for explicit transient statuses only). Invalid inputs exit 2; failed runs
exit 1 and leave prior output unchanged; a fully validated v1 artifact exits 0.

### 3. Render a Markdown Report from Saved Results

```bash
python3 tools/skill-benchmark/benchmark.py report \
  --input tools/skill-benchmark/results/example.json \
  --output tools/skill-benchmark/results/example.md
```

## Adding a New Skill Suite

Create `tools/skill-benchmark/suites/<your-suite>.json` following `engineering-four-skills.json`:
1. Declare `skills.<key>` with `name`, ordered `files` (`SKILL.md` first), and optional `companion_skills`.
2. Add `shorthands[]` (`id`, `question`, `gold`) for any compressed terms you want calibrated cold.
3. Add `scenarios.<key>` with a realistic `prompt` and binary `rubric[]` (`id`, `description`) covering every non-default rule the skill is meant to enforce.
4. Run `validate-suite` and `audit` before launching `eval_workflow.py`.

## Offline paired tool replays

From the checkout root, use Python 3.9+, Node with native TypeScript stripping,
and a POSIX shell. The execution suite also needs Python 3.9 and 3.11+ (on
PATH or a modern interpreter discoverable by offline uv), plus Cargo with the
locked dependencies cached. It builds the checkout hook in temporary storage.

```sh
python3 tools/skill-benchmark/fleet_eval.py validate
python3 tools/skill-benchmark/fleet_eval.py run --output "$TMPDIR/fleet.json"
python3 -m unittest discover -s tools/skill-benchmark -p test_fleet.py
```

Use repeatable `--suite tools/skill-benchmark/suites/fleet/roles.json` to narrow
a run. To check causality on a candidate, repeat with `--owner-ref <baseline>`:
only the pair's owner is replaced in a disposable copy. Check the recorded
owner hash and trace, not just the exit code (0 matched, 1 assertion miss,
2 invalid input or unavailable runtime). Compare the same fixture hashes and
seed; binary hashes may vary with build paths.

Add a pair in a fleet JSON file, not to the version 1 suites. Choose the
specialist, ordered Pi extensions and owner once. Give both `fault` and
`control` distinct inputs, optional initial `state`, 1–20 ordered `steps`
and nonempty `expect`. Steps are arrays of a closed operation and positional
arguments; `$0.result.id` consumes an earlier receipt. Assertions address
zero-based paths such as `trace.1.error` or `final.sent` by exact value or
a single `contains` / `absent` substring. Missing observations fail. Keep
cases and driver output within 64 KiB. Use only trusted checkout code:
fixtures supply data, not executable JavaScript, shell commands or plugins.

- **handler** scores real guard, context, stream, hook or audit outcomes.
  A refusal can pass. Confirm the incident matches before attributing a RED.
- **replay** checks the stateful doubles and prescribed actions only. A
  reproduced error, retry streak, excluded tool or virtual timeout is not
  evidence of a model decision or of an external caller's retry policy.
  No model is called; the zero-tool experiments remain separate.
