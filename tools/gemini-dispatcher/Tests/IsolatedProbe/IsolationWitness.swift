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
