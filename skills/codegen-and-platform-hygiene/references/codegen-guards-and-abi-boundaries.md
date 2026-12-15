# Codegen, Multi-Target Guard, and ABI Boundary Patterns

On-demand lookup for `codegen-and-platform-hygiene`.

## 1. Artifact Ownership & Verification Matrix

| Artifact Class | Canonical Owner | Required Verification | Forbidden Shortcut |
| --- | --- | --- | --- |
| **Vendored / Imported Snapshot** (`Import/`, `vendor/`, amalgamations) | Upstream library repo & release pipeline | Fix upstream -> regenerate release -> import -> build & test downstream consumer | Hand-patching downstream `Import/` copies or re-fixing before checking stale imports |
| **Code / Schema / RPC Generator** | Generator source + schema/AST input (acyclic before runtime) | Invalidate untracked resource caches -> repeated no-change `0`-diff loop -> downstream `tsc --noEmit` / live RPC run + negative-control resource | Trusting generator exit `0` alone or letting generator compile depend on generated runtime packages |
| **Generated Serializer + Parser** | Shared schema / grammar definition | `writer -> public parser -> writer` preserves values; match golden bytes unless the contract explicitly permits alternate encodings. Reject malformed input per branch (CRLF normalization only at golden reader) | Asserting happy-path generation without round-trip or negative branch coverage |
| **Tracked Build Manifest** (`makefile`, project inventory) | Project manifest generator | Identical tracked output across native/simulated hosts; `-MMD -MP` `.d` files untracked; inactive target files compile cleanly under positive guards | Embedding host `clang -MM` paths in tracked makefiles or editing generated build files directly |
| **Staged / Packaged Bundle** (Wasm + JS workers, release zip) | Packaging script over single shared inventory | Upfront validation of every source artifact (including last item) before writing; SHA-256 byte identity of compiler-emitted `.mjs`/`.worker.js`/`.wasm` | Partial writes on mid-bundle failure or wrapping/rewriting compiler-emitted pthread loaders |

## 2. Multi-Target Selection & Cross-Language ABI Rules

- **Positive target guards**: select each supported compiler/OS/Wasm axis explicitly (`#if defined(TARGET_MSVC)` / `#elif defined(TARGET_WASM)` / `#elif defined(TARGET_GCC)` with `#if defined(TARGET_APPLE)` refining POSIX) and end with `#error Unsupported target`. Remove vacuous guards enumerating all supported targets; guard backend-only `#include`s, factories, and static registrations together while keeping portable base declarations outside.
- **Exception & string seam (`fn` vs `wasm_fn` / `ffi_fn`)**:
  - Keep domain APIs in idiomatic native types; keep ABI/Embind/JS marshaling adapters private to the boundary wrapper.
  - Catch all native exceptions/panics inside the `wasm_`/`ffi_` export wrapper and catch all host/JS throws inside imported helper shims, translating both directions into explicit error codes/results.
  - Honor explicit byte/code-unit lengths (distinguishing UTF-32 scalars, UTF-16 code units, and UTF-8 bytes), preserve embedded NULs and `undefined`/`null` (absent) vs `""` (present empty), copy borrowed buffers synchronously before returning, and pin worker-owned handles/callbacks to their owning worker thread (retaining strong `Worker` references across async startup/GC).
- **Cross-target bug localization**: contrast passing vs failing platforms to isolate provider vs shared-core faults; keep target-specific ABI/layout workarounds behind positive guards so native layouts cannot shift silently, and never weaken bounded cross-platform waits into unbounded `join()`s.
