import Darwin
import Foundation

private let key = Key(workspace: "example", note: "handoff", rev: 1)
private let now = Date(timeIntervalSince1970: 1_800_000_000)
private var executed = 0

private func expect(_ value: Bool, _ message: String) {
  guard value else {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(1)
  }
}

private func withDirectory(_ test: (URL) throws -> Void) throws {
  let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: false,
    attributes: [.posixPermissions: 0o700])
  defer { try? FileManager.default.removeItem(at: dir) }
  try test(dir)
  executed += 1
}

private func stopNow() -> Never {
  kill(getpid(), SIGKILL)
  exit(99)
}

private func childCase(_ point: String, directory: URL) throws {
  let state: StateStore
  do { state = try StateStore(directory: directory.path) }
  catch let error as Failure where point == "busy" && error.description.hasPrefix("DISPATCHER_BUSY:") {
    exit(23)
  }
  guard point != "busy" else { exit(24) }
  var clockCalls = 0
  let attempted = try state.attempt(key, now: {
    clockCalls += 1
    if point == "before-receipt" && clockCalls == 2 { stopNow() }
    return now
  }) {
    if point == "before-press" { stopNow() }
    try Data("pressed\n".utf8).write(to: directory.appendingPathComponent("submit"), options: .atomic)
    if point == "after-press" { stopNow() }
    return .sentConfirmed
  }
  expect(attempted, "first attempt never ran")
  exit(25)
}

private func child(_ point: String, directory: URL) throws -> Process {
  let process = Process()
  process.executableURL = URL(fileURLWithPath: CommandLine.arguments[0])
  process.arguments = [point, directory.path]
  try process.run()
  process.waitUntilExit()
  return process
}

let args = CommandLine.arguments
if args.count == 3 {
  try childCase(args[1], directory: URL(fileURLWithPath: args[2], isDirectory: true))
  exit(26)
}

for point in ["before-press", "after-press", "before-receipt"] {
  try withDirectory { dir in
    let killed = try child(point, directory: dir)
    expect(killed.terminationReason == .uncaughtSignal && killed.terminationStatus == SIGKILL,
      "\(point) injection did not kill the writer")
    let submit = dir.appendingPathComponent("submit")
    let saved = try String(contentsOf: dir.appendingPathComponent("state.json"), encoding: .utf8)
    expect(saved.contains("\"sending\"") && saved.contains("Z\""), "no UTC reservation before restart")
    do {
      let state = try StateStore(directory: dir.path)
      expect(state.phase(for: key) == .uncertain(utc: now, alertUTC: nil), "interruption was not fenced")
      let attempted = try state.attempt(key) {
        try Data("duplicate\n".utf8).write(to: submit)
        return .sentConfirmed
      }
      expect(!attempted, "same rev dispatched twice")
      expect(try state.takeAlert(for: key, now: now), "missing uncertainty alert")
    }
    let restarted = try StateStore(directory: dir.path)
    expect(try !restarted.takeAlert(for: key, now: now.addingTimeInterval(1000)), "alert repeated after restart")
    if point == "before-press" {
      expect(!FileManager.default.fileExists(atPath: submit.path), "press happened before fake boundary")
    } else {
      expect(try String(contentsOf: submit, encoding: .utf8) == "pressed\n", "expected exactly one press")
    }
  }
}

try withDirectory { dir in
  var submits = 0
  do {
    let state = try StateStore(directory: dir.path)
    expect(try state.attempt(key, now: { now }) { .abortedBeforeSend }, "initial attempt refused")
    expect(state.phase(for: key) == .abortedBeforeSend(utc: now), "definite no-press not recorded")
    expect(!state.alertDue(for: key, now: now), "aborted attempt reported as uncertain")
    let blocked = try withExtendedLifetime(state) { try child("busy", directory: dir) }
    expect(blocked.terminationReason == .exit && blocked.terminationStatus == 23, "writer lock not enforced")
  }
  do {
    let restarted = try StateStore(directory: dir.path)
    expect(try restarted.attempt(key, now: { now }) {
      submits += 1
      return .sentConfirmed
    } && submits == 1, "proved pre-press abort should retry")
  }
  let reopened = try StateStore(directory: dir.path)
  expect(try !reopened.mayAttempt(key), "confirmed unclaimed Send must not retry")
  expect(try !reopened.takeAlert(for: key, now: now.addingTimeInterval(119)), "early confirmed alert")
  expect(try reopened.takeAlert(for: key, now: now.addingTimeInterval(120)), "missing +120s confirmed alert")
  expect(try !reopened.takeAlert(for: key, now: now.addingTimeInterval(121)), "duplicate confirmed alert")
  expect(try reopened.mayAttempt(Key(workspace: key.workspace, note: key.note, rev: 2)), "new rev fenced")
  for name in ["state.json", "dispatcher.lock"] {
    let attrs = try FileManager.default.attributesOfItem(atPath: dir.appendingPathComponent(name).path)
    expect((attrs[.posixPermissions] as? Int) == 0o600, "wrong mode: \(name)")
  }
}

