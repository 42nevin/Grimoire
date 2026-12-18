---
name: swift-craft
description: "Write, migrate, test, and audit Swift 6 packages, services, and native bridges: strict concurrency and actor reentrancy, value/ARC/String-UTF16 safety, C/ObjC/Rust FFI lifetimes, SwiftPM hygiene, and Swift Testing vs XCTest."
---

# Swift Craft

Ref: [Concurrency, FFI & Swift Testing](references/concurrency-interop-and-testing.md). Companions: `first-principles-axiomatic-design`, `implementation-craft`, `codegen-and-platform-hygiene`, `xunit-test-patterns`, `apple-workflow` (Apple OS/SDKs, AppKit/UIKit, Xcode, signing & Instruments), `boltffi` (BoltFFI bindings).

## 1. Swift 6 Strict Concurrency, Isolation & Reentrancy

- **Strict concurrency floor**: preserve `SWIFT_STRICT_CONCURRENCY` / Swift 6 language mode. Ban `@unchecked Sendable` and `nonisolated(unsafe)` spray—use `struct`/`enum` values, `actor`s, `@MainActor`, or `final` immutable classes (`let`-only `Sendable` fields); encapsulate unavoidable locks inside a narrow synchronization wrapper with documented invariants.
- **Actor reentrancy (`await` ends the critical section)**: `actor` prevents data races, **not** interleaved state changes across `await`. Perform read-modify-write state transitions synchronously before `await`, and re-validate actor invariants/epochs after every suspension point. Never block the cooperative pool (`DispatchSemaphore.wait`, `Thread.sleep`, sync file/network I/O).
- **Boundaries, `sending` & continuations**: transfer non-`Sendable` values across domains via `sending` parameters/results and region-based isolation before adding `Sendable` conformances. Resolve protocol isolation mismatches via actor-isolated protocols, `async` requirements, or `@preconcurrency` strictly at unmigrated 3rd-party boundaries. Resume `withChecked(Throwing)Continuation` **exactly once** on every branch (`0` = task leak/hang, `>1` = trap), wire cancellation via `withTaskCancellationHandler`, and never extend `self` lifetime inside `deinit`.

## 2. Types, Ownership, Strings & Security Sharp Edges

- **Values, CoW uniqueness, visibility & type-checker speed**: default to `struct`/`enum` (`ContiguousArray` for hot class/existential buffers; `u32` indices into flat arrays over reference-chasing graphs) and `final class` with narrowest visibility (`private`/`fileprivate`/`internal` over `public`) for devirtualization and incremental builds. Mutate CoW collections in place via `inout` (`reserveCapacity`, dropping temporary slice/closure aliases first so refcount stays `1` and avoids hidden $O(N)$ buffer copies). Break long chained closures (`.map().flatMap().filter().reduce()`) or nested ternaries with explicit intermediate/closure return types to prevent exponential solver blowups.
- **No crash-on-input shortcuts**: ban force-unwraps (`x!`), force-casts (`as!`), `try!`, and `T!` on external/failable inputs, plus silent `try?` that drops security or I/O error causes.
- **Graphemes vs UTF-16 (`NSRange`)**: Swift `String.count` measures extended grapheme clusters while `NSString.length` / `NSRange` measure UTF-16 code units—**never** pass `String.count` into `NSRange` (corrupts/OOBs on emoji or combining marks; convert via `Range(nsRange, in: str)` or `str.utf16.count`).
- **ARC cycles, math & crypto**: break escaping stored-closure and delegate cycles with `[weak self]` / `weak var` (use `[unowned self]` only when outliving lifetime is structurally proven). Audit `&+` / `&-` / `&*` silent overflow operators; use constant-time secret comparison and inspect multi-arch/opt (`-Onone`, `-O`, `-Osize`) `swiftc` output for secret-dependent branches.

## 3. C, Objective-C, C++ & Rust FFI Soundness

- **Scoped pointer lifetimes**: pointers from `withUnsafeBytes`, `withUnsafeBufferPointer`, `withCString`, or `withUnsafeMutablePointer` expire the instant the closure returns—**never** store, return, or pass them to async C callbacks; pair `Unmanaged.passRetained` / `takeRetainedValue` 1-to-1 for opaque `void *` contexts.
- **ObjC/C bridge hazards**: audit C/ObjC headers missing `NS_ASSUME_NONNULL_BEGIN` (imported as unsafe implicitly unwrapped bridges), dynamic `NSSelectorFromString` dispatch, and Objective-C `NSException`s (**Swift `do/catch` does not catch `NSException`**—wrap exception-throwing ObjC APIs in a tiny ObjC `@try/@catch` NSError-bridging shim). Keep `@objc` exposure minimal (`private` Swift members should not leak ObjC selectors).

## 4. SwiftPM, Swift Testing & XCTest

- **SwiftPM hygiene**: inspect `Package.swift` products, language modes, and targets; avoid monolith umbrella targets and unconditional build-tool plugins that invalidate downstream modules on unrelated edits. Default to `swift build` (Debug; `-c release` only when requested) and narrow `swift test --filter <Target.Suite/case>`.
- **Swift Testing (`import Testing`) vs XCTest**: match the target's active harness (check interop mode when mixing). Prefer `struct` suites (`@Test`, isolated instance per test, parallel by default; add `.serialized` only for shared external state; note `deinit` cannot be `async`/`throws`). **XCTest runs sync tests on `@MainActor` by default while Swift Testing does not**—add `@MainActor` explicitly when testing main-actor APIs. Use `#expect(...)`, `try #require(...)`, `#expect(throws: SpecificError.self)`, `@Test(arguments:)` lazy inputs, `confirmation(expectedCount:)` for events, and `#expect(processExitsWith:)` (`Sendable & Codable` captures) for precondition traps ([references/concurrency-interop-and-testing.md](references/concurrency-interop-and-testing.md)).
