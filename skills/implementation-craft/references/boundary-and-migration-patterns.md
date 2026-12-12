# Boundary, Seam, and API Migration Patterns

On-demand lookup for `implementation-craft`.

## 1. Core vs. Outer Adapter Seams

| Layer | Owns | Test & Mock Rule |
| --- | --- | --- |
| **Functional Core** | Domain types, state machines, `&mut self` transitions, pure diffs | Direct value tests; **zero** mock-I/O traits (`MockCtrl`) or mid-transaction hooks |
| **Transactional Shell** | Atomic DB/file writes applying core decisions to storage/IPC | Real temp storage or in-memory engine preserving atomic commit/rollback |
| **Outer Adapter** | Third-party HTTP, OS/hardware, RPC (`rust-best-practices` seams) | Narrow trait at outer edge; fake/stub allowed without leaking into core |

## 2. Owned Cutover vs. Released Semver

| API Ownership | Action | Forbidden |
| --- | --- | --- |
| **Repo owns all callers** | Subtract legacy path, migrate all callers + tests, delete old symbol in one wave | Internal `#[deprecated]` wrappers, dual flags, or dead compatibility tests |
| **Published external API** | Keep signature/behavior in major version; `#[deprecated(since, note)]` at outer facade until major bump | Silent breaking edits or scattering Semver shims inside domain core |

## 3. Boundary Validation vs. Internal Faults

- **Untrusted boundary**: parse once into validated types/enums; return typed errors for expected external failures; parse/validate synchronously on the request path before queuing async work.
- **Internal invariant breach**: make unrepresentable via types, or assert/panic with context at origin—never clamp or silently default.

## 4. Async Lifecycle & Reentrant Commit Matrix

| Hazard | Required Rule | Anti-Pattern |
| --- | --- | --- |
| **Base-constructor callback race** | Construct passively; expose `Start()` after most-derived initialization completes | Starting listeners or background callbacks inside a base constructor |
| **`Stop()` vs active callbacks / stack owners** | Unregister unstarted waits + wait for started callbacks before closing handles; stop transports before stack channel wrappers destruct | Test `sleep()` workarounds or assuming callback owners live forever on the heap |
| **Callback-reentrant `Stop()`** | Mark terminal state & cancel pending work immediately; defer handle join/close to external `Stop()`/destruction | Waiting on the current callback worker thread from inside its own callback |
| **Nested / reentrant event pumping** | Advance cursors, consume one-shot pairing, and retire completed sequences *before* invoking user/UI callbacks | Updating cursors after callback return (corrupting nested FIFO or clearing newly started sequences) |
| **Stale external selection** | Re-read live external state (Git branch/`HEAD`, filesystem target, generation stamp) at mutation entry and reject mismatches cleanly | Mutating external state from a cached UI snapshot or disabling controls on stale cache |