try withDirectory { dir in
  let path = dir.appendingPathComponent("state.json").path
  expect(FileManager.default.createFile(atPath: path, contents: Data("{".utf8),
    attributes: [.posixPermissions: 0o600]), "could not create corrupt fixture")
  do {
    _ = try StateStore(directory: dir.path)
    expect(false, "corrupt state accepted")
  } catch let error as Failure {
    expect(error.description.hasPrefix("DISPATCHER_STATE_INVALID:"), "wrong corrupt state error")
  }
  try Data(#"{"schemaVersion":1,"attempts":[]}"#.utf8).write(to: URL(fileURLWithPath: path))
  expect(chmod(path, 0o400) == 0, "could not make valid state unwritable")
  do {
    _ = try StateStore(directory: dir.path)
    expect(false, "unwritable state accepted")
  } catch let error as Failure {
    expect(error.description.hasPrefix("DISPATCHER_STATE_"), "wrong unwritable state error")
  }
}

try withDirectory { dir in
  let path = dir.appendingPathComponent("state.json").path
  let state = try StateStore(directory: dir.path)
  expect(unlink(path) == 0 && mkdir(path, 0o700) == 0, "could not inject rename failure")
  var reached = false
  do {
    _ = try state.attempt(key, now: { now }) { reached = true; return .sentConfirmed }
    expect(false, "failed reservation returned success")
  } catch let error as Failure {
    expect(error.description.hasPrefix("DISPATCHER_STATE_UNAVAILABLE:"), "wrong write error")
  }
  expect(!reached, "submit ran without a durable reservation")
  let leftovers = try FileManager.default.contentsOfDirectory(atPath: dir.path)
  expect(Set(leftovers) == ["state.json", "dispatcher.lock"], "temporary file leaked")
}

try withDirectory { home in
  let folder = home.appendingPathComponent(".config/intent-bridge")
  try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  let path = folder.appendingPathComponent("config.json")
  func write(_ json: String) throws {
    try Data(json.utf8).write(to: path)
    expect(chmod(path.path, 0o600) == 0, "could not set policy mode")
  }
  func refused(_ code: String, env: [String: String] = [:]) throws {
    do {
      _ = try DispatcherConfig.load(env, home: home.path)
      expect(false, "invalid policy accepted; expected \(code)")
    } catch let error as Failure {
      expect(error.description.hasPrefix(code + ":"), "wrong startup refusal: \(error)")
    }
  }
  let invalid = "CONFIG_INVALID_OR_MISSING"
  try refused(invalid)
  try write(#"{"schemaVersion":1,"workspaceScope":{"mode":"allowlist","workspaceIds":["allowed","\u00e9","contains ,] and ,} and \""]},"intentdBin":"/fake/bin","intentdDataDir":"/fake/data","leaseDir":"/fake/claims"}"#)
  let env = ["INTENT_BRIDGE_CONFIG_PATH": "/ignored", "INTENTD_BIN": "/ignored", "INTENTD_DATA_DIR": "/ignored"]
  let loaded = try DispatcherConfig.load(env, home: home.path)
  expect(loaded.includes("allowed") && loaded.includes("\u{00e9}") && !loaded.includes("e\u{0301}")
    && loaded.includes("contains ,] and ,} and \"") && !loaded.includes("other"),
    "scope lost bytes, quoted JSON punctuation, or filtering")
  expect(loaded.intentdBin == "/fake/bin" && loaded.intentdDataDir == "/fake/data" && loaded.leaseDir == "/fake/claims",
    "stale env overrode a binding")
  try refused("CONFIG_LEGACY_ENV_FORBIDDEN", env: ["INTENT_BRIDGE_WORKSPACE_ALLOWLIST": ""])
  try write(#"{"schemaVersion":1.0,"workspaceScope":{"mode":"allowlist","workspaceIds":[]}}"#)
  expect(try !DispatcherConfig.load([:], home: home.path).includes("allowed"), "explicit empty scope not runnable")
  do {
    try loaded.assertCurrent(env, home: home.path)
    expect(false, "changed policy still runnable")
  } catch let error as Failure {
    expect(error.description.hasPrefix("CONFIG_RESTART_REQUIRED:"), "wrong policy drift refusal")
  }
  try write(#"{"schemaVersion":1,"workspaceScope":{"mode":"unrestricted"}}"#)
  expect(try DispatcherConfig.load([:], home: home.path).includes("other"), "unrestricted policy not runnable")
  expect(chmod(path.path, 0o640) == 0, "mode fixture could not be made unsafe")
  try refused(invalid)
  for malformed in [
    #"{"schemaVersion":true,"workspaceScope":{"mode":"unrestricted"}}"#,
    #"{"schemaVersion":2,"workspaceScope":{"mode":"unrestricted"}}"#,
    #"{"schemaVersion":1,"workspaceScope":{"mode":"unrestricted","workspaceIds":[]}}"#,
    #"{"schemaVersion":1,"workspaceScope":{"mode":"unrestricted",}}"#,
    #"{"schemaVersion":1,"workspaceScope":{"mode":"unrestricted"},"workspace\u0053cope":{"mode":"allowlist","workspaceIds":[]}}"#,
    #"{"schemaVersion":1,"workspaceScope":{"mode":"allowlist","workspaceIds":["one", ]}}"#,
    #"{"schemaVersion":1,"workspaceScope":{"mode":"allowlist","workspaceIds":["\ufeffone"]}}"#,
    #"{"schemaVersion":1,"workspaceScope":{"mode":"unrestricted"},"leaseDir":null}"#,
    #"{"schemaVersion":1,"workspaceScope":{"mode":"unrestricted"},"intentdDataDir":"relative"}"#,
  ] {
    try write(malformed)
    try refused(invalid)
  }
  try FileManager.default.moveItem(at: path, to: folder.appendingPathComponent("other.json"))
  try write(#"{"schemaVersion":1,"workspaceScope":{"mode":"unrestricted"}}"#)
  let regular = folder.appendingPathComponent("good.json")
  try FileManager.default.moveItem(at: path, to: regular)
  try FileManager.default.createSymbolicLink(at: path, withDestinationURL: regular)
  try refused(invalid)
}

expect(executed == 7, "expected six durable state groups and one policy group")
print("Executed \(executed) fixture groups (including three real crash boundaries).")
