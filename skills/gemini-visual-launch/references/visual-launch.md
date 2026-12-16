# Gemini Task operator procedure

Companion to [gemini-visual-launch](../SKILL.md). The owner coordinates; one operator uses LCU; only Gemini claims. Never ask the Principal to paste a second copy.

## Decide before spending desktop time

| Requested result | Before typing | Done means |
| --- | --- | --- |
| Verified handoff (default for work) | Approved brief, active owner, eligible unspent note, installed server pass **and** named tools in the target Task | Owner verifies claim, complete settlement, full report and received wake |
| Literal submission | Principal explicitly requested this exact line as the entire deliverable, host allows it, no outstanding dispatch | Observed submission only. No connector exploration or claims about execution |

Both require valid Principal authority (bounded `one-send` grant by default, or explicit `standing` pre-authorization only when granted), one operator, exact window and folders, protected draft and single atomic spend per handoff key. Never downgrade for convenience. A literal line referencing a handoff shares its existing dispatch key. For standalone text use a stable owner-assigned message ID instead of a note; never manufacture a new ID to retry.

**Owner first.** Resolve the selected deliverable; do not substitute earlier work. Create/read back the actual `gemini-handoff` tag, pending unclaimed task, active same-workspace wake recipient, exact worktree and approved evidence before dispatch. Example flat header (not a code fence in the actual note):

```text
---
owner_agent_id: <OWNER_AGENT_ID>
approved_read_notes: facts,brief
workspace_folder: <WORKTREE_PATH>
---
No repo writes.
```

Add a factual title, deliverable and acceptance criteria. Grant only required exact IDs. For blind seats the named Lead owns the handoff; common inputs only, no peer reads until reveal. Buffer peer-bearing wakes or freeze the Lead draft before dispatch if buffering is unproven.

