# Pi workflow extensions

The role guards use a leading system sentinel (or a matching system title
plus adjacent sentinel in either order) or the opening sentinel/legacy
heading of Intent's `<specialist_role>` envelope—either standalone or under
`# Your Specialist Role` inside the opening user message's leading `<system>`
bootstrap block—including on the active branch after resume. A bare user
marker, quoted prose, or a later user message is not an assignment.
This compatibility signal is structural, not authentication. Retire it
when native role IDs survive resume.

| Extension | Sentinel | Behavior |
| --- | --- | --- |
| `puck-pre-capture.ts` | None | Captures large text before context-mode replaces it. Load first as described below. |
| `puck-context-shaper.ts` | None | Restores or previews indexed results and folds identical snapshots on the stateless routes below. Requires the capture and PM guard modules alongside it. |
| `gemini-url-preserve.ts` | None | Preserves filenames and local Intent links on those Magpie groups and direct Gemini Web routes. |
| `pm-no-file-guard.ts` | `<!-- intent-guard:pm-no-file-access -->` | Guards a fixed set of PM activities: selected native file/shell/code/GUI tools, explicitly denylisted MCP targets, forbidden direct workspace calls, out-of-team dispatch, and rotation interlocks. |
| `role-guard.ts` | `<!-- intent-guard:test-runner-readonly -->`, `<!-- intent-guard:verifier-readonly -->` (legacy) | Limits direct edits to designated records/scratch, blocks shell polling, and checks QuickJS calls for common unsupported APIs. |
| `role-guard.ts` | `<!-- intent-guard:scout-readonly -->` | Blocks direct edits, allows writes only to designated records/scratch, and rejects recognized build/test gates and mutating Git commands. Also checks QuickJS calls. |
| `plain-language-rewrite.ts` | None | Rewrites the English-only sentence opening Intent's exact “Plain language for the user” section in Pi's structured system preamble/addendum or inside the opening user turn's leading `<system>` bootstrap block (via `input` on new sessions and `context` on resumed sessions) to honor the language configured in `AGENTS.md`. Leaves ordinary user input, later turns, quoted/fenced examples, other extensions' sections and opaque prompt overrides untouched. |
| `openai-reasoning-dedupe.ts` | None | Optional workaround for OpenAI-compatible Chat Completions streams that repeat reasoning summaries or send reasoning after the answer starts. It leaves visible text and tool calls unchanged. |

To opt in, load each desired file with Pi's `--extension <path>` option for
one session (for example, `--extension pi-extensions/role-guard.ts` from the
repository root) or install it into your Pi agent's `extensions/` directory
(`~/.pi/agent/extensions/` by default) and restart Pi. Do not load both a
local copy and the repository copy in the same session.

Retire the language rewrite when the host respects configured language
precedence directly. The optional deduplicator relies on mutable parsed
Chat Completions chunks. Pi documents this notification as read-only;
verify visible text, tool calls and summaries on the specific host before
opting in. Retire it when representative unmodified streams no longer
repeat or interleave summaries, or when the hook stops affecting parsing.

## Gemini Web references

Try one session with `pi -e ./pi-extensions/gemini-url-preserve.ts --model magpie/group/puck`.
The extension wraps the existing `models.json` OpenAI Completions transport in
memory. It leaves an existing extension-owned Magpie provider alone. Pi sees
the group ID, not the selected backend, so group fallbacks get the same rule.

The request asks the model to write `README⟦dot⟧md` and
`⟦intent⟧local/note/spec`. These markers are reserved in assistant text.
Pi restores them while streaming, before saving the response. The extension
also unwraps intact local Intent targets in single-query Google Search
Markdown links. It never guesses a lost `[invalid URL]`, edits tool arguments,
or rewrites older messages. Protection depends on the model following the rule.

Run `node --test tools/test-gemini-url-preserve.mjs` with Pi on PATH.
The test uses an isolated Pi configuration and loopback SSE fixture; it
checks the request, public events and saved text, not live model compliance.
Retire the extension when the web route preserves these references unassisted.

## Install with context-mode

A full deploy replaces local specialist definitions and refreshes the skills
index. Pass `--preserve-local-models` to sync prompt updates and Pi extensions
without overwriting your local `codingAgent`, `model`, `reasoningEffort`, or
`modelOptions` frontmatter choices in `~/.intent/specialists`:

```sh
python3 tools/deploy_local.py deploy --preserve-local-models --sync-pi-extensions --skip-ms-index &&
python3 tools/deploy_local.py check --preserve-local-models --require-pi-extensions
```

Run from the stable checkout registered in the skills index.
In Pi 1.10 and 1.11, auto-discovered extensions run before packages. Leave
`puck-pre-capture.ts` in normal discovery; remove its standalone
`packages` entry. Immediately after `npm:context-mode`, select only the
handlers that must run later. Preserve all other packages and settings:

```json
{
  "packages": [
    "npm:context-mode",
    {
      "source": "./",
      "autoload": false,
      "extensions": [
        "+extensions/pm-no-file-guard.ts",
        "+extensions/puck-context-shaper.ts",
        "+extensions/plain-language-rewrite.ts"
      ]
    }
  ]
}
```

