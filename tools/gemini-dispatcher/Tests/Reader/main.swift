import Foundation

let fixture = CommandLine.arguments[1]
let home = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
defer { try? FileManager.default.removeItem(at: home) }
let folder = home.appendingPathComponent(".config/intent-bridge")
try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
let path = folder.appendingPathComponent("config.json")
let trace = home.appendingPathComponent("rpc.log")
let binding = home.appendingPathComponent("data & fixture").path
let lease = home.appendingPathComponent("leases").path
let env = [
  "INTENTD_BIN": "/wrong/bin", "INTENTD_DATA_DIR": "/wrong/data",
  "INTENT_BRIDGE_CONFIG_PATH": "/wrong/config",
  "FIXTURE_SECRET": "must-not-be-forwarded",
]

func configure(_ scope: [String: Any]) throws -> DispatcherConfig {
  let json: [String: Any] = ["schemaVersion": 1, "workspaceScope": scope,
    "intentdBin": fixture, "intentdDataDir": binding, "leaseDir": lease]
  try JSONSerialization.data(withJSONObject: json).write(to: path)
  precondition(chmod(path.path, 0o600) == 0)
  return try DispatcherConfig.load(env, home: home.path)
}

let policy = try configure(["mode": "allowlist", "workspaceIds": ["allowed"]])
precondition(policy.intentdBin == fixture && policy.intentdDataDir == binding && policy.leaseDir == lease)
let reader = IntentReader(env, home: home.path, policy: policy)
let rows = try reader.snapshot()
precondition(rows.count == 2 && rows[0].key.note == "pick" && rows[0].key.rev == 2
  && rows[0].workspaceFolder == "/example/checkout" && rows[0].pending
  && rows[1].status == "in_progress" && !rows[1].pending)
let before = try Data(contentsOf: trace)
let emptyPolicy = try configure(["mode": "allowlist", "workspaceIds": []])
do {
  _ = try reader.snapshot()
  preconditionFailure("reader reused old scope")
} catch let error as Failure {
  precondition(error.description.hasPrefix("CONFIG_RESTART_REQUIRED:"))
}
let after = try Data(contentsOf: trace)
precondition(after == before, "removed workspace must be fenced before any new daemon RPC")
let empty = try IntentReader(env, home: home.path, policy: emptyPolicy).snapshot()
precondition(empty.isEmpty)
let unrestricted = try configure(["mode": "unrestricted"])
let all = try IntentReader(env, home: home.path, policy: unrestricted).snapshot()
precondition(all.count == 3 && all.first?.key.workspace == "not-allowed"
  && all.first?.workspaceFolder == "/example/plain folder")
let active = IntentReader(env, home: home.path, policy: unrestricted)
let originalTrace = try Data(contentsOf: trace)
var changed = try JSONSerialization.jsonObject(with: Data(contentsOf: path)) as! [String: Any]
changed["leaseDir"] = home.appendingPathComponent("other-lease").path
try JSONSerialization.data(withJSONObject: changed).write(to: path)
do {
  _ = try active.snapshot()
  preconditionFailure("reader reused old lease binding")
} catch let error as Failure {
  precondition(error.description.hasPrefix("CONFIG_RESTART_REQUIRED:"))
}
let finalTrace = try Data(contentsOf: trace)
precondition(finalTrace == originalTrace, "changed lease binding must prevent any new daemon RPC")
try Data("invalid policy".utf8).write(to: path)
do {
  _ = try active.snapshot()
  preconditionFailure("reader ignored invalid canonical policy")
} catch let error as Failure {
  precondition(error.description.hasPrefix("CONFIG_INVALID_OR_MISSING:"))
}
let invalidTrace = try Data(contentsOf: trace)
precondition(invalidTrace == originalTrace, "invalid policy must prevent any new daemon RPC")
print("Read-only paginated adapter: shared scope, canonical folders, bindings, drift and status checks passed.")
