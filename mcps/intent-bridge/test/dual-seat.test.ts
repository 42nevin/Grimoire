import test, { type TestContext } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { loadConfig } from "./config.js";
import { LeaseFile } from "../src/leases.js";
import type { AllowedRpcMethod, IntentdClient } from "../src/rpc.js";
import { createBridgeServer } from "../src/server.js";
import { HandoffBridgeService, type ReadHandoffResult } from "../src/service.js";

const WORKSPACE = "review";
const LIAISON = "agent-11111111-1111-4111-8111-111111111111";
const PM = "agent-22222222-2222-4222-8222-222222222222";
const R1 = "blind-draft";
const R2 = "cross-critique";
const FACTS_NOTE = "common-facts";
const PEER_NOTE = "native-peer-draft";
const common = "Problem: review a background export design.\nFact: downloads may be retried.";
const nativeDraft = "Persist export progress independently of the download.";
const geminiDraft = "Keep downloads available after an interrupted connection.";
const nativeCritique = "Keep completed files available for a bounded retention window.";
const geminiCritique = "Resume an interrupted download from its last confirmed byte.";

type HandoffId = typeof R1 | typeof R2;
type Settlement = Awaited<ReturnType<HandoffBridgeService["settleHandoff"]>>;
type Wake = { id: string; noteId: string };
type Trace = [actor: string, action: string, input: string];

function note(id: string, content: string, tags: string[] = []) {
  return {
    id, title: id, content, tags, workspaceId: WORKSPACE, rev: 1,
    isArchived: false,
    metadata: { task: { status: "not_started" } },
  };
}

function fakeIntent() {
  const notes = new Map([
    ["spec", note("spec", "Original Spec")],
    [FACTS_NOTE, note(FACTS_NOTE, common)],
    [PEER_NOTE, note(PEER_NOTE, nativeDraft)],
  ]);
  const inboxes = new Map<string, Wake[]>([[LIAISON, []], [PM, []]]);
  const held: { owner: string; wake: Wake }[] = [];
  const writes: [method: string, target: string, value: string][] = [];
  const noteGets: unknown[] = [];
  function getNote(id: unknown) {
    const found = notes.get(String(id));
    assert.ok(found, `unexpected note: ${id}`);
    return found;
  }
  function handoff(id: unknown) {
    const found = getNote(id);
    assert.deepEqual(found.tags, ["gemini-handoff"]);
    return found;
  }

  const rpc: IntentdClient = {
    async call<T>(method: AllowedRpcMethod, params: Record<string, unknown> = {}): Promise<T> {
      if (method === "workspace.list") {
        return { workspaces: [{ id: WORKSPACE, title: "Design review", status: "Active" }], nextToken: null } as T;
      }
      assert.equal(params.workspaceId, WORKSPACE);
      switch (method) {
        case "note.list":
          return { notes: [...notes.values()].map(({ content, ...slim }) => slim), nextToken: null } as T;
        case "note.get":
          noteGets.push(params.noteId);
          return { note: structuredClone(getNote(params.noteId)) } as T;
        case "note.add": {
          const target = handoff(params.noteId);
          assert.equal(params.position, "end");
          assert.equal(typeof params.content, "string");
          target.content += params.content;
          target.rev++;
          writes.push([method, target.id, "report"]);
          return { ok: true, noteId: target.id } as T;
        }
        case "task.updateNoteStatus": {
          const target = handoff(params.noteId);
          assert.ok(typeof params.status === "string");
          target.metadata.task.status = params.status;
          target.rev++;
          writes.push([method, target.id, params.status]);
          return { ok: true, noteId: target.id, status: params.status } as T;
        }
        case "agent.get": {
          const id = String(params.agentId);
          assert.ok(inboxes.has(id), `unexpected agent: ${id}`);
          return { agent: { id, workspaceId: WORKSPACE, status: "idle" } } as T;
        }
        case "agent.queueMessage": {
          const owner = String(params.agentId);
          assert.ok(inboxes.has(owner));
          const metadata = params.messageMetadata as { source: string; handoffNoteId: string };
          const target = handoff(metadata.handoffNoteId);
          assert.equal(metadata.source, "intent-bridge");
          assert.match(String(params.content), new RegExp(`noteId: ${target.id}\\b`));
          const wake = { id: `wake-${target.id}`, noteId: target.id };
          held.push({ owner, wake });
          writes.push([method, owner, target.id]);
          return { success: true, queuedMessage: { id: wake.id, position: 0 } } as T;
        }
        default:
          assert.fail(`unexpected RPC: ${method}`);
      }
    },
  };
  return {
    rpc, getNote, writes, inboxes, noteGets,
    open(id: HandoffId, content: string) {
      assert.ok(!notes.has(id), "never reopen a settled handoff");
      notes.set(id, note(id, content, ["gemini-handoff"]));
    },
    deliver(noteId: HandoffId) {
      const index = held.findIndex(({ wake }) => wake.noteId === noteId);
      assert.notEqual(index, -1, "bridge must have queued a wake");
      const { owner, wake } = held.splice(index, 1)[0]!;
      inboxes.get(owner)!.push(wake);
    },
  };
}

