---
name: typescript-craft
description: "Write, typecheck, audit TypeScript, Node.js, Browser DOM, WebAssembly/Worker/OPFS apps: strict boundary parsing, prototype-pollution/ReDoS/async/crypto safety, Worker-hosted Wasm interop, focus/IME-preserving DOM updates."
---

# TypeScript Craft

Refs: [Wasm/Worker/OPFS, DOM harnesses & JS/TS sharp edges](references/wasm-dom-harnesses-and-sharp-edges.md) | [Browser layout & rendering pipeline](references/layout-and-rendering-pipeline.md). Companions: `first-principles-axiomatic-design`, `implementation-craft`, `ffi-craft`, `xunit-test-patterns`, `multi-surface-ui-verification`, `change-review`, `defensive-code-assessment`, `text-shaping-and-i18n-craft`, `gpu-rendering-craft`.

## 1. Strict Types, Boundary Parsing & Coercion Traps

- **Compiler & CI gate**: `"strict": true`, `"noUncheckedIndexedAccess": true`, `"exactOptionalPropertyTypes": true`, `"useUnknownInCatchVariables": true`. Gate generated stubs, RPC transcripts, and JSON fixtures with `tsc --noEmit` (`0` diff on re-codegen). For `@ts-expect-error`, removal must expose only the intended diagnostic; a valid counterpart must compile without it and flag it as unused with it.
- **Parse `unknown` at boundaries**: validate JSON, DOM, `postMessage`, and FFI/Wasm inputs at runtime into discriminated unions (`switch` + `assertNever`). Ban `any`, unvalidated `as T`, `x!`, and unchecked `x is T` predicates.
- **Coercion & precision**: `===`/`!==` only; `parseInt(s, 10)`; numeric `.toSorted((a, b) => a - b)` (default `.sort()` mutates and sorts numbers as UTF-16 strings); arrow/bound callbacks (`this` safety); wire >`2^53 - 1` (`Number.MAX_SAFE_INTEGER`) 64-bit IDs/amounts as strings → `bigint` before `JSON.parse` rounds low bits.

## 2. Security, Async & Crypto Sharp Edges

- **Prototype pollution & dynamic code**: never merge or assign untrusted keys on `{}` (`__proto__`, `constructor`, `prototype`) or check membership with `key in obj` (walks `Object.prototype`). Use `Map`, `Object.create(null)`, and `Object.hasOwn` while rejecting dangerous keys. Ban `eval`, `new Function`, and string `setTimeout`/`setInterval`.
- **ReDoS & promises**: ban nested/ambiguous regex quantifiers (`(a+)+`, `(a|aa)+`) on user input. Enforce `no-floating-promises` (**always** `await` async auth/ACL guards before state mutations); use `Promise.all` + `AbortSignal`.
- **Crypto**: verify MACs/signatures via byte-length check + `crypto.timingSafeEqual(a, b)` (never `==`/`===`, without leaking secret length); use `crypto.getRandomValues` / `randomBytes` (never `Math.random()`).

## 3. Only on Wasm, Worker or OPFS paths

- **Worker GC retention & Blob URLs**: run Emscripten/Asyncify/pthread Wasm in a dedicated `Worker` (`createModule({ mainScriptUrlOrBlob: moduleUrl })` so pthread sub-workers resolve outside `blob:`). **Keep a strong reference to `Worker` on the page** (terminating on `pagehide`)—otherwise browser GC collects unreferenced Workers mid-await during OPFS prefill or `createModule`!
- **Emitted Wasm/JS/worker integrity & heap marshaling**: preserve compiler-emitted `.mjs`, `.worker.js`, and `.wasm` **byte-for-byte**—package them intact side by side with SHA-256 parity and never rewrite compiler-emitted module or pthread-loader output. For cross-language ABI contracts, compose with `ffi-craft`; normalize `null`/`undefined`/`""` and `0|1`/`boolean` in one adapter, copy Wasm memory slices synchronously before calls return (zero retained borrowed heap views across ticks), decode UTF-16 `Uint16Array` (`ptr >>> 1`) in **bounded chunks** (e.g., `4096` units—unchunked `String.fromCharCode(...slice)` overflows the JS stack; copy `SharedArrayBuffer` views before `TextDecoder.decode`).
- **COOP/COEP & OPFS containment**: serve threaded/`SharedArrayBuffer` Wasm with `Cross-Origin-Opener-Policy: same-origin`, `Cross-Origin-Embedder-Policy: require-corp`, and `Cache-Control: no-store`. Reject OPFS paths containing empty segments, `\0`, `\`, `.`, `..`, or leading `/`; verify `realpath` stays inside `rootFolder`; and prune ancestor directories so `/OPFS` manifests list only files + empty leaf folders.

## 4. DOM Reconciliation, Layout/Compositor Pipeline & Browser Harnesses

- **Focus, IME & BiDi preservation**: reconcile DOM attributes/children in place and **preserve active/focused input subtrees** (replacing nodes mid-edit drops focus/caret and aborts CJK/IME composition); guard `Enter`/`Escape`/`Arrow` keyhandlers with `if (e.isComposing || e.keyCode === 229) return;`, isolate dynamic user strings in `<bdi>` / `unicode-bidi: isolate` (`text-shaping-and-i18n-craft`), and follow `gpu-rendering-craft` on WebGPU canvases; batch log/Worker appends via chunked `DocumentFragment` flushes.
- **Layout, compositor & HiDPI canvas**: batch all layout reads (`getBoundingClientRect`, `offsetWidth`) before DOM writes per frame to prevent forced synchronous reflow; animate `transform`/`opacity` on the compositor (avoid blanket `will-change` VRAM bloat); use passive `wheel`/`touch*` observers; for intentional cancellation prefer `touch-action` where applicable, otherwise use `{ passive: false }` at the owner and test a cancelable event; add `min-width: 0` / `min-height: 0` on shrinking flex/grid children; watch `transform`/`filter`/`contain` creating unintended `position: fixed` containing blocks; and size `<canvas>` backing stores via `devicePixelContentBoxSize` / `devicePixelRatio` ([references/layout-and-rendering-pipeline.md](references/layout-and-rendering-pipeline.md)).
- **Image sizing & Playwright**: attach `onload`/`onerror` to a **fresh `new Image()` before setting `.src`** (cached/data URLs can fire synchronously or skip re-fire on reused elements). Serve static builds from exact `dist` root, attach `dialog`/`console`/`pageerror`/idle listeners **before** `page.goto()`, wait on causal idle + semantic DOM state (zero `sleep`s), re-query handles after renderer swaps, and note Playwright WebKit != installed macOS Safari check.
