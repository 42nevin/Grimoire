---
name: implementation-craft
description: "Apply FCIS pure-core boundaries, single-pass boundary parsing, owned cutovers vs. Semver deprecation, and root-cause fault handling in production code."
---

# Implementation Craft

1. **Pragmatic FCIS**: keep domain transitions deterministic and I/O-free (`&mut self` in-place mutation over wasteful clones) with a thin transactional I/O shell. **Ban mock-I/O traits (`MockCtrl`) or mid-write test hooks inside the core**; place mockable I/O traits strictly at outer adapters (reconciling `rust-best-practices` seams with core purity).
2. **Subtract & cut over** (`principle-subtract-before-you-add`, `principle-migrate-callers-then-delete-legacy-apis`): delete dead paths/shims before adding code. If the repo owns all callers, migrate every caller and delete the old API in **one wave** (`0` internal `#[deprecated]` shims); for **published external APIs**, preserve Semver (`#[deprecated]` at outer facade until major bump).
3. **Single-boundary parsing & root causes** (`principle-boundary-discipline`, `principle-fix-root-causes`): parse untrusted external input once at the edge into narrow types/typed errors (no interior re-checks or silent default fallbacks); make internal breaches unrepresentable or assert fast at origin (`0` UB); add retries/fallbacks **only** with concrete failure evidence + trigger/cost. Lookup tables: [references/boundary-and-migration-patterns.md](references/boundary-and-migration-patterns.md).
