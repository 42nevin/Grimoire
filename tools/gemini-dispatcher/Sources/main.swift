import AppKit
import UserNotifications

private enum Mode: String {
  case dispatch, probe, probeFolders = "probe-folders", dryRun = "dry-run", notifyOnly = "notify-only"
  case validateConfig = "validate-config"
}
private struct Options {
  var mode = Mode.dispatch, once = false
  var targetFolder: String?
  var isolatedHome: String?
  var capacity = 1, interval: TimeInterval = 5
  init(_ argv: [String]) throws {
    let isolatedModeError = Failure(
      "ISOLATED_HOME_FORBIDDEN_MODE: use --isolated-home only with --validate-config or --probe-folders")
    let requestsIsolation = argv.contains("--isolated-home")
    if requestsIsolation && argv.contains("--once") { throw isolatedModeError }
    var args = argv.makeIterator()
    while let arg = args.next() {
      if arg.hasPrefix("--"), let selected = Mode(rawValue: String(arg.dropFirst(2))),
        selected != .dispatch
      {
        guard mode == .dispatch else {
          if requestsIsolation { throw isolatedModeError }
          throw Failure("Select only one dispatcher mode.")
        }
        mode = selected
        continue
      }
      switch arg {
      case "--isolated-home":
        guard isolatedHome == nil, let path = args.next(), !path.isEmpty, !path.hasPrefix("--") else {
          throw IsolatedHome.invalid("expected one absolute scratch directory")
        }
        isolatedHome = path
      case "--target-folder":
        guard targetFolder == nil, let path = args.next(), !path.isEmpty, !path.hasPrefix("--") else {
          throw Failure("Expected one path for --target-folder.")
        }
        targetFolder = path
      case "--once": once = true
      case "--max-in-progress":
        guard let s = args.next(), let n = Int(s), n > 0 else {
          throw Failure("Expected positive --max-in-progress.")
        }
        capacity = n
      case "--poll-seconds":
        guard let s = args.next(), let n = Double(s), (1...3600).contains(n) else {
          throw Failure("Expected --poll-seconds between 1 and 3600.")
        }
        interval = n
      default: throw Failure("Unknown argument: \(arg)")
      }
    }
    if isolatedHome != nil, mode != .validateConfig && mode != .probeFolders {
      throw isolatedModeError
    }
    if mode == .validateConfig, argv.count != (isolatedHome == nil ? 1 : 3) {
      throw Failure("--validate-config accepts only an optional --isolated-home directory.")
    }
    guard targetFolder == nil || mode == .probeFolders else {
      throw Failure("--target-folder requires --probe-folders.")
    }
  }
}

func poll(once: Bool, interval: TimeInterval, pass: () throws -> Void,
  alert: (String) -> Void, sleep: (TimeInterval) throws -> Void
) throws {
  var delay: TimeInterval = 5
  var errors: Set<String> = []
  repeat {
    let next: TimeInterval
    do {
      try pass()
      if once { return }
      delay = 5
      errors.removeAll()
      next = interval
    } catch {
      if once { throw error }
      let message = (error as? FolderMismatch)?.rawValue ?? String(describing: error)
      if errors.count < 16 && errors.insert(message).inserted { alert(message) }
      next = delay
      delay = min(delay * 2, 60)
    }
    try sleep(next)
  } while true
}

private func log(_ text: String) { FileHandle.standardError.write(Data((text + "\n").utf8)) }
// Never use a shell/AppleScript to show a notification. A receipt means enqueued, not displayed.
private func notify(_ message: String) throws {
  let center = UNUserNotificationCenter.current()
  let done = DispatchSemaphore(value: 0)
  final class ResultBox: @unchecked Sendable { var error: String? }
  let result = ResultBox()
  center.requestAuthorization(options: [.alert]) { allowed, error in
    guard allowed, error == nil else {
      result.error = "Enable Gemini Dispatcher in System Settings → Notifications."
      done.signal()
      return
    }
    let content = UNMutableNotificationContent()
    content.title = "Gemini handoff"
    content.body = message
    center.add(UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil))
    { error in
      result.error = error?.localizedDescription
      done.signal()
    }
  }
  let end = ProcessInfo.processInfo.systemUptime + 15
  while done.wait(timeout: .now()) != .success {
    guard ProcessInfo.processInfo.systemUptime < end else {
      throw Failure("Timed out waiting for notification permission or delivery.")
    }
    RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.05))
  }
  if let error = result.error { throw Failure(error) }
}
private func run(_ options: Options, env: [String: String]) throws {
  let home = dispatcherHome(env)
  let policy = try DispatcherConfig.load(env, home: home)
  let directory = DispatcherPaths.path(in: home, DispatcherPaths.stateFolders)
  try FileManager.default.createDirectory(atPath: directory, withIntermediateDirectories: true,
    attributes: [.posixPermissions: 0o700])
  let state = try StateStore(directory: directory)
  defer { withExtendedLifetime(state) {} }
  if options.mode == .probeFolders {
    try policy.assertCurrent(env, home: home)
    try runFolderDiagnostic(options.targetFolder)
    return
  }
  let daemon = IntentReader(env, home: home, policy: policy)
  var offered: Set<Key> = []
  func pass() throws {
    if options.mode == .probe {
      guard unlocked() else { throw Failure("Deferred: session locked or unavailable.") }
      _ = try daemon.snapshot()
      _ = try Gemini()
      log("Probe OK: Intent scan completed and a trusted Gemini window is available. No UI actions performed.")
      return
    }
    let items = try daemon.snapshot()
    let now = Date()
    guard let decision = try state.next(items, now: now, capacity: options.capacity, alreadyOffered: offered) else {
      if options.once || options.mode == .dryRun {
        log("No eligible handoff: check workspace scope, status, capacity and cooldown.")
      }
      return
    }
    try policy.assertCurrent(env, home: home)
    switch decision {
    case .warn(let key):
      if options.mode != .dryRun {
        guard try state.takeAlert(for: key, now: now) else { return }
      }
      log("Needs attention: note \(key.note) rev \(key.rev) remains unclaimed; check the Gemini chat before any manual retry.")
      if options.mode == .notifyOnly { try notify("Check the Gemini chat for note \(key.note) before retrying.") }
    case .prepare(let item):
      let key = item.key
      if options.mode == .dryRun {
        log("Eligible handoff: note \(key.note), revision \(key.rev), workspace \(key.workspace).")
        return
      }
      guard options.mode == .notifyOnly else {
        offered.insert(key)
        log("Manual Send required for note \(key.note); use --notify-only to copy the worker prompt.")
        return
      }
      guard unlocked() else { return }
      let instruction = try workerPrompt(item)
      let board = NSPasteboard.general
      board.clearContents()
      guard board.setString(instruction, forType: .string) else { throw Failure("Could not copy manual prompt.") }
      offered.insert(key)
      try notify("Prompt copied for \(key.note). Connect the correct folder and paste it in a new Gemini Task chat.")
    }
  }
  try poll(once: options.once || options.mode == .probe, interval: options.interval,
    pass: pass, alert: log, sleep: Thread.sleep(forTimeInterval:))
}

