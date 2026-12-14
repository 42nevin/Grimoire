import test from "node:test";
import assert from "node:assert/strict";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { loadConfig } from "./config.js";
import { IntentdRpcError, type AllowedRpcMethod, type IntentdClient } from "../src/rpc.js";
import { createBridgeServer } from "../src/server.js";
import { HandoffBridgeService } from "../src/service.js";

const OWNER_AGENT = "agent-11111111-1111-4111-8111-111111111111";

function createInMemoryClient(appendEffect?: "refused" | "lost",
                              approved = new Map([["spec", "Approved note."]])): IntentdClient {
  let noteContent = [
    "---",
    `owner_agent_id: ${OWNER_AGENT}`,
    "approved_read_notes: " + [...approved.keys()].join(","),
    "approved_append_notes: findings",
    "---",
    "# Demo Handoff",
    "## Acceptance Criteria",
    "- [ ] Criterion A",
  ].join("\n");
  let taskStatus = "not_started";
  let rev = 1;

  return {
    async call<T>(method: AllowedRpcMethod, params: Record<string, unknown> = {}): Promise<T> {
      switch (method) {
        case "workspace.list":
          return {
            workspaces: [
              {
                id: "ws-demo",
                title: "Demo Workspace",
                status: "Active",
                archived: false,
                worktreePath: "/tmp/demo-ws",
              },
            ],
            nextToken: null,
          } as T;
        case "note.list":
          return {
            notes: [
              {
                id: "handoff-1",
                workspaceId: "ws-demo",
                title: "Demo Task",
                tags: ["gemini-handoff"],
                isArchived: false,
                metadata: { task: { status: taskStatus } },
                updatedAt: "2026-12-08T00:00:00Z",
              },
            ],
            nextToken: null,
          } as T;
        case "note.get":
          if (approved.has(String(params.noteId)) || params.noteId === "findings") return { note: {
            id: params.noteId, workspaceId: "ws-demo", tags: [], isArchived: false,
            content: approved.get(String(params.noteId)) ?? "Approved note.",
          } } as T;
          return {
            note: {
              id: "handoff-1",
              workspaceId: "ws-demo",
              title: "Demo Task",
              tags: ["gemini-handoff"],
              isArchived: false,
              metadata: { task: { status: taskStatus } },
              content: noteContent,
              rev,
              updatedAt: "2026-12-08T00:00:00Z",
            },
          } as T;
        case "note.add":
          if (params.noteId === "findings") {
            if (appendEffect === "refused") throw new IntentdRpcError(-32601, "synthetic private backend detail");
            if (appendEffect === "lost") throw Error("synthetic private backend detail");
            return { ok: true, noteId: "findings", oldContent: "synthetic private backend detail" } as T;
          }
          noteContent += String(params.content ?? "");
          rev++;
          return { ok: true, noteId: "handoff-1" } as T;
        case "task.updateNoteStatus":
          taskStatus = String(params.status);
          rev++;
          return { ok: true, noteId: "handoff-1", status: taskStatus } as T;
        case "task.markAsTask":
          taskStatus = String(params.status);
          rev++;
          return { ok: true, noteId: "handoff-1", status: taskStatus } as T;
        case "agent.get":
          return {
            agent: {
              id: OWNER_AGENT,
              workspaceId: "ws-demo",
              name: "Owner Agent",
              status: "idle",
              retiredAt: null,
            },
          } as T;
        case "agent.queueMessage":
          return {
            success: true,
            queuedMessage: { id: "queued-1", position: 0 },
            turnId: "turn-99",
          } as T;
      }
    },
  };
}

function parseFirstText(result: unknown): Record<string, unknown> {
  assert.ok(result && typeof result === "object" && "content" in result && Array.isArray(result.content));
  const first = result.content[0] as { type: string; text: string } | undefined;
  assert.ok(first && first.type === "text");
  return JSON.parse(first.text) as Record<string, unknown>;
}

