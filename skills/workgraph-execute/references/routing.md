# Command guidance

The four commands are one task's missions, not four skills. They differ in what the
task asks you to deliver, not in the authority you hold: the released plan supplies
the outcome, inputs, write authority, adjustments, and acceptance either way.

## Workflow questions

Give advice without executing a command. Explain what each command owns, what it
expects to receive, and what it must not do, using the Commands table in SKILL.md and
the playbooks it links. If the user also requests execution, follow that request
instead of only advising.

## No-argument routing: the context-aware menu

Read this when the user invokes `$workgraph-execute` with no command. They are asking
"which mission applies?" Make the menu context-aware instead of static.
**Never auto-run a command; the recommendation is a suggestion the user confirms.**

Step 1. **The task plan usually answers this outright.** A `wg-task/1` plan states
its assigned mission. If it does, name that command, quote the fact that decided it,
and stop — there is nothing to choose, and a later question is a question about that
command's inputs, not a second mission.

Step 2. **If no plan is in hand or it names no mission, read the actual state before
recommending.** Never infer a mission from a branch name, a directory name, a file
path, or whichever candidate looks most finished.

| Signal you can observe | Where to read it | Points to |
| --- | --- | --- |
| Contracts or authority must exist for a named consumer, and no accepted foundation commit carries them | task plan, Git history, the consumer's code | `foundation` |
| A question or behavior must be answered on pinned inputs, with declared simplifications and a named later integration candidate | task plan's adjustment table, prototype handoff | `prototype` |
| Several frozen prototype source heads are assigned and no product obligation is attached to this task | task plan's source-head list, prototype handoffs | `integration` |
| A frozen I candidate and S-based product acceptance are assigned, starting from product history | task plan, S sections, I handoff | `productization` |
| A prior handoff for the same task exists and an earlier accepted product behavior must be preserved | handoff, start commit | the next assigned segment's command — from the plan, never from the evidence alone |
| The plan names a command but a pinned input, start commit, or prerequisite is missing | task plan, workspace | still that command; report the missing prerequisite instead of switching missions |

Step 3. **Lead with one command.** Give the exact thing to type
(`$workgraph-execute <command>`), one line of reason naming the evidence that decided
it, and what the command will require first — the fact you could not verify, if any.
Then show the full menu (the Commands table, grouped by category). Keep it to one
pointed pick; the menu is the fallback and the recommendation is the lede.

Ask once if two commands genuinely fit. Do not ask when the plan already states the
mission.

**Conflict, not choice.** If the plan's mission disagrees with the workspace evidence,
the plan governs: report the mismatch with both readings and proceed as assigned. Do
not silently re-decide the mission from the evidence.

**No plan at all.** This skill executes one released plan; it does not decompose work.
Say so in one line and ask for the task plan or the equivalent clear assignment, then
follow SKILL.md's Setup once it arrives.

**Natural requests.** Users rarely say "integration". Map the request onto the
command, then confirm the mapping in the same message:

- "stand up the contracts / the authority / the seam" → `foundation`
- "spike this", "prove this approach", "try it this way" → `prototype`
- "merge these prototypes", "combine the candidates" → `integration`
- "make it production-ready", "ship it", "deliver S" → `productization`

The plan governs these mappings too. If the user's explicit command disagrees with
the plan's assigned mission, report both readings and get that decision resolved
before dependent writes; do not silently pick one.
