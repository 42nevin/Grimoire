# Visual Gemini handoff launch

Use this runbook for **one explicitly approved Send** in a disposable Gemini Task chat. It does not authorize unattended Send.

- **Launch:** The [desktop operator](../../specialists/desktop-operator.md) uses Local Computer Use (LCU) through `mcp__cua_repl.js` to focus Gemini, create a Task, attach the approved folder, stage the instruction, and click Send once. The operator stops immediately after reading back the launch. Rendered full paths and checkmarks replace the fragile pure-AX folder-selection path; an AX element or click result alone does not prove attachment.
- **Work and settlement:** Gemini uses [intent-bridge v2](README.md) for the exact-note `claim_handoff` (Lease v2), `pause_handoff`/`resume_handoff` when needed, SHA-256-deduplicated `post_report`, and `settle_handoff` with a wake notification to the coordinator. The operator does not claim, update task state, or stay to watch.

**Architecture only:** The PM designates the launcher as the active receiving coordinator (`owner_agent_id`), who immediately releases Desktop Control and then receives the wake, verifies Gemini's settlement as below, and relays the verified draft or note link to the PM.

## Parameters

| Parameter | Required value |
| --- | --- |
| `<HANDOFF_NOTE_ID>` | The exact eligible `gemini-handoff` note to claim, not the next available note. |
| `<OWNER_AGENT_ID>` | The active coordinator's agent ID in the same workspace; read back as `owner_agent_id`. |
| `<WORKTREE_PATH>` | The exact absolute worktree path for the task, even if an approved parent is attached. |
| `<APPROVED_FOLDER_PATH>` | Prefer the exact worktree. Use a broader, already approved parent only if the user confirms that exact parent at action time **directly in the desktop operator's thread**. |
| `<WRITE_POLICY>` | One line stating what may be written, e.g. `No repo writes.` or the task's explicitly authorized scope. A connected folder does not grant write authority. |

## Coordinator preflight

