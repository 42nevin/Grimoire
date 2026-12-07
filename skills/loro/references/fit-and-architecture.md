# Fit, Architecture & Packages

## Fit Boundaries
- **Fits**: collaborative text/structured docs, offline-first sync, multi-device eventual consistency, complete history/time-travel/checkpoints.
- **Does NOT fit alone**: financial/accounting invariants, exclusive locking/booking, write-time authorization, arbitrary graphs with shared children (docs are JSON-like trees with string map keys).

## Packages & Language Bindings
- **Official primary**: JS/TS [`loro-crdt`](https://www.npmjs.com/package/loro-crdt), Rust [`loro`](https://crates.io/crates/loro) ([`docs.rs/loro`](https://docs.rs/loro)). Prefer these unless product constraints dictate otherwise.
- **Ecosystem**: `loro-prosemirror` (ProseMirror/Tiptap), `loro-codemirror` (CodeMirror 6), `loro-mirror` + `loro-mirror-react` (immutable state + actions), Loro Inspector (state/history debugger).
- **Other bindings** (verify binaries, core version, and API coverage for community packages): Swift [`loro-swift`](https://github.com/loro-dev/loro-swift), Python [`loro-py`](https://github.com/loro-dev/loro-py), React Native [`loro-react-native`](https://github.com/loro-dev/loro-react-native), C# [`loro-cs`](https://github.com/sensslen/loro-cs), Go [`loro-go`](https://github.com/aholstenson/loro-go), FFI base [`loro-ffi`](https://github.com/loro-dev/loro-ffi).

## Minimal JS Example
```ts
import { LoroDoc } from "loro-crdt";
const docA = new LoroDoc();
docA.getList("items").insert(0, "A");
const docB = new LoroDoc();
docB.import(docA.export({ mode: "update" }));
```

## Design Start Path
1. Choose containers by merge behavior (`containers-and-encoding.md`) and separate durable state from ephemeral presence.
2. Choose sync/persistence/versioning (`sync-versioning-and-events.md`).
3. Wire editor or React mirror only after the document schema is settled.
