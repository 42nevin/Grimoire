# Performance & Trade-Offs

- **Defaults**: steady-state sync via incremental `update`s; fast cold load via periodic `snapshot` + debounced `update`s (`importBatch`); `shallow-snapshot` only when old history is archived/discarded.
- **Dimensions**: snapshot size != live update size; cold load tracks import speed while realtime editing tracks update size + `EphemeralStore` separation for cursors/presence; enforce hard invariants (quotas/locks/authz) outside CRDT merge.
