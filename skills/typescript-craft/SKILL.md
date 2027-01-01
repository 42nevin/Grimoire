---
name: typescript-craft
description: "Write, typecheck, audit TypeScript, Node.js, Browser DOM, WebAssembly/Worker/OPFS apps: strict boundary parsing, prototype-pollution/ReDoS/async/crypto safety, Worker-hosted Wasm interop, focus/IME-preserving DOM updates."
---

# TypeScript Craft

Refs: [Wasm/Worker/OPFS, DOM harnesses & JS/TS sharp edges](references/wasm-dom-harnesses-and-sharp-edges.md) | [Browser layout & rendering pipeline](references/layout-and-rendering-pipeline.md). Companions: `first-principles-axiomatic-design`, `implementation-craft`, `ffi-craft`, `verification-craft`, `multi-surface-ui-verification`, `change-review`, `defensive-code-assessment`, `text-shaping-and-i18n-craft`, `gpu-rendering-craft`.

## 1. Strict Types, Boundary Parsing & Coercion Traps

- **Compiler & CI gate**: `"strict": true`, `"noUncheckedIndexedAccess": true`, `"exactOptionalPropertyTypes": true`, `"useUnknownInCatchVariables": true`. Gate generated stubs, RPC transcripts, and JSON fixtures with `tsc --noEmit` (`0` diff on re-codegen). For `@ts-expect-error`, removal must expose only the intended diagnostic; a valid counterpart must compile without it and flag it unused with it.
- **Parse `unknown` at boundaries**: validate JSON, DOM, `postMessage`, and FFI/Wasm inputs at runtime into discriminated unions (`switch` + `assertNever`). Ban `any`, unvalidated `as T`, `x!`, and unchecked `x is T` predicates (allow `as const`/`satisfies` and `JSON.parse(...) as unknown` + runtime schema). Check `.ts`/`.mts`/`.cts`/`.tsx` on demand via `ast-grep scan --rule skills/typescript-craft/assets/sg-rules.yml <target>` ([assets/sg-rules.yml](assets/sg-rules.yml)) (`JSON.parse(...) as T`, unchecked predicates, dynamic `for..in` assign, radix-less `parseInt`; warning hits exit `0`—inspect stdout/JSON; if `ast-grep` is unavailable, report unavailable—never claim clean).
- **Coercion & precision**: `===`/`!==` only; `parseInt(s, 10)`; numeric `.toSorted((a, b) => a - b)` (default `.sort()` mutates and sorts UTF-16 strings); arrow/bound callbacks; wire >`2^53 - 1` (`Number.MAX_SAFE_INTEGER`) 64-bit IDs/amounts as strings → `bigint` before `JSON.parse` rounds low bits.

## 2. Security, Async & Crypto Sharp Edges

- **Prototype pollution & dynamic code**: never merge/assign untrusted keys on `{}` (`__proto__`, `constructor`, `prototype`) or test membership with `key in obj`. Use `Map`, `Object.create(null)`, and `Object.hasOwn` with key validation. Ban `eval`, `new Function`, and string `setTimeout`/`setInterval`.
- **ReDoS & promises**: ban nested/ambiguous regex quantifiers (`(a+)+`, `(a|aa)+`) on user input. Enforce `no-floating-promises` (**always** `await` async auth/ACL guards before mutations); use `Promise.all` + `AbortSignal`.
- **Crypto**: verify MACs/signatures via byte-length check + `crypto.timingSafeEqual(a, b)` (never `==`/`===`, without leaking secret length); use `crypto.getRandomValues` / `randomBytes` (never `Math.random()`).

## 3. Only on Wasm, Worker or OPFS paths

- **Worker GC retention & Blob URLs**: run Emscripten/Asyncify/pthread Wasm in a dedicated `Worker` (`createModule({ mainScriptUrlOrBlob: moduleUrl })` so pthread sub-workers resolve outside `blob:`). **Keep a strong reference to `Worker` on the page** (terminating on `pagehide`)—otherwise GC collects unreferenced Workers mid-await during OPFS prefill or `createModule`.
- **Emitted Wasm/JS/worker integrity & heap marshaling**: preserve compiler-emitted `.mjs`, `.worker.js`, and `.wasm` **byte-for-byte** (SHA-256 parity; never rewrite emitted pthread loaders). Compose with `ffi-craft`; normalize `null`/`undefined`/`""` and `0|1`/`boolean` in one adapter, copy Wasm memory slices synchronously before return, decode UTF-16 `Uint16Array` (`ptr >>> 1`) in **bounded chunks** (`4096` units—unchunked `String.fromCharCode(...slice)` overflows the stack; copy `SharedArrayBuffer` views before `TextDecoder.decode`).
- **COOP/COEP & OPFS containment**: serve threaded/`SharedArrayBuffer` Wasm with `Cross-Origin-Opener-Policy: same-origin`, `Cross-Origin-Embedder-Policy: require-corp`, and `Cache-Control: no-store`. Reject OPFS paths with empty segments, `\0`, `\`, `.`, `..`, or leading `/`; verify `realpath` stays inside `rootFolder`; prune ancestor dirs so `/OPFS` manifests list only files + empty leaf folders.

## 4. DOM Reconciliation, Layout/Compositor Pipeline & Browser Harnesses

- **Focus, IME & BiDi preservation**: reconcile DOM in place and **preserve active/focused input subtrees** (replacing nodes aborts CJK/IME composition); guard `Enter`/`Escape`/`Arrow` handlers with `if (e.isComposing || e.keyCode === 229) return;`, isolate dynamic strings in `<bdi>` / `unicode-bidi: isolate` (`text-shaping-and-i18n-craft`), follow `gpu-rendering-craft` on WebGPU canvases, and batch log/Worker appends via `DocumentFragment`.
- **Layout, compositor & HiDPI canvas**: batch layout reads (`getBoundingClientRect`, `offsetWidth`) before DOM writes to prevent forced reflow; animate `transform`/`opacity` (avoid blanket `will-change`); use passive `wheel`/`touch*` observers (prefer `touch-action`, else `{ passive: false }` at owner with cancelable-event test); add `min-width: 0`/`min-height: 0` on shrinking flex/grid children; watch `transform`/`filter`/`contain` creating `position: fixed` containing blocks; size `<canvas>` via `devicePixelContentBoxSize`/`devicePixelRatio` ([references/layout-and-rendering-pipeline.md](references/layout-and-rendering-pipeline.md)).
- **Image sizing & Playwright**: attach `onload`/`onerror` to a **fresh `new Image()` before setting `.src`**. Serve static builds from exact `dist` root, attach `dialog`/`console`/`pageerror`/idle listeners **before** `page.goto()`, wait on causal idle + semantic DOM state (zero `sleep`s), re-query handles after renderer swaps, and note Playwright WebKit != installed macOS Safari.
