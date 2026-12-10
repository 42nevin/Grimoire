import AppKit
import ApplicationServices

struct ChatHandle<Element: Equatable>: Equatable {
  let window: Element
  let composer: Element
}

struct FoldersChipCache<Element: Equatable> {
  private var prior: (ChatHandle<Element>, Element)?

  mutating func finishFreshChat(window: Element, composer: Element) -> ChatHandle<Element> {
    // SwiftUI can reuse both handles across chats; equality does not establish chip continuity.
    prior = nil
    return ChatHandle(window: window, composer: composer)
  }

  func resolve(in chat: ChatHandle<Element>, reachable: (Element) throws -> Bool,
    unique: () throws -> Element
  ) throws -> Element {
    if let (cachedChat, chip) = prior, cachedChat == chat, try reachable(chip) { return chip }
    return try unique()
  }

  mutating func remember(_ chip: Element, in chat: ChatHandle<Element>) { prior = (chat, chip) }
}

private enum FreshProbeOutcome: String, CaseIterable {
  case noMatch, sameElement, replacementValueMissing, replacementNonempty, accepted, walkDeadline
}

enum FreshChatWitness: String {
  case replacedEmpty = "replaced_empty"
  case reusedDraftCleared = "reused_draft_cleared"
  case reusedFromExistingChat = "reused_from_existing_chat"
}

struct FreshComposer<Element: Equatable>: Equatable {
  let composer: Element
  let witness: FreshChatWitness

  func taskComposer(replacing previous: Element, find: () throws -> Element?,
    description: (Element) throws -> String?, value: (Element) throws -> String?
  ) throws -> Element? {
    guard let candidate = try find(),
      candidate != previous || (witness != .replacedEmpty && candidate == composer),
      try description(candidate) == "Assign a task", try value(candidate) == ""
    else { return nil }
    return candidate
  }
}

struct FreshChatSnapshot {
  private enum Mode: String { case ask, task, other, missing }
  static let roles = ["AXScrollArea", "AXWebArea", "AXList", "AXStaticText", "AXGroup", "AXButton", "AXTextArea"]
  private let newChatEnabled: Bool?
  private let mode: Mode
  private let title: String
  private let roleHistogram: [String: Int]
  private let foldersChipPresent: Bool

  init(newChatEnabled: Bool?, composerDescription: String?, windowTitle: String?, roles: [String: Int],
    foldersChipPresent: Bool
  ) {
    self.newChatEnabled = newChatEnabled
    switch composerDescription {
    case "Ask Gemini": mode = .ask
    case "Assign a task": mode = .task
    case nil: mode = .missing
    default: mode = .other
    }
    title = windowTitle ?? ""
    roleHistogram = Dictionary(uniqueKeysWithValues: Self.roles.map { ($0, roles[$0, default: 0]) })
    self.foldersChipPresent = foldersChipPresent
  }

  func ambiguity(comparedTo after: Self, samples: Int, outcomes: [String: Int]) -> [String: Any] {
    ["event": "fresh_chat_ambiguity", "disposition": "INCONCLUSIVE_FRESH_CHAT_WITNESS",
      "priorDraftNonEmpty": false,
      "newChatEnabledBefore": newChatEnabled.map { $0 as Any } ?? NSNull(),
      "newChatEnabledAfter": after.newChatEnabled.map { $0 as Any } ?? NSNull(),
      "composerModeBefore": mode.rawValue, "composerModeAfter": after.mode.rawValue,
      "windowTitleChanged": !title.utf8.elementsEqual(after.title.utf8),
      "windowTitleEmptyBefore": title.isEmpty, "windowTitleEmptyAfter": after.title.isEmpty,
      "roleHistogramBefore": roleHistogram, "roleHistogramAfter": after.roleHistogram,
      "foldersChipPresentBefore": foldersChipPresent, "foldersChipPresentAfter": after.foldersChipPresent,
      "samples": samples, "outcomes": outcomes]
  }
}

struct FreshComposerTimeout: Error, CustomStringConvertible {
  let description: String
}

struct InconclusiveFreshChat: Error, CustomStringConvertible {
  static let disposition = "INCONCLUSIVE_FRESH_CHAT_WITNESS"
  let description: String
}

struct FocusSessionFailure: Error, CustomStringConvertible {
  let description = "Screen session or foreground app changed; Gemini must stay inactive."
}

enum ComposerDescription: String {
  case ask = "ask_gemini", task = "assign_a_task", other, missing

  init(_ label: String?) {
    switch label {
    case "Ask Gemini": self = .ask
    case "Assign a task": self = .task
    case nil: self = .missing
    default: self = .other
    }
  }

  var isFreshMode: Bool { self == .ask || self == .task }
}

struct ComposerInput<Element> {
  enum ValueState: String { case empty, nonempty, missing }
  let element: Element
  let isTextArea: Bool
  let editable: Bool
  let state: ValueState
  let descriptionClass: ComposerDescription
  private let safeUiLabel: String
  private let safeIdentifier: String
  private let safeSubrole: String

  init(element: Element, isTextArea: Bool, editable: Bool, value: String?,
    label: String?, identifier: String? = nil, subrole: String? = nil
  ) {
    self.element = element
    self.isTextArea = isTextArea
    self.editable = editable
    state = value.map { $0.isEmpty ? .empty : .nonempty } ?? .missing
    descriptionClass = ComposerDescription(label)
    // Only known UI strings may leave the process, even if arbitrary text fits the character policy.
    safeUiLabel = state == .empty && ["Ask Gemini", "Assign a task", "Ask a follow-up"].contains(label ?? "")
      ? label ?? "<redacted>" : "<redacted>"
    safeIdentifier = identifier == "chat-input" ? "chat-input" : "<redacted>"
    safeSubrole = safeAXSubrole(subrole)
  }

  var diagnostic: [String: Any] {
    ["valueState": state.rawValue, "editable": editable, "axIdentifier": safeIdentifier,
      "axSubrole": safeSubrole, "descriptionClass": descriptionClass.rawValue, "safeUiLabel": safeUiLabel]
  }
}

struct ComposerInventory<Element: Equatable> {
  let window: Element
  let inputs: [ComposerInput<Element>]
  let newChatButtons: [Element]
  let newChatEnabled: Bool?
  let foldersPresent: Bool
  let taskModePresent: Bool
  let roles: [String: Int]

  private var textAreas: [ComposerInput<Element>] { inputs.filter(\.isTextArea) }
  private var unsafeInputs: Int { inputs.filter { $0.editable && $0.state != .empty }.count }

  func report(windowCount: Int, ordinal: Int) -> [String: Any] {
    ["event": "window_composer_inventory", "windowCount": windowCount, "windowOrdinal": ordinal,
      "textAreaCount": textAreas.count, "editableNonEmptyInputCount": unsafeInputs,
      "newChatButtonPresent": !newChatButtons.isEmpty, "newChatButtonEnabled": newChatEnabled.map { $0 as Any } ?? NSNull(),
      "foldersChipPresent": foldersPresent, "taskModeButtonPresent": taskModePresent,
      "roleHistogram": Dictionary(uniqueKeysWithValues: FreshChatSnapshot.roles.map { ($0, roles[$0, default: 0]) }),
      "textAreas": textAreas.map(\.diagnostic)]
  }

  func existingEntry(windowCount: Int) throws -> (chat: ChatHandle<Element>, newChat: Element) {
    guard windowCount == 1, textAreas.count == 1, unsafeInputs == 0,
      let area = textAreas.first, area.descriptionClass == .other, area.state == .empty,
      newChatButtons.count == 1, let button = newChatButtons.first
    else { throw Failure("Existing Gemini chat has no unambiguous draft-safe entry.") }
    return (ChatHandle(window: window, composer: area.element), button)
  }
}

struct NoGeminiComposer: Error, CustomStringConvertible {
  let description = "Open a Gemini window with a chat composer."
}

func resolveProbeChat<Element: Equatable>(windowCount: Int, inventories: [Result<ComposerInventory<Element>, Error>],
  emit: ([String: Any]) -> Void, fresh: () throws -> ChatHandle<Element>
) throws -> (chat: ChatHandle<Element>, existingButton: Element?) {
  if inventories.isEmpty { emit(["event": "window_composer_inventory", "windowCount": windowCount]) }
  for (ordinal, snapshot) in inventories.prefix(4).enumerated() {
    switch snapshot {
    case .success(let inventory): emit(inventory.report(windowCount: windowCount, ordinal: ordinal))
    case .failure:
      emit(["event": "window_composer_inventory", "windowCount": windowCount, "windowOrdinal": ordinal, "status": "unavailable"])
    }
  }
  do { return (try fresh(), nil) }
  catch is NoGeminiComposer {
    guard windowCount == 1, inventories.count == 1 else { throw NoGeminiComposer() }
    let entry = try inventories[0].get().existingEntry(windowCount: windowCount)
    return (entry.chat, entry.newChat)
  }
}

func pressExistingChat<Element: Equatable>(_ old: ChatHandle<Element>, button: Element,
  windows: () throws -> [Element], inventory: (Element) throws -> ComposerInventory<Element>,
  inputValue: (Element) throws -> String?, newChatButtons: (Element) throws -> [Element],
  buttonAttribute: (Element, String) throws -> String?, focus: (String) throws -> Void,
  finalGuard: () throws -> Void, perform: (Element) -> AXError, emit: ([String: Any]) -> Void
) throws {
  func requireSingleton() throws {
    let liveWindows = try windows()
    guard liveWindows == [old.window] else {
      emit(["event": "window_composer_inventory", "windowCount": liveWindows.count, "status": "window_changed"])
      throw Failure("Existing Gemini chat window changed before New Chat.")
    }
  }
  func requireNewChatTarget() throws {
    let role = try buttonAttribute(button, kAXRoleAttribute)
    let title = try buttonAttribute(button, kAXTitleAttribute)
    let label = try buttonAttribute(button, kAXDescriptionAttribute)
    let id = try buttonAttribute(button, kAXIdentifierAttribute)
    guard id != "send_button" else { throw Failure("Send is forbidden in the folder diagnostic.") }
    guard role == kAXButtonRole, title?.lowercased() == "new chat" || label?.lowercased() == "new chat" else {
      throw Failure("The bound New Chat control changed before the press.")
    }
  }

  try focus("before_new_chat")
  try requireNewChatTarget()
  try requireSingleton()
  let live: ComposerInventory<Element>
  do { live = try inventory(old.window) }
  catch {
    emit(["event": "window_composer_inventory", "windowCount": 1, "windowOrdinal": 0, "status": "unavailable"])
    throw error
  }
  do {
    let entry = try live.existingEntry(windowCount: 1)
    guard entry.chat == old, entry.newChat == button else {
      throw Failure("Existing Gemini composer, input, or New Chat control changed before the press.")
    }
    try requireSingleton()
    let protectedInputs = live.inputs.filter { $0.editable || $0.element == old.composer }
    func requireEmptyProtectedInputs() throws {
      guard protectedInputs.allSatisfy({ $0.state == .empty }),
        try protectedInputs.allSatisfy({ try inputValue($0.element) == "" }) else {
        throw Failure("An input became non-empty or unreadable just before New Chat.")
      }
    }
    try requireEmptyProtectedInputs()
    try requireSingleton()
    guard try newChatButtons(old.window) == [button] else {
      throw Failure("The bound New Chat control is no longer unique in the pinned window.")
    }
    // The lookup walks the tree; only compact guards may follow the final draft recheck.
    try requireEmptyProtectedInputs()
    try requireSingleton()
    try requireNewChatTarget()
    try finalGuard()
  } catch {
    var report = live.report(windowCount: 1, ordinal: 0)
    report["status"] = "prepress_rejected"
    emit(report)
    throw error
  }
  let result = perform(button)
  try focus("after_new_chat")
  guard result == .success else { throw Failure("Gemini rejected new_chat (AX \(result.rawValue)).") }
}

