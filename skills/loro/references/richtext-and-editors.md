# Rich Text & Editors

- **`LoroText` & marks**: identical `configTextStyle(...)` (`after|before|none|both`) required on every peer; overlapping annotations use prefixed keys (`comment:<id>`). `toDelta()` keeps marks (`toString()`/`toJSON()` drop them). **`applyDelta(...)` trap**: delta inserts must carry the **full** attribute set—omitted inherited marks get **removed** (out-of-range marks may insert newlines).
- **Selections & editors**: store anchor + head `text.getCursor(...)`, resolve via `doc.getCursorPos(...)`, and persist updated cursors (JS offsets = UTF-16). Integrations: `loro-prosemirror` (ProseMirror/Tiptap + `CursorEphemeralStore`; distinct `containerId` per editor on shared `LoroDoc`) and `loro-codemirror` (CM6).
