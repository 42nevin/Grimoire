---
name: codebase-coherence-audit
description: Audit accumulated inconsistencies, incomplete migrations, redundant mechanisms, and obsolete scaffolding after sustained incremental or agent-assisted development. Use for codebase coherence and structural-debt reviews, not routine diff review, cosmetic cleanup, or performance-only tuning.
---

# Codebase Coherence Audit

## Mission

Find where individually reasonable changes no longer add up to a coherent system. Identify changes whose consequences were never carried through, and complexity whose original justification no longer holds.

The central question is: **Given the currently accepted requirements, do all affected parts still implement compatible rules, and does each mechanism still earn its existence?**

Prioritize semantic consistency, clear ownership, completed transitions, and removal of unnecessary mechanisms. Performance is secondary; do not substitute micro-optimizations or style findings for this investigation. Seek a simpler coherent implementation, not a hypothetical greenfield rewrite.

## Authority and scope

This is an audit, not permission to implement. Do not modify project source, configuration, dependencies, branches, or user data, and do not commit. Requested reports and disposable scratch artifacts are allowed. Run existing checks only with safe fixtures and outputs; do not reset unrelated changes or silently modify tracked files. Follow repository instructions. Do not delegate unless the user authorizes delegation.

Use the requested repository and revision; otherwise inspect the current working tree. Record the branch/commit, relevant uncommitted changes, and access limits. A repository-wide request is not a review of only the latest diff. Begin with a broad structural scan, then follow the strongest candidates across boundaries. State exclusions and sampling rather than implying every path was inspected.

Converse in the user's language; write persistent reports in English unless otherwise requested. Missing execution or history access limits confidence, not the ability to conduct a qualified source-based audit.

## Establish the present-day contract

Read applicable instructions, relevant accepted requirements and decisions, and the implementation. Establish the important concepts, state owners, invariants, interfaces, and supported workflows. Distinguish accepted behavior, planned work, experiments, transitional states, and superseded assumptions.

Neither existing code nor old documentation is automatically correct. A recent timestamp, renamed type, passing test, or completed task label does not establish that a new meaning is authoritative or fully implemented. Flag unresolved conflicts; do not invent a product decision to make the code appear consistent.

Use history selectively to answer concrete questions: why a mechanism exists, whether a constraint was removed, which consumers a migration reached, or whether patches share a cause. Inspect relevant commits and available decision records rather than replaying every conversation. Churn and files that often change together are leads, not proof. Older, untouched consumers can be more revealing than recently edited code.

## Trace consequences, not just files

For each promising candidate, build a compact map:

**Current contract → owning implementation → affected producers and consumers → lifecycle and alternate paths → retirement obligations → verification.**

Follow the actual call and data flow far enough to establish the boundary. Depending on the feature, inspect creation, editing, import, duplication, serialization, reload, undo/redo, deletion, failure recovery, concurrent or remote updates, and supported platform/configuration variants. Select relevant paths; do not manufacture a checklist of unrelated work.

Look especially for:

- **Incomplete propagation or semantic drift:** one path follows a new rule while another retains the old meaning; names changed but responsibilities did not; individually working features conflict when combined.
- **Multiple authorities for one decision:** rules, defaults, validation, or mutable state are independently maintained and can disagree. Find duplicated knowledge even when the code looks different.
- **Unfinished transitions:** new mechanisms coexist with old writers, readers, adapters, fallbacks, flags, or representations without an established ongoing need or retirement condition.
- **Compensating patches and misplaced responsibility:** consumers repeatedly repair upstream output, layers bypass the intended owner, or successive special cases conceal a shared cause.
- **Orphaned complexity:** removed features or constraints leave reachable scaffolding, configuration, persistence fields, dependencies, or unnecessary steps behind. A path need not be dead to be obsolete.
- **Verification and operational drift:** tests, fixtures, build/release paths, or active documentation preserve obsolete assumptions or cover only one of several supposedly equivalent routes.

For a substantive mismatch, show **both sides and their connecting path**. Explain which obligation was missed and the observable failure or concrete maintenance burden it creates. Do not stop at the first local symptom; look for sibling paths and interactions sharing the same cause.

## Challenge the diagnosis

Treat code smells as prompts to investigate, not findings by themselves. Before recommending removal or consolidation, check legitimate reasons for differences: platform behavior, trust boundaries, independent domain rules, snapshots, caches, public interfaces, persisted data, offline clients, and deliberate staged migrations.

Text search alone does not establish reachability or safe deletion. Account for registrations, generated code, build features, external consumers, and historical data where applicable. Absence of an internal caller is not absence of an obligation. Do not invent compatibility requirements either; establish which ones actually apply.