struct FreshComposerProbe {
  private let emit: ([String: Any]) -> Void
  private let priorDraftNonEmpty: Bool
  private let priorExistingChat: Bool
  private let started = ProcessInfo.processInfo.systemUptime
  private var counts: [FreshProbeOutcome: Int] = [:]
  private var samples = 0
  private var lastOutcome: FreshProbeOutcome?

  init(priorDraftNonEmpty: Bool = false, priorExistingChat: Bool = false, emit: @escaping ([String: Any]) -> Void) {
    self.priorDraftNonEmpty = priorDraftNonEmpty
    self.priorExistingChat = priorExistingChat
    self.emit = emit
  }

  mutating func sample<Element: Equatable>(replacing previous: Element, find: () throws -> Element?,
    value: (Element) throws -> String?, outerDeadline: TimeInterval? = nil
  ) throws -> FreshComposer<Element>? {
    let candidate: Element?
    do { candidate = try find() }
    catch let deadline as AXReadDeadline {
      throw deadlineFailure(deadline, outerDeadline: outerDeadline)
    }
    guard let composer = candidate else { record(.noMatch); return nil }
    let reused = composer == previous
    if reused && !priorDraftNonEmpty && !priorExistingChat { record(.sameElement); return nil }

    let text: String?
    do { text = try value(composer) }
    catch let deadline as AXReadDeadline {
      throw deadlineFailure(deadline, outerDeadline: outerDeadline)
    }
    catch {
      record(.replacementValueMissing)
      throw error
    }
    guard let text else { record(reused ? .sameElement : .replacementValueMissing); return nil }
    guard text == "" else { record(reused ? .sameElement : .replacementNonempty); return nil }
    record(.accepted)
    return FreshComposer(composer: composer,
      witness: !reused ? .replacedEmpty : priorExistingChat ? .reusedFromExistingChat : .reusedDraftCleared)
  }

  mutating func wait<Element: Equatable>(replacing previous: Element,
    now: @escaping () -> TimeInterval = { ProcessInfo.processInfo.systemUptime },
    pause: () -> Void = { RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.08)) },
    focus: () throws -> Void, find: (AXRead) throws -> Element?,
    value: (Element, AXRead) throws -> String?
  ) throws -> FreshComposer<Element> {
    let outer = now() + 3
    while now() < outer {
      try focus()
      let start = now()
      guard start < outer else { break }
      let sampleCutoff = start + 1.5
      let read = AXRead(stage: "fresh_empty_composer", deadline: min(outer, sampleCutoff), now: now)
      if let result = try sample(replacing: previous, find: {
        let candidate = try find(read)
        try read.atStage("window_walk").check()
        return candidate
      }, value: { composer in
        let text = try value(composer, read)
        try read.check()
        return text
      }, outerDeadline: outer < sampleCutoff ? outer : nil) { return result }
      pause()
    }
    throw timeout()
  }

  func emitWitness(_ witness: FreshChatWitness) {
    emit(["event": "fresh_chat_witness", "witness": witness.rawValue, "priorDraftNonEmpty": priorDraftNonEmpty])
  }

  var hasEmptyReuseAmbiguity: Bool { !priorExistingChat && !priorDraftNonEmpty && counts[.sameElement] != nil }

  func emitAmbiguity(before: FreshChatSnapshot, after: FreshChatSnapshot) {
    guard hasEmptyReuseAmbiguity else { return }
    emit(before.ambiguity(comparedTo: after, samples: samples,
      outcomes: Dictionary(uniqueKeysWithValues: counts.map { ($0.key.rawValue, $0.value) })))
  }

  private func timeout() -> FreshComposerTimeout {
    FreshComposerTimeout(description: failure("Gemini did not expose fresh_empty_composer.").description)
  }

  private mutating func deadlineFailure(_ deadline: AXReadDeadline, outerDeadline: TimeInterval?) -> Error {
    // An outer cutoff shortened this sample; keep the last completed observation.
    if samples > 0 && deadline.cutoff == outerDeadline { return timeout() }
    record(.walkDeadline)
    return failure(deadline.description)
  }

  private mutating func record(_ outcome: FreshProbeOutcome) {
    samples += 1
    counts[outcome, default: 0] += 1
    lastOutcome = outcome
    emit(["event": "fresh_composer_sample", "outcome": outcome.rawValue, "sample": samples,
      "elapsedMs": Int((ProcessInfo.processInfo.systemUptime - started) * 1000)])
  }

  func failure(_ reason: String) -> Failure {
    let tally = FreshProbeOutcome.allCases.compactMap { outcome in
      counts[outcome].map { "\(outcome.rawValue):\($0)" }
    }.joined(separator: ",")
    return Failure("\(reason) lastOutcome=\(lastOutcome?.rawValue ?? "none"), samples=\(samples)"
      + (tally.isEmpty ? "" : ", outcomes=\(tally)"))
  }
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
  guard let result else { throw NoGeminiComposer() }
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
  func readClosedRows(_ menu: Menu) throws -> [FolderRow<RowID>]
  func select(_ row: FolderRow<RowID>, target: CanonicalFolder, from menu: Menu) throws
  func closeFolders(_ menu: Menu) throws
  func stage(_ text: String, in chat: Chat) throws
  func requireSendEnabled(_ chat: Chat) throws
}

func inspectUnprovenFolders<Menu>(_ timeout: FreshComposerTimeout, focus: () throws -> Void,
  open: () throws -> Menu, readOpen: (Menu) throws -> Void, close: (Menu) throws -> Void,
  readClosed: (Menu) throws -> Void
) throws -> Never {
  var failures: [String] = []
  do {
    try focus()
    let menu = try open()
    try focus()
    do { try readOpen(menu) }
    catch let failure as FocusSessionFailure { throw failure }
    catch { failures.append("Open Folders read: \(error)") }
    try focus()
    try close(menu)
    try focus()
    try readClosed(menu)
    try focus()
  } catch let failure as FocusSessionFailure { throw failure }
  catch { failures.append(String(describing: error)) }
  let detail = failures.isEmpty ? "" : " Read-only Folders diagnostic: " + failures.joined(separator: "; ")
  throw InconclusiveFreshChat(description: timeout.description + detail)
}

func probeFolders<UI: FolderProbeUI>(
  _ ui: UI, target: CanonicalFolder, emit: (String) -> Void
) throws {
  let witness = "Unsent folder diagnostic."
  func inspect<T>(_ chat: UI.Chat, _ body: (UI.Menu, FolderMatcher<UI.RowID>) throws -> T)
    throws -> (UI.Menu, T)
  {
    let menu = try ui.openFolders(chat)
    let result: T
    do {
      result = try body(menu, FolderMatcher(try ui.readRows(menu)))
    } catch let failure as FocusSessionFailure {
      throw failure
    } catch {
      let original = error
      do { try ui.closeFolders(menu) }
      catch { throw Failure("\(original) Menu cleanup failed: \(error)") }
      throw original
    }
    try ui.closeFolders(menu)
    return (menu, result)
  }

  func attest(_ chat: UI.Chat, draft: String, writable: Bool,
    verify: (FolderMatcher<UI.RowID>) throws -> Void
  ) throws {
    try ui.require(chat, text: draft, writable: writable)
    let (menu, openCatalogue) = try inspect(chat) { _, rows in
      try verify(rows)
      return rows.identities
    }
    try ui.require(chat, text: draft, writable: writable)
    let closed = try FolderMatcher(ui.readClosedRows(menu))
    guard closed.identities == openCatalogue else {
      throw Failure("Closed Folders control did not expose the same complete catalogue.")
    }
    try verify(closed)
    try ui.require(chat, text: draft, writable: writable)
  }

  let chat = try ui.freshTask(after: nil, draft: "")
  try ui.require(chat, text: "", writable: true)
  let (_, selected) = try inspect(chat) { menu, matcher in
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
    return row.identity
  }

  func requireSelection(_ matcher: FolderMatcher<UI.RowID>) throws {
    guard try matcher.match(target).identity == selected, matcher.checked == [selected] else {
      throw Failure("Checked set does not equal the selected root.")
    }
  }
  try attest(chat, draft: "", writable: true, verify: requireSelection)
  emit("reopened_checked_set_verified")
  try ui.stage(witness, in: chat)
  try ui.require(chat, text: witness, writable: false)
  try ui.requireSendEnabled(chat)
  try attest(chat, draft: witness, writable: false, verify: requireSelection)
  try ui.requireSendEnabled(chat)
  emit("post_staging_checked_set_and_draft_verified")

  let next = try ui.freshTask(after: chat, draft: witness)
  // A cleared composer does not prove that New Chat cleared the selected folders.
  try attest(next, draft: "", writable: true) { matcher in
    guard try matcher.match(target).identity == selected, matcher.checked.isEmpty else {
      throw Failure("Second fresh Task inherited a selection or lost the approved root.")
    }
  }
  emit("second_fresh_task_initial_state_verified")
}

private enum ProbeUnexpectedMatch: Error { case collision, nonDescendant }

func unlocked() -> Bool {
  guard let session = CGSessionCopyCurrentDictionary() as? [String: Any],
    session[kCGSessionOnConsoleKey as String] as? Bool == true
  else { return false }
  return session["CGSSessionScreenIsLocked"].map { $0 as? Bool == false } ?? true
}

private func folderPathInput(_ path: String) -> Bool {
  path.utf8.first == 0x2f || path.utf8.starts(with: [0x7e, 0x2f]) || path.utf8.elementsEqual([0x7e])
}

private func safeAXSubrole(_ subrole: String?) -> String {
  switch subrole {
  case "AXStandardWindow", "AXDialog", "AXSearchField", "AXSecureTextField", "AXOutlineRow", "AXTableRow",
       "AXToggle", "AXUnknown": return subrole ?? "nil"
  case nil: return "nil"
  default: return "<redacted>"
  }
}

private func safeFolderRole(_ role: String?) -> String {
  let roles = FreshChatSnapshot.roles + ["AXMenu", "AXMenuItem", "AXTextField", "AXCheckBox", "AXTable", "AXOutline",
    "AXRow", "AXColumn", "AXCell", "AXImage", "AXScrollBar", "AXSeparator", "AXUnknown"]
  guard let role else { return "nil" }
  return roles.contains(role) ? role : "<redacted>"
}

private func folderAttributeKind(_ value: Any?) -> String {
  guard let value else { return "nil" }
  guard let text = value as? String else { return "text" }
  if text == "All files" { return "all_files" }
  if text.utf8.first == 0x2f { return "abs_path" }
  if folderPathInput(text) { return "tilde_path" }
  return "text"
}

struct FolderAXRow {
  let role: String?
  let title: String?
  let label: String?
  let help: String?
  let value: Any?
  let mark: String?
  let identifier: String?

  func shape(generation: Int, ordinal: Int, source: String, subrole: String?, childRoles: [String?],
    childText: [[Any?]], unavailableAttributes: [String] = []
  ) -> [String: Any] {
    var event: [String: Any] = ["event": "folder_menu_row_shape", "generation": generation, "ordinal": ordinal,
        "source": source == "closed_control" ? "closed_catalogue" : source,
        "role": safeFolderRole(role), "subrole": safeAXSubrole(subrole),
        "childRoles": childRoles.map(safeFolderRole), "childStaticTextKinds": childText.map { $0.map(folderAttributeKind) },
        "titleKind": folderAttributeKind(title), "descKind": folderAttributeKind(label),
        "helpKind": folderAttributeKind(help), "valueKind": folderAttributeKind(value),
        "markCharKind": folderAttributeKind(mark), "identifierKind": folderAttributeKind(identifier)]
    if !unavailableAttributes.isEmpty { event["unavailableAttributes"] = unavailableAttributes }
    return event
  }

