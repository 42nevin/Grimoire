# <Task ID> — <concrete outcome>

> Planner template, contract `wg-task/1`. Fill required fields, remove drafting
> instructions, and add only this mission's task-specific section. A released task
> must be executable without the planning skill, global graph, or old conversation.

## Assignment

| Field | Value |
| --- | --- |
| Contract / plan revision | wg-task/1 / <revision> |
| Status and execution authorization | <draft/ready; Principal's release/launch instruction> |
| Task / segment | <descriptive task ID> / <segment ID, label only> |
| Mission | <foundation / prototype / integration / productization; exactly one> |
| Assigned root | <selected model/configuration; no model-fit essay> |
| S authority | <exact paths, relevant sections, revisions; approved amendments> |
| Repository / assigned branch / worktree | <repository locator; branch; approved relative worktree path> |
| Base commit / expected start commit | <full SHA> / <full SHA; same on new worktree, current task head on resume> |
| Prerequisite evidence | <exact result, released interface, or none> |
| Source inputs | <immutable prototype heads for I, I snapshot(s) for P, or local inputs> |
| Allowed writes and operations | <source/test/docs scope; local Git actions; allowed scratch/build/evidence locations> |
| Review and environment gates | <required/on-trigger/not required; risk, capability, native/UI ownership> |

Branch names are locators, not frozen inputs. A continuing task reports its actual
start head and preserves earlier accepted work. No unrequested push, release,
deployment, history rewrite, branch cleanup, or live data migration is authorized.

## Mission and observable result

<What this root must deliver and who/what consumes the result. Explain the local
purpose, including whether success means a running foundation, checked prototype,
combined I candidate, or accepted product capability. Do not explain decomposition.>

## Behavior, contracts, and protected invariants

<Assigned requirements and compact semantic baseline: relevant ownership/authority,
identity, deletion, selection/editing domains, history and protected current behavior.
Include difficult scenarios with expected outcomes; reference existing approved detail.
Name real APIs/source entry points and error behavior, not speculative interfaces.>

<Unresolved product choices are not instructions to guess. State which architectural
or local design decisions this task may make independently.>

## Scope and specific adjustments

- In scope: <complete outcome owned here>
- Out of scope: <actual exclusions; preserve required existing behavior>
- Role-specific inputs/obligations: <insert only the selected mission's concrete fields>

| Requirement or gate | Approved adjustment, or none | Reason and isolation | Evidence limit | Restoration owner/condition, if deferred |
| --- | --- | --- | --- | --- |
| <specific item> | <precise approved relaxation> | <boundary> | <what is not proved> | <named P scope or decision> |

No blanket "prototype exceptions." An empty adjustment set means no relaxation.
Mandatory repository policy needs an authorized scoped exception where applicable;
the mission label cannot waive it. I lists inherited limitations. P restores the
relevant product requirements instead of inheriting prototype waivers.

## Implementation boundaries

<Name complete behavior slices and their affected model/command/persistence,
consumer/projection and fixture/test coverage, where applicable to this mission.
For a required hard cut, name the coherent replacement boundary and retired paths.
Keep important seams and hazards; leave routine coding, local research and debugging
to the root. Do not embed instructions to spawn writers, select models, repartition S,
or execute another task.>

## Acceptance

| Check | Exact command or observable flow | Expected result | Evidence location | Mandatory for this mission? |
| --- | --- | --- | --- | --- |
| <behavior/harness/review/native/combined/S case> | <real entry point> | <criterion> | <path> | <yes or approved exclusion reference> |

<Identify baseline failures, independent oracles, real consumers, required test-target
compilation and regression checks, and reviewer triggers. Tie evidence to candidate
source and each promised behavior. Tests skipped under an approved adjustment are
"not run/out of scope," never "passed." Mandatory unavailable checks remain unverified.>

A saved checkpoint can contain unfinished work. Accept a slice only when its promised
behavior and required gates are verified; a successful build or narrower test cannot
close it while required fixture migration, compilation or behavior checks remain open.

## Stop or return for a decision

<Concrete missing input, incompatible contract, protected invariant, unsafe access,
or required scope expansion. Ordinary local implementation failures remain the
root's responsibility to investigate and repair. For a change to settled product
semantics, report affected implemented behavior, consumers, tests and evidence for a
revised assignment before dependent changes. State any explicit budget boundary.>

## Delivery

Return actual start/result commits, a compact handoff, commands and outcomes,
limitations, pending requirements, and evidence. For I include merge ancestry and
behavior checks; for P include requirement-to-source-to-result dispositions. Name
only the necessary downstream input, not a plan to dispatch its executor.

## Root execution contract

Use `workgraph-execute` with this task and its selected mission profile. You own
all implementation, tests, configuration, documentation, debugging, and authorized
commits in this task. Tools and generators are allowed. Read-only advisers may
retrieve, research, evaluate, or independently review when useful and authorized;
they do not implement patches or write product changes. You assess and apply fixes.

Execute autonomously within this contract. Do not launch other tasks, choose another
root, change the mission, or partition the work into writer subagents. Do not
silently change source snapshots, S, shared authority, or permissions. A role label
never expands access. Explicit user instructions govern any workflow adjustment.

Keep commits meaningful and reviewable. Preserve user changes, hooks, isolated test
data, and current product behavior. Report evidence at its real level. Read only
the context needed for this task; the global work index and planning skill are not
prerequisites for execution.
