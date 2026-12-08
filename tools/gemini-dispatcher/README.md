# Background handoff dispatcher (macOS)

When an Intent agent leaves a tagged task, this helper finds it and prepares a worker instruction. It names the note and workspace folder, not the note contents or credentials. The [stdio bridge](../../mcps/intent-bridge/README.md) owns the claim, writes, and review notification. The helper only polls `workspace.list` and `note.list`. **Send remains manual.** Use it only for workspaces whose handoff authors and connected folders you trust.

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

## Configure and verify without sending

1. Prefer **Magpie Hub**: enable intent-bridge in Magpie Library for the `agy` hub. Gemini's existing `~/.gemini/config/mcp_config.json` should point to `http://127.0.0.1:3425/mcp/magpie/hub/agy`. Verify that `intent-bridge__claim_handoff` appears. This route avoids freezing a local tool schema in Gemini's SwiftData UI entries and avoids launching the child CLI inside Gemini's Seatbelt sandbox. Do not add a duplicate UI entry or start another HTTP service. Direct registration remains supported with bare tool names such as `claim_handoff`. Use one route for the entire claim.
   Connect the intended folder in Gemini and leave a Gemini window open. In **System Settings → Privacy & Security → Accessibility**, add the signed `GeminiDispatcher.app` built above. macOS notification permission is separate. Do not grant Intent, a shell, or a test runner extra permissions to make the probe pass.
2. Configure the shared policy before launching. Create or update `~/.config/intent-bridge/config.json` as a regular, non-symlink file with mode `0600`; do not overwrite a working bridge policy:

   ```json
   {
     "schemaVersion": 1,
     "workspaceScope": { "mode": "allowlist", "workspaceIds": ["<workspace-id>"] }
   }
   ```

   Use a restrictive umask (`umask 077`) when creating the file and set its mode with `chmod 600 ~/.config/intent-bridge/config.json`. An empty allowlist matches nothing; `{"mode":"unrestricted"}` explicitly allows all active workspaces. For a nondefault daemon or lease location, set the optional absolute `intentdBin`, `intentdDataDir`, or `leaseDir` in the same file. Remove any stale `INTENT_BRIDGE_WORKSPACE_ALLOWLIST` variable from your shell and launch environment; even an empty value causes refusal. Do not pass policy via `open --env`.
3. Launch the signed bundle from iTerm. Stop any installed job first; a concurrent invocation fails rather than sharing the writer lock.

   ```sh
   app="$PWD/build/GeminiDispatcher.app"
   logdir=$(mktemp -d)
   run_dispatcher() {
     /usr/bin/open -n -g -W --stdout "$logdir/out" --stderr "$logdir/err" \
       -a "$app" --args "$@"
     cat "$logdir/out" "$logdir/err"
   }
   run_dispatcher --probe
   run_dispatcher --dry-run --once
   ```

   Probe checks Intent and Gemini accessibility without changing either app. Dry-run checks the selection without contacting Gemini or touching the clipboard. Neither sends; both may initialize or recover local dispatcher state. To hand off manually, run `run_dispatcher --notify-only --once`, connect the matching folder in a Gemini Task chat, paste the instruction, and send it yourself. The prompt's `workspaceFolder` scopes instructions, not OS access. Unattended Send remains gated on the later owner-run iTerm `--probe-folders` check and Wave 3 approval; this version does not provide it.

## Install or stop

```sh
# From tools/gemini-dispatcher, after building and configuring the shared policy:
./install-launchagent.sh --print-plist --max-in-progress 1  # preview only
./install-launchagent.sh --max-in-progress 1                # starts the job now
launchctl print "gui/$(id -u)/com.grimoire.gemini-dispatcher"
# Later, stop the process and remove its login registration:
./uninstall-launchagent.sh
```

The user LaunchAgent runs in the Aqua login session and points at the verified bundle **in place**. Install from a stable checkout; uninstall before moving or rebuilding it. Preview and install validate the same canonical policy as the dispatcher; the plist does not store daemon or workspace overrides. Reinstall a legacy job to replace its old plist. After changing effective policy or bindings, restart the dispatcher and bridge callers; they refuse to use the old policy. To diagnose startup errors, inspect `~/Library/Logs/com.grimoire.gemini-dispatcher.log`.

## Operational boundaries

The default poll interval is 5 seconds. Set `--poll-seconds N` (1–3600 seconds) and `--max-in-progress N` when invoking the helper or installing the job. It only considers a handoff after a full scan under current policy. A stalled `in_progress` task occupies capacity until a human resolves it or takes over an expired bridge lease.

- Only `--notify-only` replaces the clipboard. Copying a prompt is not counted as a Send or a claim.
- A single writer holds an exclusive `flock` on `dispatcher.lock` in `~/Library/Application Support/gemini-dispatcher/`. That directory also holds atomic, mode-`0600` `state.json` with UTC timestamps. A corrupt or unwritable state file stops dispatch; restarting keeps the saved history.
- The accounting layer records intent before a Send could run. If it cannot prove whether the Send happened, it fences that task revision and warns once rather than sending again. A confirmed Send is also not retried and becomes eligible for one warning after 120 seconds if still unclaimed. Only proof that no press occurred permits retry. Composer clearing is not an Intent claim receipt.
