import CryptoKit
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

enum DispatcherPaths {
  static let configDirectory = ".config"
  static let libraryDirectory = "Library"
  static let policyParents = [configDirectory, "intent-bridge"]
  static let policyName = "config.json"
  static let stateFolders = [libraryDirectory, "Application Support", "gemini-dispatcher"]

  static func path(in home: String, _ components: [String]) -> String {
    (home == "/" ? "" : home) + "/" + components.joined(separator: "/")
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

  static func checkLegacyEnvironment(_ env: [String: String]) throws {
    if env["INTENT_BRIDGE_WORKSPACE_ALLOWLIST"] != nil {
      throw Failure("CONFIG_LEGACY_ENV_FORBIDDEN: remove INTENT_BRIDGE_WORKSPACE_ALLOWLIST and use config.json")
    }
  }

  fileprivate static func decode(_ data: Data, home: String) throws -> Self {
    guard let bytes = strictJSONBytes(data) else { throw PolicyDocument.invalid }
    do {
      let document = try JSONDecoder().decode(PolicyDocument.self, from: bytes)
      return Self(
        intentdBin: document.intentdBin ?? "/Applications/Intent.app/Contents/Resources/intentd/intentd",
        intentdDataDir: document.intentdDataDir,
        leaseDir: document.leaseDir ?? (home as NSString).appendingPathComponent("Library/Application Support/intent-bridge/claims"),
        allowlist: document.allowlist)
    } catch { throw PolicyDocument.invalid }
  }

  static func load(_ env: [String: String], home: String) throws -> Self {
    try checkLegacyEnvironment(env)
    let invalid = PolicyDocument.invalid
    do {
      guard PolicyDocument.absolute(home) else { throw invalid }
      let file = DispatcherPaths.path(in: home, DispatcherPaths.policyParents + [DispatcherPaths.policyName])
      let fd = open(file, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
      guard fd >= 0 else { throw invalid }
      defer { close(fd) }
      guard isPrivateRegularFile(fd) else { throw invalid }
      let data = try FileHandle(fileDescriptor: fd, closeOnDealloc: false).readToEnd() ?? Data()
      return try decode(data, home: home)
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

struct IsolatedFileIO {
  enum Read { case policy, state }
  let read: (Int32, Read) throws -> Data
  let lock: (Int32) -> Int32

  static let system = IsolatedFileIO(read: { fd, _ in
    try FileHandle(fileDescriptor: fd, closeOnDealloc: false).readToEnd() ?? Data()
  }, lock: { flock($0, LOCK_EX | LOCK_NB) })
}

private struct DirectoryIdentity: Hashable {
  let device: dev_t
  let inode: ino_t

  init(_ fd: Int32) throws {
    var info = stat()
    guard fstat(fd, &info) == 0, info.st_mode & S_IFMT == S_IFDIR,
      faccessat(fd, ".", X_OK, AT_EACCESS) == 0
    else { throw IsolatedHome.invalid("cannot determine a searchable directory boundary") }
    device = info.st_dev
    inode = info.st_ino
  }
}

// Owns the exact object that passed the isolated-home walk. The consuming FD is checked again.
final class IsolatedDescriptor {
  enum Kind { case directory, policy }
  let fd: Int32
  fileprivate let path: String
  private let kind: Kind
  private let device: dev_t
  private let inode: ino_t

  fileprivate init(owning fd: Int32, path: String, kind: Kind) throws {
    let info: stat
    do { info = try Self.inspect(fd, path: path, kind: kind) }
    catch {
      close(fd)
      throw error
    }
    self.fd = fd
    self.path = path
    self.kind = kind
    device = info.st_dev
    inode = info.st_ino
  }

  fileprivate static func pathname(_ fd: Int32) throws -> String {
    var name = [CChar](repeating: 0, count: Int(MAXPATHLEN))
    guard fcntl(fd, F_GETPATH, &name) == 0, let path = String(validatingUTF8: name),
      PolicyDocument.absolute(path)
    else { throw IsolatedHome.invalid("cannot resolve the opened handle") }
    return path
  }

  static func isPrivate(_ info: stat, kind: Kind) -> Bool {
    let expectedType = kind == .directory ? S_IFDIR : S_IFREG
    let expectedMode = kind == .directory ? 0o700 : 0o600
    return info.st_uid == geteuid() && info.st_mode & S_IFMT == expectedType
      && info.st_mode & 0o7777 == expectedMode
      && (kind == .directory || info.st_nlink == 1)
  }

  static func requirePrivateFile(_ fd: Int32) throws {
    _ = try privateMetadata(fd, kind: .policy)
  }

  private static func privateMetadata(_ fd: Int32, kind: Kind) throws -> stat {
    var info = stat()
    guard fstat(fd, &info) == 0, isPrivate(info, kind: kind) else {
      throw IsolatedHome.invalid("handle must be private, owned, and single-link if regular")
    }
    return info
  }

  private static func inspect(_ fd: Int32, path: String, kind: Kind) throws -> stat {
    let info = try privateMetadata(fd, kind: kind)
    guard try pathname(fd).utf8.elementsEqual(path.utf8) else {
      throw IsolatedHome.invalid("handle has the wrong canonical path")
    }
    return info
  }

  func require(_ used: Int32) throws {
    let info = try Self.inspect(used, path: path, kind: kind)
    guard info.st_dev == device, info.st_ino == inode else {
      throw IsolatedHome.invalid("consumer handle is not the checked object")
    }
  }

  deinit { close(fd) }
}

final class IsolatedHome {
  struct ValidatedConfig {
    let policy: DispatcherConfig
    let sha256: String
    fileprivate let file: IsolatedDescriptor

    fileprivate static func read(checked: IsolatedDescriptor, using fd: Int32, io: IsolatedFileIO) throws -> Data {
      try checked.require(fd)
      do {
        guard lseek(fd, 0, SEEK_SET) == 0 else { throw PolicyDocument.invalid }
        return try io.read(fd, .policy)
      } catch { throw PolicyDocument.invalid }
    }

    fileprivate static func digest(_ data: Data) -> String {
      SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }
  }

  static func invalid(_ reason: String) -> Failure { Failure("ISOLATED_HOME_INVALID: " + reason) }

  private static let dirFlags = O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC
  private let root: IsolatedDescriptor
  private let io: IsolatedFileIO
  var path: String { root.path }

  static func loginHomes() throws -> [String] {
    guard let user = getpwuid(geteuid()), let path = user.pointee.pw_dir,
      let accountHome = String(validatingUTF8: path)
    else { throw invalid("cannot determine the login home") }
    return [NSHomeDirectory(), accountHome]
  }

  private static func real(_ path: String) throws -> String {
    guard PolicyDocument.absolute(path), let pointer = realpath(path, nil) else {
      throw invalid("cannot canonicalize an isolation boundary")
    }
    defer { free(pointer) }
    guard let result = String(validatingUTF8: pointer) else { throw invalid("non-UTF-8 boundary") }
    return result
  }

  private static func contains(_ ancestor: String, _ child: String) -> Bool {
    child.utf8.elementsEqual(ancestor.utf8)
      || child.utf8.starts(with: (ancestor == "/" ? ancestor : ancestor + "/").utf8)
  }

  private static func directoryAncestry(_ fd: Int32) throws -> Set<DirectoryIdentity> {
    var cursor = fcntl(fd, F_DUPFD_CLOEXEC, 0)
    guard cursor >= 0 else { throw invalid("cannot retain a directory boundary") }
    defer { close(cursor) }
    var current = try DirectoryIdentity(cursor)
    var visited: Set<DirectoryIdentity> = [current]
    for _ in 0..<MAXPATHLEN {
      let parent = openat(cursor, "..", dirFlags)
      guard parent >= 0 else { throw invalid("cannot inspect a directory ancestor") }
      close(cursor)
      cursor = parent
      let next = try DirectoryIdentity(cursor)
      if next == current {
        guard try IsolatedDescriptor.pathname(cursor) == "/" else {
          throw invalid("directory ancestry ended outside the filesystem root")
        }
        return visited
      }
      guard visited.insert(next).inserted else { throw invalid("directory ancestry did not terminate") }
      current = next
    }
    throw invalid("cannot establish complete directory ancestry")
  }

  private static func checkProtectedDirectories(_ root: IsolatedDescriptor, loginHomes: [String]) throws {
    try root.require(root.fd)
    let identity = try DirectoryIdentity(root.fd)
    let ancestry = try directoryAncestry(root.fd)
    for candidate in loginHomes {
      let login = try real(candidate)
      let names = [DispatcherPaths.configDirectory, DispatcherPaths.libraryDirectory]
      let intended = names.map { DispatcherPaths.path(in: login, [$0]) }
      guard !contains(root.path, login), !intended.contains(where: { contains($0, root.path) }) else {
        throw invalid("scratch directory overlaps protected login-home paths")
      }

      let homeFD = open(login, dirFlags)
      guard homeFD >= 0 else { throw invalid("cannot inspect login-home directory metadata") }
      defer { close(homeFD) }
      guard try !directoryAncestry(homeFD).contains(identity) else {
        throw invalid("scratch directory is a login-home ancestor")
      }

      for name in names {
        var entry = stat()
        // Only a missing name in the verified parent is absent; a dangling alias is not.
        guard fstatat(homeFD, name, &entry, AT_SYMLINK_NOFOLLOW) == 0 else {
          if errno == ENOENT { continue }
          throw invalid("cannot determine the protected directory entry")
        }
        let protectedFD = openat(homeFD, name, dirFlags & ~O_NOFOLLOW)
        guard protectedFD >= 0 else { throw invalid("cannot inspect the existing protected directory") }
        defer { close(protectedFD) }
        let protected = try DirectoryIdentity(protectedFD)
        guard !ancestry.contains(protected), try !directoryAncestry(protectedFD).contains(identity) else {
          throw invalid("scratch directory overlaps an actual protected login-home directory")
        }
      }
    }
  }

  init(_ requested: String, loginHomes: [String], fileIO: IsolatedFileIO = .system) throws {
    guard PolicyDocument.absolute(requested), !loginHomes.isEmpty else {
      throw Self.invalid("expected an absolute scratch directory")
    }
    // Strip redundant separators; a trailing slash or '/.' must not defeat O_NOFOLLOW.
    let parts = requested.utf8.split(separator: 47)
    guard !parts.isEmpty, parts.allSatisfy({ !$0.elementsEqual([46]) && !$0.elementsEqual([46, 46]) })
    else { throw Self.invalid("scratch path must name a directory directly") }
    let path = "/" + parts.map { String(decoding: $0, as: UTF8.self) }.joined(separator: "/")
    let fd = open(path, Self.dirFlags)
    guard fd >= 0 else { throw Self.invalid("cannot open scratch directory without following symlinks") }
    let canonical: String
    do { canonical = try Self.real(IsolatedDescriptor.pathname(fd)) }
    catch {
      close(fd)
      throw error
    }
    let root = try IsolatedDescriptor(owning: fd, path: canonical, kind: .directory)
    try Self.checkProtectedDirectories(root, loginHomes: loginHomes)
    self.root = root
    io = fileIO
  }

  private func directory(_ parent: IsolatedDescriptor, _ name: String, create: Bool) throws -> IsolatedDescriptor {
    try parent.require(parent.fd)
    if create, mkdirat(parent.fd, name, 0o700) != 0, errno != EEXIST {
      throw Self.invalid("cannot create a private scratch descendant")
    }
    let fd = openat(parent.fd, name, Self.dirFlags)
    if fd < 0 {
      if !create, errno == ENOENT { throw PolicyDocument.invalid }
      throw Self.invalid("cannot open private scratch descendant without following symlinks")
    }
    return try IsolatedDescriptor(owning: fd, path: parent.path + "/" + name, kind: .directory)
  }

  private func walk(_ names: [String], create: Bool) throws -> IsolatedDescriptor {
    try names.reduce(root) { try directory($0, $1, create: create) }
  }

  private func policyFile() throws -> IsolatedDescriptor {
    let bridge = try walk(DispatcherPaths.policyParents, create: false)
    try bridge.require(bridge.fd)
    let name = DispatcherPaths.policyName
    let fd = openat(bridge.fd, name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
    if fd < 0 {
      if errno == ENOENT { throw PolicyDocument.invalid }
      throw Self.invalid("cannot open isolated config.json without following symlinks")
    }
    return try IsolatedDescriptor(owning: fd, path: bridge.path + "/" + name, kind: .policy)
  }

  func loadConfig(using consumerFD: (Int32) throws -> Int32) throws -> ValidatedConfig {
    let file = try policyFile()
    let data = try ValidatedConfig.read(checked: file, using: consumerFD(file.fd), io: io)
    return ValidatedConfig(policy: try DispatcherConfig.decode(data, home: path),
      sha256: ValidatedConfig.digest(data), file: file)
  }

  func assertCurrent(_ validated: ValidatedConfig) throws {
    let current = try policyFile()
    defer { withExtendedLifetime(current) {} }
    let data = try ValidatedConfig.read(checked: validated.file, using: current.fd, io: io)
    guard ValidatedConfig.digest(data) == validated.sha256 else {
      throw Failure("CONFIG_RESTART_REQUIRED: isolated config.json bytes changed")
    }
  }

  func stateDirectory() throws -> IsolatedDescriptor {
    try walk(DispatcherPaths.stateFolders, create: true)
  }
}
