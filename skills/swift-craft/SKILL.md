---
name: swift-craft
description: "Write, migrate, test, audit Swift 6 packages, services, native bridges: strict concurrency, actor reentrancy, value/ARC/String-UTF16 safety, C/ObjC/Rust FFI lifetimes, SwiftPM hygiene, Swift Testing vs XCTest."
---

# Swift Craft

Ref: [Concurrency, FFI & Swift Testing](references/concurrency-interop-and-testing.md). Companions: `first-principles-axiomatic-design`, `implementation-craft`, `verification-craft`, `apple-workflow` (Apple OS/SDKs, AppKit/UIKit, Xcode, signing & Instruments), `ffi-craft` (C ABI & generated/BoltFFI bindings).

## 1. Swift 6 Strict Concurrency, Isolation & Reentrancy

- **Strict concurrency floor & Swift 6.2 defaults**: preserve `SWIFT_STRICT_CONCURRENCY` / Swift 6 language mode. Inspect module/target Swift 6.2 isolation settings (`NonisolatedNonsendingByDefault` / SE-0461 runs `nonisolated async` on the caller's actor; SE-0466 sets default actor isolation per module; SE-0463 imports ObjC completion handlers `@Sendable` by default). Ban `@unchecked Sendable` and `nonisolated(unsafe)` spray—use `struct`/`enum` values, `actor`s, `@MainActor`, or `final` immutable classes (`let`-only `Sendable` fields), encapsulating unavoidable locks in a narrow wrapper with documented invariants.
- **Actor reentrancy (`await` ends the critical section)**: `actor` prevents data races, **not** interleaved state changes across `await`. Perform read-modify-write transitions synchronously before `await`, and re-validate actor invariants/epochs after every suspension point. Never block the cooperative pool (`DispatchSemaphore.wait`, `Thread.sleep`, sync file/network I/O).
- **Boundaries, `sending`, continuations & `deinit`**: transfer non-`Sendable` values via `sending` parameters/results before adding `Sendable` conformances; resolve protocol isolation mismatches via actor-isolated protocols, `async` requirements, or `@preconcurrency` strictly at unmigrated 3rd-party boundaries. Resume `withChecked(Throwing)Continuation` **exactly once** on every branch (`0` = hang, `>1` = trap), wire cancellation via `withTaskCancellationHandler`, never extend `self` in `deinit`, and do not rely on Swift 6.2 `isolated deinit` (SE-0371) for prompt scarce-resource cleanup (it may be scheduled later).

## 2. Types, Ownership, Strings & Security Sharp Edges

- **Values, CoW uniqueness, visibility & type-checker speed**: default to `struct`/`enum` (`ContiguousArray` for hot class/existential buffers; `u32` indices over reference-chasing graphs) and `final class` with narrowest visibility (`private`/`fileprivate`/`internal`) for devirtualization and incremental builds. Mutate CoW collections in place via `inout` (`reserveCapacity`, dropping slice/closure aliases first to keep refcount `1` and avoid hidden $O(N)$ copies). Break long chained closures or nested ternaries with explicit types to prevent exponential solver blowups.
- **No crash-on-input shortcuts & UTF-16 `NSRange`**: ban force-unwraps (`x!`), force-casts (`as!`), `try!`, and `T!` on external/failable inputs, plus silent `try?` dropping security/I/O causes. Swift `String.count` measures extended grapheme clusters while `NSString.length` / `NSRange` measure UTF-16 code units—**never** pass `String.count` into `NSRange` (convert via `Range(nsRange, in: str)` or `str.utf16.count`).
- **Declarative lint scan**: run `ast-grep scan --rule skills/swift-craft/assets/sg-rules.yml <target>` ([assets/sg-rules.yml](assets/sg-rules.yml)) on demand (`@unchecked Sendable`, `nonisolated(unsafe)`, and type-review hint for `NSRange(location:..., length: $X.count)`). Warning hits exit `0`—inspect stdout/JSON findings rather than exit code alone; if `ast-grep` is unavailable, report unavailable and review manually—never claim clean.
- **ARC cycles, math & crypto**: break escaping stored-closure and delegate cycles with `[weak self]` / `weak var` (`[unowned self]` only when outliving lifetime is proven). Audit `&+`/`&-`/`&*` silent overflow; use constant-time secret comparison and inspect multi-arch/opt (`-Onone`, `-O`, `-Osize`) `swiftc` output for secret-dependent branches.

## 3. C, Objective-C, C++ & Rust FFI Soundness

- **Scoped pointer lifetimes**: pointers from `withUnsafeBytes`/`withUnsafeBufferPointer`/`withCString`/`withUnsafeMutablePointer` expire when the closure returns—**never** store, return, or pass them to async C callbacks; pair `Unmanaged.passRetained`/`takeRetainedValue` 1-to-1 for opaque `void *` contexts.
- **ObjC/C bridge hazards**: audit headers missing `NS_ASSUME_NONNULL_BEGIN`, dynamic `NSSelectorFromString` dispatch, and ObjC `NSException`s (**Swift `do/catch` does not catch `NSException`**—wrap in a tiny ObjC `@try/@catch` `NSError`-bridging shim). Keep `@objc` exposure minimal (`private` members should not leak ObjC selectors).

## 4. SwiftPM, Swift Testing & XCTest

- **SwiftPM hygiene**: inspect `Package.swift` products, language modes, and targets; avoid monolith umbrella targets and unconditional build-tool plugins invalidating downstream modules. Default to `swift build` (Debug; `-c release` only when requested) and narrow `swift test --filter <Target.Suite/case>`.
- **Swift Testing (`import Testing`) vs XCTest**: match the target's active harness (check interop mode when mixing). Prefer `struct` suites (`@Test`, fresh instance per test, parallel by default; `.serialized` only for shared external state; `deinit` cannot be `async`/`throws`). **XCTest runs sync tests on `@MainActor` by default while Swift Testing does not**—add `@MainActor` explicitly when testing main-actor APIs. See [references/concurrency-interop-and-testing.md](references/concurrency-interop-and-testing.md) for `#expect`, `#require`, `confirmation`, `#expect(processExitsWith:)`, and interop rules.