`./` resolves to Pi's agent directory. With `autoload: false` only the
listed paths join this package. Capture must see raw results before indexing;
the shaper must see the indexed result afterward. The PM guard must replace
the context-mode section after context-mode supplies it.

Remove only `workspace_api` from `contextMode.excludeTools` so context-mode
can index those receipts. Restart Pi. The deploy check compares installed
files but does not validate package order or exclusions.
For a trusted local installation, run
`node tools/probe-pi-context-order.mjs <pi-dist/core> <agent-dir>`.
This opt-in probe uses Pi's package resolver and runner with the installed
npm context-mode package, a temporary session and no model calls. It tests
the global profile, not project overrides. Retire the internal runner adapter
when Pi provides a public offline hook replay API.

## Context and role behavior

Prompt shaping is limited to these Magpie IDs:

- `group/puck`, `group/gwion`
- `group/gemini-4-carbon`, `group/gemini-4-neon`
- `gemini-web/gemini-4-carbon`, `gemini-web/gemini-4-neon`

The list does not register, enable or reroute models. Remove an ID when
prefix caching becomes effective. Other models, including `group/hob` and
direct Google API models, keep context-mode's result and history.
For billion-context, copy only the Puck model's `compress` block to matching
IDs under the same provider URL. Keep model limits, defaults and routing intact.

For a recognized context-mode cut with a source handle:

- Results over 4 KiB through 24 KiB return inline. After two newer tool
  turns or a user wake, the outgoing prompt substitutes a summary and the
  original search footer. Larger results get a 4 KiB head and tail with that footer.
  Byte counts must match the capture. Whole-file `read` pointers use line
  counts instead. Retire the compatibility parsing when context-mode exposes
  structured source metadata or native inline and preview controls.
- A newer successful direct read supersedes only an identical previous
  observation of the same note or file range. Changed results still age
  normally; they are not labeled superseded. This also covers no-argument
  agent lists, snapshots and specialist lists. Mixed calls and failed
  refreshes do not supersede reads.
- Folding never edits stored messages. Raw captures are weakly held for up
  to 64 call IDs. The last 512 restore records are session-local; missing
  metadata leaves the result unchanged. Search depends on context-mode's index.

Non-PM sessions on the listed routes get a batching cue. PMs can use
`ctx_resume` and `ctx_search` only for their session. The guard supplies
missing search scope and rejects other scopes, execution, indexing and
maintenance tools. Rotation checks read the original workspace receipt
even on cached models. Script listing and status remain available;
the two-call routing target is guidance, not a quota. Rotation uses the
worst of lifetime turns, reported occupancy and post-compaction byte count.
Lifetime turns are a handoff heuristic, not current context usage.

Scout and Test Runner checks cover shell and common scripting forms in
`ctx_execute` and each `ctx_batch` command. Use literal scratch or records
paths for writes. Route builds and tests to Test Runner via `bash` for
headless wrapping. These source checks cannot interpret arbitrary scripts.

## Verification and limits

Use `python3 tools/deploy_local.py check` to audit sentinel coverage and
compare installed copies byte-for-byte. `deploy --dry-run` also reports
installed drift, as a warning. Missing copies are optional; unrelated installed
extensions are ignored. Neither command writes to the Pi directory or requires
a Pi installation. Sentinel audits require Node.js with
native TypeScript stripping and load the extensions from the checkout, so run
them only on trusted code.
The mock Pi probe checks each declared marker against a source edit, exercises PM
dispatch, MCP and context-mode cases, and tests prompt shaping, rewrite
and reasoning deduplication hooks.

**MCP is default-allow.** The guard hides direct tools from explicitly
denylisted file, shell/terminal, and GUI/desktop server IDs (such as
`filesystem`, `shell`, `terminal`, `cua_repl`, and `desktop`) and tool IDs
such as `read_file` and `execute_command`. It also checks the
`server` and `tool` targets on generic `mcp` and MCP resource calls;
untargeted discovery and calls to nonlisted IDs remain available. Names are
matched by ID, not by a substring in the name or in the tool's payload.
Only the catalog's bounded `meta_skill__read_file` and its exact MCP and
Magpie-qualified IDs are exempt from the `read_file` rule.
CodeGraph is allowed for semantic repository lookup without raw file reads
or shell commands.

Nonlisted MCP tools and native skill tools stay available in every rotation
tier, including Red. This does not change the workspace dispatch and handoff
interlocks. The guard does not filter skill IDs or arguments, restrict skill
operations such as indexing, or register missing tools. Validation and
execution remain with the tool provider.

In PM workspace code, use direct `ws.agent.delegate/create` calls with literal
options. Every task needs a team specialist, either explicitly or via a literal
batch default. `product-manager` is only valid with `create` and literal
`topLevel: true`; PM routes architecture through `spec-writer` (never
`marshal`, which is a top-level peer). The source checks flag direct file/host/desktop/browser calls
and script create/start/run/restart, and preserve the normal commit helper.
These checks are workflow diagnostics, not a JavaScript sandbox or a daemon
authorization boundary. The guard does not inspect saved hook callbacks or
impose a separate restriction on `ws.hook.schedule` or `ws.hook.runNow`;
normal rotation interlocks still apply.

The guards use Pi's resolved OS temp directory and generic verification command
patterns rather than paths or helper names from a particular checkout. These
are workflow guardrails, not a security sandbox; there are no Codex hooks.
