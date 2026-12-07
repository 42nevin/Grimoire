# Upstream Contracts & Maintenance

Use **only** when auditing or updating `apple-workflow` itself (never during routine engineering tasks).

## Upstream Inventory

| Plugin | Upstream repo | Subpath | Branch | Last audited | Commit |
| --- | --- | --- | --- | --- | --- |
| `build-macos-apps` | `https://github.com/openai/plugins` | `plugins/build-macos-apps` | `main` | `2026-11-21` | `unverified` |
| `build-ios-apps` | `https://github.com/openai/plugins` | `plugins/build-ios-apps` | `main` | `2026-11-21` | `unverified` |
| `xcode-build-optimization` | `https://github.com/AvdLee/Xcode-Build-Optimization-Agent-Skill` | `skills` | `main` | `2026-11-21` | `unverified` |

## Contract Surface (Excludes SwiftUI-Only Upstream Skills)

- **`build-macos-apps`**:
  - Routed: `window-management`, `appkit-interop`, `build-run-debug`, `swiftpm-macos`, `test-triage`, `signing-entitlements`, `packaging-notarization`, `telemetry` (`build-macos-apps:<id>`).
  - Ignored (SwiftUI-only): `swiftui-patterns`, `view-refactor`, `liquid-glass`.
- **`build-ios-apps`** (MCP dep: `XcodeBuildMCP` in `.mcp.json`):
  - Routed: `ios-debugger-agent`, `ios-ettrace-performance`, `ios-memgraph-leaks`, `ios-app-intents` (`build-ios-apps:<id>`).
  - Ignored (SwiftUI-only): `swiftui-ui-patterns`, `swiftui-view-refactor`, `swiftui-liquid-glass`, `swiftui-performance-audit`, `ios-simulator-browser`.
- **`xcode-build-optimization`** (explicit build-time optimization only):
  - Routed: `xcode-build-orchestrator`, `xcode-build-benchmark`, `xcode-compilation-analyzer`, `xcode-project-analyzer`, `spm-build-analysis`.

## Audit Triggers & Procedure

Audit on: (1) upstream plugin updates, (2) major Xcode/Swift/OS SDK releases, or (3) routing mistakes/safeguard gaps.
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
