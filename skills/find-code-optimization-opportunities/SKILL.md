---
name: find-code-optimization-opportunities
description: Find and prioritize evidence-backed improvements when explicitly asked to audit a codebase or subsystem for optimization opportunities.
---

# Find Code Optimization Opportunities

Find changes worth making (performance, correctness, or structural simplicity) while preserving required capabilities and safety guarantees. Judge the whole affected system, not isolated aesthetics.

## Authority & Scope

- **Read-only investigation**: do not edit project files or commit. Run existing checks or bounded experiments only with disposable data/scratch outputs; never touch production data.
- **Explicit scope & revision**: use the requested scope/revision, or select and state promising subsystems. Never silently restrict a repository-wide request to recent commits. Record the revision, relevant dirty state, and runtime/access limits. Continue without pausing for routine approval; missing runtime access limits verification, not a qualified source analysis.

## Investigation

1. **Intent vs reality**: inspect requirements, architecture decisions, implementation, and existing evidence. Separate required behavior, accidental behavior, and superseded assumptions; neither old docs nor current code are auto-truth. Do not invent future requirements to justify redesigns.
2. **Trace mechanisms across boundaries**: follow representative user operations and state/data flow—not isolated files—looking for unnecessary work, repeated serialization/conversion, excessive invalidation, unclear ownership, duplicated rules/state, fragmented responsibilities, and incomplete migrations (search directions, not a finding quota).
3. **Research before inventing**: check existing repo utilities and dependency capabilities first, then primary upstream sources for relevant algorithms/APIs/fixes matching actual versions and platform (exclude private code, data, and secrets; disclose unavailable research). Generic best practices are not local evidence.
4. **Try to disprove each candidate**: check callers, consumers, lifecycle, and counterexamples—apparent duplicates/caches/compat paths may guard crash-recovery or safety boundaries, and zero text-search hits never prove dead code. Compare leaving alone, deleting unnecessary work, reusing an existing mechanism, and targeted redesign (simplest sufficient ≠ smallest diff). Label intentional behavior changes as **bug fixes** or **product/design changes**, never transparent refactoring.
5. **Match verification to the claim**:
   - *Structural*: state the exact eliminated obligation (rules, state sync, change propagation)—never vague "better maintainability."
   - *Performance*: state workload, input scale, cost mechanism, and affected metric; use representative profiles/benchmarks when available (local saving ≠ end-to-end gain). Source-derived complexity/operation counts are not measured speedups—**never invent percentages**.
   - Reuse behavior-level tests; propose new tests only for real gaps; report exact commands run and remaining uncertainty.
6. **Prioritize & finish**: merge shared root causes; rank by material impact, evidence strength, and total change cost/risk. Separate justified changes from hypotheses requiring measurement. Stop once top candidates are substantiated, rejected, or reduced to bounded experiments (no finding quota; "no worthwhile change established" is valid).

## Deliverable

Open with inspected scope/revision, evidence limits, and main recommendation. Report only material findings ordered by priority:
- **Location & scenario**: file/line or symbol refs, execution path, when it matters.
- **Evidence & impact**: concrete cost/defect; label measured result vs source-established fact vs hypothesis, plus confidence and basis.
- **Proposed change**: smallest coherent improvement and why it beats leaving alone or simpler alternatives.
- **Tradeoffs & boundaries**: semantics/safety preserved, counterevidence, risks, added complexity/deps.
- **Validation**: reproducible check/workload, expected signal, invalidating evidence, and upstream citations where used.

End with a concise action sequence (**justified now**, **measurements needed first**, **significant tempting changes rejected**—omit empty sections) and **one concrete first action** (not a generic refactoring program). Skip formatting nits, arbitrary file/function size limits, and speculative abstractions; keep correctness fixes, structural simplification, and runtime optimization distinct.
