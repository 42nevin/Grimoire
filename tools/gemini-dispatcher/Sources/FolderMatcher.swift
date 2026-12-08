import Foundation

struct CanonicalFolder: Hashable {
  // A component can only be constructed from nonempty, slash-free filesystem bytes.
  private struct Component: Hashable {
    let bytes: Data

    init?(_ bytes: String.UTF8View.SubSequence) {
      guard !bytes.isEmpty, !bytes.contains(0x2f), !bytes.contains(0),
        !bytes.elementsEqual([0x2e]), !bytes.elementsEqual([0x2e, 0x2e])
      else { return nil }
      self.bytes = Data(bytes)
    }
  }

  private let components: [Component]

  init?(resolvedPath: String) {
    let bytes = resolvedPath.utf8
    guard bytes.first == 0x2f else { return nil }
    let parts = bytes.split(separator: 0x2f)
    let components = parts.compactMap(Component.init)
    guard components.count == parts.count else { return nil }
    self.components = components
  }

  var basename: Data? { components.last?.bytes }
  var depth: Int { components.count }
  var path: String {
    "/" + components.map { String(decoding: $0.bytes, as: UTF8.self) }.joined(separator: "/")
  }

  func contains(_ target: CanonicalFolder) -> Bool { target.components.starts(with: components) }
}

enum FolderIdentity: Hashable {
  case approved(CanonicalFolder)
  case allFiles
}

struct FolderRow<ID: Equatable> {
  let id: ID
  let identity: FolderIdentity
  let checked: Bool
}

enum FolderMismatch: String, Error {
  case nonDescendant = "No approved root contains the requested folder."
  case collision = "Same-basename collision at the matching root."
  case extraChecked = "A different or additional root is checked."
}

struct FolderMatcher<ID: Equatable> {
  let rows: [FolderRow<ID>]

  init(_ rows: [FolderRow<ID>]) throws {
    guard Set(rows.map(\.identity)).count == rows.count,
      !rows.enumerated().contains(where: { i, row in rows[..<i].contains { $0.id == row.id } })
    else { throw Failure("Duplicate folder row identity.") }
    guard !rows.contains(where: {
      if case .approved(let root) = $0.identity { return root.depth == 0 }
      return $0.checked
    }) else { throw Failure("All-files access cannot prove a scoped attachment.") }
    self.rows = rows
  }

  var roots: [CanonicalFolder] {
    rows.compactMap { row in
      if case .approved(let root) = row.identity { return root }
      return nil
    }
  }

  var identities: Set<FolderIdentity> { Set(rows.map(\.identity)) }
  var checked: Set<FolderIdentity> { Set(rows.filter(\.checked).map(\.identity)) }

  func match(_ target: CanonicalFolder) throws -> FolderRow<ID> {
    let root = roots.filter { $0.contains(target) }.max { $0.depth < $1.depth }
    guard let root else { throw FolderMismatch.nonDescendant }
    guard roots.filter({ $0.basename == root.basename }).count == 1,
      let row = rows.first(where: { $0.identity == .approved(root) })
    else { throw FolderMismatch.collision }
    guard checked.isSubset(of: [row.identity]) else {
      throw FolderMismatch.extraChecked
    }
    return row
  }
}
