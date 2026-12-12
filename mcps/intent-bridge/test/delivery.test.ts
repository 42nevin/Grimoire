import assert from "node:assert/strict";
import test from "node:test";
import { randomUUID } from "node:crypto";
import { prepareReportAppend, verifyDelivery } from "../src/handoff.js";

const ownerAgentId = "agent-12345678-1234-4234-8234-123456789abc";
const expected = { workspaceId: "demo", noteId: "sample", ownerAgentId };
const claimToken = "00000000-1234-4123-8123-456789abcdef";
const report = prepareReportAppend("  Result\r\nOK  ", 100, new Date(0), claimToken);
const content = "---\nowner_agent_id: " + ownerAgentId + "\n---\nBrief" + report.formatted;
const claim = { claimed: true, claimToken, handoff: expected };
const settlement = { ...expected, ok: true, status: "complete",
  report: { ...expected, ok: true }, notification: { status: "notified" } };
const note = { ...expected, content, full: true, status: "complete" };
const wake = { ...expected, received: true, source: "intent-bridge" };
const evidence = { expected, claim, settlement, note, wake };

test("owner checks exact claim, canonical frame and consumed wake independently", () => {
  const result = verifyDelivery(evidence);
  assert.deepEqual(result, { claimed: true, settled: true, reportVerified: true, wakeReceived: true, verified: true });
  assert.equal(JSON.stringify(result).includes(claimToken), false);
});
test("queue receipt is not consumption; UI observation is not a claim", () => {
  assert.equal(verifyDelivery({ ...evidence, wake: undefined }).wakeReceived, false);
  assert.equal(verifyDelivery({ expected, submitted: true }).claimed, false);
});
for (const [problem, patch] of Object.entries({
  "wrong owner": { claim: { ...claim, handoff: { ...expected, ownerAgentId: "agent-12345678-1234-4234-8234-123456789def" } } },
  "different note": { settlement: { ...settlement, noteId: "another" } },
  "different wake": { wake: { ...wake, workspaceId: "elsewhere" } },
  "held finish": { settlement: { ...settlement, concurrentIntentEditWarning: "hold" } },
  "missing claim": { claim: undefined },
  "wrong digest": { note: { ...note, content: content.replace("OK", "edited") } },
  "wrong token": { claim: { ...claim, claimToken: randomUUID() } },
  "duplicate frame": { note: { ...note, content: content + report.formatted } },
  "legacy marker": { note: { ...note, content: content.replace(" sha256:" + report.sha256, "") } },
  "redacted": { note: { ...note, content: "claimed report" } },
  "truncated": { note: { ...note, full: false } },
  "owner changed": { note: { ...note, content: content.replace(ownerAgentId, "other") } },
})) test(problem + " prevents relay", () => assert.equal(verifyDelivery({ ...evidence, ...patch }).verified, false));
