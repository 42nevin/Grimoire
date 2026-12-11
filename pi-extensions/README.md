# Pi workflow extensions

The role guards recognize markers in Intent's injected specialist prompts and
the matching specialist headings for older, resumed sessions.

| Extension | Sentinel | Behavior |
| --- | --- | --- |
| `pm-no-file-guard.ts` | `<!-- intent-guard:pm-no-file-access -->` | Guards a fixed set of PM activities: selected native file/shell/code/GUI tools, explicitly denylisted MCP targets, forbidden direct workspace calls, out-of-team dispatch, and rotation interlocks. |
| `role-guard.ts` | `<!-- intent-guard:test-runner-readonly -->`, `<!-- intent-guard:verifier-readonly -->` (legacy) | Limits direct edits to designated records/scratch, blocks shell polling, and checks QuickJS calls for common unsupported APIs. |
| `role-guard.ts` | `<!-- intent-guard:scout-readonly -->` | Blocks direct edits, allows writes only to designated records/scratch, and rejects recognized build/test gates and mutating Git commands. Also checks QuickJS calls. |
| `plain-language-rewrite.ts` | None | Rewrites the English-only sentence opening Intent's exact “Plain language for the user” section on input or in the system prompt to honor the language configured in `AGENTS.md`. Other text and already-rewritten prompts pass through unchanged. |
| `openai-reasoning-dedupe.ts` | None | Dormant, optional workaround for OpenAI-compatible Chat Completions streams that repeat reasoning summaries or send reasoning after the answer starts. It leaves visible text and tool calls unchanged. |

To opt in, load each desired file with Pi's `--extension <path>` option for
one session (for example, `--extension pi-extensions/role-guard.ts` from the
repository root) or install it into your Pi agent's `extensions/` directory
(`~/.pi/agent/extensions/` by default) and restart Pi. Do not load both a
local copy and the repository copy in the same session.

Use `python3 tools/deploy_local.py check` to audit sentinel coverage and
compare installed copies byte-for-byte. `deploy --dry-run` also reports
installed drift, as a warning. Missing copies are optional; unrelated installed
extensions are ignored. Neither command writes to the Pi directory or requires
a Pi installation. Sentinel audits require Node.js with
native TypeScript stripping and load the extensions from the checkout, so run
them only on trusted code.
The mock Pi probe checks each declared marker against a source edit, exercises PM
dispatch and MCP allow/deny cases, and tests the prompt rewrite and reasoning
deduplication hooks.

**MCP is default-allow.** The guard hides direct tools from explicitly
denylisted file, shell/terminal, and GUI/desktop server IDs (such as
`filesystem`, `shell`, `terminal`, `cua_repl`, and `desktop`) and tool IDs
such as `read_file` and `execute_command`. It also checks the
`server` and `tool` targets on generic `mcp` and MCP resource calls;
untargeted discovery and calls to nonlisted IDs remain available. Names are
matched by ID, not by a substring in the name or in the tool's payload.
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
`topLevel: true`; PM routes architecture through `spec-writer`, not
`spec-bench`. The source checks flag direct file/host/desktop/browser calls
and script create/start/run/restart, and preserve the normal commit helper.
These checks are workflow diagnostics, not a JavaScript sandbox or a daemon
authorization boundary. The guard does not inspect saved hook callbacks or
impose a separate restriction on `ws.hook.schedule` or `ws.hook.runNow`;
normal rotation interlocks still apply.

The guards use Pi's resolved OS temp directory and generic verification command
patterns rather than paths or helper names from a particular checkout. These
are workflow guardrails, not a security sandbox; there are no Codex hooks.
