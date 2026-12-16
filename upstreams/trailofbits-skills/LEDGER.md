# Upstream Lock & Distillation Ledger (`trailofbits-skills`)

- **Upstream**: `https://github.com/trailofbits/skills.git` (`main` @ `c8b882174a4a67ef0ff56ea9eb1f02fd62e764e5`, `2026-12-10T08:01:04-05:00`)
- **Locked Snapshot**: `86` files, `424647` bytes, `tree_sha256=562d1fc088c10fef...`
- **Triaged Units**: `19` total (`skill`=1, `agent`=3, `prompt`=15)
- **Disposition Breakdown**: `covered_by`=1, `distilled_into`=17, `excluded`=1

## 1. Operational Skills (1)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `rust-review` | `distilled_into` | `none` | `skills/defensive-code-assessment/SKILL.md`, `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/unsafe-concurrency-and-ffi-audit.md` | finding_scope_root vs context_roots separation distilled into defensive-code-assessment; capability-gated Rust security audit taxonomy distilled into rust-craft (excluding Claude Code plugin runner scripts). |

## 2. Subagents (3)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `rust-review-dedup-judge` | `covered_by` | `none` | `skills/defensive-code-assessment/SKILL.md`, `skills/change-review/SKILL.md` | Root-cause deduplication (collapsing multi-site or cross-class findings to highest-impact primary + sibling sites); already enforced by defensive-code-assessment and change-review. |
| `rust-review-fp-judge` | `distilled_into` | `none` | `skills/defensive-code-assessment/SKILL.md`, `skills/rust-craft/references/unsafe-concurrency-and-ffi-audit.md` | Threat-model-calibrated reachability & severity matrix (REMOTE vs LOCAL_UNPRIVILEGED vs BOTH) and deterministic TRUE_POSITIVE+LOW rule for genuine hardening gaps (reserving FP strictly for false premises or unreachable paths); distilled into defensive-code-assessment and rust-craft. |
| `rust-review-worker` | `excluded` | `none` | — | Claude Code plugin worker harness mechanics (per-worker shard files, tool-call caps, cache-primer abort strings) coupled to external plugin runner scripts. |

