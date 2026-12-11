# Visual Gemini Task walkthrough

Start with [the launch skill](../SKILL.md). This walkthrough adds UI and recovery detail; it grants no permissions.

## Parameters

| Parameter | Required value |
| --- | --- |
| `<HANDOFF_NOTE_ID>` | The exact eligible `gemini-handoff` note to claim, not the next available note. |
| `<OWNER_AGENT_ID>` | The active coordinator's agent ID in the same workspace; read back as `owner_agent_id`. |
| `<WORKTREE_PATH>` | The exact absolute worktree bound to the handoff note, even if additional folders or an approved parent are attached. |
| Covering folders | Checked, pre-approved rows with full paths equal to or containing each worktree required by this task. Folder access does not grant writes, extra handoffs or Send approval. |
| `<WRITE_POLICY>` | One line stating what may be written, e.g. `No repo writes.` or the task's explicitly authorized scope. A connected folder does not grant write authority. |

## Coordinator preflight

1. Verify the assigned operator's effective model and effort, and actual `mcp__cua_repl.js` / `js` availability. Run `lcu doctor` via the installed executable, not a PATH-only check. A ChatGPT install or pairing warning does not block a Gemini launch unless it impairs LCU runtime, macOS Accessibility or screen recording, the actual launcher tool, or access to the targeted Gemini window. `js_reset` does not fix permissions.
2. Resolve the installed `skills/gemini-visual-launch/SKILL.md` to its real location and use the parent of `skills/` as the Grimoire root. Run `python3 tools/deploy_local.py check --intent-bridge-only` from there (stdlib only). This is the sole pre-launch bridge check: it verifies the sealed build, regular `0600` v1 policy, executable Intent daemon binary and live stdio v2 tool discovery, without tool calls. It does not establish delivery. Do not check client configuration in the UI or run deploy to repair a failure.
3. Do not inspect Intent's legacy desktop flags or MCP server list or ask the user to enable an Intent switch. Hold on actual preflight failure; do not repair host state or fall back to legacy tools or shell-spawned computer use.
4. Confirm the exact eligible, unclaimed `gemini-handoff` note has no prior dispatch or unresolved Send. Read back `owner_agent_id` as the active wake recipient and reserve one launcher. Obtain one plain-language approval from the Principal, e.g. “May I briefly control the disposable Gemini window, verify the folders cover the required worktrees, and click Send once for handoff <HANDOFF_NOTE_ID>?” The approval covers both the brief LCU control and the exact Send. This runbook is not approval.

## Six-step visual launch

1. **Focus.** Focus only the designated disposable Gemini window and touch only Gemini.app. Stop and release on a wrong app/window, any unsent text, login/auth wall, permission or OS modal, takeover, or expired approval. Never clear a draft, dismiss a blocking modal, or change OS settings.
2. **Choose the Task.** For a new/blind launch, a prior chat in the designated window with an empty composer and no modal is not a wrong window. Click **New Chat** and choose **Task** if needed, without requesting permission to navigate. Verify no prior turns and an empty **Assign a task** composer before staging; an empty reply box alone is not a blank Task. For an explicitly directed continuation, use the Round-2 flow below instead.
3. **Folder readback.** Open **Folders** and inspect the complete menu or its accessibility tree, scrolling as needed. **All files** may be absent in the inspected menu; if present, it must be visibly off. A partial view does not prove absence. For each required worktree, verify a checked, pre-approved row with a full path that equals or contains it. A basename, truncated path, highlight, or matching string prefix is not proof. Actively check one or more approved rows as needed: the exact worktree first, otherwise its narrowest pre-approved ancestor. Leave other approved checked rows intact; do not ask for another confirmation or open the OS picker. After adjustments, re-read the full paths and checkmarks for all required worktrees and repeat the **All files** check. Hold and release if the menu or coverage cannot be verified, a required path needs a new grant, or a present **All files** control is on or indeterminate. Keep Gemini-only screenshot evidence in the `cua_repl` session (no external asset transfer), then close the menu.
4. **Stage the trigger.** Substitute the parameters in this one-line ASCII template and paste it into the verified Task's composer (or type it and verify exact input). Use the worktree bound to the exact note; do not substitute an attached parent or add a path list. Never paste the task body or transliterate a path. macOS input sources are per document: verify the focused composer, not another window or a global input setting.

   ```text
   Use intent-bridge to claim and follow handoff <HANDOFF_NOTE_ID> in <WORKTREE_PATH>. <WRITE_POLICY>
   ```

