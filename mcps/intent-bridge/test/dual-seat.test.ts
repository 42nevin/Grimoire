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
const LEAD = "agent-11111111-1111-4111-8111-111111111111";
const PM = "agent-22222222-2222-4222-8222-222222222222";
const BENCH = "agent-33333333-3333-4333-8333-333333333333";
const OTHER = "agent-44444444-4444-4444-8444-444444444444";
const R1 = "blind-draft";
const R2 = "cross-critique";
const FACTS_NOTE = "common-facts";
const LEAD_DRAFT = "government-draft";
const common = "Problem: review a background export design.\nFact: downloads may be retried.";
const governmentDraft = "Persist export progress independently of the download.";
const oppositionDraft = "Keep downloads available after an interrupted connection.";
const governmentCritique = "Keep completed files available for a bounded retention window.";
const oppositionCritique = "Resume an interrupted download from its last confirmed byte.";

type HandoffId = typeof R1 | typeof R2;
type Settlement = Awaited<ReturnType<HandoffBridgeService["settleHandoff"]>>;
type Wake = { id: string; noteId: string; content: string };
type Trace = [actor: string, action: string, input: string];
type Tier = "Solo" | "Debate" | "Arena";
type RoutingFacts = {
  localApproval: "approved" | "missing" | "unproven";
  irreversibleGlobalChange: boolean;
  crossModuleContract: boolean;
  persistentSchema: boolean;
  permissionsOrSecurity: boolean;
  specialistBoundary: boolean;
  repeatedArchitecturalDefect: boolean;
  openTradeoff: boolean;
};
const localRoutine: RoutingFacts = {
  localApproval: "approved",
  irreversibleGlobalChange: false,
  crossModuleContract: false,
  persistentSchema: false,
  permissionsOrSecurity: false,
  specialistBoundary: false,
  repeatedArchitecturalDefect: false,
  openTradeoff: false,
};

// Executable protocol fixtures, not server enforcement or a live dispatch.
function tier(facts: RoutingFacts): Tier {
  if (facts.localApproval === "missing" || facts.irreversibleGlobalChange) return "Arena";
  if (facts.localApproval !== "approved" || facts.crossModuleContract || facts.persistentSchema ||
      facts.permissionsOrSecurity || facts.specialistBoundary || facts.repeatedArchitecturalDefect ||
      facts.openTradeoff) return "Debate";
  return "Solo";
}

type Candidate = { id: string; family: string };
type Route = { binding: string; adapter: "native" | "external" };
const roster = [
  { id: BENCH, family: "family-b" },
  { id: OTHER, family: "family-c" },
  { id: "fourth-architect", family: "family-d" },
];
const lead = { id: LEAD, family: "family-a" };

function select(review: Tier, chair: Candidate, orderedBench: readonly Candidate[], count: 2 | 3 = 2) {
  assert.ok(!orderedBench.some(({ id }) => id === chair.id), "Lead cannot occupy a bench seat");
  assert.equal(new Set(orderedBench.map(({ id }) => id)).size, orderedBench.length, "roster IDs must be unique");
  const families = new Set(review === "Debate" ? [chair.family] : []);
  const seats = [];
  const need = review === "Arena" ? count : review === "Debate" ? 1 : 0;
  for (const candidate of orderedBench) {
    if (seats.length === need) break;
    if (families.has(candidate.family)) continue;
    families.add(candidate.family);
    seats.push({ ...candidate, role: review === "Arena" ? "Candidate" : "Opposition" });
  }
  assert.equal(seats.length, need, "missing independent seat; hold, not downgrade");
  const role = review === "Arena" ? "Examiner" : review === "Debate" ? "Government" : "Author";
  return { lead: { ...chair, role }, seats };
}

function bind(panel: ReturnType<typeof select>, routes: ReadonlyMap<string, Route>) {
  return panel.seats.map(({ id, role }) => {
    const route = routes.get(id);
    assert.ok(route, "selected seat has no verified route; hold");
    return { id, role, ...route };
  });
}

const digest = (content: string) => createHash("sha256").update(content, "utf8").digest("hex");
const seal = (draft: { id: string; rev: number }, author: string, content: string) =>
  ({ noteId: draft.id, revision: draft.rev, author, sha256: digest(content) });

