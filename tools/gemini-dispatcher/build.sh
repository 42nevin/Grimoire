#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
identity=${SIGN_IDENTITY:-}
if [[ -z $identity ]]; then
  # Select by fingerprint; duplicate certificate names are allowed.
  identity=$(/usr/bin/security find-identity -v -p codesigning |
    awk '/"Apple Development:/ && !first {first=$2} END {print first}')
fi
if [[ -z $identity ]]; then
  echo "No usable Apple Development identity was listed. Inspect security find-identity -v -p codesigning in your login session, or set SIGN_IDENTITY explicitly." >&2
  exit 1
fi
if [[ $identity == - ]]; then
  echo "WARNING: explicitly selected ad-hoc signing; Accessibility approval may not survive a rebuild." >&2
fi
mkdir -p build
stage=$(mktemp -d "$PWD/build/.stage.XXXXXX")
trap 'rm -r "$stage"' EXIT
app="$stage/GeminiDispatcher.app"
mkdir -p "$app/Contents/MacOS"
cp Info.plist "$app/Contents/Info.plist"
/usr/bin/plutil -lint "$app/Contents/Info.plist" >&2
/usr/bin/swiftc -O -module-cache-path "$PWD/build/ModuleCache" Sources/*.swift -o "$app/Contents/MacOS/GeminiDispatcher"
/usr/bin/codesign --force --sign "$identity" --timestamp=none "$app"
/usr/bin/codesign --verify --strict --verbose=2 "$app"
if [[ -e build/GeminiDispatcher.app ]]; then mv build/GeminiDispatcher.app "$stage/previous"; fi
mv "$app" build/GeminiDispatcher.app
printf 'Built %s/build/GeminiDispatcher.app\n' "$PWD"
