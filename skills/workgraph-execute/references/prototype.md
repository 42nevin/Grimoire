# Command: `prototype`

> Playbook for the `prototype` command. The shared contract in SKILL.md still governs:
> the execution boundary, adjustments, local execution, validation, and handoff
> apply unchanged, and this file adds the mission-specific obligations and limits.

## Your job

Deliver a credible, runnable implementation contribution for the assigned question
or behavior. Your code is intended to be **merged into the named integration
candidate**. Do not leave a deliberately broken patch on the assumption that a
stronger model will repair it later.

Prototype status describes scope and evidence, not the capability of your root
model. It does not require weak code, throwaway architecture, or a particular model.

## Read the adjustment table first

Apply only the plan's approved simplifications. Typical candidates, **not automatic
permissions**, include a disposable storage adapter, a small supported shape/input
subset, deferred UI polish, or a single platform. Each needs a stated claim limit
and isolation from actual user data or protected behavior.

The following distinctions are essential:

| Allowed when explicitly scoped | Not justified by "prototype" |
| --- | --- |
| Test geometry propagation with synthetic extents | Claim measured-text reflow works from those results |
| Use disposable in-memory persistence for an input experiment | Claim recovery/durability, or touch real documents without approval |
| Implement a declared input subset | Silently accept unsupported inputs with incorrect results |
| Defer unrelated styling or broad performance tuning | Omit the real consumer needed to answer the task |
| Preserve a known boundary as an explicit diagnostic | Turn a failing invariant into a successful no-op |

Do not waive repository-required checks yourself. A proposed shortcut that removes
the decisive test is not a useful simplification: return the issue for a task
adjustment. No relaxation authorizes secret access, destructive changes, invented
results, hidden bypasses, or changes to approved core semantics.

## Implement and verify the bounded outcome

Work against the actual pinned inputs and allowed interfaces. Do not invent a
replacement foundation or redesign public contracts to avoid a hard part. Internal
implementation and local debugging remain yours.

Keep adaptation seams understandable without building a universal plugin system.
Use a runnable harness only when the plan permits that consumer; otherwise connect
the named application path. Preserve the assumptions needed for the result to be
interpreted. Tests must exercise what you claim, with explicit handling of relevant
unsupported cases.

Resolve your local build/test failures within scope. I is responsible for later
composition problems, not for finishing an intentionally incomplete local task.
If the approach fails, provide a useful failure result and preserved code/evidence,
but mark the prototype incomplete or disproved rather than checked.

## Deliver for integration

Give I a frozen source head, base commit, concise behavior/entry-point description,
runnable checks, dependency or interface assumptions, and the complete adjustment
ledger. Separate real measurements from fixture results and things not tested.

Name important code organization or conflicting assumptions that affect merging.
Do not merge yourself into I, silently follow its moving head, or continually rebase
without a released update. You are not responsible for selecting which source
approach the eventual product should adopt.

The handoff can contain useful negative evidence. A checked prototype nevertheless
requires the promised local outcome and mandatory gates to pass.