async function reviewFixture(t: TestContext) {
  const intent = fakeIntent();
  const cfg = loadConfig({});
  const server = createBridgeServer(new HandoffBridgeService(intent.rpc, cfg), () => {});
  const client = new Client({ name: "Gemini seat", version: "0.1.0" });
  const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair();
  t.after(async () => {
    await client.close();
    await server.close();
  });
  await Promise.all([server.connect(serverTransport), client.connect(clientTransport)]);

  const trace: Trace[] = [];
  const author = "native architect";
  const approvals = new Set<HandoffId>();
  const received = new Map<HandoffId, string>();
  let collectedNativeDraft: string | undefined;
  let critique: string | undefined;

  const call = (name: string, args: Record<string, unknown>) => client.callTool({ name, arguments: args });
  async function gemini<T>(name: string, args: Record<string, unknown>): Promise<T> {
    const result = await call(name, args);
    const first = (result.content as { type: string; text?: string }[])[0];
    assert.equal(result.isError, undefined, first?.text);
    assert.ok(first?.type === "text" && typeof first.text === "string");
    return JSON.parse(first.text) as T;
  }
  const envelope = (input: string) => `---\nowner_agent_id: ${LIAISON}\napproved_read_notes: ${FACTS_NOTE}\n---\nNo repo writes\n\n${input}`;

  return {
    intent, trace, call, gemini, author,
    lease: (id: HandoffId) => new LeaseFile(cfg.leaseDir, WORKSPACE, id).read(),
    assign() {
      trace.push(["PM", "assign", `${author} (synthesis) + ${LIAISON} (liaison)`]);
    },
    draftNatively(input: string) {
      trace.push([author, "blind input", input]);
      collectedNativeDraft = nativeDraft;
      trace.push(["PM", "collect native draft", collectedNativeDraft]);
    },
    approve(id: HandoffId) {
      approvals.add(id);
      trace.push(["Principal", "approve mock Send", id]);
    },
    launch(id: HandoffId, input: string) {
      assert.ok(approvals.delete(id), "fresh Send approval required");
      intent.open(id, envelope(input));
      trace.push([LIAISON, "mock Send and release", id]);
    },
    async externalReport(noteId: HandoffId, expectedInput: string, markdown: string) {
      const read = await gemini<ReadHandoffResult>("read_handoff", { noteId });
      assert.equal(read.noteId, noteId);
      assert.equal(read.ownerAgentId, LIAISON);
      // Check the received policy independently of the launcher that built the note.
      const header = /^---\nowner_agent_id: [^\n]+\napproved_read_notes: common-facts\n---\nNo repo writes\n\n/.exec(read.content);
      assert.ok(header, "handoff must forbid repo writes");
      const input = read.content.slice(header[0].length);
      assert.equal(input, expectedInput);
      trace.push(["Gemini", "handoff input", input]);
      const claim = await gemini<Awaited<ReturnType<HandoffBridgeService["claimHandoff"]>>>("claim_handoff", { noteId });
      assert.equal(claim.claimed, true);
      assert.equal(claim.handoff.noteId, noteId);
      assert.equal(claim.handoff.content, read.content);
      assert.equal(claim.handoff.status, "in_progress");
      assert.equal(typeof claim.claimToken, "string");
      trace.push(["Gemini", "claim", noteId]);
      if (noteId === R1) {
        const scoped = { handoffId: noteId, claimToken: claim.claimToken };
        const facts = await gemini<{ content: string }>("read_note", { ...scoped, noteId: FACTS_NOTE });
        assert.equal(facts.content, common);
        const peer = await call("read_note", { ...scoped, noteId: PEER_NOTE });
        assert.equal(peer.isError, true);
        const error = (peer.content as { text: string }[])[0]!.text;
        assert.match(error, /^DENIED:/);
        assert.ok(!error.includes(nativeDraft) && !intent.noteGets.includes(PEER_NOTE));
      }
      const payload = { noteId, claimToken: claim.claimToken, markdown, status: "complete", message: "Review ready." };
      const settled = await gemini<Settlement>("settle_handoff", payload);
      assert.equal(settled.noteId, noteId);
      assert.equal(settled.status, "complete");
      assert.equal(settled.concurrentIntentEditWarning, undefined);
      assert.equal(settled.notification.status, "notified");
      assert.equal(settled.notification.receipt.agentId, LIAISON);
      const wakeId = settled.notification.receipt.queuedMessageId;
      assert.equal(wakeId, `wake-${noteId}`);
      trace.push(["Gemini", "settle", noteId]);
      return { payload, wakeId };
    },
    relay({ payload, wakeId }: { payload: { noteId: HandoffId; claimToken: string }; wakeId: string }) {
      const { noteId, claimToken } = payload;
      const current = intent.getNote(noteId);
      const content = current.content;
      const opening = `\n<!-- intent-bridge-report-start: ${claimToken} -->\n`;
      const footer = `\n<!-- intent-bridge-claim: ${claimToken} sha256:`;
      const afterOpen = content.indexOf(opening);
      const beforeFooter = content.indexOf(footer);
      assert.ok(afterOpen >= 0 && beforeFooter > afterOpen);
      const report = content.slice(afterOpen + opening.length, beforeFooter);
      const digest = createHash("sha256").update(report, "utf8").digest("hex");
      assert.ok(content.endsWith(`${footer}${digest} -->\n`), "full SHA-256 must match persisted report");
      assert.equal(current.metadata.task.status, "complete");
      const inbox = intent.inboxes.get(LIAISON)!;
      const index = inbox.findIndex((wake) => wake.noteId === noteId && wake.id === wakeId);
      if (index === -1) return null;
      inbox.splice(index, 1);
      received.set(noteId, report);
      trace.push([LIAISON, "receive and relay", noteId]);
      return report;
    },
    exchangeDrafts() {
      const external = received.get(R1);
      assert.ok(collectedNativeDraft && external, "both drafts required before critique");
      trace.push([author, "peer draft", external]);
      critique = nativeCritique;
      return `Native draft:\n${collectedNativeDraft}\n\nNative critique:\n${critique}`;
    },
    synthesize(actor: string) {
      assert.equal(actor, author, "only the named native author may write Spec");
      const external = received.get(R2);
      assert.ok(critique && external, "both critiques required before synthesis");
      intent.getNote("spec").content = `${critique}\n${external}`;
      trace.push([actor, "write Spec", intent.getNote("spec").content]);
    },
  };
}

