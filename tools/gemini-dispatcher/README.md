# Background handoff dispatcher (macOS)

When an Intent agent leaves a tagged task, this helper finds it and opens a **new Gemini Task chat in the background**. It sends the note ID, not the note contents or credentials. The [stdio bridge](../../mcps/intent-bridge/README.md) owns the claim, writes, and review notification. The helper cannot claim or complete a note: it only polls `workspace.list` and `note.list`. Install it only for workspaces whose handoff authors and connected folders you trust.

## Build and check without touching Gemini

From the repository root, in **iTerm**, not an Intent terminal:

```sh
(cd mcps/intent-bridge && npm ci && npm run build)
cd tools/gemini-dispatcher
./test.sh
./test-package.sh
./build.sh
app="$PWD/build/GeminiDispatcher.app"
/usr/bin/codesign --verify --strict --verbose=2 "$app"
```

The build uses the system Swift compiler and the first valid **Apple Development** signing identity. To choose another certificate, run `security find-identity -v -p codesigning` and then `SIGN_IDENTITY='<certificate fingerprint>' ./build.sh`. Only for a disposable build, `SIGN_IDENTITY=- ./build.sh` explicitly opts into ad-hoc signing. Use the same team, identifier, and bundle path across rebuilds for a consistent macOS permission identity; the OS can still require approval again.

## Verify externally before enabling automatic dispatch

1. Prefer **Magpie Hub**: enable intent-bridge in Magpie Library for the `agy` hub. Gemini's existing `~/.gemini/config/mcp_config.json` should point to `http://127.0.0.1:3425/mcp/magpie/hub/agy`. Verify that `intent-bridge__claim_handoff` appears. This route avoids freezing a local tool schema in Gemini's SwiftData UI entries and avoids launching the child CLI inside Gemini's Seatbelt sandbox. Do not add a duplicate UI entry or start another HTTP service. Direct registration remains supported with bare tool names such as `claim_handoff`. Use one route for the entire claim.
   Connect the intended folder in Gemini and leave a Gemini window open. In **System Settings → Privacy & Security → Accessibility**, add the signed `GeminiDispatcher.app` built above. macOS notification permission is separate. Do not grant Intent, a shell, or a test runner extra permissions to make the probe pass.
2. In the same iTerm session, narrow the workspace first. Launch the bundle via Launch Services; do not start another copy while a job is installed. `-g` asks Launch Services not to foreground it. The explicit `--env` passes the allowlist to the app independently of iTerm's environment:

   ```sh
   export INTENT_BRIDGE_WORKSPACE_ALLOWLIST='<workspace-id>'
   app="$PWD/build/GeminiDispatcher.app"
   logdir=$(mktemp -d)
   run_dispatcher() {
     /usr/bin/open -n -g -W --stdout "$logdir/out" --stderr "$logdir/err" \
       --env "INTENT_BRIDGE_WORKSPACE_ALLOWLIST=$INTENT_BRIDGE_WORKSPACE_ALLOWLIST" \
       -a "$app" --args "$@"
     cat "$logdir/out" "$logdir/err"
   }
   run_dispatcher --probe
   run_dispatcher --dry-run --once
   ```

   Probe is read-only. Dry-run must not change Gemini, clipboard, or Intent. Check the selected note before enabling real dispatch. If using a nondefault daemon, set `INTENTD_BIN` and/or `INTENTD_DATA_DIR` for the service and pass them with additional `--env KEY=value` options when using `open`.
3. For the **first real send**, use an isolated allowlisted workspace or ensure only the intended smoke note is claimable. Reopen the desired task in Intent yourself and verify it is the dry-run selection. With another app frontmost, run:

   ```sh
   run_dispatcher --once
   ```

   Verify the frontmost app did not change; a **new Task-mode chat** in Gemini named the exact note; Intent shows one claim, one report and a review notification. If Gemini's UI is localized or identifiers changed, treat failure as a stop condition—not a reason to drive the keyboard. **Do not repeatedly run `--once`**: separate processes do not share the cooldown.

## Install or stop

```sh
# From tools/gemini-dispatcher, with the allowlist still exported:
./install-launchagent.sh --print-plist --max-in-progress 1  # preview only
./install-launchagent.sh --max-in-progress 1                # starts the job now
launchctl print "gui/$(id -u)/com.grimoire.gemini-dispatcher"
# Later, stop the process and remove its login registration:
./uninstall-launchagent.sh
```

The user LaunchAgent runs in the Aqua login session and points at the verified bundle **in place**. Install from a stable checkout; uninstall before moving or rebuilding it. Its plist snapshots only the supported daemon/allowlist environment, not your shell environment. Reinstall after changing the allowlist. To diagnose startup errors, inspect `~/Library/Logs/com.grimoire.gemini-dispatcher.log`.

## Operational boundaries

The default daemon scans every 5 seconds. Set `--poll-seconds N` (1–3600 seconds) and `--max-in-progress N` when invoking the helper or installing the job. A full paginated scan of allowed workspaces must succeed before a send is considered. Already dispatched, not-yet-claimed notes reserve capacity during cooldown.

- Normal dispatch uses Accessibility, never activation, pasting, synthetic keystrokes or AppleScript. It requires a Gemini window, an unlocked session, an empty or background Gemini composer, and available running-task capacity (default one). A frontmost draft defers a send. The helper checks Task mode and an enabled Submit button before pressing, then checks for a cleared composer. A cleared composer is **not** a claim receipt.
- Use `--notify-only --once` for an explicitly manual alternative: copy the worker instruction and deliver a local notification instead of using AX. This is the only mode intended to replace clipboard contents.
- Cooldown is local to one process: one retry per unchanged note revision after 60 seconds; persistent non-claim prompts an attention warning instead of further sends. Restarting clears this history. Run one dispatcher per login; the bridge's cross-process claim protects task writes even if two chats appear. A stalled `in_progress` task occupies capacity until a human resolves it or explicitly takes over an expired bridge lease.
