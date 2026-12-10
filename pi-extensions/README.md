# Pi workflow extensions

The role guards recognize markers in Intent's injected specialist prompts and
the matching specialist headings for older, resumed sessions.

| Extension | Sentinel | Behavior |
| --- | --- | --- |
| `pm-no-file-guard.ts` | `<!-- intent-guard:pm-no-file-access -->` | Blocks direct MCP, selected file/shell/GUI tools, and out-of-team dispatch; keeps workspace coordination and the normal commit helper available. |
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

In PM workspace code, use direct `ws.agent.delegate/create` calls with literal
options. Every task needs a team specialist, either explicitly or via a literal
batch default. `product-manager` is only valid with `create` and literal
`topLevel: true`. The guard rejects indirect dispatch, computed or spread
options, and source with a slash operator or escaped identifier it cannot
inspect. Comments and prose strings are not treated as calls.

The guards use Pi's resolved OS temp directory and generic verification command
patterns rather than paths or helper names from a particular checkout. These
are workflow guardrails, not a security sandbox; there are no Codex hooks.
