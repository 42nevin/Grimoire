---
name: loro
description: "Design or debug Loro document models, synchronization, persistence, undo, and editor integrations."
---

# Loro

Start from the requested behavior and load only the needed reference chapter:

| Need | Reference |
| --- | --- |
| Product fit, packages/bindings, first example | [Fit and Architecture](references/fit-and-architecture.md) |
| Containers, composition, exports, persistence | [Containers and Encoding](references/containers-and-encoding.md) |
| Sync, versions, checkout/revert, undo, events, presence | [Sync, Versioning, and Events](references/sync-versioning-and-events.md) |
| Rich text, marks, selections, ProseMirror/CodeMirror | [Rich Text and Editors](references/richtext-and-editors.md) |
| Immutable app-state mirroring and React hooks | [Mirror and React](references/mirror-and-react.md) |
| Scaling, storage trade-offs, benchmarks | [Performance and Trade-offs](references/performance-and-tradeoffs.md) |
| Topic index / chapter routing | [Topic Map](references/topic-map.md) |

## Non-Negotiable Guardrails

Match the project's installed package/binding version.
- **Containers & invariants**: pick by merge behavior—`LoroText` for collaborative prose (never plain `string` in a `LoroMap`), `LoroMap` for LWW objects/coordinates (never `[x, y]` in a list), `LoroMovableList` for reorderable UIs (Kanban/drag-and-drop), `LoroTree` for hierarchies, `LoroCounter` for additive numbers. Documents are JSON-like trees (not DAGs). CRDT strong eventual consistency **cannot** enforce write-time authorization, exclusive locking/booking, or billing/quota invariants by itself.
- **Map-key children & detached containers**: for lazily created shared map-key children across peers, use **`ensureMergeable*`** (`ensure_mergeable_*` in Rust; deterministic `parent+key+type` IDs)—never legacy `getOrCreateContainer`. `setContainer`/`insertContainer` returns the **attached** container; the original detached variable stays detached.
- **Sync, identity & presence**: give every concurrent session a **unique `peerId`** (never reuse `userId` across devices). Keep presence/cursors/hover state in **`EphemeralStore`** (never persisted doc). Use two stable **`Cursor`s** (anchor + head; resolve via `doc.getCursorPos(...)`, persisting updated cursors) instead of plain integer offsets. Use **`importBatch(...)`** for startup or multi-update imports (single diff + coalesced event).
- **History & transactions**: distinguish `checkout(frontiers)` (detached history-view mode; DocState diverges from OpLog) from `revertTo(frontiers)` (emits new ops reverting state while staying attached). Loro transactions batch ops/events—they are **not ACID** and have **no rollback**.
- **Rich text & React mirror**: keep `configTextStyle(...)` expansion (`after`/`before`/`none`/`both`) identical across all peers; `applyDelta(...)` **removes** inherited marks omitted from inserted delta attributes. In `loro-mirror-react`, every mirrored `LoroMap` automatically carries read-only **`$cid`** (use as React keys and `idSelector`; never mutate `$cid` or invent `withCid`); prefer focused `useLoroSelector` + `useLoroAction` over pulling full state via `useLoroState` in every item, and use `schema.Ignore` for local-only state.