func folderDiagnosticFailure(_ error: Error) -> (reason: String, event: [String: Any]) {
  let reason = (error as? FolderMismatch)?.rawValue ?? String(describing: error)
  var result: [String: Any] = ["event": "result", "status": "UNSUPPORTED", "reason": reason, "sendPresses": 0]
  if error is InconclusiveFreshChat { result["disposition"] = InconclusiveFreshChat.disposition }
  return (reason, result)
}

private func runFolderDiagnostic(_ path: String?) throws {
  func emit(_ fields: [String: Any]) {
    do {
      let json = try JSONSerialization.data(withJSONObject: fields, options: [.sortedKeys])
      print(String(decoding: json, as: UTF8.self))
    } catch {
      log("Could not encode folder diagnostic evidence: \(error)")
    }
  }
  do {
    guard let path, let target = resolveFolder(path, home: NSHomeDirectory()) else {
      throw Failure("Provide an existing absolute or ~/ path with --target-folder. No UI actions performed.")
    }
    let ui = try Gemini(probing: true, emit: emit)
    try probeFolders(ui, target: target) { emit(["event": $0]) }
    emit(["event": "result", "status": "SUPPORTED", "sendPresses": 0])
  } catch {
    let failure = folderDiagnosticFailure(error)
    emit(failure.event)
    throw Failure(failure.reason)
  }
}

private func dispatcherHome(_ env: [String: String]) -> String {
  env["HOME"].flatMap { $0.isEmpty ? nil : $0 } ?? NSHomeDirectory()
}

private struct IsolatedConfigWitness: Encodable {
  let event = "isolated_config_validated"
  let configSha256: String
  let isolatedHome: String
}

func runDispatcherCLI(
  _ arguments: [String], env: [String: String],
  loginHomes: () throws -> [String] = IsolatedHome.loginHomes,
  configConsumerFD: (Int32) throws -> Int32 = { $0 },
  stateConsumerFD: (Int32) throws -> Int32 = { $0 },
  fileIO: IsolatedFileIO = .system,
  writeWitness: (Data) throws -> Void = { try FileHandle.standardOutput.write(contentsOf: $0) },
  folderDiagnostic: (String?) throws -> Void = runFolderDiagnostic
) throws {
  let options = try Options(arguments)
  guard let path = options.isolatedHome else {
    if options.mode == .validateConfig {
      _ = try DispatcherConfig.load(env, home: dispatcherHome(env))
    } else {
      try run(options, env: env)
    }
    return
  }
  try DispatcherConfig.checkLegacyEnvironment(env)
  let home = try IsolatedHome(path, loginHomes: loginHomes(), fileIO: fileIO)
  let validated = try home.loadConfig(using: configConsumerFD)
  func emitWitness() throws {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
    var data = try encoder.encode(IsolatedConfigWitness(configSha256: validated.sha256, isolatedHome: home.path))
    data.append(10)
    try writeWitness(data)
  }
  if options.mode == .validateConfig {
    try emitWitness()
    return
  }
  try home.assertCurrent(validated)
  let directory = try home.stateDirectory()
  let state = try StateStore(isolated: directory, using: stateConsumerFD(directory.fd), io: fileIO)
  defer { withExtendedLifetime(state) {} }
  try home.assertCurrent(validated)
  try emitWitness()
  try folderDiagnostic(options.targetFolder)
}

#if DISPATCHER_TEST
try runFolderProbeTests()
try runIsolatedProbeTests()
try runSharedIsolationReplays()
#else
if CommandLine.arguments.dropFirst() == ["--help"] {
  print(
    "GeminiDispatcher [--probe | --dry-run | --notify-only] [--once] [--poll-seconds N] [--max-in-progress N]\nGeminiDispatcher --probe-folders [--isolated-home <absolute dir>] --target-folder <path>\nGeminiDispatcher --validate-config [--isolated-home <absolute dir>]"
  )
} else {
  do {
    try runDispatcherCLI(Array(CommandLine.arguments.dropFirst()), env: ProcessInfo.processInfo.environment)
  } catch {
    log(String(describing: error))
    exit(1)
  }
}
#endif