For approved reads, the owner runs [plan-reads](../../../mcps/intent-bridge/README.md#plan-approved-reads-before-send) before Send with complete frozen notes and the running connector's limits. Require `resultChars` ≤ 240,000 per batch (pass optional `maxResultChars`, e.g. `220000`, when leaving extra headroom for Magpie Hub wrapping). This includes MCP wrapping; `outputChars` alone misses the second escaping pass. Check all approved IDs occur once in order. Put the resulting `noteIds` groups in the note, never the bodies in the launch ledger. Replan on changes. Hold on failure; split a note that cannot fit alone before approving new IDs. The installed server check alone cannot size these inputs.

**Bounded `one-send` grant (default) vs explicit standing pre-authorization.** By default (absent explicit standing pre-authorization), ask **one question at most per missing decision**: reuse a designated window or ask once for the named existing window and uncovered scope together. A single Principal `one-send` approval can cover operator, Gemini.app window, task/message, New Chat → Task, brief window control, approved folder verification, one Send and explicit start/end. A declared duration anchored to the approval timestamp is enough. No confirmation per step. “Send it” and PM deadlines do not extend a `one-send` grant. Only where Principal has explicitly granted **standing pre-authorization** (global rules/memory or workspace allowlist) for the designated Gemini review window, launch Round 1 and Round 2 with `scope: "standing"` without pausing for per-Send approval—still enforcing per-handoff single atomic spend, fresh note, folder coverage, draft safety, and host lease if required.

- **Host with a lease**: use only that host's documented request, inspect live state before each action, and release the matching lease on every exit. Require issuer, ID, scope and effective interval intersected with Principal consent. Refusal, missing required API, ambiguity or expiry stops action. No universal Intent grant/release RPC is assumed.
- **LCU-only**: a bounded Principal grant is sufficient only where host policy explicitly accepts it; otherwise hold before asking for any toggle. Verify real LCU availability and target access. A successful read proves only that read. An inactive legacy flag neither denies nor grants access. Record last action and time stopped. Say “release acknowledged” only with matching host acknowledgement.
- **First denial**: stop immediately on privacy denial (`errAEEventNotPermitted` included), no retry/reset/regrant. Report unexercised GUI and `[HOST_CU_TCC_BLOCKED]` via the host blocker flow if required. Stop on takeover, wrong window, auth, OS or permission modal; never dismiss it. No legacy desktop tools or shell UI wrappers.

## Installed checks and client visibility

Use `ms show --meta -O json gemini-visual-launch` → `skill.origin_path` (not the archive). Resolve symlinks; from that checkout run `python3 tools/gemini_launch.py resolve`. Alternatively pass trusted absolute `--skill .../SKILL.md` and `--lcu .../lcu`. The helper prefers the installed current release over PATH. No shell enumeration. Run the returned executable with `doctor`; record its exit separately. Ignore unrelated pairing/install warnings unless target capability is impaired. Verify live `mcp__cua_repl.js` and actual launcher binding/effort.

Verified only: from returned root run `python3 tools/deploy_local.py check --intent-bridge-only`. Preserve exit and failing stage: policy, executable, sealed inputs/outputs/dependencies, stdio discovery. No deploy/repair from a launch. Route actionable failures to the maintainer with the safe diagnostic, not a user relay. A discovery syntax error isn't a second failed Send.

Use the [Task inventory check](../../../mcps/intent-bridge/README.md#task-tool-visibility). Bind all four worker names on one active v2 connector. Direct calls need no discovery. For Magpie on demand, require this Task's `find_tools` result and matching `call_tool`. Gemini's `list_mcp` and `execute_mcp` are an alternative, not prerequisites. Pin the full Local MCP connector ID when shown. Never combine listings or substitute a server catalog, another Task, successful unrelated call or connector UI. If discovery requires sending a message, hold verified launch once. Do not type a probe, navigate Settings, inspect attachments or ask for re-registration without evidence.

## Operator sequence

1. Read the designated window and initial composer. An empty prior chat with no modal permits **New Chat → Task**. Verify blank “Assign a task”, not a reply box. Round 2 needs fresh note and grant; reuse only the verified settled Round-1 Task on explicit direction, same owner and empty composer. Log Chat and Task model/effort separately. Explicit “current settings” permits unknown Task effort; never infer Chat effort or override pinned model/effort. Rebind client evidence to the actual Task.
2. Read the complete Folders menu or AX tree. All files must be off or absent after full inspection. Hold on partial, on or indeterminate. Match full paths by segments, not basename or prefix. For each required target keep approved checked coverage, else select listed pre-approved exact path or narrowest approved ancestor. Listing alone isn't approval. Never toggle All files, grant OS access or disturb other rows. Reopen and verify paths, checks and All files; close menu.
3. Use the [attempt ledger](../../../mcps/intent-bridge/README.md#one-send-ledger) before typing. Protect **any** pre-existing draft: no edit, clearing or navigating away. Exception only for a previously recorded launcher-created lone `@` after an initially empty composer: same uninterrupted operator, attempt, window and Task, byte-identical fragment, no intervening input, explicit Principal authority to replace only it. Otherwise stop. Never create a diagnostic fragment.
4. Verify the focused document and input source. For verified launches run `python3 tools/gemini_launch.py trigger` with the trusted Task snapshot, `note` and `worktree`. Stage only its `line` value, not JSON, a newline or an attached parent. Literal mode uses the exact approved text instead.
   Do not substitute a generic “use MCP” prompt. The verified line pins the server and exact tool names; `stage` and `spend` check it again.
5. Re-read the complete line, window, folder coverage, grant, enabled Send and live binding. Spend atomically. Only the winner with unchanged evidence clicks **Send** once, never Enter. If still authorized take one immediate Gemini-only screenshot in LCU. Submitted turn visible = observed; thinking alone never proves work. Lost reply, crash or ambiguous readback = uncertain. Stop immediately, release, no GUI waiting. Preserve staged text on abort.

## Reconcile without replay

Record attempt ID, event origin time, last stage, stop and release separately. Discard earlier attempts, older events and readiness/idle completions as delivery signals. Collapse duplicate updates. Resume unused preflight only after changed evidence under still-valid authority. After spend or takeover freeze the key, even if no claim appears. No automatic resend, route switch, fresh-chat retry or manual paste. **Frozen-blocked recovery**: if a spent handoff deterministically settles `status: "blocked"` (distinct from `uncertain` Send, which always reconciles read-only), leave that note permanently `blocked` (never edit/reopen/reuse), fix the preflight root cause (e.g. replan with tighter `maxResultChars`), record the superseded blocked predecessor ID, and obtain explicit Principal approval before launching a fresh tagged replacement note (even under `standing` pre-authorization). Keep separate submission and settlement timestamps.

**Gemini worker:** Follow only the trigger's route. Before file access, reuse a current complete listing or run the specified discovery once. For Magpie on demand, use `find_tools` scoped to Intent Bridge. Dispatch each exact returned name through the same connector's `call_tool`, passing the bridge inputs as `arguments`. Preserve the hyphen in `intent-bridge__` when returned. Do not require direct bridge handles or Gemini's native pair on this route. For native discovery use `list_mcp` then `execute_mcp`; for direct tools invoke the names themselves. Never target `run_code`. A timeout, incomplete listing or denial stops the attempt. No file search for tools, shell, CLI, route switch or retry.

Read exact handoff, verify owner/folder, claim once, stop on mismatch, denial, consent or `claimed:false`. For planned reads leave `includeApprovedReadNotes` off. Call `read_notes` sequentially for each ordered `noteIds` group under the same active claim. Never parallelize. Require complete JSON, exact ordered IDs and `truncated:false` on every row. Block on client omission warnings even if all visible rows look complete; never re-claim. A bundle error still spends the claim. Same-chat pause/resume rotates the token. Settle once with winning token, report, truthful status and review message; no repository writes.

Owner never claims. Lost receipts require read-only reconciliation, not a new claim. Separate submitted, claimed, settled, report verified and matching wake received. Check the [owner evidence](../../../mcps/intent-bridge/README.md#owner-evidence) against the full Intent note, not redacted `read_handoff`. Queued ≠ consumed. Respect blind barriers before relay. Escalate unresolved writes via [operator recovery](../../../mcps/intent-bridge/README.md#operator-recovery-and-rollback), never by replay.
