# Command: `foundation`

> Playbook for the `foundation` command. The shared contract in SKILL.md still governs:
> the execution boundary, adjustments, local execution, validation, and handoff
> apply unchanged, and this file adds the mission-specific obligations and limits.

## Your job

Deliver the architectural foundation and released contracts named in this task.
You own their implementation and their real end-to-end proof. This is not a task
to produce every abstraction that a future system might need.

## How to work

Start from the approved clean base. Confirm settled product semantics and which
architecture choices this task delegates to you. Make those choices within scope;
raise only material decisions reserved to the Principal or conflicts with S.

Connect the required consumer through the actual authority and execution paths.
For a stateful product, isolated type/validation tests alone do not prove publication,
editing, persistence, or history unless those are outside the explicitly assigned
scope. Match the task's proof obligation rather than assuming every foundation has
the same tests.

Publish a usable contract through code, tests, and concise documentation. Avoid
speculative APIs made only to let later workers begin. An admitted candidate or
read seam with no live consumer is reported as such, not as a completed cutover.

In later segments, preserve the earlier product behavior in the assigned start
commit. Refine existing foundations rather than silently creating an incompatible
parallel authority. Do not move or rewrite other tasks' branches.

## Adjustments

The task's explicit adjustment set applies; the label `foundation` grants no general
prototype exemptions. A deliberately narrow running path may be sufficient, while
known deferred features stay named. Security, data integrity, truthful evidence, and
applicable repository gates remain in force.

## Deliver

Return exact base/result commits, the contracts now supported, the real consumer
and its evidence, known limits, and any compatibility change relevant to the named
consumer. Do not design or launch downstream tasks. Release of your result to other
sessions is outside this execution task unless explicitly authorized.
