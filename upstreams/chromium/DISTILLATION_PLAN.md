# Chromium Upstream Distillation Plan (`chromium`)

## 1. Scope & Lock Provenance

- **Upstream**: `https://chromium.googlesource.com/chromium/src` (`main` @ `b3ed3942e636e7ad952604da55b254f17e88b3f3`, `2026-12-16T14:34:17+00:00`)
- **Transport**: `gitiles` (commit-pinned raw base64 fetch of 7 high-signal security, IPC, concurrency, callback, and memory-safety documents under `docs/`)
- **Snapshot**: `7` files (`7` trackable units), `179,050` bytes

## 2. Portable Invariants Distilled into Grimoire

1. **The Rule of 2 (`docs/security/rule-of-2.md`)** -> `skills/first-principles-axiomatic-design/` & `skills/defensive-code-assessment/`:
   - No component may combine all three of `(untrustworthy/complex-grammar input, memory-unsafe language or unencapsulated unsafe, high privilege / unsandboxed process)`; break >= 1 leg via safe language (`unsafe` kept minimal, safe-API-encapsulated, and `// SAFETY:`-justified), sandboxed low-privilege normalization into structured IPC types, or verified cryptographic provenance.
2. **Up-Gradient IPC Threat Model & Schema Hygiene (`docs/security/mojo.md`)** -> `skills/defensive-code-assessment/`, `skills/implementation-craft/`, & `skills/codegen-and-platform-hygiene/`:
   - Treat lower-to-higher-privilege IPC messages as adversary-controlled: never trust peer-claimed origins, feature flags, or raw pathnames (enforce host-derived origin/policy and defanged `basename` under host-owned directories); scope capability tokens (`UnguessableToken`) per peer.
   - Never validate untrusted peer inputs or call-state ordering with crashing `CHECK`/`assert` (DoS vector)—reject/terminate the bad sender (`ReportBadMessage`) and **`return` immediately**.
   - Copy writable shared-memory payloads (`BigBuffer`/mmap) into private memory before parsing to prevent concurrent-writer TOCTOU; avoid self-owned IPC receivers holding raw pointers to shorter-lived session/frame hosts; use sum types/unions and structs-of-elements over parallel arrays or nullable flag bags; gate platform-specific IDL items in schema (`[EnableIf]`) and omit unimplemented cross-privilege stubs and manual `kCount` enum sentinels.
3. **Sequence-Bound Concurrency, Callback Lifetimes & Spanification (`docs/threading_and_tasks.md`, `docs/callback.md`, `docs/dangling_ptr*.md`, `docs/unsafe_buffers.md`)** -> `skills/implementation-craft/`, `skills/defensive-code-assessment/`, & `skills/codegen-and-platform-hygiene/`:
   - Prefer single-sequence ownership (`SequencedTaskRunner` / actor queues) over shared locks (use locks only to swap precomputed structures; never block UI/IPC threads); guard against task reentrancy when modal dialogs/drag-drop spin nested inner message pumps.
   - Prefer move-only `Once` callbacks over ref-counted `Repeating` callbacks; move self-destroying repeating callbacks onto the stack before `Run()`; bind `WeakPtr` receivers to the owner's destruction sequence.
   - Declare owning fields *before* unowned borrows/`WeakPtrFactory` (reverse member destruction order); clear observer/cyclic/C-API pointers atomically (`ExtractAsDangling`) before freeing; replace `(T*, len)` / `memcpy` / `reinterpret_cast` / warning-hiding `std::next` with bounds-checked spans/slices, subtraction-form bounds checks (`len >= size - i`), checked size arithmetic, and mandatory `// SAFETY:` proofs.
