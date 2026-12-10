import Foundation
import ApplicationServices

private func expect(_ condition: Bool, _ message: String) {
  guard condition else {
    FileHandle.standardError.write(Data(("FAIL: " + message + "\n").utf8))
    exit(1)
  }
}

private func rejects(_ message: String, as expected: FolderMismatch? = nil, _ run: () throws -> Void) {
  do {
    try run()
    expect(false, message)
  } catch {
    if let expected { expect(error as? FolderMismatch == expected, message + ": wrong failure") }
  }
}

private func folder(_ path: String) -> CanonicalFolder { CanonicalFolder(resolvedPath: path)! }

private func row(_ id: Int, _ path: String, checked: Bool = false) -> FolderRow<Int> {
  FolderRow(id: id, identity: .approved(folder(path)), checked: checked)
}

final class Model: FolderProbeUI {
  struct Menu: Equatable { let chat: Int; let generation: Int }
  enum Fault { case initialChecked, unapplied, extraOnReopen, loseAfterStage, clearOnDismiss, losePreStageOnClose, losePostStageOnClose, inheritOnFinalClose,
    noClosedRead, changedCatalogue, clearDraft,
    focusStolen, swappedComposer, inherit, ambiguousRow, noCollision, readError, closeError, uncheckDuringClosedShape }
  enum PressDrift: CaseIterable {
    case secondWindow, secondWindowDuringLookup, sendRebind, differentButtonLabel, unreadableDraft, draftDuringLookup
  }
  let fault: Fault?
  let finalFirstChatClose: Int
  let reuseAt: Int?
  let startInventory: ComposerInventory<Int>?
  let noOpExisting: Bool
  let diagnoseUnproven: Bool
  let finalSearchDraft: String?
  let driftAfterInventory: Bool
  let pressDrift: PressDrift?
  var pressTargets: [String] = []
  var newChatPresses: Int { pressTargets.count }
  var prepressValueReads: [Int] = []
  var readOnlyTrace: [String] = []
  var freshEvents: [[String: Any]] = []
  var checkedAtWrite: Set<Int>?
  var firstCheckedAtTransition: Set<Int>?
  var chat = 0
  var prompt = ""
  var menu: Menu?
  var generations: [Int] = []
  var visible: Set<Int> = []
  var selected: [Int] = []
  var staged = 0
  var closed: [Int] = []
  var inactive = true

  init(_ fault: Fault? = nil, finalFirstChatClose: Int = 3, reuseAt: Int? = nil,
    startInventory: ComposerInventory<Int>? = nil, noOpExisting: Bool = false, diagnoseUnproven: Bool = false,
    finalSearchDraft: String? = nil, driftAfterInventory: Bool = false, pressDrift: PressDrift? = nil
  ) {
    self.fault = fault
    self.finalFirstChatClose = finalFirstChatClose
    self.reuseAt = reuseAt
    self.startInventory = startInventory
    self.noOpExisting = noOpExisting
    self.diagnoseUnproven = diagnoseUnproven
    self.finalSearchDraft = finalSearchDraft
    self.driftAfterInventory = driftAfterInventory
    self.pressDrift = pressDrift
  }

  func freshTask(after old: Int?, draft: String) throws -> Int {
    guard old == (chat == 0 ? nil : chat), draft == prompt, menu == nil, inactive
    else { throw Failure("fixture cannot open a fresh task") }
    if chat == 0, let startInventory {
      let entry = try resolveProbeChat(windowCount: 1, inventories: [.success(startInventory)],
        emit: { freshEvents.append($0) }, fresh: { throw NoGeminiComposer() })
      guard let button = entry.existingButton else { throw Failure("fixture must start from an existing chat") }
      var live = startInventory
      var windows = [startInventory.window]
      var label = "New Chat", identifier = "fixture_new_chat"
      var draftRestored = false
      try pressExistingChat(entry.chat, button: button, windows: {
        if let draft = self.finalSearchDraft, !self.driftAfterInventory {
          live = existingInventory(startInventory.inputs.map { input in
            input.element == 1 ? ComposerInput(element: 1, isTextArea: false, editable: true,
              value: draft, label: "Search") : input
          })
        }
        return windows
      }, inventory: { _ in live }, inputValue: { node in
        self.prepressValueReads.append(node)
        guard node == 1 else { return "" }
        if draftRestored { return "PRIVATE_DRAFT_DURING_LOOKUP" }
        switch self.pressDrift {
        case .secondWindow: windows.append(99)
        case .sendRebind: identifier = "send_button"
        case .differentButtonLabel: label = "Settings"
        case .unreadableDraft: return nil
        default: break
        }
        return self.driftAfterInventory ? self.finalSearchDraft : ""
      }, newChatButtons: { window in
        if self.pressDrift == .draftDuringLookup { draftRestored = true }
        if self.pressDrift == .secondWindowDuringLookup { windows.append(99) }
        return window == startInventory.window ? [button] : []
      }, buttonAttribute: { node, key in
        guard node == button else { return nil }
        switch key {
        case kAXRoleAttribute: return kAXButtonRole
        case kAXTitleAttribute: return label
        case kAXIdentifierAttribute: return identifier
        default: return nil
        }
      }, focus: { _ in }, finalGuard: {}, perform: { handle in
        self.pressTargets.append(handle == button ? identifier : "unexpected_handle")
        return .success
      }, emit: { freshEvents.append($0) })
      try witnessTransition(reusing: true, draft: draft, existing: true,
        afterLabel: noOpExisting ? "Ask a follow-up" : "Assign a task")
    } else if let reuseAt {
      try witnessTransition(reusing: reuseAt == chat, draft: draft)
    }
    if chat == 1 { firstCheckedAtTransition = visible }
    chat += 1
    prompt = ""
    if fault != .inherit { visible = [] }
    if fault == .initialChecked { visible = [1] }
    return chat
  }

  private func witnessTransition(reusing: Bool, draft: String, existing: Bool = false,
    afterLabel: String = "Assign a task"
  ) throws {
    var probe = FreshComposerProbe(priorDraftNonEmpty: !draft.isEmpty, priorExistingChat: existing) { self.freshEvents.append($0) }
    var time = 0.0
    let result: FreshComposer<Int>
    do {
      result = try probe.wait(replacing: chat, now: { time }, pause: { time += 2.8 }, focus: {},
        find: { read in
          if time > 0 { time = 3; try read.atStage("window_walk").check() }
          return ComposerDescription(afterLabel).isFreshMode ? (reusing ? self.chat : self.chat + 1) : nil
        }, value: { _, _ in "" })
    } catch let timeout as FreshComposerTimeout {
      probe.emitAmbiguity(before: ambiguityBefore, after: ambiguityAfter)
      if diagnoseUnproven && probe.hasEmptyReuseAmbiguity {
        try inspectUnprovenFolders(timeout, focus: {
          guard self.inactive else { throw Failure("fixture foreground changed") }
        }, open: {
          self.readOnlyTrace.append("open")
          return try self.openFolders(self.chat)
        }, readOpen: { menu in
          _ = try self.readRows(menu)
          let row = FolderAXRowObservation(control: 1, enclosingRow: 1, role: "AXMenuItem",
            title: "/approved/parent", label: nil, mark: "", generation: menu.generation, ordinal: 0, stage: .openMenu)
          _ = try runObservedRow(row, attribute: { _, _ in nil }, emit: {
            if let event = $0["event"] as? String { self.readOnlyTrace.append(event) }
          })
        }, close: { menu in
          self.readOnlyTrace.append("close")
          try self.closeFolders(menu)
        }, readClosed: { menu in
          self.readOnlyTrace.append("closed_read")
          _ = try self.readClosedRows(menu)
        })
      }
      throw timeout
    }
    guard try result.taskComposer(replacing: chat, find: { result.composer },
      description: { _ in "Assign a task" }, value: { _ in "" }) != nil
    else { throw Failure("fixture Task composer did not align") }
    probe.emitWitness(result.witness)
  }

  func require(_ chat: Int, text: String, writable: Bool) throws {
    guard self.chat == chat, inactive, prompt == text, !writable || text.isEmpty else {
      throw Failure("fixture composer, draft or focus changed")
    }
  }

  func openFolders(_ chat: Int) throws -> Menu {
    guard self.chat == chat, menu == nil, inactive else { throw Failure("wrong chat or menu not closed") }
    let new = Menu(chat: chat, generation: generations.count + 1)
    generations.append(new.generation)
    menu = new
    if new.generation == 2 && fault == .extraOnReopen { visible.insert(2) }
    if new.generation == 3 {
      if fault == .loseAfterStage { visible = [] }
      if fault == .clearDraft { prompt = "" }
      if fault == .focusStolen { inactive = false }
      if fault == .swappedComposer { self.chat += 1 }
    }
    return new
  }

  func readRows(_ menu: Menu) throws -> [FolderRow<Int>] {
    guard menu == self.menu else { throw Failure("wrong menu") }
    if fault == .readError { throw Failure("readback failed") }
    return catalogue()
  }

  private func catalogue() -> [FolderRow<Int>] {
    var rows = [
      row(1, "/approved/parent", checked: visible.contains(1)),
      row(2, "/other/sample", checked: visible.contains(2)),
    ]
    if fault != .noCollision { rows.append(row(3, "/another/sample")) }
    if fault == .ambiguousRow { rows.append(row(4, "/approved/parent")) }
    return rows
  }

  func select(_ row: FolderRow<Int>, target: CanonicalFolder, from menu: Menu) throws {
    let current = try FolderMatcher(readRows(menu)).match(target)
    guard menu == self.menu, menu.chat == chat, row.id == current.id,
      row.identity == current.identity, !current.checked
    else { throw Failure("fixture refuses wrong row") }
    selected.append(row.id)
    if fault != .unapplied { visible.insert(row.id) }
  }

  func closeFolders(_ menu: Menu) throws {
    guard menu == self.menu else { throw Failure("cleanup used a different menu") }
    closed.append(menu.generation)
    if fault == .closeError { throw Failure("menu could not be closed") }
    if fault == .clearOnDismiss && menu.generation == 3 { visible = [] }
    if fault == .losePreStageOnClose && menu.generation == 2 { visible = [] }
    if fault == .losePostStageOnClose && menu.generation == finalFirstChatClose { visible = [] }
    if fault == .inheritOnFinalClose && menu.chat == 2 { visible = [1] }
    self.menu = nil
  }

  func readClosedRows(_ menu: Menu) throws -> [FolderRow<Int>] {
    guard self.menu == nil, closed.last == menu.generation, menu.chat == chat, inactive else {
      throw Failure("closed readback did not observe the same chat after dismissal")
    }
    if fault == .noClosedRead { throw Failure("closed readback unavailable") }
    if fault == .uncheckDuringClosedShape && menu.generation == 2 {
      let observed = FolderAXRowObservation.closed(entry: 10, checkbox: 1, title: "/approved/parent", label: nil,
        generation: menu.generation, ordinal: 0)
      let refreshed = try runObservedRow(observed, attribute: { _, key in
        if key == kAXMenuItemMarkCharAttribute { self.visible.remove(1) }
        return key == kAXValueAttribute ? (self.visible.contains(1) ? 1 : 0) : nil
      }, emit: { freshEvents.append($0) })
      return refreshed + catalogue().dropFirst()
    }
    let rows = catalogue()
    if fault == .changedCatalogue { return Array(rows.dropLast()) }
    return rows
  }

  func stage(_ text: String, in chat: Int) throws {
    try require(chat, text: "", writable: true)
    guard menu == nil else { throw Failure("stage ran while the menu was open") }
    checkedAtWrite = visible
    prompt = text
    staged += 1
  }

  func requireSendEnabled(_ chat: Int) throws {
    guard chat == self.chat, !prompt.isEmpty, inactive else { throw Failure("Send is disabled") }
  }
}

