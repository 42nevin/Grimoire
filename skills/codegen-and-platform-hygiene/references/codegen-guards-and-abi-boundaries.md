# Codegen, Multi-Target Guard & ABI Boundary Patterns

## 1. Artifact Ownership & Verification Matrix

| Artifact Class | Canonical Owner | Required Verification | Forbidden Shortcut |
| --- | --- | --- | --- |
| **Vendored Snapshot** (`Import/`, `vendor/`, amalgamations) | Upstream library repo & release pipeline | Fix upstream → regenerate release → import → build & test downstream consumer | Hand-patching `Import/` or re-patching before diffing stale imports |
| **Code / Schema / RPC Generator** | Generator source + schema/AST input (acyclic pre-runtime) | Bust untracked caches → repeated `0`-diff loop → downstream `tsc --noEmit` / live RPC + negative control | Trusting generator `exit 0` or depending on generated runtime to compile generator |
| **Generated Serializer / IPC Traits** | Shared schema + centralized typemap (`StructTraits`) | `writer -> public parser -> writer` round-trip + malformed-wire rejection pre-dispatch + golden byte parity | Unindexed `FromWire` shims, dead `NOTREACHED()` cross-priv stubs, manual `kCount` sentinels |
| **Tracked Build Manifest** (`makefile`, inventory) | Manifest generator | Identical tracked output across hosts; `-MMD -MP` `.d` untracked; inactive targets compile under positive guards | Host `clang -MM` paths in tracked makefiles or hand-editing generated manifests |
| **Packaged Bundle** (Wasm/JS workers, release zip) | Packaging script over single inventory | Validate all source artifacts (incl. last) before writing; SHA-256 parity on `.mjs`/`.worker.js`/`.wasm` | Partial writes on mid-bundle error or rewriting compiler pthread loaders |

## 2. Positive Guards & Cross-Language ABI Seam

- **Positive target & IDL guards**: select `TARGET_MSVC` / `TARGET_WASM` / `TARGET_GCC` (`TARGET_APPLE` refining POSIX) ending with `#error Unsupported target`. Gate platform-only RPC methods in schema (`[EnableIf=...]`) instead of `NOTREACHED()` stubs; drop vacuous all-target guards and group backend `#include`s/factories/registrations inside one positive guard.
- **`fn` vs `wasm_fn`/`ffi_fn` firewall**: keep internal APIs in native types + checked spans (`// SAFETY:` on remaining `unsafe`/`UNSAFE_BUFFERS`, RAII deleters on C handles). Catch native exceptions/panics in `wasm_`/`ffi_` exports and catch JS/host throws in imported shims → structured status/error codes. Marshal explicit UTF-32/UTF-16/UTF-8 unit lengths (preserving embedded NULs and `null`/`undefined` vs `""`), `{}`-zero wire struct padding, copy borrowed/shared-memory buffers before return/parse, and retain strong `Worker` refs across async init.
- **Cross-target localization**: diff passing vs failing platforms to separate provider vs core bugs; keep ABI layout workarounds behind positive guards and preserve bounded waits.
