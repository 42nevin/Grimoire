# Documentation discrepancies to resolve against the project

These observations concern the live docs on 2026-09-08, not every release. Distinguish prose, example code, and generated behavior. If relevant to the task, check installed CLI help, pinned crate source/API, or a small consumer build. Do not turn a conflicting example into a requirement.

| Topic | Observed conflict | Working decision |
| --- | --- | --- |
| Setup | [Installation](https://www.boltffi.dev/docs/installation) and [Quick Start](https://www.boltffi.dev/docs/quick-start) add a build dependency and `boltffi::build::generate()`; [Getting Started](https://www.boltffi.dev/docs/getting-started) and [Tutorial](https://www.boltffi.dev/docs/tutorial) omit them. | Verify the pinned version before adding/removing build integration. |
| CLI names | Quick Start uses `build ios`/`pack ios`; [Packaging](https://www.boltffi.dev/docs/packaging) uses `apple`. | Check installed help; do not assume aliases exist. |
| Crate types | General packaging starts with `staticlib`; Getting Started shows both; C#/Python sections use shared libraries. | Select types for the target and preserve existing types. |
| Class mutation | [Types](https://www.boltffi.dev/docs/types) shows default class `&mut self`; [Classes](https://www.boltffi.dev/docs/classes) rejects it. | Follow explicit class threading rules; records have different mutation semantics. |
| Errors | [Functions](https://www.boltffi.dev/docs/functions) says errors need `#[error]`; [Errors](https://www.boltffi.dev/docs/errors) also allows String/static string. | Apply the detailed Errors rules. |
| Trait objects | Types broadly rejects trait objects; [Callbacks](https://www.boltffi.dev/docs/callbacks) supports Box/Arc of exported traits. | Distinguish arbitrary dynamic dispatch from the exported callback protocol. |
| Subscribers | [Streaming](https://www.boltffi.dev/docs/streaming) describes independent subscriptions but shows cloning one Arc. | Arc cloning shares a subscription; use StreamProducer subscribe for distinct buffers. |
| Java build reuse | Packaging shows `pack java --no-build`, then explicitly says Java does not support it. | Avoid the flag unless installed CLI support is verified. |
| WASM loaders | Packaging describes `initialized` loaders but browser examples use default `init`. | Inspect generated exports and await readiness. |
| Bundled folder | [Configuration](https://www.boltffi.dev/docs/configuration) depicts `BoltFFI/` but one sentence names `Riff/`. | Inspect output rather than creating the stray folder. |
| Apple platforms | Configuration suggests macOS slices establish Catalyst compatibility. | Verify platform/variant metadata and target triple; do not infer Catalyst support. |
| Async locking | [Async](https://www.boltffi.dev/docs/async) uses broad lock-free wording; [Async Internals](https://www.boltffi.dev/docs/async-internals) says execution/results use a mutex. | Use the narrower internals description. |

The Tutorial's minimum-bounded counter separately loads, checks, and performs `fetch_sub`. These do not form an atomic check-and-update, so concurrent decrements can violate the minimum. This is an inference from the example. Use a compare-and-update operation or lock when adopting that invariant, with a concurrent boundary test. Its async persistence snippet also uses Tokio I/O without establishing the runtime; apply the Async runtime guidance before integrating it.
