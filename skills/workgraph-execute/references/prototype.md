# Command: `prototype`

Shared `SKILL.md` rules apply unchanged.

- **Job**: deliver a credible, runnable contribution for the assigned question/behavior, **ready to merge into the named `I` candidate** (never leave broken code assuming a later model will fix it). Prototype = scope/evidence level, not weak code or model rank.
- **Adjustment table first**: apply **only** named approved simplifications (with claim limits & isolation from real user data/protected behavior).

| Allowed when explicitly scoped | Never justified by "prototype" |
| --- | --- |
| Synthetic extents for geometry test | Claiming measured-text reflow works from synthetics |
| Disposable in-memory store for input test | Claiming durability/recovery or touching real user data |
| Declared input subset | Silently returning wrong results on unsupported inputs |
| Deferring unrelated polish/perf tuning | Omitting the real consumer needed to answer the task |
| Explicit diagnostic for known boundary | Turning a failing invariant into a silent no-op |

- Never self-waive mandatory repo checks, security, data safety, core invariants, or decisive tests (escalate if a shortcut invalidates the decisive question).
- **Execute & verify**: build against pinned inputs/allowed interfaces (no replacement foundation); resolve local build/test failures yourself (`I` handles composition, not unfinished prototypes). Failed approaches yield preserved failure evidence marked incomplete/disproved (never "checked prototype").
- **Deliver for `I`**: frozen source SHA, base SHA, entry points, runnable checks, interface/merge assumptions, full adjustment ledger (real vs fixture results separated). Never self-merge into `I` or continually rebase without a revised release.
