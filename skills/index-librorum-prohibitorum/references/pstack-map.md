# `pstack` Catalog & Grimoire Ownership Map

Lookup, not activation: local triggers still apply, including explicit invocation for `evaluate-open-source` and `maintain-docs`. Locked mirror & ledger: `upstreams/cursor-plugins/`.

## 1. Operational Skills (36)

- **Mode & help**: `/poteto-mode` (monolithic single-operator umbrella—prefer targeted Grimoire leaves instead of duplicating both), `/poteto-help` (advise without editing), `/setup-pstack` (Cursor/Claude role config), `/automate-me` (personal `-mode` draft).
- **Framing & orientation**: `/in-your-own-words` (→ `execution-discipline`), `/sharpen` (refine prompt only), `/reframe` (domain terms + verified primary sources → `first-principles-axiomatic-design`, `evaluate-open-source`), `/how` (what/where → `static-fact-pack`), `/why` (git provenance → `static-fact-pack`, `empirical-root-cause-spike`), `/teach` (plain synthesis of how+why).
- **Design & coding**: `/architect` (2-shape caller-first sketch → `first-principles-axiomatic-design`), `/tdd` (cheap local red→green), `/typescript-best-practices` (superseded by self-maintained `typescript-craft`), `/figure-it-out` (1 rigorous large run), `/show-me-your-work` (single-line TSV trail → `local-verification-run`, `workgraph-execute`).
- **Parallelism**: `/arena` (N parallel attempts on *same brief* → pick base + graft winners) vs `/swarm` (N workers on *disjoint slices* → 1 report).
- **Review & perf**: `/interrogate` (run-proven filter) + `/blast-radius` (5-rung outside-diff proof) → `change-review`, `qa-verification-protocol`; `/no-comments` (bug-masking suppressions and workaround evidence → `change-review`, `codebase-coherence-audit`); `/benchmark-checklist` (7-question perf audit → `find-code-optimization-opportunities`).
- **Verifiers & formal**: `/create-verification-skill` (user-POV `verify-*` → `gui-e2e-verification`, `verification-harness-design`), `/maintain-verification-skill`, `/create-formal-verification-skill` (Tier-2 TLA+/Lean 4), `/maintain-formal-verification-skill`, `/statechart` (Mermaid + shortest counterexample trace).
- **Prose, catch-up & agent-env**: `/technical-writing` (Diátaxis + STE) + `/unslop` + `/no-prose` (top-down ablation) → `maintain-docs`; `/correct` (5-rung structural mistake encoding → `codebase-coherence-audit`); `/reflect` (untrusted transcript + 6-month filter → `maintenance-lanes`, `maintain-docs`); `/ketchup` (this chat), `/ketchup-video`, `/recall` (across chats), `/bro`, `/make-bot-ui`.
- **External (not in `pstack`)**: `/deslop`, `control-cli`, `control-ui` (`cursor-team-kit`); `/loop`, `/create-skill` (Cursor built-ins); `/orchestrate`.

## 2. Playbooks (22) & Principles (24) Ownership

- **Distilled playbooks**: `Perf issue` & `Hillclimb` → `find-code-optimization-opportunities`; `Runtime forensics` → `runtime-forensics-recovery`; `Trace forensics` & `Prototype` → `empirical-root-cause-spike` (+ `spec-workflow`); `Visual parity` → `accessible-ui-verification`; `Worktree cleanup` → `maintenance-lanes` (coordination), `local-verification-run` (read-only inventory); `Session pickup` & `Pause safely` → `pm-self-rotation` & `workgraph-execute`. (`Shipping` & `Autopilot-full` excluded under Tier-2 human merge gate.)
- **Principle owners (already distilled into owning Grimoire skills—no need to load raw principle duplicates)**:
  - `execution-discipline`: `never-block-on-the-human`, `prove-it-works`
  - `implementation-craft`: `boundary-discipline`, `migrate-callers-then-delete-legacy-apis`, `subtract-before-you-add`, `fix-root-causes`
  - `runtime-forensics-recovery`: `attack-the-premise`
  - `first-principles-axiomatic-design`: `foundational-thinking`, `redesign-from-first-principles`, `type-system-discipline`, `model-the-domain`, `separate-before-serializing-shared-state`, `laziness-protocol`, `minimize-reader-load`, `outcome-oriented-execution`, `sequence-verifiable-units`
  - `proof-guided-implementation`: `make-operations-idempotent`
  - `xunit-test-patterns`: `test-behavior-not-implementation`
  - `find-code-optimization-opportunities` + `verification-harness-design`: `explain-the-number`
  - `codebase-coherence-audit` + `maintain-docs` + `verification-harness-design`: `encode-lessons-in-structure`, `build-the-lever`
  - `accessible-ui-verification` + `spec-workflow`: `experience-first`, `exhaust-the-design-space`
  - `static-fact-pack` + `pm-self-rotation` + `delivery-authority`: `guard-the-context-window`
