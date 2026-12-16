# Consult Worksheet

Apply [spec-workflow](../SKILL.md) when PM delegates technical design directly to `spec-writer` without a PM design opinion:

1. **Consult fit**: local/code-internal design or refactor, single-owner technical contract, or settled path with zero open cross-module/schema/security/workflow tradeoffs and no competing PM thesis. *(Open boundary conflicts, 2nd-attempt architectural defects, or competing PM theses escalate to [Debate](debate.md); unsettled multi-paradigm global redesigns emit a Tourney Recommendation Card via PM to Principal.)*
2. **Authority split**: PM provides problem framing and User Goals/ACs—**zero PM architectural opinion**. `spec-writer` inspects actual code/host facts read-only and **alone** authors and publishes the formal Spec separating binding **User Goals / Non-Goals / ACs** from **revisable Design Hypotheses** (escalating via PM only if User Goals or Principal hard stops are affected).
3. **Handoff**: `1-to-1 user scenario <-> code/contract ID` | `User Goals, Non-Goals, ACs (binding)` | `Design Hypotheses (revisable)` | concise `@@@task` slices (`outcome, verification, expected area` + coarse module partition only if parallel implementors run concurrently).
