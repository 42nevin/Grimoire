# Topic Map

| Chapter | Topics covered |
| --- | --- |
| `fit-and-architecture.md` | Onboarding, CRDT product fit vs non-fits, official/community bindings, minimal example |
| `containers-and-encoding.md` | `LoroMap`/`LoroList`/`LoroMovableList`/`LoroTree`/`LoroCounter`/`LoroText`, attached vs detached, `ensureMergeable*`, export modes, `importBatch`, persistence, shallow snapshots, redaction |
| `sync-versioning-and-events.md` | Peer sync, `peerId`, `VersionVector`/`Frontiers`, OpLog vs DocState, `checkout` vs `revertTo`, `ImportStatus`, non-ACID transactions, `subscribePreCommit`, Inspector, `UndoManager`, `Cursor`, `EphemeralStore` |
| `richtext-and-editors.md` | `LoroText` marks, `configTextStyle`, `applyDelta` caveat, `updateByLine`, stable selections, ProseMirror/Tiptap, CodeMirror 6 |
| `mirror-and-react.md` | `loro-mirror` schemas, `$cid`, `idSelector`, `schema.Ignore`, `validateUpdates`, `loro-mirror-react` (`useLoroSelector`/`useLoroAction`/`LoroProvider`) |
| `performance-and-tradeoffs.md` | Size/speed/memory dimensions, compaction & shallow-snapshot trade-offs, benchmark interpretation |
