---
name: codebase-coherence-audit
description: Audit accumulated inconsistencies, incomplete migrations, redundant mechanisms, and obsolete scaffolding after sustained incremental or agent-assisted development. Use for codebase coherence and structural-debt reviews, not routine diff review, cosmetic cleanup, or performance-only tuning.
---

# Codebase Coherence Audit

Central question: **Given currently accepted requirements, do all affected parts implement compatible rules, and does each mechanism still earn its existence?**
Prioritize semantic consistency, clear ownership, completed transitions, and removal of unnecessary mechanisms—not micro-optimizations, style nits, or greenfield rewrites.

## Authority & Scope

- **Strictly read-only audit** (not implementation permission): do not edit source, config, deps, branches, or user data, and do not commit. Requested reports and disposable scratch outputs are allowed; run existing checks only with safe fixtures. Do not delegate unless authorized.
- **Record basis**: branch/commit, relevant uncommitted changes, access/execution limits, exclusions, and sampling. Never restrict a repository-wide request to only the latest diff—start with a broad structural scan, then trace top candidates across boundaries.
- Converse in the user's language; write persistent reports in English unless requested otherwise. Missing test/history access limits confidence, not a qualified source-based audit.

## Present-Day Contract & Tracing

- Read applicable rules, accepted requirements/decisions, and implementation; separate accepted behavior, planned work, experiments, transitional states, and superseded assumptions.
- Neither existing code nor old docs are auto-authoritative; recency, renamed types, passing tests, or completed task labels do not prove authority or completion. Flag unresolved conflicts—never invent product decisions.
- Use git history and **logical coupling** (co-change) selectively as investigative leads, never proof of defect/causation; older untouched consumers are often most revealing.
- Map each strong candidate end-to-end: **`Contract → owner → producers/consumers → lifecycle & alternate paths → retirement obligations → verification`** (covering creation, edit, import, serialization, reload, undo, deletion, recovery, concurrency, and platform/config variants as applicable).
- Hunt 6 coherence failure classes:
  1. **Incomplete propagation / semantic drift**: one path enforces a new rule while another keeps old meaning—always show **both sides and their connecting path** plus sibling paths sharing the cause.
  2. **Multiple authorities**: independently maintained rules/defaults/validation/state that can disagree (**DRY** = single authoritative knowledge, not visual text similarity).
  3. **Unfinished transitions**: **Parallel Change** missing contraction—old writers/readers/adapters/flags coexist with new ones without an ongoing obligation or retirement condition.
  4. **Compensating patches / misplaced responsibility**: consumers repeatedly repair upstream output or bypass the intended owner.
  5. **Orphaned complexity**: expired features/constraints leave reachable scaffolding, config, persistence fields, or deps behind (reachable ≠ necessary).
  6. **Verification & operational drift**: tests, fixtures, build/release paths, or active docs preserve obsolete assumptions.

## Challenge Diagnosis & Reuse First

- **Code Smell ≠ finding**: before recommending removal or consolidation, check legitimate reasons for differences (platform behavior, trust boundaries, independent domain rules, snapshots/caches, public APIs, persisted data, offline clients, staged migrations).
- **Text search (`rg`/grep) zero hits ≠ safe deletion**: check codegen (`build.rs`), registrations, build features, external consumers, and historical data; neither assume nor invent compatibility obligations.
- Separate source-established facts, observed behavior, inferred consequences, and unresolved assumptions; state confidence and basis; never attribute blame without evidence.
- Structural findings need a concrete eliminated obligation (duplicated decision, sync burden, bypass route)—never "cleaner" or "less code." Source inspection is never a measured speedup.
- Inspect existing repo utilities/deps first, then primary upstream sources for actual versions/platform (exclude private code/identifiers/data from public searches; disclose unavailable research). Optional background sources: `references/methods.md`.

## Smallest Complete Correction

Compare leaving alone, removing unnecessary work, reusing/consolidating, and targeted redesign (simplest sufficient ≠ smallest diff; never centralize genuinely independent rules or relocate complexity). For each recommendation specify:
1. **Target contract & ownership**: what becomes authoritative, what stays intentionally distinct, preserved capabilities/safety guarantees.
2. **Complete affected surface**: producers, consumers, lifecycle paths, schemas, settings, tests, active docs, and explicit unverified/out-of-scope edges.
3. **Retirement & transition**: what retires, what temporarily coexists, concrete exit/retirement condition (checking old-data/offline-client obligations first; never stop at "introduce replacement").
4. **Verification**: reproducible scenario + expected invariant distinguishing coherent behavior from the bug, counterexamples, and invalidating evidence.

Separate behavior-preserving cleanup, correctness fixes, and product decisions. Reuse existing behavior-level tests; do not run the full suite by habit during an audit; record exact checks run.

## Report Format

Start with inspected scope/revision, evidence limits, main conclusion, and a compact coverage map (checked rules/flows, owners, unresolved boundaries—not a file dump). Group material findings by root cause (prioritized by impact, propagation risk, confidence, and total cost; no quota):

### [ID] Concrete mismatch or unnecessary mechanism
- **Contract & evidence**: governing rule + exact file/symbol refs for both sides (or expired purpose).
- **Consequence & diagnosis**: failure scenario/maintenance burden, root cause, evidence status, confidence, counterevidence.
- **Complete correction**: target ownership, affected surface, changes/retirements, transition conditions, why it beats simpler alternatives.
- **Validation & decision**: reproducible check, unresolved assumptions, source links, disposition (`act now` | `verify first` | `seek product decision` | `retain intentionally`).

End with: (1) ordered sequence of coherent corrections/bounded checks, (2) significant tempting changes rejected, (3) first concrete action. Keep unrelated urgent defects separate. Skip formatting nits, arbitrary size limits, and speculative abstractions; report remaining gaps honestly.
