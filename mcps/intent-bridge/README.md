# Intent handoffs for Gemini Task mode

An Intent agent prepares a tagged task. Gemini does the work in its authorized connected folders, appends a report, and asks the Intent owner to review. The bridge is a local **stdio tool server**, not a model proxy or a folder-access service. It needs no API key. TypeScript and the official MCP SDK handle tool schemas, transport, and client interoperability without a separate web service.

## Build and register

For installation, from a stable Grimoire checkout with Node.js 20+ and npm, use `python3 tools/deploy_local.py deploy --intent-bridge` to prepare the sealed build. Configure the trusted MCP client's local stdio registration with the quoted executable and entrypoint printed under **Intent Bridge stdio command**. Use absolute paths; do not grant broader file access than that client needs.

For launch preflight, use `python3 tools/deploy_local.py check --intent-bridge-only` from that checkout. It verifies the policy, executable and sealed build, then initializes the live stdio server and lists its v2 tools without invoking any tool, writing state or using a GUI. A passing check does not establish that any particular client is registered or that a handoff was delivered.

Preflight checks whether the installed build still matches its inputs before starting it. It reads the package manifests, optional `.npmrc`, sources listed in `tsconfig.json` (`files`), their compiled JavaScript, and paths recorded after a clean `npm ci`. It does not scan neighboring files. Add new bridge modules to `files` and rebuild. Older builds use the source paths in their existing receipt.

Inspect unexpected changes before rebuilding. Preflight names unreadable or missing files and reports up to five differences relative to `mcps/intent-bridge`, with a count of any remaining differences.

All bridge routes use `~/.config/intent-bridge/config.json` (mode `0600`). For example:

```json
{"schemaVersion":1,"workspaceScope":{"mode":"allowlist","workspaceIds":["your-workspace-id"]}}
```

An empty allowlist permits none; `{"mode":"unrestricted"}` explicitly permits all active workspaces. Remove the obsolete `INTENT_BRIDGE_WORKSPACE_ALLOWLIST` variable even if it is empty; a stale variable or invalid policy refuses startup. Stop and restart callers after changing policy. Connected Folders controls Gemini's filesystem access independently.

The bridge invokes `intentd call METHOD --params JSON` directly. It defaults to the macOS Intent-bundled executable and the normal Intent data directory. For a nondefault installation, set optional absolute `intentdBin` and `intentdDataDir` in the shared policy, not in individual connectors. If disconnected, start Intent and check those bindings.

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

The target folder defaults to the Intent worktree (or repository folder for a plain-folder workspace). An optional `workspace_folder: /absolute/path/to/subfolder` line in the header can narrow the requested working directory; it does **not** grant filesystem access. One handoff still binds one exact worktree for the claim and trigger. Additional authorized folder attachments do not change that binding or grant write authority. Task metadata is authoritative for status; do not maintain a second status in the body. If no owner is supplied, a single task assignee can be the owner. Use trusted notes: editing the owner field changes who receives future notifications.

## Run and review

For a visual launch, follow the [Gemini visual launch skill](../../skills/gemini-visual-launch/SKILL.md). Use direct MCP only. In Gemini's folder menu, select already-approved entries for every required worktree. Prefer exact paths, then the narrowest approved ancestors. Leave other approved rows checked. Verify the full paths and checkmarks as the skill describes; do not add OS grants.

1. After a successful `read_handoff`, check the exact note, owner and folder before claiming. Never invoke the bridge through Run Code / `run_code`. Stop if direct tools are unavailable, request consent, or deny a call. Do not retry a denial with different text or transport.
2. Claim a specific note with **claim_handoff**, or use **claim_next_handoff** with a workspace ID or absolute folder to take the oldest available task. **Stop if `claimed:false`.** Check the returned folder and owner before editing. If a prerequisite can be fixed in the same chat, **pause_handoff** then **resume_handoff** leaves Intent status unchanged and returns a fresh token. Do not try to reopen a blocked task through the bridge.
3. Finish with **settle_handoff** (`noteId`, `claimToken`, `markdown`, `status: "complete" | "blocked"`, optional `message`). It appends first, then sets the task status, then optionally queues a review request. For existing non-visual legacy clients, pass the same note ID and winning token to **post_report → set_status → notify_agent**. Claimed `set_status` refuses to finish without a report unless explicitly passed `allowWithoutReport: true`. The compound tool never takes that option.
4. For read-only inspection, **list_handoffs** defaults to `filter:"claimable"` (open/not_started). Use `in_progress` for running work, `open` for all nonterminal work including blocked, or `all` for history. Explicit `filter` overrides legacy `includeCompleted`. **read_handoff** does not claim and redacts old and new report markers.
5. For a separately approved one-time Send, follow the [visual Gemini launch walkthrough](../../skills/gemini-visual-launch/references/visual-launch.md). Stage only `Use intent-bridge tools directly via MCP to claim and follow handoff <HANDOFF_NOTE_ID> in <WORKTREE_PATH>. No repo writes.` An extra chat is not a second claim.

