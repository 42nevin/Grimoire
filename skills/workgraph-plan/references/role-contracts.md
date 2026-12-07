# Mission-Specific Packet Additions

Include **only** the single active mission's section in a `wg-task/1` packet (role changes such as `I -> P` require a revised assignment from the Principal). Execution procedures live in `workgraph-execute`.

## `foundation`
- State contracts to establish, delegated architectural choices, settled `S` semantics, **at least one real end-to-end consumer + test**, and release evidence for dependents.
- Default safety obligations apply; no speculative abstractions or consumer-less type libraries unless explicitly requested.

## `prototype`
- State implemented behavior, `I` consumer or runnable harness, real dependencies, and the decisive question to answer (credible code for merging, not throwaway scaffolding).
- Include a task-local adjustment table (remove example row unless approved):

| Requirement | Approved simplification | Isolation | Evidence/claim limit | Product restoration obligation |
| --- | --- | --- | --- | --- |
| *Example: persisted recovery* | *Disposable in-memory store* | *Fixture-only; no prod data* | *No durability claim* | *Implement & qualify in named P scope* |

- Mandatory repo gates require an authorized scoped exception; never discard truthfulness, core invariants, data safety, or tests that answer the decisive question. Failed prototypes report failure honestly (never "checked prototype").

## `integration`
- List exact approved prototype heads + base commits, inherited simplifications, per-contribution smoke paths, combined-system checks, and explicit merge order (local reorder only if granted without behavioral change).
- Authorize real history-preserving merges into the `I` branch. Permitted repairs: build/runtime defects, interface adaptation, wiring, equivalent duplicate glue—**every contribution's behavior must survive**.
- Forbidden: discarding contributions, clean-room rewrites, blanket ours/theirs, or hiding incompatible product choices (return as blockers). `I` pass proves combined scope, not full `S`.

## `productization`
- Specify the actual **clean product start commit** (retaining accepted earlier `P` + segment foundation—never `I`) and frozen `I` snapshot(s).
- List assigned `S` requirements, protected earlier product behavior, and restoration obligations inherited from prototype simplifications. Allow selective `keep` | `adapt` | `rewrite` | `independent` (reuse good code; rejecting source never drops its `S` requirement).
- Specify independent `S`-derived, cross-feature, and required security/storage/native acceptance gates + deferred later-segment owners. Wholesale `I` merges or tree copies are not selective productization.