  static func checked(role: String?, value: Any?, mark: String?) throws -> Bool {
    let checkValue = role == kAXCheckBoxRole ? value as? Int : nil
    if role == kAXCheckBoxRole && value != nil && checkValue == nil {
      throw Failure("stage=closed_catalogue_read: Unexpected AX type for AXValue.")
    }
    if role == kAXMenuItemRole && mark == "" || role == kAXCheckBoxRole && checkValue == 0 {
      return false
    } else if role == kAXMenuItemRole && ["✓", "✔"].contains(mark ?? "")
      || role == kAXCheckBoxRole && checkValue == 1 {
      return true
    } else {
      throw Failure("A folder row has no explicit binary check state.")
    }
  }

  func prove<Element: Equatable>(id: Element, generation: Int, ordinal: Int, source: String, checked: Bool,
    resolve: (String) -> CanonicalFolder?, record: ([String: Any]) -> Void
  ) throws -> FolderRow<Element> {
    let identity: FolderIdentity
    if [title, label].contains("All files") {
      identity = .allFiles
    } else {
      let paths = [title, label, help, identifier].compactMap { $0 }.filter(folderPathInput)
      let roots = paths.compactMap(resolve)
      guard paths.count == roots.count, Set(roots).count == 1, let root = roots.first else {
        throw Failure("Folder row identity is missing, basename-only, or inconsistent.")
      }
      identity = .approved(root)
    }
    record(["event": "row_proof", "generation": generation, "ordinal": ordinal,
      "source": source, "checked": checked, "allFiles": identity == .allFiles])
    return FolderRow(id: id, identity: identity, checked: checked)
  }
}

struct FolderAXRowObservation<Element: Equatable> {
  let control: Element
  let enclosingRow: Element
  let role: String?
  let title: String?
  let label: String?
  let mark: String?
  let generation: Int
  let ordinal: Int
  let stage: AXCatalogueStage

  static func closed(entry: Element, checkbox: Element, title: String?, label: String?, generation: Int, ordinal: Int) -> Self {
    Self(control: checkbox, enclosingRow: entry, role: kAXCheckBoxRole, title: title, label: label,
      mark: nil, generation: generation, ordinal: ordinal, stage: .closedCatalogue)
  }

  private var source: String { stage == .openMenu ? "open_menu" : "closed_control" }

  func prove(attribute: (Element, String) throws -> Any?, resolve: (String) -> CanonicalFolder?,
    record: ([String: Any]) -> Void
  ) throws -> FolderRow<Element> {
    func text(_ key: String) throws -> String? {
      guard let value = try attribute(control, key) else { return nil }
      guard let value = value as? String else { throw Failure("stage=\(stage.rawValue): Unexpected AX type for \(key).") }
      return value
    }
    let value = role == kAXCheckBoxRole ? try attribute(control, kAXValueAttribute) : nil
    let checked = try FolderAXRow.checked(role: role, value: value, mark: mark)
    let row = try FolderAXRow(role: role, title: title, label: label, help: text(kAXHelpAttribute), value: value,
      mark: mark, identifier: text(kAXIdentifierAttribute))
    return try row.prove(id: control, generation: generation, ordinal: ordinal, source: source, checked: checked,
      resolve: resolve, record: record)
  }

  func shape(attribute: (Element, String) throws -> Any?) throws -> [String: Any] {
    var unavailable = Set<String>()
    func read(_ node: Element, _ key: String) throws -> Any? {
      do { return try attribute(node, key) }
      catch let failure as FocusSessionFailure { throw failure }
      catch { unavailable.insert(key); return nil }
    }
    let subrole = try read(enclosingRow, kAXSubroleAttribute) as? String
    let children = try read(enclosingRow, kAXChildrenAttribute) as? [Element] ?? []
    var childRoles: [String?] = []
    var childText: [[Any?]] = []
    for child in children.prefix(16) {
      let role = try read(child, kAXRoleAttribute) as? String
      childRoles.append(role)
      if role == kAXStaticTextRole {
        childText.append(try [kAXTitleAttribute, kAXDescriptionAttribute, kAXValueAttribute].map { try read(child, $0) })
      }
    }
    let row = try FolderAXRow(role: role, title: title, label: label, help: read(control, kAXHelpAttribute) as? String,
      value: read(control, kAXValueAttribute),
      mark: stage == .openMenu ? mark : read(control, kAXMenuItemMarkCharAttribute) as? String,
      identifier: read(control, kAXIdentifierAttribute) as? String)
    return row.shape(generation: generation, ordinal: ordinal, source: source, subrole: subrole,
      childRoles: childRoles, childText: childText, unavailableAttributes: unavailable.sorted())
  }
}

func finishFolderCatalogue<Element: Equatable>(
  _ observation: Result<Void, Error>, observations: [FolderAXRowObservation<Element>],
  stage: AXCatalogueStage, generation: Int, focus: () throws -> Void,
  shapeAttribute: (Element, String) throws -> Any?,
  attest: () throws -> ([FolderRow<Element>], [[String: Any]]), emit: ([String: Any]) -> Void
) throws -> [FolderRow<Element>] {
  if case .failure(let failure as FocusSessionFailure) = observation { throw failure }
  try focus()
  let shapes = try observations.map { try $0.shape(attribute: shapeAttribute) }
  try focus()
  shapes.forEach(emit)
  do {
    try observation.get()
    let (rows, events) = try attest()
    try focus()
    events.forEach(emit)
    return rows
  } catch let failure as FocusSessionFailure {
    throw failure
  } catch {
    emit(["event": "folder_row_parse_failure", "generation": generation,
      "source": stage == .openMenu ? "open_menu" : "closed_catalogue", "reason": String(describing: error)])
    throw error
  }
}

func resolveFolder(_ path: String, home: String) -> CanonicalFolder? {
  guard folderPathInput(path) else { return nil }
  let bytes = path.utf8
  let absolute = bytes.first == 0x7e ? home + String(decoding: bytes.dropFirst(), as: UTF8.self) : path
  guard absolute.utf8.first == 0x2f, !absolute.utf8.contains(0), let resolved = realpath(absolute, nil)
  else { return nil }
  defer { free(resolved) }
  guard let value = String(validatingUTF8: resolved) else { return nil }
  var directory = ObjCBool(false)
  guard FileManager.default.fileExists(atPath: value, isDirectory: &directory), directory.boolValue
  else { return nil }
  return CanonicalFolder(resolvedPath: value)
}

struct AXReadError: Error, CustomStringConvertible {
  let stage: String
  let operation: String
  let code: AXError

  var description: String { "stage=\(stage): \(operation) (AX \(code.rawValue))." }
}

private struct AXReadDeadline: Error, CustomStringConvertible {
  let stage: String
  let cutoff: TimeInterval

  var description: String { "stage=\(stage): Gemini Accessibility read exceeded its deadline." }
}

func walkAXTree<Element: Hashable>(
  _ root: Element, tolerateInvalidDescendants: Bool,
  check: () throws -> Void, children: (Element) throws -> [Element],
  matching: (Element) throws -> Bool
) throws -> [Element] {
  var queue = [root]
  var seen = Set<Element>()
  var found: [Element] = []
  var i = 0
  while i < queue.count {
    try check()
    let node = queue[i]
    i += 1
    guard seen.insert(node).inserted else { continue }
    do {
      let descendants = try children(node)
      if try matching(node) { found.append(node) }
      guard descendants.count <= 1200 - queue.count else {
        throw Failure("Gemini AX tree exceeded its node budget.")
      }
      queue.append(contentsOf: descendants)
    } catch let error as AXReadError where tolerateInvalidDescendants && node != root
      && error.code == .invalidUIElement {
      continue
    }
  }
  return found
}

enum AXCatalogueStage: String {
  case openMenu = "open_menu_read"
  case closedCatalogue = "closed_catalogue_read"
}

func readAXCatalogue<Chip, Snapshot>(
  _ stage: AXCatalogueStage, resolve: (AXRead) throws -> Chip,
  snapshot: (Chip, AXRead) throws -> Snapshot,
  pause: () -> Void = { Thread.sleep(forTimeInterval: 0.05) }
) throws -> Snapshot {
  let read = AXRead(stage: stage.rawValue)
  func sample() throws -> Snapshot {
    try read.check()
    let result = try snapshot(resolve(read), read)
    try read.check()
    return result
  }
  for _ in 0..<2 {
    do { return try sample() }
    catch let error as AXReadError where error.stage == read.stage && error.code == .invalidUIElement {
      guard ProcessInfo.processInfo.systemUptime + 0.05 < read.deadline else { throw error }
      pause()
    }
  }
  return try sample()
}

struct AXRead {
  struct Transport {
    var attribute: (AXUIElement, CFString, UnsafeMutablePointer<CFTypeRef?>) -> AXError = AXUIElementCopyAttributeValue
    var actionNames: (AXUIElement, UnsafeMutablePointer<CFArray?>) -> AXError = AXUIElementCopyActionNames
    var isSettable: (AXUIElement, CFString, UnsafeMutablePointer<DarwinBoolean>) -> AXError = AXUIElementIsAttributeSettable
  }

  let deadline: TimeInterval
  let stage: String
  private let now: () -> TimeInterval
  private let transport: Transport

  init(stage: String = "window_walk", deadline: TimeInterval = .infinity,
    now: @escaping () -> TimeInterval = { ProcessInfo.processInfo.systemUptime }, budget: TimeInterval = 2,
    transport: Transport = Transport()
  ) {
    self.stage = stage
    self.now = now
    self.transport = transport
    self.deadline = min(deadline, now() + budget)
  }

  func atStage(_ stage: String) -> AXRead { AXRead(stage: stage, deadline: deadline, now: now, transport: transport) }

  func actions(_ node: AXUIElement) throws -> [String] {
    try check()
    var names: CFArray?
    let result = transport.actionNames(node, &names)
    switch result {
    case .noValue, .actionUnsupported: return []
    case .success:
      guard let names = names as? [String] else { throw Failure("stage=\(stage): Unexpected AX action list.") }
      return names
    default: throw AXReadError(stage: stage, operation: "Could not read AX actions", code: result)
    }
  }

  func check() throws {
    guard now() < deadline else {
      throw AXReadDeadline(stage: stage, cutoff: deadline)
    }
  }

  func attr<T>(_ node: AXUIElement, _ key: String, as: T.Type = T.self) throws -> T? {
    try check()
    var raw: CFTypeRef?
    let result = transport.attribute(node, key as CFString, &raw)
    switch result {
    case .noValue, .attributeUnsupported: return nil
    case .success:
      guard let typed = raw as? T else { throw Failure("stage=\(stage): Unexpected AX type for \(key).") }
      return typed
    default: throw AXReadError(stage: stage, operation: "Could not read \(key)", code: result)
    }
  }

  func editableValue(_ node: AXUIElement) throws -> Bool {
    try check()
    var settable = DarwinBoolean(false)
    let result = transport.isSettable(node, kAXValueAttribute as CFString, &settable)
    try check()
    guard result == .success else {
      throw AXReadError(stage: stage, operation: "Could not check AXValue editability", code: result)
    }
    return settable.boolValue
  }

  func nodes(_ root: AXUIElement, tolerateInvalidDescendants: Bool = false,
    pruningAt stop: AXUIElement? = nil, observeChildren: (AXUIElement, [AXUIElement]) -> Void = { _, _ in },
    matching: (AXUIElement) throws -> Bool = { _ in true }
  ) throws -> [AXUIElement] {
    try walkAXTree(root, tolerateInvalidDescendants: tolerateInvalidDescendants, check: check,
      children: { node in
        if node != root && node == stop { return [] }
        let children: [AXUIElement] = try attr(node, kAXChildrenAttribute) ?? []
        observeChildren(node, children)
        return children
      }, matching: matching)
  }

  func unique(_ root: AXUIElement, tolerateInvalidDescendants: Bool = false,
    matching: (AXUIElement) throws -> Bool
  ) throws -> AXUIElement? {
    try uniqueAXControl(nodes(root, tolerateInvalidDescendants: tolerateInvalidDescendants, matching: matching))
  }
}

