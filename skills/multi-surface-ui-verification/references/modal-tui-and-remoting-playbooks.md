# Native Modal, TUI Cell-Buffer, and Split-Renderer Verification Playbooks

On-demand lookup for `multi-surface-ui-verification`.

## 1. Out-of-Process Native Modal Unblocking by Platform

| Host OS | Symptom | Separate-Process Inspection & Dismissal | Traps to Avoid |
| --- | --- | --- | --- |
| **Windows** | App HTTP/pipe automation times out; UIA hangs on locked desktop or `#32770` modal | PowerShell P/Invoke `EnumWindows`/`EnumChildWindows` by target PID (plus child/crash-reporter PIDs); check `Microsoft Visual C++ Runtime Library` crash prompt immediately; drive via `BM_CLICK`, `WM_SETTEXT` (file id `1148`, RGB `706–708`), `CB_SELECTSTRING` (font `1136–1138`), or `WM_CLOSE` last | Polling blocked `/Controls` or UIA (queues orphaned responses that abort on close); blind first-button click before capturing diagnostic text/screenshot |
| **macOS** | App endpoint blocks on `NSOpenPanel`/`NSSavePanel`, `NSFontPanel`, `NSAlert`, or crash-reopen prompt | In isolated VM/runner sessions: check `IOConsoleLocked` / `CGSSessionScreenIsLocked` first; inspect `System Events` `entire contents of targetWindow` (plus `UserNotificationCenter` for Core Foundation prompts); click exact reported containment path (`Don't Reopen` / `Cancel`). On Intent hosts or foreground-guarded repos (`L0`/`L1u` default, `--isolated-macos`), drive via authorized LCU (`mcp__cua_repl.js`) or signed `XCTest` only | Running ad-hoc shell `osascript` CU wrappers on an active host desktop; assuming fixed sheet hierarchy across macOS releases; retrying after TCC Accessibility denial (`gui-e2e-verification` 1-probe stop governs) |
| **Linux / Wayland** | Desktop portal opens outside app tree (e.g., GNOME `GlobalShortcuts` consent) | Inspect active `gnome-control-center-global-shortcuts-provider` dialog via AT-SPI (`Add` / `Cancel`); clean up stale post-exit portal dialogs; trigger global chord while **another** desktop window owns focus | Mutating portal permission store to bypass UI; claiming registration ID or local byte replay proves compositor global-hotkey activation |

## 2. Evidence Separation Across UI & Terminal Layers

| Observation Method | What It Proves | What Must Remain `unverified` Unless Tested Directly |
| --- | --- | --- |
| **Core-only / synthetic protocol IO** | Core event dispatch & domain model transitions | Renderer forwarding, native/browser pointer capture, IME candidate commit/cancel, OS focus/responder routing |
| **PTY / ConPTY / CSI / SGR byte replay** | Terminal decoder, cell-layout math, wide-char clipping, app state | Physical terminal key/chord delivery (Super vs Alt), profile overrides, font/color rendering |
| **Headless / engine stand-in** (e.g., Playwright WebKit, DOM-synthetic touch) | Engine layout, JS/Wasm worker lifecycle, protocol round-trips | Installed native Safari behavior, physical touch hardware / OS software keyboard display |
| **Window / DWM / ScreenCast capture** (`DwmGetWindowAttribute`, `RecordArea`, `screencapture -x -o -l <cgWindowId>`) | Final native frame + theme/pixel rendering (pointer warped outside, equal dimensions across theme set) | Do not derive TUI/GUI click coordinates from saved PNG pixels or unverified DPI scale (`GetDpiForWindow/96` lies on DPI-unaware GDI; derive scale from physical-vs-logical bounds) |

## 3. Split Core / Renderer & RPC Fault Matrix

These payloads, routes and exit states apply to the matching protocol. For other transports use their declared equivalents.

- **Renderer takeover vs Wasm reload**: HTTP/pipe/native takeover connects Renderer `N+1` to a live Core—require surviving app state (without re-clicking), stale Renderer `N` detached cleanly without retry loops or fatal prompts, and fresh canonical OS shortcut labels (`Win` / `Command` / `Super`, never raw `osSuper`) re-tested on Renderer `N+1`. Self-contained Wasm pages restart the full Core + worker set (`Reload` disabled during startup, active run, canceled exit, and fatal state; enabled only after exit `0` and worker termination).
- **Disconnect vs Core-authored `!Error` vs RPC host loss**:
  - *Local transport drop / HTTP 404 after replacement*: promote to channel disconnect immediately (`OnLocalError`), enter prompt-free disconnected state—never show a Core fatal alert.
  - *Core-authored `!Error`*: broadcast `!Error` **before** closing transport; count per recipient `clientId`; require retained fatal UI (`Dom.fatalError` / browser error mask) rejecting ordinary `/IO` synchronously while accepting exact `!Exit`.
  - *Accepted RPC host loss*: test both **idle-next-call** and **in-flight pre-acknowledgement** loss (arming HTTP long-poll ack deadline only on nonempty server payload delivery, cleared by replacement `/Request` poll; stdio `/Cli` observes child EOF directly—kill the actual host descendant, not just an intermediate shell). Verify bounded release and zero surviving processes/listeners/dialogs.
