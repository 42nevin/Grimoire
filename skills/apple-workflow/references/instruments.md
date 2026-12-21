# Instruments (`xctrace`), Memgraph, ETTrace & Xcode Build Optimization

Activate **only** when profiling, leak hunting, or build-speed tuning is explicitly requested.

## 1. Instruments & `xcrun xctrace`

- **Scope & authorization**: confirm attach vs launch vs system-wide, target device, duration, and Debug vs Release (**system-wide capture requires explicit user authorization**; never auto-escalate when `--attach` fails). Choose an unused `.trace` path (delete old bundles only if authorized) and narrow exports via signposts/time windows.
- **Quoted exit-gated capture** (never pipe/parse whitespace-fragile stdout or export failed captures):
  ```sh
  TRACE_OUTPUT="<unused path>.trace"
  if xcrun xctrace record --template "<template>" --attach "<proc>" --time-limit "<dur>" --output "$TRACE_OUTPUT"; then
    xcrun xctrace export --input "$TRACE_OUTPUT" --toc
  else
    exit $?
  fi
  ```
- **Epistemic rule**: hot frames, allocation spikes, main-thread hangs, and GPU stalls are **investigative leads, not proven causes**—correlate with build config, symbols, and source before claiming root cause.

## 2. Simulator Memgraph Leaks & ETTrace Flamegraphs

- **Memgraph leak workflow** ([../scripts/capture_sim_memgraph.sh](../scripts/capture_sim_memgraph.sh), [../scripts/summarize_memgraph_leaks.py](../scripts/summarize_memgraph_leaks.py)): drive the exact flow expected to release memory → capture `.memgraph` (`scripts/capture_sim_memgraph.sh --udid "$UDID" --bundle-id <id>`, wrapping `leaks --outputGraph=<run>.memgraph <sim-pid>`) → rank and inspect app-owned types via `scripts/summarize_memgraph_leaks.py <run>.memgraph --trace-limit 5` (`leaks --traceTree=<addr>` or `leaks --groupByType` + source check when self-cycles have no root path). Delete the retaining edge (lazy allocation != leak fix) and recapture the same flow on the same simulator proving that specific leaked type/path vanished.
- **ETTrace simulator profiling** ([../scripts/collect_app_dsyms.sh](../scripts/collect_app_dsyms.sh), [../scripts/analyze_ettrace_flamegraph.py](../scripts/analyze_ettrace_flamegraph.py)): build the exact simulator `.app`, temporarily link simulator-arch `ETTrace.xcframework` directly into the app target (never only tests/helpers), collect UUID-matched `.dSYM`s (`scripts/collect_app_dsyms.sh --app <App.app> --out-dir <dir>` via `dwarfdump --uuid`) for app + embedded frameworks, confirm `Starting ETTrace` on launch, profile **one** instrumented simulator app at a time (fixed localhost port), summarize `output_<thread>.json` active/inclusive stacks via `scripts/analyze_ettrace_flamegraph.py` (excluding Mach/RunLoop idle frames), and revert temporary ETTrace linkage afterward.

## 3. Xcode & SwiftPM Build-Speed Audit

Measure clean, cached-clean, single-file incremental, and **zero-change** builds separately (`xcodebuild ... -showBuildTimingSummary` or [../scripts/xcode_build_diagnostics.py](../scripts/xcode_build_diagnostics.py) `benchmark` / `typecheck` / `spm-pins`); **never** mutate project settings without developer approval and **never** flag language-safety choices (`SWIFT_STRICT_CONCURRENCY`, `SWIFT_UPCOMING_FEATURE_*`) as build-speed defects:

- **Debug vs Release settings**:
  - *Debug*: `SWIFT_COMPILATION_MODE=singlefile`, `SWIFT_OPTIMIZATION_LEVEL=-Onone`, `GCC_OPTIMIZATION_LEVEL=0`, `ONLY_ACTIVE_ARCH=YES`, `DEBUG_INFORMATION_FORMAT=dwarf` (skip `.dSYM` generation overhead locally), `ENABLE_TESTABILITY=YES`, `SWIFT_ACTIVE_COMPILATION_CONDITIONS` includes `DEBUG`, `EAGER_LINKING=YES`.
  - *Release*: `SWIFT_COMPILATION_MODE=wholemodule`, `SWIFT_OPTIMIZATION_LEVEL=-O`/`-Osize`, `GCC_OPTIMIZATION_LEVEL=s`, `ONLY_ACTIVE_ARCH=NO`, `DEBUG_INFORMATION_FORMAT=dwarf-with-dsym`, `ENABLE_TESTABILITY=NO`.
  - *All configs*: `COMPILATION_CACHE_ENABLE_CACHING=YES`, `SWIFT_USE_INTEGRATED_DRIVER=YES`, `CLANG_ENABLE_MODULES=YES` (benchmark `_EXPERIMENTAL_SWIFT_EXPLICIT_MODULES` before keeping).
- **Cross-target & SPM module variants**: hoist shared Swift flags (`SWIFT_OPTIMIZATION_LEVEL`, `SWIFT_COMPILATION_MODE`, `OTHER_SWIFT_FLAGS`) to project level—per-target overrides force duplicate `SwiftEmitModule` builds of shared SPM packages (`scripts/xcode_build_diagnostics.py spm-pins --project <App.xcodeproj>` flags branch-pinned remote packages that invalidate caching). Verify a package is actually linked in `project.pbxproj` (`XCLocalSwiftPackageReference` / `XCSwiftPackageProductDependency`) before recommending changes to unreferenced `Vendor/` directories, and measure build-tool plugin overhead on zero-change builds.
- **Run Script phases, dependencies & asset catalogs**: declare explicit input/output files or `.xcfilelist`s on every Run Script phase (eliminate `alwaysOutOfDate = 1`, skip crash-symbol uploaders/linters in Debug/Simulator, and ban formatters that touch mtimes without content diffs). Enable scheme Dependency Order, prune stale target dependencies, `DEFINES_MODULE=YES` with self-contained umbrella headers, split oversized `.xcassets` into separate resource-bundle targets (`CompileAssetCatalog` is single-threaded and uncached per target), and locate slow type-checks with `scripts/xcode_build_diagnostics.py typecheck --threshold 100` (`-Xfrontend -warn-long-function-bodies=100` / `-Xfrontend -warn-long-expression-type-checking=100`).
