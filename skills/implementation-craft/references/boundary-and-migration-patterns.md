# Boundary, Seam, Assertion, and Lifecycle Patterns

## 1. Core vs. Outer Adapter Seams

| Layer | Owns | Test & Mock Rule |
| --- | --- | --- |
| **Functional Core** | Domain types, parent state machines (`if`s up), pure batch leaves (`for`s down), `&mut self` transitions | Direct value tests; **zero** mock-I/O traits (`MockCtrl`), bounded-path recursion, or mid-write hooks |
| **Transactional Shell** | Atomic DB/file writes, bounded batch pacing, lease checks, storage/IPC commit | Real temp storage or deterministic simulator/VFS preserving atomic commit/rollback |
| **Outer Adapter** | Third-party HTTP, OS/hardware, RPC (`rust-craft` seams) | Narrow outer trait; fake/stub allowed without entering core |

## 2. Owned Cutover vs. Published SemVer

| API Ownership | Action | Forbidden |
| --- | --- | --- |
| **Repo owns all callers** | Migrate all callers + tests and delete old symbol in one wave | Internal `#[deprecated]` shims, dual flags, dead compat tests |
| **Published external API** | Preserve signature/behavior in major series; `#[deprecated(since, note)]` at outer facade until major bump | Breaking patch/minor deletes or SemVer shims inside domain core |

## 3. Boundary Parse vs. `assert` vs. `ALWAYS`/`NEVER`

| Case | Mechanism | Behavior | Forbidden |
| --- | --- | --- | --- |
| **Untrusted / lower-priv IPC** | Single-pass parse; copy shmem first; checked size math | Reject (`ReportBadMessage` / typed `Err`) + **immediate `return`** | `CHECK`/`assert`/`.unwrap()`, trusting peer origin/path/flags, unzeroed padding |
| **Proven internal invariant** | Paired pos/neg `assert(a); assert(b);` + `const` layout asserts (pre-write & post-read) | Halts at bug origin before durable corruption (`0` UB) | Compound `assert(a && b)`, unproven `assert`, silent `Default` masks |
| **Unproven likely invariant** | `ALWAYS(cond)` / `NEVER(cond)` + simple `return Err(...)` | Traps in test builds; folds in MC/DC builds; safe fallback in release | Untested complex recovery or unannotated dead coverage branches |

## 4. Sequence, Callback & Teardown Matrix

| Hazard | Rule | Anti-Pattern |
| --- | --- | --- |
| **Lock contention / UI stall** | Single-sequence ownership; perform I/O off-lock and lock only to swap state | Disk/net I/O under UI-shared mutex or holding locks across callbacks |
| **Callback self-destruction** | Move-only `Once` callbacks; move self-destroying `Repeating` callback to stack before `Run()` | `RepeatingCallback` owning single-use resources or unproved raw `this` |
| **Destructor dangling ptrs** | Invalidate observers on their owning sequence and drain before free. Ordinary C++ members destruct in reverse declaration order (owner first, `WeakPtrFactory` last); Rust struct fields drop in declaration order after any `Drop::drop` | Assuming one field order across languages or relying on order alone for in-flight callbacks |
| **Ctor / `Stop()` / reentry** | Passive ctor; `Stop()` marks terminal → cancels waits → drains callbacks (deferred if reentrant) → closes handles; commit cursors before nested pumps & revalidate live `HEAD`/path/gen | Listeners started in base ctor, self-join deadlocks, post-callback cursor updates |

## 5. Codegen, Artifact Ownership & Build Hygiene

| Artifact Class | Canonical Owner | Required Verification | Forbidden Shortcut |
| --- | --- | --- | --- |
| **Vendored Snapshot** (`Import/`, `vendor/`, amalgamations) | Upstream repo & release pipeline | Diff stale imports first → fix upstream → regenerate release → import → build & test downstream consumer | Hand-patching `Import/` or re-patching before diffing stale imports |
| **Code / Schema / RPC Generator** | Generator source + schema/AST input (acyclic pre-runtime) | Bust untracked caches → repeated `0`-diff loop → downstream `tsc --noEmit` / optimized build / live RPC + round-trip & malformed-input rejection + negative control | Trusting generator `exit 0`, depending on generated runtime to build generator, or pointer-address/hash ordering |
| **Tracked Build Manifest & Script Phases** (`makefile`, inventory, build plugins) | Manifest generator & explicit DAG inputs/outputs (or depfiles) | Identical tracked output across hosts; write only on byte change; measure clean, incremental, and zero-change rebuilds separately; aligned sibling compiler flags | Hand-editing generated manifests, always-out-of-date phases, Debug uploaders, or weakening safety/concurrency flags |
| **Packaged Bundle** (release zip, multi-file `dist/`) | Packaging script over single inventory | Validate every source artifact (incl. last) and destination upfront before mutating outputs; report only executed OS/arch/engine targets (`untested` otherwise) | Partial file-by-file overwrites on mid-bundle error or claiming unexecuted OS/browser targets |
