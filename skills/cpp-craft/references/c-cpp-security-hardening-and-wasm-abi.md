# C/C++ Security Review, Compiler Hardening, and Wasm/FFI ABI

## 1. Ten Per-Function C/C++ Audit Checks

Check every site across all 10 dimensions (one bug raises the prior—never stop early; read cold error paths):
1. **Spatial bounds**: verify dst capacity before `memcpy`/`recv`/indexing/`ptr + k`; prefer `std::span::subspan` / `.at()` (`-Wunsafe-buffer-usage`).
2. **Signed/unsigned math**: signed overflow is UB (post-hoc `a + b < a` is elided); guard negative `int -> size_t` sign-extension and rewrite `off + len >= sz` as `off <= sz && len <= sz - off` (`std::in_range<Dst>`).
3. **Allocation sizing**: check `count * sizeof(T)` and `hdr + body` overflow; watch `sizeof(ptr)` vs `sizeof(*ptr)` and `p = realloc(p, n)` leak on `NULL`.
4. **Allocator & lifetime pairing**: pair `malloc`/`free`, `new`/`delete`, `new[]`/`delete[]`, and foreign frees 1-to-1; clear observer pointers and verify error-path cleanup.
5. **Strings**: ban `gets`/unbounded `strcpy`/`strcat`/`sprintf`; `strncpy` omits NUL when `len >= n`; `snprintf` returns *would-write* length (`r < 0 || (size_t)r >= cap` = error/truncation—never advance `dst + r` unchecked).
6. **Format strings & variadics**: require string-literal formats on `*printf`/`syslog`/`[[gnu::format]]`; match variadic types and `(char*)nullptr` `execl` sentinels.
7. **Return codes & `errno`**: check partial `read`/`write`, OpenSSL `!= 1` vs `<= 0`, `setuid`/`chroot`, and allocators; read `errno` only after confirmed failure.
8. **Zero-init & padding**: `T s{};` or `memset` before field writes so struct alignment padding never leaks stack/heap bytes over wire/IPC.
9. **Concurrency, TOCTOU & signals**: lock DAGs, condvar loops, `open(O_NOFOLLOW)` + `fstat` (never `stat`/`access` + `open`), atomic/async-signal-safe handlers only.
10. **Multi-function struct invariants**: verify every writer and cold-error rollback preserves field invariants (`ptr != nullptr <=> len > 0`).

## 2. Hardening Flags & Sanitizer Matrix

| Layer | Flags (Clang / GCC) | Verification / Gotcha |
| --- | --- | --- |
| **Warnings** | `-Wall -Wextra -Wpedantic -Werror -Wconversion -Wsign-conversion -Wformat=2` (+ Clang `-Wunsafe-buffer-usage`) | Compile-time narrowing, sign, format, and raw-buffer traps |
| **Hardened `libc++`** | `-D_LIBCPP_HARDENING_MODE=_LIBCPP_HARDENING_MODE_FAST` (`_EXTENSIVE` / `_DEBUG`) | ~0.3% overhead; traps OOB `operator[]`, `front`/`back`, `span` |
| **Fortify & Auto-Init** | `-D_FORTIFY_SOURCE=3 -O2 -ftrivial-auto-var-init=zero` | No-op at `-O0`; typo `-FORTIFY_SOURCE=3` (missing `D`) compiles silently—verify `_chk` via `readelf`/`checksec` |
| **Stack, CFI & Linker** | `-fstack-protector-strong -fstack-clash-protection -fcf-protection=full -fPIE -pie -Wl,-z,relro,-z,now -Wl,-z,noexecstack` | Confirm `GNU_RELRO`, `__stack_chk_fail`, PIE, NX |
| **CI Sanitizers** | Lane 1: `-fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer`; Lane 2: `-fsanitize=thread`; Lane 3: `-fsanitize=memory` | ASan, TSan, and MSan are **mutually exclusive**; MSan needs instrumented stdlib |

## 3. Secret Wiping & Constant-Time Crypto

- **Anti-DSE wipes**: `memset` on dying locals is stripped at `-O1`+; use `explicit_bzero`, `SecureZeroMemory`, `OPENSSL_cleanse`, `sodium_memzero`, or `memset_s`. On high-assurance paths, verify volatile stores in `-O2` IR/asm (`STACK_RETENTION_CANDIDATE`, `REGISTER_PROMOTION_CANDIDATE`, `NON_VOLATILE_WIPE`, `NOT_DOMINATING_EXITS`), and cover all early `return`s.
- **Constant-time**: `CRYPTO_memcmp`/`sodium_memcmp` (never `memcmp`/`==`); ban secret-dependent `/`, `%`, branches, or table indices—even with constant divisors (`riscv64` and `-Os`/`-Oz` still emit variable-time `IDIV`/`SDIV`); verify asm across `x86_64`/`arm64`/`riscv64` and `O0..Oz`.

## 4. C-FFI & Emscripten Wasm ABI

- **Two-layer exception firewall**: idiomatic `Compute(string_view)` wrapped by `noexcept` `wasm_Compute` catching `const std::exception&` and `...` into structured error values (zero cross-ABI unwinding; never return `.c_str()` on temporaries).
- **`wchar_t` trap**: Windows `wchar_t` = 2-byte UTF-16LE; Linux/macOS/Emscripten `wchar_t` = **4-byte UTF-32**. Never map `wchar_t*` to JS `HEAPU16`; pass synchronous `(ptr, unit_len)` UTF-8 (`char`) or UTF-16 (`char16_t`/`uint16_t` → `HEAPU16[byte_ptr >> 1]`).
- **Emscripten flags**: `-fexceptions --bind -sMODULARIZE=1 -sEXPORT_ES6=1 -sENVIRONMENT=worker -sASYNCIFY=1 -sASYNCIFY_STACK_SIZE=65536 --no-entry` (+ `-pthread -sPTHREAD_POOL_SIZE=<N> -sPTHREAD_POOL_SIZE_STRICT=2 -sALLOW_MEMORY_GROWTH=1` with origin COOP/COEP when threaded).