5. **Visual readback and one Send.** In that same Task, re-read the full visible trigger, including note ID, path and write policy, and confirm folder coverage and the **All files** gate against step 3. If any evidence is missing or mismatched, or Send is disabled, stop and release. Otherwise click enabled **Send** exactly once. Never use Enter as a fallback.
6. **Observe and release.** Take one immediate Gemini-only screenshot. Record `observed` if the exact submitted turn is visible in that Task; otherwise record `uncertain` (including a lost click reply or missing screenshot). Stop all GUI actions and release control immediately in either case. Do not wait for a reply or resend. Report the last verified step and any staged draft or selection to the coordinator.

## Explicit Round-2 continuation

Only the Principal can direct reuse of the same session. Keep the same liaison; prepare a fresh eligible tagged note ID and obtain one fresh approval as in preflight step 4. Verify the same Round-1 Task and empty composer, then apply step 3 to all required worktrees. The number of checked rows is not a gate. Skip **New Chat** and do not ask for repeat folder consent. If the Task or either folder gate cannot be verified, hold and release. Stage, read back, click once, observe, and release as above. Gemini claims and settles the new note; never reopen the Round-1 lease.

## Bridge reconciliation and verification

1. **Claim:** Gemini uses `claim_handoff` with `<HANDOFF_NOTE_ID>` on the chosen v2 route. Stop if `claimed:false`. Before work, verify the returned folder and owner match the parameters; obey `<WRITE_POLICY>`. If a fixable prerequisite requires a pause, use `pause_handoff` and `resume_handoff` in the same chat; use only the new token after resume. Pausing does not write an Intent task status.
2. **Settle:** Gemini calls `settle_handoff` with the winning token, final Markdown, the truthful status (`complete` or `blocked`), and a `message` requesting coordinator review. This uses the same deduplicated append as `post_report` before finishing and queuing the wake. Do not post a second report or change the payload on replay.
3. **Verify independently:** The coordinator checks `in_progress` on the same note or its matching claim receipt, then verifies `complete` (record `blocked` as such), the matching report and full SHA-256 marker, and the actual wake in `<OWNER_AGENT_ID>`'s conversation or queue. `read_handoff` is read-only and redacts report markers; use the full Intent note to verify the marker. A queued receipt is not proof of a received wake, and task status alone is not proof of settlement. Record launch (`observed`/`uncertain`/`not sent`) and bridge results (claim, report, status, wake) separately; do not infer unobserved milestones.

## Abort and troubleshooting

| Observation | Action |
| --- | --- |
| Unrelated app warning from `lcu doctor` | If the LCU runtime, required permissions, launcher tool and Gemini window are healthy, continue. Do not change settings for another app. |
| Legacy `mcp__computer_use__*` reports `bootstrapTimedOut` | Do not retry that route. The timeout is not evidence of LCU health or confirmed permission denial on another tool. |
| `errAEEventNotPermitted` or confirmed host TCC denial | Stop after one probe; no reset/retry. Native CLI checks can verify non-GUI state only: mark host GUI unexercised. If live GUI is required, call `ws.agent.reportBlocker` with `[HOST_CU_TCC_BLOCKED]`. |
| Menu cannot be inspected, a present **All files** control is on or indeterminate, or no verifiable coverage from existing grants | Stop before Send and release. Do not toggle **All files** as a workaround or open the OS picker to add access. |
| Ambiguity, takeover, or expired approval before Send | Stop, release control, and report the last verified step and any staged draft or selection. Do not clear it as cleanup. |
| Send may have happened | Release control. Coordinator checks the same handoff's claim and settlement state without claiming it, e.g. with `read_handoff` and `list_handoffs` on the existing route. No claim yet is **not** proof of no Send. Never blindly resend, switch routes, or repost; follow the [bridge recovery procedure](../../../mcps/intent-bridge/README.md#operator-recovery-and-rollback) for unresolved effects. |
