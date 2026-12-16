# Boundary, Seam, Assertion, and Lifecycle Patterns

On-demand lookup for `implementation-craft`.

## 1. Core vs. Outer Adapter Seams

| Layer | Owns | Test & Mock Rule |
| --- | --- | --- |
| **Functional Core** | Domain types, parent state machines (`if`s up), pure batch leaves (`for`s down), `&mut self` transitions | Direct value tests; **zero** mock-I/O traits (`MockCtrl`), recursion on bounded paths, or mid-transaction hooks |
| **Transactional Shell** | Atomic DB/file writes, bounded pull/batch pacing, applying core decisions to storage/IPC | Real temp storage or deterministic simulator/VFS preserving atomic commit/rollback |
| **Outer Adapter** | Third-party HTTP, OS/hardware, RPC (`rust-craft` seams) | Narrow trait at outer edge; fake/stub allowed without leaking into core |

## 2. Owned Cutover vs. Released Semver

| API Ownership | Action | Forbidden |
| --- | --- | --- |
| **Repo owns all callers** | Subtract legacy path, migrate all callers + tests, delete old symbol in one wave | Internal `#[deprecated]` wrappers, dual flags, or dead compatibility tests |
| **Published external API** | Keep signature/behavior in major version; `#[deprecated(since, note)]` at outer facade until major bump | Silent breaking edits or scattering Semver shims inside domain core |

## 3. Untrusted Input vs. Proven `assert` vs. Unproven `ALWAYS`/`NEVER`

| Situation | Mechanism | Release & Test Behavior | Forbidden |
| --- | --- | --- | --- |
| **Untrusted external / lower-privilege IPC input or state order** | Single-pass boundary parse into sum types/structs; copy shmem first; checked size math | Reject with typed error / `ReportBadMessage` + **immediate `return`** | `CHECK`/`assert`/`.unwrap()` (DoS crash), trusting client origin/path/flags, unzeroed padding bleeds |
| **Proven internal invariant (`TigerStyle` + `SQLite`)** | Paired positive + negative-space `assert(a); assert(b);` + `const` layout asserts (e.g., pre-write & post-read) | Halts on programmer bug instead of corrupting durable state (`0` UB) | Compound `assert(a && b)`, using `assert` as an unproven safety net, silent `Default` fallback |
| **Believed true/false without local proof (`SQLite`)** | `ALWAYS(cond)` / `NEVER(cond)` + simple inspectable recovery (`return Err(...)`) | Aborts in test builds to surface broken assumptions; passes `cond` through safely in release | Complex untested recovery blocks or leaving unreachable branches unannotated in MC/DC builds |

## 4. Sequence, Callback & Teardown Matrix

| Hazard | Required Rule | Anti-Pattern |
| --- | --- | --- |
| **Cross-thread lock contention / UI stall** | Bind mutable objects to one sequence (`SEQUENCE_CHECKER`/actor queue); compute/read disk off-lock and lock only to swap pointer/state | Blocking I/O on UI/IPC threads or holding mutexes across callbacks/disk I/O |
| **Callback ownership & self-destruction** | Default to move-only `Once` callbacks; if a `Repeating` callback can destroy `this`, move/copy it to stack before `Run()` | `RepeatingCallback` with single-use `Passed()` args, or `base::Unretained` without sequence-lifetime proof |
| **Member & observer dangling pointers** | Declare owning fields (`Box`/`unique_ptr`) *before* unowned borrows/`WeakPtrFactory` (reverse destruction order); clear observer/cyclic/C-API pointers atomically (`ExtractAsDangling`) before free | Unowned `raw_ptr` outliving an earlier-destructed owner field, or `WeakPtr` dereferenced/invalidated off-sequence |
| **Base-constructor & `Stop()` races** | Construct passively; on `Stop()` mark terminal, cancel waits, and join/drain active callbacks before closing handles (defer drain on callback reentry) | Starting listeners in base constructors, joining current callback worker from itself, or test `sleep()` |
| **Nested event pumps & stale selections** | Commit consumed cursors/one-shot state *before* callbacks that may spin inner modal/UI pumps; revalidate live external state (`HEAD`, path, generation) at mutation entry | Updating cursors after callback return, or mutating external resources from cached UI snapshots |
