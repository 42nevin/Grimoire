# <Task ID> — Handoff

> Include only applicable sections; raw logs stay at the evidence path. Do not schedule downstream tasks.

## Result
- Task / plan rev / segment / mission: `<values>`
- Root config: `<observed config; unknown stays unknown>`
- Start / result SHAs: `<full SHAs or reason for no commit>`
- Frozen inputs: `<SHAs / artifact revisions>`
- Outcome: `<submitted | verified for named scope | partial | blocked>`
- Delivered behavior & real consumer: `<concise summary>`
- Baseline differences / unrelated failures: `<details or none>`

## Verification
| Check | Result SHA/state | Command / flow | Outcome (`passed\|failed\|not run\|blocked\|out of scope`) | Evidence |
| --- | --- | --- | --- | --- |
| `<check>` | `<SHA>` | `<cmd>` | `<outcome>` | `<path>` |

## Adjustments & Limits
| Approved simplification | Location | What evidence does NOT establish | Restoration owner |
| --- | --- | --- | --- |
| `<adjustment or none>` | `<path>` | `<limit>` | `<scope>` |

## Command Evidence (Keep ONLY One)
- **`foundation`**: released contracts, end-to-end consumer proof, compatibility limits.
- **`prototype`**: entry points, run command, interface/merge assumptions, real vs fixture metrics, source SHA, limits.
- **`integration`**:

| Source/base SHA | Merge/ancestor evidence | Repairs & preserved behavior | Combined check | Disposition (`merged-and-checked\|merged-unverified\|unmerged`) |
| --- | --- | --- | --- | --- |
| `<SHA/SHA>` | `<commit>` | `<proof>` | `<evidence>` | `<state>` |

- **`productization`**:

| `S` clause | Frozen `I`/source | Decision (`keep\|adapt\|rewrite\|independent`) | `P` consumer & SHA | Product evidence / remaining owner |
| --- | --- | --- | --- | --- |
| `<ID>` | `<SHA/path>` | `<decision + reason>` | `<SHA/path>` | `<evidence/deferral>` |

## Blockers & Consumer Notes
`<Smallest blocking decision with evidence, affected scope, preserved work (blocked ≠ success); plus interface changes, stale assumptions, and evidence refs for downstream consumers—no model selection or dispatching.>`
