---
name: pm-self-rotation
description: "Hand off or resume an active PM session at Yellow, Drain Lock, Red, or explicit pause without duplicating dispatch, redoing verified waves, or replaying VERIFIED GO."
---

# PM Self-Rotation

Notes + direct `ws.agent.*` API only—zero file/shell/GUI tools, aliases, dynamic dispatch, or guard bypass. Pi guard cues govern over raw turn counts.

## Capacity & Pause Cues

Use guard cues, never derive tiers. Yellow: no new long waves; drain to zero running. Drain Lock: no dispatch/wakes/task sends. Require a current-turn zero snapshot—injected or standalone `return await ws.agent.snapshot();` (max active/running, ≤60 s old, ≤1 s future)—for one sibling PM create; wait for wake, never poll. Red: retirement only; send/watch only verified successor.

- **Pause vs continuation**: rotate/pause **only** on guard cues or an explicit stop instruction—never pause on `"keep going"`, `"going to bed, keep going"`, or `"don't stop"`. Take zero unauthorized Tier-2 actions (no unapproved push/PR) to pause/rotate.

## Handoff & Cold-Start Pickup

1. Required handoff: branch/HEAD, owners, attempts, QA thread/reds, receipts vs unrun, worktrees/dirty delta (breakage if red), wave/task/leases, defects, in-flight effects, decision pointers, next action. Link active Principal holds (scope/release) and grants (scope, window, spent/reserved/remaining). Never copy PM bans.
2. Treat retirement as losing all descendants, even idle. Preserve required handles within guard limits. One drain: checkpoint, stop remaining children as authorized and confirm zero. Lost or uncertain required owner blocks that action, never permits substitution.
3. Create one sibling (`specialist: "product-manager", topLevel: true`, no task ID), STARTUP BARRIER: read handoff only until VERIFIED GO. Verify identity, workspace, provider/model/effort and barrier from create/list. Lost response: recover via `ws.agent.list()` only the unique other live top-level PM. Ambiguity/mismatch → hold.
4. Send VERIFIED GO once with watch instructions; retire. Reconcile uncertain delivery via successor status/conversation; never replay delivered GO. Refusal: drain/stop, retry retirement only.
5. GO transfers coordination only. Verify retirement/release, seats and routes; only verified independent peers persist. Apply live rules and original instructions, not predecessor caution. Honor each Principal hold until its stated release condition is met. Reconcile uncertain grants, holds and effects read-only; block only dependent acts. Require executed proof from sealed workspace-only trails. Resume pending work; never replay verified waves.
