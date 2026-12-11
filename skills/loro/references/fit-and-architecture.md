# Fit, Architecture & Bindings

- **Fits**: collaborative text/structured docs, offline-first sync, eventual consistency, full history/time-travel. **Non-fits alone**: financial/quota balances, exclusive locks/bookings, write-time authz, shared-child DAGs.
- **Official primary**: JS/TS `loro-crdt`, Rust `loro`. **Ecosystem**: `loro-prosemirror` (ProseMirror/Tiptap), `loro-codemirror` (CM6), `loro-mirror` + `loro-mirror-react`, Loro Inspector. **Other bindings** (verify version/API parity): `loro-swift`, `loro-py`, `loro-react-native`, `loro-cs`, `loro-go`, `loro-ffi`.
- **Sequence**: pick containers & durable-vs-ephemeral split (`containers-and-encoding.md`) → sync/persistence (`sync-versioning-and-events.md`) → editor/React bindings.
