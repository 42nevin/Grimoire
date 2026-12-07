# Exported API Design

Reviewed 2026-09-08 ([Types](https://www.boltffi.dev/docs/types), [Records](https://www.boltffi.dev/docs/records), [Classes](https://www.boltffi.dev/docs/classes), [Functions](https://www.boltffi.dev/docs/functions), [Constants](https://www.boltffi.dev/docs/constants), [Errors](https://www.boltffi.dev/docs/errors), [Custom Types](https://www.boltffi.dev/docs/custom-types)).

## Values vs Retained Objects
| Intent | Rust surface | Consumer behavior |
| --- | --- | --- |
| Copied value | `#[data]` struct/enum | Receives value copy |
| Value methods/ctors | `#[data(impl)] impl T` | Copies value across boundary (`&mut self` mutates in Swift, returns updated copy in Kotlin/Java/C#/TS—retain return value) |
| Retained stateful object | `#[export] impl T` | Wrapper references same Rust object (`Send + Sync`, `&self` + synchronized interior mutability; `Arc` alone ≠ thread-safe) |
| Free function | `#[export] pub fn` | Target-adapted signature/naming |
| Structured failure | `#[error]` struct/enum | Native error / typed exception wrapper |

- Primitive-only records use the fast path; strings/collections encode/allocate. Prefer retained classes for identity/stateful ops; `#[export(single_threaded)]` disables checks without serializing or main-thread dispatching.

## Signatures, Defaults & Built-In Mappings
- Inputs: `&str` or slices (borrowing in Rust does not guarantee zero-copy in foreign languages). Outputs: owned `String`/`Vec<T>`.
- `Option<T>` = nullable, `Result<T, E>` = fallible. Nested `Vec` supported; generic exported functions/records are unsupported (expose concrete types). Represent sets as `Vec`; keep raw pointers/non-static lifetimes internal. (`#[skip]` omits a class method; inspect generated constructor names rather than guessing `new`/`create`.)
- `#[boltffi::default(...)]` supports bools, numbers, strings, enum variants, `None` (optional fields default to null/nil); constructor convenience only, not persistence migration.
- **Target mappings** (verify exact language tab):
  - Bytes: Swift `Data`, Kotlin `ByteArray`, Java/C# `byte[]`, TS `Uint8Array`.
  - `Duration`: Swift `TimeInterval` (sec), Python `float` (sec), Java/Kotlin `java.time.Duration`, TS `{secs, nanos}`, C# `long` (verify unit in generated code).
  - `SystemTime`: Swift/TS Date, Java/Kotlin `Instant`, Python epoch secs (confirm precision/pre-epoch).
  - UUID/URL: native type vs string is a separate config decision from custom conversions.

## Errors, Custom Conversions & Constants
- `Result<T, String>` / `Result<T, &'static str>` work without `#[error]`. Structured `#[error]` generates nested Java exception wrappers and typed C# wrappers (`BoltException` for string errors)—catch the wrapper.
- External crate type: `custom_type!` (unique name, `remote`, `repr`, `into_ffi(&self)`, `try_from_ffi`). Local type: `#[custom_ffi] impl CustomFfiConvertible` (`FfiRepr`, `Error`, `into_ffi`, `try_from_ffi`). Composes in `Vec`/`Option`/`Result`; prefer exact reprs (e.g., decimal string over float). **Failed `try_from_ffi` panics**—validate untrusted input in exported `Result` functions instead.
- Constants: global `#[export]`, associated inside `#[data(impl)]`/`#[export] impl` (`Self` supported). Non-literal expressions may emit native accessors requiring library load; data constant types must be valid return types.
