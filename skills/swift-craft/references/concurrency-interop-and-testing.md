# Swift 6 Concurrency, FFI Lifetimes & Swift Testing Reference

## 1. Concurrency Migration & Isolation Patterns

| Error / Hazard | Root Cause | Sound Fix |
| --- | --- | --- |
| Mutable `static var` / global | Shared across isolation domains without sync | Make `let` constant of `Sendable` type, isolate to `@MainActor`/global actor, or move into an `actor` |
| Protocol conformance isolation mismatch | Main-actor type conforms to non-isolated sync protocol | Isolate protocol (`@MainActor protocol P`), make requirement `async`, use `nonisolated` on immutable inputs, or `@preconcurrency` for legacy 3rd-party protocols |
| Non-`Sendable` transfer across `Task` / actor call | Reference type escapes caller region | Return/accept `sending T` (region-based transfer) or pass value snapshot instead of slapping `@unchecked Sendable` |
| Actor invariant corruption after `await` | Actor reentrancy interleaves another call during suspension | Perform check + state mutation in one synchronous method segment; re-read state and verify generation/epoch after `await` |
| Continuation hang or double-resume crash | Callback fires `0` or `>= 2` times across error/timeout paths | Guard single consumption with a state enum/atomic flag so `continuation.resume(...)` runs **exactly once** |
| `deinit` accessing isolated state | `deinit` runs non-isolated by default; Swift 6.2 `isolated deinit` (SE-0371) may be scheduled asynchronously later | Access only `nonisolated`/`Sendable` fields in sync `deinit`; do not rely on `isolated deinit` for prompt scarce-resource cleanup; **never** capture/extend `self` lifetime in `deinit` |
| Swift 6.2 module isolation / ObjC callbacks | SE-0461 (`NonisolatedNonsendingByDefault`) runs `nonisolated async` on caller's actor; SE-0466 sets module default isolation; SE-0463 imports ObjC completions `@Sendable` | Check target build settings before assuming off-actor hopping; annotate explicit `@concurrent` only when background hopping is intended |

## 2. FFI & Pointer Ownership Rules

- **Closure-bound buffers**: copy foreign bytes (`Data(bytes: count:)`) or consume synchronously inside `withUnsafeBufferPointer`; never cast `UnsafePointer` → `Int` → `UnsafePointer` across calls without pinning owner lifetime (`withExtendedLifetime(owner)`).
- **`Unmanaged` callback context**: `let ctx = Unmanaged.passRetained(box).toOpaque()` on registration; `Unmanaged<Box>.fromOpaque(ptr).takeUnretainedValue()` on recurring events; `takeRetainedValue()` exactly once on teardown/one-shot completion.
- **Nullability & exceptions**: annotate C/ObjC headers with `_Nonnull`/`_Nullable` (`NS_ASSUME_NONNULL_BEGIN`/`END`); bridge ObjC `NSException` in Objective-C before Swift boundary (`Swift` `try` catches `Error`, never `NSException` / `SIGABRT`).

## 3. Swift Testing (`import Testing`) vs. XCTest Cheatsheet

- **Default actor & lifecycle**: `XCTestCase` subclasses reuse class semantics (`setUp() async throws` / `tearDown() async throws`) and run sync test methods on `@MainActor` by default. Swift Testing `struct` suites allocate a fresh value per `@Test` (`init() async throws`), run off-main-actor unless annotated `@MainActor`, and run tests in parallel (`@Suite(.serialized)` disables parallelism when touching shared ports/files).
- **Assertions & async events**:
  - `#expect(a == b)` (captures sub-expression values automatically) | `let v = try #require(opt)` (halts test on `nil`/throw).
  - `#expect(throws: MyError.invalidID) { try parse(raw) }` | `#expect(throws: Never.self) { try ok() }`.
  - `await confirmation("fires twice", expectedCount: 2) { confirm in ... confirm() }` (`expectedCount: 0` asserts non-occurrence before closure returns).
  - `await #expect(processExitsWith: .failure) { [input] in preconditionCall(input) }` (captured values must be `Sendable & Codable`; unavailable inside nested exit tests or iOS Simulator).
- **XCTest interop**: never call `XCTAssert*` inside `@Test` or `#expect` inside `XCTestCase` without checking toolchain interop mode (`swift-tools-version >= 6.4` defaults to `complete`; `< 6.4` can drop cross-library failures unless migrated cleanly).
