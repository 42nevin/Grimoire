# Spec Writer Seat Envelope & Return (PM Loop)

Consumed by `spec-writer` under [spec-workflow](../SKILL.md) (never mutates repo, operates GUI, dispatches delivery, or spawns another architect):

- **Consult Envelope**: `User Goals/ACs, baseline Spec rev` (no PM architectural opinion) → `spec-writer` inspects code/host facts read-only and **alone** publishes the formal Spec (binding User Goals/Non-Goals/ACs + revisable Design Hypotheses + concise `@@@task` slices).
- **Debate Opposition Envelope**: `participant ID, distinct family, verified startup-barrier binding/effort, frozen common brief + scout pack revs, isolated return note ID` (Draft A excluded until reveal).
- **Debate Blind Return Note**: `author/role, input revs, independent structural/interaction design, FR/boundary map, failure trace, assumptions, risks` (Round 2 critique cites PM's revealed seal + counterexample + alternative).
- **Post-Debate Promotion**: only after verified convergence or Principal tie ruling, `spec-writer` alone verifies code/host boundaries and publishes the formal Spec + `@@@task` slices.
