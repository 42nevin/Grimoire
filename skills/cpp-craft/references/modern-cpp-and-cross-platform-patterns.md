# Modern C++20/23 Idioms & Cross-Platform Patterns

## 1. Legacy-to-Modern Replacements

- Owning `new`/`delete` → `make_unique` / `make_shared`; re-wrapping `sp.get()` → pass `shared_ptr`/`weak_ptr` (prevents split-control-block double-free).
- `(const T*, size_t)` / `T[N]` → `std::span<const T>`, `std::array`, `std::string_view`; `union` / C cast / `reinterpret_cast` → `variant`, `static_cast`, `bit_cast`.
- Out-params / error codes → `[[nodiscard]] std::expected<T, E>` (C++23) / `optional<T>`; manual comparators → `operator<=> = default`; positional `{true, 30}` → `{.tls = true, .timeout_s = 30}`.
- SFINAE → `concept`/`requires`; manual iterator-erase loops → `std::erase_if` / `std::ranges`; `printf`/`ostringstream` → `std::format`/`print`.
- Raw `std::thread` / `mtx.lock()` → `std::jthread` (`stop_token`) + `std::scoped_lock`; `localtime`/`gmtime`/`strtok`/`strerror` → `_r` reentrant variants or `<chrono>`.

## 2. Lifetimes, Containers & Lambdas

1. **Reverse member destruction**: members destruct in **exact reverse declaration order**—declare owning handles/pools/vectors *above* raw/span borrows, subscriptions, and `WeakPtrFactory`.
2. **Mutation invalidation**: never keep `auto& x = vec[i]` across calls that may push/insert/erase/rehash; copy IDs or re-index.
3. **Lambda captures**: ban `[&]` on escaping/stored/async lambdas; prune unused outer captures in nested lambdas (`-Wunused-lambda-capture`); bind `[weak = weak_from_this()]` or cancel tokens instead of raw `this` on async queues.
4. **Move-only types**: `= delete` copy ctor/assign and `= default` `noexcept` moves on handle/buffer owners.

## 3. Headers, Amalgamation & Multi-Platform Builds

- **Headers & ODR**: explicit STL `#include`s (`<cstdint>`, `<cstring>`, `<utility>`, `<memory>`, `<optional>`, `<functional>`); zero file-scope `using namespace` or anonymous namespaces in headers; keep `.cpp` helpers `static`/anonymous-namespace (file-prefixed for unity/amalgamated builds) and group class methods contiguously.
- **Positive target guards, tracked manifests & IPC schemas**: test `_WIN32`/`TARGET_MSVC`, `__EMSCRIPTEN__`/`TARGET_WASM`, `__APPLE__`/`TARGET_APPLE`, and `__linux__`/`TARGET_GCC` explicitly ending with `#else #error "Unsupported target"` (`__clang__` is also true on `clang-cl` and `em++`); drop vacuous all-target guards, group backend `#include`s/factories/registrations inside one positive guard, keep inactive target files compiling cleanly, and keep ABI-layout workarounds behind positive guards. Keep tracked manifests (`makefile`, inventory) identical across hosts (ban host `clang -MM` paths in tracked makefiles; keep `-MMD -MP` `.d` depfiles untracked). Gate platform-only RPC methods in schema (`[EnableIf=...]`) with centralized `StructTraits` typemaps (forbid unindexed `FromWire` shims, dead `NOTREACHED()` cross-privilege stubs, and manual `kCount` sentinels).
- **Config hashing & split debug**: persist `COMPILER|CXX|FLAGS|LINK_FLAGS|TARGET|OBJECTS` (e.g., `Obj/.cpp-configuration`) to purge `.o`/`.d`/`.gcda` on native↔Wasm switches; split debug info post-link (`.dSYM` + `strip -S` on macOS, `--only-keep-debug` + `--add-gnu-debuglink` on Linux, `-gseparate-dwarf` on Emscripten).

## 4. Concurrency Patterns & C++26 Watchlist

- **Swap-under-lock**: `std::vector<Task> batch; { std::scoped_lock lk(mtx_); batch = std::move(pending_); }` then run `batch` unlocked to avoid reentrant deadlocks and lock-held I/O.
- **Latest-only coalescer**: single `pending_input_` slot + `running_` flag under mutex so workers drain only the newest UI/input snapshot.
- **C++26**: favor clean aggregates ready for static reflection; treat Contracts and `std::execution` cautiously until toolchain semantics stabilize.
