# Documentation Discrepancies

Live docs conflicts observed 2026-09-08; verify against pinned CLI `--help`, crate source, or a minimal consumer build.

| Topic | Observed conflict | Working rule |
| --- | --- | --- |
| Setup | [Installation](https://www.boltffi.dev/docs/installation)/[Quick Start](https://www.boltffi.dev/docs/quick-start) add `boltffi::build::generate()`; [Getting Started](https://www.boltffi.dev/docs/getting-started)/[Tutorial](https://www.boltffi.dev/docs/tutorial) omit it. | Verify pinned version before adding/removing build script. |
| CLI names | Quick Start uses `build ios`/`pack ios`; [Packaging](https://www.boltffi.dev/docs/packaging) uses `apple`. | Check `boltffi --help`; don't assume aliases. |
| Crate types | General starts with `staticlib`; Getting Started shows both; C#/Python require shared libs. | Select per target (`cdylib` for C#/Python) & preserve existing. |
| Class mutation | [Types](https://www.boltffi.dev/docs/types) shows default class `&mut self`; [Classes](https://www.boltffi.dev/docs/classes) rejects it. | Use `&self` + sync interior mutability on classes (records differ). |
| Errors | [Functions](https://www.boltffi.dev/docs/functions) requires `#[error]`; [Errors](https://www.boltffi.dev/docs/errors) also allows `String`/`&'static str`. | Follow detailed Errors rules. |
| Trait objects | Types rejects trait objects; [Callbacks](https://www.boltffi.dev/docs/callbacks) supports `Box`/`Arc<dyn ExportedTrait>`. | Distinguish arbitrary dyn traits from exported callback traits. |
| Subscribers | [Streaming](https://www.boltffi.dev/docs/streaming) prose says independent subs, example clones one `Arc`. | `Arc::clone` shares buffer; use `StreamProducer::subscribe()`. |
| Java `--no-build` | Packaging example shows `pack java --no-build`, Java section rejects it. | Avoid unless installed CLI proves support. |
| WASM loaders | Packaging describes `initialized` loaders; browser examples use default `init`. | Inspect actual generated exports and await readiness. |
| Bundled dir | [Configuration](https://www.boltffi.dev/docs/configuration) shows `BoltFFI/`, one sentence names `Riff/`. | Inspect generated output; don't create stray dirs. |
| Catalyst | Configuration implies macOS slices grant Catalyst support. | Verify target triple/metadata; never infer Catalyst. |
| Async locking | [Async](https://www.boltffi.dev/docs/async) says lock-free; [Async Internals](https://www.boltffi.dev/docs/async-internals) notes mutex for execution/results. | Rely on narrower internals contract. |

Tutorial caveats: its bounded counter does non-atomic load → check → `fetch_sub` (use CAS/lock + concurrency test); its async persistence snippet uses Tokio I/O without setting up a Tokio runtime.