const routingCases: [string, Partial<RoutingFacts>, Tier][] = [
  ["approved local routine", {}, "Solo"],
  ["no local Spec even with parent research", { localApproval: "missing" }, "Arena"],
  ["irreversible global change", { irreversibleGlobalChange: true }, "Arena"],
  ["unproven local approval", { localApproval: "unproven" }, "Debate"],
  ["cross-module contract", { crossModuleContract: true }, "Debate"],
  ["persistent schema", { persistentSchema: true }, "Debate"],
  ["permission or security", { permissionsOrSecurity: true }, "Debate"],
  ["specialist boundary", { specialistBoundary: true }, "Debate"],
  ["two failed attempts on an architectural defect", { repeatedArchitecturalDefect: true }, "Debate"],
  ["open tradeoff", { openTradeoff: true }, "Debate"],
];

for (const [scenario, facts, expected] of routingCases) {
  test(`Spec tier: ${scenario}`, () => assert.equal(tier({ ...localRoutine, ...facts }), expected));
}

test("swapping delivery adapters preserves Government, Opposition and ordered Arena seats", () => {
  const original = new Map<string, Route>([
    [BENCH, { adapter: "external", binding: "approved-b" }],
    [OTHER, { adapter: "native", binding: "approved-c" }],
  ]);
  const swapped = new Map<string, Route>([
    [BENCH, { adapter: "native", binding: "approved-b" }],
    [OTHER, { adapter: "external", binding: "approved-c" }],
  ]);
  const debate = select("Debate", lead, roster);
  const arena = select("Arena", lead, roster);
  assert.deepEqual(debate, { lead: { ...lead, role: "Government" }, seats: [{ ...roster[0]!, role: "Opposition" }] });
  assert.deepEqual(arena, { lead: { ...lead, role: "Examiner" }, seats: roster.slice(0, 2).map((seat) => ({ ...seat, role: "Candidate" })) });
  assert.deepEqual(bind(debate, original), [{ id: BENCH, role: "Opposition", binding: "approved-b", adapter: "external" }]);
  assert.deepEqual(bind(debate, swapped), [{ id: BENCH, role: "Opposition", binding: "approved-b", adapter: "native" }]);
  assert.deepEqual(bind(arena, original).map(({ id, adapter }) => [id, adapter]), [[BENCH, "external"], [OTHER, "native"]]);
  assert.deepEqual(bind(arena, swapped).map(({ id, adapter }) => [id, adapter]), [[BENCH, "native"], [OTHER, "external"]]);
  assert.deepEqual(select("Arena", lead, roster, 3).seats.map(({ id }) => id), roster.map(({ id }) => id));
});

test("same-family endpoints count once, and insufficient seats or missing routes hold", () => {
  const familyTwin = { id: "another-endpoint", family: lead.family };
  assert.throws(() => select("Debate", lead, [familyTwin]), /missing independent seat/);
  assert.deepEqual(select("Debate", lead, [familyTwin, ...roster]).seats.map(({ id }) => id), [BENCH]);
  assert.throws(() => select("Arena", lead, [roster[0]!, { ...roster[0]!, id: OTHER }]), /missing independent seat/);
  assert.throws(() => bind(select("Debate", lead, roster), new Map()), /selected seat has no verified route/);
});

test("Arena cannot include the Examiner in the candidate lineup", () => {
  assert.throws(() => select("Arena", lead, [lead, ...roster]), /Lead cannot occupy a bench seat/);
});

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
    [LEAD_DRAFT, note(LEAD_DRAFT, "")],
  ]);
  const inboxes = new Map<string, Wake[]>([[LEAD, []], [PM, []]]);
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
          const wake = { id: `wake-${target.id}`, noteId: target.id, content: String(params.content) };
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

