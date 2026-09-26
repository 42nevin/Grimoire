# Official documentation map

All 19 pages below were visited and read through Chrome on 2026-09-08. `/docs/` redirects to Overview. The inventory includes sidebar, body, and previous/next links; Installation, Quick Start, and Async Internals are absent from the main sidebar. This is authored task guidance, not an offline mirror or pinned release manual.

| Page | Read when |
| --- | --- |
| [Overview](https://www.boltffi.dev/docs/overview) | Establishing the model and target scope |
| [Getting Started](https://www.boltffi.dev/docs/getting-started) | Connecting setup to a first consumer call |
| [Installation](https://www.boltffi.dev/docs/installation) | Installing CLI/toolchains or checking build integration |
| [Quick Start](https://www.boltffi.dev/docs/quick-start) | Understanding the introductory sequence; check discrepancies before copying |
| [Tutorial](https://www.boltffi.dev/docs/tutorial) | Following a stateful counter through errors and async persistence |
| [Types](https://www.boltffi.dev/docs/types) | Choosing scalar, collection, nullable, and built-in custom mappings |
| [Records](https://www.boltffi.dev/docs/records) | Designing copied data, defaults, enums, and value methods |
| [Classes](https://www.boltffi.dev/docs/classes) | Retaining resources, constructors, synchronization, and lifetime |
| [Functions](https://www.boltffi.dev/docs/functions) | Exporting parameters/results and synchronous closures |
| [Constants](https://www.boltffi.dev/docs/constants) | Exporting global and associated immutable values |
| [Async](https://www.boltffi.dev/docs/async) | Integrating runtime-dependent I/O and cancellation |
| [Callbacks & Traits](https://www.boltffi.dev/docs/callbacks) | Foreign implementations, ownership, and async callback traits |
| [Streaming](https://www.boltffi.dev/docs/streaming) | Selecting subscriptions, modes, buffers, and termination |
| [Errors](https://www.boltffi.dev/docs/errors) | String versus structured errors and consumer wrappers |
| [Custom Types](https://www.boltffi.dev/docs/custom-types) | Conversions and recoverable validation boundaries |
| [Packaging](https://www.boltffi.dev/docs/packaging) | Building and integrating platform artifacts |
| [Configuration](https://www.boltffi.dev/docs/configuration) | Names, overlays, matrices, paths, and layouts |
| [Experimental](https://www.boltffi.dev/docs/experimental) | KMP, Dart, TypeScript stream gates, and support limits |
| [Async Internals](https://www.boltffi.dev/docs/async-internals) | Debugging continuation polling and cleanup |

## Representation and retrieval

Pages expose a Markdown link and Copy for LLM button. Follow their own Markdown link for plain text; observed examples include [overview.md](https://www.boltffi.dev/docs/overview.md) and [classes.md](https://www.boltffi.dev/docs/classes.md). These are representations of the same pages, not extra topics. For exact generated syntax, select the requested language tab rather than assuming the initially visible Swift example describes every backend.

If a fetch tool cannot access the website, try an available browser; Chrome worked during this review. If necessary use the [official documentation source directory](https://github.com/boltffi/boltffi/tree/main/docs/src/content/docs), selecting a matching release tag. Do not describe failed fetches as successfully read pages.

## Version-specific details

Use the [normative TOML specification](https://github.com/boltffi/boltffi/blob/main/BOLTFFI_TOML_SPEC.md) for schema/defaults, [Rust API docs](https://docs.rs/boltffi/latest/boltffi/) with the crate version selected for macros/types, and [official releases](https://github.com/boltffi/boltffi/releases) for changes. Live pages and main can be newer than the project. Read [documentation discrepancies](documentation-discrepancies.md) when examples disagree; verify the disputed behavior needed for the task.
