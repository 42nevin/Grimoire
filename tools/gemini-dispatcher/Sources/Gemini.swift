import AppKit
import ApplicationServices

struct ChatHandle<Element: Equatable>: Equatable {
  let window: Element
  let composer: Element
}

func resolveChat<Element: Equatable>(
  focused: () throws -> Element?, main: () throws -> Element?, windows: () throws -> [Element],
  composers: (Element) throws -> [Element]
) throws -> ChatHandle<Element> {
  func resolve(_ window: Element) throws -> ChatHandle<Element>? {
    let found = try composers(window)
    guard found.count <= 1 else { throw Failure("Multiple Gemini composers in one window.") }
    return found.first.map { ChatHandle(window: window, composer: $0) }
  }
  var seen: [Element] = []
  if let candidate = try focused() {
    seen.append(candidate)
    if let chat = try resolve(candidate) { return chat }
  }
  if let candidate = try main(), !seen.contains(candidate) {
    seen.append(candidate)
    if let chat = try resolve(candidate) { return chat }
  }
  var result: ChatHandle<Element>?
  for candidate in try windows() where !seen.contains(candidate) {
    seen.append(candidate)
    if let chat = try resolve(candidate) {
      guard result == nil else { throw Failure("Multiple Gemini chat windows; target is ambiguous.") }
      result = chat
    }
  }
  guard let result else { throw Failure("Open a Gemini window with a chat composer.") }
  return result
}

protocol FolderProbeUI {
  associatedtype Chat
  associatedtype Menu
  associatedtype RowID: Equatable

  func freshTask(after chat: Chat?, draft: String) throws -> Chat
  func require(_ chat: Chat, text: String, writable: Bool) throws
  func openFolders(_ chat: Chat) throws -> Menu
  func readRows(_ menu: Menu) throws -> [FolderRow<RowID>]
  func select(_ row: FolderRow<RowID>, target: CanonicalFolder, from menu: Menu) throws
  func closeFolders(_ menu: Menu) throws
  func stage(_ text: String, in chat: Chat) throws
  func requireSendEnabled(_ chat: Chat) throws
}

func probeFolders<UI: FolderProbeUI>(
  _ ui: UI, target: CanonicalFolder, emit: (String) -> Void
) throws {
  let witness = "Unsent folder diagnostic."
  func inspect(_ chat: UI.Chat, _ body: (UI.Menu, FolderMatcher<UI.RowID>) throws -> Void) throws {
    let menu = try ui.openFolders(chat)
    do {
      try body(menu, FolderMatcher(try ui.readRows(menu)))
    } catch {
      let original = error
      do { try ui.closeFolders(menu) }
      catch { throw Failure("\(original) Menu cleanup failed: \(error)") }
      throw original
    }
    try ui.closeFolders(menu)
  }
  let chat = try ui.freshTask(after: nil, draft: "")
  try ui.require(chat, text: "", writable: true)
  var selected: FolderIdentity?
  try inspect(chat) { menu, matcher in
    let row = try matcher.match(target)
    guard !row.checked, matcher.checked.isEmpty else {
      throw Failure("First fresh Task must be empty and the root unchecked to prove selection.")
    }
    guard let collision = matcher.roots.first(where: { candidate in
      matcher.roots.filter { $0.basename == candidate.basename }.count > 1
    }) else { throw Failure("Connect two disposable same-named roots to witness collision rejection.") }
    do {
      _ = try matcher.match(collision)
      throw ProbeUnexpectedMatch.collision
    } catch FolderMismatch.collision {
      emit("collision_rejected")
    }
    let outside = CanonicalFolder(resolvedPath: "/")!
    do {
      _ = try matcher.match(outside)
      throw ProbeUnexpectedMatch.nonDescendant
    } catch FolderMismatch.nonDescendant {
      emit("non_descendant_rejected")
    }
    try ui.require(chat, text: "", writable: true)
    try ui.select(row, target: target, from: menu)
    selected = row.identity
  }
  guard let selected else { throw Failure("No positive folder selection was observed.") }

  func requireSelection(_ matcher: FolderMatcher<UI.RowID>) throws {
    guard try matcher.match(target).identity == selected, matcher.checked == [selected] else {
      throw Failure("Reopened checked set does not equal the selected root.")
    }
  }
  try ui.require(chat, text: "", writable: true)
  try inspect(chat) { _, matcher in try requireSelection(matcher) }
  try ui.require(chat, text: "", writable: true)
  emit("reopened_checked_set_verified")
  try ui.stage(witness, in: chat)
  try ui.require(chat, text: witness, writable: false)
  try ui.requireSendEnabled(chat)
  try inspect(chat) { _, matcher in
    try requireSelection(matcher)
    try ui.require(chat, text: witness, writable: false)
  }
  try ui.require(chat, text: witness, writable: false)
  try ui.requireSendEnabled(chat)
  // Cancellation itself may change a staged chat. Independently reopen once more to
  // witness that the previous post-staging read and dismissal preserved attachment.
  try inspect(chat) { _, matcher in try requireSelection(matcher) }
  try ui.require(chat, text: witness, writable: false)
  try ui.requireSendEnabled(chat)
  emit("post_staging_checked_set_and_draft_verified")

  let next = try ui.freshTask(after: chat, draft: witness)
  try ui.require(next, text: "", writable: true)
  try inspect(next) { _, matcher in
    guard try matcher.match(target).identity == selected, matcher.checked.isEmpty else {
      throw Failure("Second fresh Task inherited a selection or lost the approved root.")
    }
  }
  try ui.require(next, text: "", writable: true)
  emit("second_fresh_task_initial_state_verified")
}

