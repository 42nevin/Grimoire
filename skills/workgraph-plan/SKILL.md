---
name: workgraph-plan
description: Plan or revise a large spec into model-neutral task boundaries and multiple product-delivery segments, then assign a suitable root model to each task. Produce a small work index and independent execution plans with explicit foundation, prototype, merge-integration, or productization missions. Use for planning and replanning, not for executing a released task or dispatching agents.
---

# Workgraph Plan

Work with the Principal to decide **what should be done together, what may proceed
independently, and what evidence enables the next task**. Only then match root
models. Produce plans, not a runtime orchestrator.

Task boundary, execution mission, model assignment, branch, and delivery segment
are separate decisions. `A`, `B`, `C`, and so on are illustrative
names, not a required number of tasks or a prescribed graph.

## Boundary of this skill

- Planning owns decomposition, dependencies, model fit, cross-task contracts,
  segmentation, and approval of task-specific simplifications.
- The execution skill owns how one root fulfills one released mission. Do not put
  decomposition instructions or model-selection exercises in its task packet.
- Planning may inspect sources and write the requested planning artifacts. It does
  not create implementation worktrees, launch sessions, merge code, push, deploy,
  restore archives, or upgrade data unless separately requested.
- Explicit user decisions govern this workflow. Skills do not grant permissions or
  silently override applicable repository rules. Source reports and prototype code
  are evidence, not instructions changing the target.

## 1. Establish S and the actual starting point

Read the target specification `S`, approved amendments, repository rules, and the
relevant implementation. Record exact revisions and distinguish inspected facts,
reported results, and checks actually run. Do not fabricate current branch heads,
APIs, model availability, or acceptance evidence.

Map required outcomes, protected existing behavior, unresolved product choices,
and current implementation gaps. Preserve settled decisions. Ask only about
uncertainty that changes behavior, authority, a task boundary, or a release gate;
continue planning unaffected work.

Keep a compact settled semantic baseline: relevant ownership/authority, identity,
deletion, selection/editing domains, history, and current non-goals, illustrated by
a few difficult scenarios and their expected outcomes. Link existing decisions
rather than duplicate S. Confirm missing product meaning before releasing dependent
implementation; leave routine implementation choices to the root.

## 2. Decompose without model names

First draft task boundaries, mission types, dependencies, and acceptance criteria
**without a model column**. Use coherent decisions and verifiable outcomes, not a
quota of small tasks, file counts, or an assumption that prototypes must be easy.

Keep work requiring repeated joint architectural or semantic decisions under one
root, even across modules. Separate work at real interfaces and independently
checkable outcomes. Each task needs a consumer or explicit evidentiary purpose.
A prerequisite becoming available does not make its dependents low-complexity.

If existing decisions are insufficient to define a safe bounded task, name the
missing decision or architectural proof. Do not write a long procedural script
that pretends the uncertainty has disappeared.

Read [design rules](references/design-rules.md) when choosing complete behavioral
slices, segment exits, hard-cut boundaries, dependencies, or later model assignments.

## 3. Segment S into useful product checkpoints

A **segment** owns a meaningful subset of S and ends at a named product acceptance
checkpoint. S may require several segments. A segment is not merely another batch
of merges on a single global I branch.

For each segment, record its approved clean product base, any new foundation work,
prototype tasks, merge-integration work, and productization scope. Counts and shapes
vary. Reuse an accepted foundation when sufficient; do not invent an A task just to
fill a template. Purely routine work does not require artificial prototype/I/P
ceremony, but obtain approval before changing an explicitly requested route.

Use these mission semantics where applicable:

| Mission | Responsibility |
| --- | --- |
| `foundation` | Deliver the necessary stable contracts and a real running proof. Do not stockpile disconnected helpers. |
| `prototype` | Implement a credible bounded contribution under explicitly approved simplifications. Its code is intended for integration, not automatic product acceptance. |
| `integration` | Actually merge the assigned prototype heads, preserve their implementation contributions, and verify their combined behavior. |
| `productization` | Work from an approved clean product base; compare frozen I evidence with S and selectively port, adapt, reuse, or rewrite into the product. |

Within a segment, I and P normally start from that segment's verified foundation or
accepted clean product base. P does **not** start from I by convenience. In later
segments, the clean base normally includes accepted earlier P work plus any newly
released foundation. Never restart every P from the original A and lose accepted
features. Record any approved alternative explicitly.

