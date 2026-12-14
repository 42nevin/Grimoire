import { createHash, randomUUID } from "node:crypto";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { LeaseFile } from "../src/leases.js";
import { claimMarker, formatReportAppend, planReads } from "../src/handoff.js";
import test from "node:test";
import assert from "node:assert/strict";
import { loadConfig } from "./config.js";
import {
  IntentdArgumentSizeError,
  IntentdCliClient,
  IntentdRpcError,
  type AllowedRpcMethod,
  type IntentdClient,
} from "../src/rpc.js";
import { HandoffBridgeService } from "../src/service.js";

interface RpcCallRecord {
  method: AllowedRpcMethod;
  params?: Record<string, unknown>;
}

const AGENT_1 = "agent-11111111-1111-4111-8111-111111111111";
const AGENT_2 = "agent-22222222-2222-4222-8222-222222222222";
const AGENT_RETIRED = "agent-33333333-3333-4333-8333-333333333333";

function createMockEnv() {
  const calls: RpcCallRecord[] = [];
  const queuedMessages: Record<string, unknown>[] = [];
  const workspaces = [
    {
      id: "ws-active",
      title: "Active Worktree Workspace",
      status: "Active",
      archived: false,
      worktreePath: "/repos/ws-active",
      repositoryPath: "/repos/origin",
    },
    {
      id: "ws-plain",
      title: "Plain Folder Workspace",
      status: "Active",
      archived: false,
      worktreePath: null,
      repositoryPath: "/plain/folder",
    },
    {
      id: "ws-archived",
      title: "Archived Workspace",
      status: "Archived",
      archived: true,
      worktreePath: "/repos/ws-archived",
    },
  ];

  const notesByWorkspace: Record<string, Array<Record<string, unknown>>> = {
    "ws-active": [
      {
        id: "spec",
        workspaceId: "ws-active",
        title: "Spec",
        tags: ["spec", "gemini-handoff"],
        isArchived: false,
        content: "# Spec",
        updatedAt: "2026-12-08T01:00:00Z",
      },
      {
        id: "note-open-1",
        workspaceId: "ws-active",
        title: "Implement Auth Adapter",
        tags: ["gemini-handoff"],
        isArchived: false,
        metadata: {
          task: {
            status: "not_started",
            assignedAgentIds: [AGENT_2],
            acceptanceCriteria: ["Metadata criterion"],
          },
        },
        content: [
          "---",
          `owner_agent_id: ${AGENT_1}`,
          "workspace_folder: /repos/ws-active/sub",
          "status: not_started",
          "---",
          "",
          "# Implement Auth Adapter",
          "",
          "## Acceptance Criteria",
          "- [ ] Add unit tests",
          "- [ ] Metadata criterion",
        ].join("\n"),
        updatedAt: "2026-12-08T02:00:00Z",
      },
      {
        id: "note-plain-not-task",
        workspaceId: "ws-active",
        title: "Plain Handoff Note",
        tags: ["gemini-handoff"],
        isArchived: false,
        metadata: {},
        content: [
          "---",
          `owner_agent_id: ${AGENT_1}`,
          "---",
          "Do the thing.",
        ].join("\n"),
        updatedAt: "2026-12-08T02:30:00Z",
      },
      {
        id: "note-done",
        workspaceId: "ws-active",
        title: "Completed Handoff",
        tags: ["gemini-handoff"],
        isArchived: false,
        metadata: { task: { status: "complete" } },
        content: "Already finished.",
        updatedAt: "2026-12-08T01:30:00Z",
      },
      {
        id: "note-untagged",
        workspaceId: "ws-active",
        title: "Private Scratch",
        tags: ["internal"],
        isArchived: false,
        content: "Not tagged for Gemini.",
        updatedAt: "2026-12-08T01:45:00Z",
      },
      {
        id: "note-archived",
        workspaceId: "ws-active",
        title: "Archived Handoff",
        tags: ["gemini-handoff"],
        isArchived: true,
        content: "Archived.",
        updatedAt: "2026-12-08T01:15:00Z",
      },
    ],
    "ws-plain": [
      {
        id: "note-plain-ws",
        workspaceId: "ws-plain",
        title: "Plain Folder Handoff",
        tags: ["gemini-handoff"],
        isArchived: false,
        metadata: {
          task: { status: "in_progress", assignedAgentIds: [AGENT_2] },
        },
        content: "Work in plain folder.",
        updatedAt: "2026-12-08T03:00:00Z",
      },
      {
        id: "note-no-owner",
        workspaceId: "ws-plain",
        title: "Unowned Handoff",
        tags: ["gemini-handoff"],
        isArchived: false,
        metadata: {},
        content: "No owner specified.",
        updatedAt: "2026-12-08T03:05:00Z",
      },
      {
        id: "note-retired-owner",
        workspaceId: "ws-plain",
        title: "Retired Owner Handoff",
        tags: ["gemini-handoff"],
        isArchived: false,
        metadata: {},
        content: `---\nowner_agent_id: ${AGENT_RETIRED}\n---\nBody`,
        updatedAt: "2026-12-08T03:10:00Z",
      },
      {
        id: "note-cross-ws-owner",
        workspaceId: "ws-plain",
        title: "Cross Workspace Owner Handoff",
        tags: ["gemini-handoff"],
        isArchived: false,
        metadata: {},
        content: `---\nowner_agent_id: ${AGENT_1}\n---\nBody`,
        updatedAt: "2026-12-08T03:15:00Z",
      },
    ],
    "ws-archived": [
      {
        id: "note-in-archived-ws",
        workspaceId: "ws-archived",
        title: "Should Be Excluded",
        tags: ["gemini-handoff"],
        isArchived: false,
        content: "Hidden",
        updatedAt: "2026-12-08T00:00:00Z",
      },
    ],
  };

  const agents: Record<string, Record<string, unknown>> = {
    [AGENT_1]: {
      id: AGENT_1,
      workspaceId: "ws-active",
      name: "Spec Owner",
      status: "idle",
      retiredAt: null,
    },
    [AGENT_2]: {
      id: AGENT_2,
      workspaceId: "ws-plain",
      name: "Plain Owner",
      status: "active",
      retiredAt: null,
    },
    [AGENT_RETIRED]: {
      id: AGENT_RETIRED,
      workspaceId: "ws-plain",
      name: "Retired Owner",
      status: "idle",
      retiredAt: "2026-12-08T00:00:00Z",
    },
  };

  const client: IntentdClient = {
    async call<T>(
      method: AllowedRpcMethod,
      params: Record<string, unknown> = {},
    ): Promise<T> {
      calls.push({ method, params });

      switch (method) {
        case "workspace.list": {
          // Simulate 2 pages: page 1 returns ws-active, page 2 returns ws-plain + ws-archived
          const token = params.nextToken as string | undefined;
          if (!token) {
            return {
              workspaces: [workspaces[0]],
              nextToken: "ws-page-2",
            } as T;
          }
          return {
            workspaces: [workspaces[1], workspaces[2]],
            nextToken: null,
          } as T;
        }
        case "note.list": {
          const wsId = String(params.workspaceId);
          const list = notesByWorkspace[wsId] ?? [];
          // Simulate 2 pages for ws-active
          if (wsId === "ws-active" && !params.nextToken) {
            return {
              notes: list.slice(0, 3).map((n) => ({
                ...n,
                content: undefined,
                contentPreview: String(n.content ?? "").slice(0, 50),
                contentLength: String(n.content ?? "").length,
              })),
              nextToken: "notes-page-2",
            } as T;
          }
          const slice = wsId === "ws-active" ? list.slice(3) : list;
          return {
            notes: slice.map((n) => ({
              ...n,
              content: undefined,
              contentPreview: String(n.content ?? "").slice(0, 50),
              contentLength: String(n.content ?? "").length,
            })),
            nextToken: null,
          } as T;
        }
        case "note.get": {
          const wsId = String(params.workspaceId);
          const noteId = String(params.noteId);
          const found = (notesByWorkspace[wsId] ?? []).find(
            (n) => n.id === noteId,
          );
          if (!found) {
            throw new IntentdRpcError(-32602, "Note not found", {
              code: "not-found",
            });
          }
          return { note: structuredClone(found) } as T;
        }
        case "note.add": {
          const wsId = String(params.workspaceId);
          const noteId = String(params.noteId);
          const found = (notesByWorkspace[wsId] ?? []).find(
            (n) => n.id === noteId,
          );
          if (!found) {
            throw new IntentdRpcError(-32602, "Note not found");
          }
          found.content = `${String(found.content ?? "")}${String(params.content ?? "")}`;
          found.rev = Number(found.rev) + 1;
          return { ok: true, noteId } as T;
        }
        case "task.updateNoteStatus": {
          const wsId = String(params.workspaceId);
          const noteId = String(params.noteId);
          const status = String(params.status);
          const found = (notesByWorkspace[wsId] ?? []).find(
            (n) => n.id === noteId,
          );
          if (!found) {
            throw new IntentdRpcError(-32602, "Note not found");
          }
          const meta = (found.metadata ?? {}) as Record<string, unknown>;
          if (!meta.task) {
            throw new IntentdRpcError(
              -32603,
              "Note is not a task. Use markAsTask() first.",
            );
          }
          (meta.task as Record<string, unknown>).status = status;
          found.rev = Number(found.rev) + 1;
          return { ok: true, noteId, status } as T;
        }
        case "task.markAsTask": {
          const wsId = String(params.workspaceId);
          const noteId = String(params.noteId);
          const status = String(params.status);
          const found = (notesByWorkspace[wsId] ?? []).find(
            (n) => n.id === noteId,
          );
          if (!found) {
            throw new IntentdRpcError(-32602, "Note not found");
          }
          found.metadata = { ...(found.metadata as object), task: { status } };
          found.rev = Number(found.rev) + 1;
          return { ok: true, noteId, status } as T;
        }
        case "agent.get": {
          const agentId = String(params.agentId);
          const found = agents[agentId];
          if (!found) {
            throw new IntentdRpcError(-32602, "Agent not found", {
              code: "not-found",
            });
          }
          return { agent: { ...found } } as T;
        }
        case "agent.queueMessage": {
          const agentId = String(params.agentId);
          if (!agents[agentId]) {
            throw new IntentdRpcError(-32602, `unknown agent id: ${agentId}`);
          }
          queuedMessages.push(structuredClone(params));
          return {
            success: true,
            queuedMessage: {
              id: "q-msg-1",
              position: 0,
              content: params.content,
            },
            turnId: "turn-1",
          } as T;
        }
      }
    },
  };

  for (const notes of Object.values(notesByWorkspace))
    for (const note of notes) note.rev = 1;
  return { client, calls, notesByWorkspace, agents, queuedMessages };
}

const currentPolicy = () => {};
const scopedHeader = (read = "spec,note-untagged", append = "findings,SPEC") =>
  `---\nowner_agent_id: ${AGENT_1}\napproved_read_notes: ${read}\napproved_append_notes: ${append}\n---\nHandoff body.`;
async function approvedNoteFixture() {
  const env = createMockEnv();
  const scoped = env.notesByWorkspace["ws-active"]!;
  const handoff = scoped.find((note) => note.id === "note-open-1")!;
  handoff.content = scopedHeader();
  const target: Record<string, unknown> = {
    id: "findings", workspaceId: "ws-active", isArchived: false, tags: [], content: "Original.\n", rev: 1,
  };
  scoped.push(target);
  const offScope = { ...target, workspaceId: "ws-plain", content: "Other workspace." };
  env.notesByWorkspace["ws-plain"]!.push(offScope);
  const config = loadConfig({});
  let now = Date.now();
  const service = new HandoffBridgeService(env.client, config, () => new Date(now));
  const handoffId = String(handoff.id);
  const claim = await service.claimHandoff({ noteId: handoffId });
  assert.ok(claim.claimed);
  const access = { handoffId, claimToken: claim.claimToken };
  env.calls.length = 0;
  return { ...env, access, service, config, handoff, target, offScope,
    now: () => new Date(now),
    expire: () => { now += config.leaseTtlMs; },
    status: (status: string) => { (handoff.metadata as { task: { status: string } }).task.status = status; },
  };
}

