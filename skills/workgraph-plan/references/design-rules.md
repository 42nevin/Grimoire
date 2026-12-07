# Design Rules: Boundaries, Model Fit & Segments

Planning reference only (never copy into executor task packets).

## Five Independent Axes
1. **Scope** (outcome, protected behavior, owned decisions)
2. **Mission** (`foundation` | `prototype` | `integration` | `productization`)
3. **Prerequisites** (real inputs required to start)
4. **Root capability** (model/tool fit for remaining decisions)
5. **Segment** (product checkpoint target)

Name tasks by outcome; mission never implies cheapness or model rank.

## Boundary-First Decomposition & Behavioral Slices
Before assigning models, verify: (a) independently checkable without reconstructing all of `S`? (b) real existing seam vs design hypothesis? (c) would splitting force repeated cross-owner semantic negotiation? (d) does `I`/`P` gain more than specification/review overhead?
- Keep tightly coupled state, identity, history, or persistence decisions under one root (separate files ≠ independence).
- **Complete behavioral slices (vertical, not layer-by-layer)**: bundle affected model, commands, persistence, real consumer/projection, fixtures, and tests together. Model-only -> wiring -> postponed test migration is not an accepted sequence.
- **Hard cuts**: pick the smallest coherent replacement boundary covering producers, consumers, formats, and fixtures; retire superseded paths in that cut while preserving refusal/data-safety contracts.
- **Exit evidence**: name real behavior, required compilation/regression checks, and difficult baseline scenarios. Building or a narrow test never closes an exit while required fixture migration, compilation, or mandatory gates remain open.

## Model Fit (After Boundaries)
| Dimension | Check |
| --- | --- |
| Semantic uncertainty | Interpreting product intent vs applying settled rules? |
| Coupling | Own full outcome without altering another task's contract? |
| Verification | Automated tests expose errors vs deep domain review needed? |
| Consequence | Touches saved data, permissions, identity, or critical history? |
| Environment | Can this root actually run required compilers/native tools? |
| Total effort | Will prep, review, rework, `I` repair, and `P` port exceed savings? |

Advisory review adds scrutiny but cannot substitute for a capable writer on unresolved architecture; never assume a weaker root knows when to escalate. State unverified host model configs as unknown.

## Segments & Product Continuity
Choose segment exits for useful testable product capability or risk retirement—not exhausted tokens or finished prototypes.

```text
C0 -> [Seg 1: A1 + prototypes -> I1 ; clean A1 -> P1 -> accepted C1]
   -> [Seg 2: A2 (if needed) + prototypes -> I2 ; clean C2 -> P2 -> ...] -> S
```

- `C2` is an explicit clean product commit retaining accepted `P1` + new `A2` (not `I1`/`I2`).
- Multiple merge batches (`I1a -> I1b`) stay within one segment; do not disguise one giant `I/P` pipeline as segments.
- Prefer segment-local `I` branches; worktrees are execution resources, not permanent semantic roles.

## Requirement Continuity & Semantic Change
Every `S` clause is owned by a `P` scope, evidenced as accepted, or explicitly deferred by the Principal—never count prototype lines or merges as product completion.
- On settled-semantics changes: inventory affected behavior, producers/consumers, fixtures/tests, and evidence; mark affected plans/evidence **`stale`**; preserve unchanged work and prior accepted `P` regression scope; revise affected slices/deps/exits before resuming dependents.
- Routine choices inside settled contracts need no replanning. Budget `I` and `P` as real engineering work; never silently collapse an explicitly requested `I/P` separation.