1. On macOS, confirm LCU is installed and `lcu doctor` passes. In **Privacy & Security**, the owner enables **Accessibility** for **ChatGPT Computer Use** and **Screen & System Audio Recording** for **ChatGPT**. Do not grant these permissions to Intent. The operator uses LCU `js` through `mcp__cua_repl.js`; `js_reset` resets session state only, not permissions. Never use `ws.desktop.*`, `mcp__computer_use__*`, or shell-spawned computer-use wrappers.
2. Confirm Gemini has one working bridge v2 route (Hub or direct stdio) under the [shared bridge policy](README.md#build-and-register). Check that the exact note has the actual `gemini-handoff` tag, is eligible and unclaimed, and has no prior dispatch or unresolved Send. Set and read back `owner_agent_id` as `<OWNER_AGENT_ID>`; verify the coordinator is active, not retired.
3. Reserve the handoff for one launcher; no parallel dispatcher or manual Send. Verify the assigned desktop operator's configured model and effort. Record the **Principal Gate** approval for one live Send and an owner-granted, time-limited Desktop Control window on an unlocked Mac. Confirm the designated disposable Gemini window and parameters. This runbook is not approval.

## Six-step visual launch

1. **Focus.** Focus only the designated disposable Gemini window and touch only Gemini.app. Stop on a wrong window, existing draft, login/auth wall, OS prompt, takeover, or expired grant. Never clear someone else's draft or change OS settings.
2. **New Task.** Click **New Chat**, then choose **Task** if needed. Verify a blank conversation surface with no prior turns and an empty **Assign a task** composer. An empty reply box alone is not a new Task.
3. **Folder selection.** Open **Folders** and inspect the full list, scrolling as needed. Require the full `<APPROVED_FOLDER_PATH>` and a readable check state; a basename, truncation, or highlight is not proof. Before clicking, stop if any other root or **All files** is checked, or if the list cannot be inspected. Select the approved row only if unchecked. Independently verify its sole checkmark, retain Gemini-only screenshot evidence inside the `cua_repl` session (no external asset transfer), then close the menu. Never choose **All files**, add a folder grant, or adjust other attachments.
4. **Stage the trigger.** Substitute the parameters in this one-line ASCII template and paste it into **Assign a task** (or type it and verify exact input). Use single-line ASCII values for this flow; never transliterate a path. macOS input sources are per document: verify the actual focused composer, not another window or a global input setting.

   ```text
   Use intent-bridge to claim and follow handoff <HANDOFF_NOTE_ID> in <WORKTREE_PATH>. <WRITE_POLICY>
   ```

5. **Visual readback and one Send.** In that same Task, re-read the full visible trigger, including note ID, path and write policy, and confirm the attached folder against step 3. If any evidence is missing or mismatched, or Send is disabled, stop. Otherwise click enabled **Send** exactly once. Never use Enter as a fallback.
6. **Observe and release.** Take one immediate Gemini-only screenshot. Record `observed` if the exact submitted turn is visible in that Task; otherwise record `uncertain` (including a lost click reply or missing screenshot). Stop all GUI actions and release Desktop Control immediately in either case. Do not wait for a reply or resend. Report the last verified step and any staged draft or selection to the coordinator.

## Bridge reconciliation and verification

1. **Claim:** Gemini uses `claim_handoff` with `<HANDOFF_NOTE_ID>` on the chosen v2 route. Stop if `claimed:false`. Before work, verify the returned folder and owner match the parameters; obey `<WRITE_POLICY>`. If a fixable prerequisite requires a pause, use `pause_handoff` and `resume_handoff` in the same chat; use only the new token after resume. Pausing does not write an Intent task status.
2. **Settle:** Gemini calls `settle_handoff` with the winning token, final Markdown, the truthful status (`complete` or `blocked`), and a `message` requesting coordinator review. This uses the same deduplicated append as `post_report` before finishing and queuing the wake. Do not post a second report or change the payload on replay.
3. **Verify independently:** The coordinator checks `in_progress` on the same note or its matching claim receipt, then verifies `complete` (record `blocked` as such), the matching report and full SHA-256 marker, and the actual wake in `<OWNER_AGENT_ID>`'s conversation or queue. `read_handoff` is read-only and redacts report markers; use the full Intent note to verify the marker. A queued receipt is not proof of a received wake, and task status alone is not proof of settlement. Record launch (`observed`/`uncertain`/`not sent`) and bridge results (claim, report, status, wake) separately; do not infer unobserved milestones.

## Abort and troubleshooting

| Observation | Action |
| --- | --- |
| `ws.desktop.*` disabled | Use LCU only if the Desktop Control grant and prerequisites hold. Do not try to enable the legacy surface or use shell wrappers. |
| Legacy `mcp__computer_use__*` returns `bootstrapTimedOut` under Intent | Do not retry that route. Use `mcp__cua_repl.js` / LCU. Do not treat the timeout alone as a successful probe or as confirmed TCC denial on another tool. |
| `errAEEventNotPermitted` or confirmed host TCC denial | Stop after one probe; no reset/retry. Native CLI checks can verify non-GUI state only: mark host GUI unexercised. If live GUI is required, call `ws.agent.reportBlocker` with `[HOST_CU_TCC_BLOCKED]`. |
| Exact folder missing, ambiguous, or not fully readable | Stop before Send. Use only a fully readable, pre-approved parent that contains the exact worktree and that the user confirms directly in the desktop operator's thread at action time. Do not grant new access or substitute `All files`. |
| Ambiguity, takeover, or expired grant before Send | Stop, release control, and report the last verified step and any staged draft or selection. Do not clear it as cleanup. |
| Send may have happened | Release control. Coordinator checks the same handoff's claim and settlement state without claiming it, e.g. with `read_handoff` and `list_handoffs` on the existing route. No claim yet is **not** proof of no Send. Never blindly resend, switch routes, or repost; follow the [bridge recovery procedure](README.md#operator-recovery-and-rollback) for unresolved effects. |
