# <Task ID> — <Concrete Outcome>

> Contract `wg-task/1`. Fill required fields, strip drafting notes, and include **only** the chosen mission's additions. Must execute standalone via `workgraph-execute` without the planning skill or global work index.

## Assignment
| Field | Value |
| --- | --- |
| Contract / plan rev | `wg-task/1` / `<rev>` |
| Status & authorization | `<draft/ready; Principal launch instruction>` |
| Task / segment | `<task ID>` / `<segment label>` |
| Mission | `<foundation \| prototype \| integration \| productization>` |
| Assigned root | `<model/config; no essay>` |
| `S` authority | `<paths, sections, revisions, approved amendments>` |
| Repo / branch / worktree | `<locator; branch; approved relative worktree path>` |
| Base / expected start SHA | `<full SHA>` / `<full SHA (same on new; current head on resume)>` |
| Prerequisite evidence | `<released interface/result or none>` |
| Source inputs | `<immutable prototype SHAs for I; frozen I for P; or local>` |
| Allowed writes & ops | `<source/test/docs scope; local Git; scratch/evidence paths>` |
| Review & env gates | `<required/on-trigger/none; risk, native/UI ownership>` |

*Branch names are locators, not frozen inputs. No unrequested push, release, deploy, history rewrite, branch cleanup, or live data migration.*

## Mission & Observable Result
`<What to deliver, its real consumer, and mission success level (foundation/prototype/I/P). No decomposition rationale.>`

## Behavior, Contracts & Protected Invariants
`<Assigned S clauses, compact semantic baseline (authority/identity/deletion/editing/history/protected behavior), difficult scenarios, real APIs/entry points, delegated local choices. Never guess unresolved product choices.>`

## Scope & Approved Adjustments
- **In scope**: `<complete behavioral outcome>`
- **Out of scope**: `<exclusions; preserve existing behavior>`
- **Mission-specific fields**: `<selected mission inputs/obligations only>`

| Requirement / gate | Approved adjustment (or none) | Isolation | Evidence limit | Restoration owner |
| --- | --- | --- | --- | --- |
| `<item>` | `<scoped relaxation>` | `<boundary>` | `<not proved>` | `<named P scope>` |

*Empty table = no waiver. No blanket prototype exemptions; `I` lists inherited limits; `P` restores product obligations.*

## Implementation Boundaries
`<Complete behavioral slices (model/commands/persistence/consumer/fixtures/tests) and any hard-cut boundary + retired paths. Leave routine coding/debugging to the root; no writer-spawning or repartitioning instructions.>`

## Acceptance
| Check | Exact command / flow | Expected result | Evidence path | Mandatory? |
| --- | --- | --- | --- | --- |
| `<case>` | `<entry point>` | `<oracle>` | `<path>` | `<yes or approved exclusion>` |

*Distinguish passed/failed/not run/blocked/out of scope; unavailable mandatory gates stay unverified; a build alone never closes open fixture/behavior gates.*

## Stop or Escalate
`<Missing input, incompatible contract, protected invariant, unsafe access, or scope expansion. Ordinary local debug is the root's job. On settled-semantics changes, report affected behavior/consumers/tests before dependent edits.>`

## Delivery & Root Execution Contract
- Execute via `workgraph-execute` as **sole implementation-writing root** (all code/tests/config/docs/debugging/commits). Read-only advisers may inspect/review; never spawn writer subagents, switch missions/roots, or alter `S`/permissions.
- Return exact start/result SHAs, compact handoff, commands/outcomes, limits, pending requirements, and mission-specific evidence (`I`: merge ancestry + behavior checks; `P`: requirement-to-result map). Stop at task boundary.
