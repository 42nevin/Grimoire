import Darwin
import Foundation

enum DispatchPhase: Codable, Equatable {
  case sending(utc: Date)
  case abortedBeforeSend(utc: Date)
  case uncertain(utc: Date, alertUTC: Date?)
  case sentConfirmed(utc: Date, alertUTC: Date?)
}

enum SendOutcome {
  case abortedBeforeSend
  case uncertain
  case sentConfirmed
}

private final class DispatcherWriter {
  let directory: Int32
  private let lock: Int32
  let isolatedIO: IsolatedFileIO?

  convenience init(_ path: String) throws {
    let dir = open(path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
    guard dir >= 0 else { throw Failure("DISPATCHER_STATE_UNAVAILABLE: cannot open state directory") }
    try self.init(owning: dir, isolation: nil)
  }

  convenience init(isolated checked: IsolatedDescriptor, using fd: Int32, io: IsolatedFileIO) throws {
    let dir = fcntl(fd, F_DUPFD_CLOEXEC, 0)
    guard dir >= 0 else { throw IsolatedHome.invalid("cannot retain checked state directory") }
    try self.init(owning: dir, isolation: (checked, io))
  }

  private init(owning dir: Int32, isolation: (directory: IsolatedDescriptor, io: IsolatedFileIO)?) throws {
    do {
      try isolation?.directory.require(dir)
      var info = stat()
      guard fstat(dir, &info) == 0, info.st_uid == geteuid(), info.st_mode & 0o7777 == 0o700,
        faccessat(dir, ".", W_OK, AT_EACCESS) == 0
      else {
        throw Failure("DISPATCHER_STATE_UNAVAILABLE: state directory must be writable and owner-only (0700)")
      }

      let flags = O_RDWR | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC
      let fd = openat(dir, "dispatcher.lock", flags | O_CREAT, 0o600)
      guard fd >= 0 else { throw Failure("DISPATCHER_STATE_UNAVAILABLE: cannot open dispatcher.lock") }
      do {
        if isolation != nil {
          try IsolatedDescriptor.requirePrivateFile(fd)
        } else if !isPrivateRegularFile(fd) {
          throw Failure("DISPATCHER_STATE_UNAVAILABLE: dispatcher.lock must be regular and 0600")
        }
        let locked = isolation?.io.lock(fd) ?? flock(fd, LOCK_EX | LOCK_NB)
        guard locked == 0 else {
          if errno == EWOULDBLOCK { throw Failure("DISPATCHER_BUSY: another dispatcher holds dispatcher.lock") }
          throw Failure("DISPATCHER_STATE_UNAVAILABLE: cannot lock dispatcher.lock")
        }
      } catch {
        close(fd)
        throw error
      }
      directory = dir
      lock = fd
      isolatedIO = isolation?.io
    } catch {
      close(dir)
      throw error
    }
  }

  deinit {
    close(lock)
    close(directory)
  }
}

final class StateStore {
  private struct Entry: Codable {
    let key: Key
    let phase: DispatchPhase
  }

  private struct Document: Codable {
    let schemaVersion: Int
    let attempts: [Entry]
  }

  private let writer: DispatcherWriter
  private var attempts: [Key: DispatchPhase]
  private var usable = true

  private static func utcFormat() -> ISO8601DateFormatter {
    let format = ISO8601DateFormatter()
    format.timeZone = TimeZone(secondsFromGMT: 0)
    format.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    return format
  }

  convenience init(directory: String) throws {
    try self.init(writer: DispatcherWriter(directory))
  }

  convenience init(isolated directory: IsolatedDescriptor, using fd: Int32, io: IsolatedFileIO = .system) throws {
    try self.init(writer: DispatcherWriter(isolated: directory, using: fd, io: io))
  }

