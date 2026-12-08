#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build
tmp=$(mktemp -d "$PWD/build/.tests.XXXXXX")
trap 'rm -r "$tmp"' EXIT
/usr/bin/swiftc -module-cache-path "$PWD/build/ModuleCache" Sources/Policy.swift Tests/main.swift -o "$tmp/test"
"$tmp/test"
/usr/bin/swiftc -module-cache-path "$PWD/build/ModuleCache" Sources/{Policy,Daemon}.swift Tests/Reader/main.swift -o "$tmp/reader"
"$tmp/reader" "$PWD/Tests/fixture-intentd.sh"
