---
name: index-librorum-prohibitorum
description: "Index Librorum Prohibitorum (/index): route software engineering tasks across Grimoire's 4 core skills (first-principles-axiomatic-design, proof-guided-implementation, xunit-test-patterns, verification-harness-design) and pstack (poteto-mode, playbooks, principles, /architect, /interrogate, /blast-radius, /tdd, /arena, /swarm, /create-verification-skill, /create-formal-verification-skill, /benchmark-checklist). Use for /index or to pick one non-overlapping primary skill per slice, enforce verification proportionality, sequence handoffs, or advise which workflow fits."
---

# Index Librorum Prohibitorum

Shorthand: `/index`. Unifies **Grimoire's 4 deductive engineering skills** with **`pstack`** (operational skills, `/poteto-mode` playbooks, and principles). Pick **one primary skill per work slice**; keep deep methodology in leaf skills and enforce overlap, proportionality, and harness-portability rules here.

## 1. Discovery, Portability & Scope Guards

- **Dynamic discovery**: resolve Grimoire skills (`skills/<name>/SKILL.md`) and installed `pstack` skills via active skill listing or `meta_skill__search`/`show`/`load`. Load only the active slice's leaf skill (never pin user home/cache paths or bulk-load). Full `pstack` catalog (36 skills, 22 playbooks, 24 principles): [references/pstack-map.md](references/pstack-map.md).
- **Harness portability (honest reporting)**: `pstack` targets Cursor (and Claude Code via `pstack:`). Features like Custom Modes, `/loop`, Bugbot, `pstack-models.mdc`, or `cursor-team-kit` (`/deslop`, `control-ui`, `control-cli`) may be unavailable here—report missing capabilities honestly and fall back to native harness equivalents or Grimoire skills; **never claim an unavailable workflow ran**.
- **Help vs. work**: pure "which skill / what's the difference?" questions advise and offer a starter prompt **without editing code** (like `/poteto-help`).
- **Anti-over-routing & PR hygiene**: trivial single-file edits/typos skip heavy orchestration (`/poteto-mode`, `/arena`, `/swarm`, `/interrogate`, proofs). Keep agent-env maintenance (`/reflect`, `/correct`, `/no-prose`) in dedicated PRs—never bundled into feature diffs.

## 2. Primary Route by Work Slice

