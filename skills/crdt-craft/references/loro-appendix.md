# Loro Appendix (Loro Projects Only)

Load **only** for `loro`/`loro-crdt`; match pinned version. Generic traps: [crdt-design-and-boundaries.md](crdt-design-and-boundaries.md).

## 1. Bindings & Ecosystem
- **Primary**: JS/TS `loro-crdt`, Rust `loro`.
- **Ecosystem**: `loro-prosemirror` (ProseMirror/Tiptap + `CursorEphemeralStore`; distinct `containerId`/editor on shared `LoroDoc`), `loro-codemirror` (CM6), `loro-mirror` + `loro-mirror-react`, Loro Inspector.
- **Other** (verify pinned API parity): `loro-swift`, `loro-py`, `loro-react-native`, `loro-cs`, `loro-go`, `loro-ffi`.

## 2. Containers, Detached Duality & Compaction
- `LoroMap` (LWW logical time; same-value = no-op) | `LoroList` (ordered + cursors) | `LoroMovableList` (`move`/`set` + cursors — positions, not element identity) | `LoroTree` (`node.data`, fractional index tie-broken by `peerId`, `getNodes` flattens; 99% collision-free jitter: 1B→3, 2B→37, 3B→582 concurrent edits) | `LoroCounter` (additive) | `LoroText` (`updateByLine`).
- **Orthogonal attached/detached**: container attachment (`new LoroMap()` detached; `doc.getMap(...)` root-attached; `setContainer`/`insertContainer` return attached handle) is independent of doc time-travel detachment (`checkout()`—container can attach to a detached doc).
- **Mergeable APIs**: `ensureMergeableText|Map|List|MovableList|Tree|Counter` (`ensure_mergeable_*` Rust) derive deterministic `parent+key+type` IDs vs op-derived `getOrCreateContainer`.
- **Export/compaction**: `update`, `updates-in-range`, `snapshot`, `shallow-snapshot`. Periodic `snapshot` + debounced `update`s → `importBatch([snapshot, ...updates])` → recompact. `shallow-snapshot` trims old history (illustratively 70–90% smaller) **but rejects ops older than OR concurrent with shallow start** (archive or explicitly discard old history before trimming; stale/incomparable peers re-bootstrap from snapshot/archive); redaction scrubs locally while older peers keep history.

## 3. Sync, `ImportStatus.pending`, History & Undo
- Stream via `subscribeLocalUpdates` / `export({ mode: "update", from })`; separate `EphemeralStore`.
- **`ImportStatus.pending` traps**: JS **`Map`** (`Object.keys()` sees nothing), per-call only (`pending === null` does not prove prior imports resolved), and **normal `snapshot`/`update` exports exclude pending imports**—use **`exportPendingUpdates()`** to persist across restarts.
- **Versions**: `VersionVector` (peer→counter sync/inclusion) vs `Frontiers` (compact OpID checkpoints); `version()`/`frontiers()` (`DocState`) vs `oplogVersion()`/`oplogFrontiers()` (`OpLog`); `checkout(frontiers)` (read-only by default, no new ops; `checkoutToLatest()`/`attach()` resumes) vs `revertTo(frontiers)`.
- **Events & undo**: export/import/checkout trigger implicit commits; modern JS events are sync; `subscribePreCommit` sets commit metadata (`setRecordTimestamp`/`setChangeMergeInterval` runtime-only); debug via Loro Inspector. `UndoManager` is peer-local (`peerId` change resets; `onPush`/`onPop` saves `Cursor`s; `groupStart`/`groupEnd` groups steps).

## 4. Rich Text, Index Spaces & Cursors
- Overlapping annotations: prefixed keys (`comment:<id>`); `toDelta()` keeps marks (`toString()`/`toJSON()` drop them); `applyDelta(...)` inserts synthetic newlines for out-of-range marks.
- **Index spaces & cursors**: Rust `insert`/`delete`/`slice` default to Unicode scalars; `*_utf8` uses bytes. JS/WASM `sliceDelta` uses UTF-16 units, `sliceDeltaUtf8` uses bytes (e.g., `😀` = 1 scalar / 2 UTF-16 / 4 UTF-8 bytes); internal rich text tracks Entity length separately (each style anchor = 1). Resolve anchor+head `text.getCursor(...)` via `doc.getCursorPos(...)` and keep updated cursors in ephemeral memory (else replay slows).

## 5. Mirror & React (`loro-mirror` / `loro-mirror-react`)
- Root `schema({...})` fields = containers; leaves = `schema.String|Number|Boolean|Any` or `schema.Ignore`; dynamic maps = `.catchall(v)` or `schema.LoroMapRecord(v)`. Keep `validateUpdates` on unless profiled; run `validateSchema(...)` on migrations.
- Keep `LoroDoc` stable (`createLoroContext` + `LoroProvider`/`useLoroStore`); subscribe to IDs at list level and pass read-only `$cid` (`idSelector: x => x.$cid`; never mutate or persist `$cid` or invent `withCid`) via `useLoroSelector` + `useLoroAction`.

## 6. Performance & Compaction Trade-Offs
- Cold: time snapshot + tail `importBatch`; live: measure incremental update bytes/latency, presence separate. Measure snapshot bytes separately. Archive or explicitly discard old history before trimming (`shallow-snapshot` savings such as 70–90% are illustrative).

## 7. Topic Map
§1 Bindings · §2 Containers/Detached/Shallow · §3 Sync/`ImportStatus.pending`/History/Undo · §4 Rich Text/Index Spaces · §5 Mirror/React · §6 Performance · Generic: [crdt-design-and-boundaries.md](crdt-design-and-boundaries.md).
