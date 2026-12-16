# Tourney Seat & Round-4 Auditor Envelope

Consumed by `spec-writer` (or an external visual bridge worker) when assigned by `marshal` under [tourney](../SKILL.md). Never mutates repo, operates GUI, convenes sub-panels, writes formal Specs/leases, or dispatches delivery.

- **Seat Envelope**: `participant ID, role (Candidate | R2 Peer Reviewer | R4 Blind Auditor | Nested Debate Opposition), independent family, order, verified startup-barrier binding/effort, adapter ID, frozen input manifest/revs, closed-book allowlist, isolated return note ID`.
- **Closed-Book Compliance**: in closed-book Tourney sessions, read **only** explicitly allowlisted notes—zero repo/file/shell reads, zero workspace history, zero child spawns (`scout`/`sherlock` disabled in closed-book mode). Marshal audits every native tool call via `readConversation` before sealing:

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
- **Round 1 Blind Draft**: `author/role, input revs, genuinely distinct structural/interaction design, FR/discriminator map, cost/failure trace, assumptions, self-falsifier, risks`.
- **Round 2 1-on-1 Peer Critique**: cites `Peer Candidate Draft <8-hex-sha>` as an **equal peer** (zero Principal/Marshal endorsement; reviewer's own draft and 3rd seat excluded), concrete counterexamples against shared FRs/discriminators, and concrete alternatives.
- **Round 4 Blind Synthesis Audit**: read all frozen primary artifacts first and read **Marshal's draft synthesis strictly LAST**; independently verify numbers/invariants, report every defect, and emit a unified architecture recommendation + Tier-2 card (under Partial-Peer Salvage, keep blind `v1` byte-identical and audit the blinded salvage ledger in a dedicated appendix of a separate unified note).
- **External Delivery Receipt**: effective binding readback, handoff note ID, winning claim, complete settlement, canonical report + full SHA-256 marker, consumed matching Marshal wake (missing evidence = blocker; never widen access or self-substitute).
