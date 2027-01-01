---
name: text-shaping-and-i18n-craft
description: "Design and audit Unicode text segmentation, bidirectional (RTL) and CJK/Western text shaping, caret/selection geometry, cross-script typography, and IME composition state machines."
---

# Text Shaping and i18n Craft

Ref: [HarfBuzz clusters, BiDi/CJK typography & IME state machine](references/bidi-cjk-metrics-and-ime.md). Companions: `first-principles-axiomatic-design`, `implementation-craft`, `accessible-ui-verification`, `typescript-craft`, `apple-workflow`, `rust-craft`.

## 1. The Five-Coordinate String Law & Logical Storage

- **Never conflate the 5 string measures**:
  1. **UTF-8 bytes** (Rust `&str`, wire payloads)
  2. **UTF-16 code units** (JS/DOM, `NSString`/`NSRange`, Windows, LSP positions)
  3. **Unicode scalar values / code points** (`U+0000..U+10FFFF` minus surrogates)
  4. **UAX #29 extended grapheme clusters** (cursor step / delete-forward baseline: ZWJ emoji sequences, flags, Hangul Jamo, base + combining marks; note Backspace often deletes last code point of a decomposed conjunct/accent while `Delete` / `<-` / `->` step full grapheme clusters)
  5. **Shaped glyph clusters** (font-dependent ligatures like `ffi` or Arabic `لا`, Indic conjuncts, and reordered vowel matras)
- **Logical-order SSOT & normalization**: store source text strictly in **logical typing/reading order** with one canonical offset unit, converting across FFI/DOM/LSP boundaries via explicit monotonic offset tables (`O(log N)` binary search over line/chunk checkpoints). Do **not** blindly NFC-normalize arbitrary user text fields when exact byte round-trip matters; normalize explicitly (`UAX #15` NFC) only at defined identifier, search-fold, or cross-OS filename comparison boundaries, and pin the Unicode / shaper version in golden layout tests.

## 2. Strict Paragraph-to-Glyph Shaping Pipeline (`UAX #9` + Shaper + `UAX #14`)

Violating stage order corrupts Arabic/Hebrew/Indic/Emoji rendering:
1. **Paragraph BiDi resolution (`UAX #9`)**: resolve paragraph base direction and per-character embedding levels (`0..125`) over **logical** text; prefer explicit directional isolates (`U+2066..U+2069`) over stateful embeddings/overrides so untrusted user labels never spill directionality into surrounding UI chrome.
2. **Itemization (Run segmentation)**: partition logical text into runs sharing identical `(bidi_level, Unicode_script, OpenType_language_tag, resolved_font_face, font_features/size)`—**never** feed mixed scripts, mixed BiDi directions, or fallback fonts into a single `hb_shape()` buffer (`Common`/`Inherited` punctuation/marks inherit adjacent run script).
3. **Logical-order shaping**: pass logical codepoints with monotonic initial cluster IDs (prefer **Cluster Level 1** `MONOTONE_CHARACTERS` when marks/modifiers need distinct attribute/color tracking, vs. Level 0 `MONOTONE_GRAPHEMES`) and cache `hb_shape_plan_t` per `(face, script, dir, coords, features)`. Consume **both** `(x_advance, y_advance)` and `(x_offset, y_offset)`—note shaped RTL buffers already emit glyphs in visual right-to-left order within that single RTL run.
4. **Line breaking (`UAX #14`) & `UNSAFE_TO_BREAK` reshaping**: evaluate candidate break opportunities from `UAX #14` (tailored for CJK kinsoku and Southeast Asian dictionary breaks). Check **`HB_GLYPH_FLAG_UNSAFE_TO_BREAK`** on the glyph whose cluster begins at the break offset—if set, **re-shape both resulting sub-runs from logical text** (slicing pre-shaped glyphs breaks ligatures and Arabic contextual forms).
5. **Line-scoped visual reordering (`UAX #9` L1–L4)**: reset trailing whitespace embedding levels (`L1`) and reverse runs by BiDi level (`L2`) **per wrapped line after line breaking**—never reorder the whole paragraph before wrapping.

## 3. Caret Affinity, BiDi Selection & Cross-Script Typography

- **Dual-position caret affinity & discontiguous selection**: at soft wraps and LTR↔RTL boundaries, one logical offset maps to two visual `(x, y)` coordinates—carry **`CaretAffinity::{Upstream, Downstream}`** on every cursor state. A contiguous logical selection `[start..end)` across mixed runs emits **multiple discontiguous visual rects** (intersect per visual run; never draw one bounding rect from `x(start)` to `x(end)`).
- **Script-specific expressions** (full metrics matrix in [references/bidi-cjk-metrics-and-ime.md](references/bidi-cjk-metrics-and-ime.md)):
  - *Western*: alphabetic baseline, `1.3–1.5` line-height, `45–75 ch`, progressive `text-wrap: balance` (capped at `6` lines Chromium / `10` Firefox) on headings, `text-wrap: pretty` on prose, `U+00A0` before units (`10\u00A0MB`).
  - *CJK (`:lang(zh/ja/ko)`)*: ideographic em-box/central axis with **explicit optical baseline offset** for mixed CJK/Latin runs, `1.55–1.85` line-height, **kinsoku** prohibition (no `。`/`」` or closing marks at line start, no opening brackets at line end—**never** `line-break: anywhere` or `word-break: break-all`, use `overflow-wrap: anywhere`), `text-autospace: normal` (feature-detect on older engines; no hardcoded ASCII spaces; off in code/inputs), **`@supports (text-spacing-trim: trim-start)`** + fallback for optical quote/bracket trim (experimental/limited availability), integer-`em` measure (`>= 15` chars) for `:lang(zh)` justify, and phrase `<wbr>` + `word-break: keep-all; overflow-wrap: anywhere` on CJK headings (never `keep-all` without `<wbr>`; do not use `Intl.Segmenter` for display-heading phrases).
  - *Arabic / Hebrew (RTL)*: logical properties (`inline-start`/`inline-end`), **ban positive `letter-spacing` on Arabic** (breaks cursive joins—use `kashida`/word spacing), vertical clearance for `harakat`/cantillation marks, mirror directional icons only.
  - *Middle truncation*: slice shared-prefix paths/IDs on **`UAX #29` grapheme** boundaries wrapped in `<bdi>` / `unicode-bidi: isolate`.

## 4. IME Preedit (`MarkedText`) Composition State Machine

- Separate active IME preedit (`markedRange` + active clause sub-selection) from committed text (transition table in [references/bidi-cjk-metrics-and-ime.md](references/bidi-cjk-metrics-and-ime.md)): while `hasMarkedText` / `isComposing` (incl. `keyCode === 229`) is true, suppress `Enter`/`Escape`/`Tab`/`Arrow` shortcuts, DOM node replacement, auto-formatters, and undo checkpoints (defer/rebase remote ops outside `markedRange`), and update screen-space `firstRect(forCharacterRange:)` for the active clause on scroll, zoom, and wrap so candidate popups never jump to `(0, 0)`.