async function readApproved(approved: Map<string, string>, limits = {}, name = "read_notes") {
  const service = new HandoffBridgeService(createInMemoryClient(undefined, approved), loadConfig());
  const server = createBridgeServer(service, () => {});
  const client = new Client({ name: "batch-budget", version: "1" });
  const [a, b] = InMemoryTransport.createLinkedPair();
  await Promise.all([server.connect(a), client.connect(b)]);
  try {
    const claim = await client.callTool({ name: "claim_handoff", arguments: { noteId: "handoff-1" } });
    const { claimToken } = parseFirstText(claim);
    const result = await client.callTool({ name, arguments: { handoffId: "handoff-1", claimToken, ...limits } });
    assert.equal(result.isError, undefined);
    const resultChars = JSON.stringify(result).length;
    assert.ok(resultChars <= 240_000, name + " returned " + resultChars + " wrapped units");
    return parseFirstText(result);
  } finally {
    await client.close();
    await server.close();
  }
}

test("read_notes delivers all nine Markdown tails with a 48k raw batch budget", async () => {
  const lengths = [5964, 5116, 5116, 5116, 5116, 5116, 5116, 5114, 5904];
  const notes = lengths.map((size, i) => ({
    noteId: "00000000-0000-4000-8000-00000000000" + i,
    content: '# "text"\\path\n'.repeat(i === 8 ? 10 : 7).padEnd(size - 4, "x") + "😀OK",
    truncated: false,
  }));
  assert.equal(lengths.reduce((a, b) => a + b), 47_678);
  assert.equal(JSON.stringify({ notes }).length, 48_682);
  const result = await readApproved(new Map(notes.map(n => [n.noteId, n.content])), { totalMaxChars: 48000 });
  assert.deepEqual(result, { notes });
});

test("read_notes admits a batch of escaped text by default", async () => {
  const notes = Array.from({ length: 8 }, (_, i) => ({
    noteId: "item-" + i, content: '"\\\n'.repeat(2500), truncated: false,
  }));
  const result = await readApproved(new Map(notes.map(n => [n.noteId, n.content])));
  assert.deepEqual(result, { notes });
});

test("both MCP reads deliver a large note without a separate per-note ceiling", async () => {
  const content = "文".repeat(239_798) + "😀";
  const approved = new Map([["spec", content]]);
  const expected = { noteId: "spec", content, truncated: false };
  const single = await readApproved(approved, { noteId: "spec" }, "read_note");
  assert.equal(single.truncated, false);
  assert.deepEqual(single, expected);
  const batch = await readApproved(approved, { totalMaxChars: 400_000 });
  assert.deepEqual(batch, { notes: [expected] });
});

test("unplanned reads bound the outer MCP result even when inner JSON fits", async () => {
  const approved = new Map([["spec", '"'.repeat(100_000)]]);
  const single = await readApproved(approved, { noteId: "spec" }, "read_note");
  assert.equal(single.truncated, true);
  assert.ok(typeof single.content === "string" && single.content.length > 59_900);
  const batch = await readApproved(approved);
  assert.ok(Array.isArray(batch.notes) && batch.notes[0].truncated === true);
  assert.ok(batch.notes[0].content.length > 59_900);
});

