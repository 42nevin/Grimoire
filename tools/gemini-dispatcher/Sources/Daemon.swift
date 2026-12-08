import Foundation

private struct Workspace: Decodable {
  let id: String
  let archived: Bool?
  let status: String?
  let worktreePath, repositoryPath: String?

  var workspaceFolder: String? {
    [worktreePath, repositoryPath].compactMap { $0.map(trimPolicyWhitespace) }.first { !$0.isEmpty }
  }
}
private struct Note: Decodable {
  struct Metadata: Decodable {
    struct Task: Decodable { let status: String? }
    let task: Task?
  }
  let id, workspaceId: String
  let rev: Int?
  let tags: [String]?
  let isArchived: Bool?
  let metadata: Metadata?
  let updatedAt: String?
}
private struct Workspaces: Decodable {
  let workspaces: [Workspace]
  let nextToken: String?
}
private struct Notes: Decodable {
  let notes: [Note]
  let nextToken: String?
}

struct IntentReader {
  private enum Method: String {
    case workspaces = "workspace.list"
    case notes = "note.list"
  }
  private let policy: DispatcherConfig
  private let parent: [String: String]
  private let home: String
  private let env: [String: String]

  init(_ parent: [String: String], home: String, policy: DispatcherConfig) {
    self.parent = parent
    self.home = home
    self.policy = policy
    var child = parent.filter { ["HOME", "TMPDIR", "USER", "LOGNAME", "PATH"].contains($0.key) }
    child["HOME"] = home
    child["INTENTD_DATA_DIR"] = policy.intentdDataDir
    env = child
  }

  private func call<T: Decodable>(_ method: Method, _ params: [String: Any]) throws -> T {
    let child = Process()
    let pipe = Pipe()
    try policy.assertCurrent(parent, home: home)
    child.executableURL = URL(fileURLWithPath: policy.intentdBin)
    child.arguments = [
      "call", method.rawValue, "--params",
      String(decoding: try JSONSerialization.data(withJSONObject: params), as: UTF8.self),
    ]
    child.environment = env
    child.standardOutput = pipe
    child.standardError = FileHandle.nullDevice
    child.standardInput = FileHandle.nullDevice
    try child.run()
    let timer = DispatchWorkItem { if child.isRunning { kill(child.processIdentifier, SIGKILL) } }
    DispatchQueue.global().asyncAfter(deadline: .now() + 15, execute: timer)
    defer {
      timer.cancel()
      if child.isRunning { child.waitUntilExit() }
    }
    var data = Data()
    while let chunk = try pipe.fileHandleForReading.read(upToCount: 65536), !chunk.isEmpty {
      guard data.count + chunk.count <= 4 * 1024 * 1024 else {
        if child.isRunning { kill(child.processIdentifier, SIGKILL) }
        throw Failure("Intent page too large; skipping incomplete scan.")
      }
      data.append(chunk)
    }
    child.waitUntilExit()
    guard child.terminationStatus == 0 else {
      throw Failure(
        "Intent \(method.rawValue) failed. Open Intent and check intentdBin / intentdDataDir in config.json.")
    }
    return try JSONDecoder().decode(T.self, from: data)
  }
  private func pages(_ base: [String: Any], _ page: ([String: Any]) throws -> String?) throws {
    var params = base
    for _ in 0..<20 {
      guard let token = try page(params), !token.isEmpty else { return }
      params["nextToken"] = token
    }
    throw Failure("Scan incomplete: pagination limit reached.")
  }
  func snapshot() throws -> [Item] {
    var rows: [Item] = []
    try pages(["limit": 100, "includeArchived": false, "includeRetired": false]) { params in
      let result: Workspaces = try call(.workspaces, params)
      for w in result.workspaces
      where w.archived != true && !["Retired", "Archived"].contains(w.status ?? "")
        && policy.includes(w.id)
      {
        try pages(["limit": 200, "projection": "slim", "workspaceId": w.id]) { args in
          let list: Notes = try call(.notes, args)
          for n in list.notes
          where n.id.lowercased() != "spec" && n.tags?.contains("gemini-handoff") == true && n.isArchived != true
          {
            guard n.workspaceId.utf8.elementsEqual(w.id.utf8), let rev = n.rev else {
              throw Failure("Invalid handoff identity or revision. Skipping incomplete scan.")
            }
            let key = Key(workspace: w.id, note: n.id, rev: rev)
            guard key.valid else {
              throw Failure("Invalid handoff identity or revision. Skipping incomplete scan.")
            }
            let status = n.metadata?.task?.status.map(trimPolicyWhitespace) ?? ""
            rows.append(Item(key: key, status: status.isEmpty ? "open" : status,
              updated: n.updatedAt ?? "", workspaceFolder: w.workspaceFolder))
          }
          return list.nextToken
        }
      }
      return result.nextToken
    }
    try policy.assertCurrent(parent, home: home)
    return rows
  }
}
