# IPC, Rule-of-2, and Memory-Boundary Audit Checklist

On-demand defensive source-review lookup for `defensive-code-assessment` (distilled from Chromium `rule-of-2.md`, `mojo.md`, `unsafe_buffers.md`, `dangling_ptr_guide.md`, TigerBeetle `TIGER_STYLE.md`, and SQLite `malloc.html`).

## 1. Rule of 2 & Up-Gradient IPC Failures

| Hazard Class | Source Pattern to Flag | Defensive Remediation |
| --- | --- | --- |
| **Rule-of-2 violation** | High-privilege / unsandboxed process parsing complex untrusted bytes in C/C++ or broad unverified `unsafe` | Move parse to memory-safe code (`unsafe` minimal, safe-API-encapsulated, `// SAFETY:`-proved), normalize inside a low-privilege sandbox returning structured IPC types, or require cryptographic source provenance |
| **Privilege-presuming IPC fields** | Privileged receiver accepts peer-claimed `origin`, `user_id`, full `filepath`, or client-side feature flag | Derive origin/principal from host session state; gate unshipped features on the privileged host; reject `basename(p) != p`, defang leading dots/separators, and anchor under host-owned directory |
| **Bad-message fallthrough & crash-DoS** | `CHECK()`/`assert()`/`.unwrap()` on untrusted IPC values or pre-`Init()` call order; or calling `ReportBadMessage()` without returning | Validate both payload invariants and state-machine readiness; reject bad sender (`ReportBadMessage` / typed error) and **`return` immediately** |
| **Shared-memory TOCTOU** | Deserializing or two-pass validating directly from writable shared memory (`BigBuffer`, `mmap`) | Copy untrusted shared-memory bytes into private receiver-owned memory before parsing or validating |
| **Self-owned receiver UAF** | Receiver lifetime tied to remote pipe (`MakeSelfOwnedReceiver`) while holding raw pointer to host session/frame/profile | Bind receiver ownership to the host object (`DocumentService` / member `Receiver`), or guard host access via same-sequence `WeakPtr` (a queued message backlog + peer close can outlive the host) |
| **Cross-peer token / padding bleed** | Forwarding a capability/`UnguessableToken` to the wrong peer, or `memcpy`/byte-casting structs with uninitialized padding | Scope tokens per peer (`Remote` vs `Local`); serialize explicit structured fields (sum types/unions over parallel arrays or nullable flag bags) and zero unused buffer padding |

## 2. Arithmetic, Buffer & Lifetime Sinks

| Hazard Class | Source Pattern to Flag | Defensive Remediation |
| --- | --- | --- |
| **Composite size & subslice overflow** | `malloc(n * sz)`, `n * x + m * y + c` in narrow ints, or `if (i + len >= buf.size())` before `subspan(i + 1, len)` | Use checked arithmetic (`CheckedNumeric` / `checked_mul` / `checked_add`) or wide 64-bit signed/checked headroom with hard allocation caps; write bounds checks in subtraction form (`if (len >= buf.size() - i)`) once `i < buf.size()` |
| **Unchecked pointer & libc arithmetic** | `ptr + offset`, warning-silencing `std::next(it, offset)` / `std::advance`, raw `memcpy`/`memset`, or unaligned `reinterpret_cast<const u32*>(bytes)` | Replace `(T*, len)` with bounds-checked slices/spans (`span::copy_from`, `subspan`, `SpanReader`/endian value helpers); require explicit `// SAFETY:` proof for every remaining `unsafe` / `UNSAFE_BUFFERS()` expression |
| **Destruction-order & cyclic UAF** | Owning smart pointers declared *after* unowned `raw_ptr`/`WeakPtrFactory` members; observer failing to clear pointer on destroy; `delete raw_ptr_` | Declare owners first and unowned borrows/`WeakPtrFactory` last (reverse member destruction order); break cycles in `Shutdown()`/teardown; clear pointer atomically before C-API/manual free (`ExtractAsDangling` / RAII deleter) |
| **Three-stage recursion stack-overflow DoS** | Attacker-shaped recursive AST/JSON/tree depth overflowing thread stack (`SIGSEGV` process abort, uncatchable by unwind handlers) during parse, `Display`/`Debug`/re-serialize, or implicit `Box<Node>` destructor chain | Enforce explicit depth caps on **both** deserialization and formatting/re-serialization (parse caps do not protect formatters), and implement iterative teardown (`Drop`/destructor loop) for deep recursive nodes |
| **Release-elided safety guards & rooted path joins** | `debug_assert!` used as the sole bounds/invariant guard before `unsafe` pointer arithmetic; `Path::join(untrusted)` where rooted/absolute input replaces base dir | Enforce `unsafe` preconditions via all-profile `assert!`, checked indexing, or `unsafe fn` contracts; canonicalize/strip rooted prefixes and verify containment under the host base directory |
| **Error-path resource leak** | Early return on OOM or partial I/O failure leaving prior allocations, locks, or file descriptors unreleased | Wrap foreign/C resources in RAII `Drop`/deleter leases and verify zero net allocation/handle delta across every failure branch |