func uniqueAXControl<Element>(_ matches: [Element]) throws -> Element? {
  guard matches.count <= 1 else { throw Failure("Gemini exposed ambiguous controls.") }
  return matches.first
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
  private let initialExistingButton: AXUIElement?
  private let foreground: ForegroundWitness?
  private let emit: ([String: Any]) -> Void
  private var foldersChip = FoldersChipCache<AXUIElement>()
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
    if probing {
      let windows: [AXUIElement]
      do { windows = try AXRead(stage: "window_composer_inventory").attr(ax, kAXWindowsAttribute) ?? [] }
      catch {
        emit(["event": "window_composer_inventory", "windowCount": NSNull(), "status": "unavailable"])
        throw error
      }
      let inventories = windows.prefix(4).map { window in Result { try Self.composerInventory(window) } }
      let entry = try resolveProbeChat(windowCount: windows.count, inventories: inventories, emit: emit) {
        let read = AXRead()
        return try resolveChat(focused: { try read.attr(ax, kAXFocusedWindowAttribute) },
          main: { try read.attr(ax, kAXMainWindowAttribute) }, windows: { windows },
          composers: { try Self.composers(in: $0, read: read) })
      }
      initial = entry.chat
      initialExistingButton = entry.existingButton
    } else {
      let read = AXRead()
      initial = try resolveChat(focused: { try read.attr(ax, kAXFocusedWindowAttribute) },
        main: { try read.attr(ax, kAXMainWindowAttribute) },
        windows: { try read.attr(ax, kAXWindowsAttribute) ?? [] },
        composers: { try Self.composers(in: $0, read: read) })
      initialExistingButton = nil
    }
  }

  fileprivate static func composerInventory(_ window: AXUIElement,
    read: AXRead = AXRead(stage: "window_composer_inventory"), excluding menu: AXUIElement? = nil,
    observeChildren: (AXUIElement, [AXUIElement]) -> Void = { _, _ in },
    observeFolders: (AXUIElement) -> Void = { _ in }
  ) throws -> ComposerInventory<AXUIElement> {
    var inputs: [ComposerInput<AXUIElement>] = []
    var roles: [String: Int] = [:]
    var newChat: [AXUIElement] = []
    var folders = false, task = false
    // This is a draft-safety inventory, not tolerant discovery: do not skip disappeared inputs.
    _ = try read.nodes(window, pruningAt: menu, observeChildren: observeChildren) { node in
      if node == menu { return false }
      guard let role: String = try read.attr(node, kAXRoleAttribute) else {
        throw Failure("Window inventory encountered a control without an AX role.")
      }
      roles[role, default: 0] += 1
      if role == kAXTextAreaRole || role == kAXTextFieldRole {
        let textArea = role == kAXTextAreaRole
        let editable = try read.editableValue(node)
        var value: String?
        if editable || textArea {
          do { value = try read.attr(node, kAXValueAttribute) }
          catch let error as AXReadError where error.code != .invalidUIElement { value = nil }
        }
        inputs.append(try ComposerInput(element: node, isTextArea: textArea,
          editable: editable, value: value,
          label: textArea ? read.attr(node, kAXDescriptionAttribute) : nil,
          identifier: textArea ? read.attr(node, kAXIdentifierAttribute) : nil,
          subrole: textArea ? read.attr(node, kAXSubroleAttribute) : nil))
      }
      if role == kAXButtonRole {
        let label: String? = try read.attr(node, kAXDescriptionAttribute)
        let title: String? = try read.attr(node, kAXTitleAttribute)
        let id: String? = try read.attr(node, kAXIdentifierAttribute)
        if title?.lowercased() == "new chat" || label?.lowercased() == "new chat" {
          guard id != "send_button" else { throw Failure("Send is forbidden in the folder diagnostic.") }
          newChat.append(node)
        }
        if label == "Folders" { folders = true; observeFolders(node) }
        if id == "chat-input-mode-assign" { task = true }
      }
      return false
    }
    let enabled: Bool? = try (newChat.count == 1 ? newChat.first : nil).flatMap { try read.attr($0, kAXEnabledAttribute) }
    try read.check()
    return ComposerInventory(window: window, inputs: inputs, newChatButtons: newChat,
      newChatEnabled: enabled, foldersPresent: folders, taskModePresent: task, roles: roles)
  }

  private static func composers(in window: AXUIElement, read: AXRead) throws -> [AXUIElement] {
    try read.nodes(window, tolerateInvalidDescendants: true, matching: {
      let role: String? = try read.attr($0, kAXRoleAttribute)
      guard role == kAXTextAreaRole else { return false }
      let description: String? = try read.attr($0, kAXDescriptionAttribute)
      return ComposerDescription(description).isFreshMode
    })
  }

  private func focus(_ stage: String, record: Bool = true) throws {
    let current = NSWorkspace.shared.frontmostApplication?.processIdentifier
    let inactive = !app.isActive && current != app.processIdentifier
    let unchanged = foreground?.unchanged(current) == true
    if record { emit(["event": "focus", "stage": stage, "geminiInactive": inactive, "frontmostUnchanged": unchanged]) }
    guard unlocked(), !app.isTerminated, inactive, unchanged else {
      throw FocusSessionFailure()
    }
  }

  private func requirePinnedWindow(_ window: AXUIElement, read: AXRead) throws {
    let windows: [AXUIElement]? = try read.attr(ax, kAXWindowsAttribute)
    guard windows?.contains(window) == true else { throw Failure("Pinned Gemini window vanished.") }
  }

  private func pinnedComposer(in window: AXUIElement, read: AXRead) throws -> AXUIElement? {
    let read = read.atStage("window_walk")
    try requirePinnedWindow(window, read: read)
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
    guard let found = try read.unique(chat.window, tolerateInvalidDescendants: true, matching: { node in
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
    let id: String? = try AXRead(stage: stage).attr(node, kAXIdentifierAttribute)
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
      if let result = try sample(AXRead(stage: stage, deadline: deadline)) { return result }
      RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.08))
    }
    throw Failure("Gemini did not expose \(stage).")
  }

  private func isNewChat(_ node: AXUIElement, read: AXRead) throws -> Bool {
    let title: String? = try read.attr(node, kAXTitleAttribute)
    let label: String? = try read.attr(node, kAXDescriptionAttribute)
    return title?.lowercased() == "new chat" || label?.lowercased() == "new chat"
  }

  private func freshChatSnapshot(_ chat: Chat, newChat: AXUIElement? = nil) throws -> FreshChatSnapshot {
    let read = AXRead(stage: "fresh_chat_ambiguity")
    try requirePinnedWindow(chat.window, read: read)
    let title: String? = try read.attr(chat.window, kAXTitleAttribute)
    var roles: [String: Int] = [:]
    var composerDescription: String?
    var foldersPresent = false
    var newChatButtons: [AXUIElement] = []
    _ = try read.nodes(chat.window, tolerateInvalidDescendants: true, matching: { node in
      guard let role: String = try read.attr(node, kAXRoleAttribute) else { return false }
      roles[role, default: 0] += 1
      if role == kAXTextAreaRole && node == chat.composer {
        composerDescription = try read.attr(node, kAXDescriptionAttribute)
      }
      if role == kAXButtonRole {
        if try read.attr(node, kAXDescriptionAttribute) == "Folders" { foldersPresent = true }
        if newChat == nil, try self.isNewChat(node, read: read) { newChatButtons.append(node) }
      }
      return false
    })
    let button = newChat ?? (newChatButtons.count == 1 ? newChatButtons.first : nil)
    let enabled: Bool? = try button.flatMap { try read.attr($0, kAXEnabledAttribute) }
    return FreshChatSnapshot(newChatEnabled: enabled, composerDescription: composerDescription,
      windowTitle: title, roles: roles, foldersChipPresent: foldersPresent)
  }

  func freshTask(after previous: Chat?, draft: String) throws -> Chat {
    let old = previous ?? initial
    let existingButton = previous == nil ? initialExistingButton : nil
    let before: Result<FreshChatSnapshot, Error>?
    if let existingButton {
      guard draft.isEmpty else { throw Failure("Existing-chat probe requires an empty draft.") }
      before = nil
      let read = AXRead(stage: "existing_chat_prepress")
      try pressExistingChat(old, button: existingButton,
        windows: { try read.attr(ax, kAXWindowsAttribute) ?? [] },
        inventory: { try Self.composerInventory($0, read: read) }, inputValue: { input in
          if input == old.composer {
            let description: String? = try read.attr(input, kAXDescriptionAttribute)
            guard ComposerDescription(description) == .other,
              try read.attr(input, kAXRoleAttribute) == kAXTextAreaRole
            else { throw Failure("The pinned reply composer changed before New Chat.") }
          }
          let value: String? = try read.attr(input, kAXValueAttribute)
          try read.check()
          return value
        }, newChatButtons: { window in
          try read.nodes(window, matching: { node in
            guard let role: String = try read.attr(node, kAXRoleAttribute) else {
              throw Failure("New Chat lookup encountered a control without an AX role.")
            }
            guard role == kAXButtonRole else { return false }
            return try self.isNewChat(node, read: read)
          })
        }, buttonAttribute: { try read.attr($0, $1) }, focus: { try self.focus($0) }, finalGuard: {
          try read.check()
          try self.focus("before_new_chat", record: false)
        }, perform: { AXUIElementPerformAction($0, kAXPressAction as CFString) }, emit: emit)
    } else {
      let new = try control(old, matching: isNewChat)
      before = draft.isEmpty ? Result { try freshChatSnapshot(old, newChat: new) } : nil
      let read = AXRead()
      try check(old, read: read)
      let oldValue: String? = try read.attr(old.composer, kAXValueAttribute)
      guard oldValue?.utf8.elementsEqual(draft.utf8) == true else {
        throw Failure("New Chat would replace an unknown or user-written draft.")
      }
      try evidenceAction(kAXPressAction, new, stage: "new_chat")
    }
    var probe = FreshComposerProbe(priorDraftNonEmpty: !draft.isEmpty, priorExistingChat: existingButton != nil, emit: emit)
    let result: FreshComposer<AXUIElement>
    do {
      result = try probe.wait(replacing: old.composer, focus: { try self.focus("fresh_empty_composer") },
        find: { try self.pinnedComposer(in: old.window, read: $0) },
        value: { try $1.attr($0, kAXValueAttribute) })
    } catch let timeout as FreshComposerTimeout {
      if previous == nil, let before, probe.hasEmptyReuseAmbiguity {
        var diagnostic = timeout
        do {
          try focus("fresh_chat_ambiguity")
          let after = try freshChatSnapshot(old)
          try focus("fresh_chat_ambiguity")
          try probe.emitAmbiguity(before: before.get(), after: after)
        } catch let failure as FocusSessionFailure {
          throw InconclusiveFreshChat(description: "\(timeout) \(failure)")
        } catch {
          diagnostic = FreshComposerTimeout(description: "\(timeout) Fresh-chat structural diagnostics unavailable: \(error)")
        }
        do {
          try inspectUnprovenFolders(diagnostic, focus: { try self.focus("unproven_folders_readback") },
            open: {
              let read = AXRead(stage: "unproven_folders_readback")
              try self.check(old, read: read)
              guard try read.attr(old.composer, kAXValueAttribute) == "" else {
                throw Failure("Unproven chat composer is no longer empty.")
              }
              return try self.openFolders(old)
            }, readOpen: { _ = try self.readRows($0) }, close: closeFolders,
            readClosed: { _ = try self.readClosedRows($0) })
        } catch let failure as FocusSessionFailure {
          throw InconclusiveFreshChat(description: "\(diagnostic) \(failure)")
        }
      }
      throw timeout
    }
    let fresh = result.composer
    let chat = Chat(window: old.window, composer: fresh)
    if try AXRead(stage: "task_mode").attr(fresh, kAXDescriptionAttribute) != "Assign a task" {
      let task = try button("chat-input-mode-assign", in: chat)
      try check(chat, read: AXRead())
      guard try AXRead(stage: "task_mode").attr(fresh, kAXValueAttribute) == "" else {
        throw Failure("New chat draft changed before switching to Task mode.")
      }
      try evidenceAction(kAXPressAction, task, stage: "task_mode")
    }
    let task: AXUIElement = try wait("empty_task_composer") { read in
      try result.taskComposer(replacing: old.composer,
        find: { try self.pinnedComposer(in: old.window, read: read) },
        description: { try read.attr($0, kAXDescriptionAttribute) }, value: { try read.attr($0, kAXValueAttribute) })
    }
    let freshTask = foldersChip.finishFreshChat(window: old.window, composer: task)
    probe.emitWitness(result.witness)
    return freshTask
  }

  func require(_ chat: Chat, text: String, writable: Bool) throws {
    let read = AXRead(stage: "composer_readback")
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
    let chip = try foldersChip.resolve(in: chat, reachable: { candidate in
      try AXRead().nodes(chat.window, tolerateInvalidDescendants: true).contains(candidate)
    }, unique: {
      try control(chat) { node, read in try read.attr(node, kAXDescriptionAttribute) == "Folders" }
    })
    let read = AXRead(stage: "before_open_folders")
    try check(chat, read: read)
    guard try shownMenu(chip, read: read) == nil else {
      throw Failure("Folders menu was already open; cannot witness an independent reopen.")
    }
    try evidenceAction(kAXPressAction, chip, stage: "open_folders")
    let node: AXUIElement = try wait("menu_bound_to_folders_chip") { read in
      try self.shownMenu(chip, read: read)
    }
    foldersChip.remember(chip, in: chat)
    menusOpened += 1
    emit(["event": "menu_opened", "generation": menusOpened])
    return Menu(chat: chat, chip: chip, node: node, generation: menusOpened)
  }

  func readRows(_ menu: Menu) throws -> [FolderRow<AXUIElement>] {
    try catalogueRows(menu, stage: .openMenu, focusStage: "row_readback", decode: openRows)
  }

  private func catalogueRows(_ menu: Menu, stage: AXCatalogueStage, focusStage: String,
    decode: (Menu, AXUIElement, AXRead, (FolderAXRowObservation<AXUIElement>) -> Void, ([String: Any]) -> Void)
      throws -> [FolderRow<AXUIElement>]
  ) throws -> [FolderRow<AXUIElement>] {
    var observations: [FolderAXRowObservation<AXUIElement>] = []
    let observation = Result<Void, Error> {
      try readAXCatalogue(stage, resolve: { read in
        observations.removeAll()
        return try self.liveChip(menu, stage: stage, read: read)
      }, snapshot: { chip, read in
        _ = try decode(menu, chip, read, { observations.append($0) }, { _ in })
      })
    }
    // Shape-only AX reads have their own budget and can neither certify nor invalidate the strict snapshot.
    let shapeRead = AXRead(stage: "folder_menu_row_shape", deadline: ProcessInfo.processInfo.systemUptime + 0.6)
    return try finishFolderCatalogue(observation, observations: observations, stage: stage, generation: menu.generation,
      focus: { try self.focus(focusStage) }, shapeAttribute: { try shapeRead.attr($0, $1, as: Any.self) }, attest: {
        try readAXCatalogue(stage, resolve: { try self.liveChip(menu, stage: stage, read: $0) }, snapshot: { chip, read in
          var events: [[String: Any]] = []
          let rows = try decode(menu, chip, read, { _ in }, { events.append($0) })
          return (rows, events)
        })
      }, emit: emit)
  }

  private func liveChip(_ menu: Menu, stage: AXCatalogueStage, read: AXRead) throws -> AXUIElement {
    // Find the same control from the pinned window. Do not traverse its catalogue as discovery.
    let discovery = read.atStage("window_walk")
    if stage == .closedCatalogue {
      try check(menu.chat, read: discovery)
    } else {
      try requirePinnedWindow(menu.chat.window, read: discovery)
    }
    guard let chip = try discovery.nodes(menu.chat.window, tolerateInvalidDescendants: true,
      pruningAt: menu.chip, matching: { $0 == menu.chip }).first
    else { throw Failure("stage=\(read.stage): The pinned Folders control disappeared.") }
    return chip
  }

  private func openRows(_ menu: Menu, chip: AXUIElement, read: AXRead,
    observe: (FolderAXRowObservation<AXUIElement>) -> Void, record: ([String: Any]) -> Void
  ) throws -> [FolderRow<AXUIElement>] {
    guard let node = try shownMenu(chip, read: read), node == menu.node else {
      throw Failure("Folders menu instance changed.")
    }
    let nodes = try read.nodes(node)
    var rows: [FolderRow<AXUIElement>] = []
    for node in nodes.dropFirst() {
      let role: String? = try read.attr(node, kAXRoleAttribute)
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
      let row = FolderAXRowObservation(control: node, enclosingRow: node, role: role, title: title, label: label,
        mark: mark, generation: menu.generation, ordinal: rows.count, stage: .openMenu)
      rows.append(try decodeFolderRow(row, read: read, observe: observe, record: record))
    }
    guard try shownMenu(chip, read: read) == node else {
      throw Failure("Folders menu instance changed during readback.")
    }
    return rows
  }

  func readClosedRows(_ menu: Menu) throws -> [FolderRow<AXUIElement>] {
    try focus("before_closed_folder_readback")
    return try catalogueRows(menu, stage: .closedCatalogue, focusStage: "after_closed_folder_readback",
      decode: closedRows)
  }

  private func closedRows(_ menu: Menu, chip: AXUIElement, read: AXRead,
    observe: (FolderAXRowObservation<AXUIElement>) -> Void, record: ([String: Any]) -> Void
  ) throws -> [FolderRow<AXUIElement>] {
    guard try shownMenu(chip, read: read) == nil else {
      throw Failure("The pinned Folders control is not present and closed.")
    }

    // Do not query the dismissed menu or its saved row handles. Only a complete live
    // checkbox catalogue under the closed chip can independently attest checked state.
    let children: [AXUIElement]? = try read.attr(chip, kAXChildrenAttribute)
    guard let children, children.count == 1, let catalogue = children.first else {
      throw Failure("Closed Folders control does not expose a complete read-only catalogue.")
    }
    let role: String? = try read.attr(catalogue, kAXRoleAttribute)
    let entries: [AXUIElement]? = try read.attr(catalogue, kAXRowsAttribute)
    let count: Int? = try read.attr(catalogue, kAXRowCountAttribute)
    guard role == kAXTableRole || role == kAXOutlineRole,
      let entries, !entries.isEmpty, entries.count == count,
      Set(entries).count == entries.count
    else { throw Failure("Closed Folders control has no verifiable row inventory.") }

    let live = try read.nodes(catalogue)
    guard entries.allSatisfy(live.contains) else {
      throw Failure("Some closed catalogue rows are not accessible from the current control.")
    }
    var allCheckboxes = Set<AXUIElement>()
    for node in live {
      let role: String? = try read.attr(node, kAXRoleAttribute)
      if role == kAXCheckBoxRole {
        allCheckboxes.insert(node)
      } else {
        guard [kAXTableRole, kAXOutlineRole, kAXRowRole, kAXColumnRole, "AXCell",
          kAXGroupRole, kAXStaticTextRole, kAXImageRole, kAXScrollBarRole].contains(role ?? ""),
          try !read.actions(node).contains(kAXPressAction)
        else { throw Failure("Closed folder catalogue has an unrecognized control.") }
      }
    }
    var checkboxes = Set<AXUIElement>()
    var rows: [FolderRow<AXUIElement>] = []
    for entry in entries {
      let checkbox = try read.unique(entry) { try read.attr($0, kAXRoleAttribute) == kAXCheckBoxRole }
      guard let checkbox, checkboxes.insert(checkbox).inserted else {
        throw Failure("A closed folder row has no unique explicit checkbox.")
      }
      let title: String? = try read.attr(checkbox, kAXTitleAttribute)
      let label: String? = try read.attr(checkbox, kAXDescriptionAttribute)
      let row = FolderAXRowObservation.closed(entry: entry, checkbox: checkbox, title: title, label: label,
        generation: menu.generation, ordinal: rows.count)
      rows.append(try decodeFolderRow(row, read: read, observe: observe, record: record))
    }
    guard checkboxes == allCheckboxes, try shownMenu(chip, read: read) == nil else {
      throw Failure("Closed Folders control or its checked inventory changed during readback.")
    }
    return rows
  }

  private func decodeFolderRow(_ row: FolderAXRowObservation<AXUIElement>, read: AXRead,
    observe: (FolderAXRowObservation<AXUIElement>) -> Void, record: ([String: Any]) -> Void
  ) throws -> FolderRow<AXUIElement> {
    if row.ordinal < 10 { observe(row) }
    return try row.prove(attribute: { try read.attr($0, $1, as: Any.self) },
      resolve: { resolveFolder($0, home: NSHomeDirectory()) }, record: record)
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
    let read = AXRead(stage: "close_folders")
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
    let read = AXRead(stage: "send_enabled_read_only")
    try check(chat, read: read)
    guard try read.attr(send, kAXEnabledAttribute) == true else {
      throw Failure("Unsent diagnostic text did not enable Send.")
    }
    try focus("send_enabled_read_only")
  }
}