test("read_notes validates all grants before reads and returns rows in caller order", async () => {
  const f = await approvedNoteFixture();
  const base = f.access;
  await assert.rejects(f.service.readNotes({ ...base, noteIds: ["spec", "findings"] }, currentPolicy), /^Error: DENIED/);
  assert.equal(f.calls.some((c) => c.method === "note.get" && (c.params as { noteId?: string }).noteId === "spec"), false);
  const batch = await f.service.readNotes({ ...base, noteIds: ["note-untagged", "spec"] }, currentPolicy);
  assert.deepEqual(batch.notes.map((note) => note.noteId), ["note-untagged", "spec"]);
  assert.deepEqual(await f.service.readNotes({ ...base, noteIds: [] }, currentPolicy), { notes: [] });
});

test("planned read_notes batches fit a narrow connector sequentially under one claim", async () => {
  const f = await approvedNoteFixture();
  const cap = 1_000;
  const service = new HandoffBridgeService(f.client, { ...f.config, maxBatchOutputChars: cap });
  const notes = ["spec", "note-untagged"].map(noteId => {
    const note = f.notesByWorkspace["ws-active"]!.find(n => n.id === noteId)!;
    note.content = noteId + "\n".repeat(300);
    return { noteId, content: note.content };
  });
  const plan = planReads({ notes }, cap);
  assert.equal(plan.length, 2);
  for (const batch of plan) {
    const result = await service.readNotes({ ...f.access, noteIds: batch.noteIds }, currentPolicy);
    assert.equal(JSON.stringify(result).length, batch.outputChars);
    assert.equal(result.notes[0]?.truncated, false);
  }
});

test("read_notes rejects malformed selections before any backend access", async () => {
  const f = await approvedNoteFixture();
  for (const input of [
    { noteIds: ["spec", "spec"] },
    { noteIds: Array.from({ length: 65 }, (_, i) => `note-${i}`) },
    { noteIds: ["spec\n"] },
    { maxCharsPerNote: 6000 },
    { totalMaxChars: 400_001 }, { totalMaxChars: 1.5 },
  ]) await assert.rejects(f.service.readNotes({ ...f.access, ...input }, currentPolicy), /^Error: BAD_INPUT/);
  assert.deepEqual(f.calls, []);
});

test("read_notes withholds the whole batch on missing, archived or revoked authority", async () => {
  const f = await approvedNoteFixture();
  const ordinary = f.notesByWorkspace["ws-active"]!.find((n) => n.id === "note-untagged")!;
  ordinary.isArchived = true;
  await assert.rejects(f.service.readNotes(f.access, currentPolicy), /^Error: DENIED/);
  ordinary.isArchived = false;
  f.handoff.content = scopedHeader("spec,missing");
  await assert.rejects(f.service.readNotes(f.access, currentPolicy), /^Error: DENIED/);
  f.handoff.content = scopedHeader();
  for (const revoke of ["grant", "status", "policy", "workspace", "expiry"] as const) {
    let current = true;
    const client: IntentdClient = {
      async call<T>(method: AllowedRpcMethod, params?: Record<string, unknown>): Promise<T> {
        const result = await f.client.call<T>(method, params);
        if (method === "workspace.list" && revoke === "workspace" && !current) {
          const page = result as { workspaces: { id: string }[] };
          page.workspaces = page.workspaces.filter((ws) => ws.id !== "ws-active");
        }
        if (method === "note.get" && params?.noteId === ordinary.id) {
          if (revoke === "grant") f.handoff.content = scopedHeader("spec");
          if (revoke === "status") f.status("blocked");
          if (revoke === "policy" || revoke === "workspace") current = false;
          if (revoke === "expiry") f.expire();
        }
        return result;
      },
    };
    const service = new HandoffBridgeService(client, f.config, f.now);
    await assert.rejects(service.readNotes(f.access, () => {
      if (!current && revoke === "policy") throw Error("CONFIG_RESTART_REQUIRED: private");
    }), /^Error: DENIED/);
    f.handoff.content = scopedHeader();
    f.status("in_progress");
  }
});

test("read_notes clips each row at a code point and accounts for escapes and upstream truncation", async () => {
  const f = await approvedNoteFixture();
  const notes = f.notesByWorkspace["ws-active"]!;
  const spec = notes.find((n) => n.id === "spec")!;
  const ordinary = notes.find((n) => n.id === "note-untagged")!;
  const marker = randomUUID();
  spec.content = "🙃Z\n" + claimMarker(marker) + formatReportAppend("Safe report.", 100, new Date(), marker);
  const redacted = await f.service.readNotes({ ...f.access, noteIds: ["spec"] }, currentPolicy);
  assert.ok(redacted.notes[0]!.content.includes("Safe report."));
  assert.ok(!redacted.notes[0]!.content.includes(marker));
  assert.doesNotMatch(redacted.notes[0]!.content, /intent-bridge-(claim|report-start)|[0-9a-f]{64}/);
  ordinary.content = "x";
  ordinary.contentTruncated = true;
  spec.content = "🙃🙃";
  const batch = await f.service.readNotes({ ...f.access, totalMaxChars: 3 }, currentPolicy);
  assert.deepEqual(batch, { notes: [
    { noteId: "spec", content: "🙃", truncated: true },
    { noteId: "note-untagged", content: "x", truncated: true },
  ] });
  spec.content = "short";
  ordinary.content = '"\n🙃'.repeat(100);
  const limit = 135;
  const limited = new HandoffBridgeService(f.client, { ...f.config, maxBatchOutputChars: limit });
  const bounded = await limited.readNotes(f.access, currentPolicy);
  assert.equal(bounded.notes.length, 2);
  assert.ok(bounded.notes[1]!.content.length > 0 && bounded.notes[1]!.truncated);
  assert.ok(JSON.stringify(bounded).length <= limit);
  assert.doesNotMatch(bounded.notes[1]!.content, /[\uD800-\uDFFF]/u);
});

test("approved reads request enough UTF-8 bytes for a batch of three-byte characters", async () => {
  const f = await approvedNoteFixture();
  const spec = f.notesByWorkspace["ws-active"]!.find(n => n.id === "spec")!;
  const content = "文".repeat(400_000);
  spec.content = content + "!";
  const row = await f.service.readNote({ ...f.access, noteId: "spec" }, currentPolicy);
  assert.ok(row.content.length > 239_800 && row.content.length < 240_000);
  assert.equal(row.truncated, true);
  const batch = await f.service.readNotes({ ...f.access, noteIds: ["spec"] }, currentPolicy);
  assert.ok(batch.notes[0]!.content.length > 239_800 && batch.notes[0]!.content.length < row.content.length);
  assert.equal(batch.notes[0]!.truncated, true);
  const fetches = f.calls.filter(c => c.method === "note.get" && c.params?.noteId === "spec");
  assert.deepEqual(fetches.map(c => c.params?.maxContentBytes), [Buffer.byteLength(content), Buffer.byteLength(content)]);
});

test("a narrower raw budget is shared in caller order, not reset per row", async () => {
  const f = await approvedNoteFixture();
  const notes = f.notesByWorkspace["ws-active"]!;
  notes.find(n => n.id === "spec")!.content = "a".repeat(199_998);
  notes.find(n => n.id === "note-untagged")!.content = "😀!";
  const batch = await f.service.readNotes({ ...f.access, totalMaxChars: 200_000 }, currentPolicy);
  assert.equal(batch.notes[0]?.truncated, false);
  assert.deepEqual(batch.notes[1], { noteId: "note-untagged", content: "😀", truncated: true });
});

test("outer escaping forces sequential whole-note batches on one claim", async () => {
  const f = await approvedNoteFixture();
  const notes = ["spec", "note-untagged"].map(noteId => {
    const note = f.notesByWorkspace["ws-active"]!.find(n => n.id === noteId)!;
    note.content = '"'.repeat(40_000) + "\n😀";
    return { noteId, content: note.content };
  });
  const unplanned = await f.service.readNotes(f.access, currentPolicy);
  assert.deepEqual(unplanned.notes.map(n => n.truncated), [false, true]);
  const batches = planReads({ notes }, f.config.maxBatchOutputChars);
  assert.deepEqual(batches.map(b => b.noteIds), [["spec"], ["note-untagged"]]);
  for (const [i, batch] of batches.entries()) {
    const read = await f.service.readNotes({ ...f.access, noteIds: batch.noteIds }, currentPolicy);
    assert.deepEqual(read.notes, [{ ...notes[i], truncated: false }]);
  }
});

function unclaimedBatchFixture(read = "spec") {
  const env = createMockEnv();
  const note = env.notesByWorkspace["ws-active"]!.find((n) => n.id === "note-open-1")!;
  note.content = scopedHeader(read);
  const config = loadConfig({});
  const service = new HandoffBridgeService(env.client, config);
  return { ...env, note, config, service, noteId: String(note.id) };
}

test("claim_handoff keeps legacy output and supports compact and bundled receipts independently", async () => {
  for (const includeBody of [undefined, false] as const) {
    for (const includeApprovedReadNotes of [undefined, true] as const) {
      const f = unclaimedBatchFixture();
      const input = { noteId: f.noteId, ...(includeBody !== undefined && { includeBody }),
        ...(includeApprovedReadNotes !== undefined && { includeApprovedReadNotes }) };
      const claim = await f.service.claimHandoff(input, currentPolicy);
      assert.ok(claim.claimed);
      assert.equal(typeof claim.claimToken, "string");
      assert.ok(Date.parse(claim.leaseExpiresAt));
      if (includeBody === false) {
        assert.deepEqual(claim.handoff, { noteId: f.noteId, workspaceId: "ws-active",
          ownerAgentId: AGENT_1, targetFolder: "/repos/ws-active", status: "in_progress" });
      } else {
        assert.ok("content" in claim.handoff);
        assert.equal(claim.handoff.content, scopedHeader("spec"));
        assert.ok(claim.handoff.title.length);
      }
      if (includeApprovedReadNotes) {
        assert.deepEqual(claim.notes, [{ noteId: "spec", content: "# Spec", truncated: false }]);
      } else {
        assert.equal("notes" in claim, false);
        assert.equal(f.calls.some((c) => c.method === "note.get" && c.params?.noteId === "spec"), false);
      }
      assert.equal("bundleError" in claim, false);
      const loser = await f.service.claimHandoff({ noteId: f.noteId, includeApprovedReadNotes: true,
        includeBody: false }, currentPolicy);
      assert.deepEqual(Object.keys(loser).sort(), ["claimed", "reason"]);
      assert.equal(loser.claimed, false);
    }
  }
});

test("claim_handoff keeps a winning receipt after bundled read failure without returning partial text", async () => {
  const f = unclaimedBatchFixture("spec,missing");
  const claim = await f.service.claimHandoff({ noteId: f.noteId, includeApprovedReadNotes: true,
    includeBody: false }, currentPolicy);
  assert.ok(claim.claimed);
  assert.equal("notes" in claim, false);
  assert.equal(claim.bundleError, "The approved note bundle could not be read.");
  assert.deepEqual(await f.service.readNotes({ handoffId: f.noteId, claimToken: claim.claimToken,
    noteIds: ["spec"] }, currentPolicy), { notes: [{ noteId: "spec", content: "# Spec", truncated: false }] });
});

test("compact receipts still reject incomplete bodies and reserve bundle space before mutation", async () => {
  const f = unclaimedBatchFixture();
  const input = { noteId: f.noteId, includeBody: false, includeApprovedReadNotes: true } as const;
  f.note.contentTruncated = true;
  await assert.rejects(f.service.claimHandoff(input, currentPolicy), /truncated/);
  f.note.contentTruncated = false;
  const constrained = new HandoffBridgeService(f.client, { ...f.config, maxOutputChars: 300 });
  await assert.rejects(constrained.claimHandoff(input, currentPolicy), /receipt must fit/);
  assert.equal(f.calls.some((c) => c.method === "task.updateNoteStatus"), false);
  assert.equal((f.note.metadata as { task: { status: string } }).task.status, "not_started");
  const claim = await constrained.claimHandoff({ noteId: f.noteId, includeBody: false });
  assert.ok(claim.claimed, "the same budget is enough without the bundle reserve");
});