## 3. Workflow Prompts (15)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `cluster-async-runtime` | `distilled_into` | `none` | `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/unsafe-concurrency-and-ffi-audit.md` | Async executor blocking (std::sync::Mutex/std::fs/CPU loops), tokio::select! mid-await cancel-safety loss, and biased select starvation; distilled into rust-craft. |
| `cluster-concurrency-data-race` | `distilled_into` | `none` | `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/unsafe-concurrency-and-ffi-audit.md` | Safe-code non-atomic load/store RMW races, unsound unsafe impl Send/Sync, cross-process MAP_SHARED aliasing UB, and static mut races; distilled into rust-craft. |
| `cluster-concurrency-locking` | `distilled_into` | `none` | `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/unsafe-concurrency-and-ffi-audit.md` | MutexGuard temporary lifetime extension in if-let/match/while-let scrutinees (DLOCK), ABBA lock cycles, Condvar unlocked predicate writes, OnceLock/LazyLock reentrancy, and POSIX signal-handler async-signal-safety; distilled into rust-craft. |
| `cluster-error-handling` | `distilled_into` | `none` | `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/unsafe-concurrency-and-ffi-audit.md` | Discarded Result (let _ = ...), panics inside Drop (double-panic abort), lossy numeric/UTF-8 conversions, and unflushed BufWriter Drop error swallowing; distilled into rust-craft. |
| `cluster-ffi-cross-language` | `distilled_into` | `none` | `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/unsafe-concurrency-and-ffi-audit.md` | Temporary CString::as_ptr() dangling pointers, ABI width/convention mismatches, #[repr(C)] padding leaks, cross-allocator foreign Drop frees, unwind across extern C callbacks, and dyn Trait fat-pointer truncation; distilled into rust-craft. |
| `cluster-info-disclosure` | `distilled_into` | `none` | `skills/rust-craft/references/unsafe-concurrency-and-ffi-audit.md` | Pointer/ASLR address exposure in formatted error or debug outputs (PTREXPOSE); distilled into rust-craft audit reference. |
| `cluster-input-os-safety` | `distilled_into` | `none` | `skills/defensive-code-assessment/SKILL.md`, `skills/defensive-code-assessment/references/ipc-and-memory-boundary-checks.md`, `skills/rust-craft/references/unsafe-concurrency-and-ffi-audit.md` | Path::join rooted/absolute argument base-replacement hazard and filesystem TOCTOU; distilled into defensive-code-assessment and rust-craft. |
| `cluster-layout-safety` | `distilled_into` | `none` | `skills/rust-craft/references/unsafe-concurrency-and-ffi-audit.md` | Unaligned reference creation to #[repr(packed)] fields (PACKEDREF; require addr_of! + read_unaligned); distilled into rust-craft. |
| `cluster-logic-correctness` | `distilled_into` | `none` | `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/unsafe-concurrency-and-ffi-audit.md` | Ord/PartialOrd/Eq/PartialEq/Hash consistency contracts, unsafe code trusting adversarial safe trait impls (ExactSizeIterator/Deref), closure panics mid-pointer-op, float NaN ordering, HashMap nondeterminism, and interior-mutable map/heap key corruption; distilled into rust-craft. |
| `cluster-memory-safety` | `distilled_into` | `none` | `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/unsafe-concurrency-and-ffi-audit.md` | MaybeUninit/Vec::set_len initialization gaps, *uninit_ptr = val garbage Drop, ptr::read non-Copy double-free, union variant UB, and stale container len across panic unwind (PANICUNWIND); distilled into rust-craft. |
| `cluster-panic-dos` | `distilled_into` | `none` | `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/unsafe-concurrency-and-ffi-audit.md` | Cargo profile overflow-checks gate (release silent wrap vs unconditional / and % div-by-zero and MIN/-1 panics), untrusted Vec::with_capacity/reserve exhaustion, UTF-8 char-boundary string slice panics, and RefCell borrow panics; distilled into rust-craft. |
| `cluster-recursion-dos` | `distilled_into` | `none` | `skills/defensive-code-assessment/SKILL.md`, `skills/defensive-code-assessment/references/ipc-and-memory-boundary-checks.md`, `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/unsafe-concurrency-and-ffi-audit.md` | Uncatchable SIGSEGV stack-overflow DoS across three independent lifecycle stages on recursive types (deserialize depth, Display/Debug/Serialize depth where parse caps do not apply, and implicit recursive Box<Node> Drop chains); distilled into both defensive-code-assessment and rust-craft. |
| `cluster-resource-handling` | `distilled_into` | `none` | `skills/rust-craft/references/unsafe-concurrency-and-ffi-audit.md` | RawFd/OwnedFd double-close vs leaked-descriptor ownership transfer and mem::forget/ManuallyDrop destructor-skip resource leaks; distilled into rust-craft. |
| `cluster-static-hygiene` | `distilled_into` | `none` | `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/idioms-api-and-lints.md` | Cargo [lints] hardening, rust-version/MSRV compatibility checks, and deprecated API hygiene; distilled into rust-craft. |
| `cluster-unsafe-boundary` | `distilled_into` | `none` | `skills/defensive-code-assessment/SKILL.md`, `skills/rust-craft/SKILL.md`, `skills/rust-craft/references/unsafe-concurrency-and-ffi-audit.md` | URAPI safe-fn soundness obligation, DEBUGSAFETY release-elided debug_assert! before unsafe, PTRCAST Strict-vs-Exposed provenance pairing & fat-to-thin truncation, REPRC vs bare #[repr(packed)], and ENUMUB discriminant/niche validity; distilled into rust-craft and defensive-code-assessment. |
