import CryptoKit
import Darwin
import Foundation

private func checkIsolation(_ condition: Bool, _ message: String) {
  guard condition else {
    FileHandle.standardError.write(Data(("Isolated probe fixture: " + message + "\n").utf8))
    exit(1)
  }
}

func runIsolatedProbeTests() throws {
  let fm = FileManager.default
  let work = fm.temporaryDirectory.appendingPathComponent("isolated-probe-" + UUID().uuidString)
  let login = work.appendingPathComponent("login").path
  let decoy = work.appendingPathComponent("env-home").path
  let configSuffix = "/.config/intent-bridge/config.json"
  let stateSuffix = "/Library/Application Support/gemini-dispatcher"
  let policy = Data("{\"schemaVersion\":1,\"workspaceScope\":{\"mode\":\"allowlist\",\"workspaceIds\":[]}}\n".utf8)
  let other = Data("{\"schemaVersion\":1,\"workspaceScope\":{\"mode\":\"unrestricted\"}}\n".utf8)

  func mkdir(_ path: String) throws {
    try fm.createDirectory(atPath: path, withIntermediateDirectories: false,
      attributes: [.posixPermissions: 0o700])
  }
  func writePrivate(_ data: Data, _ path: String) throws {
    try data.write(to: URL(fileURLWithPath: path))
    guard chmod(path, 0o600) == 0 else { throw Failure("cannot make fixture file private") }
  }
  func setUpPolicy(_ path: String, data: Data = policy) throws {
    try mkdir(path + "/.config")
    try mkdir(path + "/.config/intent-bridge")
    try writePrivate(data, path + configSuffix)
  }
  func root(_ tag: String, config: Bool = true) throws -> String {
    let path = work.appendingPathComponent(tag).path
    try mkdir(path)
    if config { try setUpPolicy(path) }
    return path
  }
  try mkdir(work.path)
  defer { try! fm.removeItem(at: work) }
  try mkdir(login)
  try mkdir(decoy)
  try setUpPolicy(login, data: other)
  try setUpPolicy(decoy, data: other)
  let env = ["HOME": decoy]
  var witness: [Data] = []
  var probes = 0
  var loginReads = 0
  var openedConfig = 0, openedState = 0
  let ui = Model()
  let target = "/approved/parent/child"
  func run(_ args: [String],
    input: [String: String]? = nil,
    configFD: (Int32) throws -> Int32 = { $0 },
    stateFD: (Int32) throws -> Int32 = { $0 }
  ) throws {
    try runDispatcherCLI(args, env: input ?? env,
      loginHomes: { loginReads += 1; return [login] },
      configConsumerFD: { openedConfig += 1; return try configFD($0) },
      stateConsumerFD: { openedState += 1; return try stateFD($0) },
      writeWitness: { witness.append($0) },
      folderDiagnostic: {
        probes += 1
        checkIsolation(witness.count == 1 && $0 == target, "witness must precede exact target handoff")
        var events: [String] = []
        try probeFolders(ui, target: CanonicalFolder(resolvedPath: target)!) { events.append($0) }
        checkIsolation(ui.selected == [1] && ui.staged == 1 && ui.chat == 2
          && events.last == "second_fresh_task_initial_state_verified", "real coordinator positive")
      })
  }
  func attempt(_ path: String, probe: Bool = false) -> [String] {
    (probe ? ["--probe-folders", "--target-folder", target] : ["--validate-config"])
      + ["--isolated-home", path]
  }
  func denies(_ prefix: String, reason: String = "", _ action: () throws -> Void) throws {
    let oldWitness = witness.count, oldProbes = probes
    do {
      try action()
      throw Failure("unexpected success")
    } catch {
      let text = String(describing: error)
      checkIsolation(text.hasPrefix(prefix) && (reason.isEmpty || text.contains(reason)), "expected \(prefix) \(reason); got \(text)")
    }
    let loginBytes = try Data(contentsOf: URL(fileURLWithPath: login + configSuffix))
    let envBytes = try Data(contentsOf: URL(fileURLWithPath: decoy + configSuffix))
    checkIsolation(witness.count == oldWitness && probes == oldProbes
      && !fm.fileExists(atPath: login + "/Library") && !fm.fileExists(atPath: decoy + "/Library")
      && loginBytes == other && envBytes == other, "refusal changed witness/UI or protected homes")
  }
  let forbiddenRoot = try root("forbidden")
  for modes in [[], ["--once"], ["--dry-run"], ["--probe"], ["--notify-only"],
    ["--probe-folders", "--once"], ["--validate-config", "--dry-run"]] {
    try denies("ISOLATED_HOME_FORBIDDEN_MODE") {
      try run(modes + ["--isolated-home", forbiddenRoot])
    }
  }
  checkIsolation(loginReads == 0 && openedConfig == 0 && openedState == 0
    && !fm.fileExists(atPath: forbiddenRoot + "/Library"), "forbidden mode touched isolation pipeline")

  try run(["--validate-config"])
  checkIsolation(witness.isEmpty && probes == 0, "bare validation remains silent")
  let positive = try root("positive")
  try denies("CONFIG_LEGACY_ENV_FORBIDDEN") {
    try run(attempt(positive), input: ["HOME": decoy, "INTENT_BRIDGE_WORKSPACE_ALLOWLIST": ""])
  }
  let missing = try root("missing", config: false)
  try denies("CONFIG_INVALID_OR_MISSING") { try run(attempt(missing, probe: true)) }
  try setUpPolicy(missing)
  try fm.removeItem(atPath: missing + configSuffix)
  try denies("CONFIG_INVALID_OR_MISSING") { try run(attempt(missing, probe: true)) }
  checkIsolation(!fm.fileExists(atPath: missing + "/Library"), "missing policy created scratch Library")
  try writePrivate(Data("{invalid".utf8), missing + configSuffix)
  try denies("CONFIG_INVALID_OR_MISSING") { try run(attempt(missing, probe: true)) }
  checkIsolation(!fm.fileExists(atPath: missing + "/Library"), "invalid policy created scratch Library")

  try denies("ISOLATED_HOME_INVALID") { try run(attempt(login)) }
  try denies("ISOLATED_HOME_INVALID") { try run(attempt(work.path)) }
  try denies("ISOLATED_HOME_INVALID") { try run(attempt(login + "/.config")) }
  let rootAlias = work.appendingPathComponent("root-link").path
  try fm.createSymbolicLink(atPath: rootAlias, withDestinationPath: positive)
  for alias in [rootAlias, rootAlias + "/", rootAlias + "/."] {
    try denies("ISOLATED_HOME_INVALID") { try run(attempt(alias)) }
  }
  let wrongMode = try root("wrong-mode")
  for (path, restore) in [(wrongMode, 0o700), (wrongMode + "/.config", 0o700), (wrongMode + configSuffix, 0o600)] {
    checkIsolation(chmod(path, 0o755) == 0, "fixture mode setup")
    try denies("ISOLATED_HOME_INVALID") { try run(attempt(wrongMode, probe: true)) }
    checkIsolation(chmod(path, mode_t(restore)) == 0, "fixture mode restoration")
  }

  let policyFD = open(positive + configSuffix, O_RDONLY | O_NOFOLLOW | O_CLOEXEC)
  guard policyFD >= 0 else { throw Failure("cannot open fixture policy") }
  defer { close(policyFD) }
  let directoryFD = open(positive, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
  guard directoryFD >= 0 else { throw Failure("cannot open fixture directory") }
  defer { close(directoryFD) }
  for (fd, kind) in [(policyFD, IsolatedDescriptor.Kind.policy), (directoryFD, .directory)] {
    var metadata = stat()
    checkIsolation(fstat(fd, &metadata) == 0 && IsolatedDescriptor.isPrivate(metadata, kind: kind),
      "real private fixture metadata")
    metadata.st_uid = geteuid() &+ 1
    checkIsolation(!IsolatedDescriptor.isPrivate(metadata, kind: kind),
      "same kind and mode but wrong owner")
  }

  let configLink = try root("config-link", config: false)
  try fm.createSymbolicLink(atPath: configLink + "/.config", withDestinationPath: login + "/.config")
  try denies("ISOLATED_HOME_INVALID") { try run(attempt(configLink, probe: true)) }
  let policyLink = try root("file-link")
  try fm.removeItem(atPath: policyLink + configSuffix)
  try fm.createSymbolicLink(atPath: policyLink + configSuffix, withDestinationPath: login + configSuffix)
  try denies("ISOLATED_HOME_INVALID") { try run(attempt(policyLink)) }
  let libraryLink = try root("library-link")
  try fm.createSymbolicLink(atPath: libraryLink + "/Library", withDestinationPath: login)
  try denies("ISOLATED_HOME_INVALID") { try run(attempt(libraryLink, probe: true)) }
  let supportLink = try root("support-link")
  try mkdir(supportLink + "/Library")
  try fm.createSymbolicLink(atPath: supportLink + "/Library/Application Support", withDestinationPath: decoy)
  try denies("ISOLATED_HOME_INVALID") { try run(attempt(supportLink, probe: true)) }
  let lockLink = try root("lock-link")
  let boundLockHome = try IsolatedHome(lockLink, loginHomes: [login])
  let lockDir = try boundLockHome.stateDirectory()
  try fm.createSymbolicLink(atPath: lockLink + stateSuffix + "/dispatcher.lock",
    withDestinationPath: decoy + configSuffix)
  try denies("DISPATCHER_STATE_UNAVAILABLE") { try run(attempt(lockLink, probe: true)) }
  checkIsolation(!fm.fileExists(atPath: lockLink + stateSuffix + "/state.json"), "symlinked lock created state")
  withExtendedLifetime(lockDir) {}

  let configSwap = try root("config-swap")
  var replacementFD: Int32 = -1
  defer { if replacementFD >= 0 { close(replacementFD) } }
  try denies("ISOLATED_HOME_INVALID", reason: "consumer handle is not the checked object") {
    try run(attempt(configSwap, probe: true), configFD: { _ in
      let path = configSwap + configSuffix
      try fm.moveItem(atPath: path, toPath: path + ".original")
      try writePrivate(other, path)
      replacementFD = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC)
      guard replacementFD >= 0 else { throw Failure("cannot open replacement policy") }
      return replacementFD
    })
  }
  checkIsolation(!fm.fileExists(atPath: configSwap + "/Library"), "wrong valid policy created state")

  let stateSwap = try root("state-swap")
  var replacementDir: Int32 = -1
  defer { if replacementDir >= 0 { close(replacementDir) } }
  try denies("ISOLATED_HOME_INVALID", reason: "consumer handle is not the checked object") {
    try run(attempt(stateSwap, probe: true), stateFD: { _ in
      let path = stateSwap + stateSuffix
      try fm.moveItem(atPath: path, toPath: path + ".original")
      try mkdir(path)
      replacementDir = open(path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
      guard replacementDir >= 0 else { throw Failure("cannot open replacement state directory") }
      return replacementDir
    })
  }
  for path in [stateSwap + stateSuffix, stateSwap + stateSuffix + ".original"] {
    let contents = try fm.contentsOfDirectory(atPath: path)
    checkIsolation(contents.isEmpty, "wrong valid directory was written before FD identity check")
  }

  let retained = try root("retained")
  let retainedHome = try IsolatedHome(retained, loginHomes: [login])
  let checkedDirectory = try retainedHome.stateDirectory()
  let store = try StateStore(isolated: checkedDirectory, using: checkedDirectory.fd)
  let retainedPath = retained + stateSuffix
  try fm.moveItem(atPath: retainedPath, toPath: retainedPath + ".held")
  try mkdir(retainedPath)
  let key = Key(workspace: "fixture", note: "never-sent", rev: 0)
  let recorded = try store.attempt(key) { .abortedBeforeSend }
  let saved = try Data(contentsOf: URL(fileURLWithPath: retainedPath + ".held/state.json"))
  let newContents = try fm.contentsOfDirectory(atPath: retainedPath)
  checkIsolation(recorded && newContents.isEmpty && String(decoding: saved, as: UTF8.self).contains("never-sent"),
    "later state writes preserve the original open directory without reopening the replaced path")

  let changed = try root("changed")
  let isolated = try IsolatedHome(changed, loginHomes: [login])
  let validated = try isolated.loadConfig(using: { $0 })
  try isolated.assertCurrent(validated)
  try writePrivate(policy + Data(" ".utf8), changed + configSuffix)
  try denies("CONFIG_RESTART_REQUIRED") { try isolated.assertCurrent(validated) }
  try fm.moveItem(atPath: changed + configSuffix, toPath: changed + configSuffix + ".original")
  try writePrivate(policy, changed + configSuffix)
  try denies("ISOLATED_HOME_INVALID", reason: "consumer handle is not the checked object") {
    try isolated.assertCurrent(validated)
  }

  try run(attempt(positive))
  guard witness.count == 1, let bytes = witness.first,
    let object = try JSONSerialization.jsonObject(with: bytes) as? [String: String]
  else { throw Failure("validation did not produce the policy witness") }
  let digest = SHA256.hash(data: policy).map { String(format: "%02x", $0) }.joined()
  guard let resolved = realpath(positive, nil) else { throw Failure("fixture POSIX realpath failed") }
  defer { free(resolved) }
  let canonical = String(cString: resolved)
  checkIsolation(object == ["event": "isolated_config_validated", "isolatedHome": canonical, "configSha256": digest]
    && bytes.last == 10 && !String(decoding: bytes, as: UTF8.self).contains("\\/"),
    "witness must bind exact policy bytes, POSIX canonical path and one flushed JSON line: \(object)")
  checkIsolation(probes == 0 && !fm.fileExists(atPath: positive + "/Library"), "validate touched state/UI")
  witness.removeAll()
  try run(attempt(positive, probe: true))
  checkIsolation(probes == 1 && witness == [bytes]
    && fm.fileExists(atPath: positive + stateSuffix + "/dispatcher.lock")
    && fm.fileExists(atPath: positive + stateSuffix + "/state.json")
    && !fm.fileExists(atPath: login + "/Library") && !fm.fileExists(atPath: decoy + "/Library"),
    "positive fake probe uses only isolated directory")
  print("Isolated probe witnesses passed: mode fence, private path/ownership checks, same-path wrong FD, drift and positive no-Send adapter.")
}

func runSharedIsolationReplays() throws {
  let fm = FileManager.default
  let scratch = fm.temporaryDirectory.appendingPathComponent("shared-isolation-" + UUID().uuidString).path
  let emptyPolicy = Data("{\"schemaVersion\":1,\"workspaceScope\":{\"mode\":\"allowlist\",\"workspaceIds\":[]}}".utf8)
  let config = "/.config/intent-bridge/config.json"
  let state = "/Library/Application Support/gemini-dispatcher"
  let lock = state + "/dispatcher.lock"
  let ledger = state + "/state.json"
  let ledgerBytes = Data("{\"schemaVersion\":1,\"attempts\":[]}".utf8)
  var total = 0, failures = 0

  func mkdir(_ path: String) throws {
    try fm.createDirectory(atPath: path, withIntermediateDirectories: false,
      attributes: [.posixPermissions: 0o700])
  }
  func privateFile(_ path: String, _ data: Data) throws {
    try data.write(to: URL(fileURLWithPath: path))
    guard chmod(path, 0o600) == 0 else { throw Failure("fixture file was not made private") }
  }
  func policyRoot(_ path: String) throws {
    try mkdir(path + "/.config")
    try mkdir(path + "/.config/intent-bridge")
    try privateFile(path + config, emptyPolicy)
  }
  func stateRoot(_ path: String) throws {
    try mkdir(path + "/Library")
    try mkdir(path + "/Library/Application Support")
    try mkdir(path + state)
  }
  func fingerprint(_ path: String) throws -> [String: Data] {
    var output: [String: Data] = [:]
    for name in try fm.contentsOfDirectory(atPath: path).sorted() {
      let full = path + "/" + name
      var info = stat()
      guard lstat(full, &info) == 0 else { throw Failure("could not snapshot mock login home") }
      switch info.st_mode & S_IFMT {
      case S_IFLNK:
        output[name] = Data(try fm.destinationOfSymbolicLink(atPath: full).utf8)
      case S_IFDIR:
        output[name + "/"] = Data()
        for (leaf, data) in try fingerprint(full) { output[name + "/" + leaf] = data }
      case S_IFREG:
        output[name] = try Data(contentsOf: URL(fileURLWithPath: full))
      default:
        throw Failure("unexpected entry in mock login snapshot")
      }
    }
    return output
  }
  func availableLock(_ path: String) throws -> Bool {
    let fd = open(path, O_RDWR | O_NOFOLLOW | O_CLOEXEC)
    guard fd >= 0 else { throw Failure("could not open independent mock login lock") }
    defer { close(fd) }
    if flock(fd, LOCK_EX | LOCK_NB) == 0 { return true }
    guard errno == EWOULDBLOCK else { throw Failure("unexpected mock login lock error") }
    return false
  }

  struct Observation {
    var error: String?
    var policyReads = 0, lockCalls = 0, stateReads = 0
    var witnesses = 0, diagnostics = 0
    var loginLockAvailable: Bool?
  }
  func observe(_ directory: String, homes: [String], loginLock: String? = nil,
    probe: Bool = false, isolated: Bool = true,
    configFD: (Int32) throws -> Int32 = { $0 }, stateFD: (Int32) throws -> Int32 = { $0 }
  ) throws -> Observation {
    var o = Observation()
    let args = (probe ? ["--probe-folders", "--target-folder", "/fixture"] : ["--validate-config"])
      + (isolated ? ["--isolated-home", directory] : [])
    func witnessed(_ data: Data) { o.witnesses += 1 }
    func diagnostic(_ path: String?) throws {
      o.diagnostics += 1
      if let loginLock { o.loginLockAvailable = try availableLock(loginLock) }
    }
    do {
      #if ISOLATION_SHARED_BASELINE
      try runDispatcherCLI(args, env: ["HOME": directory], loginHomes: { homes },
        configConsumerFD: configFD, stateConsumerFD: stateFD,
        writeWitness: witnessed, folderDiagnostic: diagnostic)
      #else
      let io = IsolatedFileIO(read: { fd, kind in
        switch kind {
        case .policy: o.policyReads += 1
        case .state: o.stateReads += 1
        }
        return try IsolatedFileIO.system.read(fd, kind)
      }, lock: { fd in
        o.lockCalls += 1
        return IsolatedFileIO.system.lock(fd)
      })
      try runDispatcherCLI(args, env: ["HOME": directory], loginHomes: { homes },
        configConsumerFD: configFD, stateConsumerFD: stateFD, fileIO: io, writeWitness: witnessed, folderDiagnostic: diagnostic)
      #endif
    } catch { o.error = String(describing: error) }
    return o
  }
  func result(_ label: String, _ passed: Bool, evidence: String) {
    print("\(passed ? "PASS" : "FAIL") \(label): \(evidence)")
    total += 1
    if !passed { failures += 1 }
  }
  func runBoundary(_ label: String, directory: String, homes: [String], protectedTree: String?,
    shouldRefuse: Bool
  ) throws {
    var roots = homes
    if let protectedTree { roots.append(protectedTree) }
    let before = try roots.map(fingerprint)
    let o = try observe(directory, homes: homes, probe: true)
    let same = try before == roots.map(fingerprint)
    let accepted = o.error == nil && o.witnesses == 1 && o.diagnostics == 1
    let refused = o.error?.hasPrefix("ISOLATED_HOME_INVALID") == true && o.policyReads == 0
      && o.lockCalls == 0 && o.stateReads == 0 && o.witnesses == 0 && o.diagnostics == 0
    result(label, same && (shouldRefuse ? refused : accepted),
      evidence: "error=\(o.error ?? "none") policyReads=\(o.policyReads) flock=\(o.lockCalls) witness=\(o.witnesses) probe=\(o.diagnostics) mockUnchanged=\(same)")
  }

  try mkdir(scratch)
  defer { try! fm.removeItem(atPath: scratch) }

  for source in 0...1 {
    for name in [".config", "Library"] {
      for relation in ["equal", "inside", "contains", "disjoint", "absent", "indeterminate", "looping"] {
        let fixture = scratch + "/\(source)-\(name)-\(relation)"
        try mkdir(fixture)
        let homes = [fixture + "/system-home", fixture + "/account-home"]
        for home in homes { try mkdir(home) }
        let enclosing = fixture + "/enclosing"
        let target = enclosing + (name == "Library" ? "/Library" : "/protected")
        try mkdir(enclosing)
        try mkdir(target)
        // A small mock payload makes accidental state/policy writes observable.
        try privateFile(target + "/sentinel", Data("protected\n".utf8))
        let entry = homes[source] + "/" + name
        switch relation {
        case "absent": break
        case "indeterminate":
          try fm.createSymbolicLink(atPath: entry, withDestinationPath: fixture + "/missing")
        case "looping":
          try fm.createSymbolicLink(atPath: entry, withDestinationPath: entry)
        default:
          try fm.createSymbolicLink(atPath: entry, withDestinationPath: target)
        }
        let candidate: String
        switch relation {
        case "equal": candidate = target
        case "inside":
          candidate = target + "/candidate"
          try mkdir(candidate)
        case "contains": candidate = enclosing
        default:
          candidate = fixture + "/scratch"
          try mkdir(candidate)
        }
        try policyRoot(candidate)
        // Snapshot the alias target separately; the snapshot itself never follows symlinks.
        try runBoundary("source \(source) \(name) \(relation)", directory: candidate, homes: homes,
          protectedTree: relation == "contains" ? enclosing : target,
          shouldRefuse: !["disjoint", "absent"].contains(relation))
      }

      let caseFixture = scratch + "/\(source)-\(name)-alternate-volume-spelling"
      try mkdir(caseFixture)
      let homes = [caseFixture + "/system-home", caseFixture + "/account-home"]
      for home in homes { try mkdir(home) }
      let alternate = homes[source] + "/" + (name == "Library" ? "library" : ".CONFIG")
      try mkdir(alternate)
      try policyRoot(alternate)
      var expectedInfo = stat(), alternateInfo = stat()
      let intended = homes[source] + "/" + name
      if stat(intended, &expectedInfo) == 0 {
        guard stat(alternate, &alternateInfo) == 0,
          expectedInfo.st_dev == alternateInfo.st_dev, expectedInfo.st_ino == alternateInfo.st_ino
        else { throw Failure("alternate name did not identify the case-equivalent fixture") }
        try runBoundary("source \(source) \(name) filesystem-equivalent case", directory: alternate,
          homes: homes, protectedTree: nil, shouldRefuse: true)
      } else {
        guard errno == ENOENT else { throw Failure("cannot determine case behavior of the fixture volume") }
        print("Not applicable: source \(source) \(name) case-equivalent spelling on a case-sensitive volume")
      }
    }
  }

  for kind in ["policy", "lock", "state"] {
    for shared in [false, true] {
      let fixture = scratch + "/\(kind)-\(shared)"
      try mkdir(fixture)
      let homes = [fixture + "/system-home", fixture + "/account-home"]
      let candidate = fixture + "/probe"
      for home in homes { try mkdir(home) }
      try mkdir(candidate)
      let login = homes[0]
      for path in [login, candidate] {
        try policyRoot(path)
        try stateRoot(path)
        try privateFile(path + lock, Data())
        try privateFile(path + ledger, ledgerBytes)
      }
      let suffix = kind == "policy" ? config : kind == "lock" ? lock : ledger
      if shared {
        try fm.removeItem(atPath: candidate + suffix)
        try fm.linkItem(atPath: login + suffix, toPath: candidate + suffix)
      }
      let before = try homes.map(fingerprint)
      let o = try observe(candidate, homes: homes, loginLock: login + lock, probe: true)
      let lockIsFreeAfter = try availableLock(login + lock)
      let same = try before == homes.map(fingerprint)
      let good = o.error == nil && o.witnesses == 1 && o.diagnostics == 1 && o.loginLockAvailable == true
      let refused = o.error?.hasPrefix("ISOLATED_HOME_INVALID") == true && o.witnesses == 0 && o.diagnostics == 0
        && o.stateReads == 0 && (kind != "policy" || o.policyReads == 0)
        && (kind == "state" || o.lockCalls == 0)
      #if ISOLATION_SHARED_BASELINE
      let countsMatch = true
      #else
      let countsMatch = shared || (o.policyReads == 3 && o.lockCalls == 1 && o.stateReads == 1)
      #endif
      result("\(kind) \(shared ? "two names" : "one name")", same && lockIsFreeAfter
        && countsMatch && (shared ? refused : good),
        evidence: "error=\(o.error ?? "none") policyReads=\(o.policyReads) flock=\(o.lockCalls) stateReads=\(o.stateReads) witness=\(o.witnesses) probe=\(o.diagnostics) loginLockDuring=\(String(describing: o.loginLockAvailable)) mockUnchanged=\(same)")
      if shared && kind == "policy" {
        let ordinary = try observe(candidate, homes: homes, isolated: false)
        result("ordinary shared-policy validation stays silent", ordinary.error == nil && ordinary.witnesses == 0,
          evidence: ordinary.error ?? "accepted without witness")
      } else if shared {
        let ordinary = try StateStore(directory: candidate + state)
        let ordinaryLoginLockAvailable = try availableLock(login + lock)
        withExtendedLifetime(ordinary) {}
        result("ordinary shared-\(kind) behavior unchanged", ordinaryLoginLockAvailable == (kind == "state"),
          evidence: "opened ordinary state; mock login lock available=\(ordinaryLoginLockAvailable)")
      }
    }
  }

  for beforeRead in [true, false] {
    let fixture = scratch + "/point-of-use-\(beforeRead)"
    try mkdir(fixture)
    let homes = [fixture + "/system-home", fixture + "/account-home"]
    for home in homes { try mkdir(home) }
    let candidate = fixture + "/probe"
    try mkdir(candidate)
    try policyRoot(candidate)
    let before = try homes.map(fingerprint)
    func linkAtBoundary(_ fd: Int32) throws -> Int32 {
      try fm.linkItem(atPath: candidate + config, toPath: fixture + "/alias")
      return fd
    }
    let o = try observe(candidate, homes: homes, probe: true,
      configFD: beforeRead ? linkAtBoundary : { $0 }, stateFD: beforeRead ? { $0 } : linkAtBoundary)
    let same = try before == homes.map(fingerprint)
    let refused = o.error?.hasPrefix("ISOLATED_HOME_INVALID") == true && o.witnesses == 0 && o.diagnostics == 0
      && o.policyReads == (beforeRead ? 0 : 2) && o.lockCalls == (beforeRead ? 0 : 1)
    result("policy link at \(beforeRead ? "first read" : "revalidation")", same && refused,
      evidence: "error=\(o.error ?? "none") policyReads=\(o.policyReads) flock=\(o.lockCalls) witness=\(o.witnesses) probe=\(o.diagnostics)")
  }
  print("Shared-isolation replays: \(total - failures)/\(total) passed.")
  checkIsolation(total > 0 && failures == 0, "actual protected-tree or shared-file boundary")
}