test("approved reads and append are pinned to the handoff workspace, not another note with the same id", async () => {
  const f = await approvedNoteFixture();
  assert.deepEqual(await f.service.readNote({ ...f.access, noteId: "spec" }, currentPolicy),
    { noteId: "spec", content: "# Spec", truncated: false });
  await assert.rejects(f.service.readNote({ ...f.access, noteId: "findings" }, currentPolicy), /^Error: DENIED/);
  await assert.rejects(f.service.appendNote({ ...f.access, noteId: "note-untagged", markdown: "ungranted" }, currentPolicy),
    /^Error: DENIED/);
  assert.deepEqual(await f.service.appendNote({ ...f.access, noteId: "findings", markdown: "New findings." }, currentPolicy),
    { noteId: "findings", appended: true });
  const append = f.calls.findIndex((call) => call.method === "note.add");
  assert.deepEqual(f.calls[append - 1], { method: "note.get",
    params: { workspaceId: "ws-active", noteId: "findings", maxContentBytes: f.config.maxNoteBytes } });
  assert.deepEqual(f.calls.filter((call) => call.method === "note.add"), [{ method: "note.add",
    params: { workspaceId: "ws-active", noteId: "findings", content: "New findings.", position: "end" } }]);
  assert.equal(f.target.content, "Original.\nNew findings.");
  assert.equal(f.offScope.content, "Other workspace.");
});

test("body grants, revoked grants and case changes deny before target lookup", async () => {
  const f = await approvedNoteFixture();
  for (const content of [scopedHeader("", "") + "\napproved_read_notes: spec\napproved_append_notes: findings",
    scopedHeader("SPEC", "Findings"), scopedHeader("spec", "findings").replace("approved_read_notes: spec", "approved_read_notes: spec\napproved_read_notes: spec"),
  ]) {
    f.handoff.content = content;
    await assert.rejects(f.service.readNote({ ...f.access, noteId: "spec" }, currentPolicy), /^Error: DENIED/);
    await assert.rejects(f.service.appendNote({ ...f.access, noteId: "findings", markdown: "no" }, currentPolicy), /^Error: DENIED/);
  }
  assert.equal(f.calls.some((c) => c.method === "note.add" ||
    (c.method === "note.get" && c.params?.noteId !== f.handoff.id)), false);
});

test("note tools deny wrong workspace or token, lost entitlement and a changed live policy", async () => {
  const f = await approvedNoteFixture();
  const read = { ...f.access, noteId: "spec" };
  const append = { ...f.access, noteId: "findings", markdown: "never append" };
  await assert.rejects(f.service.readNote({ ...read, claimToken: randomUUID() }, currentPolicy), /^Error: DENIED/);
  await assert.rejects(f.service.readNote({ ...read, handoffId: "note-plain-ws" }, currentPolicy), /^Error: DENIED/);
  const deniedWorkspace = new HandoffBridgeService(f.client, { ...f.config, workspaceAllowlist: new Set(["ws-plain"]) });
  await assert.rejects(deniedWorkspace.appendNote(append, currentPolicy), /^Error: DENIED/);
  let checks = 0;
  await assert.rejects(f.service.appendNote(append, () => {
    if (++checks === 2) throw Error("CONFIG_RESTART_REQUIRED: synthetic-private-value");
  }), /^Error: DENIED: CONFIG_RESTART_REQUIRED: The active claim does not authorize this note operation\.$/);
  assert.equal(checks, 2);
  f.handoff.isArchived = true;
  await assert.rejects(f.service.readNote(read, currentPolicy), /^Error: DENIED/);
  f.handoff.isArchived = false;
  f.status("blocked");
  await assert.rejects(f.service.appendNote(append, currentPolicy), /^Error: DENIED/);
  assert.equal(f.calls.some((c) => c.method === "note.add" ||
    (c.method === "note.get" && ["spec", "findings"].includes(String(c.params?.noteId)))), false);
});

test("paused, rotated, expired, and settled leases never authorize extra note access", async () => {
  const f = await approvedNoteFixture();
  const handoff = { noteId: f.access.handoffId, claimToken: f.access.claimToken };
  const read = { ...f.access, noteId: "spec" };
  await f.service.pauseHandoff({ ...handoff, pauseReason: "Waiting" });
  await assert.rejects(f.service.readNote(read, currentPolicy), /^Error: DENIED/);
  const resumed = await f.service.resumeHandoff({ noteId: handoff.noteId,
    previousClaimToken: handoff.claimToken, resumeReason: "Ready" });
  await assert.rejects(f.service.readNote(read, currentPolicy), /^Error: DENIED/);
  const fresh = { ...read, claimToken: resumed.claimToken };
  assert.equal((await f.service.readNote(fresh, currentPolicy)).content, "# Spec");
  await f.service.settleHandoff({ noteId: handoff.noteId, claimToken: resumed.claimToken,
    markdown: "Settled.", status: "complete" });
  await assert.rejects(f.service.readNote(fresh, currentPolicy), /^Error: DENIED/);
  await assert.rejects(f.service.appendNote({ ...fresh, noteId: "findings", markdown: "no" }, currentPolicy), /^Error: DENIED/);
  const expiring = await approvedNoteFixture();
  expiring.expire();
  await assert.rejects(expiring.service.readNote({ ...expiring.access, noteId: "spec" }, currentPolicy), /^Error: DENIED/);
  assert.equal(f.calls.filter((c) => c.method === "note.add" && c.params?.noteId === "findings").length, 0);
});

test("policy and expiry are checked again after target metadata is read, before append", async () => {
  for (const revoke of ["policy", "expiry"]) {
    const f = await approvedNoteFixture();
    let eligible = true;
    const client: IntentdClient = {
      async call<T>(method: AllowedRpcMethod, params?: Record<string, unknown>): Promise<T> {
        const result = await f.client.call<T>(method, params);
        if (method === "note.get" && params?.noteId === "findings") {
          if (revoke === "policy") eligible = false;
          else f.expire();
        }
        return result;
      },
    };
    const service = new HandoffBridgeService(client, f.config, f.now);
    const assertPolicy = () => {
      if (!eligible) throw Error("CONFIG_RESTART_REQUIRED: changed policy");
    };
    const input = { ...f.access, noteId: "findings", markdown: "Do not append." };
    const denied = revoke === "policy" ? /^Error: DENIED: CONFIG_RESTART_REQUIRED/ : /^Error: DENIED/;
    await assert.rejects(service.appendNote(input, assertPolicy), denied);
    assert.ok(f.calls.some((c) => c.method === "note.get" && c.params?.noteId === "findings"));
    assert.equal(f.calls.some((c) => c.method === "note.add"), false);
  }
});

test("missing, archived, unknown-metadata and protected append targets do not reach note.add", async () => {
  const f = await approvedNoteFixture();
  const input = { ...f.access, noteId: "findings", markdown: "Do not append." };
  f.handoff.content = scopedHeader("spec", "findings,SPEC,missing");
  for (const noteId of ["SPEC", "missing"]) {
    await assert.rejects(f.service.appendNote({ ...input, noteId }, currentPolicy), /^Error: DENIED/);
  }
  for (const changes of [{ isArchived: true }, { isArchived: undefined }, { tags: undefined },
    { tags: ["gemini-handoff"] }, { tags: [null] }, { workspaceId: "ws-plain" }]) {
    const before = { ...f.target };
    Object.assign(f.target, changes);
    await assert.rejects(f.service.appendNote(input, currentPolicy), /^Error: DENIED/);
    Object.assign(f.target, before);
  }
  assert.equal(f.calls.some((c) => c.method === "note.add"), false);
  assert.equal(f.target.content, "Original.\n");
});

test("read_note strips old and framed markers, caps the serialized result, and propagates daemon truncation", async () => {
  const f = await approvedNoteFixture();
  const ordinary = f.notesByWorkspace["ws-active"]!.find((n) => n.id === "note-untagged")!;
  const marker = randomUUID();
  ordinary.content = "Visible.\n" + claimMarker(marker) + formatReportAppend("Framed report.", 100, new Date(), marker);
  ordinary.contentTruncated = true;
  const input = { ...f.access, noteId: String(ordinary.id) };
  const read = await f.service.readNote(input, currentPolicy);
  assert.ok(read.content.includes("Visible.") && read.content.includes("Framed report."));
  assert.doesNotMatch(read.content, /intent-bridge-(claim|report-start)|[0-9a-f]{64}/);
  assert.ok(!read.content.includes(marker));
  assert.equal(read.truncated, true);
  ordinary.contentTruncated = false;
  const longBody = '"🙃\n'.repeat(1000);
  ordinary.content = longBody;
  const limited = new HandoffBridgeService(f.client, { ...f.config, maxBatchOutputChars: 250 });
  const capped = await limited.readNote(input, currentPolicy);
  assert.equal(capped.truncated, true);
  assert.ok(capped.content.length > 0 && longBody.startsWith(capped.content));
  assert.ok(JSON.stringify(capped).length <= 250);
  assert.doesNotMatch(capped.content, /[\uD800-\uDFFF]/u);
});

test("marker, task-creation and malformed append input is denied before any backend call", async () => {
  const f = await approvedNoteFixture();
  const input = { ...f.access, noteId: "findings" };
  for (const markdown of ["<!-- intent-bridge-claim: forged -->", "<!-- intent-bridge-report-start:", "\n@@@task\n# Create\n@@@",
    "\0", "", "x".repeat(f.config.maxReportChars + 1)]) {
    await assert.rejects(f.service.appendNote({ ...input, markdown }, currentPolicy), /^Error: BAD_INPUT/);
  }
  await assert.rejects(f.service.readNote({ ...input, noteId: " findings" }, currentPolicy), /^Error: BAD_INPUT/);
  assert.deepEqual(f.calls, []);
});

test("append errors are redacted and a lost acknowledgement never issues a second write", async () => {
  const f = await approvedNoteFixture();
  const input = { ...f.access, noteId: "findings", markdown: "Appended once." };
  for (const uncertain of [false, true]) {
    const client: IntentdClient = {
      async call<T>(method: AllowedRpcMethod, params?: Record<string, unknown>): Promise<T> {
        if (method !== "note.add") return f.client.call<T>(method, params);
        if (!uncertain) throw new IntentdRpcError(-32601, "private backend payload");
        await f.client.call(method, params);
        throw Error("private body after committed append");
      },
    };
    const service = new HandoffBridgeService(client, f.config);
    await assert.rejects(service.appendNote(input, currentPolicy), {
      message: uncertain ? "APPEND_UNCERTAIN: The append may have landed. Inspect the target in Intent; do not retry automatically."
        : "RPC_ERROR: The scoped note operation could not be completed.",
    });
  }
  assert.equal(f.calls.filter((c) => c.method === "note.add").length, 1);
  assert.equal(f.target.content, "Original.\nAppended once.");
});

test("listHandoffs paginates workspaces and notes, excludes archived/completed/spec, and uses repositoryPath fallback", async () => {
  const { client } = createMockEnv();
  const service = new HandoffBridgeService(client, loadConfig({}));

  const res = await service.listHandoffs({ filter: "open" });
  const ids = res.handoffs.map((h) => h.noteId);
  assert.deepEqual(ids, [
    "note-open-1",
    "note-plain-not-task",
    "note-plain-ws",
    "note-no-owner",
    "note-retired-owner",
    "note-cross-ws-owner",
  ]);
  assert.equal(res.truncated, false);

  const plainRow = res.handoffs.find((h) => h.noteId === "note-plain-ws");
  assert.equal(plainRow?.workspaceFolder, "/plain/folder");
  assert.equal(plainRow?.status, "in_progress");

  const withCompleted = await service.listHandoffs({ includeCompleted: true });
  assert.ok(withCompleted.handoffs.some((h) => h.noteId === "note-done"));
});

test("listHandoffs enforces the configured workspace scope", async () => {
  const { client } = createMockEnv();
  const service = new HandoffBridgeService(
    client,
    loadConfig({ workspaceScope: { mode: "allowlist", workspaceIds: ["ws-plain"] } }),
  );

  const res = await service.listHandoffs();
  assert.ok(res.handoffs.every((h) => h.workspaceId === "ws-plain"));

  await assert.rejects(
    () => service.listHandoffs({ workspaceId: "ws-active" }),
    /allowlist/i,
  );
  await assert.rejects(
    () => service.readHandoff({ noteId: "note-open-1" }),
    /not found/i,
  );
});

test("readHandoff returns parsed metadata, acceptance criteria, target folder, and live owner agent", async () => {
  const { client } = createMockEnv();
  const service = new HandoffBridgeService(client, loadConfig({}));

  const detail = await service.readHandoff({ noteId: "note-open-1" });
  assert.equal(detail.workspaceId, "ws-active");
  assert.equal(detail.workspaceFolder, "/repos/ws-active");
  assert.equal(detail.targetFolder, "/repos/ws-active/sub");
  assert.equal(detail.ownerAgentId, AGENT_1);
  assert.equal(detail.ownerAgentSource, "frontmatter");
  assert.deepEqual(detail.ownerAgent, {
    id: AGENT_1,
    name: "Spec Owner",
    status: "idle",
    retired: false,
    found: true,
  });
  assert.deepEqual(detail.acceptanceCriteria, [
    "Metadata criterion",
    "Add unit tests",
  ]);

  await assert.rejects(
    () => service.readHandoff({ noteId: "note-untagged" }),
    /not found/i,
  );
  await assert.rejects(
    () => service.readHandoff({ noteId: "note-archived" }),
    /not found/i,
  );
  await assert.rejects(() => service.readHandoff({ noteId: "spec" }), /spec/i);
});