### Optional owner-approved workspace notes

Use a factual title, deliverable and acceptance criteria; keep launcher instructions out of the note. An owner can add exact, case-sensitive note IDs to the flat, **leading, closed handoff header** as comma-separated lists (no fences in the actual note):

```markdown
---
owner_agent_id: agent-<uuid>
approved_read_notes: facts,brief
workspace_folder: <WORKTREE_PATH>
---
No repo writes.
```

To authorize an append, add a separate `approved_append_notes: findings` line inside that header.

Absent or empty lists grant nothing. No wildcards, links, body declarations, quoted values, or duplicate fields. The bridge derives the workspace from the handoff and rechecks the policy, live grants, and winning active claim on every call. In a blind round the owner grants common inputs only; Gemini must not seek peer drafts. These tools check IDs, not the meaning of the note text.

| Tool | Arguments and behavior |
| --- | --- |
| `read_note` | `handoffId`, `noteId`, `claimToken`. Reads one explicitly approved, nonarchived note; returns `{noteId,content,truncated}` with bounded content and bridge claim/report markers redacted. Reading `spec` needs an explicit grant. |
| `read_notes` | `handoffId`, `claimToken`, optional `noteIds` (at most 64 distinct IDs), `maxCharsPerNote` and `totalMaxChars`. Omitted IDs use declaration order; explicit IDs use caller order, including an empty list. Checks all grants before fetching under one lease lock and rechecks live authority before returning `{notes:[{noteId,content,truncated}]}`. A denied/missing/archived/unreadable row, expiry or revocation fails the whole batch without returning partial text. |
| `append_note` | `handoffId`, `noteId`, `claimToken` and bounded `markdown`. Appends only to an explicitly approved, nonarchived ordinary note and returns `{noteId,appended:true}`. Never writes to `spec` or handoff-tagged notes. Bridge markers and task-creation directives are rejected. |

Use one `read_notes` call, not parallel `read_note` calls on the same lease. Batch defaults and maxima are 6,000 UTF-16 units per note and 48,000 total. The 128 KiB fetch ceiling and configured serialized output limit still bind, including metadata and JSON escapes. Markers are redacted before clipping at code-point boundaries; `truncated` includes upstream truncation.

`claim_handoff` defaults to `includeBody:true` and `includeApprovedReadNotes:false`. After reviewing the full handoff and verifying its owner/folder, use `includeBody:false` for a receipt with the winning token, lease expiry, and note/workspace/owner IDs, target folder and status only. This does not skip full-body validation. With `includeApprovedReadNotes:true`, the receipt also includes the scoped note text under `notes`, even if the handoff body is omitted. A losing claim returns no token or notes. After a durable claim, a failed bundle produces the successful receipt with a sanitized `bundleError` and no partial notes. No mode guarantees client delivery: if the receipt is lost, stop and ask the owner to reconcile; never re-claim.

There is no note discovery, create, delete, or overwrite through these tools. Paused, expired, superseded, or settled claims do not authorize them. Append uses one target metadata precheck followed by one end-position append. **This is not atomic:** the live daemon does not enforce a conditional append here, so a concurrent retag or other metadata change can race the precheck. Keep the target stable while it is in use. On `APPEND_UNCERTAIN`, inspect the target in Intent and never automatically retry; the first append may already have landed. Errors do not echo raw daemon responses.

### What a retry can and cannot do