private enum ProbeUnexpectedMatch: Error { case collision, nonDescendant }

func unlocked() -> Bool {
  guard let session = CGSessionCopyCurrentDictionary() as? [String: Any],
    session[kCGSessionOnConsoleKey as String] as? Bool == true
  else { return false }
  return session["CGSSessionScreenIsLocked"].map { $0 as? Bool == false } ?? true
}

func resolveFolder(_ path: String, home: String) -> CanonicalFolder? {
  let absolute = path.hasPrefix("~/") ? home + String(path.dropFirst()) : path == "~" ? home : path
  guard absolute.hasPrefix("/"), !absolute.utf8.contains(0), let resolved = realpath(absolute, nil)
  else { return nil }
  defer { free(resolved) }
  guard let value = String(validatingUTF8: resolved) else { return nil }
  var directory = ObjCBool(false)
  guard FileManager.default.fileExists(atPath: value, isDirectory: &directory), directory.boolValue
  else { return nil }
  return CanonicalFolder(resolvedPath: value)
}

private struct AXRead {
  let deadline: TimeInterval

  init(deadline: TimeInterval = .infinity) {
    self.deadline = min(deadline, ProcessInfo.processInfo.systemUptime + 2)
  }

  func actions(_ node: AXUIElement) throws -> [String] {
    try check()
    var names: CFArray?
    let result = AXUIElementCopyActionNames(node, &names)
    switch result {
    case .noValue, .actionUnsupported: return []
    case .success:
      guard let names = names as? [String] else { throw Failure("Unexpected AX action list.") }
      return names
    default: throw Failure("Could not read AX actions (AX \(result.rawValue)).")
    }
  }

  func check() throws {
    guard ProcessInfo.processInfo.systemUptime < deadline else {
      throw Failure("Gemini Accessibility read exceeded its deadline.")
    }
  }

  func attr<T>(_ node: AXUIElement, _ key: String, as: T.Type = T.self) throws -> T? {
    try check()
    var raw: CFTypeRef?
    let result = AXUIElementCopyAttributeValue(node, key as CFString, &raw)
    switch result {
    case .noValue, .attributeUnsupported: return nil
    case .success:
      guard let typed = raw as? T else { throw Failure("Unexpected AX type for \(key).") }
      return typed
    default: throw Failure("Could not read \(key) (AX \(result.rawValue)).")
    }
  }