enum Round1Failure: String, Error, CustomStringConvertible {
  case entry = "ENTRY_UNPROVEN", deadline = "DEADLINE", ownership = "MENU_OWNERSHIP_UNPROVEN"
  case action = "ACTION_UNCONFIRMED", inventory = "INVENTORY_UNPROVEN", baseline = "BASELINE_NOT_EMPTY"
  case match = "FOLDER_MATCH_UNPROVEN", readback = "READBACK_MISMATCH", cleanup = "CLEANUP_UNCONFIRMED"
  var description: String { rawValue }
}

enum Round1Stage: String { case firstOpen = "open_1", beforeSelection = "before_selection", closed, secondOpen = "open_2" }
enum Round1Action<Node: Equatable> {
  case open, select(menu: Node, row: FolderRow<Node>, baseline: FolderMatcher<Node>), cancel(Node)
}

struct Round1Access<Node: Equatable> {
  let visible: (TimeInterval) throws -> Node?
  let inventory: (Node?, Round1Stage, Int, TimeInterval, Round1RowLog) throws -> [FolderRow<Node>]
  let prepare: (Round1Action<Node>, TimeInterval, Round1RowLog) throws -> Node
  let perform: (Round1Action<Node>, Node) -> AXError
}

// Buffer allowlisted row diagnostics; emitting them can yield to an executor.
final class Round1RowLog {
  private let lock = NSLock()
  private var events: [[String: Any]] = []

  func append(_ event: [String: Any]) {
    lock.lock()
    defer { lock.unlock() }
    events.append(event)
  }

  func flush(to emit: ([String: Any]) -> Void) {
    lock.lock()
    let batch = events
    events = []
    lock.unlock()
    batch.forEach(emit)
  }
}

func requireRound1DraftInventory<Node: Equatable>(_ chat: ChatHandle<Node>, _ inventory: ComposerInventory<Node>) throws {
  let composers = inventory.inputs.filter { $0.isTextArea && $0.descriptionClass.isFreshMode }
  guard inventory.window == chat.window, composers.count == 1, let reply = composers.first,
    reply.element == chat.composer, reply.editable, reply.descriptionClass == .task,
    inventory.inputs.allSatisfy({ !$0.editable || $0.state == .empty })
  else { throw Round1Failure.entry }
}

func verifyRound1DraftBoundary<Node: Equatable>(_ chat: ChatHandle<Node>, inventory: ComposerInventory<Node>,
  inputValue: (Node) throws -> String?, editable: ((Node) throws -> Bool)? = nil, windows: () throws -> [Node]
) throws {
  try requireRound1DraftInventory(chat, inventory)
  for input in inventory.inputs {
    if let editable {
      guard try editable(input.element) == input.editable else { throw Round1Failure.entry }
    }
    guard input.editable else { continue }
    guard try inputValue(input.element) == "" else { throw Round1Failure.entry }
  }
  guard try windows() == [chat.window] else { throw Round1Failure.entry }
}

