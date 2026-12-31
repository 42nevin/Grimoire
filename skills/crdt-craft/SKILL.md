---
name: crdt-craft
description: "CRDT/local-first replication (Loro, Yjs, Automerge, custom). Not for non-CRDT CRUD, plain SQLite, or single-replica local state."
---

# CRDT Craft

Refs: [CRDT frontier traps](references/crdt-design-and-boundaries.md) | [Loro appendix](references/loro-appendix.md) (load ONLY for Loro; missing required material blocks only that branch). Companions: `sqlite-storage-craft`, `proof-guided-implementation`, `verification-craft`, `implementation-craft`, `typescript-craft`, `rust-craft`.

## 1. Scope, Fit & Replication Stops
- Abstain on non-CRDT CRUD, plain SQLite, or single-replica local state; co-load `sqlite-storage-craft` on mixed CRDT+SQLite work.
- **Fit vs. non-fit**: Loro: offline text/trees + history, not shared-child DAGs; Yjs: editor bindings, not restoring GC'd content; Automerge: JSON-like docs + inspectable conflicts, not automatic semantic resolution; custom: novel merge laws only if you can prove convergence and test recovery.
- **SEC & limits**: SEC: eventual delivery + equal update sets ⇒ equivalent visible state under admissible order/replay. SEC alone **cannot enforce ACID rollback, write-time authorization, exclusive locks/bookings, or billing/quota/financial invariants**—enforce outside CRDT merge; per-document convergence gives **no cross-document atomic visibility**.
- **Delivery & merge**: CvRDT joins full lattice states; δ-CRDT joins fragments (for causal intervals first cover the base); both use associative/commutative/idempotent join + anti-entropy. CmRDT applies commuting concurrent effects once; supply reliable causal delivery where required, buffering gaps and deduplicating retries (never drop gaps or wipe replicas on admissible reorder/replay).
- **Clocks, registers & partial-order GC**: VV = contiguous per-peer progress; frontiers = maximal OpIDs needing ancestry. LWW picks one ordered winner (pair LWW/HLC with deterministic peer tie-breaker); MV retains concurrent writes. HLC is one-way—never substitute HLC/wall clocks for VV/frontiers/Dotted VVs in causal delivery or causal-stability GC (causal stability = no later concurrent delivery, not just everyone saw the op). VVs/frontiers are **partially ordered** (incomparable pairs exist): never GC tombstones/history below active/offline horizons while merging raw stale deltas; only **`horizon <= peer_vv`** resumes delta sync—behind **or incomparable** peers must re-bootstrap from fresh snapshot/archive + reconcile unsynced local ops.

## 2. Structures, Presence & Projections
- **OR-Set** (Observed-Remove) is inherently **add-wins** (use RW-Set for remove-wins). RGA/Yjs can interleave backward runs; Fugue is not maximal (Fig. 7), while **FugueMax** orders right siblings by reverse right-origin order then ID, achieving maximal non-interleaving with unavoidable backward exceptions (Fig. 6). Use cycle-safe move logs (`TRASH` + retained ineffective ops), jitter/reset for fractional-index collisions, and deterministic IDs or conflict APIs for concurrent map-key containers.
- Keep cursors/hover/presence in an **ephemeral channel** outside persisted docs. State-based CRDTs persist merged state directly; **for log-primary CRDT storage** projecting to SQLite/indexes, flush durable op-log first, advance rows + applied frontier/offset watermark atomically, and replay strictly after watermark idempotently on restart (delegate SQL/`BEGIN IMMEDIATE`/FTS5 triggers/WAL to `sqlite-storage-craft`).
- Match peer mark-expansion gravity, preserve inherited marks on delta inserts, track selections via two stable cursors (watch Unicode scalar vs UTF-16 vs UTF-8 vs Entity spaces), immutable container UI mirror IDs, narrow selectors, and unsynced local fields.

## 3. Loro Mandatory Stops (Loro Only)
Load [references/loro-appendix.md](references/loro-appendix.md) **only** for Loro; match pinned `loro`/`loro-crdt`:
- **Containers**: `LoroText` prose (no `string` in `LoroMap`), `LoroMap` `{x,y}` (no `[x,y]` in `LoroList`), `LoroMovableList` Kanban, `LoroTree` hierarchies, `LoroCounter` additive totals.
- **Mergeable & detached**: **`ensureMergeable*`** (`ensure_mergeable_*` Rust; `parent+key+type` ID) for concurrent lazy map children—never legacy `getOrCreateContainer`. `setContainer`/`insertContainer` returns **attached** handle; original input stays **detached**.
- **Sync & presence**: assign **unique `peerId` per concurrent session** (never reuse `userId`); presence/cursors/hover in **`EphemeralStore`**; selections via **two stable `Cursor`s** (anchor+head `doc.getCursorPos(...)`, keeping updated cursors in ephemeral memory), no integer offsets; batch loads via **`importBatch(...)`** (`ImportStatus.pending` + `exportPendingUpdates()`).
- **History & tx**: `checkout(frontiers)` enters **detached history-view mode** (read-only by default, no new ops; DocState diverges from OpLog) vs `revertTo(frontiers)` emits new ops while staying **attached**. Transactions group ops/events—**not ACID, zero rollback**. `shallow-snapshot` rejects ops older than **or concurrent with** shallow start.
- **Rich text & React**: `configTextStyle(...)` (`after|before|none|both`) must match across peers; `applyDelta(...)` **strips inherited marks** omitted from attributes. In `loro-mirror-react`, `LoroMap`s auto-expose read-only **`$cid`** (`key`/`idSelector`; never mutate or persist `$cid` or invent `withCid`); use `useLoroSelector` + `useLoroAction` (not `useLoroState` in cards) and `schema.Ignore` for local-only fields.