private func runQAReplays() throws {
  var failures = 0
  func witness(_ label: String, _ correct: Bool, _ observation: String) {
    print("\(correct ? "PASS" : "FAIL") \(label): \(observation)")
    if !correct { failures += 1 }
  }

  let fm = FileManager.default
  let directory = fm.temporaryDirectory.appendingPathComponent("qa-folder-" + UUID().uuidString)
  let broad = directory.appendingPathComponent("files")
  let closest = broad.appendingPathComponent("closer")
  defer { try! fm.removeItem(at: directory) }
  let children = ["ordinary", "\u{0301}draft"]
  for child in children {
    try fm.createDirectory(at: closest.appendingPathComponent(child), withIntermediateDirectories: true)
  }
  func resolved(_ url: URL) throws -> CanonicalFolder {
    guard let folder = resolveFolder(url.path, home: "/") else {
      throw Failure("fixture could not resolve a real path")
    }
    return folder
  }
  let matcher = try FolderMatcher([
    FolderRow(id: "broader", identity: .approved(try resolved(broad)), checked: false),
    FolderRow(id: "closest", identity: .approved(try resolved(closest)), checked: false),
  ])
  for child in children {
    let result = try matcher.match(resolved(closest.appendingPathComponent(child))).id
    witness(child == "ordinary" ? "ordinary child" : "leading combining mark", result == "closest", result)
  }

  // The rejected layout reopened an extra time after staging (last close 4 instead of 3).
  let last = CommandLine.arguments.contains("--qa-rejected-layout") ? 4 : 3
  let target = folder("/approved/parent/child")
  func outcomes(_ fault: Model.Fault?) -> (Model, Bool, [String]) {
    let model = Model(fault, finalFirstChatClose: last)
    var events: [String] = []
    do {
      try probeFolders(model, target: target) { events.append($0) }
      return (model, true, events)
    } catch {
      return (model, false, events)
    }
  }
  let (good, supported, events) = outcomes(nil)
  witness("stable closed readback", supported && good.checkedAtWrite == [1]
    && good.firstCheckedAtTransition == [1] && good.visible.isEmpty
    && events.last == "second_fresh_task_initial_state_verified", "supported=\(supported)")
  let (before, beforeSupported, _) = outcomes(.losePreStageOnClose)
  witness("pre-stage final close", !beforeSupported && before.staged == 0 && before.closed == [1, 2],
    "supported=\(beforeSupported) writes=\(before.staged) checkedAtWrite=\(String(describing: before.checkedAtWrite))")
  let (after, afterSupported, afterEvents) = outcomes(.losePostStageOnClose)
  witness("post-stage final close", !afterSupported && after.staged == 1 && after.closed.last == last
    && !afterEvents.contains("post_staging_checked_set_and_draft_verified"),
    "supported=\(afterSupported) firstCheckedAtTransition=\(String(describing: after.firstCheckedAtTransition))")
  let (second, secondSupported, secondEvents) = outcomes(.inheritOnFinalClose)
  witness("second Task final close", !secondSupported && second.chat == 2 && second.visible == [1]
    && !secondEvents.contains("second_fresh_task_initial_state_verified"),
    "supported=\(secondSupported) finalChecked=\(second.visible)")
  for fault in [Model.Fault.noClosedRead, .changedCatalogue] {
    let (model, supported, _) = outcomes(fault)
    witness("\(fault)", !supported && model.staged == 0 && model.closed == [1, 2],
      "supported=\(supported) writes=\(model.staged)")
  }
  expect(failures == 0, "QA boundary replays")
}

private func expectAXFailure(_ stage: String, code: AXError = .invalidUIElement,
  _ run: () throws -> Void
) {
  do {
    try run()
    expect(false, "expected AX failure at \(stage)")
  } catch {
    let failure = error as? AXReadError
    expect(failure?.stage == stage && failure?.code == code
      && String(describing: error).contains("stage=\(stage):")
      && String(describing: error).contains("AX \(code.rawValue)"), "wrong AX failure: \(error)")
  }
}

private func runAXReadTests() throws {
  func invalid(_ stage: String = "window_walk", _ attribute: String = "AXChildren") -> AXReadError {
    AXReadError(stage: stage, operation: "Could not read \(attribute)", code: .invalidUIElement)
  }
  let visible = try walkAXTree(0, tolerateInvalidDescendants: true, check: {}, children: { node in
    if node == 1 { throw invalid() }
    return node == 0 ? [1, 2, 3] : node == 3 ? [4] : []
  }, matching: { node in
    if node == 2 { throw invalid("window_walk", "AXRole") }
    return node != 0
  })
  expect(visible == [3, 4], "discovery must skip stale descendants but still find live siblings and targets")

  expectAXFailure("window_walk") {
    _ = try walkAXTree(0, tolerateInvalidDescendants: true, check: {}, children: { _ in throw invalid() },
      matching: { _ in true })
  }
  expectAXFailure("window_walk") {
    _ = try walkAXTree(0, tolerateInvalidDescendants: true, check: {}, children: { _ in [] },
      matching: { _ in throw invalid("window_walk", "AXRole") })
  }
  expectAXFailure("window_walk", code: .cannotComplete) {
    _ = try walkAXTree(0, tolerateInvalidDescendants: true, check: {}, children: { $0 == 0 ? [1] : [] },
      matching: { node in
        if node == 1 { throw AXReadError(stage: "window_walk", operation: "Read AXRole", code: .cannotComplete) }
        return false
      })
  }

  let stages: [(AXCatalogueStage, String)] = [(.openMenu, "open_menu_read"), (.closedCatalogue, "closed_catalogue_read")]
  for (stage, name) in stages {
    var resolutions = 0, pauses = 0
    var visited: [Int] = []
    let live = try readAXCatalogue(stage, resolve: { _ in resolutions += 1; return resolutions },
      snapshot: { chip, read in
        try walkAXTree(chip * 10, tolerateInvalidDescendants: false, check: {}, children: { node in
          visited.append(node)
          if node == 12 { throw invalid(read.stage) }
          return node == chip * 10 ? [node + 1, node + 2] : []
        }, matching: { $0 != chip * 10 })
      }, pause: { pauses += 1 })
    expect(live == [21, 22] && visited == [10, 11, 12, 20, 21, 22] && resolutions == 2 && pauses == 1,
      "\(name) must discard the partial tree and read a fresh control")

    resolutions = 0
    pauses = 0
    expectAXFailure(name) {
      _ = try readAXCatalogue(stage, resolve: { _ in resolutions += 1; return resolutions },
        snapshot: { _, read -> [Int] in throw invalid(read.stage) }, pause: { pauses += 1 })
    }
    expect(resolutions == 3 && pauses == 2, "\(name) retry budget must be exactly three attempts")

    resolutions = 0
    expectAXFailure("window_walk") {
      _ = try readAXCatalogue(stage, resolve: { _ -> Int in resolutions += 1; throw invalid() },
        snapshot: { _, _ in expect(false, "must not read a catalogue from an invalid window") },
        pause: { expect(false, "must not retry an invalid pinned window") })
    }
    expect(resolutions == 1, "invalid pinned window must stop resolution")

    resolutions = 0
    pauses = 0
    do {
      _ = try readAXCatalogue(stage, resolve: { _ in resolutions += 1; return resolutions },
        snapshot: { chip, read -> [Int] in
          if chip == 1 { throw invalid(read.stage) }
          throw Failure("Incomplete catalogue")
        }, pause: { pauses += 1 })
      expect(false, "incomplete catalogue must not be certified")
    } catch let error as Failure {
      expect(error.description == "Incomplete catalogue", "incomplete fresh catalogue must fail after recovery")
    }
    expect(resolutions == 2 && pauses == 1, "only an invalid AX element is retryable")
  }
  print("AX read witnesses passed: transient descendants, invalid roots, and strict fresh catalogue retries.")
}

private func freshProbeFailure(_ run: () throws -> Void) -> String {
  do {
    try run()
    expect(false, "fresh composer probe must fail closed")
    return ""
  } catch { return String(describing: error) }
}

private func expectFreshSamples(_ events: [[String: Any]], _ outcomes: [String]) {
  expect(events.compactMap { $0["outcome"] as? String } == outcomes,
    "fresh composer sample classifications must match: \(outcomes)")
  expect(events.enumerated().allSatisfy { i, event in
    Set(event.keys) == ["event", "outcome", "sample", "elapsedMs"]
      && event["event"] as? String == "fresh_composer_sample"
      && event["sample"] as? Int == i + 1 && (event["elapsedMs"] as? Int ?? -1) >= 0
  }, "composer diagnostics must contain only the four safe JSONL fields")
}

private func runFreshComposerProbeTests() throws {
  let draft = "PRIVATE_DRAFT /private/path token=PRIVATE_TOKEN"
  var events: [[String: Any]] = []
  var probe = FreshComposerProbe { events.append($0) }
  var reads: [Int] = []
  func value(_ element: Int) -> String? {
    reads.append(element)
    switch element {
    case 2: return nil
    case 3: return draft
    default: return ""
    }
  }
  let notFresh = try [Int?.none, 1, 2, 3].map { candidate in
    try probe.sample(replacing: 1, find: { candidate }, value: value)
  }
  let timeout = probe.failure("Gemini did not expose fresh_empty_composer.").description
  let fresh = try probe.sample(replacing: 1, find: { 4 }, value: value)
  expect(notFresh == [nil, nil, nil, nil] && fresh?.composer == 4 && reads == [2, 3, 4],
    "accept only a different composer with a readable empty value; no redundant reads")
  expectFreshSamples(events, ["noMatch", "sameElement", "replacementValueMissing",
    "replacementNonempty", "accepted"])
  let json = String(decoding: try JSONSerialization.data(withJSONObject: events), as: UTF8.self)
  expect(timeout.contains("lastOutcome=replacementNonempty, samples=4")
    && !["PRIVATE_DRAFT", "PRIVATE_TOKEN", "private/path"].contains(where: (timeout + json).contains),
    "timeout and JSONL diagnostics must identify the failed condition without draft text, path, or token")
}

private func runFreshComposerDeadlineTests() throws {
  var events: [[String: Any]] = []
  var probe = FreshComposerProbe { events.append($0) }
  let old = try probe.sample(replacing: 1, find: { 1 }, value: { _ in
    expect(false, "must not read the old composer's value"); return ""
  })
  let deadline = freshProbeFailure {
    _ = try probe.sample(replacing: 1, find: {
      try AXRead(stage: "window_walk", deadline: -.infinity).check()
      return 2
    }, value: { _ in expect(false, "expired walk must not read AXValue"); return "" })
  }
  expectFreshSamples(events, ["sameElement", "walkDeadline"])
  expect(old == nil && deadline.contains("stage=window_walk:")
    && deadline.contains("lastOutcome=walkDeadline, samples=2")
    && deadline.contains("sameElement:1,walkDeadline:1"), "walk deadline must remain terminal with its prior evidence")

  let ambiguous = freshProbeFailure {
    _ = try probe.sample(replacing: 1, find: { throw Failure("Pinned window has ambiguous composers.") },
      value: { _ in expect(false, "ambiguous walk must not read AXValue"); return "" })
  }
  expect(ambiguous == "Pinned window has ambiguous composers." && events.count == 2,
    "ambiguous window errors must remain terminal and not be reported as a freshness miss")

  events = []
  probe = FreshComposerProbe { events.append($0) }
  let valueError = AXReadError(stage: "fresh_empty_composer", operation: "Could not read AXValue", code: .cannotComplete)
  let unreadable = freshProbeFailure {
    _ = try probe.sample(replacing: 1, find: { 2 }, value: { _ in throw valueError })
  }
  expectFreshSamples(events, ["replacementValueMissing"])
  expect(unreadable == valueError.description, "unreadable replacement errors must propagate, not retry or accept")
}

private let ambiguityBefore = FreshChatSnapshot(newChatEnabled: false, composerDescription: "Ask Gemini",
  windowTitle: "PRIVATE_TITLE /private/before", roles: ["AXTextArea": 1, "AXButton": 2, "PRIVATE_ROLE": 5],
  foldersChipPresent: false)
private let ambiguityAfter = FreshChatSnapshot(newChatEnabled: true, composerDescription: "Assign a task",
  windowTitle: "", roles: ["AXTextArea": 1, "AXGroup": 3], foldersChipPresent: true)

private func freshWitnessEvents(_ model: Model) -> [[String: Any]] {
  model.freshEvents.filter { $0["event"] as? String == "fresh_chat_witness" }
}

