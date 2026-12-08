import Foundation

// Synthetic clock: no app/window, notifications, clipboard, daemon, or sleep.
func check(_ ok: @autoclosure () -> Bool, _ why: String) {
  if !ok() { fatalError(why) }
}
func item(_ id: String, _ rev: Int = 1, _ status: String = "open") -> Item {
  Item(key: Key(workspace: "demo", note: id, rev: rev), status: status, updated: id)
}
let a = item("a")
let b = item("b")
var state = Cooldown()
check(state.next([b, a], now: 0, capacity: 1) == .send(a.key), "oldest first")
state.sent(a.key, now: 0)
check(state.next([a, b], now: 59, capacity: 1) == nil, "pending claim reserves capacity")
check(state.next([a, b], now: 60, capacity: 1) == .send(a.key), "one retry")
state.sent(a.key, now: 60)
check(state.next([a, b], now: 120, capacity: 1) == .warn(a.key), "warn once")
check(state.next([a, b], now: 121, capacity: 1) == .send(b.key), "do not spam unchanged revision")
let reopened = item("a", 2)
check(state.next([reopened], now: 122, capacity: 1) == .send(reopened.key), "new rev eligible")
check(state.next([a, item("c", 1, "in_progress")], now: 123, capacity: 1) == nil, "live capacity")
check(state.next([item("c", 1, "blocked")], now: 124, capacity: 3) == nil, "blocked is not pending")
print("Cooldown, capacity, revision, retry, warning and ordering checks passed.")

final class FakeChat: ChatUI {
  var events: [String] = []
  var draft = false, mode = false, enabled = true, cleared = true
  func checkBeforeNewChat() throws { if draft { throw Failure("draft") } }
  func newChat() throws { events.append("new") }
  func prepareTaskComposer() throws {
    events.append("task")
    if !mode { throw Failure("mode") }
  }
  func write(_ prompt: String) throws { events.append("value") }
  func submit(_ prompt: String) throws {
    if !enabled { throw Failure("disabled") }
    events.append("send")
  }
  func confirmCleared() -> Bool { cleared }
}
let ui = FakeChat()
ui.draft = true
check((try? submitTask("hello", ui)) == nil && ui.events.isEmpty, "protect frontmost draft")
ui.draft = false
check(
  (try? submitTask("hello", ui)) == nil && ui.events == ["new", "task"],
  "never type outside Task mode")
ui.mode = true
ui.cleared = false
check((try? submitTask("hello", ui)) == false, "uncertain send consumes an attempt")
check(ui.events.suffix(4) == ["new", "task", "value", "send"], "ordered background dispatch")
print("Draft protection, Task-mode gate, send order and uncertain-submit checks passed.")

let instruction = workerPrompt(a.key)
let words = Set(instruction.split { !$0.isLetter && $0 != "_" && $0 != "-" }.map(String.init))
for tool in ["claim_handoff", "post_report", "set_status", "notify_agent"] {
  check(
    words.contains("intent-bridge__" + tool) && words.contains(tool),
    "dispatch must name both routes for " + tool)
}
check(
  instruction.contains("noteId " + a.key.note) && instruction.contains("claimToken")
    && !instruction.contains("\n"),
  "single-line prompt carries exact note ID and token contract")
print("Hub and direct worker instruction checks passed.")
