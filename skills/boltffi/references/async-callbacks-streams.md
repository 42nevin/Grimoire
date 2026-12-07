# Async, Callbacks, and Streams

Reviewed 2026-09-08 ([Async](https://www.boltffi.dev/docs/async), [Async Internals](https://www.boltffi.dev/docs/async-internals), [Callbacks](https://www.boltffi.dev/docs/callbacks), [Streaming](https://www.boltffi.dev/docs/streaming), [Experimental](https://www.boltffi.dev/docs/experimental)).

## Exported Futures (`#[export] pub async fn`)
- Generated bindings poll the Rust future; **BoltFFI supplies no Tokio reactor**. Runtime-independent futures need no executor, but `tokio::fs`/`reqwest` require their runtime available in context.
- Target surfaces: Swift `async/await`, Kotlin `suspend`, C# `Task`, TS `Promise`, Java 8 `CompletableFuture` vs Java 21 virtual-thread blocking (`min_version`).
- **Cooperative cancellation**: sets cancelled flag and wakes parked continuations; cannot preempt mid-poll, and post-await cleanup may never run—use drop-based cleanup and test pending cancellation.
- **Bridge debug lifecycle**: `entry` (create handle) → `poll(continuation)` → callback (`MaybeReady` requests re-poll | `Ready`) → `complete` → `free` (`cancel` marks & wakes). Continuation scheduling uses atomics; future execution & result storage use a **mutex** (narrower than broad "lock-free" prose).

## Callbacks & Traits
| Need | Rust surface | Lifetime / rule |
| --- | --- | --- |
| Sync one-call closure | `impl Fn`/`FnMut`/`FnOnce` | Do not store past the call |
| Multi-method foreign iface | `#[export]` trait | Foreign code implements; generic traits & assoc types unsupported; default impls ignored |
| Single / shared retained | `Box<dyn T>` / `Arc<dyn T>` | Foreign object stays alive while retained; avoid Rust↔foreign cycles |
| Async foreign work | `#[async_trait]` above `#[export]` | Include `Send + Sync` for cross-thread invokes (does NOT auto-dispatch UI threads) |

Batch high-frequency callbacks if boundary crossings become a measured bottleneck.

## Event Streams (`#[ffi_stream(item = T)]`)
- Inside `#[export] impl`, method must return `Arc<EventSubscription<T>>`. Modes: `async` (default), `callback`, `batch`.
- Target surfaces: Swift `AsyncStream`, Kotlin `Flow`, Java callback `StreamSubscription`, C# `IAsyncEnumerable` (even for callback/batch), **TS `AsyncIterable` requires `typescript.async_streams` or stream methods are skipped during codegen**.
- **Subscription ownership**: `EventSubscription` owns one buffer—cloning its `Arc` **shares** that subscription; call `StreamProducer::subscribe()` per independent broadcast consumer.
- **Lossy bounded buffers**: default bounded buffers (e.g., 256) **drop new events when full** without blocking producers. Larger capacity only absorbs bursts (never lossless); lossless delivery requires explicit flow control.
- Producer `unsubscribe()` ends streams; consumers cancel handles/iteration—test termination races with callbacks.
