#!/bin/bash
# Exercise the real startup validator and plist renderer without installing a service.
set -euo pipefail
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -r "$tmp"' EXIT
export HOME="$tmp/home"
unset INTENT_BRIDGE_WORKSPACE_ALLOWLIST INTENTD_BIN INTENTD_DATA_DIR INTENT_BRIDGE_CONFIG_PATH
exe="$tmp/build/GeminiDispatcher.app/Contents/MacOS/GeminiDispatcher"
mkdir -p "$(dirname "$exe")" "$HOME/.config/intent-bridge"
cp install-launchagent.sh "$tmp/install-launchagent.sh"
/usr/bin/swiftc -module-cache-path "$tmp/ModuleCache" Sources/*.swift -o "$exe"
config="$HOME/.config/intent-bridge/config.json"
p=/usr/bin/plutil
"$p" -create xml1 "$config"
"$p" -insert schemaVersion -integer 1 "$config"
"$p" -insert workspaceScope -json '{"mode":"allowlist","workspaceIds":["allowed"]}' "$config"
"$p" -insert intentdBin -string "$PWD/Tests/fixture-intentd.sh" "$config"
"$p" -insert intentdDataDir -string "$HOME/data & fixture" "$config"
"$p" -convert json "$config"
chmod 600 "$config"

preview() { bash "$tmp/install-launchagent.sh" --print-plist --notify-only; }
refuses() {
  local code=$1; shift
  if "$@" >"$tmp/out" 2>"$tmp/err"; then
    echo "Expected $code from $*" >&2
    return 1
  fi
  [[ ! -s "$tmp/out" ]]
  grep -q "^$code:" "$tmp/err"
}

INTENTD_BIN=/wrong/bin INTENTD_DATA_DIR='/wrong/data & old' INTENT_BRIDGE_CONFIG_PATH=/wrong/policy \
  preview >"$tmp/agent.plist"
"$p" -lint "$tmp/agent.plist"
[[ $("$p" -extract LimitLoadToSessionType raw "$tmp/agent.plist") == Aqua ]]
program=$("$p" -extract ProgramArguments.0 raw "$tmp/agent.plist")
[[ $program == */GeminiDispatcher.app/Contents/MacOS/GeminiDispatcher && $program -ef $exe ]]
[[ $("$p" -extract ProgramArguments.1 raw "$tmp/agent.plist") == --notify-only ]]
for key in INTENT_BRIDGE_WORKSPACE_ALLOWLIST INTENTD_BIN INTENTD_DATA_DIR INTENT_BRIDGE_CONFIG_PATH; do
  if "$p" -extract "EnvironmentVariables.$key" raw "$tmp/agent.plist" >/dev/null 2>&1; then
    echo "LaunchAgent forwarded stale $key" >&2
    exit 1
  fi
done
[[ ! -e "$HOME/Library" && ! -e "$HOME/rpc.log" ]]

"$program" --dry-run --once --max-in-progress 2 2>"$tmp/dry-run"
grep -Fxq "Eligible handoff: note pick, revision 2, workspace allowed." "$tmp/dry-run"
cp "$HOME/rpc.log" "$tmp/canonical-rpc.log"
for legacy in '' 'allowed,old'; do
  INTENT_BRIDGE_WORKSPACE_ALLOWLIST="$legacy" refuses CONFIG_LEGACY_ENV_FORBIDDEN preview
  INTENT_BRIDGE_WORKSPACE_ALLOWLIST="$legacy" refuses CONFIG_LEGACY_ENV_FORBIDDEN "$program" --probe
  INTENT_BRIDGE_WORKSPACE_ALLOWLIST="$legacy" refuses CONFIG_LEGACY_ENV_FORBIDDEN "$program" --dry-run --once
done

state_dir="$HOME/Library/Application Support/gemini-dispatcher"
# Hold the real lock from a separate process while the shipped --once entry point starts.
refuses DISPATCHER_BUSY /usr/bin/perl -MFcntl=:flock -e '
  open(my $lock, "+<", shift @ARGV) or die "open dispatcher.lock: $!";
  flock($lock, LOCK_EX | LOCK_NB) or die "hold dispatcher.lock: $!";
  my $status = system { $ARGV[0] } @ARGV;
  die "dispatcher did not exit normally" if $status < 0 || $status & 127;
  exit($status >> 8);
' "$state_dir/dispatcher.lock" "$program" --dry-run --once
state="$state_dir/state.json"
printf 'broken\n' >"$state"
# A valid policy lets the real probe reach state startup, but this fixture fences it before any GUI.
refuses DISPATCHER_STATE_INVALID "$program" --probe

mv "$config" "$tmp/valid.json"
refuses CONFIG_INVALID_OR_MISSING preview
ln -s "$tmp/valid.json" "$config"
refuses CONFIG_INVALID_OR_MISSING preview
unlink "$config"
cp "$tmp/valid.json" "$config"
chmod 640 "$config"
refuses CONFIG_INVALID_OR_MISSING preview
chmod 600 "$config"
printf '{"schemaVersion":1,"workspaceScope":' >"$config"
refuses CONFIG_INVALID_OR_MISSING preview
cmp -s "$HOME/rpc.log" "$tmp/canonical-rpc.log"
[[ ! -e "$HOME/Library/LaunchAgents" ]]
echo "LaunchAgent preview and no-Send startup checks passed (no service installed)."
