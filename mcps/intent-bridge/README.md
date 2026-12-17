# Intent handoffs for Gemini Task mode

An Intent agent prepares a tagged task. Gemini does the work in its authorized connected folders, appends a report, and asks the Intent owner to review. The bridge is a local **stdio tool server**, not a model proxy or a folder-access service. It needs no API key. TypeScript and the official MCP SDK handle tool schemas, transport, and client interoperability without a separate web service.

## Build and register

From a stable Grimoire checkout with Node.js 20+ and npm, run `python3 tools/deploy_local.py deploy --intent-bridge`. Use the absolute executable and entrypoint printed under **Intent Bridge stdio command**. Choose one registration:

- **Magpie Hub**: enable `intent-bridge` in Magpie Library and route it through the Hub, not as a separate Direct entry. Reuse a working connector. For Gemini Local MCP, register the Hub once as `magpie-hub` and manage downstream tools in Magpie. For [tools on demand](https://usemagpie.ai/docs/mcp-router), use the Other apps URL ending in `/mcp/magpie/hub?tools=on-demand` only if the wider Library scope is approved. Antigravity's `agy mcp list`, a JSON entry or a Gemini `@` suggestion does not prove Task access.
- **Direct stdio**: register `intent-bridge` in the trusted client with the printed command. Do not broaden file access.

For launch preflight, use `python3 tools/deploy_local.py check --intent-bridge-only` from that checkout. It verifies the policy, executable and sealed build, then initializes the live stdio server and lists its v2 tools without invoking any tool, writing state or using a GUI. A passing check does not establish that any particular client is registered or that a handoff was delivered.

Preflight checks whether the installed build still matches its inputs before starting it. It reads the package manifests, optional `.npmrc`, sources listed in `tsconfig.json` (`files`), their compiled JavaScript, and paths recorded after a clean `npm ci`. It does not scan neighboring files. Add new bridge modules to `files` and rebuild. Older builds use the source paths in their existing receipt.

Inspect unexpected changes before rebuilding. Preflight names unreadable or missing files and reports up to five differences relative to `mcps/intent-bridge`, with a count of any remaining differences.

All bridge routes use `~/.config/intent-bridge/config.json` (mode `0600`). For example:

```json
{"schemaVersion":1,"workspaceScope":{"mode":"allowlist","workspaceIds":["your-workspace-id"]}}
```

An empty allowlist permits none; `{"mode":"unrestricted"}` explicitly permits all active workspaces. Remove the obsolete `INTENT_BRIDGE_WORKSPACE_ALLOWLIST` variable even if it is empty; a stale variable or invalid policy refuses startup. Stop and restart callers after changing policy. Connected Folders controls Gemini's filesystem access independently.

The bridge invokes `intentd call METHOD --params JSON` directly. It defaults to the macOS Intent-bundled executable and the normal Intent data directory. For a nondefault installation, set optional absolute `intentdBin` and `intentdDataDir` in the shared policy, not in individual connectors. If disconnected, start Intent and check those bindings.

## Task tool visibility

**Gemini worker:** use only the connector and dispatch method named in the trigger. Before file access, reuse this Task's current result or run the selected discovery once. [Two-stage](#two-stage-magpie-handoff) always requires fresh discovery after Send. Require all four worker tools in one namespace. For example, Magpie may return:

- `intent-bridge__read_handoff`
- `intent-bridge__claim_handoff`
- `intent-bridge__read_notes`
- `intent-bridge__settle_handoff`

| Task exposes | How to call |
| --- | --- |
| All four named tools directly | Invoke them directly. No discovery call needed. |
| Magpie `find_tools` and `call_tool` | Scope `find_tools` to Intent Bridge. Pass each returned `name` and its `arguments` to that connector's `call_tool`. No `list_mcp` required. |
| Gemini `list_mcp` and `execute_mcp` | List the selected server with `list_mcp`. Dispatch its exact names through `execute_mcp`. |

For example, with the spelling above, the first Magpie `call_tool` input for a synthetic note is:

```json
{"name":"intent-bridge__read_handoff","arguments":{"noteId":"sample"}}
```

Do not guess an underscore in place of a hyphen. Never pass code, call `run_code` (even through `call_tool`), scan files for configuration, or use shell, CLI or daemon fallbacks. On timeout, denial or missing tools, stop and report the failed step; do not switch methods, re-register or replay.

**Maintainer:** separate registration, server health and Task exposure. To check the configured Hub without sending a task, use an approved MCP client's `initialize` and `tools/list` only. On-demand catalogs can omit worker names. Neither a server catalog nor a successful call to an unrelated tool proves that this Task can reach the bridge.

**Operator:** `python3 tools/gemini_launch.py client` reads normalized evidence on stdin. It does not call Gemini or perform discovery. Supply the expected session independently. Omit `client` if the host cannot expose trustworthy Task evidence. Never send a probe or assume success. Synthetic example (not a wire format):

```json
{
  "session": "demo", "note": "sample", "worktree": "/work/jobs/demo",
  "client": {
    "app": "Gemini.app", "session": "demo", "route": "hub", "status": "active", "version": 2,
    "server": "magpie-hub", "direct": ["find_tools", "call_tool"],
    "find_tools": {
      "session": "demo", "server": "magpie-hub", "ok": true,
      "tools": ["intent-bridge__read_handoff", "intent-bridge__claim_handoff",
                "intent-bridge__read_notes", "intent-bridge__settle_handoff"]
    }
  }
}
```

`direct` lists the Task's callable handles, including deferred tools. Version 2 means the bridge workflow, not npm or the MCP wire date. Never supply credentials.

- **Direct:** supply the four exact callable names and omit both discovery results.
- **Magpie on demand:** use `route:"hub"` and the observed server (`magpie` or `magpie-hub`). For qualified handles, use the full observed connector ID in both `server` fields, e.g. `custom_local_mcp__magpie-hub-a1b2c3`. Keep that exact prefix and colon on both `direct` handles, not on the returned worker names. Do not reuse an ID after re-registration.
- **Gemini native:** replace the pair with `list_mcp` and `execute_mcp` (both bare or both `client:`-prefixed). Use `list_mcp` instead of `find_tools` as the result key. On `stdio`, use server `intent-bridge` and bare worker names.

Supply only the selected discovery result. Use `ok:false` for failure. Never combine partial results, even within one Task.

- `ready` (exit 0): all four worker tools in one current active v2 surface. Server preflight also checks `read_note` and `append_note` for other roles.
- `discovery-required`: a matching pair exists, but the four names are not yet verified. `next` names the read-only operation, not permission to send a message. `discovery-failed`: stop; no retry.
- `unknown`: hidden, incomplete visibility or wrong session. `broker-only`: Run Code but no named bridge tools. `missing-tools`: visible inventory lacks required names. None proves the connector is unregistered.
- `not-registered`, `disabled`, `disconnected` require explicit client evidence. `wrong-version` requires an observed version mismatch. Non-ready exits 1; invalid input exits 2. Hold verified delivery once. Do not open settings or type a probe.

### Two-stage Magpie handoff

Use `mode:"two-stage"` only when the Principal explicitly permits **one Send before Task discovery**. A general Send grant or failed verified check is not a mode change. Keep the same fresh note, frozen read plan, owner, Task, grant, folder, draft and [one-Send ledger](#one-send-ledger) checks. A discovery failure costs the Send.

**Before Send**, pass the installed `check --intent-bridge-only` gate. From trusted, current registration evidence, pin the enabled Gemini.app on-demand Hub, its registered handle pair and the exact downstream bridge name. This proves registration, **not** Task exposure. Neither the Bridge catalog alone nor a prior Task is enough. Do not include URLs, credentials or note bodies. Synthetic `python3 tools/gemini_launch.py trigger` input:

```json
{
  "mode": "two-stage", "twoStageApproved": true, "serverPassed": true,
  "session": "demo", "note": "sample", "worktree": "/work/jobs/demo",
  "registration": {
    "app": "Gemini.app", "route": "hub", "status": "enabled",
    "server": "magpie-hub", "handles": ["find_tools", "call_tool"], "bridge": "intent-bridge"
  }
}
```

Use the [observed server and handle spelling](#task-tool-visibility), including full Local MCP qualifiers when shown. `bridge` pins `intent-bridge__` or `intent_bridge__` by its registered name, never by guessing. Omit `client` only if the Task inventory is hidden. If visible, the same Task must show that Hub's pair awaiting discovery, not a failed or partial result.

Keep `mode`, registration and session fixed through `trigger`, `stage` and `spend`. Use `trigger` to decide whether the discovery-first line can be generated. Do not gate this mode on `client` exiting 0: it still reports `unknown` or `discovery-required` before discovery, never `ready` from registration. The helper checks supplied observations; it cannot inspect the app or confer permission.

**After Send**, Gemini's first action is one `find_tools` for Intent Bridge on that Hub, not a separate message. Only a complete result with all four exact v2 names permits `call_tool(name, arguments)`, starting with `read_handoff` for the bound `noteId`. On missing handles, failure, truncation or mismatch, report the blocker in the Task and stop before any file access, read or claim. No retry, other route or second Send. An owner with trustworthy Task observations can check them offline with `client` using the original mode, session and registration plus the [Task result](#task-tool-visibility); this is not a worker CLI step or a reason to keep the GUI open. Neither an observed Send nor `ready` replaces [owner evidence](#owner-evidence).

## One-Send ledger

One operator on one host. From the installed root, run `python3 tools/gemini_launch.py <operation>` with a JSON object on stdin. The helper never controls the desktop. All participants must share the same private local ledger under `~/.local/state/grimoire/`; it cannot prevent an independent person from clicking. If exclusive control or the prior dispatch history is uncertain, stop. Do not remove or reset records to retry.

1. The owner records the approved binding and attempt ID before dispatch. Check `status` with `workspace` and `note` against this record. No local reservation does not prove no previous Send. The [operator procedure](../../skills/gemini-visual-launch/references/visual-launch.md) defines the evidence to collect. Do not ask the user to fill out JSON.
2. `stage` takes the [synthetic fixture's shape](../../tools/test_gemini_launch.py) with actual observations. Include workspace, note, round, owner, attempt, operator, window, session, mode (`verified` by default, explicitly approved `two-stage` or `literal`), exact line and worktree, optional `additionalWorktrees`, grant, UI and preflight evidence. Grant times are Unix seconds; use the shortest effective authority interval. Flags are evidence supplied by the operator, **not** new permissions. `bounded-lcu` requires explicit host support; `lease` also requires a live host lease ID. First writer reserves the note and prompt digest. No raw prompt is persisted.
3. After staging, `spend` takes the same binding with fresh observations and entire composer readback. Only a successful `click-once` result permits the bound operator's immediate single click, subject to continuing authority. The transaction records spent/uncertain **before** returning. A crash can cost an unused click; it cannot justify another one. On takeover stop actions first, then fence a reservation with `takeover` (workspace and note). A spent row stays spent.
4. `event` takes workspace, note, attempt, `origin` (Unix nanoseconds at observation, not receipt), and `stage`: `observed` with evidence `submitted-turn`, `stopped`, then `released` only with matching `leaseId` and evidence `host-ack`. Stale and duplicate updates have no effect. `status` is not a click permit. Record any pre-reservation blocker and last action in the owner's attempt record. No second stage on an existing reservation.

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

For a visual launch, follow the [Gemini visual launch skill](../../skills/gemini-visual-launch/SKILL.md). Use named MCP tools through direct stdio or Magpie Hub. Never use Run Code / `run_code`, even inside Hub. In Gemini's folder menu, select already-approved entries for every required worktree. Prefer exact paths, then the narrowest approved ancestors. Leave other approved rows checked. Verify the full paths and checkmarks as the skill describes; do not add OS grants.

1. After a successful `read_handoff`, check the exact note, owner and folder before claiming. Use one route throughout. No shell, CLI, generic code runner or raw daemon calls. Stop if the selected tools are unavailable, request consent, or deny a call. Do not retry a denial with different text or transport.
2. For a visual handoff, use **claim_handoff** once for the exact note. Never substitute **claim_next_handoff**. Only separately authorized queue workers use that tool to take the oldest task by workspace ID or absolute folder. **Stop if `claimed:false`.** Check the returned folder and owner before editing. If a prerequisite can be fixed in the same chat, **pause_handoff** then **resume_handoff** leaves Intent status unchanged and returns a fresh token. Do not try to reopen a blocked task through the bridge.
3. Finish with **settle_handoff** (`noteId`, `claimToken`, `markdown`, `status: "complete" | "blocked"`, optional `message`). It appends first, then sets the task status, then optionally queues a review request. For existing non-visual legacy clients, pass the same note ID and winning token to **post_report → set_status → notify_agent**. Claimed `set_status` refuses to finish without a report unless explicitly passed `allowWithoutReport: true`. The compound tool never takes that option.
4. For read-only inspection, **list_handoffs** defaults to `filter:"claimable"` (open/not_started). Use `in_progress` for running work, `open` for all nonterminal work including blocked, or `all` for history. Explicit `filter` overrides legacy `includeCompleted`. **read_handoff** does not claim and redacts old and new report markers.
5. Follow the [visual Gemini launch walkthrough](../../skills/gemini-visual-launch/references/visual-launch.md). Pass the mode's evidence, `note` and exact `worktree` to `python3 tools/gemini_launch.py trigger`. Verified requires `ready`; two-stage produces a discovery-first `line` instead. Neither reserves nor sends. Never use a new chat to retry a spent handoff.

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
| `read_notes` | `handoffId`, `claimToken`, optional `noteIds` (at most 64 distinct IDs) and optional `totalMaxChars`. Omitted IDs use declaration order; explicit IDs use caller order, including an empty list. Checks all grants before fetching under one lease lock and rechecks live authority before returning `{notes:[{noteId,content,truncated}]}`. A denied/missing/archived/unreadable row, expiry or revocation fails the whole batch without returning partial text. |
| `append_note` | `handoffId`, `noteId`, `claimToken` and bounded `markdown`. Appends only to an explicitly approved, nonarchived ordinary note and returns `{noteId,appended:true}`. Never writes to `spec` or handoff-tagged notes. Bridge markers and task-creation directives are rejected. |

### Plan approved reads before Send

Standalone `read_note` and `read_notes` enforce the same limits for every client. The first limit reached wins. There is no separate per-note quota.

| Per call, in UTF-16 code units | Default and maximum |
| --- | ---: |
| Sum of redacted bodies (`rawChars`) | 400,000 |
| Compact JSON including IDs, flags and escapes (`outputChars`) | 240,000 |
| Serialized MCP text result, including the escaped JSON string (`resultChars`) | 240,000 |

The raw limit is not a delivery guarantee. A quote costs two units in the payload and four inside the MCP result. The 240,000 ceiling leaves 16,000 units below an observed client cutoff of 256,000. It does not measure additional hub wrappers, JSON-RPC frames or model tokens.

`INTENT_BRIDGE_MAX_OUTPUT_CHARS` can lower the inner JSON limit, never raise the result ceiling. Unplanned reads can return partial content at code-point boundaries with `truncated:true`. Other tools retain their 48,000-unit JSON ceiling, including the **entire** `claim_handoff` receipt with any bundled notes. Use standalone reads for planned batches.

Remove `maxCharsPerNote` from existing calls and plans. Both reject this obsolete parameter. To request a smaller raw batch, pass `totalMaxChars` to `read_notes` and the planner.

Before dispatch, the owner pipes the complete frozen inputs in grant order to this offline command from the installed checkout:

```sh
node mcps/intent-bridge/dist/index.js plan-reads <<'JSON'
{"notes":[{"noteId":"facts","content":"First line\nSecond line"},{"noteId":"brief","content":"Review scope"}]}
JSON
```

Pass real inputs privately on stdin, not in command arguments or the trigger. Include any lower `totalMaxChars`, effective `maxOutputChars`, or lower `maxResultChars` (clamped `<= 240,000`, e.g. `220,000` to leave extra headroom for Magpie Hub wrapping) at the top level. Use the running connector's limits, not a newer build's, until it reloads. The planner neither fetches notes nor accesses leases.

- Exit 0 returns ordered `batches` with `noteIds`, `rawChars`, `outputChars` and `resultChars`, never bodies. Check exact ID coverage and put the ordered groups in the handoff. Replan if inputs or limits change.
- Exit 2: hold before Send. Check for duplicate IDs, incomplete sources or a note that cannot fit alone. Split oversized notes at the source and renew the approved ID list. Smaller groups cannot repair a single oversized note.
- Gemini claims once. Issue one `read_notes` per group with the same `handoffId` and winning `claimToken`, **sequentially**, never concurrently. Verify IDs, order and `truncated:false` on every row. Block on missing rows, incomplete JSON or client omission warnings even if every visible flag is false. Never resend or re-claim.

### Claim bundles

`claim_handoff` defaults to `includeBody:true` and `includeApprovedReadNotes:false`. After reviewing the full handoff and verifying its owner/folder, use `includeBody:false` for a receipt with the winning token, lease expiry, and note/workspace/owner IDs, target folder and status only. This does not skip full-body validation. With `includeApprovedReadNotes:true`, the receipt also includes the scoped note text under `notes`, even if the handoff body is omitted. A losing claim returns no token or notes. After a durable claim, a failed bundle produces the successful receipt with a sanitized `bundleError` and no partial notes. No mode guarantees client delivery: if the receipt is lost, stop and ask the owner to reconcile; never re-claim.

There is no note discovery, create, delete, or overwrite through these tools. Paused, expired, superseded, or settled claims do not authorize them. Append uses one target metadata precheck followed by one end-position append. **This is not atomic:** the live daemon does not enforce a conditional append here, so a concurrent retag or other metadata change can race the precheck. Keep the target stable while it is in use. On `APPEND_UNCERTAIN`, inspect the target in Intent and never automatically retry; the first append may already have landed. Errors do not echo raw daemon responses.

### Report size

`post_report`, `settle_handoff` and `append_note` accept up to 128,000 UTF-16 units of `markdown`. The bridge rejects oversized input rather than clipping it. The tool result limit applies to the receipt, not the submitted Markdown.

The host may reject a smaller write: `intentd call --params` passes serialized JSON as one argument. UTF-8 encoding and escaping affect its byte size. A confirmed pre-spawn `E2BIG` means that call did not submit the write. Shorten the input rather than splitting a settlement into several appends. If the outcome is uncertain, reconcile first.

### What a retry can and cannot do

- Use one private local lease directory per daemon across every route (shared policy `leaseDir`, default `~/Library/Application Support/intent-bridge/claims/`). A per-note lock serializes bridge writers, not humans in Intent. An expired claim cannot write; a stale running task requires explicit `takeoverStale:true` and a prior eligible lease. An expired lease still owns a running task: tokenless status changes do not bypass it. A manual status change after a verified Intent reopen removes the superseded lease *before* writing, even if Intent refuses or the reply is lost. Active uncertainty is not cleared by expiry or reopening.
- One report per claim. The bridge hashes the trimmed, LF-normalized Markdown as UTF-8 in a full SHA-256 marker, and records the confirmed hash privately. Retry with the same Markdown, not a revised report. While the append is uncertain, even a **full** note without the marker is not proof of no append. Do not repost manually or switch routes. A matching full marker can confirm the effect; a truncated read cannot. A confirmed hash can be replayed even if the note is now truncated.
- `concurrentIntentEditWarning` means the post-write revision/status could not prove a clean finish. The daemon's unconditional status write may already have replaced a late hold. Inspect Intent and restore the hold there if needed; the bridge does not undo the status or remove the report. An `observedRev` of `null` means the revision could not be read or classified. A hold already visible before the finish read is not overwritten. The first settlement notification requires the same status and revision proved by the finish readback. No first message is queued after a warning or a newer hold; a saved delivery receipt can still replay without sending another message.
- `notification.status` can be `notified` (queued, not reviewed), `not_requested`, `owner_retired`, `not_sent`, or `uncertain`. None rolls back the report or task status. An uncertain send stays fenced across restart; inspect the owner's queue before taking manual action. A proven pre-spawn CLI failure did not submit a request; fix the executable and retry on the same route. Timeouts, buffer errors and unproven submissions are not safe retries. Tokenless legacy writes have no retry guarantee.

### Owner evidence

Record UI submission separately. For both verified and two-stage handoffs the owner compares the winning claim, exact note and owner, complete settlement, canonical report with full SHA-256 marker, and an actually consumed matching wake. `notification.status: notified` means queued only. Do not relay on a missing receipt, status-only update, blocked finish or warning. Reconcile without a new claim.

Optional offline check for the owner only: `node dist/index.js verify-delivery` reads private JSON on stdin, never calls Intent and emits only booleans. It checks consistency, not the provenance of observations. Use independently collected evidence; do not request tokens in chat or put private data in command arguments, notes or logs.

- `expected`: approved `workspaceId`, `noteId`, `ownerAgentId`. `claim` and `settlement`: winning claim and settlement results for that attempt.
- `note`: actual workspaceId, noteId, live status, `full:true` and unredacted Intent content including owner header and report frame. A redacted worker read cannot substitute.
- `wake`: workspaceId, noteId, receiving ownerAgentId, `source:"intent-bridge"` and `received:true` only after consumption. Omit unavailable evidence. Exit 0 means consistent complete evidence, 1 incomplete or mismatched, 2 invalid. See the [synthetic cases](test/delivery.test.ts).

### Operator recovery and rollback

1. Stop **all** bridge callers (including Hub, direct connectors, and any workflow starting them) before touching lease state. If a killed process left a lock, use `node dist/index.js unlock --note <id> --callers-stopped`; it refuses a live lock owner. Do not remove a lock based on age.
2. Use `node dist/index.js reconcile --note <id> --callers-stopped` to record a positively observed commit without reissuing the write. If an outstanding append/claim cannot be ruled out, actually restart the daemon first, then add `--daemon-restarted`. To clear an unconfirmed append, the bridge also needs a full note. A lost finish acknowledgement requires that same restart attestation; reconciliation clears its fence, but does not infer from status alone that the bridge (not a human) wrote a terminal state. Inspect the report/status and notify manually if needed. Check the owner's queue separately for any uncertain send.
3. Upgrade is one-way: a current writer can read a v1 lease and writes the new layout on change. An unframed legacy marker alone proves a report exists, not which text was posted; the old active `post_report` can replay it as `legacyUnverified` and the seven-tool `set_status` can finish, but compound settlement requires a matching, frame-proven hash. A saved v1 notification receipt can replay with no new message. Never run v1 and v2 writers together or point a v1 writer at the v2 lease directory. To roll back, stop all callers, finish reconciliation and resolve active attempts/uncertain notifications as above, then preserve the v2 directory as a private backup and configure the older binary with a separate clean v1 directory and equivalent workspace scope. Do not resume old tokens or automatically reopen settled tasks. If you cannot account for pending effects, do not start v1 writers.
4. For a v1 lease with a pending first notification, stop all callers, check that the live note is `complete` or `blocked` and the report belongs to that claim, then run `node dist/index.js reconcile --note <id> --callers-stopped --confirm-legacy-settled`. This one-time action records the current revision; it sends nothing. Use `--allow-without-report` only when the operator has explicitly checked and accepted a missing report. Cancelled tasks, unresolved appends/status changes and uncertain sends cannot migrate through this command. It does not replace daemon-quiescent recovery; a later reopen or hold invalidates the first-send permission.

All routes share the same allowlisted daemon RPCs. The bridge exposes no shell, delete, configuration, sharing, credential, or model APIs.

## Verify

- `npm test`: mocked daemon, SDK workflow, an independent-process stdio claim race, and reopen/expiry/replay checks. No running GUI required.
- `BRIDGE_TEST_WORKSPACE=<id> BRIDGE_TEST_OWNER=<agent-id> npm run test:e2e`: opt-in **live** test, from this package directory in the target checkout. It matches the workspace folder first, creates a disposable handoff and ordinary target, then tests scoped read and append, denial, handoff settlement, and a real notification receipt through a child stdio server. Only the native harness creates and cleans up fixtures; it does not edit or delete `spec`. The notification remains in the owner's conversation.
