# Tourney Seat & Round-4 Auditor Envelope

For `spec-writer` (or external visual worker) under [tourney](../SKILL.md). Zero repo edits, GUI actions, sub-panels, formal Specs/leases, or delivery dispatch.

- **Envelope**: `participant ID, role (Candidate | R2 Peer Reviewer | R4 Blind Auditor | Nested Debate Opp), independent family, order, verified startup-barrier binding/effort, adapter ID, frozen input revs, closed-book allowlist, isolated return note ID`.
- **Closed-Book Audit**: read **only** allowlisted notes (`0` repo/file/shell/history reads, `0` children). Marshal verifies pre-seal via `readConversation`:
```js
const allow = new Set([...approvedNoteIds, returnNoteId]);
const msgs = await ws.agent.readConversation(seatAgentId, { includeToolCalls: true });
const bad = [];
for (const m of msgs) for (const tc of m.toolCalls ?? []) {
  const n = tc.name ?? "";
  if (/(read_file|run_command|file\.|host\.|script\.|agent\.(create|delegate))/.test(n)) bad.push(n);
  for (const id of String(tc.args ?? "").matchAll(/[0-9a-f]{8}-[0-9a-f-]{27}/gi)) if (!allow.has(id[0])) bad.push(id[0]);
}
return { totalMsgs: msgs.length, violations: bad };
```
- **R1 Blind Draft**: `author/role, input revs, distinct design, FR/discriminator map, cost/failure trace, assumptions, self-falsifier, risks`.
- **R2 1-on-1 Critique**: cites `Peer Candidate Draft <8-hex-sha>` as **equal peer** (`0` Principal/Marshal endorsement; own draft & 3rd seat excluded), counterexamples, and alternatives.
- **R4 Synthesis Audit**: read frozen primary artifacts first and **Marshal's synthesis strictly LAST**; verify numbers/invariants, flag defects, emit unified recommendation + Tier-2 card (under Partial-Peer Salvage, keep `v1` byte-identical and audit blinded salvage in an appendix of a separate unified note).
- **External Receipt**: binding readback, handoff note ID, winning claim, settlement, canonical report + full SHA-256 marker, consumed Marshal wake (missing = blocker).
