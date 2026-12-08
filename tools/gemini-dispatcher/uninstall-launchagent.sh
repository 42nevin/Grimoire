#!/bin/bash
set -euo pipefail
label=com.grimoire.gemini-dispatcher
service="gui/$(id -u)/$label"
if /bin/launchctl print "$service" >/dev/null 2>&1; then /bin/launchctl bootout "$service"; fi
file="$HOME/Library/LaunchAgents/$label.plist"
if [[ -e $file ]]; then /bin/rm "$file"; fi
echo "Dispatcher stopped and login job removed. The signed app and permissions were not removed."