struct Round1WindowInventory<Node: Hashable> {
  let drafts: ComposerInventory<Node>
  let children: [(Node, [Node])]

  func verifyMembership(readChildren: (Node) throws -> [Node]) throws {
    for (container, captured) in children {
      let current = try readChildren(container)
      guard current.count == captured.count, Set(current) == Set(captured),
        Set(captured).count == captured.count
      else { throw Round1Failure.entry }
    }
  }
}

func prepareRound1Selection<Node: Hashable>(_ row: FolderRow<Node>, baseline: FolderMatcher<Node>,
  target: CanonicalFolder, discover: () throws -> Round1WindowInventory<Node>,
  attestMenu: () throws -> [FolderRow<Node>],
  terminalGuard: (Round1WindowInventory<Node>, FolderRow<Node>) throws -> Void
) throws -> Node {
  let inventory = try discover()
  let attested = try FolderMatcher(attestMenu())
  let current: FolderRow<Node>
  do { current = try attested.match(target) }
  catch is FolderMismatch { throw Round1Failure.readback }
  let byHandle = Dictionary(uniqueKeysWithValues: baseline.rows.map { ($0.id, $0) })
  guard current.id == row.id, current.identity == row.identity, attested.checked.isEmpty,
    attested.rows.count == byHandle.count,
    attested.rows.allSatisfy({ byHandle[$0.id]?.identity == $0.identity && byHandle[$0.id]?.checked == $0.checked })
  else { throw Round1Failure.readback }
  try terminalGuard(inventory, current)
  return current.id
}

final class Round1Ticket {
  private let lock = NSLock()
  private var cancelled = false
  private var started = false
  private var completion: Result<AXError, Error>?

  private func synchronized<T>(_ body: () -> T) -> T {
    lock.lock()
    defer { lock.unlock() }
    return body()
  }
  var didStart: Bool { synchronized { started } }
  var result: Result<AXError, Error>? { synchronized { completion } }
  func fence() { synchronized { cancelled = true } }

  func run(now: () -> TimeInterval, deadline: TimeInterval,
    prepare: () throws -> Void, perform: () -> AXError
  ) {
    let result = Result {
      guard synchronized({ !cancelled && now() < deadline }) else { throw Round1Failure.deadline }
      try prepare()
      guard synchronized({
        guard !cancelled, now() < deadline else { return false }
        started = true
        return true
      }) else { throw Round1Failure.deadline }
      return perform()
    }
    synchronized { completion = result }
  }
}

func runRound1<Node: Equatable>(_ access: Round1Access<Node>, target: CanonicalFolder,
  now: @escaping () -> TimeInterval, tick: () -> Void, enqueue: (@escaping () -> Void) -> Void,
  emit: ([String: Any]) -> Void
) throws {
  var generation = 0
  var owned: Node?
  var pending: Round1Ticket?
  var openTicket: Round1Ticket?
  var cancelAttempted = false
  var cancelUncertain = false
  var ownershipUncertain = false
  var phase = "entry"
  let rowLog = Round1RowLog()

  func check(_ deadline: TimeInterval) throws {
    guard now() < deadline else { throw Round1Failure.deadline }
  }
  func visible(_ deadline: TimeInterval) throws -> Node? {
    try check(deadline)
    let menu: Node?
    do { menu = try access.visible(deadline) }
    catch Round1Failure.ownership {
      pending?.fence()
      ownershipUncertain = true
      throw Round1Failure.ownership
    }
    try check(deadline)
    return menu
  }
  func start(_ action: Round1Action<Node>, deadline: TimeInterval) throws -> Round1Ticket {
    try check(deadline)
    guard pending == nil || pending?.result != nil else { throw Round1Failure.action }
    let ticket = Round1Ticket()
    pending = ticket
    if case .open = action { openTicket = ticket }
    enqueue {
      var node: Node?
      ticket.run(now: now, deadline: deadline, prepare: { node = try access.prepare(action, deadline, rowLog) },
        perform: { node.map { access.perform(action, $0) } ?? .failure })
    }
    return ticket
  }
  func awaitReply(_ ticket: Round1Ticket, deadline: TimeInterval, observeOpen: Bool = false) throws {
    while true {
      try check(deadline)
      if observeOpen, let menu = try visible(deadline) {
        guard ticket.didStart, owned == nil || owned == menu else {
          ticket.fence()
          ownershipUncertain = true
          throw Round1Failure.ownership
        }
        owned = menu
      }
      if let reply = ticket.result {
        let code = try reply.get()
        guard code == .success || code == .cannotComplete else { throw Round1Failure.action }
        if !observeOpen || owned != nil { return }
      }
      tick()
    }
  }
  func open() throws -> Node {
    let deadline = now() + 4
    guard try visible(deadline) == nil else { throw Round1Failure.ownership }
    generation += 1
    owned = nil
    cancelAttempted = false
    // The independent reader and the cleanup state are armed before the queue receives AXPress.
    let ticket = try start(.open, deadline: deadline)
    try awaitReply(ticket, deadline: deadline, observeOpen: true)
    guard let menu = owned, try visible(deadline) == menu else { throw Round1Failure.ownership }
    return menu
  }
  func confirmAbsent(_ deadline: TimeInterval, requireObservedOpen: Bool = false) throws {
    // A quiet interval only settles a witnessed open. Unobserved remote effects can arrive later.
    var quietSince: TimeInterval?
    while true {
      if let live = try visible(deadline) {
        guard openTicket?.didStart == true, owned == nil || owned == live,
          !cancelAttempted else { throw Round1Failure.cleanup }
        owned = live
        cancelAttempted = true
        do {
          let cancel = try start(.cancel(live), deadline: deadline)
          try awaitReply(cancel, deadline: deadline)
        } catch {
          cancelUncertain = true
          throw Round1Failure.cleanup
        }
        // Disappearance can be asynchronous after AXCancel; never issue a second cancel.
        do {
          while let remaining = try visible(deadline) {
            guard remaining == live else { throw Round1Failure.cleanup }
            tick()
          }
        } catch {
          cancelUncertain = true
          throw Round1Failure.cleanup
        }
        quietSince = nil
      } else if let start = quietSince {
        if now() - start >= 0.65 && (!requireObservedOpen || owned != nil) { return }
      } else { quietSince = now() }
      tick()
    }
  }
  func read(_ menu: Node?, _ stage: Round1Stage) throws -> FolderMatcher<Node> {
    let deadline = now() + 4
    let current = try visible(deadline)
    guard current == menu else { throw Round1Failure.ownership }
    defer { rowLog.flush(to: emit) }
    let rows = try access.inventory(current, stage, generation, deadline, rowLog)
    try check(deadline)
    guard try visible(deadline) == menu else { throw Round1Failure.ownership }
    do { return try FolderMatcher(rows) }
    catch { throw Round1Failure.inventory }
  }
  func match(_ rows: FolderMatcher<Node>) throws -> FolderRow<Node> {
    do { return try rows.match(target) }
    catch { throw Round1Failure.match }
  }

  let proof = Result<Void, Error> {
    phase = "open_1"
    let menu = try open()
    phase = "baseline"
    let deadline = now() + 4
    let rows = try access.inventory(menu, .firstOpen, generation, deadline, rowLog)
    try check(deadline)
    let baseline = try FolderMatcher(rows)
    guard baseline.checked.isEmpty else { throw Round1Failure.baseline }
    let candidate = try match(baseline)

    phase = "selection"
    let selection = try start(.select(menu: menu, row: candidate, baseline: baseline), deadline: deadline)
    try awaitReply(selection, deadline: deadline)
    rowLog.flush(to: emit)
    try confirmAbsent(now() + 3)

    func requireSelected(_ catalogue: FolderMatcher<Node>) throws {
      guard catalogue.identities == baseline.identities, catalogue.checked == [candidate.identity],
        try match(catalogue).identity == candidate.identity else { throw Round1Failure.readback }
    }
    phase = "closed"
    try requireSelected(read(nil, .closed))
    phase = "open_2"
    let second = try open()
    try requireSelected(read(second, .secondOpen))
    try confirmAbsent(now() + 3)
  }
  // Fence before draining or reporting. Reporting may yield control to an executor.
  pending?.fence()
  let cleanupDeadline = now() + 4
  func drainWorker() throws {
    pending?.fence()
    let marker = Round1Ticket()
    enqueue { marker.run(now: now, deadline: cleanupDeadline, prepare: {}, perform: { .success }) }
    while marker.result == nil {
      try check(cleanupDeadline)
      tick()
    }
    try check(cleanupDeadline)
    guard try marker.result?.get() == .success else { throw Round1Failure.cleanup }
  }
  let cleanup = Result<Void, Error> {
    try drainWorker()
    guard !cancelUncertain else { throw Round1Failure.cleanup }
    let unwitnessedOpen = openTicket?.didStart == true && owned == nil
    try confirmAbsent(cleanupDeadline, requireObservedOpen: unwitnessedOpen)
    try drainWorker()
    guard !ownershipUncertain else { throw Round1Failure.cleanup }
  }
  pending?.fence()
  rowLog.flush(to: emit)
  if case .failure(let error) = proof {
    let reason = error as? Round1Failure ?? (error is FocusSessionFailure ? .entry : .inventory)
    emit(["event": "research_failure", "phase": phase, "reason": reason.rawValue])
    if case .success = cleanup { throw reason }
  }
  if case .failure = cleanup { throw Round1Failure.cleanup }
}

private final class ResearchFocus {
  private let lock = NSLock()
  private let baseline: pid_t
  private let pid: pid_t
  private let started = ProcessInfo.processInfo.systemUptime
  private var sawGemini: Bool
  private var lost = false
  private var observer: NSObjectProtocol?

  init(pid: pid_t) throws {
    guard unlocked(), let baseline = NSWorkspace.shared.frontmostApplication?.processIdentifier else {
      throw Round1Failure.entry
    }
    self.pid = pid
    self.baseline = baseline
    sawGemini = baseline == pid
    observer = NSWorkspace.shared.notificationCenter.addObserver(
      forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: nil
    ) { [weak self] event in
      let app = event.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
      self?.sample(app?.processIdentifier)
    }
  }

  deinit { if let observer { NSWorkspace.shared.notificationCenter.removeObserver(observer) } }

  private func sample(_ current: pid_t?) {
    lock.lock()
    defer { lock.unlock() }
    if current == pid { sawGemini = true }
    else if current != baseline || sawGemini { lost = true }
  }

  func check() throws {
    sample(NSWorkspace.shared.frontmostApplication?.processIdentifier)
    var activeInput = false
    let now = ProcessInfo.processInfo.systemUptime
    for event: CGEventType in [.keyDown, .flagsChanged, .leftMouseDown, .rightMouseDown, .otherMouseDown,
      .mouseMoved, .leftMouseDragged, .rightMouseDragged, .otherMouseDragged, .scrollWheel] {
      let elapsed = CGEventSource.secondsSinceLastEventType(.hidSystemState, eventType: event)
      if elapsed.isNaN || elapsed < now - started { activeInput = true }
    }
    lock.lock()
    defer { lock.unlock() }
    if activeInput || !unlocked() { lost = true }
    guard !lost else { throw FocusSessionFailure() }
  }
}

func isSupportedRound1GeminiVersion(_ version: String?) -> Bool {
  guard let version else { return false }
  let release = "1.153.4"
  if version == release { return true }
  let prefix = (release + ".").utf8
  guard version.utf8.starts(with: prefix) else { return false }
  let build = version.utf8.dropFirst(prefix.count)
  return !build.isEmpty && build.allSatisfy { (0x30...0x39).contains($0) }
}

final class ForegroundFoldersResearch {
  struct EntryApplication {
    let pid: pid_t
    let version: () -> String?
    let isAlive: () -> Bool
  }

  private enum EntryPhase: String {
    case trust = "entry_trust", appCount = "entry_app_count", version = "entry_version"
    case timeout = "entry_timeout", focus = "entry_focus", windowCount = "entry_window_count"
    case composer = "entry_composer", draft = "entry_draft", foldersChip = "entry_folders_chip"
    case deadline = "entry_deadline"
  }

