# `pstack` Catalog & Grimoire Overlap Map

On-demand reference for `index-librorum-prohibitorum` (`/index`). Load when selecting a specific `pstack` skill, playbook, or principle, or checking whether a `pstack` principle is already covered by an active Grimoire engineering skill.

## 1. `pstack` Operational Skills (36)

| Category | Skills & exact trigger |
| --- | --- |
| **Core mode & help** | `/poteto-mode` (rigorous end-to-end mode + playbooks), `/poteto-help` (guidance/skill picker without executing), `/setup-pstack` (per-role model & reasoning budget config), `/automate-me` (draft personal `-mode` skill) |
| **Prompting & framing** | `/in-your-own-words` (confirm goal/problem before work), `/sharpen` (deepen prompt without executing), `/reframe` (expert domain vocabulary with verified sources) |
| **Codebase understanding** | `/how` (how code works now / where new code belongs), `/why` (why code is shaped this way / origin of constants), `/teach` (plain explanation of subsystem or change) |
| **Design & execution** | `/architect` (sketch types/signatures/module shape before multi-function code + stay in loop), `/tdd` (bugfix test-first when cheap local test exists), `/typescript-best-practices` (`.ts`/`.tsx` rules), `/figure-it-out` (large/cross-cutting/unattended run), `/show-me-your-work` (live decision log + post-run review) |
| **Parallelism** | `/arena` (N parallel attempts on *same brief* → pick base + graft winners), `/swarm` (fan out N workers across *disjoint slices* or race → single report) |
| **Review & safety** | `/interrogate` (diverse-model adversarial diff review), `/blast-radius` (prove what a small diff cannot break *outside* itself), `/no-comments` (strip unnecessary comments before review), `/benchmark-checklist` (vet measured perf/eval numbers before reporting) |
| **Verification generators** | `/create-verification-skill` (generate repo-local user-flow `verify-*` skill), `/maintain-verification-skill` (re-audit `verify-*` skill vs. app), `/create-formal-verification-skill` (generate project-local formal-verification skill for critical races/invariants), `/maintain-formal-verification-skill` (re-sync formal model vs. code, separate drift from real bugs), `/statechart` (render TLA+/Lean 4 model as Mermaid charts + shortest failure path) |
| **Prose & catch-up** | `/unslop` (cut AI tells from prose), `/technical-writing` (docs, RFCs, READMEs, PRs, commits), `/ketchup` (catch up on current chat + waiting decisions), `/ketchup-video` (subtitled slide video catch-up), `/recall` (catch up across recent chats), `/bro` (re-explain last reply in plain words) |
| **Agent-env maintenance** | `/correct` (encode recurring repo agent mistakes into structure), `/no-prose` (audit agent prose top-down + prune by blinded ablation), `/reflect` (turn session lessons into skill edits) |
| **Specialized** | `/make-bot-ui` (custom UI waking a bot over webhook) |

*Close calls*: `/how` = what code does, `/why` = rationale, `/teach` = plain synthesis; `/recall` = across recent chats, `/ketchup` = this chat since last message; `/figure-it-out` = one rigorous large run, `Autonomous run` playbook = loop to finish condition.
*Not in `pstack`*: `/deslop`, `control-cli`, `control-ui` (`cursor-team-kit`); `/loop`, `/create-skill` (Cursor built-ins); `/orchestrate` (other plugins).

## 2. `/poteto-mode` Playbooks (22 — No Slash Command)

Selected inside `/poteto-mode` by task description (never duplicate with ad-hoc manual step lists):
- **Core engineering**: `Investigation`, `Bug fix`, `Perf issue`, `Hillclimb`, `Runtime forensics`, `Trace forensics`, `Feature`, `Refactoring`, `Prototype`, `Visual parity`.
- **Planning & delivery**: `Multi-phase plan` (writes plan without implementing), `Opening a PR`, `Babysit` ("babysit this pr" — drives to merge-ready, never merges unasked), `Shipping` ("land the stack"), `Worktree cleanup`.
- **Session & autonomy**: `Autonomous run`, `Autopilot-full`, `Autopilot-stack` ("autopilot, don't merge"), `Session pickup` ("take over this branch"), `Pause safely`.
- **Skill authoring**: `Authoring a skill`, `Eval` (blinded skill eval).

## 3. `pstack` Principles (24) — Deduplication vs. Grimoire's 4 Engineering Skills

Load leaf `principle-<name>` skills on demand only when not already covered by an active Grimoire skill:

| Grimoire skill covering the domain | Overlapping `pstack` principles (skip redundant loads when Grimoire skill is active) |
| --- | --- |
| `first-principles-axiomatic-design` | `principle-foundational-thinking`, `principle-redesign-from-first-principles`, `principle-type-system-discipline`, `principle-model-the-domain`, `principle-boundary-discipline`, `principle-separate-before-serializing-shared-state`, `principle-laziness-protocol`, `principle-minimize-reader-load`, `principle-subtract-before-you-add`, `principle-migrate-callers-then-delete-legacy-apis`, `principle-outcome-oriented-execution`, `principle-sequence-verifiable-units` |
| `proof-guided-implementation` | `principle-make-operations-idempotent`, `principle-fix-root-causes`, `principle-attack-the-premise` |
| `xunit-test-patterns` | `principle-test-behavior-not-implementation` |
| `verification-harness-design` | `principle-prove-it-works`, `principle-explain-the-number`, `principle-build-the-lever`, `principle-encode-lessons-in-structure` |
| **Orthogonal `pstack` principles** (distinct UX/delegation/exploration focus) | `principle-experience-first` (UX delight over convenience), `principle-exhaust-the-design-space` (2–3 competing prototypes), `principle-guard-the-context-window` (subagent bulk offloading), `principle-never-block-on-the-human` (proceed on reversible work) |
