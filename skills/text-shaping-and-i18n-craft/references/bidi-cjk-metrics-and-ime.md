# HarfBuzz Clusters, BiDi/CJK Typography & IME State Machines

## 1. Five-Coordinate Offset & HarfBuzz Cluster Rules

| Coordinate Unit | Example (`"e\u{0301}"` vs `"👨‍👩‍👧"` vs `"ffi"`) | Primary Consumers | Fatal Misuse |
| --- | --- | --- | --- |
| UTF-8 byte | `3` B / `18` B / `3` B | Rust `&str`, wire formats, Tree-sitter bytes | Passing UTF-8 byte index to JS/ObjC UTF-16 APIs or slicing mid-scalar |
| UTF-16 code unit | `2` / `8` / `3` | JS `string.length`, DOM, `NSString`/`NSRange`, Windows, LSP | Passing `String.count` (graphemes) or UTF-8 length to `NSRange` / LSP |
| Unicode scalar (`char`) | `2` / `5` / `3` | Shaper input buffers, UCD property lookups | Deleting or cursor-stepping 1 code point across a ZWJ emoji or surrogate pair |
| Extended grapheme (`UAX #29`) | `1` / `1` / `3` | Default left/right arrow step, `Delete`, max-character UI counters | Assuming 1 grapheme == 1 glyph (`ffi` is 3 graphemes -> 1 ligature glyph) |
| Shaped glyph cluster | `1` glyph / `1` glyph / `1` ligature glyph (same cluster ID) | Hit-testing, selection rects, `UNSAFE_TO_BREAK` line wrapping | Slicing glyph arrays at wrap points without checking `UNSAFE_TO_BREAK` |

- **HarfBuzz Cluster Levels**:
  - **Level 0 (`MONOTONE_GRAPHEMES`, default)**: merges combining marks, modifiers, and ZWJ into the base cluster upfront (similar to, but not strictly identical to, `UAX #29`); monotonic cluster values preserved.
  - **Level 1 (`MONOTONE_CHARACTERS`, recommended for rich text)**: keeps mark cluster IDs distinct until a ligature/decomposition actually merges them (enables per-diacritic coloring in Arabic/Hebrew while keeping monotonic cluster ordering: RTL output glyphs have *non-increasing* monotonic cluster IDs!).
  - **Level 2 (`CHARACTERS`)**: never merges clusters—**non-monotonic** after reordering; avoid for range-based cursor/selection math unless custom mapping is built.
- **`UNSAFE_TO_BREAK` line-wrap loop**:
  1. Shape full paragraph runs once to obtain glyph advances + `hb_glyph_info_get_glyph_flags(&info) & HB_GLYPH_FLAG_UNSAFE_TO_BREAK`.
  2. Greedy or Knuth-Plass wrap over `UAX #14` candidate break offsets: inspect `HB_GLYPH_FLAG_UNSAFE_TO_BREAK` on the glyph whose cluster begins at the break offset—if `0`, slice the shaped run in `O(1)` without re-shaping.
  3. If set (or hyphenation inserts a glyph), re-shape both resulting sub-runs (`[line_start..break_offset)` and `[break_offset..run_end)`) from the original logical text buffer and verify the reshaped prefix still fits `max_width` (stepping back one break opportunity if reshaped contextual forms widened).

## 2. BiDi Caret, Selection & Cross-Script Metric Table

- **Untrusted dynamic strings in UI templates**: wrap interpolated filenames, usernames, paths, and URLs in Unicode First-Strong / Explicit Directional Isolates (`<U+2068>...<U+2069>` / `<bdi>` / CSS `unicode-bidi: isolate`) so an RTL filename inside an LTR path (or vice versa) never scrambles path slashes, extensions, or adjacent status badges.
- **Script Expression Matrix (Separating Semantic Factors from Script Expressions)**:

| Typographic Axis | Western (Latin/Cyrillic/Greek) | CJK (Han/Kana/Hangul) | RTL (Arabic/Hebrew) |
| --- | --- | --- | --- |
| Primary alignment datum | Alphabetic baseline + x-height/cap-height | Central em-box (`ic` / `ideographic` baseline) | Alphabetic/hanging baseline + tall ascender/diacritic box |
| Line-height (`leading`) | `1.30–1.50` | `1.55–1.85` (dense square glyphs need inter-line air) | `1.50–1.80` (must clear vocalized Arabic `harakat` / Hebrew `niqqud`) |
| Emphasis / hierarchy | Italic/oblique, weight (`400..700`), small-caps | Weight, color/underline offset, emphasis dots (`text-emphasis`); **avoid synthetic oblique slant on CJK** | Weight, scale, color/overline; **never positive `letter-spacing` on Arabic** |
| Line-break & justification | Space/hyphenation breaks (`UAX #14`), `text-wrap: balance` (`h1..h3 <= 6` lines), `text-wrap: pretty` (prose) | Inter-character breaks + **kinsoku** (`overflow-wrap: anywhere`, **never** `line-break: anywhere` / `word-break: break-all`); `:lang(zh)` `text-align: justify` only at integer-`em` measure (`>= 15` chars); phrase `<wbr>` + `word-break: keep-all` on headings | Space breaks (`UAX #14`); justify via word spacing or OpenType `jalt`/kashida |
| Punctuation & mixed-script spacing | Optical kerning, `tabular-nums` on live/columnar digits, `U+00A0` before units | `text-autospace: normal` (feature-detect for older engines; no hand-typed ASCII spaces in i18n strings; off in code/inputs), `@supports (text-spacing-trim: trim-start)` + fallback (`space-first` when `2em`-indented), `chws`/`halt` | Logical `inline-start`/`inline-end` insets, `<bdi>` isolation on dynamic strings |

## 3. IME Composition (`MarkedText`) Transition Contract

| Event | State Transition | Mandatory Invariants |
| --- | --- | --- |
| `setMarkedText(str, selectedRange, replacementRange)` / `compositionstart` + `compositionupdate` | Enter/update `Composing { marked_range, clause_selection }` | Replace previous `marked_range` (or current selection on entry); do **not** push per-keystroke IME updates onto the user undo stack |
| `insertText(str, replacementRange)` / `compositionend` | Commit final string → `Idle { selection }` | Clear `marked_range` atomically, push **one** coalesced undo entry, then flush deferred formatters/remote rebases |
| `unmarkText()` / focus loss | Commit or cancel per OS convention → `Idle` | Notify OS input context (`inputContext.discardMarkedText()` only on explicit programmatic document swap, never mid-keystroke) |
| KeyDown (`Enter`, `Escape`, `ArrowUp/Down`, `Backspace`) while `Composing` | Forward strictly to OS IME input method first | **Never** trigger chat-send, modal-close, or autocomplete accept on the `Enter`/`Escape` keystroke that confirms/cancels IME preedit (including Safari/WebKit `keyCode === 229` / `event.isComposing` edge ordering) |