  func nodes(_ root: AXUIElement) throws -> [AXUIElement] {
    var queue = [root]
    var seen = Set<AXUIElement>()
    var nodes: [AXUIElement] = []
    var i = 0
    while i < queue.count {
      try check()
      let node = queue[i]
      i += 1
      if seen.insert(node).inserted {
        nodes.append(node)
        let children: [AXUIElement] = try attr(node, kAXChildrenAttribute) ?? []
        guard children.count <= 1200 - queue.count else {
          throw Failure("Gemini AX tree exceeded its node budget.")
        }
        queue.append(contentsOf: children)
      }
    }
    return nodes
  }

  func unique(_ root: AXUIElement, matching: (AXUIElement) throws -> Bool) throws -> AXUIElement? {
    let found = try nodes(root).filter(matching)
    guard found.count <= 1 else { throw Failure("Gemini exposed ambiguous controls.") }
    return found.first
  }
}

private final class ForegroundWitness: @unchecked Sendable {
  private let baseline = NSWorkspace.shared.frontmostApplication?.processIdentifier
  private let lock = NSLock()
  private var changed = false
  private var observer: NSObjectProtocol?

  init() {
    observer = NSWorkspace.shared.notificationCenter.addObserver(
      forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: nil
    ) { [weak self] event in
      guard let self else { return }
      let activated = event.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
      guard activated?.processIdentifier != baseline else { return }
      lock.lock()
      changed = true
      lock.unlock()
    }
  }

  deinit {
    if let observer { NSWorkspace.shared.notificationCenter.removeObserver(observer) }
  }

  func unchanged(_ current: pid_t?) -> Bool {
    lock.lock()
    defer { lock.unlock() }
    return !changed && baseline != nil && current == baseline
  }
}

final class Gemini: FolderProbeUI {
  typealias Chat = ChatHandle<AXUIElement>
  struct Menu {
    let chat: Chat
    let chip: AXUIElement
    let node: AXUIElement
    let generation: Int
  }
  private let app: NSRunningApplication
  private let ax: AXUIElement
  private let initial: Chat
  private let foreground: ForegroundWitness?
  private let emit: ([String: Any]) -> Void
  private var priorChip: (Chat, AXUIElement)?
  private var menusOpened = 0

  init(probing: Bool = false, emit: @escaping ([String: Any]) -> Void = { _ in }) throws {
    guard AXIsProcessTrusted() else {
      throw Failure("Grant the signed GeminiDispatcher.app Accessibility access, then retry.")
    }
    let running = NSRunningApplication.runningApplications(withBundleIdentifier: "com.google.GeminiMacOS")
    guard running.count == 1, let app = running.first else {
      throw Failure("Open one instance of Gemini.app and leave a chat window available.")
    }
    self.app = app
    self.emit = emit
    let ax = AXUIElementCreateApplication(app.processIdentifier)
    self.ax = ax
    guard AXUIElementSetMessagingTimeout(AXUIElementCreateSystemWide(), 0.6) == .success else {
      throw Failure("Could not set the Gemini Accessibility call timeout.")
    }
    foreground = probing ? ForegroundWitness() : nil
    let read = AXRead()
    initial = try resolveChat(
      focused: { try read.attr(ax, kAXFocusedWindowAttribute) },
      main: { try read.attr(ax, kAXMainWindowAttribute) },
      windows: { try read.attr(ax, kAXWindowsAttribute) ?? [] },
      composers: { try Self.composers(in: $0, read: read) })
  }

  private static func composers(in window: AXUIElement, read: AXRead) throws -> [AXUIElement] {
    try read.nodes(window).filter {
      let role: String? = try read.attr($0, kAXRoleAttribute)
      guard role == kAXTextAreaRole else { return false }
      let description: String? = try read.attr($0, kAXDescriptionAttribute)
      return description == "Ask Gemini" || description == "Assign a task"
    }
  }

  private func focus(_ stage: String) throws {
    let current = NSWorkspace.shared.frontmostApplication?.processIdentifier
    let inactive = !app.isActive && current != app.processIdentifier
    let unchanged = foreground?.unchanged(current) == true
    emit(["event": "focus", "stage": stage, "geminiInactive": inactive, "frontmostUnchanged": unchanged])
    guard unlocked(), !app.isTerminated, inactive, unchanged else {
      throw Failure("Screen session or foreground app changed; Gemini must stay inactive.")
    }
  }