test("postReport appends via note.add at position end without overwriting original content", async () => {
  const { client, calls, notesByWorkspace } = createMockEnv();
  const now = new Date("2026-12-08T12:00:00.000Z");
  const service = new HandoffBridgeService(client, loadConfig({}), () => now);

  const before = String(notesByWorkspace["ws-active"]![1]!.content);
  const res = await service.postReport({
    noteId: "note-open-1",
    markdown: "Implemented auth adapter cleanly.",
  });

  assert.equal(res.ok, true);
  assert.equal(res.noteId, "note-open-1");
  assert.equal(res.timestamp, "2026-12-08T12:00:00.000Z");

  const addCall = calls.find((c) => c.method === "note.add");
  assert.ok(addCall);
  assert.equal(addCall.params?.position, "end");
  const after = String(notesByWorkspace["ws-active"]![1]!.content);
  assert.ok(after.startsWith(before));
  assert.ok(
    after.includes("## Gemini Handoff Report (2026-12-08T12:00:00.000Z)"),
  );
  assert.ok(after.includes("Implemented auth adapter cleanly."));

  await assert.rejects(
    () => service.postReport({ noteId: "note-untagged", markdown: "x" }),
    /not found/i,
  );
});

test("setStatus updates task status and falls back to task.markAsTask for untyped handoff notes", async () => {
  const { client, calls } = createMockEnv();
  const service = new HandoffBridgeService(client, loadConfig({}));

  const r1 = await service.setStatus({
    noteId: "note-open-1",
    status: "in_progress",
  });
  assert.equal(r1.ok, true);
  assert.equal(r1.promotedToTask, false);

  const r2 = await service.setStatus({
    noteId: "note-plain-not-task",
    status: "blocked",
  });
  assert.equal(r2.ok, true);
  assert.equal(r2.promotedToTask, true);
  assert.ok(calls.some((c) => c.method === "task.markAsTask"));

  await assert.rejects(
    // @ts-expect-error invalid status test
    () => service.setStatus({ noteId: "note-open-1", status: "cancelled" }),
    /invalid status/i,
  );
});

test("notifyAgent sends queued message only to note-owned, active-workspace, non-retired agent", async () => {
  const { client, calls } = createMockEnv();
  const service = new HandoffBridgeService(client, loadConfig({}));

  const res = await service.notifyAgent({
    noteId: "note-open-1",
    message: "Implementation complete; ready for review.",
  });
  assert.equal(res.ok, true);
  assert.equal(res.agentId, AGENT_1);
  assert.equal(res.queuedMessageId, "q-msg-1");

  const qCall = calls.find((c) => c.method === "agent.queueMessage");
  assert.ok(qCall);
  assert.equal(qCall.params?.agentId, AGENT_1);
  assert.equal(qCall.params?.workspaceId, "ws-active");
  assert.ok(String(qCall.params?.content).includes("note-open-1"));

  await assert.rejects(
    () => service.notifyAgent({ noteId: "note-no-owner", message: "hello" }),
    /owner/i,
  );
  await assert.rejects(
    () =>
      service.notifyAgent({ noteId: "note-retired-owner", message: "hello" }),
    /retired/i,
  );
  await assert.rejects(
    () =>
      service.notifyAgent({ noteId: "note-cross-ws-owner", message: "hello" }),
    /workspace/i,
  );
});

test("listHandoffs caps output when maxOutputChars is small", async () => {
  const { client } = createMockEnv();
  const cfg = { ...loadConfig({}), maxOutputChars: 350 };
  const service = new HandoffBridgeService(client, cfg);

  const res = await service.listHandoffs();
  assert.equal(res.truncated, true);
  assert.ok(res.handoffs.length < 6);
  assert.ok(JSON.stringify(res.handoffs).length <= 350);
});

test("workers share a claim fence, replay receipts and lose authority after reopen or expiry", async () => {
  const { client, calls, notesByWorkspace } = createMockEnv();
  const note = notesByWorkspace["ws-active"]![1]!;
  notesByWorkspace["ws-active"] = [note];
  let now = Date.now();
  const config = loadConfig({ workspaceScope: { mode: "allowlist", workspaceIds: ["ws-active"] } });
  const worker = () =>
    new HandoffBridgeService(client, config, () => new Date(now));
  const a = worker(),
    b = worker(),
    noteId = String(note.id);
  assert.equal((await a.listHandoffs({ workspaceFolder: "/repo" })).total, 0);
  const results = await Promise.all([
    a.claimNextHandoff({ workspaceFolder: "/repos" }),
    b.claimHandoff({ noteId }),
  ]);
  assert.equal(results.filter((r) => r.claimed).length, 1);
  const winner = results.find((r) => r.claimed);
  assert.ok(winner?.claimed);
  const args = { noteId, claimToken: winner.claimToken };
  assert.equal((await b.listHandoffs()).total, 0);
  assert.equal(
    (await b.listHandoffs({ filter: "in_progress" })).handoffs[0]?.leaseState,
    "active",
  );
  await assert.rejects(b.setStatus({ noteId, status: "complete" }), /token/i);
  await assert.rejects(
    b.notifyAgent({ noteId, claimToken: "wrong", message: "x" }),
    /token/i,
  );
  await b.postReport({ ...args, markdown: "fixed" });
  await assert.rejects(a.postReport({ ...args, markdown: "different" }), /report_identity_mismatch/);
  assert.equal(
    (await a.postReport({ ...args, markdown: " fixed\r\n" })).alreadyPosted,
    true,
  );
  await a.setStatus({ ...args, status: "complete" });
  await a.notifyAgent({ ...args, message: "review" });
  assert.equal(
    (await b.notifyAgent({ ...args, message: "retry" })).alreadyNotified,
    true,
  );
  assert.equal(calls.filter((c) => c.method === "note.add").length, 1);
  assert.equal(
    calls.filter((c) => c.method === "agent.queueMessage").length,
    1,
  );
  (note.metadata as { task: { status: string } }).task.status = "not_started";
  note.rev = Number(note.rev) + 1;
  await assert.rejects(a.postReport({ ...args, markdown: "zombie" }), /token/i);
  const newer = await b.claimHandoff({ noteId });
  assert.ok(newer.claimed && newer.claimToken !== args.claimToken);
  now += config.leaseTtlMs + 1;
  assert.equal(
    (await b.listHandoffs({ filter: "all" })).handoffs[0]?.leaseState,
    "stale",
  );
  await assert.rejects(
    a.postReport({ noteId, claimToken: newer.claimToken, markdown: "late" }),
    /token/i,
  );
  assert.equal((await a.claimHandoff({ noteId })).claimed, false);
  assert.equal(
    (await a.claimNextHandoff({ takeoverStale: true })).claimed,
    true,
  );
});

test("selection orders tied timestamps by note ID and explicit filters override legacy flags", async () => {
  const { client, notesByWorkspace } = createMockEnv();
  const note = notesByWorkspace["ws-active"]![1]!;
  notesByWorkspace["ws-active"] = ["z", "a"].map((id) => ({ ...note, id }));
  notesByWorkspace["ws-active"]!.push({
    ...note,
    id: "finished",
    metadata: { task: { status: "complete" } },
  });
  const bridge = new HandoffBridgeService(
    client,
    loadConfig({ workspaceScope: { mode: "allowlist", workspaceIds: ["ws-active"] } }),
  );
  assert.deepEqual(
    (
      await bridge.listHandoffs({ filter: "claimable", includeCompleted: true })
    ).handoffs.map((n) => n.noteId),
    ["a", "z"],
  );
  const take = await bridge.claimNextHandoff({
    workspaceFolder: "/repos/ws-active/",
  });
  assert.ok(take.claimed && take.handoff.noteId === "a");
});

test("an ambiguous queue acknowledgement cannot send twice after a restart", async () => {
  const { client, notesByWorkspace } = createMockEnv();
  const note = notesByWorkspace["ws-active"]![1]!;
  note.id = "uncertain";
  let deliveries = 0;
  const flaky: IntentdClient = {
    async call<T>(method: AllowedRpcMethod, params?: Record<string, unknown>) {
      if (method === "agent.queueMessage") {
        deliveries++;
        throw Error("lost acknowledgement");
      }
      return client.call<T>(method, params);
    },
  };
  const config = loadConfig({});
  const worker = () => new HandoffBridgeService(flaky, config);
  const claim = await worker().claimHandoff({ noteId: "uncertain" });
  assert.ok(claim.claimed);
  const args = {
    noteId: "uncertain",
    claimToken: claim.claimToken,
    message: "review",
  };
  await assert.rejects(worker().notifyAgent(args), /outcome uncertain/);
  await assert.rejects(worker().notifyAgent(args), /outcome uncertain/);
  assert.equal(deliveries, 1);
});

function claimFixture() {
  const fixture = createMockEnv();
  const workspaceId = "ws-active";
  const note = fixture.notesByWorkspace[workspaceId]![1]!;
  fixture.notesByWorkspace[workspaceId] = [note];
  const noteId = String(note.id);
  const config = loadConfig({ workspaceScope: { mode: "allowlist", workspaceIds: [workspaceId] } });
  const file = new LeaseFile(config.leaseDir, workspaceId, noteId);
  let now = Date.now();
  const service = (client = fixture.client, maxOutputChars = config.maxOutputChars) =>
    new HandoffBridgeService(client, { ...config, maxOutputChars }, () => new Date(now));
  const status = () => (note.metadata as { task: { status: string } }).task.status;
  const editStatus = (status: string) => {
    (note.metadata as { task: { status: string } }).task.status = status;
    note.rev = Number(note.rev) + 1;
  };
  const countMutations = () => fixture.calls.filter(({ method }) =>
    ["task.updateNoteStatus", "task.markAsTask", "note.add", "agent.queueMessage"].includes(method),
  ).length;
  return {
    ...fixture, workspaceId, note, noteId, config, file, service, status, editStatus, countMutations,
    expire: () => { now += config.leaseTtlMs + 1; },
  };
}

test("pause/resume rotates the attempt locally and resets report and notify slots", async () => {
  const f = claimFixture(), svc = f.service();
  const claim = await svc.claimHandoff({ noteId: f.noteId });
  assert.ok(claim.claimed);
  const args = { noteId: f.noteId, claimToken: claim.claimToken };
  await svc.postReport({ ...args, markdown: "Missing prerequisite." });
  await svc.notifyAgent({ ...args, message: "Waiting." });
  const before = f.countMutations(), pausedRev = f.note.rev;
  assert.equal((await svc.pauseHandoff({ ...args, pauseReason: "Connect folder" })).paused, true);
  const paused = await f.file.read();
  assert.ok(paused?.phase === "paused_prerequisite");
  assert.equal(paused.pausedRev, pausedRev);
  await assert.rejects(svc.postReport({ ...args, markdown: "still paused" }), /token/);
  await assert.rejects(svc.postReport({ noteId: f.noteId, markdown: "tokenless" }), /token/);
  assert.equal((await svc.claimNextHandoff({})).claimed, false);

  f.note.rev = Number(pausedRev) + 1;
  const resume = { noteId: args.noteId, previousClaimToken: args.claimToken, resumeReason: "Folder connected" };
  await assert.rejects(svc.resumeHandoff(resume), /revision changed/);
  f.note.rev = pausedRev;
  const next = await svc.resumeHandoff(resume);
  assert.equal(next.attempt, 2);
  assert.notEqual(next.claimToken, args.claimToken);
  await assert.rejects(svc.resumeHandoff(resume), /Cannot resume/);
  await assert.rejects(svc.postReport({ ...args, markdown: "stale token" }), /token/);
  assert.equal(f.status(), "in_progress");
  assert.equal(f.note.rev, pausedRev);
  assert.equal(f.countMutations(), before);
  const current = { noteId: f.noteId, claimToken: next.claimToken };
  assert.equal((await svc.postReport({ ...current, markdown: "Work resumed." })).alreadyPosted, undefined);
  assert.equal((await svc.notifyAgent({ ...current, message: "Resumed." })).alreadyNotified, undefined);
});

