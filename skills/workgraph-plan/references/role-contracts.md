# Compiling a mission-specific task packet

Use the common task template and add only the chosen mission's section below.
There is exactly one active mission per released task. A role change, including
I becoming P, requires a revised assignment rather than a judgment by the executor.

The reusable execution procedures live in the separate `workgraph-execute` skill.
Copy concrete task decisions into the packet; do not copy a full planning tutorial.

## Foundation

Specify the contracts this task must establish, architectural choices it may make,
and behavior already settled by S. Name at least one real end-to-end consumer and
its test. State the exact evidence needed to release its output to dependents.
If this task itself resolves a design question, bound that authority explicitly;
not every architecture question requires pausing for approval.

Default product safety obligations remain. Unrelated future-proofing is out of
scope. A type library with no live consumer is not an accepted running foundation
unless the Principal explicitly requested only that narrower result.

## Prototype

Specify implemented behavior, its I consumer or runnable harness, real dependencies,
and the decisive question the prototype must answer. It must be useful code, not
an unbounded research exercise or deliberately abandoned scaffold.

Add a task-local table:

| Requirement | Approved simplification | Isolation | Evidence/claim limit | Product restoration obligation |
| --- | --- | --- | --- | --- |
| Example: persisted recovery, outside this prototype's test question | Disposable in-memory store | No production data; fixture-only harness | No durability/recovery claim | Implement and qualify real recovery in the named P scope |

Examples are not granted permissions. Remove the row unless approved for the task.
Where repository policy mandates a gate, either satisfy it or obtain an authorized
scoped exception before release. Full-product polish, scale, and broad compatibility
may be excluded; truthfulness, the task's core invariants, safe data access, and
meaningful local tests may not be discarded merely to make it a prototype.

A simplification that bypasses the decisive question invalidates the task. Failure
results may still inform planning, but do not label a failed implementation a checked
prototype. The task's model may be economical or strong; mission does not decide it.

## Integration

List exact approved prototype heads and source bases, any inherited simplifications,
per-contribution smoke paths, and combined-system checks. Include every assigned
contribution, not just those expected to merge easily. Prefer an explicit merge order;
local order changes are allowed only if the task grants them and no prerequisite
or behavioral choice changes.

Authorize real history-preserving merges into the assigned I branch. Define the
allowed repairs: build/runtime defects, interface adaptation, coherent wiring, and
equivalent duplicate glue. Require each contribution's behavior to survive.
I is not authorized to discard approaches or replace the combined result with a
clean-room product implementation. Material incompatible choices return as blockers.
An I pass demonstrates the declared combined scope, not full S compliance.

## Productization

Specify the actual clean start commit and frozen I snapshot(s). The clean start
retains required earlier P results and new foundation work for this segment; it is
not I. Later slices may continue from a verified current P commit.

Name this task's S requirements, protected earlier product behavior, and restoration
obligations inherited from prototype simplifications. Allow selective keep/adapt/
rewrite/independent implementation. Good code can be reused intact. Rejecting source
code does not remove the requirement it attempted.

Specify independent S-derived and cross-feature acceptance, relevant history/storage/
native/security gates, and exactly which requirements remain assigned to later
segments. Do not turn prototype-local evidence into product acceptance. Whole-I
merges or tree replacement are not selective productization.
