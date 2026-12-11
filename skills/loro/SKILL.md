---
name: loro
description: "Design or debug Loro document models, synchronization, persistence, undo, and editor integrations."
---

# Loro

Load relevant chapters as needed: [Fit & Architecture](references/fit-and-architecture.md) | [Containers & Encoding](references/containers-and-encoding.md) | [Sync, Versioning & Events](references/sync-versioning-and-events.md) | [Rich Text & Editors](references/richtext-and-editors.md) | [Mirror & React](references/mirror-and-react.md) | [Performance & Trade-offs](references/performance-and-tradeoffs.md) | [Topic Map](references/topic-map.md).

## Non-Negotiable Guardrails

Match the project's pinned `loro` / `loro-crdt` version:
- **Containers & CRDT limits**: `LoroText` for prose (never plain `string` in `LoroMap`), `LoroMap` for LWW objects/`{x,y}` coords (never `[x,y]` in a list), `LoroMovableList` for reorderable items (Kanban), `LoroTree` for hierarchies, `LoroCounter` for additive totals. Docs are JSON-like trees (not DAGs). CRDT strong eventual consistency **cannot** enforce write-time authz, exclusive locks/bookings, or billing/quota invariants alone.
- **Lazy map children & detached trap**: use **`ensureMergeable*`** (`ensure_mergeable_*` in Rust; deterministic `parent+key+type` ID) for concurrent lazy map-key children—never legacy `getOrCreateContainer`. `setContainer`/`insertContainer` returns the **attached** container while the input variable stays **detached**.
- **Sync, `peerId` & presence**: assign a **unique `peerId` per concurrent session** (never reuse `userId`). Put presence/cursors/hover in **`EphemeralStore`** (outside persisted doc). Represent selections with two **`Cursor`s** (anchor + head via `doc.getCursorPos(...)`, persisting updated cursors), never integer offsets. Batch startup/multi-update loads with **`importBatch(...)`**.
- **History & non-ACID transactions**: `checkout(frontiers)` enters **detached history-view mode** (DocState diverges from OpLog) whereas `revertTo(frontiers)` emits new ops while staying **attached**. Loro transactions group ops/events only—**not ACID, zero rollback**.
- **Rich text & React mirror**: `configTextStyle(...)` expansion (`after|before|none|both`) must match on every peer; `applyDelta(...)` **strips inherited marks** omitted from inserted delta attributes. In `loro-mirror-react`, mirrored `LoroMap`s auto-expose read-only **`$cid`** (use for React `key` and `idSelector`; never mutate `$cid` or invent `withCid`); use focused `useLoroSelector` + `useLoroAction` (not full-state `useLoroState` in item cards) and `schema.Ignore` for local-only fields.
