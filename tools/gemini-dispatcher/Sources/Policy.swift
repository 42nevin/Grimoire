import Foundation

struct Failure: Error, CustomStringConvertible {
  let description: String
  init(_ text: String) { description = text }
}
protocol ChatUI {
  func checkBeforeNewChat() throws
  func newChat() throws
  func prepareTaskComposer() throws
  func write(_ prompt: String) throws
  func submit(_ prompt: String) throws
  func confirmCleared() -> Bool
}
func submitTask(_ prompt: String, _ ui: ChatUI) throws -> Bool {
  try ui.checkBeforeNewChat()
  try ui.newChat()
  try ui.prepareTaskComposer()
  try ui.write(prompt)
  try ui.submit(prompt)
  return ui.confirmCleared()
}
struct Key: Hashable {
  let workspace: String
  let note: String
  let rev: Int
}
func workerPrompt(_ key: Key) -> String {
  [
    "For exact noteId \(key.note), use one route throughout.",
    "Prefer Magpie Hub: intent-bridge__claim_handoff → intent-bridge__post_report → intent-bridge__set_status → intent-bridge__notify_agent.",
    "Only if Hub tools are absent, use direct intent-bridge: claim_handoff → post_report → set_status → notify_agent.",
    "Claim first; stop unless claimed:true. Execute the acceptance criteria only inside the matching connected folder.",
    "Pass the returned claimToken to report, set status complete or blocked, then notify. Stop on token rejection; never repeat a write through the other route.",
  ].joined(separator: " ")
}
struct Item {
  let key: Key
  let status: String
  let updated: String
  var pending: Bool { status == "open" || status == "not_started" }
}
enum Decision: Equatable {
  case send(Key)
  case warn(Key)
}
struct Cooldown {
  private enum Attempt {
    case first(TimeInterval)
    case second(TimeInterval)
    case attention
  }
  private var history: [Key: Attempt] = [:]

  mutating func next(_ snapshot: [Item], now: TimeInterval, capacity: Int) -> Decision? {
    // Retain warnings across a same-revision UI status change, not across deletion or a new revision.
    let live = Set(snapshot.map(\.key))
    history = history.filter { live.contains($0.key) }
    let candidates = snapshot.filter(\.pending).sorted {
      ($0.updated, $0.key.note, $0.key.workspace) < ($1.updated, $1.key.note, $1.key.workspace)
    }
    for item in candidates {
      if case .second(let t) = history[item.key], now - t >= 60 {
        history[item.key] = .attention
        return .warn(item.key)
      }
    }
    let slots = capacity - snapshot.filter { $0.status == "in_progress" }.count
    guard slots > 0 else { return nil }
    var reserved = 0
    for item in candidates {
      switch history[item.key] {
      case .first(let t):
        if now - t >= 60 { return .send(item.key) }
        reserved += 1
      case .second: reserved += 1
      default: break
      }
    }
    guard reserved < slots, let first = candidates.first(where: { history[$0.key] == nil }) else {
      return nil
    }
    return .send(first.key)
  }
  mutating func sent(_ key: Key, now: TimeInterval) {
    history[key] = history[key] == nil ? .first(now) : .second(now)
  }
}
