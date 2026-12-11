# Visual Gemini Task Walkthrough & Reconciliation

Companion detail for [gemini-visual-launch](../SKILL.md).

## 1. Parameters & Preflight Checks

- `<HANDOFF_NOTE_ID>`: exact eligible unclaimed `gemini-handoff` note (fenced if any unresolved Send exists on it).
- `<OWNER_AGENT_ID>`: active same-workspace owner & wake recipient (`owner_agent_id`; named Lead for Spec seats).
- `<WORKTREE_PATH>`: exact absolute task worktree path (never substitute an attached parent path in the trigger).
- **Host checks**: (1) verified worker & launcher bindings + live `mcp__cua_repl.js`/`js` tool (`js_reset` resets session state only; macOS TCC grants Accessibility to *ChatGPT Computer Use* and Screen Recording to *ChatGPT*); (2) installed `lcu` binary `doctor`; (3) symlink-resolved Grimoire root `python3 tools/deploy_local.py check --intent-bridge` (read-only; never task checkout); (4) active Gemini **v2** connector (Hub or stdio—ignore `ws.mcp.listServers()`, `desktopControl`, and v1 original-tools connectors); (5) active time-limited Desktop Control grant + fresh Principal one-Send approval.

## 2. Six-Step Visual Sequence (Designated Disposable Gemini Window Only)

1. **Focus**: stop & release immediately on wrong window, any unsent composer draft (never clear/overwrite/navigate away), auth wall, OS/permission modal (never dismiss), takeover, or grant expiry.
2. **Task**: clean prior chat (empty composer, zero modals) → click **New Chat → Task** directly and confirm blank `Assign a task` composer (empty reply box in an existing thread != blank Task). On Principal-directed **Round-2 reuse**: verify same Round-1 Task + empty composer, keep fresh tagged note + fresh one-Send approval (never reopen Round-1 lease or ask repeat folder consent; changed count of other checked rows does not block reuse).
3. **Folders gate**: scroll/inspect the **entire** Folders menu or AX tree:
   - **All files**: ok if absent from fully inspected menu or visibly **off**; hold & release if on, indeterminate, or menu uninspectable (never toggle **All files**).
   - **Coverage**: require a checked pre-approved row whose **full path** equals `<WORKTREE_PATH>` or an actual path-segment ancestor (basename/truncated label or sibling prefix like `/work/jobs/sample-copy` for `/work/jobs/sample/review` fails). Leave other checked rows in place. If uncovered on new launch, check exact `<WORKTREE_PATH>` if listed, else narrowest pre-approved ancestor—never open the OS folder picker or prompt for folder consent—then re-read full path + checkmark + **All files** off. Hold & release if uncovered. Keep screenshot inside `cua_repl` only; close menu.
4. **Stage trigger** (verify focused-document ASCII input source; paste exact 1-line string):
   `Use intent-bridge to claim and follow handoff <HANDOFF_NOTE_ID> in <WORKTREE_PATH>. No repo writes.`
5. **Readback & 1 click**: re-verify full trigger text, folder coverage, **All files** off, and enabled **Send** → click **Send** once (never `Enter`).
6. **Observe & release**: take 1 immediate Gemini-only screenshot (`observed` if submitted turn visible, else `uncertain`), stop all GUI actions, and release Desktop Control immediately (report last verified step + staged state on pre-Send abort).

## 3. Bridge Settlement & Abort Matrix

- **Worker**: `claim_handoff(<HANDOFF_NOTE_ID>)` on v2 route (stop if `claimed:false` or folder/owner mismatch; `pause_handoff`/`resume_handoff` rotates token without touching Intent task status) → `settle_handoff` once with winning token, Markdown, `complete|blocked`, and review message.
- **Owner**: never claims the note (`read_handoff`/`list_handoffs` reconcile uncertain Sends; no claim != no Send; never resend/switch routes). Before accepting/relaying, verify on **each** exact note: owner match, claim transition/receipt, `complete` status, canonical report + **full SHA-256 marker in the full Intent note** (`read_handoff` redacts markers), and **consumed matching wake** (queued wake != received), enforcing blind Commit-Before-Read barriers.
- **TCC denial (`errAEEventNotPermitted`)**: stop after 1 probe (ignore `mcp__computer_use__*` `bootstrapTimedOut`—never use legacy CU); mark host GUI `unexercised` and report `[HOST_CU_TCC_BLOCKED]` via `ws.agent.reportBlocker` if required.
