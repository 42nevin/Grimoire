# Solo worksheet

Use the tier gate in [the protocol](../SKILL.md). Record positive evidence, not unchecked boxes:

| Gate | Evidence to attach |
| --- | --- |
| Local approval | Spec note ID, approved revision and milestone boundary |
| Contract and schema unchanged | Existing contract and schema touched or explicitly unaffected |
| Permission/security and specialist boundaries unchanged | Existing owners, capabilities and unchanged controls |
| Not a repeated architectural defect | Attempt record and why the defect is local |
| No open design tradeoff | Existing decision or evidence that no new choice is needed |

Example: after export download behavior is approved locally, an internal counter is corrected without changing the download response, retention schema, or access rules. If the correction instead requires a retention-policy choice, use Debate (unless the Arena gate applies).

## Boundary handoff form

- User scenario and corresponding FR/DP or code boundary.
- Authorized inputs, outputs, side effects and failure behavior; unchanged promises.
- Evidence and remaining risks; record deferred work separately.
- For each disjoint `@@@task`: title, exact write set, inputs, DoD and verification.