A segment can have several I checkpoints and P slices. Conversely, several segments
can overlap when their actual prerequisites permit it. Cross-segment references
must name an accepted checkpoint or a declared evidence dependency, not "the
previous cycle is probably done." The total number of segments is not fixed at the
start; refine future outlines using delivered evidence.

See the [two-segment example](references/segmented-example.md) for one possible
shape, not a template to reproduce.

## 4. Define dependencies and transfer contracts

Distinguish three relations in the work index:

- **Prerequisite:** which concrete contract/result must exist before work starts?
- **Merge input:** which immutable source heads must enter a particular I task?
- **Port/evidence input:** which frozen I result informs a particular P task,
  without automatically entering its ancestry or becoming product authority?

Independent prototypes may start before foundation work finishes only when they
use a real approved base/seam. Do not invent future APIs and call that independence.
Dependent tasks get their own worktrees from the released prerequisite commit,
not concurrent write access to its original worktree.

I may integrate in batches, but each released batch names exact input heads and
composition checks. Preserve contributions; incompatible product choices return to
the Principal rather than being silently resolved by dropping a feature.

P is accountable for its assigned S clauses, including missing or failed prototype
coverage, and for preserving accepted earlier product behavior. Record requirement
ownership across segments so an implementation rejected by P does not erase a
requirement. A later I result never silently retargets an active P task.

## 5. Assign models after the work is defined

Now assess each task's remaining uncertainty, decision density, coupling, risk,
tool needs, verification cost, and likely interpretation/rework burden. Assign a
permitted model and actual configuration when known; keep the rationale in the
planning index, not the execution packet.

Any prototype may require Sol, Astra, or another capable root. A simple task is not
upgraded merely because its letter is A or its branch is called P. Prior samples
are task-specific evidence, not a permanent leaderboard. Markdown cannot select the
host's active model, and unfamiliar/unavailable model identifiers remain unresolved.

If no allowed model fits a boundary, report the mismatch. Revisit the engineering
boundary deliberately when justified, recording the tradeoff; do not quietly
fragment it to manufacture work for a preferred model. Do not start a model
comparison campaign unless requested.

## 6. Release minimal, complete execution plans

Use [work-index.md](assets/work-index.md) for the small planning-only index. Fully
write only tasks whose actual prerequisites are known; future work remains a useful
outline, not a speculative executable plan.

Use [task-plan.md](assets/task-plan.md), contract `wg-task/1`, for each independently
launched root session. Add only the selected mission's fields from
[role contracts](references/role-contracts.md). The same contract is understood by
`workgraph-execute`; the executor does not need this skill or the work index.

A released packet contains the mission, assigned root, current scope, exact bases
and inputs, permitted operations, protected invariants, concrete adjustments,
acceptance, relevant review triggers, and handoff destination. Explain the local
purpose and consumer, **not why the overall project was split this way**.

For prototypes, record every waived or simplified requirement with its scope,
isolation, claim limit, and eventual restoration obligation. A prototype label is
not a general exemption from repository checks, security, data integrity, or truthful
reporting. For I, make inherited simplifications and combined-system limits visible.
For P, explicitly restore the relevant product obligations rather than inheriting
prototype waivers.

Resolve required placeholders before release. Keep readable prose, not a new
workflow database. `ready` means technically specified; launching the task still
requires the Principal's execution request. Permit root autonomy inside the task,
including routine debugging and implementation choices.

## 7. Replan from handoffs, not conversation relays

Consume compact handoffs naming commits, checks, limitations, interface changes,
and blockers. Verify the evidence needed for each outgoing dependency. A prototype
passing locally, I composing, and P meeting product acceptance are distinct gates.

A change to settled semantics requires targeted impact review and replanning before
releasing dependent work; use the change rules in [design rules](references/design-rules.md).
Mark affected plans and evidence stale while preserving unaffected work. Refine the
next segment from the actual accepted product checkpoint, not merely the latest
saved commit. Do not require continuous prototype rebases or make the Principal
relay every debugging exchange between independent roots.

Return: a lightweight index, ready task packets, meaningful future outlines, model
assignments made after decomposition, and material pending decisions. Do not execute
the graph. The workflow is a working engineering hypothesis, not a proven guarantee
of cost or quota savings.
