import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { chmod, mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { promisify } from "node:util";

const [bridge, swift] = process.argv.slice(2).map((path) => resolve(path));
assert.ok(bridge && swift, "Pass the built Wave 1 bridge package root and the Swift parity reader");
const require = createRequire(join(bridge, "package.json"));
const { Client } = require("@modelcontextprotocol/sdk/client/index.js");
const { StdioClientTransport } = require("@modelcontextprotocol/sdk/client/stdio.js");
const { loadConfig } = await import(pathToFileURL(join(bridge, "dist/config.js")).href);
const exec = promisify(execFile);
const home = await mkdtemp(join(tmpdir(), "dispatcher-parity-"));
const policyDir = join(home, ".config", "intent-bridge");
const policyPath = join(policyDir, "config.json");
const plainEnv = { PATH: process.env.PATH, HOME: home };
const stale = { ...plainEnv, INTENT_BRIDGE_WORKSPACE_ALLOWLIST: "" };
const poisoned = {
  ...plainEnv, INTENTD_BIN: join(home, "wrong-cli"), INTENTD_DATA_DIR: join(home, "wrong-data"),
  INTENT_BRIDGE_CONFIG_PATH: join(home, "old-config.json"),
};
const bindings = {
  intentdBin: fileURLToPath(new URL("./fixture-intentd.sh", import.meta.url)),
  intentdDataDir: join(home, "data & fixture"),
  leaseDir: join(home, "lease & records"),
};
const entry = join(bridge, "dist/index.js");
const ordered = (rows) => rows.map(({ workspaceId, noteId, rev, status, workspaceFolder }) =>
  ({ workspaceId, noteId, rev, status, workspaceFolder }))
  .sort((a, b) => a.noteId.localeCompare(b.noteId));

async function start(name, env) {
  const client = new Client({ name, version: "1" });
  try {
    await client.connect(new StdioClientTransport({ command: process.execPath, args: [entry], env }));
  } catch (error) {
    await client.close();
    throw error;
  }
  return client;
}

async function list(client, filter) {
  const reply = await client.callTool({ name: "list_handoffs", arguments: { filter } });
  assert.equal(reply.isError ?? false, false, reply.content[0].text);
  return ordered(JSON.parse(reply.content[0].text).handoffs);
}

try {
  await mkdir(policyDir, { recursive: true });
  const policy = { schemaVersion: 1, ...bindings };
  await writeFile(poisoned.INTENT_BRIDGE_CONFIG_PATH, JSON.stringify({
    ...policy, workspaceScope: { mode: "unrestricted" }, intentdBin: poisoned.INTENTD_BIN,
  }), { mode: 0o600 });
  await writeFile(policyPath, "", { mode: 0o600 });
  await chmod(policyPath, 0o600);
  for (const [scope, notes] of [
    [{ mode: "allowlist", workspaceIds: ["allowed"] }, ["pick"]],
    [{ mode: "allowlist", workspaceIds: [] }, []],
    [{ mode: "unrestricted" }, ["other", "pick"]],
  ]) {
    await writeFile(policyPath, JSON.stringify({ ...policy, workspaceScope: scope }));
    const clients = [];
    try {
      for (const [name, env] of [["hub-like-backend", plainEnv], ["direct-like", poisoned]]) {
        clients.push(await start(name, env));
        const resolved = loadConfig(env, home);
        for (const key of Object.keys(bindings)) assert.equal(resolved[key], bindings[key]);
      }
      const swiftView = JSON.parse((await exec(swift, [], { env: plainEnv, timeout: 5_000 })).stdout);
      for (const key of Object.keys(bindings)) assert.equal(swiftView[key], bindings[key]);
      assert.deepEqual(ordered(swiftView.claimable).map((note) => note.noteId), notes);
      for (const client of clients) {
        assert.deepEqual(await list(client, "all"), ordered(swiftView.visible));
        assert.deepEqual(await list(client, "claimable"), ordered(swiftView.claimable));
      }
      if (scope.workspaceIds?.length) {
        const log = join(home, "rpc.log");
        const previous = await readFile(log);
        for (const [contents, error] of [
          [JSON.stringify({ ...policy, workspaceScope: { mode: "allowlist", workspaceIds: [] } }), "CONFIG_RESTART_REQUIRED"],
          [JSON.stringify({ ...policy, workspaceScope: scope, leaseDir: join(home, "changed-lease") }), "CONFIG_RESTART_REQUIRED"],
          ["not JSON", "CONFIG_INVALID_OR_MISSING"],
        ]) {
          await writeFile(policyPath, contents);
          for (const client of clients) {
            const reply = await client.callTool({ name: "list_handoffs", arguments: {} });
            assert.ok(reply.isError && reply.content[0].text.includes(error), JSON.stringify(reply));
          }
          assert.deepEqual(await readFile(log), previous);
        }
      }
    } finally {
      await Promise.all(clients.map((client) => client.close()));
    }
  }
  const rpcLog = join(home, "rpc.log");
  const before = await readFile(rpcLog);
  for (const [bin, args] of [[process.execPath, [entry]], [swift, []]]) {
    await assert.rejects(exec(bin, args, { env: stale, timeout: 5_000 }), (err) =>
      err.code === 1 && err.stderr.includes("CONFIG_LEGACY_ENV_FORBIDDEN"));
  }
  assert.deepEqual(await readFile(rpcLog), before);
  console.log("Paired policy: 3 scopes, 3 resolver routes, stale startup refused before RPC.");
} finally {
  await rm(home, { force: true, recursive: true });
}
