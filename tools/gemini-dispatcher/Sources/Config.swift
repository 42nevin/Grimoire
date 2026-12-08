import Darwin
import Foundation

func isPrivateRegularFile(_ fd: Int32) -> Bool {
  var info = stat()
  return fstat(fd, &info) == 0
    && (info.st_mode & S_IFMT) == S_IFREG && (info.st_mode & 0o7777) == 0o600
}

func trimPolicyWhitespace(_ value: String) -> String {
  // Match ECMAScript String.trim at the bridge boundary (including BOM, not NEL).
  let spaces = CharacterSet(charactersIn:
    "\u{0009}\u{000A}\u{000B}\u{000C}\u{000D}\u{0020}\u{00A0}\u{1680}\u{2000}\u{2001}\u{2002}\u{2003}\u{2004}\u{2005}\u{2006}\u{2007}\u{2008}\u{2009}\u{200A}\u{2028}\u{2029}\u{202F}\u{205F}\u{3000}\u{FEFF}")
  return value.trimmingCharacters(in: spaces)
}

func strictJSONBytes(_ data: Data) -> Data? {
  // Foundation also accepts UTF-16, a leading BOM and trailing commas. The bridge reads UTF-8 JSON.
  guard String(data: data, encoding: .utf8) != nil else { return nil }
  let bytes = data
  guard !bytes.starts(with: [0xEF, 0xBB, 0xBF]), !bytes.contains(0) else { return nil }
  let decoder = JSONDecoder()
  var objects: [Set<Data>] = []
  var start: Data.Index?, field: Range<Data.Index>?
  var escaped = false, comma = false
  for index in bytes.indices {
    let byte = bytes[index]
    if let begin = start {
      if escaped { escaped = false }
      else if byte == 92 { escaped = true }
      else if byte == 34 {
        field = begin..<(index + 1)
        start = nil
      }
      continue
    }
    switch byte {
    case 9, 10, 13, 32: continue
    case 123: objects.append([])
    case 93, 125:
      if comma { return nil }
      if byte == 125 {
        guard !objects.isEmpty else { return nil }
        objects.removeLast()
      }
    case 34: start = index
    case 58:
      // Different JSON decoders select different values for duplicate object names.
      guard let field, !objects.isEmpty,
        let name = try? decoder.decode(String.self, from: bytes.subdata(in: field)),
        objects[objects.count - 1].insert(Data(name.utf8)).inserted
      else { return nil }
    default: break
    }
    field = nil
    comma = byte == 44
  }
  return bytes
}

private struct PolicyFields: CodingKey {
  let stringValue: String
  var intValue: Int? { nil }

  init(_ value: String) { stringValue = value }
  init?(stringValue: String) { self.init(stringValue) }
  init?(intValue: Int) { return nil }
}

private struct PolicyDocument: Decodable {
  let intentdBin: String?
  let intentdDataDir: String?
  let leaseDir: String?
  let allowlist: Set<Data>?

  static let invalid = Failure(
    "CONFIG_INVALID_OR_MISSING: provide a valid schemaVersion 1 intent-bridge config.json (mode 0600)")

  static func absolute(_ path: String) -> Bool { path.utf8.first == 47 && !path.utf8.contains(0) }

  init(from decoder: Decoder) throws {
    let root = try decoder.container(keyedBy: PolicyFields.self)
    guard Set(root.allKeys.map(\.stringValue)).isSubset(of:
      ["schemaVersion", "workspaceScope", "intentdBin", "intentdDataDir", "leaseDir"]),
      try root.decode(Double.self, forKey: PolicyFields("schemaVersion")) == 1
    else { throw Self.invalid }
    let scope = try root.nestedContainer(keyedBy: PolicyFields.self, forKey: PolicyFields("workspaceScope"))
    let keys = Set(scope.allKeys.map(\.stringValue))
    switch try scope.decode(String.self, forKey: PolicyFields("mode")) {
    case "allowlist":
      let ids = try scope.decode([String].self, forKey: PolicyFields("workspaceIds"))
      guard keys == ["mode", "workspaceIds"],
        ids.allSatisfy({ !$0.isEmpty && !$0.utf8.contains(0)
          && $0.utf8.elementsEqual(trimPolicyWhitespace($0).utf8) })
      else { throw Self.invalid }
      allowlist = Set(ids.map { Data($0.utf8) })
    case "unrestricted":
      guard keys == ["mode"] else { throw Self.invalid }
      allowlist = nil
    default: throw Self.invalid
    }

    func path(_ key: String) throws -> String? {
      let field = PolicyFields(key)
      guard root.contains(field) else { return nil }
      let value = try root.decode(String.self, forKey: field)
      guard Self.absolute(value) else { throw Self.invalid }
      return value
    }
    intentdBin = try path("intentdBin")
    intentdDataDir = try path("intentdDataDir")
    leaseDir = try path("leaseDir")
  }
}

struct DispatcherConfig {
  let intentdBin: String
  let intentdDataDir: String?
  let leaseDir: String
  private let allowlist: Set<Data>?

  func includes(_ workspace: String) -> Bool {
    allowlist?.contains(Data(workspace.utf8)) != false
  }

  static func load(_ env: [String: String], home: String) throws -> Self {
    if env["INTENT_BRIDGE_WORKSPACE_ALLOWLIST"] != nil {
      throw Failure("CONFIG_LEGACY_ENV_FORBIDDEN: remove INTENT_BRIDGE_WORKSPACE_ALLOWLIST and use config.json")
    }
    let invalid = PolicyDocument.invalid
    do {
      guard PolicyDocument.absolute(home) else { throw invalid }
      let fd = open(home + "/.config/intent-bridge/config.json", O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
      guard fd >= 0 else { throw invalid }
      defer { close(fd) }
      guard isPrivateRegularFile(fd) else { throw invalid }
      let data = try FileHandle(fileDescriptor: fd, closeOnDealloc: false).readToEnd() ?? Data()
      guard let bytes = strictJSONBytes(data) else { throw invalid }
      let document = try JSONDecoder().decode(PolicyDocument.self, from: bytes)
      return Self(
        intentdBin: document.intentdBin ?? "/Applications/Intent.app/Contents/Resources/intentd/intentd",
        intentdDataDir: document.intentdDataDir,
        leaseDir: document.leaseDir ?? (home as NSString).appendingPathComponent("Library/Application Support/intent-bridge/claims"),
        allowlist: document.allowlist)
    } catch { throw invalid }
  }

  func assertCurrent(_ env: [String: String], home: String) throws {
    let current = try Self.load(env, home: home)
    guard allowlist == current.allowlist, intentdBin.utf8.elementsEqual(current.intentdBin.utf8),
      intentdDataDir.map({ Data($0.utf8) }) == current.intentdDataDir.map({ Data($0.utf8) }),
      leaseDir.utf8.elementsEqual(current.leaseDir.utf8)
    else {
      throw Failure("CONFIG_RESTART_REQUIRED: shared workspace scope or bindings changed; restart all bridge callers")
    }
  }
}