function verifyReport(content: string, claimToken: string) {
  const opening = `\n<!-- intent-bridge-report-start: ${claimToken} -->\n`;
  const footer = `\n<!-- intent-bridge-claim: ${claimToken} sha256:`;
  const afterOpen = content.indexOf(opening);
  const beforeFooter = content.indexOf(footer);
  assert.ok(afterOpen >= 0 && beforeFooter > afterOpen, "winning claim marker required");
  const report = content.slice(afterOpen + opening.length, beforeFooter);
  assert.ok(content.endsWith(`${footer}${digest(report)} -->\n`), "full SHA-256 must match persisted report");
  return report;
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
  const panel = select("Debate", lead, roster);
  const [opposition] = bind(panel, new Map([[BENCH, { adapter: "external", binding: "approved-b" }]]));
  assert.ok(opposition && opposition.adapter === "external");
  const approvals = new Set<HandoffId>();
  const sent = new Set<HandoffId>();
  const received = new Map<HandoffId, string>();
  let governmentSeal: ReturnType<typeof seal> | undefined;
  let oppositionSeal: ReturnType<typeof seal> | undefined;
  let critique: string | undefined;

  const call = (name: string, args: Record<string, unknown>) => client.callTool({ name, arguments: args });
  async function gemini<T>(name: string, args: Record<string, unknown>): Promise<T> {
    const result = await call(name, args);
    const first = (result.content as { type: string; text?: string }[])[0];
    assert.equal(result.isError, undefined, first?.text);
    assert.ok(first?.type === "text" && typeof first.text === "string");
    return JSON.parse(first.text) as T;
  }
  function assertGovernmentSeal() {
    assert.ok(governmentSeal, "freeze Government Draft A before dispatch or read");
    const draft = intent.getNote(LEAD_DRAFT);
    assert.deepEqual(seal(draft, panel.lead.id, draft.content), governmentSeal, "Government seal changed");
  }
  const envelope = (input: string) => `---\nowner_agent_id: ${LEAD}\napproved_read_notes: ${FACTS_NOTE}\n---\nNo repo writes\n\n${input}`;

  return {
    intent, trace, call, gemini, sent,
    lease: (id: HandoffId) => new LeaseFile(cfg.leaseDir, WORKSPACE, id).read(),
    draftGovernment(input: string) {
      assert.equal(input, common);
      trace.push([LEAD, "blind input", input]);
      const draft = intent.getNote(LEAD_DRAFT);
      draft.content = governmentDraft;
      draft.rev++;
    },
    freezeGovernment() {
      const draft = intent.getNote(LEAD_DRAFT);
      assert.ok(draft.content && !governmentSeal, "exactly one nonempty Government draft");
      governmentSeal = seal(draft, panel.lead.id, draft.content);
      trace.push([LEAD, "freeze Draft A", draft.id]);
      return governmentSeal;
    },
    stage(id: HandoffId, input: string) {
      intent.open(id, envelope(input));
    },
    approve(id: HandoffId) {
      const handoff = intent.getNote(id);
      assert.deepEqual(handoff.tags, ["gemini-handoff"]);
      assert.ok(!sent.has(id) && handoff.metadata.task.status === "not_started",
        "approval must name a fresh tagged handoff");
      approvals.add(id);
      trace.push([PM, "record Principal Send approval", id]);
    },
    launch(id: HandoffId) {
      assertGovernmentSeal();
      if (id === R2) assert.ok(critique, "reveal sealed drafts before Round 2");
      assert.ok(!sent.has(id) && approvals.delete(id), "fresh Send approval required");
      sent.add(id);
      trace.push([LEAD, "mock Send and release", id]);
    },
    deliver(id: HandoffId) {
      assertGovernmentSeal();
      intent.deliver(id);
    },
    async externalReport(noteId: HandoffId, expectedInput: string, markdown: string, message = "Review ready.") {
      assert.ok(sent.has(noteId), "worker receives only dispatched handoff");
      const read = await gemini<ReadHandoffResult>("read_handoff", { noteId });
      assert.equal(read.noteId, noteId);
      assert.equal(read.ownerAgentId, LEAD);
      // Check the received policy independently of the launcher that built the note.
      const header = /^---\nowner_agent_id: [^\n]+\napproved_read_notes: common-facts\n---\nNo repo writes\n\n/.exec(read.content);
      assert.ok(header, "handoff must forbid repo writes");
      const input = read.content.slice(header[0].length);
      assert.equal(input, expectedInput);
      trace.push([opposition.id, "handoff input", input]);
      const claim = await gemini<Awaited<ReturnType<HandoffBridgeService["claimHandoff"]>>>("claim_handoff", { noteId });
      assert.equal(claim.claimed, true);
      assert.equal(claim.handoff.noteId, noteId);
      assert.ok("content" in claim.handoff);
      assert.equal(claim.handoff.content, read.content);
      assert.equal(claim.handoff.status, "in_progress");
      assert.equal(typeof claim.claimToken, "string");
      trace.push([opposition.id, "claim", noteId]);
      if (noteId === R1) {
        const scoped = { handoffId: noteId, claimToken: claim.claimToken };
        const facts = await gemini<{ content: string }>("read_note", { ...scoped, noteId: FACTS_NOTE });
        assert.equal(facts.content, common);
        const batch = await gemini<{ notes: { noteId: string; content: string }[] }>("read_notes", scoped);
        assert.deepEqual(batch.notes.map(({ noteId, content }) => ({ noteId, content })),
          [{ noteId: FACTS_NOTE, content: common }]);
        const mixed = await call("read_notes", { ...scoped, noteIds: [FACTS_NOTE, LEAD_DRAFT] });
        assert.equal(mixed.isError, true);
        assert.doesNotMatch(JSON.stringify(mixed.content), /"notes"/);
        assert.ok(!JSON.stringify(mixed.content).includes(governmentDraft));
        const peer = await call("read_note", { ...scoped, noteId: LEAD_DRAFT });
        assert.equal(peer.isError, true);
        const error = (peer.content as { text: string }[])[0]!.text;
        assert.match(error, /^DENIED:/);
        assert.ok(!error.includes(governmentDraft) && !intent.noteGets.includes(LEAD_DRAFT));
      }
      const payload = { noteId, claimToken: claim.claimToken, markdown, status: "complete", message };
      const settled = await gemini<Settlement>("settle_handoff", payload);
      assert.equal(settled.noteId, noteId);
      assert.equal(settled.status, "complete");
      assert.equal(settled.concurrentIntentEditWarning, undefined);
      assert.equal(settled.notification.status, "notified");
      assert.equal(settled.notification.receipt.agentId, LEAD);
      const wakeId = settled.notification.receipt.queuedMessageId;
      assert.equal(wakeId, `wake-${noteId}`);
      trace.push([opposition.id, "settle", noteId]);
      return { payload, wakeId };
    },
    accept(noteId: HandoffId, claimToken: string, wakeId: string) {
      assertGovernmentSeal();
      const inbox = intent.inboxes.get(LEAD)!;
      const index = inbox.findIndex((wake) => wake.noteId === noteId && wake.id === wakeId);
      if (index === -1) return false;
      const current = intent.getNote(noteId);
      assert.equal(current.metadata.task.status, "complete");
      const report = verifyReport(current.content, claimToken);
      if (noteId === R1) oppositionSeal = seal(current, opposition.id, report);
      inbox.splice(index, 1);
      received.set(noteId, report);
      trace.push([LEAD, "accept verified report", noteId]);
      return true;
    },
    exchangeDrafts(firstToken: string) {
      assertGovernmentSeal();
      const external = received.get(R1);
      assert.ok(external && oppositionSeal, "both sealed drafts required before critique");
      const current = intent.getNote(R1);
      assert.deepEqual(seal(current, opposition.id, verifyReport(current.content, firstToken)), oppositionSeal,
        "Opposition seal changed");
      trace.push([LEAD, "reveal Draft B", external]);
      critique = governmentCritique;
      return `Government draft:\n${governmentDraft}\n\nGovernment critique:\n${critique}`;
    },
    synthesize(actor: string) {
      assert.equal(actor, panel.lead.id, "only the named Lead may publish Spec");
      const external = received.get(R2);
      assert.ok(critique && external, "both critiques required before synthesis");
      intent.getNote("spec").content = `${critique}\n${external}`;
      trace.push([actor, "write Spec", intent.getNote("spec").content]);
    },
  };

}