test("holds on either side of pause/resume's read never trigger a daemon write", async () => {
  for (const operation of ["pause", "resume"] as const) {
    for (const placement of ["before", "after"] as const) {
      const f = claimFixture();
      const original = f.service();
      const claim = await original.claimHandoff({ noteId: f.noteId });
      assert.ok(claim.claimed);
      const args = { noteId: f.noteId, claimToken: claim.claimToken };
      if (operation === "resume") await original.pauseHandoff({ ...args, pauseReason: "Missing folder" });
      const previous = await f.file.read();
      const before = f.countMutations();
      let injected = false;

      const svc = f.service({
        async call<T>(method: AllowedRpcMethod, params?: Record<string, unknown>) {
          const atRead = method === "note.get" && params?.noteId === f.noteId && !injected;
          if (atRead && placement === "before") f.editStatus("blocked");
          const response = await f.client.call<T>(method, params);
          if (atRead && placement === "after") f.editStatus("blocked");
          if (atRead) injected = true;
          return response;
        },
      });
      const call = operation === "pause"
        ? svc.pauseHandoff({ ...args, pauseReason: "Missing folder" })
        : svc.resumeHandoff({ noteId: f.noteId, previousClaimToken: args.claimToken, resumeReason: "Connected" });
      let token = args.claimToken;
      if (placement === "before") {
        await assert.rejects(call, /hold|no longer in progress/);
        assert.deepEqual(await f.file.read(), previous);
      } else {
        const local = await call;
        if ("claimToken" in local) token = local.claimToken;
      }
      assert.equal(injected, true);
      assert.equal(f.status(), "blocked");
      assert.equal((await original.listHandoffs()).total, 0);
      assert.equal((await original.listHandoffs({ filter: "in_progress" })).total, 0);
      await assert.rejects(original.postReport({ noteId: f.noteId, claimToken: token, markdown: "No effect" }), /hold/);
      await assert.rejects(original.setStatus({ noteId: f.noteId, status: "in_progress" }), /hold/);
      assert.equal(f.countMutations(), before);
    }
  }
});

test("shared claim/status/append guards reject every already-observed terminal state", async () => {
  for (const status of ["blocked", "complete", "cancelled"]) {
    const f = claimFixture(), svc = f.service();
    const claim = await svc.claimHandoff({ noteId: f.noteId });
    assert.ok(claim.claimed);
    f.editStatus(status);
    const before = f.countMutations();
    for (const claimToken of [claim.claimToken, undefined]) {
      const input = { noteId: f.noteId, claimToken };
      await assert.rejects(svc.postReport({ ...input, markdown: "fenced" }), /hold/);
      await assert.rejects(svc.setStatus({ ...input, status: "in_progress" }), /hold/);
      await assert.rejects(svc.notifyAgent({ ...input, message: "fenced" }), /hold/);
    }
    assert.equal((await svc.claimHandoff({ noteId: f.noteId, takeoverStale: true })).claimed, false);
    assert.equal((await svc.claimNextHandoff({ takeoverStale: true })).claimed, false);
    assert.equal(f.status(), status);
    assert.equal(f.countMutations(), before);
  }
});

test("authorized original finish workflow replays settled receipts and does not reopen", async () => {
  for (const claimed of [false, true]) {
    const f = claimFixture(), svc = f.service();
    let claimToken: string | undefined;
    if (claimed) {
      const claim = await svc.claimHandoff({ noteId: f.noteId });
      assert.ok(claim.claimed);
      claimToken = claim.claimToken;
    }
    const args = { noteId: f.noteId, claimToken };
    await svc.postReport({ ...args, markdown: "Done." });
    await svc.setStatus({ ...args, status: "complete" });
    await svc.notifyAgent({ ...args, message: "Review." });
    const count = f.countMutations();
    if (claimToken) {
      assert.equal((await svc.notifyAgent({ ...args, message: "Review." })).alreadyNotified, true);
      assert.equal((await svc.postReport({ ...args, markdown: "Done." })).alreadyPosted, true);
      await svc.setStatus({ ...args, status: "complete" });
      assert.equal(f.countMutations(), count);
    }
    await assert.rejects(svc.setStatus({ ...args, status: "in_progress" }), /hold/);
    assert.equal(f.status(), "complete");
  }
});

test("late hold may be overwritten by the daemon but both ordinary claim routes refuse activation", async () => {
  for (const route of ["exact", "next"]) {
    const f = claimFixture();
    let writes = 0;
    const svc = f.service({
      async call<T>(method: AllowedRpcMethod, params?: Record<string, unknown>) {
        if (method === "task.updateNoteStatus") {
          assert.equal(params?.workspaceId, f.workspaceId);
          assert.equal(params?.noteId, f.noteId);
          assert.equal(params?.status, "in_progress");
          writes++;
          f.editStatus("blocked");
        }
        return f.client.call<T>(method, params);
      },
    });
    await assert.rejects(route === "exact"
      ? svc.claimHandoff({ noteId: f.noteId })
      : svc.claimNextHandoff({ workspaceId: f.workspaceId }),
      /concurrent_intent_edit_detected: expectedRev=2 observedRev=3/);
    assert.equal(writes, 1);
    assert.equal(f.status(), "in_progress", "prove the unconditional daemon write really overwrote the hold");
    const lease = await f.file.read();
    assert.ok(lease?.phase === "uncertain_claim");
    assert.equal(lease.conflictReason, "concurrent_intent_edit_detected");
    await assert.rejects(svc.reconcileHandoff(f.noteId, false), /no positive commit evidence/);
    f.editStatus("blocked");
    assert.equal((await svc.reconcileHandoff(f.noteId, true)).outcome, "daemon_restarted");
    assert.equal(await f.file.read(), null);
    assert.equal(f.status(), "blocked");
  }
});

test("unclassifiable post-RPC revision cannot authorize a worker", async () => {
  for (const value of [undefined, 1.5, Number.MAX_SAFE_INTEGER + 1]) {
    const f = claimFixture();
    const svc = f.service({
      async call<T>(method: AllowedRpcMethod, params?: Record<string, unknown>) {
        const response = await f.client.call<T>(method, params);
        if (method === "task.updateNoteStatus") f.note.rev = value;
        return response;
      },
    });
    await assert.rejects(svc.claimHandoff({ noteId: f.noteId }), /observedRev=unclassifiable/);
    assert.equal((await f.file.read())?.phase, "uncertain_claim");
    f.expire();
    assert.equal((await svc.claimHandoff({ noteId: f.noteId, takeoverStale: true })).claimed, false);
  }
});

test("a delayed daemon op remains fenced across restart, TTL, rev changes and passive reads", async () => {
  const f = claimFixture();
  let pending: (() => Promise<unknown>) | undefined;
  const svc = f.service({
    async call<T>(method: AllowedRpcMethod, params?: Record<string, unknown>) {
      if (method === "task.updateNoteStatus") {
        assert.equal(params?.noteId, f.noteId);
        assert.equal(params?.workspaceId, f.workspaceId);
        pending = () => f.client.call(method, params);
        throw Error("client timed out before the queued operation completed");
      }
      return f.client.call<T>(method, params);
    },
  });
  await assert.rejects(svc.claimHandoff({ noteId: f.noteId }), /claim_outcome_uncertain/);
  const restarted = f.service();
  f.expire();
  assert.equal((await restarted.claimHandoff({ noteId: f.noteId, takeoverStale: true })).claimed, false);
  f.editStatus("in_progress"); // Coincidental expected rev is not proof the queued RPC completed.
  await assert.rejects(restarted.reconcileHandoff(f.noteId, false), /no positive commit evidence/);
  assert.ok(pending);
  await pending();
  assert.equal(f.countMutations(), 1);
  f.editStatus("not_started");
  assert.equal((await restarted.listHandoffs()).total, 0);
  assert.equal((await restarted.claimNextHandoff({ takeoverStale: true })).claimed, false);
  await assert.rejects(restarted.setStatus({ noteId: f.noteId, status: "complete" }), /claim_outcome_uncertain/);
  assert.equal((await restarted.reconcileHandoff(f.noteId, true)).outcome, "daemon_restarted");
  assert.equal((await restarted.claimHandoff({ noteId: f.noteId })).claimed, true);
});

test("acknowledged commit can be reconciled without reissuing the status RPC", async () => {
  const f = claimFixture();
  let acknowledged = false;
  const svc = f.service({
    async call<T>(method: AllowedRpcMethod, params?: Record<string, unknown>) {
      if (method === "note.get" && acknowledged) throw Error("post-read disconnected");
      const response = await f.client.call<T>(method, params);
      if (method === "task.updateNoteStatus") acknowledged = true;
      return response;
    },
  });
  await assert.rejects(svc.claimHandoff({ noteId: f.noteId }), /claim_outcome_uncertain/);
  const before = f.countMutations();
  assert.equal((await f.service().reconcileHandoff(f.noteId, false)).outcome, "observed_commit");
  assert.equal(f.countMutations(), before);
  const active = await f.file.read();
  assert.ok(active?.phase === "active");
  assert.equal(active.claimedRev, f.note.rev);
  assert.equal((await f.service().claimHandoff({ noteId: f.noteId })).claimed, false);
});

test("definite RPC rejection restores the exact prior lease and delivery receipt", async () => {
  const f = claimFixture(), svc = f.service();
  const claim = await svc.claimHandoff({ noteId: f.noteId });
  assert.ok(claim.claimed);
  const args = { noteId: f.noteId, claimToken: claim.claimToken };
  await svc.notifyAgent({ ...args, message: "Prior delivery" });
  const prior = await f.file.read();
  f.editStatus("not_started");
  const failed = f.service({
    async call<T>(method: AllowedRpcMethod, params?: Record<string, unknown>) {
      if (method === "task.updateNoteStatus") {
        assert.equal(params?.noteId, f.noteId);
        assert.equal((await f.file.read())?.phase, "reserving");
        throw new IntentdRpcError(-32602, "Note not found", { code: "not-found" });
      }
      return f.client.call<T>(method, params);
    },
  });
  await assert.rejects(failed.claimHandoff({ noteId: f.noteId }), /Note not found/);
  assert.deepEqual(await f.file.read(), prior);
  assert.equal(f.status(), "not_started");
});

test("claim reads full task, pruning only proven report tails and applying encoded JSON bounds", async () => {
  const f = claimFixture();
  const now = new Date("2026-01-01T12:00:00.000Z");
  const heading = "## Gemini Handoff Report (2026-01-01T12:00:00.000Z)";
  const task = `Real task text.\n\n${heading}\n\n## Acceptance Criteria\n- Keep this criterion.\n`;
  const markerA = randomUUID(), markerB = randomUUID();
  const tail = (token: string) => formatReportAppend((heading + '\n"\\😀\t').repeat(24), 32_000, now, token);
  f.note.content = task + tail(markerA) + tail(markerB);
  const full = await f.service().readHandoff({ noteId: f.noteId });
  assert.equal(full.contentTruncated, false);
  assert.ok(full.content.startsWith(task));
  for (const marker of [markerA, markerB]) assert.ok(!full.content.includes(marker));

  const bounded = f.service(f.client, 1_200);
  const claim = await bounded.claimHandoff({ noteId: f.noteId });
  assert.ok(claim.claimed);
  assert.ok(claim.handoff.contentTruncated);
  assert.equal(claim.handoff.content, task);
  assert.ok(claim.handoff.acceptanceCriteria.includes("Keep this criterion."));
  assert.ok(JSON.stringify(claim).length <= 1_200);

  f.editStatus("not_started");
  f.note.content = task + '"'.repeat(900);
  const before = f.countMutations();
  await assert.rejects(bounded.claimHandoff({ noteId: f.noteId }), /full task must fit/);
  f.note.content = task;
  f.note.contentTruncated = true;
  await assert.rejects(bounded.claimHandoff({ noteId: f.noteId }), /task body may be truncated/);
  assert.equal(f.countMutations(), before);
});

