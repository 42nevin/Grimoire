---
name: pm-self-rotation
description: "Hand off or resume an active PM session at Yellow, Drain Lock, Red, or explicit pause without duplicating dispatch, redoing verified waves, or replaying VERIFIED GO."
---

# PM Self-Rotation

Notes + direct `ws.agent.*` API only—zero file/shell/GUI tools, aliases, dynamic dispatch, or guard bypass. Pi guard cues govern over raw turn counts.

## Capacity & Pause Cues

| Tier | Pi Guard Threshold (any column trips; branch bytes since compaction; daemon items + turn stops) | Action |
| --- | --- | --- |
| **Yellow** | `100` msgs / `35%` ctx / `1.8 MB` | Block new long waves; drain to `0` running → **Option A**. |
| **Drain Lock** | `150` msgs / `52%` ctx / `2.7 MB` (or 2 valid retirement refusals without child blocker progress) | Zero new dispatch/wakes/task sends. Option A needs a fresh current-turn `0`-running snapshot (`<= 60 s` old, `<= 1 s` future skew; take larger count on field mismatch); wait for wake, never poll. |
| **Red** | `210` msgs / `75%` ctx / `4 MB` (or 3 refusals) | Retirement only → **Option B**; message/watch only verified successor. |

- **Pause vs continuation**: rotate/pause **only** on guard cues or an explicit stop instruction—never pause on `"keep going"`, `"going to bed, keep going"`, or `"don't stop"`. Take zero unauthorized Tier-2 actions (no unapproved push/PR) to pause/rotate.

## Handoff & Cold-Start Pickup

1. **Seal cold-start checkpoint**: record durable state vs in-flight work in Spec/task notes—exact branch/`HEAD` SHAs and worktrees (owning lanes stop at an atomic boundary or task-only `wip:` commit noting broken state in 1 line), active wave/leases, green receipts vs unrun gates, open QA thread/reds, retained child IDs, decision-trail pointers, and the **single first resume action**.
2. **Option A (`0` running)**: retain only idle wave `qa-reviewer`/spec seats; stop other idle children (escalate to Option B if any child goes busy). **Option B**: seal checkpoints, stop **all** running/idle children (including QA/spec), confirm `0` remain.
3. **Spawn successor**: create one sibling PM (`specialist: "product-manager", topLevel: true`, **no** task note ID) with **`STARTUP BARRIER`** (read handoff only; zero dispatch/writes before `VERIFIED GO`). Verify ID, workspace, binding (`provider/model/effort`), and barrier from create/list readback (recover lost create responses via `ws.agent.list()` matching the unique other live top-level PM; hold on ambiguity/mismatch).
4. **Irrevocable `VERIFIED GO` & retire**: send `VERIFIED GO` once with retained child IDs + watch instructions, then retire (reconcile uncertain sends via successor status/conversation first—**never replay a delivered `VERIFIED GO`**, even if retire refuses; on refused retire, drain/stop and retry retirement only).
5. **Successor pickup**: treat sealed workspace Spec notes, receipts, and workspace agent trails as truth (never read transcripts outside the workspace). Diff done vs pending, resume at the named first action **without redoing verified waves/suites**, and require executed artifact proof (not prose self-reports) before closing remaining items.
