# Official Documentation Map

All 19 pages reviewed 2026-09-08 (`/docs/` → Overview; Installation, Quick Start, and Async Internals are omitted from the main sidebar).

| Page | Read when |
| --- | --- |
| [Overview](https://www.boltffi.dev/docs/overview) | Architecture and target scope |
| [Getting Started](https://www.boltffi.dev/docs/getting-started) | End-to-end first consumer call |
| [Installation](https://www.boltffi.dev/docs/installation) | CLI/toolchains and build script setup |
| [Quick Start](https://www.boltffi.dev/docs/quick-start) | Intro sequence (check discrepancies) |
| [Tutorial](https://www.boltffi.dev/docs/tutorial) | Stateful counter, errors, async persistence |
| [Types](https://www.boltffi.dev/docs/types) | Scalar, collection, nullable, built-in mappings |
| [Records](https://www.boltffi.dev/docs/records) | Copied `#[data]` structs/enums, defaults, methods |
| [Classes](https://www.boltffi.dev/docs/classes) | Retained resources, sync, lifetimes |
| [Functions](https://www.boltffi.dev/docs/functions) | Exported functions & sync closures |
| [Constants](https://www.boltffi.dev/docs/constants) | Global and associated immutable values |
| [Async](https://www.boltffi.dev/docs/async) | Runtime-dependent I/O and cancellation |
| [Callbacks & Traits](https://www.boltffi.dev/docs/callbacks) | Foreign trait impls, ownership, async traits |
| [Streaming](https://www.boltffi.dev/docs/streaming) | Subscriptions, modes, buffers, termination |
| [Errors](https://www.boltffi.dev/docs/errors) | String vs `#[error]` and consumer wrappers |
| [Custom Types](https://www.boltffi.dev/docs/custom-types) | Conversions and validation boundaries |
| [Packaging](https://www.boltffi.dev/docs/packaging) | Platform artifact assembly |
| [Configuration](https://www.boltffi.dev/docs/configuration) | Names, overlays, matrices, layouts |
| [Experimental](https://www.boltffi.dev/docs/experimental) | KMP, Dart, TS stream flags, limits |
| [Async Internals](https://www.boltffi.dev/docs/async-internals) | Continuation polling and cleanup debugging |

- **Retrieval**: pages offer plain `.md` links (e.g., [overview.md](https://www.boltffi.dev/docs/overview.md), [classes.md](https://www.boltffi.dev/docs/classes.md)); select the exact language tab (don't assume Swift matches other targets). Fallback if fetch fails: browser or [docs source](https://github.com/boltffi/boltffi/tree/main/docs/src/content/docs) at matching tag (never report failed fetches as read).
- **Normative version refs**: [BOLTFFI_TOML_SPEC.md](https://github.com/boltffi/boltffi/blob/main/BOLTFFI_TOML_SPEC.md), [docs.rs/boltffi](https://docs.rs/boltffi/latest/boltffi/), [releases](https://github.com/boltffi/boltffi/releases), and [documentation discrepancies](documentation-discrepancies.md).
