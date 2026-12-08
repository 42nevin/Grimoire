#!/bin/bash
# Generate the launch configuration without loading a service or touching the user's Library.
set -euo pipefail
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -r "$tmp"' EXIT
INTENT_BRIDGE_WORKSPACE_ALLOWLIST='one,two' INTENTD_DATA_DIR='/path/with & spaces' \
  bash install-launchagent.sh --print-plist --notify-only > "$tmp/agent.plist"
p=/usr/bin/plutil
"$p" -lint "$tmp/agent.plist"
[[ $("$p" -extract LimitLoadToSessionType raw "$tmp/agent.plist") == Aqua ]]
[[ $("$p" -extract ProgramArguments.0 raw "$tmp/agent.plist") == */GeminiDispatcher.app/Contents/MacOS/GeminiDispatcher ]]
[[ $("$p" -extract ProgramArguments.1 raw "$tmp/agent.plist") == --notify-only ]]
[[ $("$p" -extract EnvironmentVariables.INTENTD_DATA_DIR raw "$tmp/agent.plist") == '/path/with & spaces' ]]
[[ $("$p" -extract EnvironmentVariables.INTENT_BRIDGE_WORKSPACE_ALLOWLIST raw "$tmp/agent.plist") == 'one,two' ]]
echo "LaunchAgent packaging checks passed (not installed)."
