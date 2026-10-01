# Task boundaries, model fit, and delivery segments

This reference is for planning. Executors receive the resulting task contract,
not this decision procedure.

## Keep five axes separate

1. **Scope:** the outcome, protected behavior, and decisions owned by the task.
2. **Mission:** foundation, prototype, integration, or productization.
3. **Prerequisites:** the real inputs required to begin safely.
4. **Root capability:** the skill needed to own the remaining decisions and writes.
5. **Segment:** the product checkpoint to which the task contributes.

Name tasks by their outcome, with any convenient unique IDs. Alphabetic examples
carry neither a model ranking nor a promised task count. A task does not become a
prototype because its root is inexpensive; it becomes one because its deliverable
and approved adjustments are those of a prototype.

## Boundary-first test

Before assigning a model, ask:

- Can the outcome be evaluated independently without reconstructing all of S?
- Which interfaces already exist, and which are still design hypotheses?
- Would separate owners need to repeatedly negotiate the same semantic decision?
- What contribution will I actually run, and what will P learn or reuse?
- Does the split remove work, or create more specification, adaptation, and review
  than it saves?

Keep tightly coupled state, identity, history, or persistence decisions together
when they must be reasoned about jointly. Different files do not establish
independence. Conversely, an investigation with a concrete runnable result can be a
useful prototype even when its implementation is ultimately replaced in P.

Foundations need running consumers. Deliver only the architectural contracts needed
for the segment and prove their most consequential interaction. Do not defer all
cross-layer correctness until the last productization task.

## Complete behavioral slices

Choose slices by observable behavior, not by technical layer. Within the assigned
mission, include the affected model, commands, persistence, projections/consumers,
fixtures and tests together, as applicable. A sequence of model-only work, runtime
wiring, then postponed test migration is not a sequence of accepted behaviors.
A separately useful prerequisite still needs its declared real consumer and proof.

Where a hard cut is required, choose the smallest coherent replacement boundary
covering affected producers and consumers, formats and fixtures. Retire superseded
paths within that cut; staging work does not require lasting compatibility routes.
Preserve the specified unsupported-input/refusal and data-safety contracts.

For each exit, name the real behavior, required compilation and regression checks,
and inspectable evidence on the candidate source. Include difficult scenarios from
the semantic baseline. Building the app or passing a focused test proves only that
scope; pending required fixture migration, failed compilation or unavailable gates
keep the wider exit open. A checkpoint may preserve unfinished work without making
it an accepted prerequisite or product result.

Apply these criteria to the promised mission, not every future S requirement.
Explicitly approved simplifications retain their claim limits and restoration
owners; a slice cannot defer checks needed to establish its own promised behavior.

## Model fit, after boundaries

Use current task-specific evidence and permitted tooling. Consider:

| Dimension | Question |
| --- | --- |
| Semantic uncertainty | Must the root interpret product intent or mainly apply decided behavior? |
| Coupling | Can it own the complete outcome without changing another task's contract? |
| Verification | Will tests expose errors, or does review require deep domain reconstruction? |
| Consequence | Can a mistake affect saved data, permissions, identity, or critical history? |
| Environment | Can this root actually use the required compiler, native tools, and input modes? |
| Total effort | Will preparation, review, rework, I repair, and P port cost exceed the saved implementation work? |

A difficult prototype can belong to a strong root. A tightly bounded implementation
can belong to an economical root regardless of its place in the graph. An advisory
reviewer may supply missing scrutiny; it cannot make a writer capable of owning an
unresolved architecture. Do not assume a low-capability root will know when to ask.

Model assignment is a launch choice, not a route that the executor may change.
If actual configuration cannot be verified, state that limit rather than inventing
an upstream model or reasoning setting.

## Segment boundaries are product boundaries

Choose a segment exit because it delivers a useful, testable product capability or
resolves an important product risk. Do not choose it merely because prototypes
have finished or tokens have run out.

A possible succession is:

```text
accepted base C0
  -> segment one: A1 + its prototypes -> I1 ; clean A1 -> P1
  -> accepted P1 checkpoint C1
  -> segment two: A2 if needed + its prototypes -> I2 ; clean C2 -> P2
  -> ... -> acceptance of S
```

The diagram is deliberately incomplete: prerequisites can cross segments, a
foundation may be reused, and independent prototypes may start early. `C2` must be
specified as an actual clean product commit retaining required earlier P results
and any newly accepted A2 work. It is not automatically I1 or I2.

A batch of merges `I1a -> I1b` remains inside segment one. A new segment has its own
scope, clean base, prerequisites, and product exit. Do not disguise a single giant
I/P pipeline as segmented delivery by changing batch names.

Prefer segment-local I branches from the appropriate clean foundation. A cumulative
I or continued P worktree is possible only with explicit bases, sequential writer
ownership, and an assessment of old prototype baggage. A worktree is an execution
resource, not a permanent semantic role.

## Requirement continuity and change

Every S requirement is owned by a current or future productization scope, satisfied
by an evidenced product result, or explicitly deferred by the Principal. Prototype
coverage is a separate fact. Never compute product completion from merged lines or
prototype success counts.

A changed spec, foundation interface, or prerequisite snapshot prompts a targeted
impact review. If settled product semantics change, inventory affected implemented
behavior, producers/consumers, fixtures/tests and acceptance evidence before treating
the change as more implementation work. Identify what remains valid, needs rework or
revalidation, and is blocked. Use the Principal's approved revised contract, asking
only for unresolved product meaning, then revise affected slices, dependencies and
exits before dependent work resumes.
Mark affected plans and evidence stale; preserve unchanged work rather than restarting
the migration. Routine implementation choices inside the settled contract need no
such replanning. Previously accepted product features stay in later regression scope
unless the Principal changes that scope; stopping a task does not cancel its requirement.

## Avoid management overhead

Use one short index and one local plan per released session. Keep raw logs outside
main conversations. Prefer a commit + contract + tests to a transcript. Budget I as
real integration work and P as real product work; neither is a cosmetic final step.

Do not force every S through every mission type. Under the requested I/P route,
retain their separation; if that route duplicates a trivial change, explain the
cost and obtain an explicit adjustment rather than silently collapsing the roles.