  private func pinnedComposer(in window: AXUIElement, read: AXRead) throws -> AXUIElement? {
    let windows: [AXUIElement]? = try read.attr(ax, kAXWindowsAttribute)
    guard windows?.contains(window) == true else { throw Failure("Pinned Gemini window vanished.") }
    let composers = try Self.composers(in: window, read: read)
    guard composers.count <= 1 else { throw Failure("Pinned window has ambiguous composers.") }
    return composers.first
  }

  private func check(_ chat: Chat, read: AXRead) throws {
    guard try pinnedComposer(in: chat.window, read: read) == chat.composer else {
      throw Failure("Pinned Gemini composer changed.")
    }
  }

  private func control(_ chat: Chat, matching: (AXUIElement, AXRead) throws -> Bool) throws -> AXUIElement {
    let read = AXRead()
    guard let found = try read.unique(chat.window, matching: { node in
      let role: String? = try read.attr(node, kAXRoleAttribute)
      if role != kAXButtonRole { return false }
      return try matching(node, read)
    }) else { throw Failure("Required Gemini control is unavailable.") }
    return found
  }

  private func button(_ id: String, in chat: Chat) throws -> AXUIElement {
    try control(chat) { node, read in try read.attr(node, kAXIdentifierAttribute) == id }
  }

  private func evidenceAction(_ action: String, _ node: AXUIElement, stage: String) throws {
    let id: String? = try AXRead().attr(node, kAXIdentifierAttribute)
    guard id != "send_button" else { throw Failure("Send is forbidden in the folder diagnostic.") }
    try focus("before_" + stage)
    let result = AXUIElementPerformAction(node, action as CFString)
    try focus("after_" + stage)
    guard result == .success else { throw Failure("Gemini rejected \(stage) (AX \(result.rawValue)).") }
  }

