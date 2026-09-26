# <Task ID> — handoff

> Keep only applicable sections. This reports one task; it does not schedule the
> project. Raw logs live at the evidence location, not in this summary.

## Result

- Task / plan revision / segment / mission: <values>
- Root configuration: <actual observed configuration; unknown fields stay unknown>
- Start / result commits: <full SHAs; or no result commit and reason>
- Frozen source inputs: <SHAs and relevant artifact revisions>
- Outcome: <submitted / verified for named scope / partial / blocked>
- Delivered behavior and real consumer: <concise description>
- Known baseline differences or unrelated failures: <details or none>

## Verification

| Check | Result revision | Command or exercised flow | Outcome | Evidence |
| --- | --- | --- | --- | --- |
| <check> | <SHA/worktree state> | <command/flow> | <passed/failed/not run/blocked/out of scope> | <path> |

## Adjustments and limits

| Approved simplification | Where it is present | What the evidence does not establish | Required restoration/owner |
| --- | --- | --- | --- |
| <specific adjustment or none> | <code/path> | <limit> | <assigned scope> |

## Command evidence — keep only one

### `foundation`

<Released contracts, end-to-end proof, and remaining compatibility limits.>

### `prototype`

<Contribution entry points, how to run it, interface assumptions, real vs synthetic
measurements, source head for merging, and limitations.>

### `integration`

| Assigned source/base | I merge or already-ancestor evidence | Repairs and preserved behavior | Combined check | Disposition |
| --- | --- | --- | --- | --- |
| <SHA/SHA> | <commit/evidence> | <reason and proof> | <evidence> | <merged-and-checked / merged-unverified / unmerged> |

### `productization`

| S requirement | I snapshot/source or no source | Keep/adapt/rewrite/independent | P result and live consumer | Product evidence / remaining owner |
| --- | --- | --- | --- | --- |
| <ID> | <SHA/path> | <decision and reason> | <SHA/path> | <evidence or approved deferral> |

## Blockers or material decisions

<Smallest decision needed, evidence, affected scope, and preserved work. Do not label
blocked work successful. No blocker means none, not an invitation to invent one.>

## Necessary consumer information

<Actual interface changes, stale input assumptions, and result/evidence references.
Do not dispatch dependents, select their models, or reproduce the full workgraph.>