  private let appIsAlive: () -> Bool
  private let samePID: (AXUIElement) -> Bool
  private let ax: AXUIElement
  private let chat: ChatHandle<AXUIElement>
  private let chip: AXUIElement
  private let checkFocus: () throws -> Void
  private let makeRead: (String, TimeInterval, TimeInterval) -> AXRead
  private let target: CanonicalFolder
  private let emit: ([String: Any]) -> Void

  convenience init(target: CanonicalFolder, emit: @escaping ([String: Any]) -> Void,
    applications: () -> [EntryApplication] = {
      NSRunningApplication.runningApplications(withBundleIdentifier: "com.google.GeminiMacOS").map { app in
        EntryApplication(pid: app.processIdentifier, version: {
          app.bundleURL.flatMap(Bundle.init(url:))?.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String
        }, isAlive: { !app.isTerminated })
      }
    }, isAXTrusted: () -> Bool = AXIsProcessTrusted, setAXTimeout: () -> AXError = {
      AXUIElementSetMessagingTimeout(AXUIElementCreateSystemWide(), 0.6)
    }
  ) throws {
    func refuse(_ phase: EntryPhase) -> Round1Failure {
      emit(["event": "research_failure", "phase": phase.rawValue, "reason": Round1Failure.entry.rawValue])
      return .entry
    }
    func observe<T>(_ phase: EntryPhase, _ read: () throws -> T) throws -> T {
      do { return try read() }
      catch { throw refuse(phase) }
    }

    let apps = applications()
    guard apps.count == 1, let app = apps.first else { throw refuse(.appCount) }
    // Refuse a different release before touching Accessibility, including the trust probe.
    guard isSupportedRound1GeminiVersion(app.version()) else { throw refuse(.version) }
    guard isAXTrusted() else { throw refuse(.trust) }
    guard setAXTimeout() == .success else { throw refuse(.timeout) }
    let ax = AXUIElementCreateApplication(app.pid)
    let focus = try observe(.focus) {
      let focus = try ResearchFocus(pid: app.pid)
      try focus.check()
      return focus
    }
    let read = AXRead(stage: "research_entry")
    let windows: [AXUIElement]? = try observe(.windowCount) { try read.attr(ax, kAXWindowsAttribute) }
    guard let windows, windows.count == 1, let window = windows.first else { throw refuse(.windowCount) }
    let inventory = try observe(.composer) { try Gemini.composerInventory(window, read: read) }
    let composers = inventory.inputs.filter { $0.isTextArea && $0.descriptionClass.isFreshMode }
    guard composers.count == 1, let composer = composers.first, composer.descriptionClass == .task,
      composer.editable else { throw refuse(.composer) }
    guard inventory.inputs.allSatisfy({ !$0.editable || $0.state == .empty }) else { throw refuse(.draft) }
    guard let chip = try observe(.foldersChip, { try Self.findChip(window, read) }) else { throw refuse(.foldersChip) }
    try observe(.deadline) { try read.check() }
    self.init(ax: ax, chat: ChatHandle(window: window, composer: composer.element), chip: chip,
      target: target, emit: emit, appIsAlive: app.isAlive, samePID: { node in
        var pid: pid_t = 0
        return AXUIElementGetPid(node, &pid) == .success && pid == app.pid
      }, checkFocus: focus.check, makeRead: { AXRead(stage: $0, deadline: $1, budget: $2) })
  }

  init(ax: AXUIElement, chat: ChatHandle<AXUIElement>, chip: AXUIElement, target: CanonicalFolder,
    emit: @escaping ([String: Any]) -> Void, appIsAlive: @escaping () -> Bool,
    samePID: @escaping (AXUIElement) -> Bool, checkFocus: @escaping () throws -> Void,
    makeRead: @escaping (String, TimeInterval, TimeInterval) -> AXRead
  ) {
    self.ax = ax
    self.chat = chat
    self.chip = chip
    self.target = target
    self.emit = emit
    self.appIsAlive = appIsAlive
    self.samePID = samePID
    self.checkFocus = checkFocus
    self.makeRead = makeRead
  }

  func access(perform: @escaping (Round1Action<AXUIElement>, AXUIElement) -> AXError) -> Round1Access<AXUIElement> {
    Round1Access(visible: visible, inventory: inventory, prepare: prepare, perform: perform)
  }