private func reusedDraftClearedWitness() throws {
  var probe = FreshComposerProbe(priorDraftNonEmpty: true) { _ in }
  let observed = try probe.sample(replacing: 1, find: { 1 }, value: { _ in "" })
  expect(observed?.witness == .reusedDraftCleared && observed?.composer == 1, "cleared non-empty draft witnesses reuse")
  let result = observed!
  let accepted = try result.taskComposer(replacing: 1, find: { 1 },
    description: { _ in "Assign a task" }, value: { _ in "" })
  let changedForTask = try result.taskComposer(replacing: 1, find: { 2 },
    description: { _ in "Assign a task" }, value: { _ in "" })
  let ask = try result.taskComposer(replacing: 1, find: { 1 },
    description: { _ in "Ask Gemini" }, value: { _ in "" })
  let nonempty = try result.taskComposer(replacing: 1, find: { 1 },
    description: { _ in "Assign a task" }, value: { _ in "not empty" })
  expect(accepted == 1 && changedForTask == 2 && ask == nil && nonempty == nil,
    "reused handle or a Task-mode replacement still requires Task mode and an empty draft")
  let swapped = freshProbeFailure {
    _ = try result.taskComposer(replacing: 1, find: { throw Failure("Pinned Gemini window vanished.") },
      description: { _ in "Assign a task" }, value: { _ in "" })
  }
  expect(swapped == "Pinned Gemini window vanished.", "Task alignment must not accept a composer from a swapped window")

  let target = folder("/approved/parent/child")
  let clean = Model(reuseAt: 1)
  var events: [String] = []
  try probeFolders(clean, target: target) { events.append($0) }
  let evidence = freshWitnessEvents(clean)
  expect(evidence.count == 2 && evidence.last?["witness"] as? String == "reused_draft_cleared"
    && evidence.last?["priorDraftNonEmpty"] as? Bool == true
    && clean.firstCheckedAtTransition == [1] && clean.visible.isEmpty && clean.closed == [1, 2, 3, 4]
    && events.last == "second_fresh_task_initial_state_verified", "reused draft reset must corroborate folder reset")
  for fault in [Model.Fault.inherit, .inheritOnFinalClose] {
    let retained = Model(fault, reuseAt: 1)
    var reported: [String] = []
    let reason = freshProbeFailure { try probeFolders(retained, target: target) { reported.append($0) } }
    expect(reason == "Second fresh Task inherited a selection or lost the approved root."
      && freshWitnessEvents(retained).last?["witness"] as? String == "reused_draft_cleared"
      && retained.prompt.isEmpty && retained.visible == [1] && retained.closed == [1, 2, 3, 4]
      && !reported.contains("second_fresh_task_initial_state_verified"), "retained folder fails from either catalogue despite clearing text")
  }
}

private func reusedDraftNotClearedWitness() throws {
  var events: [[String: Any]] = []
  var probe = FreshComposerProbe(priorDraftNonEmpty: true) { events.append($0) }
  let unchanged = try probe.sample(replacing: 1, find: { 1 }, value: { _ in "unchanged" })
  let missing = try probe.sample(replacing: 1, find: { 1 }, value: { _ in nil })
  expect(unchanged == nil && missing == nil, "reuse requires a readable empty value, not old text or nil")
  expectFreshSamples(events, ["sameElement", "sameElement"])
}

private func replacedNonemptyDraftWitness() throws {
  var probe = FreshComposerProbe(priorDraftNonEmpty: true) { _ in }
  let result = try probe.sample(replacing: 1, find: { 2 }, value: { _ in "" })
  expect(result?.witness == .replacedEmpty, "different empty handle remains valid for non-empty prior draft")
  let matched = try result?.taskComposer(replacing: 1, find: { 2 },
    description: { _ in "Assign a task" }, value: { _ in "" })
  let old = try result?.taskComposer(replacing: 1, find: { 1 },
    description: { _ in "Assign a task" }, value: { _ in "" })
  expect(matched == 2 && old == nil, "replacement witness must not realign to the old handle")
}

private func alreadyEmptyReuseWitness() throws {
  let ambiguous = Model(reuseAt: 0)
  var phases: [String] = []
  let reason = freshProbeFailure { try probeFolders(ambiguous, target: folder("/approved/parent/child")) { phases.append($0) } }
  expect(reason.contains("lastOutcome=sameElement, samples=1") && !reason.contains("walkDeadline")
    && phases.isEmpty && ambiguous.generations.isEmpty && ambiguous.selected.isEmpty && ambiguous.staged == 0,
    "outer cutoff must preserve sameElement and block all downstream actions")
  expect(ambiguous.freshEvents.count == 2, "one sameElement sample and one read-only ambiguity event")
  let event = ambiguous.freshEvents.last!
  let expectedKeys: Set<String> = ["event", "disposition", "priorDraftNonEmpty", "newChatEnabledBefore",
    "newChatEnabledAfter", "composerModeBefore", "composerModeAfter", "windowTitleChanged",
    "windowTitleEmptyBefore", "windowTitleEmptyAfter", "roleHistogramBefore", "roleHistogramAfter",
    "foldersChipPresentBefore", "foldersChipPresentAfter", "samples", "outcomes"]
  expect(Set(event.keys) == expectedKeys && event["event"] as? String == "fresh_chat_ambiguity"
    && event["disposition"] as? String == "INCONCLUSIVE_FRESH_CHAT_WITNESS"
    && event["priorDraftNonEmpty"] as? Bool == false && event["newChatEnabledBefore"] as? Bool == false
    && event["newChatEnabledAfter"] as? Bool == true && event["composerModeBefore"] as? String == "ask"
    && event["composerModeAfter"] as? String == "task" && event["windowTitleChanged"] as? Bool == true
    && event["windowTitleEmptyBefore"] as? Bool == false && event["windowTitleEmptyAfter"] as? Bool == true
    && event["foldersChipPresentBefore"] as? Bool == false && event["foldersChipPresentAfter"] as? Bool == true
    && event["samples"] as? Int == 1 && event["outcomes"] as? [String: Int] == ["sameElement": 1],
    "ambiguity event must expose the specified safe structural fields, never proof")
  let histogram = ["AXScrollArea": 0, "AXWebArea": 0, "AXList": 0, "AXStaticText": 0, "AXGroup": 0,
    "AXButton": 2, "AXTextArea": 1]
  expect(event["roleHistogramBefore"] as? [String: Int] == histogram
    && (event["roleHistogramAfter"] as? [String: Int])?["AXGroup"] == 3, "histogram must include only allowed roles")
  let json = String(decoding: try JSONSerialization.data(withJSONObject: ambiguous.freshEvents), as: UTF8.self)
  expect(!["PRIVATE_TITLE", "private/before", "PRIVATE_ROLE", "PRIVATE_DRAFT", "PRIVATE_TOKEN"]
    .contains(where: (reason + json).contains), "ambiguity reason and JSONL must not expose private values")

  var now = 0.0
  var samples: [[String: Any]] = []
  var probe = FreshComposerProbe { samples.append($0) }
  let stall = freshProbeFailure {
    _ = try probe.wait(replacing: 1, now: { now }, pause: {}, focus: {}, find: { read in
      now = 1.5
      try read.atStage("window_walk").check()
      return 1
    }, value: { _, _ in "" })
  }
  expectFreshSamples(samples, ["walkDeadline"])
  expect(stall.contains("stage=window_walk:") && stall.contains("lastOutcome=walkDeadline, samples=1"),
    "genuine single-sample 1.5-second stall must not be treated as outer expiry")
}

private func replacedEmptyDraftWitness() throws {
  let model = Model(reuseAt: -1)
  try probeFolders(model, target: folder("/approved/parent/child")) { _ in }
  let evidence = freshWitnessEvents(model)
  expect(evidence.count == 2 && evidence.first?["witness"] as? String == "replaced_empty"
    && evidence.first?["priorDraftNonEmpty"] as? Bool == false && model.selected == [1],
    "empty prior draft with a different empty handle still passes")
}

private func freshChatSafetyWitness() {
  var probe = FreshComposerProbe { _ in expect(false, "focus loss must abort before a sample is recorded") }
  let focus = freshProbeFailure {
    _ = try probe.wait(replacing: 1, focus: { throw Failure("Foreground changed") },
      find: { _ in expect(false, "focus loss must abort before any AX walk"); return 2 }, value: { _, _ in "" })
  }
  expect(focus == "Foreground changed", "fresh polling still fails closed on focus change")
}

private func freshChatFoldersChipCacheWitness() throws {
  let old = ChatHandle(window: 0, composer: 1)
  let oldChip = 10, newChip = 11
  func resolve(_ cache: FoldersChipCache<Int>, in chat: ChatHandle<Int>, chips: [Int: Bool]) throws -> Int {
    try cache.resolve(in: chat, reachable: { chips[$0] != nil }, unique: {
      guard let chip = try uniqueAXControl(chips.keys.sorted()) else { throw Failure("Folders missing") }
      return chip
    })
  }

  var cache = FoldersChipCache<Int>()
  cache.remember(oldChip, in: old)
  let next = cache.finishFreshChat(window: old.window, composer: old.composer)
  expect(next == old, "fixture must reuse the actual chat handle")
  let ambiguous = freshProbeFailure {
    _ = try resolve(cache, in: next, chips: [oldChip: false, newChip: true])
  }
  expect(ambiguous == "Gemini exposed ambiguous controls.", "reused chat must not certify the stale unchecked chip")

  let cleared = try resolve(cache, in: next, chips: [oldChip: false])
  expect(cleared == oldChip, "a single reused cleared chip must still resolve")
}

private func freshChatLateReadWitnesses() {
  func poll(firstSame: Bool = false, walkReturnsAt: Double? = nil, valueReturnsAt: Double? = nil,
    checkInValue: Bool = false
  ) -> (result: FreshComposer<Int>?, reason: String, outcomes: [String], valuesRead: Int) {
    var now = 0.0
    var walks = 0, values = 0
    var events: [[String: Any]] = []
    var probe = FreshComposerProbe { events.append($0) }
    let result: FreshComposer<Int>?
    let reason: String
    do {
      result = try probe.wait(replacing: 1, now: { now }, pause: { now += 2.8 }, focus: {}, find: { _ in
        walks += 1
        if firstSame && walks == 1 { return 1 }
        if let walkReturnsAt { now = walkReturnsAt }
        return 2
      }, value: { _, read in
        values += 1
        if let valueReturnsAt { now = valueReturnsAt }
        if checkInValue { try read.check() }
        return ""
      })
      reason = ""
    } catch {
      result = nil
      reason = String(describing: error)
    }
    return (result, reason, events.compactMap { $0["outcome"] as? String }, values)
  }

  let lateValue = poll(valueReturnsAt: 1.55)
  expect(lateValue.result == nil && lateValue.reason.contains("lastOutcome=walkDeadline")
    && lateValue.outcomes == ["walkDeadline"], "value returned after the sample cap must not certify an empty composer")

  let lateWalk = poll(firstSame: true, walkReturnsAt: 3.05)
  expect(lateWalk.result == nil && lateWalk.reason.contains("lastOutcome=sameElement, samples=1")
    && lateWalk.outcomes == ["sameElement"] && lateWalk.valuesRead == 0,
    "late walk at the outer cutoff must preserve sameElement without reading AXValue")

  let outerValue = poll(firstSame: true, valueReturnsAt: 3.05)
  expect(outerValue.result == nil && outerValue.reason.contains("lastOutcome=sameElement, samples=1")
    && outerValue.outcomes == ["sameElement"], "late value at the outer cutoff must also preserve sameElement")

  let expiredValue = poll(valueReturnsAt: 1.5, checkInValue: true)
  expect(expiredValue.result == nil && expiredValue.reason.contains("lastOutcome=walkDeadline")
    && expiredValue.outcomes == ["walkDeadline"], "value read deadline is walkDeadline, not replacementValueMissing")

  let inBudget = poll(walkReturnsAt: 1.0, valueReturnsAt: 1.49, checkInValue: true)
  expect(inBudget.result == FreshComposer(composer: 2, witness: .replacedEmpty)
    && inBudget.outcomes == ["accepted"], "an in-budget walk and empty replacement must still be accepted")
}

