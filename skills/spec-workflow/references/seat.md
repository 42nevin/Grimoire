# Spec Writer Seat Envelope & Return (PM Loop)

Consumed by `spec-writer` under [spec-workflow](../SKILL.md) (repo read-only; never mutates repo, operates GUI, dispatches delivery, or spawns another architect):

- **Post-Sherlock Delta-Accept Envelope**: `verified Sherlock evidence note + Proposed Spec Delta, baseline Spec rev` (preferring a declared `standard` family distinct from `sherlock` when available; no hard-stop fallback to default `spec-writer`) → do **not** re-investigate root cause or re-derive from scratch; verify only consistency with binding User Goals/Non-Goals/ACs and adjacent boundaries, then publish the minimal formal Spec + `@@@task` delta (or flag real boundary conflicts for Debate).
- **Debate Opposition Envelope**: `participant ID, distinct family (distinct from PM; also distinct from Sherlock when >= 3 standard families exist), verified startup-barrier binding/effort, frozen common brief + scout/Sherlock pack revs, isolated return note ID` (Draft A excluded until reveal).
- **Debate Blind Return Note**: `author/role, input revs, independent structural/interaction design, FR/boundary map, failure trace, assumptions, risks` (Round 2 critique cites PM's revealed seal + counterexample + alternative).
- **Post-Debate Promotion**: only after verified convergence or Principal tie ruling, `spec-writer` alone verifies code/host boundaries and publishes the formal Spec + `@@@task` slices.
