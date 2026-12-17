# Upstream Contracts & Maintenance

Use **only** when auditing or updating `apple-workflow` itself.

| Plugin | Upstream repo | Subpath | Branch | Last audited | Commit |
| --- | --- | --- | --- | --- | --- |
| `build-macos-apps` | `https://github.com/openai/plugins` | `plugins/build-macos-apps` | `main` | `2026-11-21` | `unverified` |
| `build-ios-apps` | `https://github.com/openai/plugins` | `plugins/build-ios-apps` | `main` | `2026-11-21` | `unverified` |
| `xcode-build-optimization` | `https://github.com/AvdLee/Xcode-Build-Optimization-Agent-Skill` | `skills` | `main` | `2026-11-21` | `unverified` |

## Contract Surface (Excludes SwiftUI-Only Upstream Skills)

- **`build-macos-apps`**:
  - *Routed*: `build-macos-apps:window-management`, `build-macos-apps:appkit-interop`, `build-macos-apps:build-run-debug`, `build-macos-apps:swiftpm-macos`, `build-macos-apps:test-triage`, `build-macos-apps:signing-entitlements`, `build-macos-apps:packaging-notarization`, `build-macos-apps:telemetry`
  - *Ignored (SwiftUI-only)*: `build-macos-apps:swiftui-patterns`, `build-macos-apps:view-refactor`, `build-macos-apps:liquid-glass`
- **`build-ios-apps`** (MCP dep: `XcodeBuildMCP`):
  - *Routed*: `build-ios-apps:ios-debugger-agent`, `build-ios-apps:ios-ettrace-performance`, `build-ios-apps:ios-memgraph-leaks`, `build-ios-apps:ios-app-intents`
  - *Ignored*: `build-ios-apps:swiftui-ui-patterns`, `build-ios-apps:swiftui-view-refactor`, `build-ios-apps:swiftui-liquid-glass`, `build-ios-apps:swiftui-performance-audit`, `build-ios-apps:ios-simulator-browser`
- **`xcode-build-optimization`** (explicit build-speed tuning only): `xcode-build-orchestrator`, `xcode-build-benchmark`, `xcode-compilation-analyzer`, `xcode-project-analyzer`, `spm-build-analysis`

## Audit Procedure

On plugin updates, major Xcode/Swift/SDK releases, or routing gaps: (1) run `scripts/audit_upstream.py` against upstream `HEAD` + local plugins; (2) classify `[NEW UPSTREAM]` into Routed / Ignored / Dynamic; (3) prune fixed safeguards and harden conflicting defaults; (4) smoke-check AppKit, signing, iOS simulator, memgraph/ETTrace, App Intents, `xctrace`, build-opt, and missing-plugin fallback.

```sh
python3 skills/apple-workflow/scripts/audit_upstream.py --check-remote
python3 skills/apple-workflow/scripts/audit_upstream.py --build-macos-apps-dir "/path/to/build-macos-apps" --build-ios-apps-dir "/path/to/build-ios-apps" --xcode-build-opt-dir "/path/to/Xcode-Build-Optimization-Agent-Skill"
```