  private func wait<T>(_ stage: String, _ sample: (AXRead) throws -> T?) throws -> T {
    let deadline = ProcessInfo.processInfo.systemUptime + 3
    while ProcessInfo.processInfo.systemUptime < deadline {
      try focus(stage)
      if let result = try sample(AXRead(deadline: deadline)) { return result }
      RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.08))
    }
    throw Failure("Gemini did not expose \(stage).")
  }

  func freshTask(after previous: Chat?, draft: String) throws -> Chat {
    let old = previous ?? initial
    let new = try control(old) { node, read in
      let title: String? = try read.attr(node, kAXTitleAttribute)
      let label: String? = try read.attr(node, kAXDescriptionAttribute)
      return title?.lowercased() == "new chat" || label?.lowercased() == "new chat"
    }
    let read = AXRead()
    try check(old, read: read)
    guard try read.attr(old.composer, kAXValueAttribute) == draft else {
      throw Failure("New Chat would replace an unknown or user-written draft.")
    }
    try evidenceAction(kAXPressAction, new, stage: "new_chat")
    let fresh: AXUIElement = try wait("fresh_empty_composer") { read in
      guard let composer = try self.pinnedComposer(in: old.window, read: read),
        composer != old.composer, try read.attr(composer, kAXValueAttribute) == ""
      else { return nil }
      return composer
    }
    let chat = Chat(window: old.window, composer: fresh)
    if try AXRead().attr(fresh, kAXDescriptionAttribute) != "Assign a task" {
      let task = try button("chat-input-mode-assign", in: chat)
      try check(chat, read: AXRead())
      guard try AXRead().attr(fresh, kAXValueAttribute) == "" else {
        throw Failure("New chat draft changed before switching to Task mode.")
      }
      try evidenceAction(kAXPressAction, task, stage: "task_mode")
    }
    return try wait("empty_task_composer") { read in
      guard let composer = try self.pinnedComposer(in: old.window, read: read),
        composer != old.composer,
        try read.attr(composer, kAXDescriptionAttribute) == "Assign a task",
        try read.attr(composer, kAXValueAttribute) == ""
      else { return nil }
      return Chat(window: old.window, composer: composer)
    }
  }

  func require(_ chat: Chat, text: String, writable: Bool) throws {
    let read = AXRead()
    try check(chat, read: read)
    let current: String? = try read.attr(chat.composer, kAXValueAttribute)
    guard try read.attr(chat.composer, kAXDescriptionAttribute) == "Assign a task",
      current.map({ $0.utf8.elementsEqual(text.utf8) }) == true
    else { throw Failure("Task mode or pinned composer text changed.") }
    if writable {
      try read.check()
      var settable = DarwinBoolean(false)
      guard AXUIElementIsAttributeSettable(chat.composer, kAXValueAttribute as CFString, &settable) == .success,
        settable.boolValue
      else { throw Failure("Task composer is not writable.") }
    }
    try focus("composer_readback")
  }

  private func shownMenu(_ chip: AXUIElement, read: AXRead) throws -> AXUIElement? {
    if let shown: AXUIElement = try read.attr(chip, kAXShownMenuUIElementAttribute) {
      guard try read.attr(shown, kAXRoleAttribute) == kAXMenuRole else {
        throw Failure("Folders chip did not expose an AXMenu.")
      }
      return shown
    }
    return try read.unique(chip) { try read.attr($0, kAXRoleAttribute) == kAXMenuRole }
  }

  func openFolders(_ chat: Chat) throws -> Menu {
    let chip: AXUIElement
    if let (prior, candidate) = priorChip, prior == chat,
      try AXRead().nodes(chat.window).contains(candidate)
    {
      chip = candidate
    } else {
      chip = try control(chat) { node, read in try read.attr(node, kAXDescriptionAttribute) == "Folders" }
    }
    let read = AXRead()
    try check(chat, read: read)
    guard try shownMenu(chip, read: read) == nil else {
      throw Failure("Folders menu was already open; cannot witness an independent reopen.")
    }
    try evidenceAction(kAXPressAction, chip, stage: "open_folders")
    let node: AXUIElement = try wait("menu_bound_to_folders_chip") { read in
      try self.shownMenu(chip, read: read)
    }
    priorChip = (chat, chip)
    menusOpened += 1
    emit(["event": "menu_opened", "generation": menusOpened])
    return Menu(chat: chat, chip: chip, node: node, generation: menusOpened)
  }

  func readRows(_ menu: Menu) throws -> [FolderRow<AXUIElement>] {
    let read = AXRead()
    guard try shownMenu(menu.chip, read: read) == menu.node else {
      throw Failure("Folders menu instance changed.")
    }
    let nodes = try read.nodes(menu.node)
    var rows: [FolderRow<AXUIElement>] = []
    for node in nodes.dropFirst() {
      let role: String? = try read.attr(node, kAXRoleAttribute)
      let id: String? = try read.attr(node, kAXIdentifierAttribute)
      let title: String? = try read.attr(node, kAXTitleAttribute)
      let label: String? = try read.attr(node, kAXDescriptionAttribute)
      if role == kAXScrollAreaRole || role == kAXTableRole || role == kAXOutlineRole {
        let all: [AXUIElement]? = try read.attr(node, kAXRowsAttribute)
        let count: Int? = try read.attr(node, kAXRowCountAttribute)
        guard let all, all.count == count, all.allSatisfy(nodes.contains) else {
          throw Failure("Cannot prove that the scrollable menu exposes its complete row set.")
        }
        continue
      }
      if role == kAXGroupRole || role == kAXStaticTextRole || role == kAXImageRole
        || role == kAXScrollBarRole {
        guard try !read.actions(node).contains(kAXPressAction) else {
          throw Failure("Unrecognized pressable item in the folder menu.")
        }
        continue
      }
      if role == kAXTextFieldRole && [title, label].contains("Search folders") { continue }
      if role == kAXMenuItemRole && [title, label].contains(where: {
        ["Add new folder…", "Add new folder..."].contains($0 ?? "")
      }) { continue }
      if role == "AXSeparator" { continue }

      let mark: String? = try read.attr(node, kAXMenuItemMarkCharAttribute)
      // Some menus wrap search and scrolling views in non-actionable menu items.
      if role == kAXMenuItemRole && mark == nil, try read.actions(node).isEmpty {
        let children: [AXUIElement] = try read.attr(node, kAXChildrenAttribute) ?? []
        if !children.isEmpty { continue }
      }
      let help: String? = try read.attr(node, kAXHelpAttribute)
      // AXSelected is highlight, not attachment. Checkboxes use their explicit binary AXValue.
      let checkValue: Int? = role == kAXCheckBoxRole ? try read.attr(node, kAXValueAttribute) : nil
      var details: [String: Any] = [
        "event": "row", "generation": menu.generation, "ordinal": rows.count,
      ]
      details["role"] = role
      details["identifier"] = id
      details["title"] = title
      details["description"] = label
      details["help"] = help
      details["mark"] = mark
      details["checkboxValue"] = checkValue
      emit(details)
      let checked: Bool
      if role == kAXMenuItemRole && mark == "" || role == kAXCheckBoxRole && checkValue == 0 {
        checked = false
      } else if role == kAXMenuItemRole && ["✓", "✔"].contains(mark ?? "")
        || role == kAXCheckBoxRole && checkValue == 1 {
        checked = true
      } else {
        throw Failure("A folder row has no explicit binary check state.")
      }
      let identity: FolderIdentity
      if [title, label].contains("All files") {
        identity = .allFiles
      } else {
        let paths = [title, label, help, id].compactMap({ $0 }).filter {
          $0.hasPrefix("/") || $0.hasPrefix("~/") || $0 == "~"
        }
        let roots = paths.compactMap { resolveFolder($0, home: NSHomeDirectory()) }
        guard paths.count == roots.count, Set(roots).count == 1, let root = roots.first else {
          throw Failure("Folder row identity is missing, basename-only, or inconsistent.")
        }
        identity = .approved(root)
      }
      var resolved: [String: Any] = [
        "event": "row_proof", "generation": menu.generation, "ordinal": rows.count, "checked": checked,
      ]
      switch identity {
      case .approved(let root):
        resolved["canonicalPath"] = "/" + root.components.map { String(decoding: $0, as: UTF8.self) }.joined(separator: "/")
      case .allFiles: resolved["allFiles"] = true
      }
      emit(resolved)
      rows.append(FolderRow(id: node, identity: identity, checked: checked))
    }
    try focus("row_readback")
    return rows
  }

  func select(_ row: FolderRow<AXUIElement>, target: CanonicalFolder, from menu: Menu) throws {
    let live = try FolderMatcher(readRows(menu))
    guard case .approved = row.identity, live.checked.isEmpty else {
      throw Failure("Folder selection changed before the press.")
    }
    let actual = try live.match(target)
    guard actual.id == row.id, actual.identity == row.identity, !actual.checked else {
      throw Failure("Selected row was replaced before the press.")
    }
    try check(menu.chat, read: AXRead())
    try evidenceAction(kAXPressAction, actual.id, stage: "select_approved_root")
  }

  func closeFolders(_ menu: Menu) throws {
    try focus("close_folders")
    let read = AXRead()
    try check(menu.chat, read: read)
    if let visible = try shownMenu(menu.chip, read: read) {
      guard visible == menu.node else { throw Failure("Will not close a different menu.") }
      try evidenceAction(kAXCancelAction, visible, stage: "dismiss_folders")
    }
    let _: Bool = try wait("folders_closed") { read in
      try self.shownMenu(menu.chip, read: read) == nil ? true : nil
    }
  }

  func stage(_ text: String, in chat: Chat) throws {
    try require(chat, text: "", writable: true)
    let result = AXUIElementSetAttributeValue(
      chat.composer, kAXValueAttribute as CFString, text as CFString)
    try focus("after_stage")
    guard result == .success else { throw Failure("Could not stage diagnostic text.") }
  }

  func requireSendEnabled(_ chat: Chat) throws {
    let send = try button("send_button", in: chat)
    let read = AXRead()
    try check(chat, read: read)
    guard try read.attr(send, kAXEnabledAttribute) == true else {
      throw Failure("Unsent diagnostic text did not enable Send.")
    }
    try focus("send_enabled_read_only")
  }
}
