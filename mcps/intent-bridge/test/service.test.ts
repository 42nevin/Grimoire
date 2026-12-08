import { createHash, randomUUID } from "node:crypto";
import { mkdir, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { LeaseFile } from "../src/leases.js";
import { formatReportAppend } from "../src/handoff.js";
import test from "node:test";
import assert from "node:assert/strict";
import { loadConfig } from "./config.js";
import {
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
  return { client, calls, notesByWorkspace };
}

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
  assert.equal(
    (await a.postReport({ ...args, markdown: "retry" })).alreadyPosted,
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
  await assert.rejects(worker().notifyAgent(args), /lost acknowledgement/);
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
  await svc.pauseHandoff({ noteId: f.noteId, claimToken: token, pauseReason: "Migrate" });
  const upgraded = await f.file.read();
  assert.equal(upgraded?.schemaVersion, 2);
  assert.equal(upgraded?.phase, "paused_prerequisite");
});
