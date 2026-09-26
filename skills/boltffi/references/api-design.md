# Exported API design

Sources: [Types](https://www.boltffi.dev/docs/types), [Records](https://www.boltffi.dev/docs/records), [Classes](https://www.boltffi.dev/docs/classes), [Functions](https://www.boltffi.dev/docs/functions), [Constants](https://www.boltffi.dev/docs/constants), [Errors](https://www.boltffi.dev/docs/errors), and [Custom Types](https://www.boltffi.dev/docs/custom-types). Reviewed 2026-09-08; check the project's version before applying exact syntax.

## Values versus retained objects

| Intent | Rust surface | Consumer behavior |
| --- | --- | --- |
| Transfer a value | `#[data]` struct or enum | Receives its own value copy |
| Attach value methods/constructors | `#[data(impl)] impl Type` | Calls copy the value across the boundary |
| Retain state or a resource | `#[export] impl Type` | Wrapper references the same Rust object |
| Expose a free function | `#[export] pub fn ...` | Signature and naming adapt to the target |
| Declare a structured failure | `#[error]` struct or enum | Native error or exception wrapper |

Primitive-only records use the fast path; strings and collections require encoding/allocation. Large record instance methods still transfer the record, and mutation transfers it in both directions. Prefer a retained class when identity and repeated stateful operations are the actual contract. Measure representative workloads before adopting benchmark claims from Overview.

Record mutation and class mutation have different rules. A record's `#[data(impl)]` method may use `&mut self`: Swift reassigns `self` through a mutating method, while Kotlin, Java, C#, and TypeScript return an updated copy. Inspect the generated signature and retain that return value. Default exported classes instead require `Send + Sync` and shared-reference methods. Use synchronized interior mutation; `Arc` alone does not make the contents thread-safe. Single-threaded mode requires the application to enforce access constraints.

## Signatures and defaults

Use `&str` or supported slices for inputs and owned `String`/`Vec<T>` for outputs. A Rust borrow at the input does not promise that the foreign language avoids copying. Verify support before exposing borrowed returns or lifetimes; the Functions page prescribes owned returns.

`Option<T>` expresses absence. `Result<T, E>` expresses failure. Nested vectors are documented, but generic exported functions and generic records are not; expose concrete types. Raw pointers and non-static borrowed lifetimes should stay behind a safe boundary. The Types page suggests representing sets as vectors. Do not generalize its warning about arbitrary trait objects to exported callback traits; those have a dedicated supported path.

Field defaults use `#[boltffi::default(...)]`. Documented values include booleans, numbers, strings, enum variants, and `None`. Optional record fields default to the target's null/nil form when no explicit default is given. These are constructor conveniences; do not mistake them for migration logic for previously persisted data.

`#[skip]` excludes a method from an exported class impl. Constructor naming differs between records, classes, languages, and configured factory styles. Inspect the generated API before writing consumer calls instead of guessing `new`, `create`, or a Swift initializer label.

## Built-in mappings

Select the requested language tab in Types when exact spelling matters. Do not assume a Rust type has the same representation across every backend.

- Byte buffers have specialized mappings: Swift `Data`, Kotlin `ByteArray`, Java/C# `byte[]`, and TypeScript `Uint8Array`.
- `Duration` maps to seconds as Swift `TimeInterval` and Python `float`, Java/Kotlin `java.time.Duration`, and a TypeScript seconds/nanoseconds object. The page describes C# as `long`; verify its unit in generated code before converting.
- `SystemTime` maps to Swift/TypeScript date objects, Java/Kotlin `Instant`, and Python epoch seconds. Confirm precision and pre-epoch behavior required by the application.
- UUID/URL mappings can be native target types or strings. A custom conversion and a target-native type mapping are separate configuration decisions.

## Errors and custom conversions

`Result<T, String>` and `Result<T, &'static str>` are supported without an `#[error]` type. Structured errors use `#[error]` on a struct or enum. Java exposes nested exception wrappers; C# uses `BoltException` for string failures and typed exception wrappers for structured errors. Catch the generated wrapper rather than assuming the error value itself inherits the platform exception class. Async results follow the same conversion model.

Use `custom_type!` for an external crate's type, with a unique mapping name, `remote`, supported `repr`, `into_ffi`, and `try_from_ffi`. `into_ffi` receives a reference. For an owned local type, implement `CustomFfiConvertible` with `FfiRepr`, `Error`, `into_ffi`, and `try_from_ffi`, then mark the impl `#[custom_ffi]`. The macro avoids trying to implement an external trait directly for another crate's type.

Conversions compose inside vectors, options, and results. Choose an exact representation for the domain, such as a decimal string rather than a floating-point approximation. The Custom Types page says failed `try_from_ffi` conversion panics. For ordinary invalid user input, accept a primitive/record and validate in an exported function returning `Result`; do not rely on conversion failure becoming a recoverable typed error. Check the actual version's failure behavior if this boundary matters.

## Constants

Global public constants use `#[export]`. Associated public constants belong inside the owner's `#[data(impl)]` or `#[export]` impl and do not need another attribute. `Self` is supported. Primitive literals can appear directly in generated source, while expressions or data construction can use native accessors; do not assume every exported constant is a target-language compile-time constant or is available without loading the library. A data constant's type must be supported as a return value on the chosen target.