private func existingInventory(_ inputs: [ComposerInput<Int>] = [
  ComposerInput(element: 0, isTextArea: true, editable: true, value: "", label: "Ask a follow-up")
]) -> ComposerInventory<Int> {
  ComposerInventory(window: 10, inputs: inputs, newChatButtons: [20], newChatEnabled: true,
    foldersPresent: false, taskModePresent: true, roles: ["AXTextArea": 1, "AXButton": 2])
}

private func existingChatTransitionWitness() throws {
  let target = folder("/approved/parent/child")
  let transitioned = Model(reuseAt: 1, startInventory: existingInventory())
  var phases: [String] = []
  try probeFolders(transitioned, target: target) { phases.append($0) }
  let witnesses = freshWitnessEvents(transitioned).compactMap { $0["witness"] as? String }
  expect(witnesses == ["reused_from_existing_chat", "reused_draft_cleared"] && transitioned.newChatPresses == 1
    && transitioned.closed == [1, 2, 3, 4] && transitioned.selected == [1] && transitioned.staged == 1
    && transitioned.firstCheckedAtTransition == [1] && transitioned.visible.isEmpty
    && phases.last == "second_fresh_task_initial_state_verified", "existing-chat AX label transition must run the complete folder proof")

  let noOp = Model(reuseAt: 1, startInventory: existingInventory(), noOpExisting: true)
  let failure = freshProbeFailure { try probeFolders(noOp, target: target) { _ in } }
  expect(failure.contains("lastOutcome=noMatch") && noOp.newChatPresses == 1 && noOp.generations.isEmpty
    && freshWitnessEvents(noOp).isEmpty, "a same-handle no-op with the old reply label must not certify freshness")
}

private func existingChatDraftGuardWitness() throws {
  let reply = ComposerInput(element: 0, isTextArea: true, editable: true, value: "", label: "Ask a follow-up")
  let nonempty = ComposerInput(element: 1, isTextArea: false, editable: true, value: "PRIVATE_DRAFT_TOKEN",
    label: "Search")
  let second = ComposerInput(element: 2, isTextArea: true, editable: true, value: "",
    label: "PRIVATE_TITLE_TOKEN", identifier: "PRIVATE_IDENTIFIER_TOKEN", subrole: "PRIVATE_SUBROLE_TOKEN")
  let unreadable = ComposerInput(element: 0, isTextArea: true, editable: true, value: nil, label: "Ask a follow-up")
  for (inputs, areas, unsafe) in [([reply, nonempty], 1, 1), ([reply, second], 2, 0), ([unreadable], 1, 1)] {
    let blocked = Model(reuseAt: 1, startInventory: existingInventory(inputs))
    let reason = freshProbeFailure { try probeFolders(blocked, target: folder("/approved/parent/child")) { _ in } }
    expect(reason == "Existing Gemini chat has no unambiguous draft-safe entry." && blocked.newChatPresses == 0
      && blocked.generations.isEmpty, "invalid input inventory must stop the probe before New Chat")
    let report = blocked.freshEvents.first
    expect(report?["event"] as? String == "window_composer_inventory" && report?["textAreaCount"] as? Int == areas
      && report?["editableNonEmptyInputCount"] as? Int == unsafe, "inventory must explain why existing chat is blocked")
    let json = String(decoding: try JSONSerialization.data(withJSONObject: blocked.freshEvents), as: UTF8.self)
    expect(!json.contains("PRIVATE_"), "inventory must not include draft, title-like labels, or untrusted metadata")
  }
  let safe = reply.diagnostic
  expect(safe["safeUiLabel"] as? String == "Ask a follow-up" && unreadable.diagnostic["safeUiLabel"] as? String == "<redacted>",
    "an allowlisted UI label is printable only for a verified empty value")
}

private func readOnlyUnprovenFoldersWitness() {
  let target = folder("/approved/parent/child")
  let model = Model(reuseAt: 0, diagnoseUnproven: true)
  do {
    try probeFolders(model, target: target) { _ in expect(false, "read-only fallback must not claim folder proof") }
    expect(false, "read-only fallback must never report SUPPORTED")
  } catch let error as InconclusiveFreshChat {
    let result = folderDiagnosticFailure(error)
    expect(result.reason.contains("lastOutcome=sameElement") && result.event["status"] as? String == "UNSUPPORTED"
      && result.event["disposition"] as? String == "INCONCLUSIVE_FRESH_CHAT_WITNESS"
      && result.event["sendPresses"] as? Int == 0, "read-only fallback keeps its inconclusive no-Send verdict")
  } catch { expect(false, "wrong read-only disposition: \(error)") }
  expect(model.readOnlyTrace == ["open", "folder_menu_row_shape", "row_proof", "close", "closed_read"]
    && model.generations == [1] && model.closed == [1] && model.selected.isEmpty && model.staged == 0,
    "same-element diagnostic must read both catalogues without selecting or staging")

  let bad = Model(.closeError, reuseAt: 0, diagnoseUnproven: true)
  let reason = freshProbeFailure { try probeFolders(bad, target: target) { _ in } }
  expect(reason.contains("menu could not be closed") && bad.readOnlyTrace.last == "close",
    "failed dismissal must abort before closed catalogue readback")
}

private func runObservedRow(_ row: FolderAXRowObservation<Int>, attribute: (Int, String) throws -> Any?,
  emit: ([String: Any]) -> Void
) throws -> [FolderRow<Int>] {
  func strictRead() throws -> ([FolderRow<Int>], [[String: Any]]) {
    var evidence: [[String: Any]] = []
    let proven = try row.prove(attribute: attribute, resolve: CanonicalFolder.init(resolvedPath:),
      record: { evidence.append($0) })
    return ([proven], evidence)
  }
  let observation = Result<Void, Error> { _ = try strictRead() }
  return try finishFolderCatalogue(observation, observations: row.ordinal < 10 ? [row] : [], stage: row.stage,
    generation: row.generation, focus: {}, shapeAttribute: attribute, attest: strictRead, emit: emit)
}

private func privateRowShapeWitness() throws {
  var events: [[String: Any]] = []
  let observed = FolderAXRowObservation(control: 1, enclosingRow: 1, role: "AXMenuItem",
    title: "/PRIVATE_FOLDER", label: "~/PRIVATE_HOME", mark: nil, generation: 1, ordinal: 0, stage: .openMenu)
  func attribute(_ node: Int, _ key: String) -> Any? {
    switch (node, key) {
    case (1, kAXHelpAttribute): return "PRIVATE_HELP"
    case (1, kAXValueAttribute): return "All files"
    case (1, kAXIdentifierAttribute): return "PRIVATE_ID"
    case (1, kAXSubroleAttribute): return "PRIVATE_SUBROLE"
    case (1, kAXChildrenAttribute): return [2, 3]
    case (2, kAXRoleAttribute): return "AXStaticText"
    case (3, kAXRoleAttribute): return "PRIVATE_ROLE"
    case (2, kAXTitleAttribute): return "/PRIVATE_CHILD"
    case (2, kAXDescriptionAttribute): return "PRIVATE_CHILD_TEXT"
    default: return nil
    }
  }
  let reason = freshProbeFailure { _ = try runObservedRow(observed, attribute: attribute) { events.append($0) } }
  let shape = events.first
  expect(events.count == 2 && shape?["event"] as? String == "folder_menu_row_shape"
    && shape?["titleKind"] as? String == "abs_path" && shape?["descKind"] as? String == "tilde_path"
    && shape?["helpKind"] as? String == "text" && shape?["valueKind"] as? String == "all_files"
    && shape?["markCharKind"] as? String == "nil" && shape?["identifierKind"] as? String == "text"
    && shape?["childRoles"] as? [String] == ["AXStaticText", "<redacted>"]
    && shape?["childStaticTextKinds"] as? [[String]] == [["abs_path", "text", "nil"]], "row shape must expose kinds, not raw values")
  let proven = FolderAXRowObservation(control: 2, enclosingRow: 4, role: "AXCheckBox",
    title: "/PRIVATE_CHECKBOX", label: nil, mark: nil, generation: 1, ordinal: 0, stage: .closedCatalogue)
  let pastCap = FolderAXRowObservation(control: 2, enclosingRow: 4, role: "AXCheckBox",
    title: "/PRIVATE_CHECKBOX", label: nil, mark: nil, generation: 1, ordinal: 10, stage: .closedCatalogue)
  for row in [proven, pastCap] {
    _ = try runObservedRow(row, attribute: { _, key in key == kAXValueAttribute ? 0 : nil }) { events.append($0) }
  }
  expect(events.filter { $0["event"] as? String == "folder_menu_row_shape" }.count == 2
    && events[2]["source"] as? String == "closed_catalogue", "closed rows get the same telemetry, capped at ten")
  let json = String(decoding: try JSONSerialization.data(withJSONObject: events), as: UTF8.self)
  expect(reason == "A folder row has no explicit binary check state." && !(reason + json).contains("PRIVATE_"),
    "show the exact parser failure without leaking raw paths even when row proof succeeds")
}

private func optionalFolderShapeAdapterWitness() throws {
  func openRow(_ mark: String?) -> FolderAXRowObservation<Int> {
    FolderAXRowObservation(control: 1, enclosingRow: 1, role: "AXMenuItem", title: "/synthetic/root",
      label: nil, mark: mark, generation: 1, ordinal: 0, stage: .openMenu)
  }
  var valueReads = 0
  func unavailableValue(_ node: Int, _ key: String) throws -> Any? {
    if key == kAXValueAttribute {
      valueReads += 1
      throw AXReadError(stage: "fixture", operation: "Could not read AXValue", code: .cannotComplete)
    }
    return nil
  }
  var evidence: [[String: Any]] = []
  let rows = try runObservedRow(openRow(""), attribute: unavailableValue) { evidence.append($0) }
  expect(rows.first?.identity == .approved(folder("/synthetic/root")) && rows.first?.checked == false && valueReads == 1,
    "an optional AXValue error must not prevent an otherwise valid open row proof")
  expect(evidence.compactMap { $0["event"] as? String } == ["folder_menu_row_shape", "row_proof"]
    && evidence.first?["unavailableAttributes"] as? [String] == ["AXValue"],
    "optional shape field errors are explicit without invalidating the row")

  evidence = []
  let reason = freshProbeFailure {
    _ = try runObservedRow(openRow(nil), attribute: unavailableValue) { evidence.append($0) }
  }
  expect(reason == "A folder row has no explicit binary check state."
    && evidence.compactMap { $0["event"] as? String } == ["folder_menu_row_shape", "folder_row_parse_failure"]
    && evidence.last?["reason"] as? String == reason, "missing mark retains its exact parser failure and an open shape")

  let closed = FolderAXRowObservation.closed(entry: 11, checkbox: 12, title: "/synthetic/root",
    label: nil, generation: 1, ordinal: 0)
  evidence = []
  _ = try runObservedRow(closed, attribute: { node, key in
    switch (node, key) {
    case (11, kAXChildrenAttribute): return [12, 13]
    case (12, kAXRoleAttribute): return "AXCheckBox"
    case (12, kAXValueAttribute): return 0
    case (13, kAXRoleAttribute): return "AXStaticText"
    case (13, kAXValueAttribute): return "/PRIVATE_SIBLING"
    default: return nil
    }
  }) { evidence.append($0) }
  expect(evidence.first?["childRoles"] as? [String] == ["AXCheckBox", "AXStaticText"]
    && evidence.first?["childStaticTextKinds"] as? [[String]] == [["nil", "nil", "abs_path"]],
    "closed diagnostic shape must read path siblings from the enclosing row, not the checkbox leaf")
  let json = String(decoding: try JSONSerialization.data(withJSONObject: evidence), as: UTF8.self)
  expect(!json.contains("PRIVATE_SIBLING"), "enclosing row diagnostics must not leak sibling paths")
}

private func readOnlyFocusSafetyWitness() {
  var focused = true
  var closed = false, readBack = false
  let reason = freshProbeFailure {
    try inspectUnprovenFolders(FreshComposerTimeout(description: "Ambiguous"), focus: {
      guard focused else { throw Failure("Foreground changed") }
    }, open: { 1 }, readOpen: { _ in focused = false }, close: { _ in closed = true },
      readClosed: { _ in readBack = true })
  }
  expect(reason.contains("Foreground changed") && !closed && !readBack,
    "read-only diagnostics must stop immediately on a foreground change")
}

