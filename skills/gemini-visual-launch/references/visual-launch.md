# Visual Gemini Task Walkthrough & Reconciliation

Companion detail for [gemini-visual-launch](../SKILL.md).

## 1. Parameters & Preflight Checks

- `<HANDOFF_NOTE_ID>`: exact eligible unclaimed `gemini-handoff` note (fenced if any unresolved Send exists on it).
- `<OWNER_AGENT_ID>`: active same-workspace owner & wake recipient (`owner_agent_id`; named Lead for Spec seats).
- `<WORKTREE_PATH>`: exact absolute task worktree path (never substitute an attached parent path in the trigger).
- **Host checks**: (1) verified worker & launcher bindings + live `mcp__cua_repl.js`/`js` tool (`js_reset` resets session state only; macOS TCC grants Accessibility to *ChatGPT Computer Use* and Screen Recording to *ChatGPT*); an unrelated `lcu doctor` ChatGPT install/pairing warning blocks only if it impairs LCU runtime, Accessibility, screen recording, the launcher tool, or the Gemini window. (2) installed `lcu` binary `doctor`. (3) symlink-resolved Grimoire root `python3 tools/deploy_local.py check --intent-bridge-only` (stdlib-only, read-only: sealed build, `0600` policy, executable, live stdio v2 tool discovery, no tool calls; never the task checkout, never `deploy` to repair). (4) active Gemini **v2** connector (Hub or stdio—ignore `ws.mcp.listServers()`, `desktopControl`, and v1 original-tools connectors). (5) active time-limited Desktop Control grant + fresh Principal one-Send approval.

### Handoff note shape

Factual title, deliverable and acceptance criteria, not launcher instructions; flat header closed before the body:

```text
---
owner_agent_id: <OWNER_AGENT_ID>
approved_read_notes: facts,brief
workspace_folder: <WORKTREE_PATH>
---
No repo writes.
```

Grant only the exact case-sensitive note IDs needed; in a blind round, grant no peer material.

## 2. Six-Step Visual Sequence (Designated Disposable Gemini Window Only)

1. **Focus**: stop & release immediately on wrong window, any unsent composer draft (never clear/overwrite/navigate away), auth wall, OS/permission modal (never dismiss), takeover, or grant expiry.
2. **Task**: clean prior chat (empty composer, zero modals) → click **New Chat → Task** directly and confirm blank `Assign a task` composer (empty reply box in an existing thread != blank Task). On Principal-directed **Round-2 reuse**: verify same Round-1 Task + empty composer, keep fresh tagged note + fresh one-Send approval (never reopen Round-1 lease or ask repeat folder consent; changed count of other checked rows does not block reuse).
3. **Folders gate**: scroll/inspect the **entire** Folders menu or AX tree:
   - **All files**: ok if absent from fully inspected menu or visibly **off**; hold & release if on, indeterminate, or menu uninspectable (never toggle **All files**).
   - **Coverage**: require a checked pre-approved row whose **full path** equals `<WORKTREE_PATH>` or an actual path-segment ancestor (basename/truncated label or sibling prefix like `/work/jobs/sample-copy` for `/work/jobs/sample/review` fails). Leave other checked rows in place. If uncovered on new launch, check exact `<WORKTREE_PATH>` if listed, else narrowest pre-approved ancestor—never open the OS folder picker or prompt for folder consent—then re-read full path + checkmark + **All files** off. Hold & release if uncovered. Keep screenshot inside `cua_repl` only; close menu.
4. **Stage trigger** (verify focused-document ASCII input source; paste exact 1-line string):
   `Use intent-bridge tools directly via MCP to claim and follow handoff <HANDOFF_NOTE_ID> in <WORKTREE_PATH>. No repo writes.`
5. **Readback & 1 click**: re-verify full trigger text, folder coverage, **All files** off, and enabled **Send** → click **Send** once (never `Enter`).
6. **Observe & release**: take 1 immediate Gemini-only screenshot (`observed` if submitted turn visible, else `uncertain`), stop all GUI actions, and release Desktop Control immediately (report last verified step + staged state on pre-Send abort).

## 3. Bridge Settlement & Abort Matrix

- **Worker**: calls bridge MCP tools directly, never through Run Code / `run_code`; stop if direct tools are unavailable, request consent, or deny a call—no retry or transport switch. `read_handoff` first (exact note, owner, folder), then `claim_handoff(<HANDOFF_NOTE_ID>)` on the v2 route (stop if `claimed:false` or folder/owner mismatch). For a minimal receipt use `includeBody:false` with bundling off, then call `read_notes` once with the handoff ID and winning token; never fan out same-lease `read_note` calls with `Promise.all`. Alternatively opt in `includeApprovedReadNotes:true` for one claim-plus-read call; a `bundleError` still means the claim succeeded—do not claim again. `pause_handoff`/`resume_handoff` in the same chat rotate the token without touching Intent task status → `settle_handoff` once with the winning token, Markdown, `complete|blocked`, and review message (same deduplicated append as `post_report`; no second report or blind replay). Write no repo files; return results in the exact note.
- **Owner**: never claims the note (`read_handoff`/`list_handoffs` reconcile uncertain Sends; no claim != no Send; never resend/switch routes). Before accepting/relaying, verify on **each** exact note: owner match, claim transition/receipt, `complete` status, canonical report + **full SHA-256 marker in the full Intent note** (`read_handoff` redacts markers), and **consumed matching wake** (queued wake != received), enforcing blind Commit-Before-Read barriers: buffer peer-bearing wakes and block peer reads until reveal; freeze the local Lead draft before dispatch if buffering is unproven. The adapter never publishes the Spec. Record launch (`observed`/`uncertain`/`not sent`) and bridge results (claim, report, status, wake) separately; never infer unobserved milestones.
- **Abort signals**: legacy desktop field inactive or `ws.mcp.listServers()` omitting the bridge proves nothing either way—judge actual launcher tool and Gemini route. Legacy `mcp__computer_use__*` `bootstrapTimedOut` is not LCU health or a TCC denial; never retry that route. On `errAEEventNotPermitted` or confirmed host TCC denial stop after 1 probe (no reset/retry), mark host GUI `unexercised`, and report `[HOST_CU_TCC_BLOCKED]` via `ws.agent.reportBlocker` if live GUI is required. On ambiguity, takeover, or expired approval stop, release, and report the last verified step plus any staged draft or selection without clearing it.
- **Unresolved effects**: if a Send may have happened, release control and check that handoff's claim/settlement state without claiming it (`read_handoff`, `list_handoffs`); follow the [bridge recovery procedure](../../../mcps/intent-bridge/README.md#operator-recovery-and-rollback) rather than resending, switching routes, or reposting.