test("upgrades an existing v1 lease and never exposes v1/v2 marker tokens in read_handoff", async () => {
  const f = claimFixture(), svc = f.service();
  f.editStatus("in_progress");
  const token = randomUUID(), hashedToken = randomUUID();
  const leaseKey = createHash("sha256").update(JSON.stringify([f.workspaceId, f.noteId])).digest("hex");
  await mkdir(f.config.leaseDir, { recursive: true, mode: 0o700 });
  await writeFile(join(f.config.leaseDir, leaseKey + ".json"), JSON.stringify({
    noteId: f.noteId, workspaceId: f.workspaceId, status: "ready", claimToken: token,
    claimedAt: new Date().toISOString(), leaseExpiresAt: new Date(Date.now() + 60_000).toISOString(),
    claimedRev: f.note.rev,
  }), { mode: 0o600 });
  f.note.content = `Task\n<!-- intent-bridge-claim: ${token} -->\n<!-- intent-bridge-claim: ${hashedToken} sha256:${"a".repeat(64)} -->\n`;
  const snapshot = await svc.readHandoff({ noteId: f.noteId });
  assert.equal(snapshot.content, "Task\n<!-- claimed report -->\n<!-- claimed report -->\n");
  assert.equal((await svc.postReport({ noteId: f.noteId, claimToken: token, markdown: "Replay." })).alreadyPosted, true);
  assert.equal((await svc.postReport({ noteId: f.noteId, claimToken: token, markdown: "Replay." })).legacyUnverified, true);
  await assert.rejects(svc.settleHandoff({
    noteId: f.noteId, claimToken: token, markdown: "Wrong identity", status: "complete",
  }), /report_identity_unverifiable/);
  await svc.pauseHandoff({ noteId: f.noteId, claimToken: token, pauseReason: "Migrate" });
  const upgraded = await f.file.read();
  assert.equal(upgraded?.schemaVersion, 2);
  assert.equal(upgraded?.phase, "paused_prerequisite");
  const persisted = JSON.parse(await readFile(join(f.config.leaseDir, leaseKey + ".json"), "utf8"));
  assert.equal(persisted.schemaVersion, 2);
  assert.equal(persisted.status, undefined, "the v1 reader cannot safely read this upgraded lease");
  assert.deepEqual(persisted.confirmedReportHashes, []);
});

async function settlementFixture() {
  const f = claimFixture();
  const claim = await f.service().claimHandoff({ noteId: f.noteId });
  assert.ok(claim.claimed);
  const args = {
    noteId: f.noteId, claimToken: claim.claimToken, markdown: "Done.\n\nTests: ✅.",
    status: "complete" as const, message: "Please review.",
  };
  const effects = () => ({
    append: f.calls.filter(({ method }) => method === "note.add").length,
    status: f.calls.filter(({ method, params }) =>
      method === "task.updateNoteStatus" && params?.status === "complete").length,
    queue: f.queuedMessages.length,
  });
  return { ...f, args, effects };
}

test("an oversized CLI argument restores the prior claim without appending or finishing", async () => {
  const f = await settlementFixture();
  const before = await f.file.read();
  const worker = f.service({
    async call<T>(method: AllowedRpcMethod, params?: Record<string, unknown>) {
      if (method === "note.add") throw new IntentdArgumentSizeError(Error("spawn E2BIG"));
      return f.client.call<T>(method, params);
    },
  });
  await assert.rejects(worker.settleHandoff(f.args), /E2BIG.*Nothing was submitted/);
  assert.deepEqual(await f.file.read(), before);
  assert.deepEqual(f.effects(), { append: 0, status: 0, queue: 0 });
});

test("full-size settlement preserves the report marker and replays only the receipt", async () => {
  const f = await settlementFixture();
  const markdown = "文".repeat(127_998) + "😀";
  await assert.rejects(f.service().settleHandoff({ ...f.args, markdown: markdown + "!" }), /exceeds/);
  assert.deepEqual(f.effects(), { append: 0, status: 0, queue: 0 });
  const result = await f.service().settleHandoff({ ...f.args, markdown });
  assert.equal(result.status, "complete");
  assert.ok(String(f.note.content).includes(markdown));
  const readback = f.calls.filter(c => c.method === "note.get" && c.params?.noteId === f.noteId).at(-1);
  assert.ok(Number(readback?.params?.maxContentBytes) >= Buffer.byteLength(String(f.note.content)));
  const replay = await f.service().settleHandoff({ ...f.args, markdown });
  assert.equal(replay.report.alreadyPosted, true);
  assert.deepEqual(f.effects(), { append: 1, status: 1, queue: 1 });
});

test("settlement stages durable full SHA-256 and replays without an append, status write or send", async () => {
  const f = await settlementFixture();
  const result = await f.service().settleHandoff(f.args);
  const append = f.calls.find(({ method }) => method === "note.add")?.params;
  const sha256 = createHash("sha256").update(f.args.markdown).digest("hex");
  assert.equal(append?.noteId, f.noteId);
  assert.equal(append?.workspaceId, f.workspaceId);
  assert.equal(append?.position, "end");
  assert.ok(String(f.note.content).endsWith(`<!-- intent-bridge-claim: ${f.args.claimToken} sha256:${sha256} -->\n`));
  assert.equal(f.status(), "complete");
  assert.equal(result.concurrentIntentEditWarning, undefined);
  assert.equal(result.notification.status, "notified");
  const queue = f.queuedMessages[0];
  assert.equal(queue?.agentId, AGENT_1);
  assert.equal(queue?.workspaceId, f.workspaceId);
  assert.deepEqual(queue?.messageMetadata, { source: "intent-bridge", handoffNoteId: f.noteId });
  assert.deepEqual((await f.file.read())?.phase, "settled_complete");
  const finished = await f.file.read();
  assert.ok(finished?.phase === "settled_complete");
  assert.deepEqual(finished.reportState, { state: "confirmed", sha256 });
  assert.deepEqual(finished.confirmedReportHashes, [sha256]);
  assert.ok(!JSON.stringify(await f.service().readHandoff({ noteId: f.noteId })).includes(f.args.claimToken));
  f.note.content = "Truncated task";
  f.note.contentTruncated = true;
  const retry = await f.service().settleHandoff({ ...f.args, markdown: " \nDone.\r\n\r\nTests: ✅.\n" });
  assert.equal(retry.report.alreadyPosted, true);
  assert.ok(retry.notification.status === "notified" && retry.notification.receipt.alreadyNotified);
  await assert.rejects(f.service().postReport({ ...f.args, markdown: "Different" }), /report_identity_mismatch/);
  await assert.rejects(f.service().settleHandoff({ ...f.args, markdown: "Different" }), /report_identity_mismatch/);
  await assert.rejects(f.service().settleHandoff({ ...f.args, status: "blocked" }), /different status/);
  assert.deepEqual(f.effects(), { append: 1, status: 1, queue: 1 });
});

test("delayed report is uncertain on a marker-free full read, survives restart and commits at most once", async () => {
  const f = await settlementFixture();
  let delayed: (() => Promise<unknown>) | undefined;
  let attempts = 0;
  const lost = f.service({
    async call<T>(method: AllowedRpcMethod, params?: Record<string, unknown>) {
      if (method === "note.add") {
        attempts++;
        assert.equal(params?.noteId, f.noteId);
        assert.equal(params?.workspaceId, f.workspaceId);
        const staged = await f.file.read();
        assert.ok(staged?.phase === "active");
        assert.equal(staged.reportState.state, "appending_uncertain");
        delayed = () => f.client.call(method, params);
        throw Error("timed out while queued");
      }
      return f.client.call<T>(method, params);
    },
  });
  await assert.rejects(lost.settleHandoff(f.args), /report_outcome_uncertain/);
  const restarted = f.service();
  assert.equal(f.note.contentTruncated, undefined);
  assert.ok(!String(f.note.content).includes(f.args.claimToken));
  await assert.rejects(restarted.settleHandoff(f.args), /report_outcome_uncertain/);
  await assert.rejects(restarted.reconcileHandoff(f.noteId, false), /report_outcome_uncertain/);
  await assert.rejects(restarted.setStatus({ ...f.args, allowWithoutReport: true }), /report_outcome_uncertain/);
  assert.deepEqual(f.effects(), { append: 0, status: 0, queue: 0 });
  assert.ok(delayed);
  await delayed();
  const body = f.note.content;
  f.note.content = String(body).replace(/sha256:[0-9a-f]{64}/, "sha256:" + "f".repeat(64));
  await assert.rejects(restarted.postReport(f.args), /report_outcome_uncertain/);
  f.note.content = body;
  f.note.contentTruncated = true;
  await assert.rejects(restarted.postReport(f.args), /report_outcome_uncertain/);
  await assert.rejects(restarted.reconcileHandoff(f.noteId, true), /report_outcome_uncertain/);
  f.note.contentTruncated = false;
  const result = await restarted.settleHandoff(f.args);
  assert.equal(result.report.alreadyPosted, true);
  assert.equal(result.notification.status, "notified");
  assert.equal(attempts, 1);
  assert.deepEqual(f.effects(), { append: 1, status: 1, queue: 1 });
});

test("definite pre-mutation append refusal releases the reservation; absent ambiguous append needs quiescence", async () => {
  for (const definite of [true, false]) {
    const f = await settlementFixture();
    const bad = f.service({
      async call<T>(method: AllowedRpcMethod, params?: Record<string, unknown>) {
        if (method === "note.add") {
          assert.equal(params?.noteId, f.noteId);
          throw definite
            ? new IntentdRpcError(-32603, "Internal error", `Note not found: ${f.noteId}`)
            : Error("reply lost before effect");
        }
        return f.client.call<T>(method, params);
      },
    });
    await assert.rejects(bad.settleHandoff(f.args), definite ? /Internal error/ : /report_outcome_uncertain/);
    const staged = await f.file.read();
    assert.ok(staged?.phase === "active");
    assert.equal(staged.reportState.state, definite ? "none" : "appending_uncertain");
    const restarted = f.service();
    if (!definite) {
      await assert.rejects(restarted.reconcileHandoff(f.noteId, false), /report_outcome_uncertain/);
      assert.equal((await restarted.reconcileHandoff(f.noteId, true)).outcome, "daemon_restarted");
    }
    assert.deepEqual(f.effects(), { append: 0, status: 0, queue: 0 });
    assert.equal((await restarted.settleHandoff(f.args)).notification.status, "notified");
    assert.deepEqual(f.effects(), { append: 1, status: 1, queue: 1 });
  }
});

test("settlement restart counts each persisted effect at the status and queue failure boundaries", async () => {
  for (const step of ["status", "queue"] as const) {
    for (const failure of ["definite", "before", "after"] as const) {
      const f = await settlementFixture();
      const target = step === "status" ? "task.updateNoteStatus" : "agent.queueMessage";
      let attempts = 0;
      const injected = f.service({
        async call<T>(method: AllowedRpcMethod, params?: Record<string, unknown>) {
          if (method !== target) return f.client.call<T>(method, params);
          attempts++;
          assert.equal(params?.workspaceId, f.workspaceId);
          const lease = await f.file.read();
          if (step === "status") {
            assert.equal(params?.noteId, f.noteId);
            assert.ok(lease?.phase === "active");
            assert.equal(lease.finishPending?.status, "complete");
            assert.equal(lease.finishPending?.expectedRev, Number(f.note.rev) + 1);
          } else {
            assert.equal(params?.agentId, AGENT_1);
            assert.ok(lease?.phase === "settled_complete");
            assert.equal(lease.notification.status, "sending");
          }
          assert.equal(lease.reportState.state, "confirmed");
          if (failure === "definite") throw new IntentdRpcError(-32601, "Method not found");
          if (failure === "after") await f.client.call<T>(method, params);
          throw Error("effect acknowledgement lost");
        },
      });
      if (step === "queue") {
        const result = await injected.settleHandoff(f.args);
        assert.equal(result.notification.status, failure === "definite" ? "not_sent" : "uncertain");
      } else {
        await assert.rejects(injected.settleHandoff(f.args),
          failure === "definite" ? /Method not found/ : /status_outcome_uncertain/);
      }
      assert.equal(attempts, 1);
      const persistedStatus = step === "queue" || failure === "after";
      assert.equal(f.status(), persistedStatus ? "complete" : "in_progress");
      assert.deepEqual(f.effects(), { append: 1, status: Number(persistedStatus), queue: Number(step === "queue" && failure === "after") });
      const restart = f.service();
      if (step === "status" && failure !== "definite") {
        await assert.rejects(restart.settleHandoff(f.args), /status_outcome_uncertain/);
        await assert.rejects(restart.reconcileHandoff(f.noteId, false), /status_outcome_uncertain/);
        const before = f.effects();
        assert.equal((await restart.reconcileHandoff(f.noteId, true)).outcome, "daemon_restarted");
        assert.deepEqual(f.effects(), before, "reconciliation cannot replay any RPC");
        if (failure === "after") {
          await assert.rejects(restart.settleHandoff(f.args), /hold or closed/);
          assert.equal(f.status(), "complete");
          assert.deepEqual(f.effects(), { append: 1, status: 1, queue: 0 });
          continue;
        }
      }
      const replay = await restart.settleHandoff(f.args);
      assert.equal(replay.report.alreadyPosted, true);
      const queueUncertain = step === "queue" && failure !== "definite";
      assert.equal(replay.notification.status, queueUncertain ? "uncertain" : "notified");
      assert.deepEqual(f.effects(), { append: 1, status: 1, queue: Number(!queueUncertain || failure === "after") });
    }
  }
});