private func focusLossInsideReadIsTerminalWitness() {
  var samples = 0, cancels = 0, closedReads = 0
  func sampleFocus() throws {
    samples += 1
    if samples == 3 { throw FocusSessionFailure() }
  }
  do {
    try inspectUnprovenFolders(FreshComposerTimeout(description: "Ambiguous"), focus: sampleFocus,
      open: { 1 }, readOpen: { _ in
        let observation = Result { try sampleFocus() }
        _ = try finishFolderCatalogue(observation, observations: [], stage: .openMenu, generation: 1,
          focus: sampleFocus, shapeAttribute: { _, _ in nil }, attest: { ([FolderRow<Int>](), []) }, emit: { _ in })
      }, close: { _ in cancels += 1 },
      readClosed: { _ in closedReads += 1 })
  } catch is FocusSessionFailure {
    expect(samples == 3 && cancels == 0 && closedReads == 0,
      "first focus loss inside the read must be terminal even if the next sample would recover")
  } catch { expect(false, "focus loss inside read must remain a terminal typed error") }
}

private func existingChatFinalActionWitness() throws {
  let reply = ComposerInput(element: 0, isTextArea: true, editable: true, value: "", label: "Ask a follow-up")
  let search = ComposerInput(element: 1, isTextArea: false, editable: true, value: "", label: "Search")
  let model = Model(reuseAt: 1, startInventory: existingInventory([reply, search]), finalSearchDraft: "PRIVATE_LATE_DRAFT")
  let reason = freshProbeFailure { try probeFolders(model, target: folder("/approved/parent/child")) { _ in } }
  let counts = model.freshEvents.compactMap { $0["editableNonEmptyInputCount"] as? Int }
  expect(model.newChatPresses == 0 && counts == [0, 1] && reason.contains("draft-safe entry"),
    "a field populated during the final window check must block New Chat despite a safe startup inventory")
  let json = String(decoding: try JSONSerialization.data(withJSONObject: model.freshEvents), as: UTF8.self)
  expect(!json.contains("PRIVATE_LATE_DRAFT"), "the final action report must not expose the new draft")

  let later = Model(reuseAt: 1, startInventory: existingInventory([reply, search]),
    finalSearchDraft: "PRIVATE_AFTER_SCAN", driftAfterInventory: true)
  let laterReason = freshProbeFailure { try probeFolders(later, target: folder("/approved/parent/child")) { _ in } }
  expect(later.newChatPresses == 0 && laterReason == "An input became non-empty or unreadable just before New Chat."
    && later.freshEvents.last?["status"] as? String == "prepress_rejected",
    "the final AX input sweep must catch text entered after the structural scan")
}

private func existingChatTrailingActionGateWitness() throws {
  let reply = ComposerInput(element: 0, isTextArea: true, editable: false, value: "", label: "Ask a follow-up")
  let search = ComposerInput(element: 1, isTextArea: false, editable: true, value: "", label: "Search")
  let target = folder("/approved/parent/child")
  let failures: [(Model.PressDrift, String)] = [
    (.secondWindow, "Existing Gemini chat window changed before New Chat."),
    (.secondWindowDuringLookup, "Existing Gemini chat window changed before New Chat."),
    (.sendRebind, "Send is forbidden in the folder diagnostic."),
    (.differentButtonLabel, "The bound New Chat control changed before the press."),
    (.unreadableDraft, "An input became non-empty or unreadable just before New Chat."),
  ]
  for (drift, expected) in failures {
    let model = Model(reuseAt: 1, startInventory: existingInventory([reply, search]), pressDrift: drift)
    let reason = freshProbeFailure { try probeFolders(model, target: target) { _ in } }
    expect(reason == expected && model.pressTargets.isEmpty && model.generations.isEmpty,
      "prepress drift \(drift) must not reach the AX action boundary")
    let stoppedBeforeLookup = drift == .secondWindow || drift == .unreadableDraft
    expect(model.prepressValueReads == (stoppedBeforeLookup ? [0, 1] : [0, 1, 0, 1]),
      "both sweeps protect the reply even when noneditable, unless an earlier guard already stopped the press")
  }

  let label = ComposerInput(element: 1, isTextArea: false, editable: false, value: "READ_ONLY_TEXT", label: "Search")
  let stable = Model(reuseAt: 1, startInventory: existingInventory([reply, label]),
    finalSearchDraft: "READ_ONLY_TEXT", driftAfterInventory: true)
  try probeFolders(stable, target: target) { _ in }
  expect(stable.pressTargets == ["fixture_new_chat"] && stable.prepressValueReads == [0, 0]
    && stable.staged == 1 && stable.closed == [1, 2, 3, 4],
    "stable read-only text must not block the full probe or be queried in the protected-value sweep")
}

private func draftRestoredDuringNewChatLookupWitness() {
  let reply = ComposerInput(element: 0, isTextArea: true, editable: true, value: "", label: "Ask a follow-up")
  let search = ComposerInput(element: 1, isTextArea: false, editable: true, value: "", label: "Search")
  let model = Model(reuseAt: 1, startInventory: existingInventory([reply, search]), pressDrift: .draftDuringLookup)
  do {
    try probeFolders(model, target: folder("/approved/parent/child")) { _ in }
    expect(false, "a draft restored during the trailing lookup reached AXPress: \(model.newChatPresses) presses")
  } catch {
    expect(String(describing: error) == "An input became non-empty or unreadable just before New Chat."
      && model.prepressValueReads == [0, 1, 0, 1] && model.pressTargets.isEmpty && model.generations.isEmpty,
      "a draft restored during the trailing lookup must be rechecked after the walk and refused before any press")
  }
}

private func closedShapeDriftBeforeStageWitness() {
  let model = Model(.uncheckDuringClosedShape)
  var phases: [String] = []
  let reason = freshProbeFailure { try probeFolders(model, target: folder("/approved/parent/child")) { phases.append($0) } }
  expect(reason == "Checked set does not equal the selected root." && model.staged == 0
    && model.checkedAtWrite == nil && model.selected == [1] && model.closed == [1, 2]
    && !phases.contains("reopened_checked_set_verified"),
    "a folder unchecked during optional closed-row reads must refuse staging with zero writes")
  let evidence = model.freshEvents
  expect(evidence.map { $0["event"] as? String } == ["folder_menu_row_shape", "row_proof"]
    && evidence.last?["checked"] as? Bool == false, "only fresh checked evidence may be published after row shape")
}

func runFolderProbeTests() throws {
  try foregroundResearchWitnesses()
  foregroundResearchFenceWitness()
  try isolatedForegroundRoutingWitness()
  print("Round 1 foreground research witnesses passed.")
  draftRestoredDuringNewChatLookupWitness()
  try existingChatTrailingActionGateWitness()
  closedShapeDriftBeforeStageWitness()
  print("Action and staging boundary witnesses passed: late window/button drift, protected inputs, and fresh folder attestation.")
  try existingChatFinalActionWitness()
  focusLossInsideReadIsTerminalWitness()
  try optionalFolderShapeAdapterWitness()
  print("Combined probe QA regressions passed: final draft scan, terminal focus loss, and independent row shape.")
  try existingChatTransitionWitness()
  try existingChatDraftGuardWitness()
  readOnlyUnprovenFoldersWitness()
  try privateRowShapeWitness()
  readOnlyFocusSafetyWitness()
  print("Combined probe witnesses passed: safe entry, transition, read-only ambiguity, row privacy, focus safety.")
  try freshChatFoldersChipCacheWitness()
  freshChatLateReadWitnesses()
  print("Fresh-chat safety regressions passed: chip cache reset and post-read deadlines.")
  try reusedDraftClearedWitness()
  try reusedDraftNotClearedWitness()
  try replacedNonemptyDraftWitness()
  try alreadyEmptyReuseWitness()
  try replacedEmptyDraftWitness()
  freshChatSafetyWitness()
  print("Fresh-chat ruling witnesses passed: six offline suites.")
  try runFreshComposerProbeTests()
  try runFreshComposerDeadlineTests()
  print("Fresh composer witnesses passed: all six outcomes, strict freshness and private diagnostics.")
  try runAXReadTests()
  try runQAReplays()
  let exact = try FolderMatcher([row(1, "/a"), row(2, "/a/b"), row(3, "/a/b/c")])
  let matching = try ["/a", "/a/b", "/a/b/c", "/a/b/c/d"].map { try exact.match(folder($0)).id }
  expect(matching == [1, 2, 3, 3], "exact match and deepest component ancestor")
  expect(CanonicalFolder(resolvedPath: "a") == nil, "reject basename-only input")
  rejects("reject component prefix", as: .nonDescendant) { _ = try exact.match(folder("/ab/b")) }
  let twins = try FolderMatcher([row(1, "/a"), row(2, "/a/b"), row(3, "/x/b")])
  rejects("deepest matching root collision cannot fall back", as: .collision) {
    _ = try twins.match(folder("/a/b/c"))
  }
  rejects("reject canonical duplicate rows") { _ = try FolderMatcher([row(1, "/a"), row(2, "/a")]) }
  rejects("reject duplicate AX row ID") { _ = try FolderMatcher([row(1, "/a"), row(1, "/b")]) }
  let extra = try FolderMatcher([row(1, "/a", checked: true), row(2, "/b", checked: true)])
  rejects("reject checked extra root", as: .extraChecked) { _ = try extra.match(folder("/a")) }
  rejects("reject checked all-files") {
    _ = try FolderMatcher([FolderRow(id: 1, identity: .allFiles, checked: true)])
  }
  rejects("reject filesystem root as all-files") { _ = try FolderMatcher([row(1, "/")]) }
  let normalized = try FolderMatcher([row(1, "/café")])
  rejects("different byte spelling is not an alias unless resolved by the filesystem", as: .nonDescendant) {
    _ = try normalized.match(folder("/cafe\u{301}"))
  }

  let fm = FileManager.default
  let scratch = fm.temporaryDirectory.appendingPathComponent("folder-probe-" + UUID().uuidString)
  try fm.createDirectory(at: scratch.appendingPathComponent("real/child"), withIntermediateDirectories: true)
  defer { try! fm.removeItem(at: scratch) }
  try fm.createSymbolicLink(atPath: scratch.path + "/alias", withDestinationPath: "real/child")
  let resolved = resolveFolder("~/alias/..", home: scratch.path)
  expect(resolved != nil && resolved == resolveFolder(scratch.path + "/real", home: scratch.path),
    "tilde expands and symlinks resolve before '..'")

  let window = try resolveChat(focused: { 1 }, main: { throw Failure("must not look at main") },
    windows: { throw Failure("must not enumerate") }, composers: { [$0 + 10] })
  expect(window == ChatHandle(window: 1, composer: 11), "focus wins only when composer-bearing")
  let main = try resolveChat(focused: { 1 }, main: { 2 }, windows: { [1, 2, 3] },
    composers: { $0 == 1 ? [] : [$0 + 10] })
  expect(main == ChatHandle(window: 2, composer: 12), "main wins when focused window lacks composer")
  let only = try resolveChat(focused: { nil }, main: { 1 }, windows: { [1, 2, 3, 3] },
    composers: { $0 == 3 ? [13] : [] })
  expect(only == ChatHandle(window: 3, composer: 13), "fallback finds unique composer among multiple windows")
  rejects("fallback must reject multiple composer windows") {
    _ = try resolveChat(focused: { nil }, main: { nil }, windows: { [1, 2] }, composers: { [$0 + 10] })
  }
  rejects("ambiguous focused composer must not fall back") {
    _ = try resolveChat(focused: { 1 }, main: { 2 }, windows: { [] },
      composers: { $0 == 1 ? [11, 12] : [13] })
  }
  rejects("failed AX traversal must not be interpreted as no composer") {
    _ = try resolveChat(focused: { 1 }, main: { 2 }, windows: { [] }, composers: {
      if $0 == 1 { throw Failure("AX timeout") }
      return [12]
    })
  }

  var sleeps: [TimeInterval] = [], alerts: [String] = []
  let passes: [String?] = ["rpc", "rpc", "scope", "rpc", "rpc", "rpc", nil, "rpc"]
  var index = 0
  enum Stop: Error { case done }
  do {
    try poll(once: false, interval: 9, pass: {
      if let message = passes[index] { throw Failure(message) }
    }, alert: { alerts.append($0) }, sleep: {
      sleeps.append($0)
      index += 1
      if index == passes.count { throw Stop.done }
    })
    expect(false, "continuous poll exited without the test stop")
  } catch Stop.done {}
  expect(sleeps == [5, 10, 20, 40, 60, 60, 9, 5], "real poll loop cap, cadence, recovery")
  expect(alerts == ["rpc", "scope", "rpc"], "deduplicate each failure, reset on success")
  rejects("one-shot failure propagates with no wait or alert") {
    try poll(once: true, interval: 9, pass: { throw Failure("failure") },
      alert: { _ in expect(false, "one-shot alert") }, sleep: { _ in expect(false, "one-shot wait") })
  }

  let target = folder("/approved/parent/child")
  var events: [String] = []
  let good = Model()
  try probeFolders(good, target: target) { events.append($0) }
  expect(good.selected == [1] && good.staged == 1 && good.chat == 2, "one positive selection + one stage + a fresh second task")
  expect(good.generations == [1, 2, 3, 4] && good.closed == good.generations, "independent menus and cleanup")
  expect(events == ["collision_rejected", "non_descendant_rejected", "reopened_checked_set_verified",
    "post_staging_checked_set_and_draft_verified", "second_fresh_task_initial_state_verified"],
    "positive proof reaches all stages")

  let negatives: [(Model.Fault, Int, Int, Int)] = [
    (.initialChecked, 0, 0, 1), (.unapplied, 1, 0, 2), (.extraOnReopen, 1, 0, 2),
    (.loseAfterStage, 1, 1, 3), (.clearDraft, 1, 1, 3), (.focusStolen, 1, 1, 3),
    (.swappedComposer, 1, 1, 3), (.clearOnDismiss, 1, 1, 3), (.inherit, 1, 1, 4), (.ambiguousRow, 0, 0, 1),
    (.noCollision, 0, 0, 1), (.readError, 0, 0, 1), (.closeError, 1, 0, 1),
  ]
  for (fault, selections, writes, reads) in negatives {
    let failed = Model(fault)
    rejects("probe falsely accepted \(fault)") { try probeFolders(failed, target: target) { _ in } }
    expect(failed.selected.count == selections && failed.staged == writes && failed.closed.count == reads,
      "failure boundary and cleanup for \(fault)")
  }
  print("Folder-probe witnesses executed: \(negatives.count) negative flows and one full positive flow; matcher, window and poll checks passed.")
}

