---
name: cpp-craft
description: "Write, modernize, port, and audit ISO C++20/23 and C/C++ FFI or WebAssembly modules across Clang, GCC, MSVC, and Emscripten: RAII ownership, TU/header/build hygiene, concurrency, compiler hardening, and memory/integer/secret safety."
---

# C++ Craft

Refs: [Modern C++ & cross-platform patterns](references/modern-cpp-and-cross-platform-patterns.md) | [C/C++ security, compiler hardening & Wasm/FFI ABI](references/c-cpp-security-hardening-and-wasm-abi.md). Companions: `first-principles-axiomatic-design`, `implementation-craft`, `codegen-and-platform-hygiene`, `xunit-test-patterns`, `change-review`, `defensive-code-assessment`.

## 1. Ownership, Lifetimes & Modern C++20/23

- **Smart-pointer control blocks & member order**: default to value types and `std::unique_ptr` (Rule of 0; Rule of 5 only on resource wrappers); `std::shared_ptr` only for shared ownership (`weak_ptr` breaks cycles). **Preserve control blocks across async callbacks**—never re-wrap `.get()` into a second `shared_ptr`/`unique_ptr` (`double-free`). Raw `T*`/`T&` are non-owning observers: declare borrows, callbacks, and weak-pointer factories **after** owning members so reverse destruction tears down observers before pointees.
- **Views, flat layouts & invalidation**: take `std::span<const T>` and `std::string_view` over `(ptr, len)` / `const char*`; return owned `vector`/`string` (never view a local/temporary). Favor contiguous `vector` + `u32` indices, compound-key flat open-addressed tables, inline SBO vectors/bitvectors, and `.clear()` buffer reuse over pointer-chasing `std::map`/`std::unordered_map`/`std::vector<bool>`; keep general types thread-compatible (external sync) and outline cold check-failure formatting (`[[unlikely]]` / non-inline helper). **Never hold element refs/ptrs/iterators across container growth or erase** (`push_back`, `insert`, rehash); use indices or `std::erase_if`.
- **Types & lambdas**: `{}`-init every local/struct; `[[nodiscard]] std::expected<T, E>` (C++23) / `std::optional` over out-params; `variant` over `union`; `bit_cast` over `reinterpret_cast`; `enum class`; `explicit` 1-arg ctors; `operator<=> = default`; designated `{.field = v}`; `concept`/`requires`; `std::format`/`print`; `constexpr`/`consteval`; `= delete` copy on move-only types. Use **explicit lambda captures** (`[self = shared_from_this(), id]` or `[weak = weak_from_this()]`, **never** `[&]` on escaping callbacks; prune unused nested captures for `-Wunused-lambda-capture`).

## 2. Translation Units, Headers & Multi-Target Builds

- **Zero SIOF**: ban cross-TU dynamic global ctors/dtors (`constinit`/`constexpr`, function-local statics, or explicit init/shutdown).
- **Headers & amalgamation**: minimal headers (forward-declare, zero header `using namespace`, explicit `#include` of `<cstdint>`/`<cstring>`/`<memory>`/etc. across MSVC/libstdc++/libc++). Keep class definitions contiguous in `.cpp` and mark TU helpers `static` / anonymous-namespace for ODR-clean unity builds; avoid macros (parenthesize & single-eval if unavoidable).
- **Explicit sources, positive guards & build signatures**: explicit file lists (no wildcard globs); partition platform code with **positive `#if / #elif / #else / #error` chains** (never assume `#ifndef _WIN32` == Linux when Darwin/BSD/Emscripten exist; check `__EMSCRIPTEN__` and `_WIN32` before `__clang__`). Emit `-MMD -MP -MF` `.d` files, hash `(compiler, flags, link_flags, target, objects)` to purge stale `.o`/`.gcda` on config flips, split debug symbols (`dsymutil`/`.dSYM`, `--add-gnu-debuglink`, `-gseparate-dwarf`), use reentrant `_r` APIs (`localtime_r`), and gate on zero-leak exit checks.

## 3. Concurrency & UI/Main Threading

- Prefer sequenced queues and `std::jthread` (`stop_token`) over raw threads. Under locks: use `std::scoped_lock` (`// covers ...`) and **swap/move work into a stack local under the lock** before running I/O or callbacks unlocked. Never use `volatile` for sync (`std::atomic` with explicit memory order only); coalesce latest-only UI jobs and post worker results asynchronously without blocking the main thread.

## 4. Hardening, Security Audit & Wasm/FFI ABI

- **Flags & sanitizers**: `-Wall -Wextra -Wpedantic -Werror -Wconversion -Wsign-conversion -Wformat=2` (+ Clang `-Wunsafe-buffer-usage`, `-D_LIBCPP_HARDENING_MODE=_LIBCPP_HARDENING_MODE_FAST`), `-D_FORTIFY_SOURCE=3` (**requires `-O1`+**; verify `_chk`/`__stack_chk`/`GNU_RELRO` in binaries—`-O0` and `-FORTIFY_SOURCE` typos silently no-op!), `-fstack-protector-strong -fstack-clash-protection -ftrivial-auto-var-init=zero -fPIE -pie -Wl,-z,relro,-z,now -Wl,-z,noexecstack`. Run `ASan+UBSan` (`-fno-sanitize-recover=all`), `TSan`, and Clang `MSan` in **separate mutually exclusive CI lanes**.
- **Memory, math, format & secrets**: signed overflow is UB (compilers elide `count + 1 < count`—check before math / `std::in_range`, guard negative `int -> size_t` and `count * sizeof(T)` overflow); literal format strings on `*printf`/`syslog` (`"%s", msg`); NUL-terminate `strncpy` and check `r < 0 || (size_t)r >= cap` on `snprintf`; `{}`-zero wire structs to stop padding leaks; `open`+`fstat` over `access`+`open`; async-signal-safe handlers only. Wipe secrets with `explicit_bzero`/`SecureZeroMemory`/`memset_s`/`OPENSSL_cleanse`/`sodium_memzero` (plain `memset` is DSE-elided at `-O1`+); `CRYPTO_memcmp`/`sodium_memcmp` + `O0..Oz` multi-arch asm checks.
- **FFI & Emscripten Wasm**: wrap idiomatic C++ `fn` in `noexcept` `try/catch` `ffi_fn`/`wasm_fn` returning structured errors (**zero** cross-ABI exception unwinding, **never** return `.c_str()` on a temporary!). **`sizeof(wchar_t)` is `4` (UTF-32) on Linux/macOS/Emscripten vs `2` (UTF-16) on Windows/JS**—marshal synchronous `(ptr, len)` UTF-8 or `char16_t`/`uint16_t` UTF-16 slices, and run `-sMODULARIZE=1 -sEXPORT_ES6=1 -sENVIRONMENT=worker` Asyncify/pthread Wasm in dedicated Web Workers.
