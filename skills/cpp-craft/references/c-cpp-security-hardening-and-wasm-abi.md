# C/C++ Security Review, Compiler Hardening, and Wasm/FFI ABI Checklist

Synthesized from Trail of Bits (`c-review`, `modern-cpp/compiler-hardening.md`, `sharp-edges/lang-c.md`, `zeroize-audit`, `constant-time-analysis`), Chromium (`unsafe_buffers.md`, `dangling_ptr_guide.md`), and `GacUI` Emscripten/FFI guidelines.

## 1. Ten Per-Function C/C++ Security Review Questions

When auditing native C/C++ code, verify every populated site across all 10 high-yield dimensions (a finding in a function raises the prior—it **never** closes the rest of the function; cold error paths must be read deliberately):

1. **Bounds at every write & read (`oob-write` / `oob-read`)**: verify destination capacity before `memcpy`, `memmove`, `recv`, indexing, or pointer arithmetic (`ptr + k`); replace raw pointer arithmetic with `std::span::subspan` / checked `.at()` under `-Wunsafe-buffer-usage`.
2. **Integer width, signedness & overflow UB**: signed overflow is UB (compilers optimize away post-hoc `if (a + b < a)` checks); unsigned wrap on `int -> size_t` sign-extension (`negative_len` becoming `~0ULL`) or `offset + len >= size` wrap (rewrite as `offset <= size && len <= size - offset`; check narrows with `std::in_range<Dst>(val)`).
3. **`sizeof` & allocation arithmetic**: check `count * sizeof(T)` and `header_bytes + payload_bytes` for overflow before `malloc`/`calloc`/`new`/`realloc`; beware `sizeof(ptr)` instead of `sizeof(*ptr)` and losing the original pointer on `ptr = realloc(ptr, n)` OOM failure.
4. **Allocation / free pairing & lifetime**: match `malloc`/`free`, `new`/`delete`, `new[]`/`delete[]`, and foreign allocator frees 1-to-1; clear raw/C-API observer pointers before destruction; check error-return paths for leaked or double-freed handles.
5. **NUL termination & string APIs**: ban `gets`, unbounded `strcpy`/`strcat`/`sprintf`; remember `strncpy(dst, src, n)` leaves `dst` **unterminated** when `strlen(src) >= n`, and `int r = snprintf(dst, cap, ...)` returns the length that **would** have been written (`r < 0 || static_cast<size_t>(r) >= cap` means error/truncation—never pass `r` directly into `dst + r`!).
6. **Format strings & variadics**: require compile-time string literals for the format parameter of `printf`, `fprintf`, `snprintf`, `syslog`, and custom `[[gnu::format(...)]]` loggers; verify variadic format specifiers match exact promoted types and `execl` sentinels end with `(char*)nullptr`.
7. **Unchecked return values & `errno`**: check return values of I/O, `read`/`write` partial transfers, crypto verification (`<= 0` vs `!= 1` in OpenSSL APIs!), privilege drops (`setuid`/`chroot`), and allocator calls; never branch on `errno` unless the preceding syscall indicated failure.
8. **Initialization & struct padding bleeds**: zero-initialize locals and wire/IPC structs (`T s{};` or `memset(&s, 0, sizeof(s))` before setting fields) so alignment padding bytes between fields cannot leak stack/heap contents across sockets, files, or shared memory.
9. **Concurrency, TOCTOU & signal handlers**: audit lock ordering, condvar predicate loops, filesystem TOCTOU (`open(..., O_NOFOLLOW)` + `fstat` on the FD rather than `stat`/`access` + `open`), and POSIX signal handlers (no `malloc`, `free`, `printf`, or locks inside handlers).
10. **Shared-state struct invariants**: for state-machine structs mutated across multiple functions, state each field's invariant (`ptr != nullptr <=> len > 0`, state transitions) and verify every writer and cold-error rollback preserves it.

## 2. Compiler/Linker Hardening & Binary Verification

