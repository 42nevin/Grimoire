# WAI-ARIA Composite Widget Focus & Keyboard State Machines

Use native HTML (`<button>`, `<a href>`, `<input>`, `<select>`, `<details>`, `<dialog>`) whenever styling and behavior permit (`First Rule of ARIA`). When custom composite widgets are required, implement the **complete role, state/property, focus, and keyboard transition machine**—partial ARIA roles without matching keyboard mechanics break assistive technology worse than plain HTML.

## 1. Composite focus (not the modal Tab cycle)

- **Single `Tab` stop per composite widget**: `Tab` and `Shift+Tab` move focus **into and out of** a composite widget (`tablist`, `menubar`, `menu`, `listbox`, `tree`, `grid`, `toolbar`, `radiogroup`) as **1 stop**. Internal item traversal uses **`Arrow` keys** (plus `Home`/`End` and character type-ahead where specified).
- **Roving `tabindex` vs. `aria-activedescendant`**:
  - **Roving `tabindex`** (preferred when DOM items stay mounted): active item carries `tabindex="0"` and receives real `.focus()`; all sibling items carry `tabindex="-1"`. Remembering the active item ensures `Shift+Tab` back into the widget lands on the last active item rather than resetting to item 0.
  - **`aria-activedescendant="<active-item-id>"`** (required for `Combobox` where `<input>` retains DOM focus while navigating popup options, and useful for virtualized `Listbox`/`Grid`): container keeps DOM focus while updating `aria-activedescendant` to a rendered same-document element ID and calling **`scrollIntoView({ block: 'nearest' })`** so scrolled-off virtual options stay visible to screen-magnifier and sighted keyboard users.
- **Layered `Escape` ownership**: only the **topmost open transient layer** handles `Escape` and calls `stopPropagation()`—dismissing a `Tooltip` or open `Combobox`/`Select` popup inside a `Dialog` must **never** simultaneously close the parent `Dialog`.
- **Top-layer `<dialog>` `inert` boundary & live regions**: while a modal `<dialog>` (`showModal()`) is open, outside subtrees are `inert`, so any `Tooltip`, `Popover`, `Combobox` popup, or interactive action `Toast` triggered from inside the dialog must mount **inside that `<dialog>` element** (or wait until close) rather than a body-root portal. Keep `role="status"` / `aria-live="polite"` containers permanently mounted in the DOM and mutate their text content—dynamically inserting a new live-region node with text already populated is silently dropped by screen readers.

## 2. Core Widget State Machines

### 2.1 `Dialog (Modal)` & `AlertDialog`
- **Semantics**: `role="dialog"` (or `role="alertdialog"` for urgent confirmations/errors requiring immediate response with `aria-describedby` pointing to the message text), `aria-modal="true"`, and `aria-labelledby` (or `aria-label`). Mark outside sibling subtrees **`inert`** so pointer, `Tab`, and virtual-cursor screen-reader navigation cannot escape behind the backdrop. Cap modal height (`<= calc(100dvh - 32px)`) with pinned header/footer bars and internal body scroll.
- **Initial focus**:
  - Standard short form/action dialog $\to$ first interactive control.
  - Destructive `alertdialog` (e.g. `"Delete repository?"`) $\to$ **least destructive action** (`Cancel`).
  - Dialog opening with long scrollable prose/terms where focusing a bottom button would scroll past the top $\to$ focus a static start heading or dialog container (`tabindex="-1"`).
- **Keyboard & close**: `Tab` wraps last $\to$ first; `Shift+Tab` wraps first $\to$ last; `Escape` cancels/closes (unless an explicit non-cancellable blocking operation documents why). On close, **restore focus synchronously to the invoking trigger** (if that trigger was deleted by the dialog action, move focus to its logical successor or container heading—never leave focus on `<body>`).

