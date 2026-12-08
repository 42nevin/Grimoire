import Foundation

do {
  let env = ProcessInfo.processInfo.environment
  guard let home = env["HOME"] else { throw Failure("Set an isolated fixture HOME") }
  let policy = try DispatcherConfig.load(env, home: home)
  let reader = IntentReader(env, home: home, policy: policy)
  func describe(_ item: Item) -> [String: Any] {
    [
      "workspaceId": item.key.workspace, "noteId": item.key.note, "rev": item.key.rev,
      "status": item.status, "workspaceFolder": item.workspaceFolder as Any? ?? NSNull(),
    ]
  }
  let rows = try reader.snapshot()
  let response: [String: Any] = [
    "intentdBin": policy.intentdBin, "intentdDataDir": policy.intentdDataDir as Any? ?? NSNull(),
    "leaseDir": policy.leaseDir, "visible": rows.map(describe),
    "claimable": rows.filter(\.pending).map(describe),
  ]
  FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: response))
} catch {
  FileHandle.standardError.write(Data(("\(error)\n").utf8))
  exit(1)
}
