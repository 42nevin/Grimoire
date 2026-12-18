---
name: text-shaping-and-i18n-craft
description: "Design and audit Unicode text segmentation, bidirectional (RTL) and CJK/Western text shaping, caret/selection geometry, cross-script typography, and IME composition state machines."
---

# Unicode, Multilingual Text Shaping & IME Craft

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
4. **Line breaking (`UAX #14`) & `UNSAFE_TO_BREAK` reshaping**: evaluate candidate break opportunities from `UAX #14` (tailored for CJK kinsoku and dictionary/phrase Southeast Asian breaks). Whenever a selected break falls on a cluster boundary flagged **`HB_GLYPH_FLAG_UNSAFE_TO_BREAK`**, **re-shape the split sub-runs** (slicing the pre-shaped glyph array breaks contextual ligatures and Arabic initial/medial/final forms!).
5. **Line-scoped visual reordering (`UAX #9` L1–L4)**: reset trailing whitespace embedding levels (`L1`) and reverse runs by BiDi level (`L2`) **per wrapped line after line breaking**—never reorder the whole paragraph before wrapping.

## 3. Caret Affinity, BiDi Selection & Western / CJK / RTL Typography

- **Dual-position caret affinity & discontiguous selection**: at soft line wraps and LTR↔RTL run boundaries, **one logical offset maps to two distinct visual `(x, y)` coordinates**—carry explicit **`CaretAffinity::{Upstream, Downstream}`** (trailing vs. leading edge) on every cursor state. Across mixed-direction runs, a single contiguous logical selection `[start..end)` produces **multiple discontiguous visual highlight rects** (intersect logical range per visual run; never draw one bounding rect from `x(start)` to `x(end)`!).
- **Cross-tradition typographic factor separation (Western + CJK + RTL)**: separate script-invariant semantic hierarchy factors from script-specific typographic expressions:
  - *Western*: alphabetic baseline alignment, optical kerning, `1.3–1.5` line height, `45–75 ch` measure.
  - *CJK*: ideographic em-box / central axis alignment with Latin baseline optical offset, looser `1.55–1.85` line height, **kinsoku** line-start/line-end prohibition (`!%),.:;?]}、。》」』】` forbidden at line start; `([{《「『【` forbidden at line end), fullwidth punctuation kerning/hanging (`halt`/`chws`), and automatic CJK–Latin/numeral quarter-em spacing (`autospace`).
  - *Arabic / Hebrew (RTL)*: use CSS/layout logical properties (`inline-start`/`inline-end`, never physical `left`/`right`), **ban positive letter-spacing (`tracking > 0`) on Arabic** (tears apart mandatory cursive joins; use `kashida` or word spacing), reserve vertical line-box clearance for stacked `harakat`/cantillation marks without clipping, and mirror directional icons while keeping media-transport/clocks/numbers unmirrored.

## 4. IME Preedit (Marked-Text) Composition State Machine

- Model active IME composition (`preedit` / `markedText` + clause underlines + active clause sub-selection) separately from committed text:
  - **Hands-off invariant while composing**: while `hasMarkedText` / `isComposing` is true, **suppress** `Enter`/`Escape`/`Tab`/`Arrow` shortcut interception, external state re-renders that replace the input node, auto-formatting/lint rewrites, and undo-checkpoint recording. Defer incoming remote sync ops or rebase them cleanly outside `markedRange`.
  - **Candidate window geometry**: compute accurate screen-space `firstRect(forCharacterRange:)` / caret bounds for the **currently selected clause inside `markedRange`** on scroll, zoom, and multi-line wrap so OS candidate popups never jump to `(0, 0)`.
