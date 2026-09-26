---
name: find-code-optimization-opportunities
description: Find and prioritize evidence-backed improvements when explicitly asked to audit a codebase or subsystem for optimization opportunities.
---

# Find Code Optimization Opportunities

Find changes worth making, not merely changes that could be made. Improve performance, correctness, or structural simplicity while retaining required capabilities and safety guarantees. Judge the whole affected system, not isolated code aesthetics.

## Scope and authority

This is an investigation, not an implementation task. Do not edit project files or commit changes. Existing checks and bounded experiments may run with disposable data and scratch outputs; do not touch production data. Follow applicable repository instructions and reuse its tooling.

Use the requested scope and revision. Otherwise, inspect the current repository, identify promising subsystems, and state the scope selected. Do not silently restrict a repository-wide request to recent changes. Record the revision and any relevant uncommitted changes or access limits.

Continue the investigation without pausing for routine approval. Missing runtime access limits what you can verify; it does not prevent a clearly qualified source-based analysis.

## Investigation

1. **Establish intent and reality.** Read the relevant requirements, architecture decisions, implementation, and existing evidence. Distinguish required behavior from accidental behavior and superseded assumptions. Identify contradictions rather than treating either old documentation or current code as unquestionable truth. Do not invent future requirements to justify a redesign.

2. **Follow mechanisms across boundaries.** Trace representative user operations and their state/data flow, not just individual files. Look for unnecessary work, repeated computation or conversion, excessive invalidation, unclear ownership, duplicated rules or state, fragmented responsibilities, and obsolete paths left by incomplete migrations. Let evidence guide depth. These are search directions, not a checklist that must produce findings.

3. **Research before inventing.** Once the local problem is understood, inspect existing project utilities and dependency capabilities. Search current primary sources for relevant algorithms, APIs, upstream fixes, and established techniques before recommending a new mechanism or replacement. Verify applicability to the actual versions, configuration, and platform. Distinguish shipped behavior from proposed changes. Explain exactly what the external knowledge improves here; generic best practices are not evidence of a local problem. Keep searches targeted and exclude private code, data, and secrets. Disclose unavailable research rather than guessing.

4. **Try to disprove each candidate.** Check callers, consumers, lifecycle, and counterexamples. An apparent copy, cache, compatibility path, or duplicate may protect a real boundary. A missing text-search reference alone does not prove code is dead. Compare leaving it alone, deleting unnecessary work, reusing an existing mechanism, and making a targeted redesign. Prefer the simplest sufficient solution, not automatically the smallest diff. Check net complexity, coupling, migration risk, and dependency burden. Label intentional behavior changes as bug fixes or product/design changes, not transparent refactoring.

5. **Match verification to the claim.** Use source evidence to establish structural facts; explain the concrete reduction in rules, state synchronization, or change propagation rather than claiming “better maintainability.” For performance, identify the workload, input scale, cost mechanism, and affected metric. Use representative profiles or focused benchmarks when available; distinguish a local saving from an end-to-end improvement. Compare equivalent functionality and safety guarantees under comparable conditions. Source-derived operation counts or complexity bounds are useful, but are not measured speedups. Never invent percentages. Reuse relevant behavior-level tests and the existing harness; propose new tests only for genuine coverage gaps, not to freeze implementation details. Report what was actually run, the results, and remaining uncertainty.

6. **Prioritize and finish.** Merge symptoms with a common root cause. Rank by material impact, supporting evidence, and total change cost/risk, including complexity introduced. Separate justified changes from promising hypotheses that need measurement. Do not stop at easy cosmetic findings while important candidates remain unexamined. Finish when the strongest candidates in the stated scope are substantiated, rejected, or reduced to explicit bounded experiments. No finding quota is required; “no worthwhile change established” is a valid conclusion.

## Deliverable

Start with the inspected scope/revision, evidence limits, and the main recommendation. Report only material findings, ordered by priority. For each, provide:

- **Location and scenario:** file/line or symbol references, the relevant execution path, and when it matters.
- **Evidence and impact:** the concrete cost or defect; distinguish measured results, source-established facts, and hypotheses. State confidence and its basis.
- **Proposed change:** the smallest coherent improvement and why it beats leaving the code unchanged or using a simpler alternative.
- **Tradeoffs and boundaries:** required semantics to preserve, important counterevidence, risks, and any new complexity or dependencies.
- **Validation:** the next reproducible check, fixture/workload, expected signal, and evidence that would invalidate the recommendation. Cite applicable upstream sources where used.

End with a short sequence of actions: changes justified now, measurements needed first, and significant tempting changes rejected. Omit empty categories. Recommend a concrete first action, not a generic refactoring program.

Do not pad the report with formatting nits, arbitrary file/function size limits, speculative abstractions, or claims that fewer lines or more modules necessarily mean better code. Keep correctness fixes, structural simplification, and runtime optimization distinct.
