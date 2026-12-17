# Upstream Lock & Distillation Ledger (`aws-builders-library`)

- **Upstream**: `https://aws.amazon.com/builders-library` (`current` @ `599e4b2c755284341adbdaecae9d0603c6ad7c3b`, `2026-12-17T03:36:44+00:00`)
- **Locked Snapshot**: `3` files, `788374` bytes, `tree_sha256=11da865ed1981b63...`
- **Triaged Units**: `3` total (`guide`=3)
- **Disposition Breakdown**: `distilled_into`=3

## 1. Coding-Agent & Harness Guides (3)

| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |
| --- | --- | :---: | --- | --- |
| `avoiding-fallback-in-distributed-systems` | `distilled_into` | `none` | `skills/first-principles-axiomatic-design/SKILL.md`, `skills/first-principles-axiomatic-design/references/practice-patterns-and-antipatterns.md`, `skills/proof-guided-implementation/SKILL.md`, `skills/proof-guided-implementation/references/proof-obligations-and-counterexamples.md` | Single-layer retry budgets (local token bucket), capped exponential backoff with full jitter + deterministic host-seeded timer schedules, anti-fallback / constant-work failover against bimodal latent paths, and caller client_token ACID idempotency with parameter-mismatch rejection and semantically equivalent retry responses distilled into public architecture and proof skills. |
| `making-retries-safe-with-idempotent-APIs` | `distilled_into` | `none` | `skills/first-principles-axiomatic-design/SKILL.md`, `skills/first-principles-axiomatic-design/references/practice-patterns-and-antipatterns.md`, `skills/proof-guided-implementation/SKILL.md`, `skills/proof-guided-implementation/references/proof-obligations-and-counterexamples.md` | Single-layer retry budgets (local token bucket), capped exponential backoff with full jitter + deterministic host-seeded timer schedules, anti-fallback / constant-work failover against bimodal latent paths, and caller client_token ACID idempotency with parameter-mismatch rejection and semantically equivalent retry responses distilled into public architecture and proof skills. |
| `timeouts-retries-and-backoff-with-jitter` | `distilled_into` | `none` | `skills/first-principles-axiomatic-design/SKILL.md`, `skills/first-principles-axiomatic-design/references/practice-patterns-and-antipatterns.md`, `skills/proof-guided-implementation/SKILL.md`, `skills/proof-guided-implementation/references/proof-obligations-and-counterexamples.md` | Single-layer retry budgets (local token bucket), capped exponential backoff with full jitter + deterministic host-seeded timer schedules, anti-fallback / constant-work failover against bimodal latent paths, and caller client_token ACID idempotency with parameter-mismatch rejection and semantically equivalent retry responses distilled into public architecture and proof skills. |