- Use one private local lease directory per daemon across every route (shared policy `leaseDir`, default `~/Library/Application Support/intent-bridge/claims/`). A per-note lock serializes bridge writers, not humans in Intent. An expired claim cannot write; a stale running task requires explicit `takeoverStale:true` and a prior eligible lease. An expired lease still owns a running task: tokenless status changes do not bypass it. A manual status change after a verified Intent reopen removes the superseded lease *before* writing, even if Intent refuses or the reply is lost. Active uncertainty is not cleared by expiry or reopening.
- One report per claim. The bridge hashes the trimmed, LF-normalized Markdown as UTF-8 in a full SHA-256 marker, and records the confirmed hash privately. Retry with the same Markdown, not a revised report. While the append is uncertain, even a **full** note without the marker is not proof of no append. Do not repost manually or switch routes. A matching full marker can confirm the effect; a truncated read cannot. A confirmed hash can be replayed even if the note is now truncated.
- `concurrentIntentEditWarning` means the post-write revision/status could not prove a clean finish. The daemon's unconditional status write may already have replaced a late hold. Inspect Intent and restore the hold there if needed; the bridge does not undo the status or remove the report. An `observedRev` of `null` means the revision could not be read or classified. A hold already visible before the finish read is not overwritten. The first settlement notification requires the same status and revision proved by the finish readback. No first message is queued after a warning or a newer hold; a saved delivery receipt can still replay without sending another message.
- `notification.status` can be `notified` (queued, not reviewed), `not_requested`, `owner_retired`, `not_sent`, or `uncertain`. None rolls back the report or task status. An uncertain send stays fenced across restart; inspect the owner's queue before taking manual action. A proven pre-spawn CLI failure did not submit a request; fix the executable and retry on the same route. Timeouts, buffer errors and unproven submissions are not safe retries. Tokenless legacy writes have no retry guarantee.

### Operator recovery and rollback

1. Stop **all** bridge callers (including Hub, direct connectors, and any workflow starting them) before touching lease state. If a killed process left a lock, use `node dist/index.js unlock --note <id> --callers-stopped`; it refuses a live lock owner. Do not remove a lock based on age.
2. Use `node dist/index.js reconcile --note <id> --callers-stopped` to record a positively observed commit without reissuing the write. If an outstanding append/claim cannot be ruled out, actually restart the daemon first, then add `--daemon-restarted`. To clear an unconfirmed append, the bridge also needs a full note. A lost finish acknowledgement requires that same restart attestation; reconciliation clears its fence, but does not infer from status alone that the bridge (not a human) wrote a terminal state. Inspect the report/status and notify manually if needed. Check the owner's queue separately for any uncertain send.
3. Upgrade is one-way: a current writer can read a v1 lease and writes the new layout on change. An unframed legacy marker alone proves a report exists, not which text was posted; the old active `post_report` can replay it as `legacyUnverified` and the seven-tool `set_status` can finish, but compound settlement requires a matching, frame-proven hash. A saved v1 notification receipt can replay with no new message. Never run v1 and v2 writers together or point a v1 writer at the v2 lease directory. To roll back, stop all callers, finish reconciliation and resolve active attempts/uncertain notifications as above, then preserve the v2 directory as a private backup and configure the older binary with a separate clean v1 directory and equivalent workspace scope. Do not resume old tokens or automatically reopen settled tasks. If you cannot account for pending effects, do not start v1 writers.
4. For a v1 lease with a pending first notification, stop all callers, check that the live note is `complete` or `blocked` and the report belongs to that claim, then run `node dist/index.js reconcile --note <id> --callers-stopped --confirm-legacy-settled`. This one-time action records the current revision; it sends nothing. Use `--allow-without-report` only when the operator has explicitly checked and accepted a missing report. Cancelled tasks, unresolved appends/status changes and uncertain sends cannot migrate through this command. It does not replace daemon-quiescent recovery; a later reopen or hold invalidates the first-send permission.

All routes share the same allowlisted daemon RPCs. The bridge exposes no shell, delete, configuration, sharing, credential, or model APIs.

## Verify

- `npm test`: mocked daemon, SDK workflow, an independent-process stdio claim race, and reopen/expiry/replay checks. No running GUI required.
- `BRIDGE_TEST_WORKSPACE=<id> BRIDGE_TEST_OWNER=<agent-id> npm run test:e2e`: opt-in **live** test, from this package directory in the target checkout. It matches the workspace folder first, creates a disposable handoff and ordinary target, then tests scoped read and append, denial, handoff settlement, and a real notification receipt through a child stdio server. Only the native harness creates and cleans up fixtures; it does not edit or delete `spec`. The notification remains in the owner's conversation.