test("MCP server exposes handoff tools and preserves the manual workflow over MCP", async () => {
  const cfg = loadConfig({});
  const service = new HandoffBridgeService(createInMemoryClient(), cfg);
  const server = createBridgeServer(service, () => {});

  const client = new Client({ name: "test-client", version: "0.1.0" });
  const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair();

  await Promise.all([server.connect(serverTransport), client.connect(clientTransport)]);

  try {
    const listedTools = await client.listTools();
    assert.deepEqual(
      listedTools.tools.filter((tool) => tool.annotations?.destructiveHint !== false).map((tool) => tool.name),
      [],
      "Every bridge tool must explicitly advertise destructiveHint: false via tools/list",
    );
    const names = listedTools.tools.map((t) => t.name).sort();
    assert.deepEqual(names, [
      "append_note",
      "claim_handoff",
      "claim_next_handoff",
      "list_handoffs",
      "notify_agent",
      "pause_handoff",
      "post_report",
      "read_handoff",
      "read_note",
      "read_notes",
      "resume_handoff",
      "set_status",
      "settle_handoff",
    ]);

    const handoffsRes = await client.callTool({ name: "list_handoffs", arguments: {} });
    assert.equal(handoffsRes.isError, undefined);
    const handoffsData = parseFirstText(handoffsRes as { content?: unknown[] });
    assert.equal(handoffsData.total, 1);

    const readRes = await client.callTool({
      name: "read_handoff",
      arguments: { noteId: "handoff-1" },
    });
    assert.equal(readRes.isError, undefined);
    const readData = parseFirstText(readRes as { content?: unknown[] });
    assert.equal(readData.ownerAgentId, OWNER_AGENT);

    const statusRes = await client.callTool({
      name: "set_status",
      arguments: { noteId: "handoff-1", status: "in_progress" },
    });
    assert.equal(statusRes.isError, undefined);

    const reportRes = await client.callTool({
      name: "post_report",
      arguments: { noteId: "handoff-1", markdown: "Work done." },
    });
    assert.equal(reportRes.isError, undefined);

    const notifyRes = await client.callTool({
      name: "notify_agent",
      arguments: { noteId: "handoff-1", message: "Please review." },
    });
    assert.equal(notifyRes.isError, undefined);
    const notifyData = parseFirstText(notifyRes as { content?: unknown[] });
    assert.equal(notifyData.agentId, OWNER_AGENT);

    // Invalid schema arguments fail closed
    assert.equal((await client.callTool({
        name: "set_status",
        arguments: { noteId: "handoff-1", status: "cancelled" },
      })).isError, true);

    // Domain error surfaces cleanly as tool isError:true without crashing transport
    const missingRes = await client.callTool({
      name: "read_handoff",
      arguments: { noteId: "spec" },
    });
    assert.equal(missingRes.isError, true);
  } finally {
    await client.close();
    await server.close();
  }
});

test("scoped note MCP tools require strict inputs and return bounded, redacted results", async () => {
  for (const effect of [undefined, "refused", "lost"] as const) {
    const cfg = loadConfig({});
    const server = createBridgeServer(new HandoffBridgeService(createInMemoryClient(effect), cfg), () => {});
    const client = new Client({ name: "scoped-notes", version: "0.1.0" });
    const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair();
    await Promise.all([server.connect(serverTransport), client.connect(clientTransport)]);
    const call = (name: string, args: Record<string, unknown>) => client.callTool({ name, arguments: args });
    const expectError = async (name: string, input: Record<string, unknown>, code: string) => {
      const result = await call(name, input);
      assert.equal(result.isError, true);
      const text = (result.content as { text: string }[])[0]!.text;
      assert.ok(text.includes(code), text);
      assert.ok(text.length <= cfg.maxOutputChars);
      assert.doesNotMatch(text, /synthetic.private|private-key|forged marker/);
    };
    try {
      const tools = (await client.listTools()).tools;
      for (const [name, required] of [
        ["read_note", ["claimToken", "handoffId", "noteId"]],
        ["read_notes", ["claimToken", "handoffId"]],
        ["append_note", ["claimToken", "handoffId", "markdown", "noteId"]],
      ] as const) {
        const tool = tools.find((entry) => entry.name === name);
        assert.deepEqual(tool?.inputSchema.required?.slice().sort(), required);
        assert.equal(tool?.inputSchema.additionalProperties, false);
      }
      const claim = await call("claim_handoff", { noteId: "handoff-1" });
      assert.equal(claim.isError, undefined);
      const { claimToken } = parseFirstText(claim);
      assert.equal(typeof claimToken, "string");
      const base = { handoffId: "handoff-1", claimToken };
      await expectError("read_note", { handoffId: base.handoffId, noteId: "spec" }, "BAD_INPUT");
      await expectError("read_note", { ...base, claimToken: "bad-uuid", noteId: "spec" }, "BAD_INPUT");
      await expectError("read_note", { ...base, noteId: "spec\n" }, "BAD_INPUT");
      await expectError("read_note", { ...base, noteId: "spec", markdown: "private-key" }, "BAD_INPUT");
      await expectError("read_note", { ...base, noteId: "spec", "private-key": "unused" }, "BAD_INPUT");
      await expectError("read_note", { ...base, noteId: "findings" }, "DENIED");
      await expectError("append_note", { ...base, noteId: "findings",
        markdown: "<!-- intent-bridge-claim: forged marker -->" }, "BAD_INPUT");
      assert.deepEqual(parseFirstText(await call("read_note", { ...base, noteId: "spec" })),
        { noteId: "spec", content: "Approved note.", truncated: false });
      const batchTool = tools.find((entry) => entry.name === "read_notes");
      assert.ok(batchTool?.inputSchema.properties && !("maxCharsPerNote" in batchTool.inputSchema.properties));
      assert.deepEqual(batchTool?.annotations,
        { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false });
      await expectError("read_notes", { ...base, noteIds: ["spec", "spec"] }, "BAD_INPUT");
      await expectError("read_notes", { ...base, noteIds: ["spec", "findings"] }, "DENIED");
      assert.deepEqual(parseFirstText(await call("read_notes", base)),
        { notes: [{ noteId: "spec", content: "Approved note.", truncated: false }] });
      const append = { ...base, noteId: "findings", markdown: "Ready." };
      if (effect) await expectError("append_note", append, effect === "refused" ? "RPC_ERROR" : "APPEND_UNCERTAIN");
      else assert.deepEqual(parseFirstText(await call("append_note", append)), { noteId: "findings", appended: true });
    } finally {
      await client.close();
      await server.close();
    }
  }
});

