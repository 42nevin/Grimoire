# Visual Gemini Task walkthrough

Start with [the launch skill](../SKILL.md). This walkthrough adds UI and recovery detail; it grants no permissions.

## Parameters

| Parameter | Required value |
| --- | --- |
| `<HANDOFF_NOTE_ID>` | The exact eligible `gemini-handoff` note to claim, not the next available note. |
| `<OWNER_AGENT_ID>` | The active handoff owner's agent ID in the same workspace; read back as `owner_agent_id`. For a Spec seat this is the named Lead. |
| `<WORKTREE_PATH>` | The exact absolute worktree path for the task, even if an approved parent is attached. |
| Covering folder | A checked, pre-approved row whose full path is the exact worktree or an actual ancestor. There may be other checked rows. This is folder access, not write or Send approval. |

## Owner and launcher preflight

1. Verify the selected worker identity/binding/effort and the authorized launcher's effective binding/effort against their configured entries. Confirm LCU `mcp__cua_repl.js` / `js` is actually available to the launcher. Locate the installed LCU executable and invoke it with `doctor`; not finding bare `lcu` on PATH is not a health result. On macOS the owner provides **Accessibility** for **ChatGPT Computer Use** and **Screen & System Audio Recording** for **ChatGPT**, not Intent. `js_reset` resets session state only, not permissions.
2. Start from the installed skill path reported by skill discovery. Resolve symlinks to the real `skills/gemini-visual-launch/SKILL.md`; take the parent of that `skills/` directory as the Grimoire root. From that root run read-only `python3 tools/deploy_local.py check --intent-bridge`. Do not run it from the task checkout or use deploy to fix a failed check. A passing check does not verify Gemini's connector: confirm Gemini has one working v2 route (Hub or direct stdio) under the [shared bridge policy](../../../mcps/intent-bridge/README.md#build-and-register).
3. Use those actual results, not Intent's `ws.mcp.listServers()` or the legacy `ws.agent.snapshot().desktopControl` field. Neither a missing legacy signal nor a positive one proves LCU or Gemini v2 availability. For a blind handoff, verify the drafting protocol's dispatch gate before staging. Hold if the installed checkout, check, doctor, binding, tool, or route cannot be verified. Do not repair host state or fall back to `ws.desktop.*`, `mcp__computer_use__*`, or shell-spawned computer use.
4. Check that the exact note has the actual `gemini-handoff` tag, is eligible and unclaimed, and has no prior dispatch or unresolved Send. Set and read back `owner_agent_id` as `<OWNER_AGENT_ID>`; verify the owner is active, not retired, and is the wake recipient. Reserve one launcher; no parallel dispatcher or manual Send. Record explicit Principal approval for one live Send and an owner-granted, time-limited Desktop Control window on an unlocked Mac. Confirm the designated disposable Gemini window and parameters. This runbook is not approval.

## Six-step visual launch

1. **Focus.** Focus only the designated disposable Gemini window and touch only Gemini.app. Stop and release on a wrong app/window, any unsent text, login/auth wall, permission or OS modal, takeover, or expired grant. Never clear a draft, dismiss a blocking modal, or change OS settings.
2. **Choose the Task.** For a new/blind launch, a prior chat in the designated window with an empty composer and no modal is not a wrong window. Click **New Chat** and choose **Task** if needed, without requesting permission to navigate. Verify no prior turns and an empty **Assign a task** composer before staging; an empty reply box alone is not a blank Task. For an explicitly directed continuation, use the Round-2 flow below instead.
3. **Folder readback.** Open **Folders** and inspect the complete menu or its accessibility tree, scrolling as needed. **All files** may be absent in the inspected menu; if present, it must be visibly off. A partial view does not prove absence. Look for a checked, pre-approved row whose full path equals or contains the worktree; a basename, truncated path, highlight, or matching string prefix is not proof. If coverage is missing on a new launch, check the listed worktree, or if absent, the narrowest already-pre-approved containing parent. Do not ask for folder confirmation in either thread, open the OS folder picker, or uncheck other pre-approved rows. After any selection, re-read the covering row's full path and checkmark and repeat the **All files** check. If either gate fails or coverage needs a new grant, hold and release. Keep Gemini-only screenshot evidence in the `cua_repl` session (no external asset transfer), then close the menu.
4. **Stage the trigger.** Substitute the parameters in this one-line ASCII template and paste it into the verified Task's composer (or type it and verify exact input). Never paste the task body, substitute the attached parent for the worktree, or transliterate a path. macOS input sources are per document: verify the focused composer, not another window or a global input setting.

   ```text
   Use intent-bridge to claim and follow handoff <HANDOFF_NOTE_ID> in <WORKTREE_PATH>. No repo writes.
   ```

