# Gemini Task operator procedure

Companion to [gemini-visual-launch](../SKILL.md). Owner coordinates; one operator drives LCU; only Gemini claims; never ask Principal to paste manually.

## 1. Mode & Pre-Spend Owner Prep

| Mode | Pre-typing requirement | Done means |
| --- | --- | --- |
| Verified handoff (default) | Approved brief, active owner, unspent `gemini-handoff` note, installed bridge pass + all 4 v2 tools in target Task | Owner verifies claim, settlement, full report + SHA-256, and consumed wake |
| Two-stage Magpie handoff | Same preparation and server pass, but Principal explicitly allows deferring Task discovery on one registered on-demand Hub | Same owner verification; neither submission nor discovery is delivery |
| Literal submission | Principal requested that exact line as entire deliverable, host allows, `0` active dispatch | Observed Send only (`0` connector probes or execution claims) |

Choose the mode before dispatch; never switch automatically. All require valid Principal authority (`one-send` default, or explicit `standing` pre-auth), 1 operator, exact window/folders, draft protection, and 1 atomic spend per dispatch key (literal lines referencing a handoff share its key; standalone literal lines use a stable owner message ID, never minted to retry).

**Handoff note & `plan-reads`**: verify active same-workspace `owner_agent_id`, unclaimed `gemini-handoff` tag, exact `workspace_folder`, factual title/AC, and minimal exact `approved_read_notes` (blind seats: Lead owns note, common inputs only, buffer peer wakes or freeze Lead draft first):
```text
---
owner_agent_id: <OWNER_AGENT_ID>
approved_read_notes: facts,brief
workspace_folder: <WORKTREE_PATH>
---
No repo writes.
```
Run [plan-reads](../../../mcps/intent-bridge/README.md#plan-approved-reads-before-send) on frozen notes with connector limits (`resultChars` ≤ 240,000/batch including MCP escaping; pass `maxResultChars`, e.g. `220000`, for Magpie headroom). Confirm every approved ID appears once in order, write `noteIds` groups (never bodies) into the note, replan on edits, and hold/split oversized notes before Send.

## 2. Authority, Host Leases & First-Denial Stop

- **`one-send` vs `standing`**: absent explicit `standing` pre-auth, ask `<= 1` question bundling missing window/scope; one timestamp-anchored `one-send` grant covers New Chat → Task, window/folder checks, and 1 Send (“send it” or deadlines never extend expiry). Explicit `standing` pre-auth skips per-Send prompts across R1/R2 while keeping per-handoff atomic spend, fresh note, folder/draft checks, and host leases.
- **Host leases & LCU**: inspect live lease pre-action (issuer, ID, scope ∩ Principal grant) and release on every exit; say “release acknowledged” only with host ack. Without a host lease API, bounded Principal grants suffice only where host policy permits.
- **Stop on 1st denial**: halt immediately on TCC denial (`errAEEventNotPermitted` → report unexercised GUI + `[HOST_CU_TCC_BLOCKED]`), takeover, wrong window, or any OS/auth/permission modal (never dismiss/reset/retry; zero legacy CU or shell UI).

## 3. Installed Preflight & Task Visibility

Resolve `ms show --meta -O json gemini-visual-launch` → `skill.origin_path` (follow symlinks) and run `python3 tools/gemini_launch.py resolve` (or explicit `--skill`/`--lcu`), then `<lcu> doctor` + verify live `mcp__cua_repl.js` and launcher binding/effort. For either handoff, run `python3 tools/deploy_local.py check --intent-bridge-only` from that installed root (never repair/deploy from launch; route failures to maintainer).

- **Verified:** bind all 4 v2 tools on **one** active Task connector per [Task inventory check](../../../mcps/intent-bridge/README.md#task-tool-visibility): direct handles, this Task's Magpie `find_tools` + `call_tool`, or `list_mcp` + `execute_mcp`. Hold once if discovery requires a message.
- **Two-stage:** use the [registration evidence](../../../mcps/intent-bridge/README.md#two-stage-magpie-handoff) only if the grant covers deferred discovery. Pin the enabled Gemini Hub, its matching `find_tools`/`call_tool` pair and downstream bridge, not a generic Hub catalog. A blank Task may hide inventory; omit `client` in that case only. A visible pair awaiting discovery must match the registration. Never suppress contrary evidence, open Settings or send a probe. If the worker cannot discover the tools, the single Send is still spent.

## 4. Operator Sequence

1. **Composer**: empty prior chat + no modal → **New Chat → Task**; verify blank “Assign a task”. R2 Task reuse requires explicit direction, same owner, empty composer, fresh note, and valid grant. Log Chat vs Task model/effort separately (“current settings” allows unknown Task effort, never inferred from Chat).
2. **Folders**: inspect full menu/AX tree; require `All files` off/absent (else hold). Match full path segments (never basename/prefix); keep approved checked coverage or check listed approved exact path / narrowest approved ancestor (never toggle `All files`, open OS picker, or touch other rows). Reopen to confirm checks + `All files`, then close.
3. **Draft guard**: check [attempt ledger](../../../mcps/intent-bridge/README.md#one-send-ledger). Never edit/clear pre-existing drafts (sole exception: same operator/attempt/window/Task replacing an unchanged launcher-created lone `@` under explicit Principal authority).
4. **Stage**: run `python3 tools/gemini_launch.py trigger` with the selected mode's evidence, session, `note` and `worktree`. Pass only its `line` (or the exact approved literal) to `stage` with the full binding and observations; type only on a successful reservation.
5. **Spend & click**: re-verify full line, window, folders, grant, enabled Send, and binding → spend atomically → winner clicks **Send** once (never Enter) → 1 immediate Gemini-only LCU screenshot if authorized → log observed vs uncertain (thinking alone != observed turn), stop, and release without waiting (leave staged text intact on abort).

## 5. Reconcile & Worker Settlement

Log attempt ID, origin time, stage, stop, and release separately; drop stale/duplicate/idle events. Freeze key after spend or takeover (`0` auto-resend, route switch, fresh-chat retry, or manual paste). **Frozen-blocked recovery**: deterministic `status: "blocked"` leaves that note permanently `blocked`; fix preflight (e.g. smaller `maxResultChars`), record superseded ID, and get explicit Principal approval before launching a fresh replacement note (even under `standing`).

**Two-stage worker first action:** before any file or handoff access, call the pinned `find_tools` once for Intent Bridge. Require all four exact v2 names in this Task's single complete result. On missing handles, mixed names, refusal, timeout or omission, report the blocker in the Task and stop without reading, claiming, settling or trying another route. Never ask the operator to wait in the GUI or send again.

**Both handoffs:** stay on the trigger's connector (Magpie: `call_tool` preserving the exact returned `name` + `arguments`; native: `list_mcp` → `execute_mcp`; direct: tool names; never `run_code`/shell/CLI/file search). Read handoff, verify owner/folder, claim once (`includeApprovedReadNotes` off for planned reads), call `read_notes` **sequentially** per `noteIds` group (`truncated:false` + exact ordered IDs; block on omission warnings; pause/resume rotates token; zero re-claims), and settle once (`0` repo writes).

**Owner**: never claim; verify [owner evidence](../../../mcps/intent-bridge/README.md#owner-evidence) on the full Intent note (submitted, claimed, settled, full report + SHA-256, consumed wake; queued ≠ consumed), honor blind barriers, and route stuck writes via [operator recovery](../../../mcps/intent-bridge/README.md#operator-recovery-and-rollback).
