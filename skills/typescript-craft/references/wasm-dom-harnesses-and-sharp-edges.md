# WebAssembly/Worker/OPFS Interop, DOM Harnesses, and JS/TS Sharp Edges

Synthesized from `GacUI/.github` (`Coding.md`, `Building.md`, `DebugRemoteProtocolWithGacJS.md`, `Learning_Coding.md`, `wasm-unittest/{app.js,app.html}`) and Trail of Bits (`sharp-edges/references/lang-javascript.md`, `constant-time-analysis/references/javascript.md`).

## 1. JS / TypeScript Defect & Remediation Matrix

| Defect Pattern | Why It Fails | Defensive Fix |
| --- | --- | --- |
| `data as User` / `val!` / lying `x is User` | Compiles cleanly with zero runtime validation; crashes or bypasses authz on malformed JSON | Parse `unknown` at boundary (schema validator or explicit field checks) returning narrow types |
| Recursive `merge(dst, JSON.parse(raw))` or `obj[userKey] = v` | `"__proto__"` or `"constructor.prototype"` pollutes `Object.prototype` across the entire runtime | Use `Map`, `Object.create(null)`, `Object.hasOwn(src, k)`, and reject `__proto__` / `constructor` / `prototype` |
| `if (key in record)` on plain `{}` | Returns `true` for `"toString"`, `"constructor"`, `"valueOf"` | `Object.hasOwn(record, key)` (ES2022+) or `Map.has(key)` |
| `==` / `parseInt(s)` / `nums.sort()` | `"" == 0` and `[] == false` are `true`; missing radix misparses prefixes; `.sort()` mutates & compares UTF-16 strings (`10 < 2`) | `===`, `parseInt(s, 10)` (or full-string numeric check), `nums.toSorted((a, b) => a - b)` |
| `JSON.parse('{"id": 9007199254740993}')` | IEEE-754 `number` silently rounds integers past `2^53 - 1` | Wire 64-bit IDs/amounts as strings (parsed into `BigInt`) |
| Unawaited `validateAsync(req); mutate();` | Validation rejection races with or follows state mutation (`UnhandledPromiseRejection`) | Enable `@typescript-eslint/no-floating-promises`; `await` every guard before side effects |
| `/^(a+)+$/` or `/(a\|aa)+/` on user text | Exponential backtracking freezes Node/Worker event loop (ReDoS) | Linear-time regexes without nested/ambiguous quantifiers, bounded input length, or RE2 |
| `sig === expectedSig` / `Math.random()` | V8 string equality exits early on first mismatch byte; `Math.random()` is non-cryptographic xorshift128+ | Length-check `Buffer`s then `crypto.timingSafeEqual(a, b)`; `crypto.getRandomValues` / `randomBytes` |

## 2. Modularized WebAssembly + Dedicated Worker + OPFS Pattern

1. **Preventing mid-init Worker garbage collection**:
   When a page spawns `const worker = new Worker(workerUrl)` and immediately revokes the Blob URL, browsers can garbage-collect `worker` if its local binding becomes unreachable while the worker is suspended awaiting `fetch("/OPFS")`, `navigator.storage.getDirectory()`, or `createModule(...)`:
   ```ts
   const workerUrl = URL.createObjectURL(new Blob([workerSource], { type: "text/javascript" }));
   const worker = new Worker(workerUrl);
   // Keeps `worker` strongly reachable across async OPFS + Wasm initialization:
   window.addEventListener("pagehide", () => worker.terminate(), { once: true });
   worker.onmessage = ({ data }) => handleWorkerEvent(data);
   worker.onerror = (ev) => { reportFailure(ev.message); worker.terminate(); };
   worker.postMessage(new URL("app.mjs", location.href).href);
   URL.revokeObjectURL(workerUrl);
   ```
   Inside a Blob-backed worker, pass `mainScriptUrlOrBlob: moduleUrl` into Emscripten's `createModule` so pthread sub-workers resolve `app.mjs` / `app.wasm` relative to the real HTTP URL instead of `blob:`.
2. **Chunked UTF-16 linear-memory reads**:
   Never write `String.fromCharCode(...heapU16.subarray(begin, begin + len))` unchunked—strings over ~64 Ki code units throw `RangeError: Maximum call stack size exceeded`:
   ```ts
   function readWasmUtf16(heapU16: Uint16Array, bytePtr: number, codeUnits: number): string {
     const begin = bytePtr >>> 1;
     let out = "";
     for (let off = 0; off < codeUnits; off += 4096) {
       const slice = heapU16.subarray(begin + off, begin + Math.min(off + 4096, codeUnits));
       out += String.fromCharCode(...slice);
     }
     return out;
   }
   ```
3. **OPFS fixture server & manifest containment**:
   - Validate every relative fixture path (`typeof p === "string" && p.length > 0 && !p.includes("\\") && !p.includes("\0") && p.split("/").every(seg => seg !== "" && seg !== "." && seg !== "..")`).
   - Resolve symlinks via `await realpath(resolve(rootDir, relPath))` and verify `relative(rootDir, resolved)` is neither absolute nor `..`-prefixed before reading bytes.
   - Because creating `a/b/file.txt` in OPFS implicitly creates `a` and `a/b`, delete every ancestor of any file or directory from the explicit `folders` set (and fail closed if any path is declared as both a file and a parent folder) so the `/OPFS` JSON manifest lists only `files` + truly empty leaf `folders`.

## 3. DOM Reconciliation, Image Sizing & Split-Process Browser Harnesses

- **Active-subtree preservation**: during virtual-DOM or remote-protocol tree reconciliation, key and mutate existing DOM nodes in place whenever the focused element or an active `<input>`/`<textarea>`/`contenteditable` lives inside the subtree. Replacing the DOM node mid-keystroke cancels browser `compositionstart`/`compositionupdate` IME state and drops focus.
- **Pre-`src` image dimension probing**:
  ```ts
  function measureImage(url: string): Promise<{ width: number; height: number }> {
    return new Promise((resolve, reject) => {
      const img = new Image();
      img.onload = () => resolve({ width: img.naturalWidth, height: img.naturalHeight });
      img.onerror = () => reject(new Error(`Failed to decode image: ${url}`));
      img.src = url; // Assign AFTER handlers so synchronous cache/data-URI hits never miss!
    });
  }
  ```
- **Split native/Node host + browser renderer topologies**:
  - Keep protocol ports, automation/control ports, and static asset servers explicit; start and verify backend/view-model readiness markers on stdout or control endpoints **before** navigating the browser to `index.html` (never treat child process spawn alone as readiness).
  - Test renderer replacement (new tab taking over session while backend state survives), host disconnect diagnosis, and graceful shutdown (`!Exit` / clean EOF reaping stdio Node children—`SIGKILL` hides zombie child leaks) as separate runs on fresh processes.
