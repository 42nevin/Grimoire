# Consult Worksheet

Apply [spec-workflow](../SKILL.md) when PM delegates technical design or causal re-leasing to `spec-writer` without a PM design opinion:

1. **Consult fit**: confirm one of the following holds without an unresolved cross-module/schema/security/workflow tradeoff or competing PM architectural thesis:
   - Local/code-internal design or refactor under an approved local Spec baseline (note ID, rev, milestone boundary);
   - Runtime causal re-lease (`[NEEDS SPEC-WRITER RULING]`) restoring approved `L1` within both ceilings;
   - Single-owner technical contract with one clear path and zero open design tradeoffs.
   *(Any unproven cross-module boundary conflict, 2nd-attempt architectural defect, or competing PM thesis escalates to [Debate](debate.md); unsettled multi-paradigm global redesigns emit a Tourney Recommendation Card via PM to Principal.)*
2. **Authority split**: PM provides problem framing, approved `L1`/AC, and budget envelope—**zero PM architectural opinion**. `spec-writer` inspects code/facts, applies `delivery-authority` pre-edit admission, and **alone** authors and publishes the formal Spec + `@@@task` leases (or returns Tier-2 escalations via PM to Principal).
3. **Handoff**: `1-to-1 user scenario <-> FR/DP/code ID` | `inputs, outputs, side effects, failure behavior` | `evidence, deferred items, residual risk` | disjoint `@@@task` leases (`title, write set/exclusions, inputs, DoD, verification`).
