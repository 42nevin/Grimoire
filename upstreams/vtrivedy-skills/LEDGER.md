# Upstream Lock & Distillation Ledger (`vtrivedy-skills`)

- **Upstream**: `https://github.com/vtrivedy/skills.git` (`main` @ `0bfbf8cbc5f4f3d91c00c9a6d037879c20c8265b`, `2026-12-07T20:20:33-05:00`)
- **Locked Snapshot**: `9` files, `65225` bytes, `tree_sha256=294f39ad8b0e447c...`
- **Triaged Units**: `9` total (`skill`=5, `guide`=4)
- **Disposition Breakdown**: `distilled_into`=9

## 1. Operational Skills (5)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `eval-factory` | `distilled_into` | `none` | `skills/agent-eval-design/SKILL.md`, `skills/agent-eval-design/references/containerized-task-and-judge-contracts.md`, `skills/index-librorum-prohibitorum/SKILL.md` | Clean-room distillation into standalone skill agent-eval-design covering decision-aligned eval bands, (model, agent harness, provider) coupling, 5-part task anatomy, isolation defaults, bidirectional verifier proof, trace calibration, and realistic hardening. |
| `research-depth` | `distilled_into` | `none` | `skills/empirical-root-cause-spike/SKILL.md` | Clean-room distillation of 1-sentence hypothesis focus, naming the strongest known baseline/edge, pushing one layer deeper before going wider, letting negative results falsify premises, and parking tangents. |
| `research-figures` | `distilled_into` | `none` | `skills/data-visualization-craft/SKILL.md`, `skills/data-visualization-craft/references/chart-selection-and-antipatterns.md` | Clean-room distillation of full-sentence claim captions written before plotting, standalone Figure 1 priority, cross-figure color identity, pairing aggregate plots with raw examples/traces, minimal flow-labeled mechanism diagrams, and squint + cold standalone render verification. |
| `research-writing` | `distilled_into` | `none` | `skills/communication-principles-and-style/SKILL.md`, `skills/communication-principles-and-style/references/language-styles.md` | Clean-room distillation of 3-sentence pre-writing gate, finding-stated titles, single running example, explaining the hardest step twice while cutting related-work/dead-end tours, sample-size/spread claim calibration, past-vs-present tense discipline, and 3-pass outline/cold-read/20%-cut revision. |
| `theory-of-mind` | `distilled_into` | `none` | `skills/communication-principles-and-style/SKILL.md`, `skills/implementation-craft/SKILL.md` | Clean-room distillation of next-consumer context modeling: building code, tests, and docs for current system state rather than session edit history, keeping history in commits/PRs, and cold-reading outputs to strip diff-dependent comments or tests asserting deleted code is gone. |

## 2. Coding-Agent & Harness Guides (4)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `eval-factory-environment` | `distilled_into` | `none` | `skills/agent-eval-design/SKILL.md`, `skills/agent-eval-design/references/containerized-task-and-judge-contracts.md` | Clean-room distillation only (upstream lacks LICENSE file): trace open-coding transition matrices, temporal-cut redaction, containerized non-root no-network isolation, out-of-process clean-copy grading, image leak probes, and realistic hardening vs anti-shortcut structural defenses. |
| `eval-factory-harbor` | `distilled_into` | `none` | `skills/agent-eval-design/SKILL.md`, `skills/agent-eval-design/references/containerized-task-and-judge-contracts.md` | Clean-room distillation of framework-agnostic measurement invariants (pass@k vs pass^k, tuning-vs-held-out separation, offline artifact regrading, infrastructure outage vs scored timeout/refusal separation, and containerized instruction/environment/tests/solution layout contract), stripping vendor-specific Harbor/Modal/Swarmory CLI flags. |
| `eval-factory-judges` | `distilled_into` | `none` | `skills/agent-eval-design/SKILL.md`, `skills/agent-eval-design/references/containerized-task-and-judge-contracts.md` | Clean-room distillation of 1-criterion-per-call temperature=0 binary rubric judges, cross-family rubric mining with golden solution hidden, source-first faithfulness checks, and human-labeled (TPR, TNR) prevalence bias correction. |
| `eval-factory-verifiers` | `distilled_into` | `none` | `skills/agent-eval-design/SKILL.md`, `skills/agent-eval-design/references/containerized-task-and-judge-contracts.md` | Clean-room distillation of solver-failure (0.0) vs verifier-outage (no reward) separation, role-bound numeric extraction (banning bare substring checks), read-only DB + collateral-snapshot state checks, clean-copy nobody execution without git hooks, dealbreaker-gated fractional scoring, and bidirectional oracle/nop testing. |
