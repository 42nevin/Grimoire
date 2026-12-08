import AppKit
import UserNotifications

private enum Mode { case dispatch, probe, dryRun, notifyOnly }
private struct Options {
  var mode = Mode.dispatch, once = false
  var capacity = 1, interval: TimeInterval = 5
  init(_ argv: [String]) throws {
    var args = argv.makeIterator()
    while let arg = args.next() {
      switch arg {
      case "--probe", "--dry-run", "--notify-only":
        guard mode == .dispatch else { throw Failure("Select only one dispatcher mode.") }
        mode = arg == "--probe" ? .probe : arg == "--dry-run" ? .dryRun : .notifyOnly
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
  }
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
private func run(_ options: Options) throws {
  let env = ProcessInfo.processInfo.environment
  let home = dispatcherHome(env)
  let policy = try DispatcherConfig.load(env, home: home)
  let daemon = IntentReader(env, home: home, policy: policy)
  let directory = home + "/Library/Application Support/gemini-dispatcher"
  try FileManager.default.createDirectory(atPath: directory, withIntermediateDirectories: true,
    attributes: [.posixPermissions: 0o700])
  let state = try StateStore(directory: directory)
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
      try policy.assertCurrent(env, home: home)
      let instruction = try workerPrompt(item)
      let board = NSPasteboard.general
      board.clearContents()
      guard board.setString(instruction, forType: .string) else { throw Failure("Could not copy manual prompt.") }
      offered.insert(key)
      try notify("Prompt copied for \(key.note). Connect the correct folder and paste it in a new Gemini Task chat.")
    }
  }
  repeat {
    do { try pass() } catch {
      if options.once || options.mode == .probe { throw error }
      log(String(describing: error))
    }
    if options.once || options.mode == .probe { break }
    Thread.sleep(forTimeInterval: options.interval)
  } while true
}

private func dispatcherHome(_ env: [String: String]) -> String {
  env["HOME"].flatMap { $0.isEmpty ? nil : $0 } ?? NSHomeDirectory()
}

if CommandLine.arguments.dropFirst() == ["--help"] {
  print(
    "GeminiDispatcher [--probe | --dry-run | --notify-only] [--once] [--poll-seconds N] [--max-in-progress N]"
  )
} else {
  do {
    let args = Array(CommandLine.arguments.dropFirst())
    if args == ["--validate-config"] {
      let env = ProcessInfo.processInfo.environment
      _ = try DispatcherConfig.load(env, home: dispatcherHome(env))
    } else {
      try run(Options(args))
    }
  } catch {
    log(String(describing: error))
    exit(1)
  }
}
