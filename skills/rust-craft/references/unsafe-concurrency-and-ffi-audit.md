# Rust Unsafe, Concurrency, Async, Panic-DoS, and FFI Audit

## 1. Safe-to-Unsafe Boundary & Layout Soundness

Trace every `unsafe` block → encapsulating `fn` → transitive `pub fn` callers (`URAPI`).

| Bug Class | Defect Pattern | Sound Remediation & FP Filter |
| --- | --- | --- |
| **`URAPI`** | Safe `pub fn` passes unvalidated caller input to `unsafe` or relies on `# Safety` docs | Validate at runtime (`assert!`/`Result`) for all safe inputs, or mark `pub unsafe fn` with `# Safety` |
| **`DEBUGSAFETY`** | `debug_assert!` guarding `unsafe` indexing/deref (elided in release unless `debug-assertions = true`) | Use `assert!`, checked methods, or type invariants (FP only when `unsafe fn` contract delegates to caller) |
| **`PTRCAST` & Provenance** | `ptr as usize as *mut T`; `ptr.addr()` mixed with `ptr::with_exposed_provenance`; fat-to-thin `*const [T] as *const T` or `*const dyn Trait` cast dropping len/vtable; layout-mismatched `*const T as *const U` | Use `.cast::<U>()` (`bytemuck`/`zerocopy`); pair `addr()`+`base.with_addr()` (Strict) **or** `expose_provenance()`+`with_exposed_provenance()` (Exposed)—never mix; preserve metadata via `ptr::from_raw_parts` |
| **`REPRC` / `PACKEDREF`** | `#[repr(Rust)]` or bare `#[repr(packed)]` across FFI/bytes (`packed` alone keeps unspecified field order), or `&packed.field` unaligned ref UB | Use `#[repr(C)]`, `#[repr(transparent)]`, or `#[repr(C, packed)]`; read packed fields via `ptr::addr_of!(s.field).read_unaligned()` |
| **`ENUMUB` & Niches** | `transmute::<u8, bool>(b)` (`b > 1` UB), `ptr::read::<MyEnum>` on untrusted bytes (even `#[repr(u8)]`), or raw writes into `Option<&T>`/`Option<Box<T>>`/`Option<fn()>` niches | Decode `bool` via `b != 0` or `match`; implement `TryFrom` for enum discriminants; never raw-write reference/`Box`/`fn` niche types |
| **`UNINITREAD` / `SETLEN` / `PANICUNWIND`** | `Vec::set_len` before init; `*uninit = val` (drops garbage); `ptr::read` duplicating `!Copy` (`DFREE`); panicking closure leaving stale `len` → double-drop | Set `set_len(0)` (or drop-guard counter) before fallible/panicking loops, advance after `ptr::write` / `MaybeUninit::write` |

## 2. Concurrency, Atomics, Shared Memory & Async

| Bug Class | Defect Pattern | Sound Remediation & FP Filter |
| --- | --- | --- |
| **`DLOCK` & `ABBA`** | `if let Some(v) = m.lock().unwrap().get(k) { ... m.lock() ... }` or `match m.read()` holds guard across the *entire* block; cyclic lock order | Bind `let v = { m.lock().expect("poisoned").get(k).cloned() };` before body/callbacks; enforce lock DAG (plain `bool` `if m.lock().unwrap().is_empty()` drops before body) |
| **`CONDVAR` / `ONCEREENTRY` / `REENTRANT`** | Mutating `Condvar` predicate unlocked; recursive `OnceLock`/`LazyLock` init; allocating/locking/panicking in POSIX signal handler | Mutate condvar state under lock; check init graphs; restrict POSIX handlers to `Atomic*` (`tokio::signal` is task-safe) |
| **`ATOMICRACE` / `UNSAFESYNC` / `SHMRACE` / `STATICMUT`** | Separate `load()` then `store()` TOCTOU; `unsafe impl Send/Sync` on unsynchronized `Rc`/`Cell`/ptrs; `&[u8]`/`&mut T` over cross-process `MAP_SHARED`; `static mut` | Use `compare_exchange`/`fetch_update`; copy/volatile-read shared memory (references forbid external mutation); use `OnceLock`/`Mutex`/`Atomic*` |
| **`ASYNCBLOCK` / `CANCELSAFETY` / `SELECTBIAS`** | Holding `std::sync::MutexGuard` across `.await`; `std::fs`/`thread::sleep`/>100us CPU in `async fn`; `current_thread` `block_on` freezing background tasks on return; non-cancel-safe `read_exact`/`read_to_end`/`read_line`/`write_all` dropped in `tokio::select!`; `biased;` starvation; untracked task leaks on shutdown | Drop sync guards in `{ ... }` before `.await` (sharded `std::sync::Mutex` for sync maps; `tokio::sync::Mutex` only across `.await`); `spawn_blocking` for sync I/O/CPU; `tokio::pin!` + `&mut fut` outside `select!` or cancel-safe `recv`/`accept`/`read_buf` (note unmatched `<pat> = <expr>` keeps polling other arms); drain via `CancellationToken` + `JoinSet`/sender-drop wait |