test("retired owner leaves its report and task status committed with no queue effect", async () => {
  const f = await settlementFixture();
  f.agents[AGENT_1]!.retiredAt = "2026-01-01T00:00:00.000Z";
  for (const worker of [f.service(), f.service()]) {
    const result = await worker.settleHandoff(f.args);
    assert.equal(result.notification.status, "owner_retired");
    assert.equal(result.status, "complete");
  }
  assert.equal(f.status(), "complete");
  assert.match(String(f.note.content), /Tests: ✅/);
  assert.deepEqual(f.effects(), { append: 1, status: 1, queue: 0 });
});

test("both finish routes warn that an unconditional daemon write overwrote a late human hold", async () => {
  for (const route of ["legacy", "compound"]) {
    const f = await settlementFixture();
    if (route === "legacy") await f.service().postReport(f.args);
    let preRpcRev: number | undefined;
    const lateHold = f.service({
      async call<T>(method: AllowedRpcMethod, params?: Record<string, unknown>) {
        if (method === "task.updateNoteStatus" && params?.noteId === f.noteId && params.status === "complete") {
          preRpcRev = Number(f.note.rev);
          f.editStatus("blocked");
          assert.equal(f.status(), "blocked");
        }
        return f.client.call<T>(method, params);
      },
    });
    const finish = (worker: HandoffBridgeService) => route === "legacy"
      ? worker.setStatus(f.args) : worker.settleHandoff(f.args);
    const result = await finish(lateHold);
    assert.ok(preRpcRev !== undefined);
    assert.equal(f.status(), "complete", "the daemon, not the bridge lock, owns the status transition");
    assert.deepEqual(result.concurrentIntentEditWarning, { expectedRev: preRpcRev + 1, observedRev: preRpcRev + 2 });
    assert.deepEqual((await finish(f.service())).concurrentIntentEditWarning, result.concurrentIntentEditWarning);
    assert.deepEqual(f.effects(), { append: 1, status: 1, queue: 0 });
  }
});

test("a hold observed after append is not overwritten; missing or invalid finish readback is never clean", async () => {
  const held = await settlementFixture();
  const hold = held.service({
    async call<T>(method: AllowedRpcMethod, params?: Record<string, unknown>) {
      const reply = await held.client.call<T>(method, params);
      if (method === "note.add") held.editStatus("blocked");
      return reply;
    },
  });
  await assert.rejects(hold.settleHandoff(held.args), /hold or closed/);
  assert.equal(held.status(), "blocked");
  assert.deepEqual(held.effects(), { append: 1, status: 0, queue: 0 });

  for (const observed of ["unavailable", 1.5, Number.MAX_SAFE_INTEGER + 1, 1] as const) {
    const f = await settlementFixture();
    await f.service().postReport(f.args);
    const pre = Number(f.note.rev);
    let wrote = false;
    const invalidRead = f.service({
      async call<T>(method: AllowedRpcMethod, params?: Record<string, unknown>) {
        if (method === "note.get" && wrote && observed === "unavailable") throw Error("read failed");
        const reply = await f.client.call<T>(method, params);
        if (method === "task.updateNoteStatus") {
          wrote = true;
          if (typeof observed === "number") f.note.rev = observed;
        }
        return reply;
      },
    });
    assert.deepEqual((await invalidRead.setStatus(f.args)).concurrentIntentEditWarning,
      { expectedRev: pre + 1, observedRev: observed === 1 ? 1 : null });
    assert.equal(f.status(), "complete");
    assert.deepEqual(f.effects(), { append: 1, status: 1, queue: 0 });
  }
});

test("claimed legacy set_status requires a report or explicit override", async () => {
  const f = await settlementFixture();
  await assert.rejects(f.service().setStatus(f.args), /report_required/);
  assert.deepEqual(f.effects(), { append: 0, status: 0, queue: 0 });
  await f.service().setStatus({ ...f.args, allowWithoutReport: true });
  await assert.rejects(f.service().settleHandoff(f.args), /settled; cannot append/);
  assert.equal(f.status(), "complete");
  assert.deepEqual(f.effects(), { append: 0, status: 1, queue: 0 });
});

test("a framed pre-upgrade report is bound to its actual Markdown, not the replayer's input", async () => {
  const f = await settlementFixture();
  const sha = createHash("sha256").update(f.args.markdown).digest("hex");
  f.note.content += formatReportAppend(f.args.markdown, 32_000, new Date(), f.args.claimToken)
    .replace(` sha256:${sha}`, "");
  await assert.rejects(f.service().settleHandoff({ ...f.args, markdown: "different" }), /report_identity_mismatch/);
  const replay = await f.service().settleHandoff(f.args);
  assert.equal(replay.report.alreadyPosted, true);
  assert.deepEqual(f.effects(), { append: 0, status: 1, queue: 1 });
});

test("compound settlement holds the same lock as legacy writes across the whole staged pipeline", async () => {
  const f = await settlementFixture();
  let enter!: () => void;
  let release!: () => void;
  const entered = new Promise<void>((resolve) => { enter = resolve; });
  const released = new Promise<void>((resolve) => { release = resolve; });
  const worker = f.service({
    async call<T>(method: AllowedRpcMethod, params?: Record<string, unknown>) {
      if (method === "note.add") {
        assert.equal(params?.noteId, f.noteId);
        enter();
        await released;
      }
      return f.client.call<T>(method, params);
    },
  });
  const settling = worker.settleHandoff(f.args);
  try {
    await Promise.race([entered, settling.then(() => assert.fail("settled before append barrier"))]);
    await assert.rejects(f.service().setStatus({ ...f.args, allowWithoutReport: true }), /Handoff busy/);
    await assert.rejects(f.service().postReport(f.args), /Handoff busy/);
    assert.deepEqual(f.effects(), { append: 0, status: 0, queue: 0 });
  } finally {
    release();
    await settling;
  }
  assert.deepEqual(f.effects(), { append: 1, status: 1, queue: 1 });
});

test("generation: expired active and paused running claims cannot finish tokenless", async () => {
  for (const paused of [false, true]) {
    const f = await settlementFixture(), worker = f.service();
    if (paused) await worker.pauseHandoff({ ...f.args, pauseReason: "Wait for input" });
    f.expire();
    const before = f.countMutations();
    await assert.rejects(worker.setStatus({ noteId: f.noteId, status: "complete" }), /token/);
    assert.equal(f.status(), "in_progress");
    assert.equal(f.countMutations(), before);
    const takeover = await worker.claimHandoff({ noteId: f.noteId, takeoverStale: true });
    assert.ok(takeover.claimed && takeover.claimToken !== f.args.claimToken);
  }
});

for (const outcome of ["acknowledged", "lost", "refused"] as const) {
  test(`generation: explicit Intent reopen invalidates the old token before manual restart (${outcome})`, async () => {
    const f = await settlementFixture();
    f.editStatus("not_started");
    let leaseAtWrite: Awaited<ReturnType<LeaseFile["read"]>> | undefined;
    const manual = f.service({
      async call<T>(method: AllowedRpcMethod, params?: Record<string, unknown>) {
        if (method !== "task.updateNoteStatus") return f.client.call<T>(method, params);
        assert.deepEqual(params, { noteId: f.noteId, workspaceId: f.workspaceId, status: "in_progress" });
        leaseAtWrite = await f.file.read();
        if (outcome === "refused") throw new IntentdRpcError(-32601, "Refused");
        const result = await f.client.call<T>(method, params);
        if (outcome === "lost") throw Error("lost reply");
        return result;
      },
    });
    const restarted = manual.setStatus({ noteId: f.noteId, status: "in_progress" });
    if (outcome === "acknowledged") await restarted;
    else await assert.rejects(restarted, /lost reply|Refused/);
    assert.equal(f.status(), outcome === "refused" ? "not_started" : "in_progress");
    const before = f.countMutations();
    const worker = f.service();
    await assert.rejects(worker.postReport(f.args), /token/);
    await assert.rejects(worker.setStatus(f.args), /token/);
    await assert.rejects(worker.notifyAgent(f.args), /token/);
    assert.equal(f.countMutations(), before);
    assert.equal(leaseAtWrite, null);
    assert.equal(await f.file.read(), null);
  });
}

test("generation: a rev 4 finish read back at rev 6 never queues on either route", async () => {
  const f = await settlementFixture();
  const args = { ...f.args, status: "blocked" as const };
  const raced = f.service({
    async call<T>(method: AllowedRpcMethod, params?: Record<string, unknown>) {
      const result = await f.client.call<T>(method, params);
      if (method === "task.updateNoteStatus" && params?.status === "blocked") {
        assert.equal(params.noteId, f.noteId);
        assert.equal(f.note.rev, 4);
        f.editStatus("not_started");
        f.editStatus("blocked");
      }
      return result;
    },
  });
  const first = await raced.settleHandoff(args);
  assert.deepEqual(first.concurrentIntentEditWarning, { expectedRev: 4, observedRev: 6 });
  assert.equal(first.notification.status, "not_sent");
  await assert.rejects(f.service().notifyAgent(args), /generation/);
  assert.equal((await f.service().settleHandoff(args)).notification.status, "not_sent");
  assert.equal(f.queuedMessages.length, 0);
  assert.deepEqual(f.calls.filter(c => c.method === "task.updateNoteStatus").map(c => c.params?.status),
    ["in_progress", "blocked"]);
  assert.equal(f.effects().append, 1);
});

for (const boundary of ["before authorization", "after owner lookup"] as const) {
  test(`generation: both routes refuse a newer hold (${boundary})`, async () => {
    for (const route of ["notify", "compound"]) {
      const f = await settlementFixture();
      const args = { ...f.args, status: "blocked" as const };
      const settled = await f.service().settleHandoff({ ...args, message: undefined });
      assert.equal(settled.concurrentIntentEditWarning, undefined);
      const renewHold = () => { f.editStatus("not_started"); f.editStatus("blocked"); };
      if (boundary === "before authorization") renewHold();
      const worker = f.service({
        async call<T>(method: AllowedRpcMethod, params?: Record<string, unknown>) {
          const result = await f.client.call<T>(method, params);
          if (method === "agent.get" && boundary === "after owner lookup") {
            assert.equal(params?.agentId, AGENT_1);
            renewHold();
          }
          return result;
        },
      });
      const before = f.countMutations();
      if (route === "notify") await assert.rejects(worker.notifyAgent(args), /generation/);
      else assert.equal((await worker.settleHandoff(args)).notification.status, "not_sent");
      assert.equal(f.note.rev, 6);
      assert.equal(f.countMutations(), before);
    }
  });
}

async function legacyFixture(delivery: "ready" | "sending" | "notified" = "ready") {
  const f = claimFixture();
  f.editStatus("in_progress");
  const claimToken = randomUUID(), timestamp = new Date().toISOString();
  const markdown = "Verified result.";
  const receipt = {
    ok: true, noteId: f.noteId, workspaceId: f.workspaceId, agentId: AGENT_1,
    agentName: "Spec Owner", queuedMessageId: "original-message", position: 0, turnId: null,
  };
  const key = createHash("sha256").update(JSON.stringify([f.workspaceId, f.noteId])).digest("hex");
  await mkdir(f.config.leaseDir, { recursive: true });
  await writeFile(join(f.config.leaseDir, key + ".json"), JSON.stringify({
    status: delivery, noteId: f.noteId, workspaceId: f.workspaceId, claimToken,
    claimedAt: timestamp, claimedRev: f.note.rev, leaseExpiresAt: new Date(Date.now() + 60_000).toISOString(),
    ...(delivery === "notified" ? { receipt, notifiedAt: timestamp } : {}),
  }), { mode: 0o600 });
  f.note.content += `\n\n## Gemini Handoff Report (${timestamp})\n\n${markdown}\n\n<!-- intent-bridge-claim: ${claimToken} -->\n`;
  f.note.rev = Number(f.note.rev) + 1;
  return { ...f, receipt, args: { noteId: f.noteId, claimToken, markdown, status: "complete" as const, message: "Review." } };
}