### 2.2 `Combobox` (Autocomplete / Filterable Select)
- **Semantics**: expose `role="combobox"`, `aria-expanded`, `aria-controls` and appropriate autocomplete. Default popup type is `listbox`; set `aria-haspopup` for `tree`, `grid` or `dialog`. For option popups, keep focus on the combobox, use `aria-activedescendant` for the highlighted option and scroll it into view. Exclude popup options and optional chevron from the page Tab sequence.
- **Dialog popup**: move DOM focus into the dialog (not `aria-activedescendant`), use dialog keyboard behavior, return focus on commit/cancel. **Editable listbox popup transitions**:
  - `Down Arrow`: opens popup if closed; moves highlight to first/next option without moving caret out of `<input>`. `Alt + Down Arrow` opens popup without changing active selection.
  - `Up Arrow`: opens popup (at last item) or moves highlight to previous option.
  - `Left/Right Arrow`, `Home/End`, printable characters: remain owned by `<input>` text editing when `input` is editable (use `Up/Down` for listbox rows).
  - `Enter`: if an option is highlighted in popup, commits that option and closes popup (preventing accidental outer `<form>` submit!).
  - `Escape`: if popup is open, **closes popup** (preserving input or reverting uncommitted preview); if popup is already closed on a clearable search combobox, optionally clears `<input>`.

### 2.3 `Tabs` (`tablist` / `tab` / `tabpanel`)
- **Semantics**: container `role="tablist"` (`aria-orientation="horizontal|vertical"`); triggers `role="tab"` (`aria-selected="true|false"`, `aria-controls="<panel-id>"`, active `tabindex="0"`, inactive `tabindex="-1"`); panels `role="tabpanel"` (`aria-labelledby="<tab-id>"`, `tabindex="0"` when panel body contains no focusable first child so keyboard users can reach scrollable content).
- **Activation mode**:
  - **Automatic activation** (panel switches immediately on `Left/Right` or `Up/Down` arrow focus): default whenever panel content is already in memory and renders in `< 50ms` without layout jump.
  - **Manual activation** (arrows move focus ring across tabs; `Enter`/`Space` activates `aria-selected` + panel): required whenever switching tabs fires network requests, heavy queries, or route unmounts that would stutter rapid arrow traversal.
- **Keys**: `Left/Right` (horizontal) or `Up/Down` (vertical) wraps across ends; `Home` / `End` jumps to first / last tab.

### 2.4 `Menu`, `Menubar` & `Menu Button` (Application Commands Only)
- **Scope guard**: use `role="menu"` / `"menubar"` / `"menuitem"` (`"menuitemcheckbox"`, `"menuitemradio"`) **strictly for desktop-style command/action menus**. **Never** put `role="menu"` on website marketing/header link navigation (use `<nav><ul><li><a href>` + `aria-expanded` disclosure buttons instead, preserving normal `Tab` and browser "Open in new tab" link affordances).
- **Transitions**:
  - Menu button (`aria-haspopup="menu"`, `aria-expanded`): `Enter`, `Space`, or `Down Arrow` opens menu and focuses **first** item; `Up Arrow` opens menu and focuses **last** item.
  - Inside `menu`: `Down/Up` wraps across items; `Home/End` jumps first/last; `Right Arrow` on a parent item (`aria-haspopup="menu"`, `aria-expanded`) opens submenu and focuses its first item; `Left Arrow` inside a submenu closes submenu and returns focus to parent item; **printable character** jumps to next item starting with that letter (type-ahead); `Escape` closes menu and restores trigger focus; `Tab` closes menu and advances to the next page tab stop.

### 2.5 `Listbox` (Single & Multi-Select)
- **Semantics**: `role="listbox"` (`aria-multiselectable="true"` when multi-select) containing `role="option"`.
- **Selection vs. focus**: in **single-select** (`aria-multiselectable` omitted/`false`), selection may follow focus if cheap and predictable; otherwise navigate with `Up/Down`, `Home/End` and type-ahead and commit explicitly. Keep focus and `aria-selected` distinct until commit. In **multi-select**, **focus is decoupled from `aria-selected`**: `Up/Down` moves focus without clearing prior selections, `Space` toggles `aria-selected` (`"true"`/`"false"`—never `aria-checked` alongside `aria-selected` simultaneously without documenting primary cue; prefer `aria-selected="true|false"` on every option so unselected items read explicitly unselected), `Shift + Up/Down` extends contiguous selection, and `Ctrl/Cmd + A` selects all.

