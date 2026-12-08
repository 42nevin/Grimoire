#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -r "$tmp"' EXIT
swift() { /usr/bin/swiftc -module-cache-path "$tmp/ModuleCache" "$@"; }
swift Sources/{Policy,Config,StateStore}.swift Tests/main.swift -o "$tmp/test"
"$tmp/test"
swift Sources/{Policy,Config,Daemon}.swift Tests/Reader/main.swift -o "$tmp/reader"
"$tmp/reader" "$PWD/Tests/fixture-intentd.sh"
swift Sources/{Policy,Config,StateStore}.swift Tests/Durable/main.swift -o "$tmp/durable"
"$tmp/durable"
swift -D DISPATCHER_TEST Sources/*.swift Tests/FolderProbe/Witness.swift Tests/IsolatedProbe/IsolationWitness.swift -o "$tmp/folder-probe"
"$tmp/folder-probe"
bash Tests/IsolatedProbe/snapshot-failure.sh