test("cutover: v1 notified replays its exact receipt with eligibility reads and no writes", async () => {
  const f = await legacyFixture("notified");
  f.editStatus("complete");
  assert.deepEqual(await f.service().notifyAgent(f.args), { ...f.receipt, alreadyNotified: true });
  assert.ok(f.calls.some(c => c.method === "note.get" && c.params?.noteId === f.noteId));
  assert.ok(f.calls.some(c => c.method === "workspace.list"));
  assert.equal(f.countMutations(), 0);
});

test("cutover: footer-only legacy finish preserves presence without inventing SHA identity", async () => {
  const f = await legacyFixture(), worker = f.service();
  for (const markdown of [f.args.markdown, "Another text."])
    await assert.rejects(worker.settleHandoff({ ...f.args, markdown }), /report_identity_unverifiable/);
  assert.equal(f.countMutations(), 0);
  assert.equal((await worker.postReport(f.args)).legacyUnverified, true);
  await worker.setStatus(f.args);
  assert.deepEqual((await f.file.read() as { reportState?: unknown }).reportState, { state: "legacy_unhashed_present" });
  assert.equal(f.countMutations(), 1);
  assert.equal(f.status(), "complete");
});

for (const step of ["claim", "promotion", "report", "finish", "notify"] as const) {
  test(`pre-spawn: a missing CLI rolls back ${step} and retry succeeds without reconciliation`, async () => {
    const f = await settlementFixture(), worker = f.service();
    let operation: (service: HandoffBridgeService) => Promise<unknown>;
    let rpc: AllowedRpcMethod;
    if (step === "claim" || step === "promotion") {
      await worker.settleHandoff(f.args);
      f.editStatus("not_started");
      if (step === "promotion") f.note.metadata = {};
      rpc = step === "claim" ? "task.updateNoteStatus" : "task.markAsTask";
      operation = service => service.claimHandoff(f.args);
    } else {
      if (step !== "report") await worker.postReport(f.args);
      if (step === "notify") await worker.setStatus(f.args);
      rpc = step === "report" ? "note.add" : step === "finish" ? "task.updateNoteStatus" : "agent.queueMessage";
      operation = service => step === "report" ? service.postReport(f.args)
        : step === "finish" ? service.setStatus(f.args) : service.notifyAgent(f.args);
    }
    const expected = rpc === "agent.queueMessage" ? { agentId: AGENT_1 } : { noteId: f.noteId };
    const prior = await f.file.read(), effects = f.countMutations();
    let encountered = 0;
    const broken = new IntentdCliClient(f.config, (_file, args, _options, callback) => {
      const [verb, method, option, raw] = args;
      assert.equal(verb, "call");
      assert.equal(option, "--params");
      const params = JSON.parse(raw!);
      if (method === rpc) {
        assert.equal(params.workspaceId, f.workspaceId);
        for (const [key, value] of Object.entries(expected)) assert.equal(params[key], value);
        encountered++;
        callback(Object.assign(Error("missing process"), { code: "ENOENT", syscall: "spawn" }), "", "");
      } else {
        void f.client.call(method as AllowedRpcMethod, params).then(
          result => callback(null, JSON.stringify(result), ""),
          (err: IntentdRpcError) => callback(Object.assign(Error("RPC failed"), { code: 1 }), "",
            JSON.stringify({ code: err.code, message: err.rpcMessage, data: err.data })),
        );
      }
    });
    await assert.rejects(operation(f.service(broken)), /CLI binary not found/);
    assert.equal(encountered, 1);
    assert.deepEqual(await f.file.read(), prior);
    // Promotion's known refusal reaches the fake daemon but performs no mutation.
    assert.equal(f.countMutations(), effects + Number(step === "promotion"));
    const retried = await operation(worker);
    assert.equal(step === "claim" || step === "promotion"
      ? (retried as { claimed: boolean }).claimed
      : (retried as { ok: boolean }).ok, true);
    assert.equal(f.countMutations(), effects + (step === "promotion" ? 3 : 1));
  });
}

test("cutover: only the confirmed legacy terminal generation gets a first notification", async () => {
  for (const reheld of [false, true]) {
    const f = await legacyFixture();
    f.editStatus("blocked");
    const worker = f.service();
    await assert.rejects(worker.notifyAgent(f.args), /legacy_v1_terminal_notify_unproven/);
    assert.equal(f.countMutations(), 0);
    await worker.reconcileHandoff(f.noteId, false, { allowWithoutReport: false });
    if (reheld) {
      f.editStatus("not_started");
      f.editStatus("blocked");
      await assert.rejects(worker.notifyAgent(f.args), /generation/);
      assert.equal(f.countMutations(), 0);
    } else {
      const receipt = await worker.notifyAgent(f.args);
      assert.equal(receipt.noteId, f.noteId);
      assert.equal(receipt.agentId, AGENT_1);
      assert.equal(f.countMutations(), 1);
      f.editStatus("not_started");
      f.editStatus("blocked");
      assert.deepEqual(await f.service().notifyAgent(f.args), { ...receipt, alreadyNotified: true });
      assert.equal(f.countMutations(), 1);
    }
  }
});

test("generation: a pre-ruling v2 settlement can replay but cannot mint an unknown revision", async () => {
  const f = await settlementFixture();
  const worker = f.service();
  await worker.settleHandoff({ ...f.args, message: undefined });
  const key = createHash("sha256").update(JSON.stringify([f.workspaceId, f.noteId])).digest("hex");
  const path = join(f.config.leaseDir, key + ".json");
  const old = JSON.parse(await readFile(path, "utf8"));
  delete old.settledRev;
  await writeFile(path, JSON.stringify(old));
  const loaded = await f.file.read();
  assert.ok(loaded?.phase === "settled_complete");
  assert.equal(loaded.settledRev, null);
  const before = f.countMutations();
  await assert.rejects(worker.notifyAgent(f.args), /generation/);
  const replay = await worker.settleHandoff(f.args);
  assert.equal(replay.report.alreadyPosted, true);
  assert.equal(replay.notification.status, "not_sent");
  assert.equal(f.countMutations(), before);
  assert.equal(JSON.parse(await readFile(path, "utf8")).settledRev, undefined);
});

test("cutover: an applied but unacknowledged v1-origin finish still needs daemon recovery", async () => {
  const f = await legacyFixture();
  const lostReply = f.service({
    async call<T>(method: AllowedRpcMethod, params?: Record<string, unknown>) {
      const reply = await f.client.call<T>(method, params);
      if (method === "task.updateNoteStatus") {
        assert.equal(params?.noteId, f.noteId);
        assert.equal(params?.status, "complete");
        throw Error("lost finish reply");
      }
      return reply;
    },
  });
  await assert.rejects(lostReply.setStatus(f.args), /status_outcome_uncertain/);
  assert.equal(f.status(), "complete");
  const fenced = await f.file.read();
  assert.ok(fenced?.phase === "active" && fenced.legacyV1 && fenced.finishPending);
  const worker = f.service();
  await assert.rejects(worker.reconcileHandoff(f.noteId, false, { allowWithoutReport: true }),
    /status_outcome_uncertain/);
  await assert.rejects(worker.notifyAgent(f.args), /status_outcome_uncertain/);
  assert.deepEqual(await f.file.read(), fenced);
  assert.equal(f.countMutations(), 1);
});

for (const plain of [true, false]) {
  test(`claim read boundary: no-spawn ${plain ? "before promotion rolls back" : "after acknowledged write stays fenced"}`, async () => {
    const f = await settlementFixture(), worker = f.service();
    await worker.settleHandoff(f.args);
    const prior = await f.file.read();
    assert.ok(prior?.phase === "settled_complete" && prior.notification.status === "notified");
    f.editStatus("not_started");
    if (plain) f.note.metadata = {};
    const reopenedRev = f.note.rev;
    const effects = f.countMutations();

    let updateReply: "not_task" | "acknowledged" | undefined;
    const statusTrace: string[] = [];
    const broken = new IntentdCliClient(f.config, (_file, args, _opts, callback) => {
      const [verb, method, option, raw] = args;
      assert.equal(verb, "call");
      assert.equal(option, "--params");
      const params = JSON.parse(raw!);
      if (method === "task.updateNoteStatus" || method === "task.markAsTask" ||
          (method === "note.get" && updateReply !== undefined)) {
        statusTrace.push(method);
        assert.equal(params.workspaceId, f.workspaceId);
        assert.equal(params.noteId, f.noteId);
      }
      if (method === "note.get" && updateReply !== undefined) {
        callback(Object.assign(Error("missing process"), { code: "ENOENT", syscall: "spawn" }), "", "");
        return;
      }
      void f.client.call(method as AllowedRpcMethod, params).then(
        result => {
          if (method === "task.updateNoteStatus") updateReply = "acknowledged";
          callback(null, JSON.stringify(result), "");
        },
        (err: IntentdRpcError) => {
          if (method === "task.updateNoteStatus" && err.code === -32603 &&
              err.rpcMessage === "Note is not a task. Use markAsTask() first.") updateReply = "not_task";
          callback(Object.assign(Error("RPC failed"), { code: 1 }), "",
            JSON.stringify({ code: err.code, message: err.rpcMessage, data: err.data }));
        },
      );
    });
    await assert.rejects(f.service(broken).claimHandoff(f.args),
      plain ? /CLI binary not found/ : /claim_outcome_uncertain/);
    assert.deepEqual(statusTrace, ["task.updateNoteStatus", "note.get"]);
    assert.equal(f.countMutations(), effects + 1);
    const after = await f.file.read();
    if (plain) {
      assert.equal(updateReply, "not_task");
      assert.equal(f.note.rev, reopenedRev);
      assert.deepEqual(f.note.metadata, {});
      assert.deepEqual(after, prior);
      const retry = await worker.claimHandoff(f.args);
      assert.ok(retry.claimed && retry.claimToken !== f.args.claimToken);
      assert.equal(f.status(), "in_progress");
      assert.deepEqual(f.calls.slice(-3).map(c => c.method), ["note.get", "task.markAsTask", "note.get"]);
    } else {
      assert.equal(updateReply, "acknowledged");
      assert.equal(f.status(), "in_progress");
      assert.equal(f.note.rev, Number(reopenedRev) + 1);
      assert.ok(after?.phase === "uncertain_claim" && after.acknowledged);
      assert.deepEqual(after.previous, prior);
      assert.deepEqual(await worker.claimHandoff({ ...f.args, takeoverStale: true }),
        { claimed: false, reason: "claim_outcome_uncertain" });
      assert.deepEqual(await f.file.read(), after);
      assert.equal(f.countMutations(), effects + 1);
    }
  });
}

test("LeaseFile.locked retries transient lock contention before throwing LockBusy", async () => {
  const cfg = loadConfig({});
  const leaseA = new LeaseFile(cfg.leaseDir, "ws-active", "transient-lock-note");
  const leaseB = new LeaseFile(cfg.leaseDir, "ws-active", "transient-lock-note");
  const order: string[] = [];

  const first = leaseA.locked(async () => {
    order.push("A:enter");
    await new Promise((resolve) => setTimeout(resolve, 25));
    order.push("A:exit");
    return "first";
  });
  await new Promise((resolve) => setTimeout(resolve, 5));
  const second = leaseB.locked(async () => {
    order.push("B:enter");
    return "second";
  });

  assert.deepEqual(await Promise.all([first, second]), ["first", "second"]);
  assert.deepEqual(order, ["A:enter", "A:exit", "B:enter"]);
});

test("handoff lookup rejects a new ambiguous match after a successful claim", async () => {
  const f = await approvedNoteFixture();
  f.notesByWorkspace["ws-plain"]!.push({ ...f.handoff, workspaceId: "ws-plain" });

  await assert.rejects(f.service.readHandoff({ noteId: f.access.handoffId }), /Ambiguous handoff noteId/);
});

test("handoff lookup follows a moved note without using the previous workspace", async () => {
  const f = await approvedNoteFixture();
  const previous = f.notesByWorkspace["ws-active"]!;
  const index = previous.indexOf(f.handoff);
  assert.notEqual(index, -1);
  previous.splice(index, 1);
  f.notesByWorkspace["ws-plain"]!.push({ ...f.handoff, workspaceId: "ws-plain" });

  const detail = await f.service.readHandoff({ noteId: f.access.handoffId });
  assert.equal(detail.workspaceId, "ws-plain");
});
