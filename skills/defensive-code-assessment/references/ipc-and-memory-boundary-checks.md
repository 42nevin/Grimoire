# IPC, Rule-of-2, and Memory-Boundary Audit Checklist

## 1. Rule of 2 & Up-Gradient IPC Failures

| Hazard | Pattern to Flag | Defensive Fix |
| --- | --- | --- |
| **Rule-of-2 breach** | High-priv / unsandboxed process parsing complex untrusted bytes (`tar.gz`/LZ4/codecs) in C/C++ or broad `unsafe` | Parse in memory-safe code (small/encapsulated/`// SAFETY:` `unsafe`), normalize in low-priv sandbox over typed IPC, or require signed provenance |
| **Privilege-presuming IPC** | Host trusts peer-supplied `origin`, `user_id`, `dest_path`, or experimental feature flag; dead `ReservedFutureOp()` stubs | Read host-owned session origin (`rfh_->GetLastCommittedOrigin()`) & host feature flags; require defanged `basename` under host parent dir; remove dead IPC methods |
| **`CHECK` DoS & missing `return`** | `CHECK`/`assert`/`.unwrap()` on untrusted payload or pre-`InitSession` call order; `ReportBadMessage()` without `return` | State-check readiness and payload bounds; call `ReportBadMessage` / return `Err` and **`return` immediately** |
| **Shared-memory TOCTOU** | Parsing/validating `BigBuffer`/`mmap` bytes in place while sender retains write mapping | Copy shared-memory buffer into private host memory before parsing |
| **Self-owned receiver UAF** | `MakeSelfOwnedReceiver` holding raw `rfh_`/session pointer (message backlog + frame close destroys host first) | Bind receiver lifetime to host (`DocumentService`/member `Receiver`) or guard via same-sequence `WeakPtr` |
| **Token & padding bleed** | Capability/`UnguessableToken` sent to wrong peer; `memcpy`ing structs with uninitialized alignment padding | Scope tokens per peer; serialize explicit fields/sum types and `{}`-zero padding |

## 2. Arithmetic, Buffer & Lifetime Sinks

| Hazard | Pattern to Flag | Defensive Fix |
| --- | --- | --- |
| **Size & subslice overflow** | `malloc(count * elem_sz)`, `n * x + c` narrow overflow, `i < sz` < header size, or `i + rec_len >= sz` wrap | Checked math (`CheckedNumeric`/`checked_mul`) + hard caps; subtraction bounds `i <= sz - 4 && rec_len <= sz - i - 4` |
| **Raw ptr / unaligned casts** | `p + i`, warning-hiding `std::next(p, i + 4)`/`advance`, raw `memcpy`, unaligned `*reinterpret_cast<const uint32_t*>(p + i)` | Bounds-checked `span`/`subspan`/`SpanReader` endian helpers; `// SAFETY:` on remaining `unsafe`/`UNSAFE_BUFFERS()` |
| **Destruction-order UAF** | Owners declared *after* `raw_ptr`/`WeakPtrFactory`; uncleared observer/C pointers; `delete raw_ptr_` | Owners first, borrows/`WeakPtrFactory` last (reverse dtor order); break cycles in `Shutdown()`; `ExtractAsDangling`/RAII |
| **3-stage recursion `SIGSEGV`** | Deep AST/JSON/tree overflowing stack on parse, `Display`/`Debug`/serialize, or implicit `Box<Node>` drop | Cap depth on **both** parse and format/serialize, plus iterative `Drop`/destructor loop |
| **`debug_assert!` & `Path::join`** | `debug_assert!` as sole guard before `unsafe`; `Path::join(untrusted)` where `/abs` replaces base dir | All-profile `assert!`/checked ops or `unsafe fn`; strip/reject rooted paths and verify base containment |
| **Error-path resource leak** | OOM or mid-parse error returning early with leaked allocations, locks, or FDs | RAII guards/deleters ensuring zero net resource delta across every failure branch |
