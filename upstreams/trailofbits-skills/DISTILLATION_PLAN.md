# Distillation Plan: `trailofbits/skills` (`plugins/rust-review`)

- **Upstream**: `https://github.com/trailofbits/skills.git` (`main` @ `c8b882174a4a67ef0ff56ea9eb1f02fd62e764e5`)
- **Partition Axis**: Separate host-agnostic security audit methodology and cross-language stack/boundary defect classes (Public Skills) from Rust's 15-cluster / 69-bug-class soundness, concurrency, async, arithmetic, and FFI audit rules (`skills/rust-craft/`), while excluding Claude Code-specific plugin orchestration ceremony (`CLAUDE_PLUGIN_ROOT`, `TaskCreate`, background cache-primer quirks).

## 1. Public Skills Distillation
- **`skills/defensive-code-assessment/`** (`SKILL.md` + `references/ipc-and-memory-boundary-checks.md`):
  - Two-scope audit separation (`finding_scope_root` for filing vs. `context_roots` for caller/manifest/mitigation reachability).
  - Threat-model-calibrated severity (`REMOTE` vs. `LOCAL_UNPRIVILEGED` vs. `BOTH`), keeping genuine hardening gaps deterministic (`TRUE_POSITIVE` at `LOW`, never oscillating with `FALSE_POSITIVE`).
  - Three-stage recursive-depth uncatchable stack-overflow DoS (`parse/deserialize` vs. `format/display/serialize` vs. recursive `Drop`/destructor chains), release-elided `debug_assert!` safety guards, and rooted `Path::join` base replacement.

## 2. Self-Maintained Rust Skill (`skills/rust-craft/`)
- **`SKILL.md` + `references/unsafe-concurrency-and-ffi-audit.md`**: Consolidates all 15 Trail of Bits Rust audit clusters (`URAPI` safe-fn soundness obligation, `DEBUGSAFETY`, `TRANS`, `PTRCAST` Strict-vs-Exposed provenance pairing & fat-to-thin truncation, `REPRC` vs bare `#[repr(packed)]` & `PACKEDREF`, `ENUMUB` discriminant/niche UB, `UNINITREAD`/`SETLEN`/`INVFREE`/`DFREE`/`PANICUNWIND`, `DLOCK` scrutinee guard extension, `ABBA`, `CONDVAR`, `ONCEREENTRY`, `REENTRANT` POSIX signal handlers, `ATOMICRACE`/`UNSAFESYNC`/`SHMRACE`/`STATICMUT`, `ARITHOFL` release silent wrap vs unconditional `/` `%` div-by-zero panics, `STRSLICE` UTF-8 boundary panics, `RECURSEDES`/`RECURSEFMT`/`RECURSEDROP`, `CSTRDANGLE`/`REPRCPAD`/`FOREIGNDROP`/`CLOSUREFFI`/`DYNFFI`, `ASYNCBLOCK`/`CANCELSAFETY`/`SELECTBIAS`, and `ORDEQHASH`/`KEYMUT`/`TRAITADV`).