  func run() throws {
    let queue = DispatchQueue(label: "gemini.foreground-research.actions")
    try runRound1(access(perform: { action, node in
      let name = switch action {
      case .cancel: kAXCancelAction
      default: kAXPressAction
      }
      return AXUIElementPerformAction(node, name as CFString)
    }), target: target, now: { ProcessInfo.processInfo.systemUptime },
      tick: { RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.025)) },
      enqueue: { queue.async(execute: DispatchWorkItem(block: $0)) }, emit: emit)
  }

  private static func findChip(_ window: AXUIElement, _ read: AXRead) throws -> AXUIElement? {
    try read.unique(window) { node in
      let role: String? = try read.attr(node, kAXRoleAttribute)
      guard role == kAXButtonRole else { return false }
      return try read.attr(node, kAXDescriptionAttribute) == "Folders"
    }
  }

  private func singleton(_ read: AXRead) throws {
    guard appIsAlive() else { throw Round1Failure.entry }
    let windows: [AXUIElement]? = try read.attr(ax, kAXWindowsAttribute)
    guard windows == [chat.window] else { throw Round1Failure.entry }
  }

  private func bound(_ menu: AXUIElement, _ read: AXRead) throws -> Bool {
    guard samePID(chat.window), samePID(chip), samePID(menu), try read.attr(menu, kAXRoleAttribute) == kAXMenuRole else {
      return false
    }
    let shown: AXUIElement? = try read.attr(chip, kAXShownMenuUIElementAttribute)
    if let shown { return shown == menu }
    // A retained AXParent chain does not prove that the menu is still open.
    guard try focusedMenu(read) == menu else { return false }
    var node = menu
    for _ in 0..<8 {
      guard let parent: AXUIElement = try read.attr(node, kAXParentAttribute), parent != node else { return false }
      if parent == chip { return true }
      if parent == chat.window { return false }
      node = parent
    }
    return false
  }

  private func focusedMenu(_ read: AXRead) throws -> AXUIElement? {
    // A focused descendant can expose a menu outside AXWindows.
    var focused: AXUIElement? = try read.attr(ax, kAXFocusedUIElementAttribute)
    for _ in 0..<8 {
      guard let node = focused, node != chat.window, node != ax else { return nil }
      if try read.attr(node, kAXRoleAttribute) == kAXMenuRole { return node }
      focused = try read.attr(node, kAXParentAttribute)
    }
    guard focused == nil else { throw Round1Failure.ownership }
    return nil
  }

  private func observedMenu(_ read: AXRead) throws -> AXUIElement? {
    try singleton(read)
    let nodes = try read.nodes(chat.window)
    guard nodes.contains(chip) else { throw Round1Failure.ownership }
    var menus = Set(try nodes.filter { try read.attr($0, kAXRoleAttribute) == kAXMenuRole })
    let shown: AXUIElement? = try read.attr(chip, kAXShownMenuUIElementAttribute)
    if let shown { menus.insert(shown) }
    let focused = try focusedMenu(read)
    if let focused { menus.insert(focused) }
    guard menus.count <= 1 else { throw Round1Failure.ownership }
    if let menu = menus.first {
      guard (menu == shown || menu == focused), try bound(menu, read) else { throw Round1Failure.ownership }
    }
    try read.check()
    return menus.first
  }

  private func visible(_ deadline: TimeInterval) throws -> AXUIElement? {
    try checkFocus()
    let menu = try observedMenu(makeRead("research_visibility", deadline, 2))
    try checkFocus()
    return menu
  }

  private func prepare(_ action: Round1Action<AXUIElement>, _ deadline: TimeInterval,
    _ log: Round1RowLog
  ) throws -> AXUIElement {
    try checkFocus()
    if case .select(let menu, let row, let baseline) = action {
      let read = makeRead("research_selection", deadline, 4)
      return try prepareRound1Selection(row, baseline: baseline, target: target, discover: {
        try self.singleton(read)
        var children: [(AXUIElement, [AXUIElement])] = []
        var chips: [AXUIElement] = []
        let drafts = try Gemini.composerInventory(self.chat.window, read: read, excluding: menu,
          observeChildren: { children.append(($0, $1)) }, observeFolders: { chips.append($0) })
        guard chips == [self.chip], drafts.roles[kAXMenuRole, default: 0] == 0 else { throw Round1Failure.entry }
        try requireRound1DraftInventory(self.chat, drafts)
        return Round1WindowInventory(drafts: drafts, children: children)
      }, attestMenu: {
        try self.readRows(menu, stage: .beforeSelection, generation: 1, read: read, log: log)
      }, terminalGuard: { inventory, current in
        // Every edge leading to the captured composer and chip is checked without another walk.
        try inventory.verifyMembership { try read.attr($0, kAXChildrenAttribute) ?? [] }
        try self.verifyDraft(inventory.drafts, read: read)
        try self.verifyPinnedControls(read)
        let fresh = try self.rowEvidence(current.id, enclosure: current.id, read: read, childLimit: 16)
          .proof(id: current.id)
        guard fresh?.identity == current.identity, fresh?.checked == false else { throw Round1Failure.readback }
        guard try self.bound(menu, read), try self.isDescendant(current.id, of: menu, read: read) else {
          throw Round1Failure.ownership
        }
        try self.finishAction(current.id, read)
      })
    }

    let discovery = makeRead("research_action_discovery", deadline, 2)
    let visible = try observedMenu(discovery)
    if case .cancel(let menu) = action {
      guard visible == menu, try bound(menu, discovery) else { throw Round1Failure.ownership }
      try finishAction(menu, discovery)
      return menu
    }
    guard visible == nil else { throw Round1Failure.ownership }
    let scan = makeRead("research_action_discovery", deadline, 2)
    let windowChildren: [AXUIElement]? = try scan.attr(chat.window, kAXChildrenAttribute)
    var chips: [AXUIElement] = []
    let inventory = try Gemini.composerInventory(chat.window, read: scan, observeFolders: { chips.append($0) })
    guard chips == [chip] else { throw Round1Failure.entry }
    let read = makeRead("research_action", deadline, 2)
    try verifyDraft(inventory, read: read)
    try singleton(read)
    guard let windowChildren, try read.attr(chat.window, kAXChildrenAttribute) == windowChildren,
      try isWindowMember(chat.composer, read: read), try isWindowMember(chip, read: read)
    else { throw Round1Failure.entry }
    try verifyPinnedControls(read)
    let shown: AXUIElement? = try read.attr(chip, kAXShownMenuUIElementAttribute)
    let children: [AXUIElement] = try read.attr(chip, kAXChildrenAttribute) ?? []
    guard shown == nil else { throw Round1Failure.ownership }
    for child in children where try read.attr(child, kAXRoleAttribute) == kAXMenuRole {
      throw Round1Failure.ownership
    }
    try finishAction(chip, read)
    return chip
  }

  private func verifyDraft(_ inventory: ComposerInventory<AXUIElement>, read: AXRead) throws {
    try verifyRound1DraftBoundary(chat, inventory: inventory, inputValue: { try read.attr($0, kAXValueAttribute) },
      editable: { try read.editableValue($0) }, windows: { try read.attr(ax, kAXWindowsAttribute) ?? [] })
  }

  private func verifyPinnedControls(_ read: AXRead) throws {
    guard appIsAlive(), samePID(chat.window), samePID(chat.composer), samePID(chip),
      try read.attr(chat.composer, kAXRoleAttribute) == kAXTextAreaRole,
      try read.attr(chat.composer, kAXDescriptionAttribute) == "Assign a task",
      try read.attr(chip, kAXRoleAttribute) == kAXButtonRole,
      try read.attr(chip, kAXDescriptionAttribute) == "Folders"
    else { throw Round1Failure.entry }
  }

  private func isWindowMember(_ handle: AXUIElement, read: AXRead) throws -> Bool {
    var node = handle
    for _ in 0..<8 {
      guard let parent: AXUIElement = try read.attr(node, kAXParentAttribute), parent != node,
        let siblings: [AXUIElement] = try read.attr(parent, kAXChildrenAttribute), siblings.contains(node) else { return false }
      if parent == chat.window { return true }
      node = parent
    }
    return false
  }

  private func isDescendant(_ child: AXUIElement, of root: AXUIElement, read: AXRead) throws -> Bool {
    var parent = child
    for _ in 0..<8 {
      guard let next: AXUIElement = try read.attr(parent, kAXParentAttribute), next != parent,
        let children: [AXUIElement] = try read.attr(next, kAXChildrenAttribute), children.contains(parent)
      else { return false }
      if next == root { return true }
      parent = next
    }
    return false
  }

  private func finishAction(_ node: AXUIElement, _ read: AXRead) throws {
    let identifier: String? = try read.attr(node, kAXIdentifierAttribute)
    guard samePID(node), identifier != "send_button" else { throw Round1Failure.action }
    try read.check()
    try checkFocus()
  }

  private func inventory(_ menu: AXUIElement?, _ stage: Round1Stage, _ generation: Int,
    _ deadline: TimeInterval, _ log: Round1RowLog
  ) throws -> [FolderRow<AXUIElement>] {
    try checkFocus()
    let rows = try readRows(menu, stage: stage, generation: generation,
      read: makeRead("research_inventory", deadline, stage == .firstOpen ? 4 : 2), log: log)
    try checkFocus()
    return rows
  }

  struct Field {
    let value: Any?
    let readable: Bool
    var string: String? { value as? String }
    var kind: String {
      guard readable else { return "unreadable" }
      guard let value else { return "absent" }
      let text = (value as? URL)?.absoluteString ?? string
      if let text {
        if text.hasPrefix("/") || URL(string: text)?.isFileURL == true { return "absolute" }
        if folderPathInput(text) {
          return resolveFolder(text, home: NSHomeDirectory()) == nil ? "unreadable" : "tilde_resolvable"
        }
      }
      return "text"
    }

    var path: String? {
      if let url = value as? URL, url.isFileURL { return url.path }
      if let text = string, text.hasPrefix("file:"), let url = URL(string: text), url.isFileURL { return url.path }
      return string.flatMap { folderPathInput($0) ? $0 : nil }
    }
  }

  struct Evidence {
    let role: String?
    let subrole: String?
    let fields: [String: Field]
    let children: [(String?, [Field])]
    let checked: Bool?
    let classification: String

    func proof<Node: Equatable>(id: Node,
      resolve: (String) -> CanonicalFolder? = { resolveFolder($0, home: NSHomeDirectory()) }
    ) -> FolderRow<Node>? {
      guard classification == "folder", let checked else { return nil }
      let sources = ["title", "description", "help", "value", "identifier", "url"].compactMap { fields[$0] }
        + children.flatMap { $0.1 }
      // An absent/unsupported attribute is not an AX read failure that might conceal a competing path.
      guard sources.allSatisfy(\.readable) else { return nil }
      if fields["title"]?.string == "All files" || fields["description"]?.string == "All files" {
        return FolderRow(id: id, identity: .allFiles, checked: checked)
      }
      let paths = sources.compactMap(\.path)
      let roots = paths.compactMap(resolve)
      guard paths.count == roots.count, Set(roots).count == 1, let root = roots.first else { return nil }
      return FolderRow(id: id, identity: .approved(root), checked: checked)
    }

    func event(stage: Round1Stage, generation: Int, ordinal: Int) -> [String: Any] {
      ["event": "research_row", "stage": stage.rawValue, "generation": generation, "ordinal": ordinal,
        "role": safeFolderRole(role), "subrole": safeAXSubrole(subrole),
        "childRoles": children.map { safeFolderRole($0.0) },
        "childPathKinds": children.map { $0.1.map(\.kind) },
        "kinds": fields.mapValues(\.kind), "classification": classification,
        "checked": checked.map { $0 ? "checked" : "unchecked" } ?? "unknown",
        "checkSource": role == kAXCheckBoxRole ? "value" : role == kAXMenuItemRole ? "mark" : "none"]
    }
  }

  private func rowEvidence(_ node: AXUIElement, enclosure: AXUIElement, read: AXRead,
    childLimit: Int = 1200, expectedChildren: [AXUIElement]? = nil
  ) throws -> Evidence {
    func field(_ node: AXUIElement, _ key: String) -> Field {
      do { return Field(value: try read.attr(node, key, as: Any.self), readable: true) }
      catch { return Field(value: nil, readable: false) }
    }
    let role = field(node, kAXRoleAttribute).string
    let subrole = field(enclosure, kAXSubroleAttribute).string
    let keys = ["title": kAXTitleAttribute, "description": kAXDescriptionAttribute, "help": kAXHelpAttribute,
      "value": kAXValueAttribute, "identifier": kAXIdentifierAttribute, "url": kAXURLAttribute,
      "mark": kAXMenuItemMarkCharAttribute]
    let fields = keys.mapValues { field(node, $0) }
    let names = [fields["title"]?.string, fields["description"]?.string]
    let children: [AXUIElement] = try read.attr(enclosure, kAXChildrenAttribute) ?? []
    guard children.count <= childLimit else { throw Round1Failure.inventory }
    if let expectedChildren {
      guard children.count == expectedChildren.count && Set(children) == Set(expectedChildren)
      else { throw Round1Failure.readback }
    }
    var childFields: [(String?, [Field])] = []
    for child in children {
      let role = field(child, kAXRoleAttribute)
      let paths = role.string == kAXStaticTextRole
        ? [kAXTitleAttribute, kAXDescriptionAttribute, kAXHelpAttribute, kAXValueAttribute,
          kAXIdentifierAttribute, kAXURLAttribute].map { field(child, $0) }
        : role.string == nil ? [Field(value: nil, readable: false)] : []
      childFields.append((role.string, paths))
    }
    let classification: String
    switch role {
    case kAXMenuItemRole where names.contains("Add new folder…") || names.contains("Add new folder..."):
      classification = "add_folder"
    case kAXTextFieldRole where names.contains("Search folders"): classification = "search"
    case kAXMenuItemRole:
      classification = try fields["mark"]?.string == nil && read.actions(node).isEmpty
        && childFields.contains(where: { [kAXScrollAreaRole, kAXTextFieldRole].contains($0.0 ?? "") })
        ? "container" : "folder"
    case kAXCheckBoxRole: classification = "folder"
    case "AXSeparator": classification = "separator"
    case kAXTableRole, kAXOutlineRole, kAXScrollAreaRole, kAXGroupRole, kAXStaticTextRole,
      kAXImageRole, kAXScrollBarRole, kAXRowRole, kAXColumnRole, "AXCell":
      classification = try read.actions(node).contains(kAXPressAction) ? "unknown" : "structure"
    default: classification = "unknown"
    }
    let checked = try? FolderAXRow.checked(role: role, value: fields["value"]?.value, mark: fields["mark"]?.string)
    return Evidence(role: role, subrole: subrole, fields: fields, children: childFields,
      checked: checked, classification: classification)
  }

  private func readRows(_ menu: AXUIElement?, stage: Round1Stage, generation: Int, read: AXRead,
    log: Round1RowLog
  ) throws -> [FolderRow<AXUIElement>] {
    var rows: [FolderRow<AXUIElement>] = []
    var complete = true
    var ordinal = 0
    func inspect(_ node: AXUIElement, _ enclosure: AXUIElement, requireFolder: Bool,
      expectedChildren: [AXUIElement]? = nil
    ) throws {
      do {
        let row = try rowEvidence(node, enclosure: enclosure, read: read, expectedChildren: expectedChildren)
        log.append(row.event(stage: stage, generation: generation, ordinal: ordinal))
        if row.classification == "folder" {
          if let proof = row.proof(id: node) { rows.append(proof) }
          else { complete = false }
        } else if requireFolder || row.classification == "unknown" { complete = false }
      } catch {
        complete = false
        log.append(["event": "research_row", "stage": stage.rawValue, "generation": generation,
          "ordinal": ordinal, "classification": "unreadable", "checked": "unknown"])
      }
      ordinal += 1
    }

    if let menu {
      guard try bound(menu, read) else { throw Round1Failure.ownership }
      var walkedChildren: [AXUIElement: [AXUIElement]] = [:]
      let nodes = try read.nodes(menu, observeChildren: { node, children in
        if Set(children).count != children.count { complete = false }
        walkedChildren[node] = children
      })
      for node in nodes.dropFirst() {
        // Row evidence reads these children again; a changed list invalidates the walk.
        guard let children = walkedChildren[node] else { throw Round1Failure.inventory }
        try inspect(node, node, requireFolder: false, expectedChildren: children)
        do {
          let role: String? = try read.attr(node, kAXRoleAttribute)
          if [kAXTableRole, kAXOutlineRole, kAXScrollAreaRole].contains(role ?? "") {
            let entries: [AXUIElement]? = try read.attr(node, kAXRowsAttribute)
            let count: Int? = try read.attr(node, kAXRowCountAttribute)
            if let entries, entries.count == count, Set(entries).count == entries.count, entries.allSatisfy(nodes.contains) {
              // Complete structural inventory.
            } else { complete = false }
          }
        } catch { complete = false }
      }
    } else {
      guard let currentChip = try Self.findChip(chat.window, read), currentChip == chip else {
        throw Round1Failure.ownership
      }
      let children: [AXUIElement] = try read.attr(currentChip, kAXChildrenAttribute) ?? []
      guard children.count == 1, let table = children.first,
        let role: String = try read.attr(table, kAXRoleAttribute), [kAXTableRole, kAXOutlineRole].contains(role),
        let entries: [AXUIElement] = try read.attr(table, kAXRowsAttribute), !entries.isEmpty,
        let count: Int = try read.attr(table, kAXRowCountAttribute), entries.count == count,
        Set(entries).count == entries.count
      else { throw Round1Failure.inventory }
      let live = try read.nodes(table)
      let all = try live.filter { try read.attr($0, kAXRoleAttribute) == kAXCheckBoxRole }
      var used = Set<AXUIElement>()
      for row in entries {
        if let checkbox = try? read.unique(row, matching: { try read.attr($0, kAXRoleAttribute) == kAXCheckBoxRole }),
          used.insert(checkbox).inserted, live.contains(row), live.contains(checkbox) {
          try inspect(checkbox, row, requireFolder: true)
        } else {
          try inspect(row, row, requireFolder: true)
          complete = false
        }
      }
      guard used == Set(all) else { throw Round1Failure.inventory }
      for node in live where !used.contains(node) {
        let role: String? = try read.attr(node, kAXRoleAttribute)
        guard [kAXTableRole, kAXOutlineRole, kAXRowRole, kAXColumnRole, "AXCell",
          kAXGroupRole, kAXStaticTextRole, kAXImageRole, kAXScrollBarRole].contains(role ?? ""),
          try !read.actions(node).contains(kAXPressAction) else { throw Round1Failure.inventory }
      }
    }
    guard complete, !rows.isEmpty else { throw Round1Failure.inventory }
    // Recheck each authoritative state after collecting all diagnostic fields.
    for row in rows {
      let role: String? = try read.attr(row.id, kAXRoleAttribute)
      let value: Any? = role == kAXCheckBoxRole ? try read.attr(row.id, kAXValueAttribute) : nil
      let mark: String? = role == kAXMenuItemRole ? try read.attr(row.id, kAXMenuItemMarkCharAttribute) : nil
      guard try FolderAXRow.checked(role: role, value: value, mark: mark) == row.checked else {
        throw Round1Failure.readback
      }
    }
    if let menu { guard try bound(menu, read) else { throw Round1Failure.ownership } }
    try read.check()
    return rows
  }
}