private final class ResearchFixture {
  enum Fault {
    case none, wrongMenu, lateUnbound, lateWorker, unreadableMark, unreadablePath, collision, alreadyChecked
    case draft, secondWindow, staleClosed, staleReopen, changedRows, lateRead, cancelFailure, lateReappearance, takeover
    case refusalWhileQueued, lateBound, neverAppears, siblingCheckedDuringDiscovery, unreadableValue, conflictingValue
    case nestedCheckedDuringWindowWalk, siblingRenamedDuringWindowWalk
    case fieldDuringBaseline, chipDetachedDuringBaseline, fieldDuringRowWalk, chipDetachedDuringRowWalk
    case selectionBudget
    case fieldDuringWindowWalk, chipDetachedDuringWindowWalk, menuChangedDuringWindowWalk
  }

  let fault: Fault
  let root = folder("/fixture/scope/root")
  var time = 0.0
  var menu: Int?
  var checked = false
  var actions: [String] = []
  var reads: [Round1Stage] = []
  var events: [[String: Any]] = []
  var fenceCount = 0
  var queued = [() -> Void]()
  var isDelayed = false
  var ready = DispatchSemaphore(value: 0)
  var observed = DispatchSemaphore(value: 0)
  var firstReturned = DispatchSemaphore(value: 0)
  var observerSawBlockedPress = false
  var refusedQueuedWorker = false
  var reportedBeforeDrain = false
  var siblingChecked = false
  var newField = false
  var chipAttached = true
  var menuChildAdded = false
  var nestedChecked = false
  var siblingRenamed = false
  var mutationPhase: String?
  var selectionSteps: [String] = []
  var selectionDeadlines: [TimeInterval] = []
  var emittedBeforeSelection = false
  private let queue = DispatchQueue(label: "round1-fixture")

  init(_ fault: Fault = .none) { self.fault = fault }

  func run() -> [String: Any] {
    var failure: Round1Failure?
    do {
      try runRound1(Round1Access(visible: visible, inventory: inventory, prepare: prepare, perform: perform),
        target: folder("/fixture/scope/root/subdirectory"), now: { self.time }, tick: tick, enqueue: enqueue,
        emit: record)
    } catch { failure = error as? Round1Failure ?? .inventory }
    return foregroundResearchResult(failure)
  }

  private func record(_ event: [String: Any]) {
    if fault == .refusalWhileQueued && event["event"] as? String == "research_failure" && !queued.isEmpty {
      reportedBeforeDrain = true
      // Model a reporting callback yielding to the first queued worker.
      let job = queued.removeFirst()
      queue.sync(execute: job)
    }
    if event["event"] as? String == "research_row", event["stage"] as? String == Round1Stage.firstOpen.rawValue,
      !actions.contains("select") && !actions.contains("cancel") { emittedBeforeSelection = true }
    events.append(event)
  }

  private func enqueue(_ job: @escaping () -> Void) {
    fenceCount += 1
    if fault == .none && fenceCount == 1 {
      queue.async(execute: DispatchWorkItem {
        job()
        self.firstReturned.signal()
      })
      expect(ready.wait(timeout: .now() + 2) == .success, "open worker never entered test barrier")
    } else if (fault == .lateWorker || fault == .refusalWhileQueued) && (fenceCount == 1 || !queued.isEmpty) {
      queued.append(job)
    } else {
      queue.sync(execute: job)
    }
  }

  private func tick() {
    time += 0.05
    if (time >= 4.15 || fault == .refusalWhileQueued) && !queued.isEmpty {
      let job = queued.removeFirst()
      queue.sync(execute: job)
    }
    if fault == .lateUnbound && time >= 4.15 && actions == ["open"] { menu = 999 }
    if fault == .lateBound && time >= 5.20 && actions == ["open"] { menu = 1 }
    if fault == .lateReappearance && isDelayed && time >= 0.25 { menu = 1 }
  }

  private func visible(_ deadline: TimeInterval) throws -> Int? {
    if fault == .refusalWhileQueued && !refusedQueuedWorker && fenceCount == 1 && queued.count == 1 {
      refusedQueuedWorker = true
      throw Round1Failure.ownership
    }
    if fault == .takeover && !actions.isEmpty { throw FocusSessionFailure() }
    if fault == .none && actions == ["open"], menu == 1, !observerSawBlockedPress {
      observerSawBlockedPress = true
      observed.signal()
      expect(firstReturned.wait(timeout: .now() + 2) == .success, "blocked press never drained")
    }
    if menu == 999 || !chipAttached { throw Round1Failure.ownership }
    return menu
  }

  private func inventory(_ menu: Int?, _ stage: Round1Stage, _ generation: Int, _ deadline: TimeInterval,
    _ log: Round1RowLog
  ) throws -> [FolderRow<Int>] {
    reads.append(stage)
    if stage == .firstOpen || stage == .beforeSelection {
      selectionSteps.append(stage.rawValue)
      selectionDeadlines.append(deadline)
    }
    if fault == .lateRead && stage == .firstOpen { time = deadline; return [row(3, root.path)] }
    if fault == .selectionBudget && stage == .firstOpen { time += 2 }
    if fault == .selectionBudget && stage == .beforeSelection { time += 2 }
    if (fault == .fieldDuringBaseline && stage == .firstOpen) || (fault == .fieldDuringRowWalk && stage == .beforeSelection) {
      newField = true
      mutationPhase = stage.rawValue
    }
    if (fault == .chipDetachedDuringBaseline && stage == .firstOpen)
      || (fault == .chipDetachedDuringRowWalk && stage == .beforeSelection) {
      chipAttached = false
      mutationPhase = stage.rawValue
    }
    if fault == .unreadableMark || fault == .unreadablePath {
      typealias Field = ForegroundFoldersResearch.Field
      let evidence = ForegroundFoldersResearch.Evidence(role: "AXMenuItem", subrole: "PRIVATE_SUBROLE",
        fields: ["title": Field(value: "/PRIVATE_PATH", readable: fault != .unreadablePath),
          "identifier": Field(value: "PRIVATE_IDENTIFIER", readable: true),
          "mark": Field(value: fault == .unreadableMark ? nil : "", readable: fault != .unreadableMark)],
        children: [("PRIVATE_ROLE", [Field(value: "PRIVATE_DRAFT", readable: true)])],
        checked: fault == .unreadableMark ? nil : false, classification: "folder")
      log.append(evidence.event(stage: stage, generation: generation, ordinal: 0))
      log.append(evidence.event(stage: stage, generation: generation, ordinal: 1))
      expect(evidence.proof(id: 1, resolve: CanonicalFolder.init(resolvedPath:)) == nil,
        "an unreadable required mark or path must not produce a proof")
      throw Failure("PRIVATE_FREE_TEXT")
    }
    let rows = try catalogue(menu, stage: stage)
    log.append(["event": "research_row", "stage": stage.rawValue])
    return rows
  }

  private func catalogue(_ menu: Int?, stage: Round1Stage) throws -> [FolderRow<Int>] {
    let marked = fault == .alreadyChecked || (checked && !(stage == .closed && fault == .staleClosed)
      && !(stage == .secondOpen && fault == .staleReopen))
    let path = fault == .changedRows && stage == .closed ? "/fixture/different" : root.path
    let main = (menu ?? 8) * 10 + 3
    var rows = [row(main, path, checked: marked)]
    if let menu {
      let sibling = fault == .collision || fault == .siblingCheckedDuringDiscovery || fault == .siblingRenamedDuringWindowWalk
      let nodes = try walkAXTree(menu, tolerateInvalidDescendants: false, check: {}, children: { node in
        if node == menu { return [main, 98] + (sibling ? [9] : []) + (menuChildAdded ? [97] : []) }
        return node == 98 && nestedChecked ? [99] : []
      }, matching: { $0 != menu && $0 != 98 })
      for node in nodes where node != main {
        let path = node == 9 ? (fault == .collision || siblingRenamed ? "/else/root" : "/else/sibling") : "/else/added"
        rows.append(row(node, path, checked: node == 99 || (node == 9 && siblingChecked)))
      }
    }
    if fault == .unreadableValue || fault == .conflictingValue {
      typealias Field = ForegroundFoldersResearch.Field
      let value = fault == .unreadableValue
        ? Field(value: nil, readable: false) : Field(value: "/fixture/conflicting", readable: true)
      let evidence = ForegroundFoldersResearch.Evidence(role: "AXMenuItem", subrole: nil,
        fields: ["title": Field(value: root.path, readable: true), "value": value], children: [],
        checked: marked, classification: "folder")
      guard let proved = evidence.proof(id: rows[0].id, resolve: CanonicalFolder.init(resolvedPath:)) else {
        throw Round1Failure.inventory
      }
      rows[0] = proved
    }
    return rows
  }