### 2.6 `Treeview`
- **Semantics**: `role="tree"` $\to$ `role="treeitem"`. Set **`aria-expanded="true|false"` on parent branch nodes only**—**never** place `aria-expanded="false"` on leaf nodes (which falsely announces leaves as expandable folders).
- **4-way arrow machine**:
  - `Right Arrow`: on closed parent $\to$ **opens node without moving focus**; on open parent $\to$ **moves focus to first child**; on leaf $\to$ no-op.
  - `Left Arrow`: on open parent $\to$ **closes node without moving focus**; on closed parent or leaf $\to$ **moves focus to parent node** (no-op at root).
  - `Down / Up Arrow`: moves focus to next / previous **visible** node in document tree order without expanding/collapsing; `Home / End` first/last visible node; `*` expands all siblings at current level; printable char type-ahead.

### 2.7 `Grid` vs. Static `Table`
- **Boundary**: use semantic `<table>` (`role="table"`) for read-only data tables or tables with a few ordinary links/buttons per row (keeps standard `Tab` sequence and screen-reader table reading commands). Use **`role="grid"`** (`"treegrid"`) **only** for spreadsheet-like 2D cell navigation, dense interactive data grids, or calendar date-picker matrices.
- **Cell navigation vs. edit mode**: `grid` has **1 `Tab` stop**; `Up/Down/Left/Right` (+ `Home/End`, `Ctrl+Home/End`, `PageUp/PageDown`) moves focus cell-by-cell (`row` $\to$ `gridcell`/`columnheader`/`rowheader`). When a cell contains a text input or composite editor, **`Enter` or `F2` enters actionable/edit mode** (handing arrow keys to text caret editing), and **`Escape` exits edit mode back to grid cell navigation** without closing any outer container.

### 2.8 `Accordion`, `Disclosure`, `Toolbar`, `Tooltip` & Value Controls
- **Accordion / Disclosure**: wrap trigger button inside a semantic heading **`<h3><button type="button" aria-expanded="true|false" aria-controls="panel-1">...</button></h3>`** as the **sole child** of the heading; never put `aria-expanded` on the panel itself. `Enter`/`Space` toggles; optional `Down/Up/Home/End` moves across sibling accordion headers.
- **Toolbar**: `role="toolbar"` (`aria-label` / `aria-labelledby`) grouping `>= 3` buttons/toggles/menus into **1 `Tab` stop** with `Left/Right` roving focus (`Home/End` first/last). Skip disabled controls unless discoverability of *why* an action is unavailable matters, in which case keep the button focusable with `aria-disabled="true"`.
- **Tooltip**: `role="tooltip"` referenced via **`aria-describedby`** on the focusable trigger (`0` focusable elements inside a tooltip—if content needs links/buttons, build a `Popover` / `Dialog` instead). Show on **both** `:focus-visible` and pointer hover (with hoverable bridge gap per `WCAG 1.4.13` Content on Hover or Focus); `Escape` hides tooltip while keeping focus on trigger and **without** closing any parent modal.
- **Switch, Slider & Spinbutton**:
  - `role="switch"` (`aria-checked="true|false"` — never `"mixed"`): reserves toggle switches for **immediate live state changes** (use `<input type="checkbox">` inside deferred-submit forms).
  - `role="slider"` / `"spinbutton"`: declare `aria-valuemin`, `aria-valuemax`, `aria-valuenow`, and human-readable `aria-valuetext` whenever raw numbers lack units/context (e.g. `"3:30 PM"`, `"75% volume"`). Support `Right/Up` ($+1$ step), `Left/Down` ($-1$ step), `PageUp/PageDown` ($\pm 10\times$ step), and `Home/End` (`min`/`max`); on multi-thumb range sliders, each thumb is its own `Tab` stop with dynamically clamped bounds (`min_thumb <= max_thumb`).