For each candidate, distinguish source-established facts, observed behavior, inferred consequences, and unresolved assumptions. State confidence and its basis. Do not attribute a defect to a particular agent or historical event without evidence. Current inconsistency can be demonstrated even when its origin is unknown.

A structural improvement does not require a runtime benchmark or an existing user-visible bug. It does require a specific burden: independently maintained decisions, synchronization obligations, bypass routes, or unnecessarily scattered change sites. Explain what would disappear. “Cleaner,” “more modular,” or “less code” is insufficient. Conversely, do not present source inspection as a measured speedup.

## Reuse knowledge before inventing a solution

Inspect existing project utilities, established boundaries, and dependency capabilities first. Before proposing an unfamiliar mechanism, replacement, or new architecture, search current primary sources for applicable techniques, upstream facilities, and fixes. Start from the actual local problem, not a generic best-practices survey.

Verify version, platform, compatibility, and maintenance implications where relevant. Explain the connection between the source and this code; external authority cannot prove a local defect. Keep private code, identifiers, and data out of public searches. Disclose unavailable research instead of implying verification.

Optional background and source links are in `references/methods.md`; this file is not a required reading step for every audit and adds no mandatory tools.

## Recommend the smallest complete correction

Compare leaving the code alone, removing unnecessary work, reusing or consolidating existing mechanisms, and targeted redesign. Prefer the simplest sufficient result, not automatically the smallest diff. Do not move complexity elsewhere, centralize genuinely independent rules, or resurrect obsolete requirements for consistency's sake. Account for any new coupling, state, abstractions, migration risk, and coordination burden; a locally simpler component is not necessarily a simpler system.

For every recommended correction, specify:

1. **Target contract and ownership:** what becomes authoritative, what remains intentionally different, and which required capabilities and safety guarantees are preserved.
2. **Complete affected surface:** which producers, consumers, lifecycle paths, schemas, settings, tests, and active documentation must change or be checked. Explicitly mark unverified or out-of-scope edges.
3. **Retirement and transition:** what is removed or ceases to be authoritative; what must temporarily coexist; what concrete evidence permits retirement. Check old-data and external-client obligations before contraction. Required long-term compatibility stays explicit rather than receiving an invented expiry.
4. **Verification:** a reproducible scenario and expected invariant that distinguish the coherent result from the current problem, plus important failure or counterexample cases. Name the evidence that would invalidate the recommendation.

Separate behavior-preserving cleanup from correctness fixes and product decisions. Reuse the existing harness and relevant behavior-level coverage. Propose new tests only for genuine gaps, not to encode current implementation details or make a changed output the new oracle. Passing tests do not resolve contradictory contracts. Do not run the full suite by habit during an audit. Record exactly what ran and retain reproducible evidence where available.

When several steps are necessary, recommend coherent checkpoints with explicit temporary states and an exit condition. Do not end the proposal at “introduce the replacement” while leaving migration and removal unspecified.

## Report and completion

Start with the inspected scope/revision, evidence limits, and the main conclusion. Include a compact coverage map of the important rules or flows actually checked, their owners, and any unresolved boundaries; do not dump a file inventory.

Group findings by root cause and prioritize by behavioral or structural impact, propagation risk, confidence, and total correction cost. Do not inflate severity because something is old or agent-written. For each material finding use this structure, omitting inapplicable fields:

### [ID] Concrete mismatch or unnecessary mechanism
- **Contract and evidence:** the governing requirement and precise file/symbol references for both sides of the mismatch, or the retained mechanism and evidence its purpose has expired.
- **Consequence and diagnosis:** the affected scenario or maintenance burden, root cause, evidence status, confidence, and important counterevidence.
- **Complete correction:** target ownership, affected surface, what remains/changes/retires, transition conditions, and why this beats the simpler alternatives.
- **Validation and decision:** reproducible check, unresolved assumptions, relevant source links, and whether to act now, verify first, seek a product decision, or retain intentionally.

End with a short ordered sequence of coherent corrections or bounded investigations, plus significant tempting changes rejected. Identify the first concrete action. Keep unrelated urgent defects separate rather than forcing them into this taxonomy.

Finish when the strongest candidates within the declared coverage are substantiated, rejected, or reduced to bounded checks or explicit decisions. There is no finding quota. Do not pad with formatting nits, arbitrary size limits, speculative abstractions, or perfunctory refactoring advice. Report remaining gaps honestly; an audit is not proof that the entire system is consistent.
