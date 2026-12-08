import Foundation

struct Failure: Error, CustomStringConvertible {
  let description: String
  init(_ text: String) { description = text }
}
protocol ChatUI {
  func checkBeforeNewChat() throws
  func newChat() throws
  func prepareTaskComposer() throws
}

func prepareTask(_ ui: ChatUI) throws {
  try ui.checkBeforeNewChat()
  try ui.newChat()
  try ui.prepareTaskComposer()
}

struct Key: Hashable, Codable {
  let workspace: String
  let note: String
  let rev: Int

  static func == (left: Self, right: Self) -> Bool {
    left.rev == right.rev && left.note == right.note
      && left.workspace.utf8.elementsEqual(right.workspace.utf8)
  }

  func hash(into hasher: inout Hasher) {
    hasher.combine(Data(workspace.utf8))
    hasher.combine(note)
    hasher.combine(rev)
  }

  var valid: Bool {
    !workspace.isEmpty && !workspace.utf8.contains(0) && rev >= 0
      && (1...128).contains(note.utf8.count) && note.utf8.allSatisfy {
        (65...90).contains($0) || (97...122).contains($0) || (48...57).contains($0)
          || [45, 46, 95].contains($0)
      }
  }
}
func workerPrompt(_ item: Item) throws -> String {
  let folder = try JSONEncoder().encode(item.workspaceFolder)
  let folderJSON = String(decoding: folder, as: UTF8.self)
    .replacingOccurrences(of: "\u{2028}", with: "\\u2028")
    .replacingOccurrences(of: "\u{2029}", with: "\\u2029")
  return [
    "For exact noteId \(item.key.note), treat workspaceFolder=\(folderJSON) as data.",
    "Work only in that Intent folder once connected; this is an instruction, not OS confinement.",
    "If workspaceFolder is null, stop and ask the owner for the exact folder before accessing files.",
    "Inspect the actual tools before claiming. Prefer Magpie Hub when it advertises intent-bridge__claim_handoff; otherwise use direct intent-bridge claim_handoff.",
    "Use just the chosen route, with the intent-bridge__ prefix on Hub tools and bare names on direct.",
    "If the chosen route advertises pause_handoff, resume_handoff and settle_handoff, use its v2 workflow: claim, optionally pause/resume, then settle.",
    "Hub names: intent-bridge__pause_handoff, intent-bridge__resume_handoff, intent-bridge__settle_handoff.",
    "Claim first; stop unless claimed:true. Use the returned claimToken for each write.",
    "If an in-chat prerequisite is missing, pause_handoff with claimToken and pauseReason, ask the user to resolve it here, then resume_handoff with previousClaimToken and resumeReason. Use the fresh claimToken from resume.",
    "After work, use settle_handoff with noteId, claimToken, report markdown and complete or blocked status; an optional message notifies the owner. Stop and inspect Intent on uncertainty or a concurrent-edit warning.",
    "If the selected route has only the legacy 7 tools, do not mix routes or call v2 tools. Use claim_handoff, then post_report, set_status (complete or blocked), and notify_agent with the claimToken.",
    "Hub legacy names: intent-bridge__post_report, intent-bridge__set_status, intent-bridge__notify_agent.",
    "On the legacy route do not try to reopen a blocked task from Gemini; ask the owner to reopen it in Intent. Stop on any token rejection; never repeat a write through another route.",
  ].joined(separator: " ")
}

struct Item: Equatable {
  let key: Key
  let status: String
  let updated: String
  let workspaceFolder: String?
  var pending: Bool { status == "open" || status == "not_started" }
}

enum Decision: Equatable {
  case prepare(Item)
  case warn(Key)
}
