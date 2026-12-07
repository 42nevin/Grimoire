# Command Routing & Guidance

The four commands are one task's missions (same root authority; task plan supplies outcome, inputs, writes, adjustments, acceptance).

## Workflow Questions
Advise without executing: explain each command's scope, inputs, and limits from `SKILL.md` and its playbook unless the user also requests execution.

## No-Argument Routing (Context-Aware Menu)
When `$workgraph-execute` is invoked without a command (**never auto-run**):
1. **Plan decides first**: if a `wg-task/1` plan states a mission, name that command, quote the deciding field, and stop.
2. **Inspect state if no mission is named** (never guess from branch/dir names or "most finished" candidate):

| Observed signal | Read from | Command |
| --- | --- | --- |
| Contracts/authority needed for named consumer; no accepted foundation commit | plan, Git history, consumer code | `foundation` |
| Behavior/question on pinned inputs + adjustment table + target `I` candidate | adjustment table, prototype handoff | `prototype` |
| Assigned frozen prototype heads; no product acceptance obligation | source-head list, handoffs | `integration` |
| Frozen `I` candidate + `S` product acceptance starting from clean product history | plan, `S`, `I` handoff | `productization` |
| Prior handoff + earlier accepted product behavior to preserve | handoff, start SHA | plan's next segment command |
| Plan names command but pinned input/prerequisite missing | plan, workspace | keep named command; report missing prerequisite |

3. **Present**: lead with one `$workgraph-execute <command>` pick + 1-line evidence + first unverified prerequisite, then the 4-command table. Ask once only if two commands genuinely fit.

- **Conflict**: if plan mission disagrees with workspace evidence (or explicit user command), report both readings—never silently switch; resolve user-vs-plan disagreement before dependent writes.
- **No plan**: state this skill executes one released plan (does not decompose) and request the plan/clear assignment.
- **Natural phrasing** (confirm mapping; plan still governs): stand up contracts/seam → `foundation`; spike/prove approach → `prototype`; merge/combine prototypes → `integration`; ship/deliver `S` → `productization`.
