import AppKit
import ApplicationServices

func unlocked() -> Bool {
  guard let session = CGSessionCopyCurrentDictionary() as? [String: Any],
    session[kCGSessionOnConsoleKey as String] as? Bool == true
  else { return false }
  // WindowServer normally omits the locked key in an unlocked Aqua session.
  return session["CGSSessionScreenIsLocked"].map { $0 as? Bool == false } ?? true
}
private func safeScreen() throws {
  guard unlocked() else { throw Failure("Session locked or unavailable; deferring.") }
}
private func value(_ e: AXUIElement, _ key: String) -> CFTypeRef? {
  var raw: CFTypeRef?
  return AXUIElementCopyAttributeValue(e, key as CFString, &raw) == .success ? raw : nil
}
private func element(_ raw: CFTypeRef?) -> AXUIElement? {
  guard let raw, CFGetTypeID(raw) == AXUIElementGetTypeID() else { return nil }
  return (raw as! AXUIElement)
}
private func string(_ e: AXUIElement, _ key: String) -> String? { value(e, key) as? String }
private func search(_ root: AXUIElement, _ match: (AXUIElement) -> Bool) -> AXUIElement? {
  var queue = [root]
  var seen = Set<CFHashCode>()
  var i = 0
  let end = ProcessInfo.processInfo.systemUptime + 2
  while i < queue.count && i < 1200 && ProcessInfo.processInfo.systemUptime < end {
    let e = queue[i]
    i += 1
    guard seen.insert(CFHash(e)).inserted else { continue }
    if match(e) { return e }
    if let children = value(e, kAXChildrenAttribute) as? [AXUIElement] {
      queue.append(contentsOf: children.prefix(max(0, 1500 - queue.count)))
    }
  }
  return nil
}
private func waitFor<T>(_ read: () -> T?) throws -> T {
  let until = ProcessInfo.processInfo.systemUptime + 4
  repeat {
    try safeScreen()
    if let result = read() { return result }
    RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.08))
  } while ProcessInfo.processInfo.systemUptime < until
  throw Failure(
    "Gemini did not reach the expected UI state. Check its open window and Task-mode controls.")
}
private func press(_ e: AXUIElement) throws {
  try safeScreen()
  guard AXUIElementPerformAction(e, kAXPressAction as CFString) == .success else {
    throw Failure("Gemini did not acknowledge the Accessibility press.")
  }
}

final class Gemini: ChatUI {
  private let app: NSRunningApplication
  private let ax: AXUIElement
  init() throws {
    guard AXIsProcessTrusted() else {
      throw Failure(
        "Grant GeminiDispatcher.app Accessibility access in System Settings → Privacy & Security, then restart the helper."
      )
    }
    guard
      let running = NSRunningApplication.runningApplications(
        withBundleIdentifier: "com.google.GeminiMacOS"
      ).first
    else {
      throw Failure("Open Gemini.app and leave a chat window available.")
    }
    app = running
    ax = AXUIElementCreateApplication(running.processIdentifier)
    AXUIElementSetMessagingTimeout(ax, 0.6)
    guard window() != nil else { throw Failure("Open a Gemini chat window first.") }
  }
  private func window() -> AXUIElement? {
    if let focused = element(value(ax, kAXFocusedWindowAttribute)) { return focused }
    if let main = element(value(ax, kAXMainWindowAttribute)) { return main }
    guard let windows = value(ax, kAXWindowsAttribute) as? [AXUIElement], windows.count == 1 else {
      return nil
    }
    return windows[0]
  }
  private func composer() -> AXUIElement? {
    guard let w = window() else { return nil }
    return search(w) {
      string($0, kAXRoleAttribute) == kAXTextAreaRole
        && ["Ask Gemini", "Assign a task"].contains(string($0, kAXDescriptionAttribute) ?? "")
    }
  }
  private func taskComposer() -> AXUIElement? {
    guard let c = composer(), string(c, kAXDescriptionAttribute) == "Assign a task" else {
      return nil
    }
    return c
  }
  private func button(_ id: String) -> AXUIElement? {
    guard let w = window() else { return nil }
    return search(w) {
      string($0, kAXRoleAttribute) == kAXButtonRole && string($0, kAXIdentifierAttribute) == id
    }
  }
  func checkBeforeNewChat() throws {
    try safeScreen()
    if app.isActive {
      guard let c = composer(), string(c, kAXValueAttribute) == "" else {
        throw Failure("Gemini is frontmost with a draft or unknown composer; deferring.")
      }
    }
  }
  func newChat() throws {
    if let bar = element(value(ax, kAXMenuBarAttribute)),
      let file = search(
        bar,
        {
          string($0, kAXRoleAttribute) == kAXMenuBarItemRole
            && string($0, kAXTitleAttribute) == "File"
        }),
      let new = search(
        file,
        {
          string($0, kAXRoleAttribute) == kAXMenuItemRole
            && string($0, kAXTitleAttribute) == "New Chat"
        })
    {
      try checkBeforeNewChat()
      try press(new)
    } else {
      guard let w = window(),
        let new = search(
          w,
          { e in
            string(e, kAXRoleAttribute) == kAXButtonRole
              && [string(e, kAXTitleAttribute), string(e, kAXDescriptionAttribute)]
                .contains { $0?.lowercased() == "new chat" }
          })
      else { throw Failure("Gemini New Chat control not found.") }
      try checkBeforeNewChat()
      try press(new)
    }
    let _: AXUIElement = try waitFor {
      guard let c = self.composer(), string(c, kAXValueAttribute) == "" else { return nil }
      return c
    }
  }
  func prepareTaskComposer() throws {
    if taskComposer() == nil {
      guard let task = button("chat-input-mode-assign") else {
        throw Failure("Task mode selector missing.")
      }
      try checkBeforeNewChat()
      try press(task)
    }
    let _: AXUIElement = try waitFor { self.taskComposer() }
  }
  func write(_ prompt: String) throws {
    try safeScreen()
    var settable = DarwinBoolean(false)
    guard let c = taskComposer(), string(c, kAXValueAttribute) == "",
      AXUIElementIsAttributeSettable(c, kAXValueAttribute as CFString, &settable) == .success,
      settable.boolValue,
      AXUIElementSetAttributeValue(c, kAXValueAttribute as CFString, prompt as CFString) == .success
    else {
      throw Failure("Task composer was not empty and writable. No Submit press.")
    }
  }
  func submit(_ prompt: String) throws {
    let send: AXUIElement = try waitFor {
      guard let b = self.button("send_button"), value(b, kAXEnabledAttribute) as? Bool == true
      else { return nil }
      return b
    }
    guard let c = taskComposer(), string(c, kAXValueAttribute) == prompt else {
      throw Failure("Task text changed; not submitting.")
    }
    try press(send)
  }
  func confirmCleared() -> Bool {
    (try? waitFor { () -> Bool? in
      guard let c = self.composer(), string(c, kAXValueAttribute) == "" else { return nil }
      return true
    }) ?? false
  }
}
