import Foundation

struct CanonicalFolder: Hashable {
  // Compare the filesystem's resolved component bytes, not Unicode-equivalent display names.
  let components: [Data]

  init?(resolvedPath: String) {
    guard resolvedPath.hasPrefix("/"), !resolvedPath.utf8.contains(0) else { return nil }
    let parts = resolvedPath.split(separator: "/")
    guard !parts.contains("."), !parts.contains("..") else { return nil }
    components = parts.map { Data($0.utf8) }
  }

  var basename: Data? { components.last }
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
      if case .approved(let root) = $0.identity { return root.components.isEmpty }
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

  var checked: Set<FolderIdentity> { Set(rows.filter(\.checked).map(\.identity)) }

  func match(_ target: CanonicalFolder) throws -> FolderRow<ID> {
    let root = roots.filter { target.components.starts(with: $0.components) }
      .max { $0.components.count < $1.components.count }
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
