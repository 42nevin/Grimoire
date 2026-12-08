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
private func prompt(_ key: Key) -> String {
  "Use intent-bridge claim_handoff for exact noteId \(key.note). Stop unless claimed:true. Work only on its acceptance criteria in the matching connected folder. Pass the returned claimToken to post_report, set_status complete or blocked, then notify_agent. Stop on token rejection."
}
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
  let keys = [
    "HOME", "TMPDIR", "PATH", "USER", "LOGNAME", "INTENTD_BIN", "INTENTD_DATA_DIR",
    "INTENT_BRIDGE_WORKSPACE_ALLOWLIST",
  ]
  let env = Dictionary(
    uniqueKeysWithValues: keys.compactMap { key -> (String, String)? in
      getenv(key).map { (key, String(cString: $0)) }
    })
  let daemon = IntentReader(env)
  var cooldown = Cooldown()
  func pass() throws {
    guard unlocked() else {
      log("Deferred: session locked or unavailable.")
      return
    }
    let items = try daemon.snapshot()
    if options.mode == .probe {
      _ = try Gemini()
      log(
        "Probe OK: Intent scan completed and a trusted Gemini window is available. No UI actions performed."
      )
      return
    }
    let now = ProcessInfo.processInfo.systemUptime
    guard let decision = cooldown.next(items, now: now, capacity: options.capacity) else {
      if options.once || options.mode == .dryRun {
        log("No eligible send: check workspace scope, status, capacity and cooldown.")
      }
      return
    }
    switch decision {
    case .warn(let k):
      log("Needs attention: note \(k.note) rev \(k.rev) remains unclaimed.")
      if options.mode != .dryRun {
        try notify(
          "Note \(k.note) is still unclaimed after two attempts. Check the Gemini chat and connector."
        )
      }
    case .send(let k):
      if options.mode == .dryRun {
        log("Would send note \(k.note), revision \(k.rev), workspace \(k.workspace).")
        return
      }
      let instruction = prompt(k)
      if options.mode == .notifyOnly {
        guard unlocked() else { return }
        let board = NSPasteboard.general
        board.clearContents()
        guard board.setString(instruction, forType: .string) else {
          throw Failure("Could not copy manual prompt.")
        }
        cooldown.sent(k, now: now)
        try notify("Prompt copied for \(k.note). Paste it in a new Gemini Task chat.")
        return
      }
      let gemini = try Gemini()
      try gemini.checkBeforeNewChat()  // A human draft or missing grant must not consume attempts.
      // From the first UI mutation onward an acknowledgement may be lost. Count the attempt conservatively.
      cooldown.sent(k, now: now)
      let cleared = try submitTask(instruction, gemini)
      guard cleared else {
        throw Failure("Submit attempted; composer clearing not confirmed. Cooldown applies.")
      }
      log("Submitted note \(k.note) rev \(k.rev); composer cleared. Awaiting the Intent claim.")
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

if CommandLine.arguments.dropFirst() == ["--help"] {
  print(
    "GeminiDispatcher [--probe | --dry-run | --notify-only] [--once] [--poll-seconds N] [--max-in-progress N]"
  )
} else {
  do { try run(Options(Array(CommandLine.arguments.dropFirst()))) } catch {
    log(String(describing: error))
    exit(1)
  }
}
