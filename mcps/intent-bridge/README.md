# Intent handoffs for Gemini Task mode

An Intent agent prepares a tagged task. Gemini does the work in its own connected folder, appends a report, and asks the Intent owner to review. The bridge is a local **stdio tool server**, not a model proxy or a folder-access service. It needs no API key. TypeScript and the official MCP SDK handle tool schemas, transport, and client interoperability without a separate web service.

## Build and register

With Intent running and Node.js 20 or newer installed, run from the checkout root:

```sh
cd mcps/intent-bridge
npm ci && npm run build
printf 'Command: %s\nArgument: %s/dist/index.js\n' "$(command -v node)" "$(pwd -P)"
```

In Gemini Task mode → Connectors → Custom (local, stdio), use **intent-bridge** as the name. Paste the printed absolute Node executable as **Command**, and the absolute script path as **one argument**. Do not paste the labels, use a shell, or rely on tilde expansion. Point at a stable checkout; rebuild and update the argument if it moves. Registration is manual: the SDK transport has been tested, not the Gemini settings UI.

Set **INTENT_BRIDGE_WORKSPACE_ALLOWLIST** to a comma-separated list of permitted Intent workspace IDs (recommended: only the workspace you connect). Unset means all active workspaces; explicitly empty permits none. Connected Folders controls Gemini's filesystem access independently.

The server invokes the Intent-bundled `intentd call METHOD --params JSON` directly. On macOS its default executable is inside `/Applications/Intent.app/Contents/Resources/intentd/`. Set **INTENTD_BIN** for another installation. Normally the CLI finds the socket in the signed-in user's Intent data directory; set **INTENTD_DATA_DIR** only for a nondefault daemon. If disconnected, start Intent and check the executable and data directory. No global settings are changed.

## Prepare a handoff in Intent

Create a note with the actual **note tag** `gemini-handoff` (not a hashtag in the body). Prefer a task note with initial task status `not_started`. Replace the owner placeholder with the Intent agent's full ID in the same workspace:

```markdown
---
owner_agent_id: agent-<uuid>
---
# Repair empty input handling
Return an empty result for an empty input rather than throwing.

## Acceptance Criteria
- [ ] Add a regression test for the empty case.
- [ ] Run the parser tests and record the result.
```

The target folder defaults to the Intent worktree (or repository folder for a plain-folder workspace). An optional `workspace_folder: /absolute/path/to/subfolder` line in the header can narrow the requested working directory; it does **not** grant filesystem access. Task metadata is authoritative for status; do not maintain a second status in the body. If no owner is supplied, a single task assignee can be the owner. Use trusted notes: editing the owner field changes who receives future notifications.

## Run and review

1. Connect the intended workspace folder in Gemini. Say: **“Pick up the Intent handoff for this folder. Show me the acceptance criteria before editing.”**
2. Gemini calls **list_handoffs**, matches the workspace folder, then **read_handoff** with the note ID. If several tasks match, select one. If the folder differs, the note was truncated, or the owner is missing, resolve that before starting.
3. Gemini calls **set_status** with `in_progress`, implements and tests inside the connected folder, then calls **post_report** with the changes, test evidence, and limitations. The report is appended, never substituted for the original note.
4. Gemini sets `complete` or `blocked` and calls **notify_agent** with the same note ID and a short review request. It cannot supply a recipient ID. A queue receipt means Intent accepted the message, not that review has finished.

Only these five tools are registered. Runtime RPCs are restricted to workspace listing, note listing/reading/appending, task status updates (including task promotion for a plain tagged note), owner lookup, and queueing. No shell, delete, configuration, sharing, credential, or model APIs are exposed. Output is bounded; notification and report writes are not idempotent. If a write times out, inspect the note or queue before retrying.

## Verify

- `npm test`: mocked daemon, input and scope checks, and a complete SDK client/server workflow.
- `BRIDGE_TEST_WORKSPACE=<id> BRIDGE_TEST_OWNER=<agent-id> npm run test:e2e`: opt-in **live** test, from this package directory in the target checkout. It checks the workspace folder first, creates one uniquely titled note, exercises all five tools through a child stdio server, checks the appended text and task state, verifies a notification receipt, then deletes the fixture and confirms it is gone. The real notification remains in the owner's conversation. Only the test harness can create/delete the fixture; the connector cannot.
