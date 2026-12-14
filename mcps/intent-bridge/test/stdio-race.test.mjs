import assert from "node:assert/strict";
import { execFile, spawn, spawnSync } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { once } from "node:events";
import { chmod, copyFile, mkdir, mkdtemp, readFile, rm, stat, symlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { createInterface } from "node:readline";
import { promisify } from "node:util";
import test from "node:test";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { prepareReportAppend } from "../dist/handoff.js";

const entry = resolve("dist/index.js");
const exec = promisify(execFile);
const noteId = "race";
const workspaceId = "demo";

test("plan-reads consumes a large pipe through EOF without policy, lease or body output", () => {
  const notes = Array.from({ length: 8 }, (_, i) => ({ noteId: String(i), content: "😀\n".repeat(4000) }));
  const result = spawnSync(process.execPath, [entry, "plan-reads"], {
    input: JSON.stringify({ notes }), encoding: "utf8", env: { HOME: "/nonexistent" },
  });
  assert.equal(result.status, 0, result.stderr);
  const text = JSON.stringify({ notes: notes.map(n => ({ ...n, truncated: false })) });
  assert.deepEqual(JSON.parse(result.stdout), { batches: [{
    noteIds: notes.map(n => n.noteId), rawChars: 96000,
    outputChars: text.length, resultChars: JSON.stringify({ content: [{ type: "text", text }] }).length,
  }] });
});

test("verify-delivery reads full-size report evidence from a pipe without echoing it", () => {
  const expected = { workspaceId, noteId, ownerAgentId: "agent-" + randomUUID() };
  const claimToken = randomUUID();
  const report = prepareReportAppend("文".repeat(128_000), 128_000, new Date(), claimToken);
  const content = "---\nowner_agent_id: " + expected.ownerAgentId + "\n---\nBrief" + report.formatted;
  const input = JSON.stringify({
    expected, claim: { claimed: true, claimToken, handoff: expected },
    settlement: { ...expected, ok: true, status: "complete", report: { ...expected, ok: true } },
    note: { ...expected, content, full: true, status: "complete" },
    wake: { ...expected, received: true, source: "intent-bridge" },
  });
  const result = spawnSync(process.execPath, [entry, "verify-delivery"], { input, encoding: "utf8" });
  assert.equal(result.status, 0, result.stderr);
  assert.deepEqual(JSON.parse(result.stdout),
    { claimed: true, settled: true, reportVerified: true, wakeReceived: true, verified: true });
});

async function fixture(t) {
  const dir = await mkdtemp(join(tmpdir(), "stdio-race-"));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const bin = join(dir, "intentd.cjs");
  await copyFile(new URL("./fixtures/intentd.cjs", import.meta.url), bin);
  await chmod(bin, 0o700);
  await writeFile(join(dir, "note.json"), JSON.stringify({
    id: noteId, workspaceId, tags: ["gemini-handoff"],
    content: "Do the task.", rev: 1, metadata: { task: { status: "not_started" } },
  }));
  const policyDir = join(dir, ".config", "intent-bridge");
  await mkdir(policyDir, { recursive: true });
  const path = join(policyDir, "config.json");
  const policy = {
    schemaVersion: 1,
    workspaceScope: { mode: "allowlist", workspaceIds: [workspaceId] },
    intentdBin: bin,
    intentdDataDir: dir,
    leaseDir: join(dir, "claims"),
  };
  await writeFile(path, JSON.stringify(policy), { mode: 0o600 });
  const env = { PATH: process.env.PATH, HOME: dir };
  return { dir, env, path, policy };
}

test("check-config accepts a symlink to an executable regular file without creating a lease", async (t) => {
  const f = await fixture(t);
  const intentdBin = join(f.dir, "intentd-link");
  await symlink(f.policy.intentdBin, intentdBin);
  await writeFile(f.path, JSON.stringify({ ...f.policy, intentdBin }));

  const result = await exec(process.execPath, [entry, "check-config"], { env: f.env });
  assert.deepEqual(JSON.parse(result.stdout), { ok: true, intentdBin, leaseDir: f.policy.leaseDir });
  await assert.rejects(stat(f.policy.leaseDir), { code: "ENOENT" });
});

async function connect(env, name) {
  const client = new Client({ name, version: "1" });
  await client.connect(new StdioClientTransport({
    command: process.execPath, args: [entry], env,
  }));
  return client;
}
function payload(reply) {
  assert.ok(!reply.isError, reply.content[0].text);
  return JSON.parse(reply.content[0].text);
}
const claimTool = { name: "claim_handoff", arguments: { noteId } };

test("stdio settles a full-size report exactly once and advertises the new budget", async (t) => {
  const f = await fixture(t);
  const client = await connect(f.env, "large-report");
  t.after(() => client.close());
  const { tools } = await client.listTools();
  const limits = tools.filter(tool => ["post_report", "settle_handoff", "append_note"].includes(tool.name))
    .map(tool => tool.inputSchema.properties.markdown.maxLength);
  assert.deepEqual(limits, [128_000, 128_000, 128_000]);
  const { claimToken } = payload(await client.callTool(claimTool));
  // Keep the single JSON argument below 128 KiB even on hosts with a per-argument limit.
  const markdown = "文".repeat(1_000).padEnd(128_000, "x");
  const request = { name: "settle_handoff", arguments: { noteId, claimToken, markdown, status: "complete" } };
  assert.equal(payload(await client.callTool(request)).status, "complete");
  assert.equal(payload(await client.callTool(request)).report.alreadyPosted, true);
  assert.equal(await readFile(join(f.dir, "append-attempts"), "utf8"), "append\n");
  assert.ok(JSON.parse(await readFile(join(f.dir, "note.json"), "utf8")).content.includes(markdown));
});

test("two shipped stdio servers share canonical policy despite a valid alternate file", { timeout: 10_000 }, async (t) => {
  const f = await fixture(t);
  const alternate = await fixture(t);
  await writeFile(alternate.path, JSON.stringify({
    ...alternate.policy,
    workspaceScope: { mode: "allowlist", workspaceIds: [] },
  }));
  const clients = [];
  try {
    clients.push(await connect(f.env, "default-policy"));
    clients.push(await connect({ ...f.env, INTENT_BRIDGE_CONFIG_PATH: alternate.path }, "stale-pointer"));
    for (const client of clients) {
      const result = payload(await client.callTool({ name: "list_handoffs", arguments: {} }));
      assert.deepEqual(result.handoffs.map((h) => [h.workspaceId, h.noteId]), [[workspaceId, noteId]]);
    }
    const replies = await Promise.all([
      clients[0].callTool({
        name: "claim_next_handoff",
        arguments: { workspaceFolder: "/demo", workspaceId },
      }),
      clients[1].callTool(claimTool),
    ]);
    const claims = replies.map(payload);
    assert.equal(claims.filter((c) => c.claimed).length, 1);
    const winner = claims.findIndex((c) => c.claimed);
    const { handoff, claimToken } = claims[winner];
    assert.equal(handoff.noteId, noteId);
    assert.equal(payload(await clients[winner].callTool({
      name: "pause_handoff", arguments: { noteId, claimToken, pauseReason: "Folder missing" },
    })).paused, true);
    const resumed = payload(await clients[winner].callTool({
      name: "resume_handoff", arguments: { noteId, previousClaimToken: claimToken, resumeReason: "Folder connected" },
    }));
    assert.equal(resumed.attempt, 2);
    assert.notEqual(resumed.claimToken, claimToken);
    assert.equal(JSON.parse(await readFile(join(f.dir, "note.json"), "utf8")).metadata.task.status, "in_progress");
    assert.equal(await readFile(join(f.dir, "writes"), "utf8"), "in_progress\n");
    const key = createHash("sha256").update(JSON.stringify([workspaceId, noteId])).digest("hex");
    const lease = JSON.parse(await readFile(join(f.policy.leaseDir, key + ".json"), "utf8"));
    assert.equal(lease.claimToken, resumed.claimToken);
    await assert.rejects(stat(alternate.policy.leaseDir), { code: "ENOENT" });
    await assert.rejects(stat(join(alternate.dir, "writes")), { code: "ENOENT" });
  } finally {
    await Promise.allSettled(clients.map((c) => c.close()));
  }
});

test("startup refuses missing, corrupt, too-open and stale legacy policy; empty scope is runnable", { timeout: 10_000 }, async (t) => {
  const f = await fixture(t);
  const launch = (env) => exec(process.execPath, [entry], { env, timeout: 3_000 });
  const alternate = join(f.dir, "alternate-policy.json");
  await writeFile(alternate, JSON.stringify(f.policy), { mode: 0o600 });
  await rm(f.path);
  await assert.rejects(launch({ ...f.env, INTENT_BRIDGE_CONFIG_PATH: alternate }),
    { stderr: /CONFIG_INVALID_OR_MISSING/ });
  await writeFile(f.path, JSON.stringify(f.policy), { mode: 0o600 });
  await assert.rejects(launch({ ...f.env, INTENT_BRIDGE_WORKSPACE_ALLOWLIST: "" }),
    { stderr: /CONFIG_LEGACY_ENV_FORBIDDEN/ });
  for (const bad of ["{", JSON.stringify({ ...f.policy, schemaVersion: 2 }),
    JSON.stringify({ ...f.policy, leaseDir: "relative" }),
    JSON.stringify({ ...f.policy, workspaceScope: { mode: "unrestricted", workspaceIds: [] } })]) {
    await writeFile(f.path, bad);
    await assert.rejects(launch(f.env), { stderr: /CONFIG_INVALID_OR_MISSING/ });
  }
  const setScope = (workspaceScope) => writeFile(f.path, JSON.stringify({ ...f.policy, workspaceScope }));
  await setScope({ mode: "allowlist", workspaceIds: [] });
  await chmod(f.path, 0o644);
  await assert.rejects(launch(f.env), { stderr: /CONFIG_INVALID_OR_MISSING/ });
  await chmod(f.path, 0o600);
  for (const [scope, total] of [[{ mode: "allowlist", workspaceIds: [] }, 0], [{ mode: "unrestricted" }, 1]]) {
    await setScope(scope);
    const client = await connect(f.env, scope.mode);
    try {
      assert.equal(payload(await client.callTool({ name: "list_handoffs", arguments: {} })).total, total);
    } finally {
      await client.close();
    }
  }
});

test("an open connector refuses calls when its shared policy is removed, broken, or changed", { timeout: 10_000 }, async (t) => {
  const f = await fixture(t);
  const client = await connect(f.env, "open-connector");
  try {
    assert.equal(payload(await client.callTool({ name: "list_handoffs", arguments: {} })).total, 1);
    for (const [contents, expected] of [
      [null, /CONFIG_INVALID_OR_MISSING/],
      ["{", /CONFIG_INVALID_OR_MISSING/],
      [JSON.stringify({ ...f.policy, workspaceScope: { mode: "allowlist", workspaceIds: [] } }),
        /CONFIG_RESTART_REQUIRED/],
    ]) {
      if (contents === null) await rm(f.path);
      else await writeFile(f.path, contents, { mode: 0o600 });
      const result = await client.callTool(claimTool);
      assert.equal(result.isError, true);
      assert.match(result.content[0].text, expected);
    }
    await assert.rejects(readFile(join(f.dir, "writes")), { code: "ENOENT" });
  } finally {
    await client.close();
  }
});

test("live owner survives two competing bridge callers; SIGKILL leaves a lock only the operator can clear", { timeout: 10_000 }, async (t) => {
  const f = await fixture(t);
  const leaseModule = new URL("../dist/leases.js", import.meta.url).href;
  const holder = spawn(process.execPath, ["--input-type=module", "-e", `
    import { LeaseFile } from ${JSON.stringify(leaseModule)};
    const file = new LeaseFile(...process.argv.slice(1));
    await file.locked(() => new Promise((resolve) => {
      console.log("locked");
      process.stdin.on("end", resolve);
      process.stdin.resume();
    }));
  `, f.policy.leaseDir, workspaceId, noteId], { stdio: ["pipe", "pipe", "inherit"] });
  const closed = once(holder, "close");
  const lines = createInterface({ input: holder.stdout });
  const lock = join(f.policy.leaseDir, createHash("sha256")
    .update(JSON.stringify([workspaceId, noteId])).digest("hex") + ".lock");
  const unlock = (...options) => exec(process.execPath, [entry, "unlock", "--note", noteId, ...options], {
    env: f.env, timeout: 3_000,
  });
  const clients = [];
  try {
    assert.equal(await Promise.race([once(lines, "line").then(([line]) => line), closed.then(() => "exited")]), "locked");
    const raw = await readFile(lock, "utf8");
    const held = JSON.parse(raw);
    assert.equal(held.pid, holder.pid);
    assert.match(held.lockId, /^[0-9a-f-]{36}$/);
    assert.ok(Number.isSafeInteger(held.acquiredAtMs));
    assert.equal((await stat(lock)).mode & 0o777, 0o600);
    clients.push(await connect(f.env, "contender-a"), await connect(f.env, "contender-b"));
    for (const reply of await Promise.all(clients.map((c) => c.callTool(claimTool)))) {
      assert.deepEqual(payload(reply), { claimed: false, reason: "busy" });
    }
    await Promise.allSettled(clients.map((c) => c.close()));
    clients.length = 0;
    await assert.rejects(unlock("--callers-stopped"), { stderr: /owner is still alive/ });
    assert.equal(await readFile(lock, "utf8"), raw);
    holder.kill("SIGKILL");
    assert.deepEqual(await closed, [null, "SIGKILL"]);

    const retry = await connect(f.env, "after-kill");
    clients.push(retry);
    assert.deepEqual(payload(await retry.callTool(claimTool)), { claimed: false, reason: "busy" });
    await retry.close();
    await assert.rejects(unlock(), { stderr: /Stop all bridge callers/ });
    assert.equal(await readFile(lock, "utf8"), raw);
    assert.equal(JSON.parse((await unlock("--callers-stopped")).stdout).unlocked, true);

    const fresh = await connect(f.env, "after-unlock");
    clients.push(fresh);
    assert.equal(payload(await fresh.callTool(claimTool)).claimed, true);
    assert.equal(await readFile(join(f.dir, "writes"), "utf8"), "in_progress\n");
  } finally {
    await Promise.allSettled(clients.map((c) => c.close()));
    if (holder.exitCode === null && holder.signalCode === null) holder.kill("SIGKILL");
    await closed;
    lines.close();
  }
});

test("quiesced CLI recovery requires explicit attestations before a marker-free report can be retried", { timeout: 10_000 }, async (t) => {
  const f = await fixture(t);
  const drop = join(f.dir, "drop-append");
  const log = join(f.dir, "append-attempts");
  const note = () => readFile(join(f.dir, "note.json"), "utf8").then(JSON.parse);
  await writeFile(drop, "");
  const first = await connect(f.env, "pre-rollback");
  let input;
  try {
    const { claimToken } = payload(await first.callTool(claimTool));
    assert.equal(typeof claimToken, "string");
    input = { noteId, claimToken, markdown: "Verified.", status: "complete" };
    const result = await first.callTool({ name: "settle_handoff", arguments: input });
    assert.equal(result.isError, true);
    assert.match(result.content[0].text, /report_outcome_uncertain/);
  } finally {
    await first.close();
  }
  const reconcile = (...flags) => exec(process.execPath, [entry, "reconcile", "--note", noteId, ...flags], {
    env: f.env, timeout: 3_000,
  });
  await assert.rejects(reconcile("--daemon-restarted"), { stderr: /Stop all bridge callers/ });
  await assert.rejects(reconcile("--callers-stopped"), { stderr: /report_outcome_uncertain/ });
  assert.equal((await note()).metadata.task.status, "in_progress");
  assert.equal((await note()).content, "Do the task.");
  assert.equal(await readFile(log, "utf8"), "append\n");
  await rm(drop); // No old RPC survives this fixture's simulated daemon restart.
  assert.equal(JSON.parse((await reconcile("--callers-stopped", "--daemon-restarted")).stdout).outcome, "daemon_restarted");
  const resumed = await connect(f.env, "restarted-writer");
  try {
    assert.equal(payload(await resumed.callTool({ name: "settle_handoff", arguments: input })).status, "complete");
  } finally {
    await resumed.close();
  }
  assert.equal(await readFile(log, "utf8"), "append\nappend\n");
  assert.equal((await note()).content.split("Verified.").length - 1, 1);
  assert.equal(await readFile(join(f.dir, "writes"), "utf8"), "in_progress\ncomplete\n");
});

test("cutover: CLI confirmation is one-shot and cannot clear an unsettled write", { timeout: 10_000 }, async (t) => {
  const f = await fixture(t);
  const notePath = join(f.dir, "note.json");
  const key = createHash("sha256").update(JSON.stringify([workspaceId, noteId])).digest("hex");
  const leasePath = join(f.policy.leaseDir, key + ".json");
  const token = "11111111-1111-4111-8111-111111111111";
  const legacy = {
    noteId, workspaceId, claimToken: token, claimedRev: 2, status: "ready",
    claimedAt: new Date().toISOString(), leaseExpiresAt: new Date(Date.now() + 60_000).toISOString(),
  };
  const record = { ...legacy, schemaVersion: 2, attempt: 1, legacyV1: true, phase: "active",
    notification: { status: "ready" }, reportState: { state: "none" } };
  const note = JSON.parse(await readFile(notePath, "utf8"));
  note.content += `\n\n<!-- intent-bridge-claim: ${token} -->\n`;
  note.rev = 4;
  const writeStatus = async (status) => {
    note.metadata.task.status = status;
    await writeFile(notePath, JSON.stringify(note));
  };
  const confirm = (...options) => exec(process.execPath, [
    entry, "reconcile", "--note", noteId, "--callers-stopped", "--confirm-legacy-settled", ...options,
  ], { env: f.env, timeout: 3_000 });
  await mkdir(f.policy.leaseDir);
  await writeStatus("complete");
  const pending = { ...record, finishPending: { status: "complete", expectedRev: 4 } };
  await writeFile(leasePath, JSON.stringify(pending));
  await assert.rejects(confirm(), { stderr: /status_outcome_uncertain/ });
  assert.deepEqual(JSON.parse(await readFile(leasePath, "utf8")), pending);
  const appending = { ...record, reportState: { state: "appending_uncertain", sha256: "a".repeat(64) } };
  await writeFile(leasePath, JSON.stringify(appending));
  await assert.rejects(confirm(), { stderr: /report_outcome_uncertain/ });
  assert.deepEqual(JSON.parse(await readFile(leasePath, "utf8")), appending);
  await writeFile(leasePath, JSON.stringify({ ...legacy, status: "sending" }));
  await assert.rejects(confirm(), { stderr: /legacy_v1_terminal_notify_unproven/ });
  await writeFile(leasePath, JSON.stringify(legacy));
  await writeStatus("cancelled");
  await assert.rejects(confirm(), { stderr: /legacy_v1_terminal_notify_unproven/ });
  assert.deepEqual(JSON.parse(await readFile(leasePath, "utf8")), legacy);
  await writeStatus("blocked");
  assert.equal(JSON.parse((await confirm()).stdout).outcome, "legacy_settled_confirmed");
  const settled = JSON.parse(await readFile(leasePath, "utf8"));
  assert.equal(settled.phase, "settled_blocked");
  assert.equal(settled.settledRev, 4);
  await assert.rejects(confirm(), { stderr: /legacy_v1_terminal_notify_unproven/ });
  assert.deepEqual(JSON.parse(await readFile(leasePath, "utf8")), settled);
  await assert.rejects(readFile(join(f.dir, "writes")), { code: "ENOENT" });
});