| Layer | Recommended Flags (Clang / GCC) | Verification / Gotcha |
| --- | --- | --- |
| **Diagnostics** | `-Wall -Wextra -Wpedantic -Werror -Wconversion -Wsign-conversion -Wformat=2` (+ Clang `-Wunsafe-buffer-usage`) | Catch narrowing, signedness coercion, format mismatches, and raw pointer indexing at compile time |
| **Hardened `libc++`** | `-D_LIBCPP_HARDENING_MODE=_LIBCPP_HARDENING_MODE_FAST` (`_EXTENSIVE` for high-risk, `_DEBUG` in tests) | ~0.3% fleet overhead; traps OOB `operator[]`, `front()`, `back()`, `span` |
| **Fortification & Auto-Init** | `-D_FORTIFY_SOURCE=3 -O2 -ftrivial-auto-var-init=zero` | `_FORTIFY_SOURCE` does **nothing** at `-O0` and typos (`-FORTIFY_SOURCE=3` missing `D`) silently compile; verify `_chk` symbols via `readelf -s` / `checksec` |
| **Stack, CFI & Linker** | `-fstack-protector-strong -fstack-clash-protection -fcf-protection=full -fPIE -pie -Wl,-z,relro,-z,now -Wl,-z,noexecstack` | Verify `GNU_RELRO`, `__stack_chk_fail`, PIE, and NX in final binary |
| **CI Sanitizer Matrix** | Lane 1: `-fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer`; Lane 2: `-fsanitize=thread`; Lane 3 (Clang): `-fsanitize=memory` | ASan, TSan, and MSan are **mutually exclusive**—never combine them in one build; MSan requires instrumented C++ stdlib/deps |

## 3. Secret Zeroization & Constant-Time Verification

- **Dead-Store Elimination (DSE) on wipes**: compilers routinely remove `memset(key, 0, sizeof(key))` before `key` goes out of scope. Use `explicit_bzero`, `SecureZeroMemory` (Windows), `OPENSSL_cleanse`, `sodium_memzero`, or C11 `memset_s`. When auditing high-assurance crypto, diff `-O0` vs `-O1`/`-O2` LLVM IR (`store volatile` / `llvm.memset` `isVolatile=true`) and inspect emitted assembly before `ret` for unzeroed stack slots (`STACK_RETENTION`) or callee/caller-saved register spills (`REGISTER_SPILL`), plus ensure every early error `return` dominates or executes the wipe.
- **Constant-time discipline**: never use `memcmp` or `==` on MACs, tags, or secret hashes (`CRYPTO_memcmp` / `sodium_memcmp`). Never apply `/`, `%`, secret-dependent branches, or secret-indexed lookup tables to key/nonce/plaintext operands—and never rely on the compiler strength-reducing a constant divisor (GCC `riscv64` at `O0..Oz` and GCC/Clang at `Os`/`Oz` still emit hardware variable-time `IDIV`/`SDIV`!). Use explicit constant-time multiply-shift / bit-slicing and re-verify assembly across architectures (`x86_64`, `arm64`, `riscv64`) and optimization levels (`O0..O3`, `Os`, `Oz`).

## 4. C-FFI & Emscripten WebAssembly Boundary Contracts

- **Two-function exception firewall**:
  ```cpp
  // 1. Idiomatic internal C++ implementation
  ResultPayload ComputeLayout(std::string_view spec);

  // 2. Catching FFI / Embind boundary wrapper (zero cross-ABI unwinding)
  WasmResponse wasm_ComputeLayout(const std::string& utf8_spec) noexcept {
      try {
          return WasmResponse::Ok(ComputeLayout(utf8_spec));
      } catch (const std::exception& ex) {
          return WasmResponse::Err(ex.what());
      } catch (...) {
          return WasmResponse::Err("unknown native C++ exception");
      }
  }
  ```
- **UTF-16 / UTF-32 (`wchar_t`) portability trap**: on Windows `wchar_t` is 16-bit UTF-16LE, whereas on Linux, macOS, and Emscripten `wchar_t` is **32-bit UTF-32**. Never pass `const wchar_t*` to JavaScript `HEAPU16` or assume `sizeof(wchar_t) == 2`; cross JS/Wasm and C-FFI boundaries via explicit `(ptr, unit_len)` UTF-8 (`char`/`uint8_t`) or UTF-16 (`char16_t`/`uint16_t` -> `HEAPU16` at `byte_ptr >> 1`) buffers copied synchronously before the export returns.
- **Emscripten Worker & Asyncify packaging**: link browser Wasm suites with `-fexceptions --bind -sMODULARIZE=1 -sEXPORT_ES6=1 -sENVIRONMENT=worker -sASYNCIFY=1 -sASYNCIFY_STACK_SIZE=65536 --no-entry` (adding `-pthread -sPTHREAD_POOL_SIZE=<N> -sPTHREAD_POOL_SIZE_STRICT=2 -sALLOW_MEMORY_GROWTH=1` only when pthreads are used, requiring COOP/COEP headers on the HTTP origin).
