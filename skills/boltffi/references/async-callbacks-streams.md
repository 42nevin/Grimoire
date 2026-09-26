# Async, callbacks, and streams

Sources: [Async](https://www.boltffi.dev/docs/async), [Async Internals](https://www.boltffi.dev/docs/async-internals), [Callbacks & Traits](https://www.boltffi.dev/docs/callbacks), [Streaming](https://www.boltffi.dev/docs/streaming), and [Experimental](https://www.boltffi.dev/docs/experimental). Reviewed 2026-09-08.

## One result: an exported future

`#[export] pub async fn` bridges to the target's async system. BoltFFI does not supply a Tokio reactor: generated bindings drive polling of the Rust future. Runtime-independent futures can work without a Rust executor, but runtime-dependent I/O such as `tokio::fs` or `reqwest` requires its runtime to be available in the execution context. Establish this before copying the tutorial's persistence example. Do not add an executor solely because a function is marked async.

Swift uses async/await, Kotlin uses suspend, C# uses Task, and TypeScript uses Promise. Java's API depends on `min_version`: Java 8 uses CompletableFuture; Java 21 configuration can expose virtual-thread blocking calls. Confirm the generated surface rather than hardcoding one model for all Java targets.

Cancellation is cooperative. It marks the future cancelled and wakes waiting bindings; it cannot interrupt arbitrary work in the middle of a poll. Cleanup after an await may never execute. Use ownership/drop-based cleanup where appropriate and test cancellation while the operation is pending.

### When debugging the bridge itself

The documented lifecycle is `entry` to create a handle, `poll` with a continuation, a callback carrying `MaybeReady` or `Ready`, then `complete` and `free` on normal completion. A `MaybeReady` callback requests another poll. `cancel` marks cancellation and wakes a parked continuation; freeing releases the future. Use this model to locate stuck waits and leaked handles, not as a reason to implement manual polling in ordinary application code.

Async Internals narrows the broad lock-free description: continuation scheduling uses atomic state transitions, while future execution and result storage still use a mutex.

## Passing work from the consumer into Rust

| Need | Surface | Lifetime decision |
| --- | --- | --- |
| Synchronous callback during one call | `impl Fn`, `FnMut`, or `FnOnce` | Do not store it beyond the call |
| Multiple callback methods | `#[export]` trait | Foreign implementation supplies the interface |
| One owner | `Box<dyn ExportedTrait>` | Rust can retain it for that owner's lifetime |
| Shared ownership or retained callbacks | `Arc<dyn ExportedTrait>` | Track retained references and release paths |
| Await foreign work | Exported async trait | Documentation uses `#[async_trait]` above `#[export]` |

Trait callbacks can be stored; foreign objects remain alive while Rust retains them. For callbacks invoked across threads, include the needed `Send + Sync` bounds and ensure the foreign implementation satisfies the actual contract. Do not assume the bounds automatically dispatch UI work to a safe thread. Avoid retention cycles between a Rust owner and a foreign callback capturing that owner.

Generic callback traits and associated types are unsupported in the reviewed docs; default trait implementations are ignored. Each callback invocation crosses the boundary, so batch work when frequent crossings are the measured bottleneck.

## Multiple results: subscriptions

Inside an exported class impl, annotate a method with `#[ffi_stream(item = Reading)]`. Its return type must be `Arc<EventSubscription<Reading>>`, matching the item type. Supported consumption modes are `async` (default), `callback`, and `batch`; their consumer surfaces are target-dependent.

- Swift async mode yields AsyncStream; Kotlin yields Flow; Java uses a callback-driven StreamSubscription; C# exposes IAsyncEnumerable even for callback/batch modes.
- TypeScript AsyncIterable generation needs `typescript.async_streams`. Without it, the reviewed Experimental page says stream methods are skipped during code generation. Verify required stream methods actually appear.
- Callback mode returns a cancellable handle where supported. Batch mode lets the consumer request batches where supported. Do not infer identical APIs from the Rust mode string.

An EventSubscription owns a buffer. Cloning its Arc shares that subscription; it does not allocate a buffer for each consumer. Use `StreamProducer::subscribe()` when each subscriber needs its own buffer and broadcast delivery. The Streaming page's single-subscription prose and example differ; preserve this ownership distinction.

The reviewed documentation describes bounded buffers (examples use 256 items) that drop new events when full without blocking the producer. Increasing capacity only absorbs bursts; it does not establish lossless delivery. For a lossless requirement, verify overflow behavior in the pinned implementation and choose an explicit flow-control design. Test slow consumers and multiple subscribers when those semantics matter.

Producer-side `unsubscribe()` signals completion. Consumers cancel handles or end/cancel async iteration according to the target wrapper. Verify termination and resource release using the generated consumer, including any callback that races with cancellation.
