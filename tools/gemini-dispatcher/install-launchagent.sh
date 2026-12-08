#!/bin/bash
# Register this signed bundle in place. Moving the checkout requires reinstalling the plist.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
app="$(pwd -P)/build/GeminiDispatcher.app"
exe="$app/Contents/MacOS/GeminiDispatcher"
label=com.grimoire.gemini-dispatcher
preview=false
if [[ ${1:-} == --print-plist ]]; then preview=true; shift; fi
args=()
while [[ $# -gt 0 ]]; do
  case $1 in
    --notify-only|--dry-run) args+=("$1"); shift;;
    --max-in-progress|--poll-seconds) [[ ${2:-} =~ ^[1-9][0-9]*$ ]] || exit 2; args+=("$1" "$2"); shift 2;;
    *) echo "Unsupported service option: $1" >&2; exit 2;;
  esac
done
if ! "$preview"; then /usr/bin/codesign --verify --strict "$app"; fi
if [[ ! -x $exe ]]; then
  echo "Build GeminiDispatcher before validating or installing its LaunchAgent." >&2
  exit 1
fi
"$exe" --validate-config
tmp=$(mktemp -d)
trap 'rm -r "$tmp"' EXIT
f="$tmp/agent.plist"
p=/usr/bin/plutil
"$p" -create xml1 "$f"
"$p" -insert Label -string "$label" "$f"
"$p" -insert ProgramArguments -array "$f"
"$p" -insert ProgramArguments.0 -string "$exe" "$f"
i=1
for arg in "${args[@]+"${args[@]}"}"; do
  "$p" -insert "ProgramArguments.$i" -string "$arg" "$f"
  i=$((i+1))
done
"$p" -insert RunAtLoad -bool true "$f"
"$p" -insert KeepAlive -dictionary "$f"
"$p" -insert KeepAlive.SuccessfulExit -bool false "$f"
"$p" -insert ThrottleInterval -integer 60 "$f"
"$p" -insert LimitLoadToSessionType -string Aqua "$f"
"$p" -insert StandardErrorPath -string "$HOME/Library/Logs/$label.log" "$f"
"$p" -lint "$f" >/dev/null
if "$preview"; then cat "$f"; exit; fi
domain="gui/$(id -u)"
dst="$HOME/Library/LaunchAgents/$label.plist"
mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
if /bin/launchctl print "$domain/$label" >/dev/null 2>&1; then /bin/launchctl bootout "$domain/$label"; fi
/usr/bin/install -m 600 "$f" "$dst"
/bin/launchctl bootstrap "$domain" "$dst"
echo "Started $label in your Aqua session using $app"
