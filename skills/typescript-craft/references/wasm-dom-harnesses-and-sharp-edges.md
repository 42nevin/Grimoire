# Wasm/Worker/OPFS Interop, DOM Harnesses & JS/TS Sharp Edges

## 1. JS/TS Defect & Fix Matrix

| Defect | Failure Mode | Fix |
| --- | --- | --- |
| `data as T` / `x!` / unchecked `x is T` | Zero runtime check; auth/type bypass on bad JSON | Runtime schema/field parse from `unknown` |
| `merge(dst, raw)` / `obj[k] = v` / `k in obj` | `__proto__`/`constructor` pollutes `Object.prototype`; `in` hits `toString` | `Map` or `Object.create(null)` + `Object.hasOwn` + key blocklist |
| `==` / `parseInt(s)` / `arr.sort()` | `"" == 0`, `[] == false`; radix drift; mutating UTF-16 sort (`10 < 2`) | `===`, `parseInt(s, 10)`, `arr.toSorted((a, b) => a - b)` |
| `JSON.parse('{"id":9007199254740993}')` | `number` rounds integers > `2^53 - 1` | Wire 64-bit values as string → `BigInt` |
| Unawaited `checkAcl(req); mutate();` | Mutation runs before async guard rejects | `no-floating-promises`; `await` every guard first |
| `/(a+)+/` on user input | Event-loop freeze (ReDoS) | Linear regex, input cap, or RE2 |
| `sig === expected` / `Math.random()` | Timing leak; predictable xorshift128+ | Byte-length check + `crypto.timingSafeEqual`; `getRandomValues`/`randomBytes` |

## 2. Worker-Hosted Wasm & OPFS Patterns

1. **Anti-GC Worker retention + `mainScriptUrlOrBlob`**:
   Browsers can GC a local `new Worker(blobUrl)` while it awaits `fetch("/OPFS")`, `navigator.storage.getDirectory()`, or `createModule(...)`. Retain `worker` strongly (`window.addEventListener("pagehide", () => worker.terminate(), { once: true })`, `onmessage`/`onerror`), `postMessage(moduleHttpUrl)`, then `URL.revokeObjectURL(blobUrl)`. Inside Blob workers, pass `mainScriptUrlOrBlob: moduleHttpUrl` to `createModule` so pthread sub-workers resolve `app.mjs`/`app.wasm` over HTTP instead of `blob:`.
2. **Chunked UTF-16 Wasm reads** (avoids `RangeError` stack overflow past ~64 Ki units):
   ```ts
   function readWasmUtf16(heapU16: Uint16Array, bytePtr: number, units: number): string {
     const begin = bytePtr >>> 1;
     let out = "";
     for (let i = 0; i < units; i += 4096)
       out += String.fromCharCode(...heapU16.subarray(begin + i, begin + Math.min(i + 4096, units)));
     return out;
   }
   ```
3. **OPFS path & manifest rules**: reject non-string/empty paths, `\`, `\0`, and empty/`.`/`..` `/` segments; verify `await realpath(resolve(root, rel))` stays inside `root` (`!relOut.startsWith("..") && !isAbsolute(relOut)`); remove every ancestor of any file/dir from `folders` (and fail closed on file/folder collisions) so `/OPFS` emits only `files` + empty leaf `folders`.
4. **Compiler-emitted module & worker byte parity**: treat compiler-emitted `.mjs`, `.worker.js`, and `.wasm` as immutable build outputs—package them side by side intact, verify SHA-256 byte identity between build and packaged bundle, and never hand-rewrite or post-patch emitted pthread loaders.

## 3. DOM Preservation, Image Probing & Split Harnesses

- **IME/focus-safe updates**: mutate existing DOM nodes in place whenever focus or an active `<input>`/`<textarea>`/`contenteditable` is inside the subtree (node replacement aborts `compositionstart`/`compositionupdate` IME state).
- **Image probing**: instantiate `const img = new Image()`, bind `onload`/`onerror` **before** `img.src = url` so synchronous cache/data-URI hits never miss.
- **Split host + browser harnesses**: verify backend readiness markers on stdout/control port before `page.goto()`; test tab takeover, disconnect diagnostics, and clean `!Exit`/EOF shutdown (`SIGKILL` masks leaked stdio child processes) in separate fresh runs.
