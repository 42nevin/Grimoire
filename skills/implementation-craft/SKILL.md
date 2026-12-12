---
name: implementation-craft
description: "Apply FCIS pure-core boundaries, single-pass boundary parsing, owned cutovers vs. SemVer deprecation, and root-cause fault handling in production code."
---

# Implementation Craft

1. **Pragmatic FCIS**: keep domain transitions deterministic and I/O-free (`&mut self` in-place mutation over wasteful clones) with a thin transactional I/O shell. **Ban mock-I/O traits (`MockCtrl`) or mid-write test hooks inside the core**; place mockable I/O traits strictly at outer adapters (reconciling `rust-best-practices` seams with core purity).
2. **Subtract & cut over** (`principle-subtract-before-you-add`, `principle-migrate-callers-then-delete-legacy-apis`): delete private dead code first, not published contracts. If the repo owns all callers, migrate every caller and delete the old API in **one wave** (`0` internal `#[deprecated]` shims); for **published external APIs**, preserve SemVer (`#[deprecated]` at outer facade until major bump).
3. **Boundary parsing** (`principle-boundary-discipline`): parse untrusted input once per trust boundary into narrow types; return typed errors for expected failures. No interior rechecks or silent defaults. Make internal invariant breaches unrepresentable or fail fast with contextual assertions at origin (`0` UB).
4. **Recovery** (`principle-fix-root-causes`): retry or fall back only with concrete failure evidence, a trigger, bounded cost and a contract-valid outcome. A transient fault alone never authorizes replay of a non-idempotent write. Prove the first attempt had no effect and cannot still commit, or prove replay cannot duplicate effects. Lookup tables: [references/boundary-and-migration-patterns.md](references/boundary-and-migration-patterns.md).
