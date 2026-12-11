import assert from "node:assert/strict";
import test from "node:test";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdirSync, mkdtempSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { tmpdir } from "node:os";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { loadConfig } from "../dist/config.js";
import { buildSanitizedChildEnv } from "../dist/rpc.js";

test("a real local owner receives a handoff review request", async (t) => {
  const workspaceId = process.env.BRIDGE_TEST_WORKSPACE;
  const owner = process.env.BRIDGE_TEST_OWNER;
  assert.ok(
    workspaceId && owner,
    "Set BRIDGE_TEST_WORKSPACE and BRIDGE_TEST_OWNER explicitly",
  );
  const cfg = loadConfig();
  assert.ok(!cfg.workspaceAllowlist || cfg.workspaceAllowlist.has(workspaceId));
  const env = buildSanitizedChildEnv(process.env, cfg.intentdDataDir);
  const rpc = (method, params) =>
    JSON.parse(
      execFileSync(
        cfg.intentdBin,
        [
          "call",
          method,
          "--params",
          JSON.stringify({ workspaceId, ...params }),
        ],
        {
          env,
          encoding: "utf8",
          timeout: cfg.timeoutMs,
          stdio: ["ignore", "pipe", "pipe"],
        },
      ),
    );
  const ws = rpc("workspace.get", {}).workspace;
  const folder = ws.worktreePath || ws.repositoryPath;
  assert.equal(
    realpathSync(folder),
    realpathSync(resolve("../..")),
    "only test this checkout",
  );
  assert.equal(
    rpc("agent.get", { agentId: owner }).agent.workspaceId,
    workspaceId,
  );
  function createFixture(title, content, tags) {
    const fixture = rpc("note.create", { title, content, tags });
    const id = fixture.note?.id || fixture.noteId || fixture.id;
    assert.ok(typeof id === "string" && id && id.toLowerCase() !== "spec");
    t.after(() => {
      assert.equal(rpc("note.get", { noteId: id }).note.title, title);
      rpc("note.delete", { noteId: id });
      assert.throws(() => rpc("note.get", { noteId: id }), /not found/i);
    });
    const note = rpc("note.get", { noteId: id }).note;
    assert.equal(note.id, id);
    assert.equal(note.title, title);
    assert.equal(note.content, content);
    return id;
  }
  const unique = randomUUID();
  const prefix = `Original disposable note ${unique}.`;
  const suffix = `One approved append ${unique}.`;
  const targetId = createFixture(`Disposable bridge target ${unique}`, prefix, []);
  const content = `---\nowner_agent_id: ${owner}\napproved_read_notes: spec\napproved_append_notes: ${targetId}\n---\n## Acceptance Criteria\n- Preserve this paragraph.`;
  const noteId = createFixture(`Disposable bridge handoff ${unique}`, content, ["gemini-handoff"]);
  const client = new Client({ name: "bridge-live-test", version: "1" });
  const stateDir = mkdtempSync(join(tmpdir(), "bridge-live-"));
  t.after(() => rmSync(stateDir, { recursive: true, force: true }));
  const policyDir = join(stateDir, ".config", "intent-bridge");
  mkdirSync(policyDir, { recursive: true });
  const path = join(policyDir, "config.json");
  writeFileSync(path, JSON.stringify({
    schemaVersion: 1,
    workspaceScope: { mode: "allowlist", workspaceIds: [workspaceId] },
    intentdBin: cfg.intentdBin,
    intentdDataDir: cfg.intentdDataDir,
    leaseDir: stateDir,
  }), { mode: 0o600 });
  await client.connect(
    new StdioClientTransport({
      command: process.execPath,
      args: [resolve("test/fixtures/live-stdio.mjs"), stateDir],
      env,
    }),
  );
  t.after(() => client.close());
  const call = async (name, args) => {
    const result = await client.callTool({ name, arguments: args });
    const text = result.content[0].text;
    assert.ok(!result.isError, text);
    return JSON.parse(text);
  };
  const denied = async (name, args) => {
    const result = await client.callTool({ name, arguments: args });
    assert.equal(result.isError, true);
    assert.match(result.content[0].text, /^DENIED:/);
  };
  const list = async () => (await call("list_handoffs", {})).handoffs;
  assert.ok(
    (await list()).some(
      (n) => n.noteId === noteId && n.workspaceFolder === folder,
    ),
  );
  const read = () => call("read_handoff", { noteId });
  const first = await read();
  assert.deepEqual(first.acceptanceCriteria, ["Preserve this paragraph."]);
  assert.equal(first.ownerAgent.id, owner);
  const { claimed, claimToken, handoff } = await call("claim_handoff", { noteId, includeBody: false });
  assert.deepEqual(handoff, { noteId, workspaceId, ownerAgentId: owner, targetFolder: folder, status: "in_progress" });
  assert.equal(claimed, true);
  assert.equal((await read()).status, "in_progress");
  const access = { handoffId: noteId, claimToken };
  const spec = await call("read_note", { ...access, noteId: "spec" });
  assert.equal(spec.noteId, "spec");
  assert.equal(typeof spec.content, "string");
  assert.equal(typeof spec.truncated, "boolean");
  await denied("read_note", { ...access, noteId: targetId });
  const { notes: batch } = await call("read_notes", access);
  assert.equal(batch.length, 1);
  assert.equal(batch[0].noteId, "spec");
  assert.ok(spec.content.startsWith(batch[0].content));
  assert.equal(batch[0].truncated, spec.truncated || batch[0].content.length < spec.content.length);
  await denied("read_notes", { ...access, noteIds: ["spec", targetId] });
  assert.deepEqual(await call("append_note", { ...access, noteId: targetId, markdown: suffix }),
    { noteId: targetId, appended: true });
  const appended = rpc("note.get", { noteId: targetId }).note.content;
  assert.ok(appended.startsWith(prefix));
  assert.equal(appended.slice(prefix.length).trim(), suffix);
  await call("post_report", {
    noteId,
    claimToken,
    markdown: "Verified disposable fixture.",
  });
  const after = (await read()).content;
  assert.ok(
    after.startsWith(first.content) &&
      after.includes("Verified disposable fixture."),
  );
  await call("set_status", { noteId, claimToken, status: "complete" });
  assert.equal((await read()).status, "complete");
  await denied("append_note", { ...access, noteId: targetId, markdown: "This must not be written." });
  assert.equal(rpc("note.get", { noteId: targetId }).note.content, appended);
  assert.ok(!(await list()).some((n) => n.noteId === noteId));
  const receipt = await call("notify_agent", {
    noteId,
    claimToken,
    message: "Disposable bridge smoke test passed. No action required.",
  });
  assert.equal(receipt.agentId, owner);
  assert.ok(receipt.queuedMessageId || receipt.turnId, "missing queue receipt");
  t.diagnostic(
    "Owner notification receipt: " +
      (receipt.queuedMessageId || receipt.turnId),
  );
});