test("dual-seat review keeps drafts blind and publishes only after two delivered critiques", async (t) => {
  const r = await reviewFixture(t);
  r.assign();
  r.draftNatively(common);
  r.approve(R1);
  r.launch(R1, common);
  const first = await r.externalReport(R1, common, ` \r\n${geminiDraft}\r\n `);
  const replay = await r.gemini<Settlement>("settle_handoff", first.payload);
  assert.equal(replay.report.alreadyPosted, true);
  assert.equal(replay.notification.status, "notified");
  assert.equal(replay.notification.receipt.alreadyNotified, true);
  assert.deepEqual(r.intent.writes, [
    ["task.updateNoteStatus", R1, "in_progress"], ["note.add", R1, "report"],
    ["task.updateNoteStatus", R1, "complete"], ["agent.queueMessage", LIAISON, R1],
  ]);
  const frozenNote = structuredClone(r.intent.getNote(R1));
  const frozenLease = await r.lease(R1);
  assert.equal(frozenLease?.phase, "settled_complete");

  assert.equal(r.relay(first), null, "a queued wake is not a received wake");
  const liaisonInbox = r.intent.inboxes.get(LIAISON)!;
  const wrongWakes = [
    { id: first.wakeId, noteId: R2 },
    { id: "stale-wake", noteId: R1 },
  ];
  liaisonInbox.push(...wrongWakes);
  assert.equal(r.relay(first), null, "an unrelated wake cannot authorize relay");
  assert.throws(() => r.exchangeDrafts(), /both drafts required/);
  assert.throws(() => r.synthesize(r.author), /both critiques required/);
  assert.equal(r.intent.getNote("spec").content, "Original Spec");
  r.intent.deliver(R1);
  assert.equal(r.relay(first), geminiDraft);
  assert.deepEqual(liaisonInbox, wrongWakes, "only the matching wake was consumed");
  assert.equal(r.relay(first), null, "an inbox entry can only be consumed once");

  const roundTwoInput = r.exchangeDrafts();
  assert.throws(() => r.launch(R2, roundTwoInput), /fresh Send approval/);
  r.approve(R2);
  r.launch(R2, roundTwoInput);
  const second = await r.externalReport(
    R2, `Native draft:\n${nativeDraft}\n\nNative critique:\n${nativeCritique}`, geminiCritique,
  );
  assert.notEqual(second.payload.claimToken, first.payload.claimToken);
  assert.deepEqual(await r.gemini("claim_handoff", { noteId: R1 }), { claimed: false, reason: "not_claimable" });
  const reopen = await r.call("set_status", { noteId: R1, claimToken: first.payload.claimToken, status: "in_progress" });
  assert.equal(reopen.isError, true);
  assert.deepEqual(r.intent.getNote(R1), frozenNote);
  assert.deepEqual(await r.lease(R1), frozenLease);

  assert.equal(r.relay(second), null);
  assert.throws(() => r.synthesize(r.author), /both critiques required/);
  r.intent.deliver(R2);
  assert.equal(r.relay(second), geminiCritique);
  assert.throws(() => r.synthesize("PM"), /only the named native author/);
  assert.throws(() => r.synthesize("Gemini"), /only the named native author/);
  assert.equal(r.intent.getNote("spec").content, "Original Spec");
  r.synthesize(r.author);
  assert.equal(r.intent.getNote("spec").content, `${nativeCritique}\n${geminiCritique}`);
  assert.deepEqual(r.trace, [
    ["PM", "assign", `${r.author} (synthesis) + ${LIAISON} (liaison)`],
    [r.author, "blind input", common], ["PM", "collect native draft", nativeDraft],
    ["Principal", "approve mock Send", R1], [LIAISON, "mock Send and release", R1],
    ["Gemini", "handoff input", common], ["Gemini", "claim", R1], ["Gemini", "settle", R1],
    [LIAISON, "receive and relay", R1], [r.author, "peer draft", geminiDraft],
    ["Principal", "approve mock Send", R2], [LIAISON, "mock Send and release", R2],
    ["Gemini", "handoff input", roundTwoInput], ["Gemini", "claim", R2], ["Gemini", "settle", R2],
    [LIAISON, "receive and relay", R2], [r.author, "write Spec", `${nativeCritique}\n${geminiCritique}`],
  ]);
  assert.deepEqual(r.intent.writes.slice(4), [
    ["task.updateNoteStatus", R2, "in_progress"], ["note.add", R2, "report"],
    ["task.updateNoteStatus", R2, "complete"], ["agent.queueMessage", LIAISON, R2],
  ]);
  assert.deepEqual([...r.intent.inboxes.values()], [wrongWakes, []]);
});
