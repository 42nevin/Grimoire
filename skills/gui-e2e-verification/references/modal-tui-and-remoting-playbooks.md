# Native Modal, TUI Cell-Buffer & Split-Renderer Playbooks

## 1. Out-of-Process Native Modal Unblocking

| Host OS | Symptom | Separate-Process Inspection & Dismissal | Traps |
| --- | --- | --- | --- |
| **Windows** | HTTP/pipe/UIA hangs on `#32770` or locked desktop | P/Invoke `EnumWindows`/`EnumChildWindows` by target + child/crash PIDs; check `Microsoft Visual C++ Runtime Library` abort dialog first; drive via `BM_CLICK`, `WM_SETTEXT` (file `1148`, RGB `706–708`), `CB_SELECTSTRING` (font `1136–1138`), `WM_CLOSE` last | Polling blocked `/Controls`/UIA; clicking before capturing text/screenshot |
| **macOS** | Endpoint blocks on `NSOpenPanel`/`NSSavePanel`/`NSFontPanel`/`NSAlert`/restore | Isolated VM/runner: check `IOConsoleLocked`/`CGSSessionScreenIsLocked`; inspect `System Events` `entire contents` (+ `UserNotificationCenter`) and click exact path (`Don't Reopen`/`Cancel`). Intent/foreground-guarded hosts (`--isolated-macos`): authorized LCU (`mcp__cua_repl.js`) or signed `XCTest` only | Active-desktop `osascript` CU wrappers; hardcoded sheet depth; retrying after TCC denial (1-probe stop) |
| **Linux / Wayland** | Portal dialog outside app tree (GNOME `GlobalShortcuts`) | Inspect `gnome-control-center-global-shortcuts-provider` via AT-SPI (`Add`/`Cancel`); purge stale post-exit portals; fire global chord while **another** window holds focus | Editing portal DB to skip UI; treating registration/byte replay as compositor hotkey proof |

## 2. Evidence Boundaries Across UI & Terminal Layers

| Method | Proves | Remains `unverified` Unless Tested Directly |
| --- | --- | --- |
| **Core-only / synthetic IO** | Core dispatch & model state | Renderer forwarding, pointer capture, IME commit/cancel, OS responder routing |
| **PTY / ConPTY / SGR replay** | Decoder, cell math, wide-char clip, state | Physical chord delivery (Super vs Alt), terminal profile overrides, glyph/color paint |
| **Headless / engine stand-in** (Playwright WebKit, synthetic touch) | Engine layout, JS/Wasm worker lifecycle, RPC | Installed native Safari parity, physical touch / OS virtual keyboard |
| **Native window capture** (`DwmGetWindowAttribute`, `RecordArea`, `screencapture -x -o -l <id>`) | Final rendered frame + equal-size theme parity (pointer warped out) | Never derive click coords from PNG pixels or `GetDpiForWindow/96` on DPI-unaware GDI (use physical/logical bounds ratio) |

## 3. Split Core / Renderer & RPC Faults (Protocol-Scoped)

- **Takeover vs Wasm reload**: HTTP/pipe/native takeover attaches Renderer `N+1` to live Core—require intact state without re-clicking, prompt-free detach of stale Renderer `N`, and fresh OS shortcut labels (`Win`/`Command`/`Super`, never raw `osSuper`). Standalone Wasm reloads full Core + workers (`Reload` enabled only after exit `0` + worker death).
- **Disconnect vs `!Error` vs RPC host loss**:
  - *Local drop / 404 after takeover* → immediate prompt-free disconnected state (`OnLocalError`), never a Core fatal alert.
  - *Core `!Error`* → sent **before** close (counted per `clientId`), freezing fatal UI (`Dom.fatalError`/mask) rejecting `/IO` while accepting `!Exit`.
  - *RPC host loss* → test **idle-next-call** and **in-flight pre-ack** (HTTP long-poll ack timer armed only on nonempty payload, cleared on `/Request`; stdio `/Cli` kills real host descendant, not wrapper shell); verify `0` leaked processes/ports/dialogs.
  - *Loopback contract* → probe IPv4-bound MiniHTTP listeners on `127.0.0.1` while keeping `localhost` where Windows HTTP Host-header registration requires it.

## 4. Frame Harnesses, TUI Comparison Cards & Immutable SOPs

- **Frame-stepped unit tests (`OnNextIdleFrame`)**: re-find controls/UIA providers per frame with zero stale coordinates or slow mid-gesture snapshots; wrap blocking `ShowModal()` triggers in asynchronous main-thread queuing (`InvokeInMainThread`) so the frame returns before the modal loop blocks; ensure every scheduled frame changes visible UI (merge trailing assertion-only checks with `Close` or visible actions).
- **TUI legacy-first comparison & teardown**: compare the same build and input side by side on specified hosts; for **legacy input compatibility** specifically, test the host's legacy terminal first (`Terminal.app` / desktop VTE) and, when a chord fails (e.g., dropped `Super`), repeat the failing chord in Kitty **if supported** and record both results in a side-by-side comparison card inside the run's matrix card rather than overwriting the legacy failure. Verify normal in-app exit restores screen, cursor, colors, and persistent `termios`/console modes (including ConPTY, ignoring transient macOS `PENDIN`) via a subsequent shell command.
- **Immutable SOPs & live run cards**: prefer the repo's executable lane runner (`pass`/`fail`/`uncovered(<lane>)`) when present; otherwise keep SOP docs strictly read-only, copy the full Cartesian target × transport matrix into a per-run card (`TestMatrix_*.md`), update cells live (`running`, timestamp, `X`, `fixed`), and leave excluded rows blank with explicit provider-scoped reasons (never delete rows or generalize native-touch absence to browser/Wasm on the same OS).
