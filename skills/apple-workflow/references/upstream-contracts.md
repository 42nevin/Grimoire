# Upstream Contracts & Maintenance

Use **only** when auditing or updating `apple-workflow` itself (never during routine engineering tasks).

## Upstream inventory

| Plugin | Upstream repo | Subpath | Branch | Last audited | Last audited commit |
| --- | --- | --- | --- | --- | --- |
| `build-macos-apps` | `https://github.com/openai/plugins` | `plugins/build-macos-apps` | `main` | `2026-11-21` | `unverified` |
| `build-ios-apps` | `https://github.com/openai/plugins` | `plugins/build-ios-apps` | `main` | `2026-11-21` | `unverified` |
| `xcode-build-optimization` | `https://github.com/AvdLee/Xcode-Build-Optimization-Agent-Skill` | `skills` | `main` | `2026-11-21` | `unverified` |

## Depended-on contract surface

Excludes SwiftUI-only upstream skills; does not vendor upstream tutorials or tooling.

### `build-macos-apps`

- **Routed skill IDs**:
  - `build-macos-apps:window-management`
  - `build-macos-apps:appkit-interop`
  - `build-macos-apps:build-run-debug`
  - `build-macos-apps:swiftpm-macos`
  - `build-macos-apps:test-triage`
  - `build-macos-apps:signing-entitlements`
  - `build-macos-apps:packaging-notarization`
  - `build-macos-apps:telemetry`
- **Intentionally ignored upstream skills** (SwiftUI-only):
  - `build-macos-apps:swiftui-patterns`
  - `build-macos-apps:view-refactor`
  - `build-macos-apps:liquid-glass`

### `build-ios-apps`

- **Routed skill IDs**:
  - `build-ios-apps:ios-debugger-agent`
  - `build-ios-apps:ios-ettrace-performance`
  - `build-ios-apps:ios-memgraph-leaks`
  - `build-ios-apps:ios-app-intents`
- **Intentionally ignored upstream skills** (SwiftUI-only):
  - `build-ios-apps:swiftui-ui-patterns`
  - `build-ios-apps:swiftui-view-refactor`
  - `build-ios-apps:swiftui-liquid-glass`
  - `build-ios-apps:swiftui-performance-audit`
  - `build-ios-apps:ios-simulator-browser`
- **MCP dependency** (`.mcp.json`): `XcodeBuildMCP`

### `xcode-build-optimization`

- **Routed skill IDs** (explicit build-time optimization only):
  - `xcode-build-orchestrator`
  - `xcode-build-benchmark`
  - `xcode-compilation-analyzer`
  - `xcode-project-analyzer`
  - `spm-build-analysis`

## Audit triggers & procedure

Audit on upstream plugin updates, major Xcode/Swift/OS SDK releases, or routing/safeguard gaps:
1. Run `scripts/audit_upstream.py` against upstream `HEAD` and local plugin directories.
2. Classify `[NEW UPSTREAM]` skills into Routed, Ignored, or Dynamic discovery.
3. Prune safeguards fixed upstream; harden where upstream defaults conflict with local scope/deployment rules.
4. Smoke-check representative prompts (AppKit, signing, iOS simulator, memgraph/ETTrace, App Intents, `xctrace`, build-time opt, missing plugin).

```sh
python3 skills/apple-workflow/scripts/audit_upstream.py --check-remote
python3 skills/apple-workflow/scripts/audit_upstream.py \
  --build-macos-apps-dir "/path/to/build-macos-apps" \
  --build-ios-apps-dir "/path/to/build-ios-apps" \
  --xcode-build-opt-dir "/path/to/Xcode-Build-Optimization-Agent-Skill"
```
