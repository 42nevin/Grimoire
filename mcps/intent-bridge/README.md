# Intent handoffs for Gemini Task mode

An Intent agent prepares a tagged task. Gemini does the work in its own connected folder, appends a report, and asks the Intent owner to review. The bridge is a local **stdio tool server**, not a model proxy or a folder-access service. It needs no API key. TypeScript and the official MCP SDK handle tool schemas, transport, and client interoperability without a separate web service.

## Build and register

With Intent running and Node.js 20 or newer installed, run from the checkout root:

```sh
cd mcps/intent-bridge
npm ci && npm run build
printf '"%s" "%s/dist/index.js"\n' "$(command -v node)" "$(pwd -P)"
```

In Gemini.app → Connectors → Local MCP, name the connector **intent-bridge**. Paste the entire printed line into **Command**. There is no separate argument field. Use absolute paths, not shell variables or tilde expansion. **Allow full file access** is a separate connector permission, broader than Connected Folders: leave it off if the local runner can already launch Node and access the daemon socket and private claim directory. Enable it only for a trusted local installation if those accesses require it. Point at a stable checkout; rebuild and restart the connector after updates.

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

1. Connect the intended folder in Gemini. For an explicit note use **claim_handoff** with its ID. To take the oldest available task use **claim_next_handoff** with a workspace ID or absolute workspace-folder path. Both select and claim in one call. **Stop if `claimed:false`.** A successful response includes the handoff (criteria, folder, owner), token and expiry. Verify the folder and owner before editing.
2. Implement and test inside the connected folder. Pass the **same claimToken** and note ID to **post_report**, **set_status** (`complete` or `blocked`), then **notify_agent**. A report is appended, never substituted for the original. A notification is queued only to the recorded owner; a receipt does not mean review has finished.
3. To inspect without claiming, **list_handoffs** defaults to `filter:"claimable"` (open/not_started). Use `in_progress` for running work, `open` for all nonterminal work including blocked, or `all` for history. Explicit `filter` overrides legacy `includeCompleted`. Results include the live revision, derived lease state and workspace folder, ordered by update time then note ID. Folder matching accepts a directory or descendant, not a partial directory name. **read_handoff** does not claim.
4. To dispatch without typing a prompt, install the separate [macOS background dispatcher](../../tools/gemini-dispatcher/README.md). It only reads Intent, then asks Gemini to claim a specific ID. An extra chat is not a second claim.

### Lease and recovery contract

- All local connector instances for one daemon must share **INTENT_BRIDGE_STATE_DIR**, default `~/Library/Application Support/intent-bridge/claims/`. Use a private local filesystem, not a network volume or one directory per worker. A per-workspace/note exclusive file lock serializes claims and writes. Inside the lock, the bridge rereads the live note. Intent owns task status and revision; the lease owns worker identity, expiry and notification receipt, not another task-status value. These locks cannot serialize a concurrent human edit or clients on another machine.
- **INTENT_BRIDGE_LEASE_TTL_MS** defaults to 45 minutes (1 second–24 hours). Size it for the work before starting. An expired token cannot write. A stale running note is never taken unless requested with `takeoverStale:true`. A running task without a bridge lease is not eligible for takeover. Reopening a task to `not_started` at a newer Intent revision invalidates the old claim immediately. Completing or blocking settles the task; the winning token can still notify/replay until expiry. Tokenless manual calls remain possible without an active claim.
- One report per claim: a hidden marker in the note is the retry receipt. A full note read that cannot rule out an existing marker fails closed. Normal notification retries use the stored queue receipt. If the process dies after starting delivery but before saving a receipt, it **does not send again**. Inspect the owner's conversation before manual recovery. Reports and notifications without a token have no replay guarantee.
- The lock protects only a short bridge operation, not the entire lease. A killed process may leave a `.lock`: stop **all** bridge instances, inspect its recorded workspace/note/PID and the live note/owner queue, then remove only that orphan lock and restart. Never remove a lock just because a lease expired. If the status update succeeded but no token was returned, wait for TTL and explicitly take over. Keep claim files private; a trusted Intent note reader can see its report marker.

The seven tools use the same eight allowlisted daemon RPCs. No shell, delete, configuration, sharing, credential or model APIs are exposed.

## Verify

- `npm test`: mocked daemon, SDK workflow, an independent-process stdio claim race, and reopen/expiry/replay checks. No running GUI required.
- `BRIDGE_TEST_WORKSPACE=<id> BRIDGE_TEST_OWNER=<agent-id> npm run test:e2e`: opt-in **live** test, from this package directory in the target checkout. It checks the workspace folder first, creates one uniquely titled note, exercises all five tools through a child stdio server, checks the appended text and task state, verifies a notification receipt, then deletes the fixture and confirms it is gone. The real notification remains in the owner's conversation. Only the test harness can create/delete the fixture; the connector cannot.