  private init(writer: DispatcherWriter) throws {
    self.writer = writer
    let fd = openat(writer.directory, "state.json", O_RDWR | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
    if fd < 0 {
      guard errno == ENOENT else {
        throw Failure("DISPATCHER_STATE_UNAVAILABLE: cannot open state.json")
      }
      attempts = [:]
      try save(attempts)
      return
    }
    defer { close(fd) }

    let invalid = Failure("DISPATCHER_STATE_INVALID: state.json must be a valid version 1 file (mode 0600)")
    if writer.isolatedIO != nil {
      try IsolatedDescriptor.requirePrivateFile(fd)
    } else if !isPrivateRegularFile(fd) {
      throw invalid
    }
    let decoded: Document
    do {
      let data: Data
      if let io = writer.isolatedIO { data = try io.read(fd, .state) }
      else { data = try FileHandle(fileDescriptor: fd, closeOnDealloc: false).readToEnd() ?? Data() }
      guard let bytes = strictJSONBytes(data) else { throw invalid }
      let decoder = JSONDecoder()
      decoder.dateDecodingStrategy = .custom { decoder in
        let container = try decoder.singleValueContainer()
        let text = try container.decode(String.self)
        guard text.hasSuffix("Z"), let date = Self.utcFormat().date(from: text) else { throw invalid }
        return date
      }
      decoded = try decoder.decode(Document.self, from: bytes)
    } catch { throw invalid }
    guard decoded.schemaVersion == 1 else { throw invalid }
    var recovered: [Key: DispatchPhase] = [:]
    var interrupted = false
    for entry in decoded.attempts {
      guard entry.key.valid, recovered[entry.key] == nil else { throw invalid }
      if case .sending(let utc) = entry.phase {
        recovered[entry.key] = .uncertain(utc: utc, alertUTC: nil)
        interrupted = true
      } else {
        recovered[entry.key] = entry.phase
      }
    }
    attempts = recovered
    if interrupted { try save(recovered) }
  }

  func phase(for key: Key) -> DispatchPhase? { attempts[key] }

  func mayAttempt(_ key: Key) throws -> Bool {
    try checkUsable()
    switch attempts[key] {
    case nil, .abortedBeforeSend?: return true
    case .sending?, .uncertain?, .sentConfirmed?: return false
    }
  }

  func attempt(
    _ key: Key, now: () -> Date = Date.init, _ perform: () throws -> SendOutcome
  ) throws -> Bool {
    let started = now()
    guard key.valid, try mayAttempt(key) else { return false }
    try record(.sending(utc: started), for: key)
    let outcome: SendOutcome
    do { outcome = try perform() }
    catch {
      try record(.uncertain(utc: started, alertUTC: nil), for: key)
      throw error
    }
    switch outcome {
    case .abortedBeforeSend: try record(.abortedBeforeSend(utc: now()), for: key)
    case .uncertain: try record(.uncertain(utc: started, alertUTC: nil), for: key)
    case .sentConfirmed: try record(.sentConfirmed(utc: now(), alertUTC: nil), for: key)
    }
    return true
  }

  func alertDue(for key: Key, now: Date) -> Bool {
    switch attempts[key] {
    case .uncertain(_, nil)?: return true
    case .sentConfirmed(let utc, nil)?: return now.timeIntervalSince(utc) >= 120
    default: return false
    }
  }

  func takeAlert(for key: Key, now: Date) throws -> Bool {
    try checkUsable()
    guard alertDue(for: key, now: now) else { return false }
    switch attempts[key] {
    case .uncertain(let utc, nil)?: try record(.uncertain(utc: utc, alertUTC: now), for: key)
    case .sentConfirmed(let utc, nil)?: try record(.sentConfirmed(utc: utc, alertUTC: now), for: key)
    default: return false
    }
    return true
  }

  private func checkUsable() throws {
    guard usable else { throw Failure("DISPATCHER_STATE_UNAVAILABLE: restart after state write failure") }
  }

  private func record(_ phase: DispatchPhase, for key: Key) throws {
    var updated = attempts
    updated[key] = phase
    try save(updated)
    attempts = updated
  }

  private func save(_ snapshot: [Key: DispatchPhase]) throws {
    try checkUsable()
    do {
      let directory = writer.directory
      let encoder = JSONEncoder()
      encoder.dateEncodingStrategy = .custom { date, encoder in
        var container = encoder.singleValueContainer()
        try container.encode(Self.utcFormat().string(from: date))
      }
      encoder.outputFormatting = [.sortedKeys]
      let entries = snapshot.map { Entry(key: $0.key, phase: $0.value) }.sorted {
        ($0.key.workspace, $0.key.note, $0.key.rev) < ($1.key.workspace, $1.key.note, $1.key.rev)
      }
      let data = try encoder.encode(Document(schemaVersion: 1, attempts: entries))
      let tmp = ".state-" + UUID().uuidString
      let error = Failure("DISPATCHER_STATE_UNAVAILABLE: cannot persist state.json")
      let fd = openat(directory, tmp, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0o600)
      guard fd >= 0 else { throw error }
      defer {
        close(fd)
        unlinkat(directory, tmp, 0)
      }
      guard fchmod(fd, 0o600) == 0 else { throw error }
      try data.withUnsafeBytes { buffer in
        let bytes = buffer.bindMemory(to: UInt8.self)
        guard let base = bytes.baseAddress else { throw error }
        var written = 0
        while written < bytes.count {
          let count = Darwin.write(fd, base + written, bytes.count - written)
          if count < 0 && errno == EINTR { continue }
          guard count > 0 else { throw error }
          written += count
        }
      }
      guard fsync(fd) == 0, renameat(directory, tmp, directory, "state.json") == 0,
        fsync(directory) == 0
      else { throw error }
    } catch {
      usable = false
      throw error
    }
  }
}

extension StateStore {
  func next(_ snapshot: [Item], now: Date, capacity: Int, alreadyOffered: Set<Key> = []) throws -> Decision? {
    try checkUsable()
    let candidates = snapshot.filter(\.pending).sorted {
      ($0.updated, $0.key.note, $0.key.workspace) < ($1.updated, $1.key.note, $1.key.workspace)
    }
    if let due = candidates.first(where: { alertDue(for: $0.key, now: now) }) { return .warn(due.key) }

    let claimed = snapshot.count { $0.status == "in_progress" }
    let reserved = candidates.count {
      switch phase(for: $0.key) {
      case .sending?, .sentConfirmed(_, nil)?: return true
      default: return false
      }
    }
    guard capacity > claimed + reserved else { return nil }
    for item in candidates where !alreadyOffered.contains(item.key) {
      if try mayAttempt(item.key) { return .prepare(item) }
    }
    return nil
  }
}
