# Rich Text & Editors

## `LoroText`, Marks & `applyDelta` Caveat
- Always use `LoroText` for collaborative prose (never plain `string` in `LoroMap`).
- **Identical style config across peers**: `configTextStyle(...)` expansion (`after` | `before` | `none` | `both`) MUST match on every peer, or boundary inserts diverge. Overlappable styles (e.g., comments) use unique prefixed keys (`comment:alice`, `comment:bob`).
- `update(...)` diffs against a full string; `updateByLine(...)` reconciles line-by-line; `toDelta()` preserves marks whereas `toJSON()`/`toString()` return plain text only.
- **`applyDelta(...)` caveat**: delta inserts must supply the **complete** attribute set for the inserted range—omitting an inherited CRDT mark causes `applyDelta` to **remove** that attribute. Out-of-range formatting may materialize newlines.

## Stable Selections
Create with `text.getCursor(...)` (two cursors: anchor + head), resolve with `doc.getCursorPos(...)`, and persist updated cursors. JS text offsets are UTF-16.

## Editor Integrations
- **ProseMirror / Tiptap**: use `loro-prosemirror` (handles sync, undo/redo, presence via `CursorEphemeralStore` + `LoroEphemeralCursorPlugin`; verify package version rather than mixing old/new cursor APIs). Give each editor sharing a `LoroDoc` its own `containerId` unless co-editing identical content.
- **CodeMirror 6**: use `loro-codemirror`; keep sync, undo, and awareness at the Loro layer.