test("Government must seal Draft A before external dispatch or peer observation", async (t) => {
  const r = await reviewFixture(t);
  r.draftGovernment(common);
  r.stage(R1, common);
  r.approve(R1);
  assert.throws(() => r.launch(R1), /freeze Government Draft A/);
  assert.throws(() => r.accept(R1, "unaccepted-token", "wake-blind-draft"), /freeze Government Draft A/);
  assert.throws(() => r.exchangeDrafts("unaccepted-token"), /freeze Government Draft A/);
  assert.equal(r.sent.has(R1), false);
  assert.deepEqual(r.intent.noteGets, []);
  assert.deepEqual(r.intent.writes, []);
  assert.deepEqual(r.freezeGovernment(), {
    noteId: LEAD_DRAFT, revision: 2, author: LEAD, sha256: digest(governmentDraft),
  });
  r.launch(R1);
  assert.equal(r.sent.has(R1), true);
});

test("a real bridge settlement wake stays buffered until Government receives and consumes it", async (t) => {
  const r = await reviewFixture(t);
  r.draftGovernment(common);
  r.freezeGovernment();
  r.stage(R1, common);
  r.approve(R1);
  r.launch(R1);
  const { payload, wakeId } = await r.externalReport(R1, common, oppositionDraft, oppositionDraft);

  const inbox = r.intent.inboxes.get(LEAD)!;
  assert.equal(inbox.length, 0, "queued wake must not expose peer text");
  assert.equal(r.accept(R1, payload.claimToken, wakeId), false, "queued is not received");
  r.deliver(R1);
  assert.deepEqual(inbox.map(({ id, noteId }) => ({ id, noteId })), [{ id: wakeId, noteId: R1 }]);
  assert.ok(inbox[0]!.content.endsWith(oppositionDraft), "released entry is the bridge's peer-bearing wake");
  assert.equal(r.accept(R1, payload.claimToken, wakeId), true);
  assert.deepEqual(inbox, [], "the owner consumed the matching entry");
});

