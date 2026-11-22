# Upstream Contracts & Maintenance

Use this reference only when auditing, updating, or iterating on
`apple-workflow` itself—not during ordinary engineering tasks.

## Upstream inventory

| Plugin | Upstream repo | Subpath | Branch | Last audited | Last audited commit |
| --- | --- | --- | --- | --- | --- |
| `build-macos-apps` | `https://github.com/openai/plugins` | `plugins/build-macos-apps` | `main` | `2026-11-21` | `unverified` |
| `build-ios-apps` | `https://github.com/openai/plugins` | `plugins/build-ios-apps` | `main` | `2026-11-21` | `unverified` |
| `xcode-build-optimization` | `https://github.com/AvdLee/Xcode-Build-Optimization-Agent-Skill` | `skills` | `main` | `2026-11-21` | `unverified` |

Update **Last audited** and **Last audited commit** after running an audit
against the installed plugin versions and upstream `HEAD`.

## Depended-on contract surface

`apple-workflow` intentionally avoids vendoring upstream tutorials or scripts,
and intentionally excludes SwiftUI-only upstream skills.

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
- **MCP dependency** (`.mcp.json`):
  - `XcodeBuildMCP` (used by simulator build/run/debug workflows such as `ios-debugger-agent`)

### `xcode-build-optimization`

- **Routed skill IDs** (explicit build-time optimization requests only):
  - `xcode-build-orchestrator`
  - `xcode-build-benchmark`
  - `xcode-compilation-analyzer`
  - `xcode-project-analyzer`
  - `spm-build-analysis`

## Audit triggers

Run an audit when any of the following occurs:

1. An installed upstream plugin updates (new skills, renamed skills, MCP changes, or script changes).
2. A major Apple release lands (WWDC beta / GM Xcode, new Swift language mode, new OS SDKs).
3. A real session exposes a routing mistake, plugin conflict, or safeguard gap.

## Audit checklist

1. **Contract check**: Run `scripts/audit_upstream.py` against upstream `HEAD`
   and your installed plugin directories to verify every routed skill ID and
   MCP configuration still matches.
2. **Overlap and gap check**: Review any `[NEW UPSTREAM]` skills reported by
   `audit_upstream.py` and decide whether each belongs in **Routed**,
   **Intentionally ignored**, or *Dynamic discovery*.
3. **Safeguard pruning vs. hardening**:
   - Prune a local safeguard if upstream fixed the issue natively.
   - Tighten or add a local safeguard if upstream adds opinionated defaults that
     conflict with local scope or deployment-target rules.
4. **Routing smoke check**: Spot-check representative prompts (macOS windowing,
   AppKit responder/menus, signing/notarization, iOS simulator debugging, iOS
   memgraph/ETTrace, App Intents, `xctrace` profiling, explicit build-time
   optimization, missing plugin) to confirm single-workflow selection without
   over-loading references.

## Running the audit script

```sh
# Check upstream HEAD commits against this file (requires network):
python3 skills/apple-workflow/scripts/audit_upstream.py --check-remote

# Verify local installed plugin directories against the contract above:
python3 skills/apple-workflow/scripts/audit_upstream.py \
  --build-macos-apps-dir "/path/to/installed/build-macos-apps" \
  --build-ios-apps-dir "/path/to/installed/build-ios-apps" \
  --xcode-build-opt-dir "/path/to/installed/Xcode-Build-Optimization-Agent-Skill"
```

## Iteration rules

- **Change `apple-workflow`** when routing picked the wrong skill, two plugins
  conflicted, a new Apple-ecosystem plugin is installed, or a cross-cutting
  safeguard (scope, availability, evidence, signing) failed.
- **Contribute upstream** when an upstream tutorial or bundled tool has a bug;
  avoid permanently patching around upstream bugs in router prose.
- **Create a local specialized skill** only for domains with no strong upstream
  plugin that require reusable scripts or deep references beyond short
  safeguards.
