# Modern C++20/23 Idioms & Cross-Platform Engineering Patterns

Synthesized from `GacUI/.github` (`Coding.md`, `Coding_MultiThreading.md`, `SourceFileManagement.md`, `Learning_Coding.md`, `makefile-cpp`), Trail of Bits `modern-cpp`, and Chromium C++ lifetime/threading guidelines. All guidance uses portable ISO C++20/23 without framework-private types.

## 1. Legacy-to-Modern Replacement Matrix

| Legacy / Hazardous Pattern | Modern ISO C++20/23 Replacement | Defect Class Eliminated |
| --- | --- | --- |
| Raw owning `new` / `delete` | `std::make_unique<T>`, `std::make_shared<T>` | Leaks, double-free, exception-path leaks |
| Re-wrapping `shared.get()` into a new smart pointer | Pass `std::shared_ptr<T>` / `std::weak_ptr<T>` by value/move | Split control blocks causing deterministic double-free |
| `(const T* data, size_t len)` / C `T arr[N]` | `std::span<const T>`, `std::array<T, N>`, `std::string_view` | Spatial out-of-bounds reads/writes, array-to-pointer decay |
| `union` / C-style `(Dst)x` / punning `reinterpret_cast` | `std::variant`, `static_cast<Dst>`, `std::bit_cast<Dst>` | Type-confusion UB, strict-aliasing miscompiles |
| Error codes + mutable out-parameters | `[[nodiscard]] std::expected<T, E>` (C++23), `std::optional<T>` | Unchecked return codes, partially-initialized outputs |
| Manual `== != < <= > >=` boilerplates | `auto operator<=>(const S&) const = default;` | Asymmetric comparator bugs, strict-weak-ordering UB |
| Positional aggregate init `Config{true, false, 30}` | Designated initializers `Config{.tls = true, .timeout_s = 30}` | Silent parameter-swap bugs across bool/int fields |
| SFINAE / `std::enable_if_t<...>` | C++20 `concept` + `requires` clauses | Opaque overload resolution traps |
| Raw `for (auto it = v.begin(); ...)` erase loops | `std::erase_if(v, pred)` / `std::ranges` algorithms | Iterator invalidation & off-by-one UAF |
| `printf` / `sprintf` / `std::ostringstream` chains | `std::format`, `std::print` / `std::println` (C++23) | Format-string vulnerabilities, buffer overflows, locale drift |
| `std::thread` + manual `join()` / raw `mtx.lock()` | `std::jthread` (`std::stop_token`) + `std::scoped_lock` | `std::terminate` on unjoined exception unwind, deadlocks |
| `localtime` / `gmtime` / `strtok` / `strerror` | `localtime_r` / `gmtime_r` (or `<chrono>`), `strerror_r` | Static-buffer data races across threads |

## 2. Lifetime, Container & Lambda Precision Rules

1. **Reverse member destruction order**: C++ destroys non-static data members in **exact reverse order of declaration**. Always declare owning handles/allocators/pools *above* raw/span observers, callback subscriptions, and weak-pointer factories so observers tear down while pointees remain live.
2. **Container mutation invalidation**: never retain `auto& elem = vec[i];` or map/tree references across helper calls that may mutate or grow the same container. Copy small IDs/handles out, or re-index after mutation.
3. **Lambda capture hygiene**:
   - Never capture `[&]` in any lambda stored in a member, posted to an event loop/thread pool, or returned from a function.
   - When nesting lambdas, capture only the variables each inner lambda actually uses (Clang `-Wunused-lambda-capture` under `-Werror` rejects speculative outer-to-inner captures).
   - When capturing `this` in an async callback, bind a `std::weak_ptr` (`[weak = weak_from_this()]`) or sequence-verified cancel token rather than assuming `this` outlives the queue.
4. **Move-only aggregates**: for structs owning non-copyable handles or large buffers, explicitly `= delete` copy construction/assignment and provide `noexcept` move operations (`= default`), transferring ownership with `std::move` rather than silent deep copies.

## 3. Translation-Unit, Header & Multi-Platform Build Discipline

- **Header minimalism & STL portability**: standard library headers transitively include different headers across MSVC STL, libstdc++ (GCC), and libc++ (Clang/Apple/Emscripten). Always `#include` `<cstdint>`, `<cstring>`, `<utility>`, `<memory>`, `<algorithm>`, `<optional>`, and `<functional>` explicitly where used.
- **Amalgamation & ODR readiness**:
  - Never place `using namespace ...;` at file scope in headers, and keep anonymous namespaces out of headers.
  - Keep TU-private helpers and constants `static` or inside an anonymous namespace in `.cpp` files, with distinct file-prefixed internal helper names when unity/amalgamated builds concatenate `.cpp` files.
  - Group all out-of-line non-template methods of a class contiguously in its `.cpp` implementation file so vtable emission and code navigation stay deterministic.
- **Positive target guards**:
  ```cpp
  #if defined(_WIN32)
      // Win32 implementation
  #elif defined(__EMSCRIPTEN__)
      // WebAssembly / Emscripten implementation
  #elif defined(__APPLE__)
      // Darwin / macOS / iOS implementation
  #elif defined(__linux__)
      // Linux implementation
  #else
  #   error "Unsupported target platform"
  #endif
  ```
  Note that `__clang__` is also defined by `clang-cl` on Windows and `em++` on WebAssembly—test `__EMSCRIPTEN__` and `_WIN32` / `_MSC_VER` explicitly in the intended precedence order.
- **Build configuration invalidation & debug-symbol separation**:
  - Persist the active build signature (`COMPILER|CXX|COMPILE_FLAGS|LINK_FLAGS|TARGET|OBJECTS`) inside the build directory (e.g., `Obj/.cpp-configuration`) and purge `.o`, `.d`, `.gcda`, `.gcno` whenever the signature changes—especially when switching between native (`clang++`/`g++`) and WebAssembly (`em++`) targets.
  - Strip debug info into companion artifacts post-link (`dsymutil bin -o bin.debug && ln -sfn bin.debug bin.dSYM && strip -S bin` on macOS; `llvm-objcopy --only-keep-debug` + `--add-gnu-debuglink` on Linux; `-gseparate-dwarf=app.debug.wasm -sSEPARATE_DWARF_URL=app.debug.wasm` on Emscripten) so binaries stay compact while crash symbolication remains exact.

## 4. Concurrency & Coalescing Executor Patterns

- **Swap-out queue draining**:
  ```cpp
  std::vector<Task> batch;
  {
      std::scoped_lock lock(queue_mutex_); // covers pending_tasks_
      batch = std::move(pending_tasks_);
  }
  for (auto& task : batch) {
      std::move(task)(); // runs unlocked: cannot deadlock on reentrant enqueue
  }
  ```
- **Latest-only coalescing background executor**: when UI/input events submit high-frequency recomputation jobs where only the newest snapshot matters, store a single `pending_input_` slot + `running_` bool under a mutex; a worker loop steals the newest `pending_input_` until empty instead of queueing $N$ obsolete jobs.
- **C++26 watchlist**: plan data structures to benefit from C++26 static reflection (eliminating macro/codegen serialization boilerplate as compiler support matures in GCC 16+/Clang), while treating C++26 Contracts (`pre`/`post`/`contract_assert`) and `std::execution` cautiously until toolchain and virtual-dispatch semantics stabilize.