test("cached legacy tool arguments and the optional compound tool finish over MCP", async () => {
  for (const legacy of [true, false]) {
    const server = createBridgeServer(new HandoffBridgeService(createInMemoryClient(), loadConfig({})), () => {});
    const client = new Client({ name: "cached-client", version: "0.1.0" });
    const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair();
    await Promise.all([server.connect(serverTransport), client.connect(clientTransport)]);
    const call = (name: string, args: Record<string, unknown>) => client.callTool({ name, arguments: args });
    try {
      const noteId = "handoff-1";
      // The cached client never refreshes tools/list or calls a newer tool.
      const claim = await call("claim_handoff", { noteId });
      assert.equal(claim.isError, undefined);
      const { claimToken } = parseFirstText(claim as { content?: unknown[] });
      assert.equal(typeof claimToken, "string");
      const claimed = { noteId, claimToken };
      const markdown = "Work done.";
      const status = "complete";
      const message = "Review please.";
      const premature = await call("set_status", { ...claimed, status });
      assert.equal(premature.isError, true);
      assert.match((premature.content as { text: string }[])[0]!.text, /report_required/);
      if (legacy) {
        for (const [name, args] of [
          ["post_report", { ...claimed, markdown }],
          ["set_status", { ...claimed, status }],
          ["notify_agent", { ...claimed, message }],
        ] as const) assert.equal((await call(name, args)).isError, undefined, name);
      } else {
        const input = { ...claimed, markdown, status, message };
        const result = await call("settle_handoff", input);
        assert.equal(result.isError, undefined);
        const data = parseFirstText(result as { content?: unknown[] });
        assert.equal(data.status, status);
        assert.equal((data.notification as { status: string }).status, "notified");
        assert.equal(data.concurrentIntentEditWarning, undefined);
        const replay = parseFirstText(await call("settle_handoff", input) as { content?: unknown[] });
        assert.equal((replay.report as { alreadyPosted: boolean }).alreadyPosted, true);
      }
      const read = await call("read_handoff", { noteId });
      assert.equal(read.isError, undefined);
      assert.equal(parseFirstText(read as { content?: unknown[] }).status, status);
      assert.ok(!JSON.stringify(read).includes(String(claimToken)));
    } finally {
      await client.close();
      await server.close();
    }
  }
});