  private func prepare(_ action: Round1Action<Int>, _ deadline: TimeInterval, _ log: Round1RowLog) throws -> Int {
    let chat = ChatHandle(window: 10, composer: 1)
    func windowChildren(_ node: Int) -> [Int] {
      switch node {
      case 10: [1, 11, 12]
      case 11: [2, 3] + (newField ? [4] : [])
      case 12: chipAttached ? [42] : []
      default: []
      }
    }
    func discover(selection: Bool) throws -> Round1WindowInventory<Int> {
      if selection {
        selectionSteps.append("window_inventory")
        selectionDeadlines.append(deadline)
      }
      guard chipAttached else { throw Round1Failure.entry }
      let input = ComposerInput(element: 1, isTextArea: true, editable: true, value: "", label: "Assign a task")
      let search = ComposerInput(element: 2, isTextArea: false, editable: true, value: "", label: "Search")
      let label = ComposerInput(element: 3, isTextArea: false, editable: false, value: "not a draft", label: nil)
      var inputs = [input, search, label]
      if newField {
        inputs.append(ComposerInput(element: 4, isTextArea: false, editable: true,
          value: "PRIVATE_NEW_DRAFT", label: "Search"))
      }
      var children: [(Int, [Int])] = []
      _ = try walkAXTree(10, tolerateInvalidDescendants: false, check: {}, children: { node in
        let live = windowChildren(node)
        children.append((node, live))
        return live
      }, matching: { _ in false })
      if selection {
        switch fault {
        case .siblingCheckedDuringDiscovery: siblingChecked = true
        case .fieldDuringWindowWalk: newField = true
        case .chipDetachedDuringWindowWalk: chipAttached = false
        case .menuChangedDuringWindowWalk: menuChildAdded = true
        case .nestedCheckedDuringWindowWalk: nestedChecked = true
        case .siblingRenamedDuringWindowWalk: siblingRenamed = true
        default: break
        }
        if mutationPhase == nil && (siblingChecked || newField || !chipAttached || menuChildAdded || nestedChecked || siblingRenamed) {
          mutationPhase = "window_inventory"
        }
      }
      let drafts = existingInventory(inputs)
      try requireRound1DraftInventory(chat, drafts)
      return Round1WindowInventory(drafts: drafts, children: children)
    }
    func draftBoundary(_ inventory: ComposerInventory<Int>, selection: Bool) throws {
      var windows = [10]
      try verifyRound1DraftBoundary(chat, inventory: inventory, inputValue: { node in
        if selection && node == 2 {
          if self.fault == .draft { return "PRIVATE_DRAFT_DRIFT" }
          if self.fault == .secondWindow { windows.append(99) }
        }
        return node == 3 ? "not a draft" : ""
      }, editable: { $0 != 3 }, windows: { windows })
    }
    switch action {
    case .open: try draftBoundary(discover(selection: false).drafts, selection: false); return 42
    case .select(let menu, let row, let baseline):
      guard self.menu == menu else { throw Round1Failure.ownership }
      return try prepareRound1Selection(row, baseline: baseline, target: folder(root.path + "/subdirectory"),
        discover: { try discover(selection: true) },
        attestMenu: { try inventory(menu, .beforeSelection, 1, deadline, log) },
        terminalGuard: { inventory, current in
          selectionSteps.append("terminal_guard")
          selectionDeadlines.append(deadline)
          try inventory.verifyMembership(readChildren: windowChildren)
          try draftBoundary(inventory.drafts, selection: true)
          guard self.menu == menu, current.id == 13, current.identity == .approved(root), !checked
          else { throw Round1Failure.readback }
        })
    case .cancel(let menu):
      guard self.menu == menu, chipAttached else { throw Round1Failure.ownership }
      return menu
    }
  }

  private func perform(_ action: Round1Action<Int>, _ target: Int) -> AXError {
    switch action {
    case .open:
      expect(target == 42, "opened a control other than the pinned Folders chip")
      actions.append("open")
      if fault == .lateUnbound || fault == .lateBound || fault == .neverAppears { return .cannotComplete }
      menu = fault == .wrongMenu ? 999 : checked ? 2 : 1
      if fault == .none && actions == ["open"] {
        ready.signal()
        expect(observed.wait(timeout: .now() + 2) == .success, "no independent observation during the blocked press")
      }
      return .cannotComplete
    case .select(_, let row, _):
      expect(target == row.id && target == 13, "pressed an unapproved row")
      selectionSteps.append("row_press")
      actions.append("select")
      checked = true
      if fault != .cancelFailure && fault != .lateReappearance { menu = nil }
      return .cannotComplete
    case .cancel:
      actions.append("cancel")
      if fault == .cancelFailure { return .failure }
      menu = nil
      if fault == .lateReappearance { isDelayed = true }
      return .success
    }
  }
}

// Use the production reader and ticket protocol; only the AX transport and action endpoint are fake.
private final class ResearchReaderFixture {
  enum Scenario { case shown, focusOnly, addedChildDuringAttestation, hiddenDuringBaseline }
  private enum Node: Int32 {
    case app = 21001, window, composer, chip, firstMenu, secondMenu, target, group, extra, table, closedRow, checkbox
    // These opaque handles are created locally; the fake transport never calls the AX server.
    var ax: AXUIElement { AXUIElementCreateApplication(rawValue) }
  }

  let scenario: Scenario
  private let root: CanonicalFolder
  private let extraRoot: CanonicalFolder
  private var time = 0.0
  private var menu: Node?
  private var opens = 0
  private var checked = false
  private var attestationGroupReads = 0
  private(set) var nestedChecked = false
  private(set) var hidden = false
  private(set) var actions: [String] = []
  private(set) var events: [[String: Any]] = []
  var menuClosed: Bool { menu == nil }

  init(_ scenario: Scenario, root: CanonicalFolder, extraRoot: CanonicalFolder) {
    self.scenario = scenario
    self.root = root
    self.extraRoot = extraRoot
  }

  func run() -> String? {
    let adapter = ForegroundFoldersResearch(ax: Node.app.ax, chat: ChatHandle(window: Node.window.ax,
      composer: Node.composer.ax), chip: Node.chip.ax, target: root, emit: { _ in },
      appIsAlive: { true }, samePID: { self.node($0) != nil }, checkFocus: {}, makeRead: makeRead)
    do {
      try runRound1(adapter.access(perform: perform), target: root, now: { self.time },
        tick: { self.time += 0.05 }, enqueue: { $0() }, emit: { self.events.append($0) })
      return nil
    } catch { return String(describing: error) }
  }

  private func node(_ ax: AXUIElement) -> Node? {
    var id: pid_t = 0
    guard AXUIElementGetPid(ax, &id) == .success else { return nil }
    return Node(rawValue: id)
  }

  private func makeRead(_ stage: String, _ deadline: TimeInterval, _ budget: TimeInterval) -> AXRead {
    AXRead(stage: stage, deadline: deadline, now: { self.time }, budget: budget, transport: .init(
      attribute: { handle, key, result in
        guard let node = self.node(handle) else { return .invalidUIElement }
        guard let value = self.attribute(node, key as String, stage) else { return .noValue }
        result.pointee = value as CFTypeRef
        return .success
      }, actionNames: { _, result in result.pointee = [] as CFArray; return .success },
      isSettable: { handle, _, result in result.pointee = DarwinBoolean(self.node(handle) == .composer); return .success }))
  }

  private func attribute(_ node: Node, _ key: String, _ stage: String) -> Any? {
    switch key {
    case kAXWindowsAttribute: return [Node.window.ax]
    case kAXShownMenuUIElementAttribute: return hidden || scenario == .focusOnly ? nil : menu?.ax
    case kAXFocusedUIElementAttribute: return !hidden && menu != nil ? Node.target.ax : Node.composer.ax
    case kAXChildrenAttribute: return children(node, stage).map(\.ax)
    case kAXParentAttribute:
      switch node {
      case .firstMenu, .secondMenu, .table: return Node.chip.ax
      case .target, .group: return menu?.ax
      case .extra: return Node.group.ax
      case .composer, .chip: return Node.window.ax
      default: return nil
      }
    case kAXRoleAttribute:
      switch node {
      case .app: return kAXApplicationRole
      case .window: return kAXWindowRole
      case .composer: return kAXTextAreaRole
      case .chip: return kAXButtonRole
      case .firstMenu, .secondMenu: return kAXMenuRole
      case .target, .extra: return kAXMenuItemRole
      case .group: return kAXGroupRole
      case .table: return kAXTableRole
      case .closedRow: return kAXRowRole
      case .checkbox: return kAXCheckBoxRole
      }
    case kAXDescriptionAttribute:
      if node == .chip { return "Folders" }
      if node == .composer { return "Assign a task" }
      return nil
    case kAXTitleAttribute:
      if node == .target || node == .checkbox { return root.path }
      if node == .extra { return extraRoot.path }
      return nil
    case kAXMenuItemMarkCharAttribute:
      if node == .target { return checked ? "✓" : "" }
      if node == .extra { return "✓" }
      return nil
    case kAXValueAttribute:
      if node == .composer { return "" }
      if node == .checkbox { return checked ? 1 : 0 }
      return nil
    case kAXRowsAttribute: return node == .table ? [Node.closedRow.ax] : nil
    case kAXRowCountAttribute: return node == .table ? 1 : nil
    default: return nil
    }
  }

  private func children(_ node: Node, _ stage: String) -> [Node] {
    switch node {
    case .window: return [.composer, .chip]
    case .chip: return [menu ?? .table]
    case .firstMenu, .secondMenu: return [.target, .group]
    case .table: return [.closedRow]
    case .closedRow: return [.checkbox]
    case .group:
      if scenario == .hiddenDuringBaseline && stage == "research_inventory" && opens == 1 { hidden = true }
      if scenario == .addedChildDuringAttestation && stage == "research_selection" {
        attestationGroupReads += 1
        if attestationGroupReads == 2 { nestedChecked = true }
      }
      return nestedChecked ? [.extra] : []
    default: return []
    }
  }

  private func perform(_ action: Round1Action<AXUIElement>, _ target: AXUIElement) -> AXError {
    switch action {
    case .open:
      expect(node(target) == .chip, "open must use the pinned Folders chip")
      actions.append("open")
      opens += 1
      menu = opens == 1 ? .firstMenu : .secondMenu
    case .select:
      expect(node(target) == .target, "selection must use the matched row")
      actions.append("select")
      if hidden { return .invalidUIElement }
      checked = true
      menu = nil
    case .cancel:
      expect(node(target) == menu, "cancel must use the observed menu")
      actions.append("cancel")
      menu = nil
    }
    return .success
  }
}

private func productionResearchReaderWitnesses() throws {
  let scratch = FileManager.default.temporaryDirectory.appendingPathComponent("round1-reader-" + UUID().uuidString)
  let extra = scratch.appendingPathComponent("extra")
  let approved = scratch.appendingPathComponent("approved")
  try FileManager.default.createDirectory(at: extra, withIntermediateDirectories: true)
  defer { try! FileManager.default.removeItem(at: scratch) }
  try FileManager.default.createDirectory(at: approved, withIntermediateDirectories: false)
  let root = resolveFolder(approved.path, home: scratch.path)!
  let extraRoot = resolveFolder(extra.path, home: scratch.path)!
  for scenario: ResearchReaderFixture.Scenario in [.shown, .focusOnly] {
    let fixture = ResearchReaderFixture(scenario, root: root, extraRoot: extraRoot)
    let failure = fixture.run()
    let checkedStages = fixture.events.filter { $0["checked"] as? String == "checked" }
      .compactMap { $0["stage"] as? String }
    expect(failure == nil && fixture.actions == ["open", "select", "open", "cancel"]
      && checkedStages == ["closed", "open_2"] && fixture.menuClosed,
      "shown and focus-only production readers must independently prove both readbacks: \(scenario), \(failure ?? "pass")")
  }

  let child = ResearchReaderFixture(.addedChildDuringAttestation, root: root, extraRoot: extraRoot)
  let childFailure = child.run()
  let hidden = ResearchReaderFixture(.hiddenDuringBaseline, root: root, extraRoot: extraRoot)
  let hiddenFailure = hidden.run()
  expect(child.nestedChecked && childFailure == "INVENTORY_UNPROVEN" && child.actions == ["open", "cancel"]
    && child.events.last?["phase"] as? String == "selection"
    && hidden.hidden && hiddenFailure == "CLEANUP_UNCONFIRMED" && hidden.actions == ["open"]
    && hidden.events.last?["phase"] as? String == "baseline",
    "production reader drift must not press a row: second child read=\(child.actions), hidden menu=\(hidden.actions)")
}