5. **Visual readback and one Send.** In that same Task, re-read the full visible trigger, including note ID, path and write policy, and confirm folder coverage and the **All files** gate against step 3. If any evidence is missing or mismatched, or Send is disabled, stop and release. Otherwise click enabled **Send** exactly once. Never use Enter as a fallback.
6. **Observe and release.** Take one immediate Gemini-only screenshot. Record `observed` if the exact submitted turn is visible in that Task; otherwise record `uncertain` (including a lost click reply or missing screenshot). Stop all GUI actions and release Desktop Control immediately in either case. Do not wait for a reply or resend. Report the last verified step and any staged draft or selection to the owner.

## Explicit Round-2 continuation

Only the Principal can direct reuse of the same session. Keep the same active owner and wake recipient; prepare a fresh eligible tagged note ID and obtain fresh approval for one Send and a valid time-limited owner grant. Verify the same Round-1 Task and empty composer, then verify existing coverage and the **All files** gate as in step 3. The number of other checked rows is not a gate. Skip **New Chat** and do not ask for repeat folder consent. If the Task or either folder gate cannot be verified, hold and release. Stage, read back, click once, observe, and release as above. Gemini claims and settles the new note; never reopen the Round-1 lease.

## Bridge reconciliation and verification

1. **Claim:** Gemini uses `claim_handoff` with `<HANDOFF_NOTE_ID>` on the chosen v2 route. Stop if `claimed:false`. Before work, verify the returned folder and owner match the parameters; write no repository files and return results only in the exact handoff note. If a fixable prerequisite requires a pause, use `pause_handoff` and `resume_handoff` in the same chat; use only the new token after resume. Pausing does not write an Intent task status.
2. **Settle:** Gemini calls `settle_handoff` with the winning token, final Markdown, the truthful status (`complete` or `blocked`), and a `message` requesting owner review. This uses the same deduplicated append as `post_report` before finishing and queuing the wake. Do not post a second report or blindly replay. If reconciliation establishes that the current settlement must be retried, use the bridge recovery procedure and the unchanged payload.
3. **Verify independently:** The active owner (the named Lead for a Spec seat) verifies the claim on the exact note from its matching claim receipt or an observed claim transition to `in_progress`, confirms `complete` (record `blocked` as such), and verifies the canonical report against its full SHA-256 marker in the full Intent note. `read_handoff` redacts report markers and is not sufficient. Before accepting or relaying the draft, the owner must actually receive and consume the wake entry matching that handoff and settlement receipt. A queue entry, queued receipt, or completed task status is never proof the wake was received, even while the owner is busy. For blind work, hold peer-bearing wakes and block peer reads until the protocol's reveal gate; if buffering is unproven, freeze the local Lead draft before dispatch where required. The adapter must not publish the Spec. Record launch (`observed`/`uncertain`/`not sent`) and bridge results (claim, report, status, wake) separately; do not infer unobserved milestones.

## Abort and troubleshooting

| Observation | Action |
| --- | --- |
| Legacy desktop field inactive or Intent server list omits the bridge | Neither probes the actual launcher tool or the route in Gemini. Use the owner and launcher preflight above; do not try to enable a legacy surface. |
| Legacy `mcp__computer_use__*` reports `bootstrapTimedOut` | Do not retry that route. The timeout is not evidence of LCU health or confirmed permission denial on another tool. |
| `errAEEventNotPermitted` or confirmed host TCC denial | Stop after one probe; no reset/retry. Native CLI checks can verify non-GUI state only: mark host GUI unexercised. If live GUI is required, call `ws.agent.reportBlocker` with `[HOST_CU_TCC_BLOCKED]`. |
| Menu cannot be inspected, a present **All files** control is on or indeterminate, or no verifiable coverage from existing grants | Stop before Send and release. Do not toggle **All files** as a workaround or open the OS picker to add access. |
| Ambiguity, takeover, or expired grant before Send | Stop, release control, and report the last verified step and any staged draft or selection. Do not clear it as cleanup. |
| Send may have happened | Release control. The owner checks the same handoff's claim and settlement state without claiming it, e.g. with `read_handoff` and `list_handoffs` on the existing route. No claim yet is **not** proof of no Send. Never blindly resend, switch routes, or repost; follow the [bridge recovery procedure](../../../mcps/intent-bridge/README.md#operator-recovery-and-rollback) for unresolved effects. |
