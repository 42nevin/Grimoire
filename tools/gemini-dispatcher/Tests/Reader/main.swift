import Foundation

let fixture = CommandLine.arguments[1]
let scoped = IntentReader([
  "INTENTD_BIN": fixture, "INTENT_BRIDGE_WORKSPACE_ALLOWLIST": "allowed",
  "FIXTURE_SECRET": "not-a-credential",
])
let rows = try scoped.snapshot()
precondition(
  rows.count == 2 && rows[0].key.note == "pick" && rows[0].key.rev == 2
    && rows[1].status == "in_progress")
let empty = try IntentReader(["INTENTD_BIN": fixture, "INTENT_BRIDGE_WORKSPACE_ALLOWLIST": ""])
  .snapshot()
precondition(empty.isEmpty)
print("Read-only paginated CLI adapter, allowlist, environment, revision and status checks passed.")
