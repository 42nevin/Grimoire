---
name: pm-self-rotation
description: "Hand off an active PM session at Yellow, Drain Lock or Red without duplicating dispatch or VERIFIED GO."
---

# PM self-rotation

Coordinate through authorized workspace notes and direct workspace API calls only. No file/shell/GUI, tool aliases, dynamic dispatch, or guard bypass. The guard cue is authoritative where available; do not infer capacity from turn count alone.

## Cues

| Cue | Action |
| --- | --- |
| Yellow | No new long waves. Drain to zero running, then Option A. |
| Drain Lock | No new dispatch, wake-or-create or task sends. Option A requires a fresh current-turn zero-running snapshot. If it is missing, stale or conflicts with another running count, wait for a fresh wake, not polling. |
| Red | Retirement coordination only. Option B; send/watch only a verified successor, never another child. |

For the Pi guard, any threshold in a row triggers that tier: Yellow 100 metered messages / 35% context / 1.8 MB; Drain Lock 150 / 52% / 2.7 MB; Red 210 / 75% / 4 MB. Bytes are serialized branch bytes since compaction; the message meter counts daemon items and assistant turn stops, not tool calls or raw human message count. Two consecutive valid retirement refusals without child progress trigger at least Drain Lock, three Red. Fewer blockers or a prior blocker gone is progress; unknown/malformed results and replayed receipts are not new refusals. Drain snapshot ages outside the guard's 60-second window (or >1 second in the future) do not grant a permit; use the larger running count if compatibility fields differ.

## Handoff

1. Seal the Spec/task notes with latest verified clean commits/worktrees, current wave/leases, open QA thread/reds, active and retained child IDs, unrun gates and next actions. Do not restart finished work.
2. **Option A, at zero running**: keep only idle wave QA/spec seats for continuity; stop other idle children. If a child becomes busy during retirement, take Option B. **Option B**: record checkpoints first, stop all old children (running and idle, including QA/spec), confirm none remain. Preserve the open QA record and unfinished work for the successor.
3. Create one **top-level sibling PM** (explicit `specialist: "product-manager", topLevel: true`, no task note ID) with **STARTUP BARRIER**: read the handoff but do not dispatch, write task state, or take ownership before `VERIFIED GO`. Verify identity, workspace, provider/model/effort and barrier from actual create/list evidence against the configured binding. A lost result is not failed creation: recover via `ws.agent.list()` using the unique other live top-level PM in the same workspace, cross-checking IDs/session and specialist. Ambiguous, truncated, conflicting or mismatched evidence → hold and resolve; never guess, duplicate or start a misbound seat.
4. After verification, sequence in one call where supported: send **VERIFIED GO** with retained IDs and their watch/notify instructions; confirm delivered, watch successor if needed, then retire. Keep the send and retire outcomes distinct. If delivery is uncertain, reconcile using the successor's conversation/status before any send; a delivered GO is irrevocable and **must never be replayed**, even when retire fails. A refused retire is not success: take the required drain/stop action, wait for blocker progress and retry retirement only. Once GO is delivered the predecessor coordinates retirement only; no split dispatch.