test("an edited Government draft cannot cross the blind barrier", async (t) => {
  const r = await reviewFixture(t);
  r.draftGovernment(common);
  r.freezeGovernment();
  const draft = r.intent.getNote(LEAD_DRAFT);
  draft.content += " Edited after freeze.";
  r.stage(R1, common);
  r.approve(R1);
  assert.throws(() => r.launch(R1), /Government seal changed/);
  assert.equal(r.sent.has(R1), false);
});

test("a queued wake and a truncated report marker cannot accept an Opposition draft", async (t) => {
  const r = await reviewFixture(t);
  r.draftGovernment(common);
  r.freezeGovernment();
  r.stage(R1, common);
  r.approve(R1);
  r.launch(R1);
  const first = await r.externalReport(R1, common, oppositionDraft);
  const { claimToken } = first.payload;
  assert.equal(r.accept(R1, claimToken, first.wakeId), false);
  assert.throws(() => r.exchangeDrafts(claimToken), /both sealed drafts required/);

  r.deliver(R1);
  const handoff = r.intent.getNote(R1);
  handoff.content = handoff.content.replace(/(sha256:[a-f0-9]{63})[a-f0-9] -->/, "$1 -->");
  assert.throws(() => r.accept(R1, claimToken, first.wakeId), /full SHA-256/);
  assert.throws(() => r.exchangeDrafts(claimToken), /both sealed drafts required/);
});

test("changing a sealed Opposition draft's revision blocks reveal", async (t) => {
  const r = await reviewFixture(t);
  r.draftGovernment(common);
  r.freezeGovernment();
  r.stage(R1, common);
  r.approve(R1);
  r.launch(R1);
  const first = await r.externalReport(R1, common, oppositionDraft);
  r.deliver(R1);
  assert.equal(r.accept(R1, first.payload.claimToken, first.wakeId), true);
  r.intent.getNote(R1).rev++;
  assert.throws(() => r.exchangeDrafts(first.payload.claimToken), /Opposition seal changed/);
});

