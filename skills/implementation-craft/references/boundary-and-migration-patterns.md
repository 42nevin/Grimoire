# Boundary, Seam, Assertion, and Lifecycle Appendix

Unique implementation traps complementing [implementation-craft](../SKILL.md) (see `SKILL.md` for FCIS rules, owned cutovers vs. SemVer, boundary parsing, recovery, lifecycle order, and codegen/build hygiene).

## 1. Layer Test & Assertion Nuances

- **Transactional Shell vs. Outer Adapter**: test transactional shells against real temp storage or a deterministic simulator/VFS preserving atomic commit/rollback; confine fake/stub traits (`MockCtrl`) strictly to narrow outer adapters (HTTP, OS/hardware, RPC), never core.
- **IPC rejection & `ALWAYS`/`NEVER` coverage**: on untrusted IPC violations emit explicit protocol rejection (`ReportBadMessage` / typed `Err`) and `return` immediately; `ALWAYS(cond)` / `NEVER(cond)` trap in test builds, fold cleanly in MC/DC coverage builds, and run trivial safe fallbacks in release (never leave untested complex recovery or unannotated dead coverage branches).

## 2. Language-Specific Teardown & Callback Traps

- **Cross-language field destruction order**: invalidate observers on their owning sequence and drain before free—never assume one field drop order across languages or rely on drop order alone for in-flight callbacks:
  - *C++*: ordinary members destruct in **reverse declaration order** (declare owners first, `WeakPtrFactory`/observers last).
  - *Rust*: struct fields drop in **declaration order** *after* `Drop::drop` runs.
- **Self-destroying callbacks & base ctors**: keep `Once` callbacks move-only; move a self-destroying `RepeatingCallback` onto the stack before calling `Run()`; never register active listeners inside a base constructor before subclass state initializes.

## 3. Codegen, Artifact Ownership & Build Hygiene

| Artifact Class | Canonical Owner | Required Verification | Forbidden Shortcut |
| --- | --- | --- | --- |
| **Vendored Snapshot** (`Import/`, `vendor/`, amalgamations) | Upstream repo & release pipeline | Diff stale imports first → fix upstream → regenerate release → import → build & test downstream consumer | Hand-patching `Import/` or re-patching before diffing stale imports |
| **Code / Schema / RPC Generator** | Generator source + schema/AST input (acyclic pre-runtime) | Bust untracked caches → repeated `0`-diff loop → downstream `tsc --noEmit` / optimized build / live RPC + round-trip & malformed-input rejection + negative control | Trusting generator `exit 0`, depending on generated runtime to build generator, or pointer-address/hash ordering |
| **Tracked Build Manifest & Script Phases** (`makefile`, inventory, build plugins) | Manifest generator & explicit DAG inputs/outputs (or depfiles) | Identical tracked output across hosts; write only on byte change; measure clean, incremental, and zero-change rebuilds separately; aligned sibling compiler flags | Hand-editing generated manifests, always-out-of-date phases, Debug uploaders, or weakening safety/concurrency flags |
| **Packaged Bundle** (release zip, multi-file `dist/`) | Packaging script over single inventory | Validate every source artifact (incl. last) and destination upfront before mutating outputs; report only executed OS/arch/engine targets (`untested` otherwise) | Partial file-by-file overwrites on mid-bundle error or claiming unexecuted OS/browser targets |
