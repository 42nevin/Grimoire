# Upstream Lock & Distillation Ledger (`google-sre`)

- **Upstream**: `https://sre.google/sre-book` (`current` @ `7979df60dc2dd0a6127ee8b264457d90d2d9a570`, `2026-10-08T04:48:00+00:00`)
- **Locked Snapshot**: `2` files, `176655` bytes, `tree_sha256=6627861ed6013854...`
- **Triaged Units**: `2` total (`guide`=2)
- **Disposition Breakdown**: `distilled_into`=2

## 1. Coding-Agent & Harness Guides (2)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `addressing-cascading-failures` | `distilled_into` | `none` | `skills/first-principles-axiomatic-design/SKILL.md`, `skills/first-principles-axiomatic-design/references/practice-patterns-and-antipatterns.md` | Client-side adaptive throttling (max(0, (reqs - K*accepts)/(reqs + 1))), criticality-tiered LIFO/CoDel overload queue shedding, decoupling liveness health checks from lock/overload contention, 1%-ramped cold-cache recovery, and degradation exit hysteresis distilled into first-principles-axiomatic-design. |
| `handling-overload` | `distilled_into` | `none` | `skills/first-principles-axiomatic-design/SKILL.md`, `skills/first-principles-axiomatic-design/references/practice-patterns-and-antipatterns.md` | Client-side adaptive throttling (max(0, (reqs - K*accepts)/(reqs + 1))), criticality-tiered LIFO/CoDel overload queue shedding, decoupling liveness health checks from lock/overload contention, 1%-ramped cold-cache recovery, and degradation exit hysteresis distilled into first-principles-axiomatic-design. |
