# Sync, Versioning & Events

## Sync Patterns & Peer Identity
- **Unique `peerId`**: every OpID is `(peerId, counter)`. Never reuse a `peerId` across concurrent sessions or use `userId` as `peerId` (breaks convergence / looks duplicated).
- **Steady-state sync**: exchange incremental updates (`subscribeLocalUpdates(...)` or `export({ mode: "update", from })`), not full snapshots. Batch multi-payload imports with `importBatch(...)` (one diff + one event). Transport `EphemeralStore` updates separately from persisted doc updates.
- **Out-of-order imports**: check `ImportStatus.success` vs `ImportStatus.pending` (ops waiting on missing causal dependencies).

## Versioning, Detached State & Revert
- **`VersionVector`** (explicit peer→counter map): best for sync and inclusion checks. **`Frontiers`** (compact boundary OpIDs): best for checkpoints/time-travel.
- **DocState vs OpLog**: `version()`/`frontiers()` = visible DocState; `oplogVersion()`/`oplogFrontiers()` = latest known history.
- **`checkout(frontiers)` vs `revertTo(frontiers)`**: `checkout` enters **detached document mode** viewing history (`checkoutToLatest()`/`attach()` returns to live state; distinct from a detached container). `revertTo` generates new ops transforming current state to target history while staying **attached**.

## Operations, Transactions, Events & Metadata
- Ops are atomic edits; Changes group ops with metadata; Transactions batch ops for event grouping—**Loro transactions are NOT ACID and have NO rollback**.
- Events fire on local commits, imports, and checkouts (export/import/checkout trigger implicit commits). Modern `loro-crdt` dispatches JS events **synchronously** (verify installed version vs older microtask examples).
- Use **`subscribePreCommit(...)`** to attach commit messages/timestamps on both explicit and implicit commits (or pair with `exportJsonInIdSpan(...)` for change hashing). `setRecordTimestamp(...)` and `setChangeMergeInterval(...)` are runtime settings, not durable doc state.
- Debug with **Loro Inspector** before writing custom inspection UI.

## Undo, Stable Cursors & Ephemeral Presence
- `UndoManager` is local to one peer (changing peer ID resets undo/redo); use `onPush`/`onPop` to persist selection with undo items and `groupStart()`/`groupEnd()` for multi-commit UX actions.
- Store selections as two **`Cursor`** objects (anchor + head), never raw indices; resolve via `doc.getCursorPos(cursor)` and persist returned updated cursors to cut replay cost.
- Use **`EphemeralStore`** for presence, cursors, and hover state that must not persist in the CRDT document.
