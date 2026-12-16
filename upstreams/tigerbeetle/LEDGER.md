# Upstream Lock & Distillation Ledger (`tigerbeetle`)

- **Upstream**: `https://github.com/tigerbeetle/tigerbeetle.git` (`main` @ `50ff0945475e001ff92e3c2054a71433dfc1d05d`, `2026-12-15T22:45:37+01:00`)
- **Locked Snapshot**: `21` files, `192172` bytes, `tree_sha256=349323933a7d473f...`
- **Triaged Units**: `18` total (`guideline`=1, `guide`=17)
- **Disposition Breakdown**: `covered_by`=1, `distilled_into`=6, `reference_only`=11

## 1. Engineering & Execution Guidelines (1)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `TIGER_STYLE` | `distilled_into` | `none` | `skills/first-principles-axiomatic-design/SKILL.md`, `skills/first-principles-axiomatic-design/references/practice-patterns-and-antipatterns.md`, `skills/implementation-craft/SKILL.md`, `skills/implementation-craft/references/boundary-and-migration-patterns.md`, `skills/defensive-code-assessment/SKILL.md`, `skills/proof-guided-implementation/SKILL.md` | Safety > Performance > DX hierarchy: explicit static upper bounds on loops/queues/pools, upfront 4-resource bandwidth/latency sketches, bounded pull/batch pacing, push ifs up and fors down, paired positive + negative-space assertions, split compound asserts, const layout asserts, zero-gap scope (anti-POCPOU), distinct index/count/size with explicit rounding division and trailing unit qualifiers, and zeroed padding against buffer bleeds; distilled across core engineering skills (Zig-specific formatting/tooling omitted). |

## 2. Coding-Agent & Harness Guides (17)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `ARCHITECTURE` | `distilled_into` | `none` | `skills/first-principles-axiomatic-design/SKILL.md`, `skills/proof-guided-implementation/SKILL.md`, `skills/index-librorum-prohibitorum/references/systems-corpora-map.md` | Top-level systems architecture separating consensus, static memory allocation, batched state-machine execution, and storage fault models; portable architectural invariants distilled into first-principles-axiomatic-design and proof-guided-implementation. |
| `concepts-debit-credit` | `reference_only` | `P3` | `skills/index-librorum-prohibitorum/references/systems-corpora-map.md` | Double-entry accounting domain model (accounts, transfers, conservation laws); domain-specific example kept as reference. |
| `concepts-oltp` | `reference_only` | `P3` | `skills/index-librorum-prohibitorum/references/systems-corpora-map.md` | OLTP contention and serial state-machine throughput framing; domain context reference. |
| `concepts-performance` | `distilled_into` | `none` | `skills/first-principles-axiomatic-design/SKILL.md`, `skills/first-principles-axiomatic-design/references/practice-patterns-and-antipatterns.md` | Mechanical-sympathy batching across network, disk, memory, and CPU plus control-plane vs data-plane separation; distilled into first-principles-axiomatic-design. |
| `concepts-safety` | `distilled_into` | `none` | `skills/proof-guided-implementation/SKILL.md`, `skills/proof-guided-implementation/references/proof-obligations-and-counterexamples.md` | End-to-end client-ID idempotency, strict serializability, and explicit storage fault tolerance (latent sector corruption, misdirected I/O, fsync failures, gray slowdowns); distilled into proof-guided-implementation. |
| `internals-ARCHITECTURE` | `reference_only` | `P3` | `skills/index-librorum-prohibitorum/references/systems-corpora-map.md` | Redirect stub pointing to top-level docs/ARCHITECTURE.md. |
| `internals-HACKING` | `reference_only` | `P3` | `skills/index-librorum-prohibitorum/references/systems-corpora-map.md` | TigerBeetle Zig build, VOPR CLI invocation, and single-assignee PR workflow notes; repo-specific contributor guide. |
| `internals-data_file` | `reference_only` | `P3` | `skills/index-librorum-prohibitorum/references/systems-corpora-map.md` | TigerBeetle superblock, WAL ring-buffer, and grid zone layout specification; engine-specific storage layout reference. |
| `internals-docs` | `covered_by` | `none` | `skills/maintain-docs/SKILL.md` | TigerBeetle website/documentation build conventions; general doc hygiene covered by maintain-docs. |
| `internals-lsm` | `reference_only` | `P3` | `skills/index-librorum-prohibitorum/references/systems-corpora-map.md` | LSM-Forest deterministic compaction bar/beat pacing design ensuring bounded worst-case write latency; engine-specific reference. |
| `internals-sync` | `reference_only` | `P3` | `skills/index-librorum-prohibitorum/references/systems-corpora-map.md` | TigerBeetle replica state-sync checkpoint catch-up protocol; engine-specific protocol reference. |
| `internals-talks` | `reference_only` | `P3` | `skills/index-librorum-prohibitorum/references/systems-corpora-map.md` | Bibliography of external TigerBeetle talks and papers; reference list only. |
| `internals-testing` | `distilled_into` | `none` | `skills/verification-harness-design/references/deductive-failure-catalog.md`, `skills/index-librorum-prohibitorum/references/systems-corpora-map.md` | Compact single-line VOPR state-matrix telemetry exposing replica role, view, checkpoint/commit watermarks, journal dirty/faulty counts, and bounded pipeline occupancy; distilled into verification-harness-design. |
| `internals-upgrades` | `reference_only` | `P3` | `skills/index-librorum-prohibitorum/references/systems-corpora-map.md` | Cluster-coordinated deterministic rolling binary upgrade protocol; engine-specific protocol reference. |
| `internals-vopr` | `distilled_into` | `none` | `skills/verification-harness-design/SKILL.md`, `skills/verification-harness-design/references/deductive-failure-catalog.md`, `skills/proof-guided-implementation/SKILL.md` | Deterministic Simulation Testing (VOPR): stubbing clock, network, and disk behind (git_sha, seed) for time-compressed packet drop/reorder, partition, and disk-corruption fault injection paired with production assertions and replica byte-parity checkers; distilled into verification-harness-design and proof-guided-implementation. |
| `internals-vsr` | `reference_only` | `P3` | `skills/index-librorum-prohibitorum/references/systems-corpora-map.md` | Viewstamped Replication consensus and Protocol-Aware Recovery specification; distributed consensus reference. |
| `start` | `reference_only` | `P3` | `skills/index-librorum-prohibitorum/references/systems-corpora-map.md` | TigerBeetle quick-start CLI walkthrough; product onboarding reference. |
