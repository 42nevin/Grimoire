import Foundation

func check(_ ok: Bool, _ why: String) {
  if !ok {
    FileHandle.standardError.write(Data((why + "\n").utf8))
    exit(1)
  }
}

func item(_ id: String, _ rev: Int = 1, _ status: String = "open", folder: String? = nil) -> Item {
  Item(key: Key(workspace: "example", note: id, rev: rev), status: status, updated: id,
    workspaceFolder: folder)
}

let a = item("a", folder: "/example/work tree")
let b = item("b")
let date = Date(timeIntervalSince1970: 1_800_000_000)
do {
  let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
  try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: false,
    attributes: [.posixPermissions: 0o700])
  defer { try? FileManager.default.removeItem(at: dir) }
  let state = try StateStore(directory: dir.path)
  check(try state.next([b, a], now: date, capacity: 1) == .prepare(a), "oldest first")
  check(try state.attempt(a.key, now: { date }) { .sentConfirmed }, "test confirmation did not run")
  check(try state.next([a, b], now: date.addingTimeInterval(119), capacity: 1) == nil,
    "pending claim should consume capacity without resubmitting")
  check(try state.next([a, b], now: date.addingTimeInterval(120), capacity: 1) == .warn(a.key),
    "warn only after 120 seconds")
  check(try state.takeAlert(for: a.key, now: date.addingTimeInterval(120)), "warning not recorded")
  check(try state.next([a, b], now: date.addingTimeInterval(121), capacity: 1) == .prepare(b),
    "warn once and release capacity; never resend an unchanged rev")
  let reopened = item("a", 2)
  check(try state.next([reopened], now: date, capacity: 1) == .prepare(reopened), "new rev eligible")
  check(try state.next([b, item("c", 1, "in_progress")], now: date, capacity: 1) == nil, "live capacity")
  check(try state.next([item("c", 1, "blocked")], now: date, capacity: 3) == nil, "blocked is not pending")
  check(try state.next([b], now: date, capacity: 1, alreadyOffered: [b.key]) == nil
    && state.phase(for: b.key) == nil, "manual offer is not a Send reservation")
}
print("Durable policy: ordering, capacity, warning and revision checks passed.")

final class FakeChat: ChatUI {
  var events: [String] = []
  var draft = false, mode = false
  func checkBeforeNewChat() throws { if draft { throw Failure("draft") } }
  func newChat() throws { events.append("new") }
  func prepareTaskComposer() throws {
    events.append("task")
    if !mode { throw Failure("mode") }
  }
}
let ui = FakeChat()
ui.draft = true
check((try? prepareTask(ui)) == nil && ui.events.isEmpty, "protect frontmost draft")
ui.draft = false
check((try? prepareTask(ui)) == nil && ui.events == ["new", "task"], "retain Task-mode protection")
ui.mode = true
try prepareTask(ui)
check(ui.events.suffix(2) == ["new", "task"], "prep opens Task mode only")

let instruction = try workerPrompt(a)
let words = Set(instruction.split { !$0.isLetter && $0 != "_" && $0 != "-" }.map(String.init))
for tool in ["claim_handoff", "post_report", "set_status", "notify_agent", "pause_handoff",
  "resume_handoff", "settle_handoff"] {
  check(words.contains("intent-bridge__" + tool) && words.contains(tool), "missing route name for " + tool)
}
check(instruction.contains("noteId " + a.key.note) && instruction.contains("claimToken")
  && !instruction.contains("\n") && instruction.contains("/work tree"), "prompt lost note, token or folder")
check(instruction.contains("Use just the chosen route") && instruction.contains("advertises pause_handoff, resume_handoff and settle_handoff")
  && instruction.contains("legacy 7 tools") && instruction.contains("previousClaimToken")
  && instruction.contains("fresh claimToken") && instruction.contains("not OS confinement"), "missing route or attempt boundary")
check(try workerPrompt(b).contains("workspaceFolder=null") &&
  !workerPrompt(item("c", folder: "/a\nb\u{2028}c")).contains(where: \.isNewline), "missing or unsafe folder formatting")
print("Draft protection, Task-only prep, and Hub/direct v2/legacy worker prompt checks passed.")