| Need / slice | Primary skill | Next-phase handoff / note |
| --- | --- | --- |
| **Framing & alignment** | `pstack`: `/in-your-own-words`, `/sharpen` (prompt only), `/reframe` | Hand framed brief to design or `/poteto-mode` |
| **Codebase orientation** | `pstack`: `/how` (what code does / where it lives), `/why` (rationale / constant origin), `/teach` (plain synthesis of both) | Escalate structural redesign to `first-principles-axiomatic-design` |
| **Architecture, specs, coupling, `FR` vs. `C`, `I -> 0`** | `first-principles-axiomatic-design` | Hand settled boundaries to `/architect` (or `/arena` for competing prototypes) |
| **Type/signature sketching before multi-function code** | `pstack`: `/architect` (only after boundaries/coupling are clear) | Escalate circular coupling or `FR`/threshold mixing back to `first-principles-axiomatic-design` |
| **Dynamic invariants (Tier 1 middle tier)** | `proof-guided-implementation` (algorithms, state machines, retries, partial failure, races, cache soundness) | Feed counterexamples to `xunit-test-patterns`; escalate exhausted budgets to `first-principles-axiomatic-design` |
| **Machine-checked formal proofs (Tier 2)** | `pstack`: `/create-formal-verification-skill`, `/maintain-formal-verification-skill`, `/statechart` (TLA+/Lean 4 Mermaid failure paths) | Only when critical races/protocols/parsers/unsafe justify formal provers beyond Tier 1 |
| **Unit/integration test smells, doubles, fixtures, oracles** | `xunit-test-patterns` (never fix flakes with retries/sleeps) | Pair with `/tdd` for cheap local red→green bugfix cadence |
| **Cheap local red→green bugfix loop** | `pstack`: `/tdd` (skip if expensive/unclear unless requested) | Escalate smells/doubles/Humble Object seams to `xunit-test-patterns` |
| **Build/test/cache/VM/CI harnesses (M1–M6): hang forensics, bucket latency, Stage-0 deterministic work counts** | `verification-harness-design` | Enforce M3/M4/M5 non-vacuity & causal waits inside any generated `verify-*` skill |
| **Project-local E2E app driver (`verify-*`)** | `pstack`: `/create-verification-skill`, `/maintain-verification-skill` | Audit harness isolation & false-green risks with `verification-harness-design` |
| **Execution mode, parallel work, PR delivery** | `pstack`: `/poteto-mode` (22 playbooks), `/figure-it-out` (large/cross-cutting), `/arena` (same brief → graft winner), `/swarm` (disjoint slices/race → 1 report), `/show-me-your-work` | Invoke Grimoire skills at design/proof/test/harness boundaries instead of duplicating principles |
| **Pre-merge review, impact, perf vetting, cleanup** | `pstack`: `/interrogate` (adversarial diff attack), `/blast-radius` (outside-diff safety proof), `/benchmark-checklist` (vet perf numbers), `/no-comments` | Pair `/benchmark-checklist` with `verification-harness-design` M4/M5 host quiescence & single-pass telemetry |
| **Prose, catch-up & meta-env** | `pstack`: `/unslop`, `/technical-writing`, `/ketchup` / `/ketchup-video`, `/recall`, `/bro`, `/correct` (bottom-up recurring mistakes), `/no-prose` (top-down blinded ablation), `/reflect`, `/setup-pstack`, `/poteto-help`, `/automate-me` | See [references/pstack-map.md](references/pstack-map.md) for close calls & playbooks |

## 3. Non-Negotiable Overlap & Proportionality Rules

1. **Design deduplication**: run `first-principles-axiomatic-design` *before* `/architect` whenever requirements, `FR` vs. `C` thresholds, or module coupling are unsettled. Never simultaneously load overlapping `pstack` architecture `principle-*` skills (`principle-type-system-discipline`, `principle-model-the-domain`, `principle-redesign-from-first-principles`, `principle-boundary-discipline`) while `first-principles-axiomatic-design` is active.
2. **3-Tier Verification Proportionality Ladder**:
   - **Tier 0 (Static — 0 proof overhead)**: compiler/types, ownership, enum exhaustiveness, `const` asserts, visibility, acyclic dep-graphs, linters/build validators. **NEVER** invoke `proof-guided-implementation` or `/create-formal-verification-skill` here.
   - **Tier 1**: `proof-guided-implementation` (code-grounded informal proofs, counterexample hunting, `Conclusion x Freshness`, anti-laundering budgets).
   - **Tier 2**: `/create-formal-verification-skill` (+ `/statechart`) strictly for highest-stakes concurrency/protocol/crash/unsafe invariants beyond Tier 1.
3. **Harness vs. app driver**: `verification-harness-design` hardens build/cache/CI/VM infrastructure (M1–M6); `/create-verification-skill` scaffolds a repo-local user-flow `verify-*` skill—always carry M3/M4/M5 non-vacuity and causal-wait rules into it.

## 4. Canonical Phase Handoff Chain

Always enforce **1 primary skill per work slice** and sequence multi-part work cleanly along the canonical chain:
**`first-principles-axiomatic-design` → `/architect` or `/poteto-mode` (implement) → `proof-guided-implementation` → `xunit-test-patterns` → `verification-harness-design` → `/interrogate` + `/blast-radius`**.
Across every phase boundary, explicitly carry forward: **contracts (`FR`/`C`), `REQUIRED` obligations & open counterexamples, explicit observable oracles, affected files, and verified evidence**.