private func foregroundResearchEntryWitnesses() {
  let cases: [(String?, Bool)] = [
    ("1.153.4", true), ("1.153.4.1690", true), ("1.153.4.0", true),
    (nil, false), ("", false), ("1.153.40", false), ("1.153.5", false), ("1.154.0", false),
    ("1.153.4.", false), ("1.153.4.beta", false), ("1.153.4.1690.1", false),
    ("1.153.4.+1690", false), ("1.153.4.１６９０", false), ("1.153.4.1690\n", false),
  ]
  for (version, expected) in cases {
    expect(isSupportedRound1GeminiVersion(version) == expected, "foreground version allowlist: \(String(reflecting: version))")
  }

  let unsupported = "1.153.4.PRIVATE_INSTALLED_BUILD"
  let routes = [(unsupported, [] as [String], "entry_version"), ("1.153.4.1690", ["trust"], "entry_trust")]
  for (version, expectedCalls, phase) in routes {
    var axCalls: [String] = []
    var events: [[String: Any]] = []
    let entry = Result {
      try ForegroundFoldersResearch(target: folder("/PRIVATE_TARGET"), emit: { events.append($0) },
        applications: { [.init(pid: 21001, version: { version }, isAlive: { true })] },
        isAXTrusted: { axCalls.append("trust"); return false },
        setAXTimeout: { axCalls.append("timeout"); return .failure })
    }
    switch entry {
    case .success: expect(false, "entry refusal must not yield an adapter capable of pressing a row")
    case .failure(let error):
      expect((error as? Round1Failure) == .entry && foregroundResearchResult(.entry)["cleanup"] as? String == "no_pending_action",
        "refusal before any action must retain ENTRY_UNPROVEN and clean disposition")
    }
    expect(axCalls == expectedCalls && events.count == 1 && events.first as? [String: String] == [
      "event": "research_failure", "phase": phase, "reason": "ENTRY_UNPROVEN",
    ], "entry must stop at \(phase), reporting only the allowlisted event without leaking version or target")
  }
}

private func foregroundResearchWitnesses() throws {
  foregroundResearchEntryWitnesses()
  let good = ResearchFixture()
  let pass = good.run()
  expect(pass["status"] as? String == "ROUND1_MENU_VERIFIED" && pass["sendPresses"] as? Int == 0
    && good.observerSawBlockedPress && good.actions == ["open", "select", "open", "cancel"] && good.menu == nil
    && good.reads == [.firstOpen, .beforeSelection, .closed, .secondOpen]
    && good.selectionSteps == ["open_1", "window_inventory", "before_selection", "terminal_guard", "row_press"]
    && Set(good.selectionDeadlines).count == 1 && !good.emittedBeforeSelection,
    "blocked uncertain press requires independent observation and both independent catalogue reads")
  try foregroundResearchQAReplays()
  try productionResearchReaderWitnesses()

  for fault: ResearchFixture.Fault in [.wrongMenu, .lateUnbound, .lateWorker, .unreadableMark, .unreadablePath,
    .collision, .alreadyChecked, .draft, .secondWindow, .lateRead, .takeover] {
    let model = ResearchFixture(fault)
    let result = model.run()
    expect(result["status"] as? String == "UNSUPPORTED" && result["sendPresses"] as? Int == 0
      && !model.actions.contains("select"), "unproven menu, inventory, target, draft or deadline must not select")
    if fault == .lateWorker { expect(model.actions.isEmpty, "queued press must be fenced before delayed execution") }
    if fault == .wrongMenu || fault == .lateUnbound || fault == .takeover {
      expect(result["reason"] as? String == "CLEANUP_UNCONFIRMED" && !model.actions.contains("cancel"),
        "unbound menus must not be cancelled blindly")
    }
    if fault == .unreadableMark || fault == .unreadablePath {
      let data = try JSONSerialization.data(withJSONObject: model.events + [result])
      expect(model.events.filter({ $0["event"] as? String == "research_row" }).count == 2
        && !String(decoding: data, as: UTF8.self).contains("PRIVATE_"),
        "inventory covers undecodable rows without emitting any synthetic private fields or free-text error")
    }
  }
  for fault: ResearchFixture.Fault in [.staleClosed, .staleReopen, .changedRows, .cancelFailure, .lateReappearance] {
    let model = ResearchFixture(fault)
    let result = model.run()
    expect(result["status"] as? String == "UNSUPPORTED" && model.actions.filter({ $0 == "select" }).count == 1,
      "stale proof or cleanup faults must not certify or toggle again")
    if fault == .cancelFailure || fault == .lateReappearance {
      expect(result["reason"] as? String == "CLEANUP_UNCONFIRMED" && result["ownerAction"] as? String == "INSPECT_AND_DISMISS_MENU"
        && model.actions.filter({ $0 == "cancel" }).count == 1,
        "failed cancel or late menu appearance needs explicit cleanup disposition")
    }
  }
}

private func foregroundResearchQAReplays() throws {
  let windowDrifts: [(ResearchFixture.Fault, String)] = [
    (.fieldDuringBaseline, "open_1"), (.chipDetachedDuringBaseline, "open_1"),
    (.fieldDuringRowWalk, "before_selection"), (.chipDetachedDuringRowWalk, "before_selection"),
    (.fieldDuringWindowWalk, "window_inventory"), (.chipDetachedDuringWindowWalk, "window_inventory"),
  ]
  for (fault, phase) in windowDrifts {
    let model = ResearchFixture(fault)
    let result = model.run()
    expect(model.mutationPhase == phase && (model.newField || !model.chipAttached)
      && !model.actions.contains("select") && result["status"] as? String == "UNSUPPORTED",
      "input/chip drift in \(phase) must not press Select: \(fault), actions=\(model.actions)")
  }

  for fault: ResearchFixture.Fault in [.menuChangedDuringWindowWalk, .nestedCheckedDuringWindowWalk,
    .siblingRenamedDuringWindowWalk] {
    let model = ResearchFixture(fault)
    let result = model.run()
    expect(model.mutationPhase == "window_inventory" && model.reads == [.firstOpen, .beforeSelection]
      && result["reason"] as? String == "READBACK_MISMATCH" && model.actions == ["open", "cancel"],
      "window inventory drift must refuse before AXPress: \(fault), actions=\(model.actions)")
  }

  let expired = ResearchFixture(.selectionBudget)
  let expiredResult = expired.run()
  expect(expired.reads == [.firstOpen, .beforeSelection] && Set(expired.selectionDeadlines).count == 1
    && expiredResult["reason"] as? String == "DEADLINE" && expired.actions == ["open", "cancel"],
    "the baseline and attestation share one deadline, including the terminal press fence")

  let refused = ResearchFixture(.refusalWhileQueued)
  let refusedResult = refused.run()
  expect(refused.refusedQueuedWorker && !refused.reportedBeforeDrain && refused.queued.isEmpty
    && refused.actions.isEmpty && refusedResult["reason"] as? String == "CLEANUP_UNCONFIRMED",
    "a transient ownership refusal must fence and drain the queued AXPress before reporting")

  let delayed = ResearchFixture(.lateBound)
  let delayedResult = delayed.run()
  expect(delayed.time >= 5.20 && delayed.actions == ["open", "cancel"] && delayed.menu == nil
    && delayedResult["status"] as? String == "UNSUPPORTED",
    "cleanup must observe and cancel a bound menu first appearing at 5.20s without retrying AXPress")
  let unresolved = ResearchFixture(.neverAppears)
  let unresolvedResult = unresolved.run()
  expect(unresolved.time >= 8 && unresolved.actions == ["open"]
    && unresolvedResult["reason"] as? String == "CLEANUP_UNCONFIRMED"
    && unresolvedResult["cleanup"] as? String == "unconfirmed",
    "a full cleanup observation with an unwitnessed remote effect must not claim a clean exit")

  let sibling = ResearchFixture(.siblingCheckedDuringDiscovery)
  let siblingResult = sibling.run()
  expect(sibling.siblingChecked && sibling.mutationPhase == "window_inventory"
    && sibling.reads == [.firstOpen, .beforeSelection] && siblingResult["reason"] as? String == "READBACK_MISMATCH"
    && sibling.actions == ["open", "cancel"],
    "a sibling checked during discovery must be found before any row selection")

  for fault: ResearchFixture.Fault in [.unreadableValue, .conflictingValue] {
    let model = ResearchFixture(fault)
    let result = model.run()
    expect(result["status"] as? String == "UNSUPPORTED" && model.actions == ["open", "cancel"],
      "both a conflicting AXValue path and an unreadable AXValue must refuse selection")
  }
  typealias Field = ForegroundFoldersResearch.Field
  let absent = ForegroundFoldersResearch.Evidence(role: "AXMenuItem", subrole: nil,
    fields: ["title": Field(value: "/fixture/approved", readable: true), "value": Field(value: nil, readable: true)],
    children: [], checked: false, classification: "folder")
  expect(absent.proof(id: 1, resolve: CanonicalFolder.init(resolvedPath:))?.identity == .approved(folder("/fixture/approved")),
    "absent or unsupported AXValue must not be confused with an unreadable possible path")
}

private func foregroundResearchFenceWitness() {
  let valid = ["--foreground-research", "--probe-folders", "--isolated-home", "/not-used", "--target-folder", "/"]
  let invalid = [
    ["--foreground-research"], Array(valid.dropLast()), Array(valid.dropLast(2)),
    valid + ["--foreground-research"], valid + ["--probe-folders"], valid + ["--validate-config"],
    valid + ["--target-folder", "/"], valid + ["--isolated-home", "/other"],
    valid + ["--once"], valid + ["--poll-seconds", "1"], valid + ["--notify-only"],
    ["--foreground-research", "--probe-folders", "--target-folder", "/", "--isolated-home"],
    ["--foreground-research", "--probe-folders", "--target-folder", "/", "--isolated-home", "relative"],
  ]
  for argv in invalid {
    var effects = 0
    do {
      try runDispatcherCLI(argv, env: [:], loginHomes: { effects += 1; return [] },
        configConsumerFD: { effects += 1; return $0 }, stateConsumerFD: { effects += 1; return $0 },
        writeWitness: { _ in effects += 1 }, folderDiagnostic: { _ in effects += 1 },
        foregroundDiagnostic: { _ in effects += 1 })
      expect(false, "invalid foreground flag combination was accepted")
    } catch {
      expect(String(describing: error) == "FOREGROUND_RESEARCH_USAGE" && effects == 0,
        "foreground CLI validation must precede login discovery, state and diagnostic effects")
    }
  }
}

private func isolatedForegroundRoutingWitness() throws {
  let fm = FileManager.default
  let work = fm.temporaryDirectory.appendingPathComponent("foreground-routing-" + UUID().uuidString)
  try fm.createDirectory(at: work, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
  defer { try! fm.removeItem(at: work) }
  let scratch = work.appendingPathComponent("scratch")
  let policy = scratch.appendingPathComponent(".config/intent-bridge")
  let login = work.appendingPathComponent("login")
  let target = work.appendingPathComponent("target")
  try fm.createDirectory(at: policy, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
  for directory in [scratch, scratch.appendingPathComponent(".config"), login, target] {
    if fm.fileExists(atPath: directory.path) {
      try fm.setAttributes([.posixPermissions: 0o700], ofItemAtPath: directory.path)
    } else {
      try fm.createDirectory(at: directory, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
    }
  }
  let config = policy.appendingPathComponent("config.json")
  try Data("{\"schemaVersion\":1,\"workspaceScope\":{\"mode\":\"allowlist\",\"workspaceIds\":[]}}".utf8).write(to: config)
  try fm.setAttributes([.posixPermissions: 0o600], ofItemAtPath: config.path)
  var trace: [String] = []
  try runDispatcherCLI(["--isolated-home", scratch.path, "--foreground-research", "--probe-folders",
    "--target-folder", target.path], env: ["HOME": login.path],
    loginHomes: { trace.append("homes"); return [login.path] },
    configConsumerFD: { trace.append("config"); return $0 }, stateConsumerFD: { trace.append("state"); return $0 },
    writeWitness: { _ in expect(false, "research must not print the isolated home path") },
    folderDiagnostic: { _ in expect(false, "foreground routing must not call the background proof") },
    foregroundDiagnostic: { root in
      expect(root == resolveFolder(target.path, home: login.path), "research must receive the canonical target")
      trace.append("research")
    })
  let protectedEntries = try fm.contentsOfDirectory(atPath: login.path)
  expect(trace == ["homes", "config", "state", "research"] && protectedEntries.isEmpty,
    "the foreground route must validate and lock isolated state before research without writing to the protected home")
}