## 3. Panic-DoS, Recursion-DoS, FFI & Logic Traps

- **Arithmetic (`ARITHOFL`)**: when `[profile.release] overflow-checks` is unset/`false`, `+ - * <<` silently wrap in release (audit capacities/lengths/counters via `checked_*`), whereas `/` or `%` by `0` (incl. `wrapping_div`/`saturating_div`) and `i*::MIN / -1` **always panic** (`checked_div`/`checked_rem`).
- **Allocation, indexing & UTF-8 (`RESEXHAUST`, `OOBIDX`, `STRSLICE`)**: bound untrusted capacities/channels before allocation; `.get(i)` over `[i]`; never byte-slice `&s[a..b]`/`split_at`/`truncate` without `is_char_boundary`/`char_indices`.
- **3-stage recursion abort (`RECURSEDES`, `RECURSEFMT`, `RECURSEDROP`)**: stack overflow aborts via uncatchable `SIGSEGV`. Parse depth caps (e.g., `serde_json`'s 128) do not guard `Display`/`Debug`/`Serialize` (`RECURSEFMT`) or compiler `Drop` (`RECURSEDROP`) on `Box<Self>`/`Vec<Self>` trees—bound formatting depth and write iterative `Drop`.
- **FFI hazards**: `CSTRDANGLE` (bind `let c = CString::new(s)?;` before `.as_ptr()`); `REPRCPAD` & `PTREXPOSE` (zero `#[repr(C)]` padding via `MaybeUninit::zeroed()` or byte serialization; leak zero host addresses); `FOREIGNDROP` (free with matching C allocator, never `Box::from_raw` on `malloc`); `CLOSUREFFI` & `DYNFFI` (`catch_unwind` in `extern "C"` callbacks; wrap `Box<dyn Trait>` in thin `Box<Wrapper>` before `*mut c_void`).
- **Logic & OS (`TRAITADV`, `FLOATEDGE`, `BUFFLUSH`, `RAWFD`, `PATHJOIN`)**: `unsafe` never trusts safe `ExactSizeIterator::len`/`Deref`/`Ord` for memory bounds; `f64::total_cmp` for `NaN`; explicit `BufWriter::flush()?` (`Drop` drops errors); single-owner `OwnedFd`; `Path::join("/abs")` **replaces** base path—normalize and check containment.

## 4. Secret Zeroization, Drop-Bypass & Constant-Time Crypto

- **Secret types**: ban `#[derive(Copy)]` (stack copies + forbids `Drop`), `Serialize`, unredacted `Debug`, `#[cfg]`-gated `Drop`, and plain `Vec::zeroize()` (leaves `len..capacity` intact—use `ZeroizeOnDrop` + `Zeroizing<Vec<u8>>` and zero `#[repr(C)]` padding).
- **Drop bypasses & `.await` retention**: `mem::forget`, `ManuallyDrop`, `Box::leak`/`into_raw`, `mem::take`/`swap` into plain buffers, and `static`/`LazyLock` skip `Drop` (`Arc<Secret>` delays wipe until last clone). Secret locals live across `.await` persist in heap/stack `Future` frames on cancellation/`?` unless wrapped in `Zeroizing<T>` or wiped before `.await`.
- **DSE & constant-time**: non-volatile `ptr::write_bytes` is stripped by LLVM DSE/SROA at `-O1`/`-O2`—use `zeroize` and verify `-O0` vs `-O2` IR/asm (`STACK_RETENTION`, `REGISTER_SPILL`). Use `subtle::ConstantTimeEq` (never `==`), ban secret-dependent `/`, `%`, branches, or table lookups, and check asm across arches and `O0..Oz`.

## 5. Review & Security Triage

- **Code/PR Review**: `Must fix` (soundness/bug/reachable panic/SemVer), `Should fix` (error-loss/API/test debt), `Consider` (polish + deliberate trade-offs), with `file:line`, lint/rule ID, minimal diff, and 2–4 strengths.
- **Security Assessment**: scope filing to `finding_scope_root` (`context_roots` for reachability), rate by `REMOTE`/`LOCAL_UNPRIVILEGED`/`BOTH`, and classify real hardening gaps (missing `[lints]` or `// SAFETY:`) as `TRUE_POSITIVE` (`LOW`), never `FALSE_POSITIVE`.
