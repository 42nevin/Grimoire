# Containers, Composition & Encoding

## Container Selection
| Container | Merge semantics | Use for / Pitfalls |
| --- | --- | --- |
| `LoroMap` | LWW by logical time (same-value set = no-op, no history) | Objects, `{x, y}` coordinates, metadata, URLs. Never store editable prose as plain string unless LWW is wanted. |
| `LoroList` | Ordered insert/delete + stable cursors | Sequences where delete+insert suffices. Never store `[x, y]` coordinates (concurrent edits corrupt length). |
| `LoroMovableList` | Native `move`/`set` + stable cursors | Kanban cards, drag-and-drop, playlist reordering. |
| `LoroTree` | Hierarchical moves + per-node `node.data` map + fractional sibling indices | Outlines, layers, nested blocks. Equal fractional indices tie-break by peer ID; jitter cuts collisions at size cost; `getNodes(...)` gives flat view. |
| `LoroCounter` | Additive numeric CRDT | Accumulating counts/metrics (never hard-invariant balances). |
| `LoroText` | Collaborative rich/plain text | Editable prose; `updateByLine(...)` for line-oriented diffs. |

## Attached vs Detached & Mergeable Map Children
- Constructors (`new LoroMap()`) create **detached** containers; `doc.getMap(...)` creates root containers (ID = root name + type).
- `setContainer(...)` / `insertContainer(...)` returns the **attached** container—the original object **remains detached**.
- **Overwrite hazard**: regular child container IDs derive from the creating op, so concurrent lazy creation at the same map key overwrites one child. For shared lazy map-key children (dynamic fields, lazy migrations, per-date lists), always use **`ensureMergeableText` / `ensureMergeableMap` / `ensureMergeableList` / `ensureMergeableMovableList` / `ensureMergeableTree` / `ensureMergeableCounter`** (`ensure_mergeable_*` in Rust; ID = parent + key + type)—never legacy `getOrCreateContainer`.

## Export, Import, Persistence & Shallow Snapshots
- **Export modes**: `update` (delta), `updates-in-range` (bounded history), `snapshot` (full state), `shallow-snapshot` (current state + truncated history).
- **Import**: use `importBatch(...)` for multiple updates or snapshot+updates (coalesces diffing & events); check partial imports / pending ranges on missing causal deps.
- **Persistence loop**: save periodic snapshots + frequent debounced updates → on load, `importBatch([snapshot, ...updates])` → recompact by exporting fresh snapshot and pruning replayed updates.
- **Shallow snapshots & redaction**: smaller checkpoints when old history can be archived/discarded, but peers must hold versions after the shallow start point to sync (archive full history first if needed). Redaction replaces sensitive payloads while preserving sync structure, but older peers holding unsanitized history still retain it.
