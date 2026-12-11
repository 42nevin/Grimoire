# Documentation Discrepancies (Observed 2026-09-08)

Verify against pinned `boltffi --help`, crate source, or a minimal consumer build:
- **Build script**: `Installation`/`Quick Start` add `boltffi::build::generate()`, `Getting Started`/`Tutorial` omit it → check pinned version first.
- **CLI target names**: `Quick Start` shows `pack ios`, `Packaging` uses `apple` → check `boltffi --help`.
- **Crate types**: intro uses `staticlib`, C#/Python require `cdylib` → keep per-target types.
- **Class `&mut self`**: `Types` shows class `&mut self`, `Classes` rejects it → use `&self` + interior sync on `#[export] impl`.
- **String errors & callback traits**: `Errors` allows `Result<T, String|&'static str>` alongside `#[error]`; `Callbacks` allows `Box`/`Arc<dyn ExportedTrait>` despite general `dyn` ban.
- **Stream subscribers**: `Streaming` example clones one `Arc<EventSubscription>` (shares buffer) → use `StreamProducer::subscribe()` per consumer.
- **Java `--no-build` / WASM init / Catalyst / Async lock**: Java rejects `--no-build`; inspect generated WASM `init` vs `initialized`; macOS slices never imply Catalyst; async execution/result uses a mutex (not purely lock-free); Tutorial counter needs atomic CAS/lock and explicit Tokio runtime for Tokio I/O.
