# Mechanical AST & Static-Analysis Rule Authoring

Turn recurring review findings, architectural invariants, or security bug classes into low-false-positive mechanical checks (`semgrep`, `ast-grep`, CodeQL).

## 1. Test-First `semgrep` / `ast-grep` Rule Discipline

1. **Inspect AST before guessing patterns**: dump the target language AST (`semgrep --dump-ast --lang <lang> <file>` or `ast-grep --debug-query`) so metavariables match real CST/AST nodes across formatting/aliasing variations. Never use `languages: [generic]` when a native language parser exists, and keep **one rule per YAML file**.
2. **Paired positive + negative test fixtures first**: write `<rule-id>.<ext>` before simplifying patterns and run `semgrep --test --config <rule-id>.yaml <rule-id>.<ext>` (`100%` pass required):
   - **`# ruleid: <id>`**: direct hit + syntactic variants (aliasing, keyword args, multiline calls).
   - **`# ok: <id>` (mandatory)**: sanitized inputs, compile-time constants, safe wrapper APIs, and near-miss lookalikes.
   - **Ban `# todoruleid:` and `# todook:`**—unresolved test annotations mask false positives/negatives.
3. **Taint mode over brittle string matching**: whenever untrusted data flows from source to sink, use `mode: taint` (`pattern-sources`, `pattern-propagators`, `pattern-sanitizers`, `pattern-sinks`) instead of single-expression `$FUNC(...)` wildcards. When generalizing from a single known bug site (variant analysis) or porting a rule across languages, widen one step at a time in independent per-language test cycles and stop before false-positive noise exceeds `50%`.

## 2. CodeQL, Semgrep & SARIF Non-Vacuity ([../scripts/static_scan_guard.py](../scripts/static_scan_guard.py))

- **Build success != extraction completeness**: cached compiled builds (`cargo`, `xcodebuild`, `make`) exit `0` while CodeQL extracts `0` translation units—run `static_scan_guard.py codeql-db` to assert `finalised: true`, `baseline_loc > 0`, non-toolchain `src.zip` project files `> 0`, and bounded extractor error ratios (`<= 5%`), plus `semgrep-oversized` to catch `> 1 MB` source bundles silently skipped by Semgrep.
- **Explicit `.qls` suites, data extensions & SARIF §3.27.10 severity**: verify `.qls` suites resolve `>= 1` `.ql` query (`codeql-suite`) rather than passing bare pack names (`defaultSuiteFile` filters silently drop rules), add data-extension YAML models for custom request/DB/exec wrappers, and resolve SARIF severity via `result.level -> rule.defaultConfiguration.level -> "warning"` (`sarif-summary` / `sarif-merge` / `sarif-diff` on full normalized POSIX paths—CodeQL omits `result.level`, making naive `result.level == "error"` checks falsely green).
- **Apple Silicon `exit 137`**: on macOS `arm64`, `SIGKILL` (`137`) under CodeQL build tracing indicates an `arm64e` system-binary vs `arm64` tracer mismatch—use non-`arm64e` Homebrew compilers or Rosetta before degrading to `build-mode=none`.
