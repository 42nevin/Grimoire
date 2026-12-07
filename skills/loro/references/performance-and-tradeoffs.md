# Performance & Trade-Offs

Pick containers by merge semantics first (`containers-and-encoding.md`), then tune storage and sync format.

- **Key dimensions**: encoded snapshot vs update size, snapshot vs update import time, editing/loading memory, conflict density, and startup load vs steady-state sync.
- **Defaults**: live sync via incremental `update`s; fast startup via `snapshot`s + small debounced updates, recompacting into fresh snapshots periodically; `shallow-snapshot` when old history can be archived/trimmed (peers with only older history need a fresh snapshot or archive to sync).
- **Workload fit**: `LoroText` for prose, `LoroMovableList` for reorder-heavy lists, `LoroTree` for hierarchies, `EphemeralStore` for high-frequency presence/cursors, and application/server validation outside CRDT merge for hard invariants (balances, bookings, permissions).
- **Benchmarks**: workload-specific indicators only—smaller snapshots do not imply smaller live updates; startup depends on fast import while realtime depends on compact updates.
