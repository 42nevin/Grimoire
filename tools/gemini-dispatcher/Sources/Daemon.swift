import Foundation

private struct Workspace: Decodable {
  let id: String
  let archived: Bool?
  let status: String?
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
  private let bin: String
  private let env: [String: String]
  private let allowed: Set<String>?
  init(_ parent: [String: String]) {
    bin = parent["INTENTD_BIN"] ?? "/Applications/Intent.app/Contents/Resources/intentd/intentd"
    env = parent.filter {
      ["HOME", "TMPDIR", "USER", "LOGNAME", "PATH", "INTENTD_DATA_DIR"].contains($0.key)
    }
    allowed = parent["INTENT_BRIDGE_WORKSPACE_ALLOWLIST"].map {
      Set(
        $0.split(separator: ",").map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter {
          !$0.isEmpty
        })
    }
  }
  private func call<T: Decodable>(_ method: Method, _ params: [String: Any]) throws -> T {
    let child = Process()
    let pipe = Pipe()
    guard bin.hasPrefix("/") else { throw Failure("INTENTD_BIN must be absolute") }
    child.executableURL = URL(fileURLWithPath: bin)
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
        "Intent \(method.rawValue) failed. Open Intent and check INTENTD_BIN / INTENTD_DATA_DIR.")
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
        && allowed?.contains(w.id) != false
      {
        try pages(["limit": 200, "projection": "slim", "workspaceId": w.id]) { args in
          let list: Notes = try call(.notes, args)
          for n in list.notes
          where n.id != "spec" && n.tags?.contains("gemini-handoff") == true && n.isArchived != true
          {
            guard n.workspaceId == w.id, let rev = n.rev, rev >= 0, !n.id.isEmpty,
              n.id.utf8.count <= 128,
              n.id.utf8.allSatisfy({
                (65...90).contains($0) || (97...122).contains($0) || (48...57).contains($0)
                  || [45, 46, 95].contains($0)
              })
            else {
              throw Failure("Invalid handoff identity or revision. Skipping incomplete scan.")
            }
            rows.append(
              Item(
                key: Key(workspace: w.id, note: n.id, rev: rev),
                status: n.metadata?.task?.status ?? "open", updated: n.updatedAt ?? ""))
          }
          return list.nextToken
        }
      }
      return result.nextToken
    }
    return rows
  }
}