test("only the named Lead publishes after two verified rounds; Round 1 stays terminal", async (t) => {
  const r = await reviewFixture(t);
  r.draftGovernment(common);
  r.freezeGovernment();
  r.stage(R1, common);
  r.approve(R1);
  r.launch(R1);
  assert.throws(() => r.launch(R1), /fresh Send approval/);
  const first = await r.externalReport(R1, common, ` \r\n${oppositionDraft}\r\n `);
  const firstToken = first.payload.claimToken;
  const replay = await r.gemini<Settlement>("settle_handoff", first.payload);
  assert.equal(replay.report.alreadyPosted, true);
  assert.equal(replay.notification.status, "notified");
  assert.equal(replay.notification.receipt.alreadyNotified, true);
  const frozenNote = structuredClone(r.intent.getNote(R1));
  const frozenLease = await r.lease(R1);
  assert.equal(frozenLease?.phase, "settled_complete");

  const leadInbox = r.intent.inboxes.get(LEAD)!;
  const wrongWakes = [
    { id: first.wakeId, noteId: R2, content: "Wrong round" },
    { id: "stale-wake", noteId: R1, content: "Stale notice" },
  ];
  leadInbox.push(...wrongWakes);
  assert.equal(r.accept(R1, firstToken, first.wakeId), false, "unrelated wake cannot authorize reveal");
  assert.throws(() => r.synthesize(LEAD), /both critiques required/);
  r.deliver(R1);
  assert.equal(r.accept(R1, firstToken, first.wakeId), true);
  assert.deepEqual(leadInbox, wrongWakes, "only the matching wake was consumed");
  assert.equal(r.accept(R1, firstToken, first.wakeId), false, "a wake can only be consumed once");

  const roundTwoInput = r.exchangeDrafts(firstToken);
  assert.throws(() => r.approve(R1), /fresh tagged handoff/);
  r.stage(R2, roundTwoInput);
  assert.throws(() => r.launch(R2), /fresh Send approval/);
  r.approve(R2);
  r.launch(R2);
  const second = await r.externalReport(
    R2, `Government draft:\n${governmentDraft}\n\nGovernment critique:\n${governmentCritique}`, oppositionCritique,
  );
  assert.notEqual(second.payload.claimToken, firstToken);
  assert.deepEqual(await r.gemini("claim_handoff", { noteId: R1 }), { claimed: false, reason: "not_claimable" });
  const reopen = await r.call("set_status", { noteId: R1, claimToken: firstToken, status: "in_progress" });
  assert.equal(reopen.isError, true);
  assert.deepEqual(r.intent.getNote(R1), frozenNote);
  assert.deepEqual(await r.lease(R1), frozenLease);

  assert.equal(r.accept(R2, second.payload.claimToken, second.wakeId), false);
  assert.throws(() => r.synthesize(LEAD), /both critiques required/);
  r.deliver(R2);
  assert.equal(r.accept(R2, second.payload.claimToken, second.wakeId), true);
  assert.throws(() => r.synthesize(PM), /only the named Lead/);
  assert.throws(() => r.synthesize(BENCH), /only the named Lead/);
  assert.throws(() => r.synthesize("unassigned-launcher"), /only the named Lead/);
  assert.equal(r.intent.getNote("spec").content, "Original Spec");
  r.synthesize(LEAD);
  const synthesis = `${governmentCritique}\n${oppositionCritique}`;
  assert.equal(r.intent.getNote("spec").content, synthesis, "Opposition's dissent survives synthesis");
  assert.deepEqual(r.trace, [
    [LEAD, "blind input", common], [LEAD, "freeze Draft A", LEAD_DRAFT],
    [PM, "record Principal Send approval", R1], [LEAD, "mock Send and release", R1],
    [BENCH, "handoff input", common], [BENCH, "claim", R1], [BENCH, "settle", R1],
    [LEAD, "accept verified report", R1], [LEAD, "reveal Draft B", oppositionDraft],
    [PM, "record Principal Send approval", R2], [LEAD, "mock Send and release", R2],
    [BENCH, "handoff input", roundTwoInput], [BENCH, "claim", R2], [BENCH, "settle", R2],
    [LEAD, "accept verified report", R2], [LEAD, "write Spec", synthesis],
  ]);
  assert.deepEqual(r.intent.writes, [
    ["task.updateNoteStatus", R1, "in_progress"], ["note.add", R1, "report"],
    ["task.updateNoteStatus", R1, "complete"], ["agent.queueMessage", LEAD, R1],
    ["task.updateNoteStatus", R2, "in_progress"], ["note.add", R2, "report"],
    ["task.updateNoteStatus", R2, "complete"], ["agent.queueMessage", LEAD, R2],
  ]);
  assert.deepEqual([...r.intent.inboxes.values()], [wrongWakes, []]);
});
