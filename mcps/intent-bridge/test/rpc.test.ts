import test from "node:test";
import { ChildProcess } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import assert from "node:assert/strict";
import { loadConfig as loadPolicy } from "../src/config.js";
import { loadConfig, policyFixture } from "./config.js";
import {
  ALLOWED_RPC_METHODS,
  DisallowedRpcMethodError,
  IntentdCliClient,
  IntentdPreSpawnError,
  IntentdRpcError,
  IntentdUnavailableError,
  assertAllowedRpcMethod,
  buildSanitizedChildEnv,
  type ExecFileFn,
} from "../src/rpc.js";

test("allowlist allows exact 8 methods and blocks destructive or credential methods", () => {
  assert.equal(ALLOWED_RPC_METHODS.length, 8);
  for (const method of ALLOWED_RPC_METHODS) {
    assert.doesNotThrow(() => assertAllowedRpcMethod(method));
  }

  const forbidden = [
    "note.delete",
    "note.setContent",
    "note.update",
    "note.edit",
    "note.editLines",
    "note.create",
    "note.updateMetadata",
    "workspace.delete",
    "workspace.export.start",
    "settings.list",
    "settings.get",
    "settings.update",
    "secrets.get",
    "host.exec",
    "script.start",
    "terminal.readOutput",
    "file.read",
    "browser.exec",
    "agent.sendMessage",
    "agent.create",
    "agent.delete",
    "pairing.getInfo",
    "mcp.callTool",
  ];
  for (const method of forbidden) {
    assert.throws(
      () => assertAllowedRpcMethod(method),
      (err: unknown) => err instanceof DisallowedRpcMethodError,
    );
  }
});

test("buildSanitizedChildEnv strips unrelated and secret env vars", () => {
  const dirtyEnv: NodeJS.ProcessEnv = {
    PATH: "/opt/homebrew/bin:/usr/bin",
    HOME: "/tmp/test-home",
    USER: "tester",
    LOGNAME: "tester",
    TMPDIR: "/tmp",
    GOOGLE_API_KEY: "secret-google-key",
    GEMINI_API_KEY: "secret-gemini-key",
    GITHUB_TOKEN: "secret-gh-token",
    ANTIGRAVITY_TOKEN: "secret-agy-token",
    AWS_SECRET_ACCESS_KEY: "secret-aws",
    INTENTD_DATA_DIR: "/ignored/unless/explicit",
  };

  const clean = buildSanitizedChildEnv(dirtyEnv, "/custom/intentd-data");
  assert.equal(clean.PATH, "/opt/homebrew/bin:/usr/bin");
  assert.equal(clean.HOME, "/tmp/test-home");
  assert.equal(clean.USER, "tester");
  assert.equal(clean.INTENTD_DATA_DIR, "/custom/intentd-data");
  assert.equal("GOOGLE_API_KEY" in clean, false);
  assert.equal("GEMINI_API_KEY" in clean, false);
  assert.equal("GITHUB_TOKEN" in clean, false);
  assert.equal("ANTIGRAVITY_TOKEN" in clean, false);
  assert.equal("AWS_SECRET_ACCESS_KEY" in clean, false);

  const withoutDataDir = buildSanitizedChildEnv(dirtyEnv, undefined);
  assert.equal("INTENTD_DATA_DIR" in withoutDataDir, false);
});

test("standalone approved reads respect a smaller connector limit without raising receipt limits", () => {
  const home = policyFixture();
  assert.equal(loadPolicy({}, home).maxOutputChars, 48_000);
  assert.equal(loadPolicy({}, home).maxBatchOutputChars, 480_000);
  assert.equal(loadPolicy({ INTENT_BRIDGE_MAX_OUTPUT_CHARS: "42000" }, home).maxBatchOutputChars, 42_000);
  assert.equal(loadPolicy({ INTENT_BRIDGE_MAX_OUTPUT_CHARS: "999999" }, home).maxBatchOutputChars, 480_000);
});

test("config.json binds policy, including empty scope, and ignores legacy binding overrides", () => {
  const home = policyFixture({
    intentdBin: "/custom/bin/intentd",
    intentdDataDir: "/custom/data",
    leaseDir: "/custom/claims",
    workspaceScope: { mode: "allowlist", workspaceIds: ["ws-1", "ws-2", "ws-1"] },
  });
  const cfg = loadPolicy({
    INTENTD_BIN: "/ignored/bin",
    INTENTD_DATA_DIR: "/ignored/data",
    INTENT_BRIDGE_STATE_DIR: "/ignored/claims",
    INTENT_BRIDGE_TIMEOUT_MS: "999999",
    INTENT_BRIDGE_LEASE_TTL_MS: "86400000",
    INTENT_BRIDGE_MAX_OUTPUT_CHARS: "200000",
  }, home);
  assert.equal(cfg.intentdBin, "/custom/bin/intentd");
  assert.equal(cfg.intentdDataDir, "/custom/data");
  assert.equal(cfg.leaseDir, "/custom/claims");
  assert.deepEqual([...(cfg.workspaceAllowlist ?? [])], ["ws-1", "ws-2"]);
  assert.equal(cfg.timeoutMs, 15_000);
  assert.equal(cfg.leaseTtlMs, 45 * 60_000);
  assert.equal(cfg.maxOutputChars, 48_000);
  assert.deepEqual(loadConfig({ workspaceScope: { mode: "allowlist", workspaceIds: [] } }).workspaceAllowlist, new Set());
  const def = loadConfig();
  assert.equal(def.intentdBin, "/Applications/Intent.app/Contents/Resources/intentd/intentd");
  assert.equal(def.intentdDataDir, undefined);
  assert.equal(def.workspaceAllowlist, null);
});

test("IntentdCliClient invokes execFile with shell:false and sanitized env", async () => {
  let capturedFile = "";
  let capturedArgs: readonly string[] = [];
  let capturedOptions: Record<string, unknown> = {};

  const mockExec: ExecFileFn = (file, args, options, callback) => {
    capturedFile = file;
    capturedArgs = args;
    capturedOptions = options as unknown as Record<string, unknown>;
    callback(null, JSON.stringify({ workspaces: [], nextToken: null }), "");
  };

  const client = new IntentdCliClient(
    loadConfig({
      intentdBin: "/mock/intentd",
      intentdDataDir: "/mock/data",
    }),
    mockExec,
    {
      PATH: "/usr/bin",
      HOME: "/tmp/home",
      SECRET_SHOULD_NOT_LEAK: "nope",
    },
  );

  const res = await client.call<{ workspaces: unknown[] }>("workspace.list", {
    limit: 50,
  });
  assert.deepEqual(res, { workspaces: [], nextToken: null });
  assert.equal(capturedFile, "/mock/intentd");
  assert.deepEqual(capturedArgs, [
    "call",
    "workspace.list",
    "--params",
    '{"limit":50}',
  ]);
  assert.equal(capturedOptions.shell, false);
  const childEnv = capturedOptions.env as Record<string, string>;
  assert.equal(childEnv.INTENTD_DATA_DIR, "/mock/data");
  assert.equal("SECRET_SHOULD_NOT_LEAK" in childEnv, false);
});

test("IntentdCliClient rejects disallowed methods before spawning", async () => {
  let called = false;
  const mockExec: ExecFileFn = (_file, _args, _options, callback) => {
    called = true;
    callback(null, "{}", "");
  };

  const client = new IntentdCliClient(loadConfig({}), mockExec, {});
  await assert.rejects(
    // @ts-expect-error runtime guard test against disallowed RPC name
    () => client.call("note.delete", { workspaceId: "ws-1", noteId: "n-1" }),
    (err: unknown) => err instanceof DisallowedRpcMethodError,
  );
  assert.equal(called, false);
});

test("IntentdCliClient parses JSON-RPC errors from stderr", async () => {
  const mockExec: ExecFileFn = (_file, _args, _options, callback) => {
    const err = Object.assign(new Error("Command failed"), { code: 1 });
    callback(
      err,
      "",
      '{\n  "code": -32603,\n  "message": "Note is not a task. Use markAsTask() first."\n}\nerror: rpc error\n',
    );
  };

  const client = new IntentdCliClient(loadConfig({}), mockExec, {});
  await assert.rejects(
    () =>
      client.call("task.updateNoteStatus", {
        workspaceId: "ws-1",
        noteId: "n-1",
        status: "in_progress",
      }),
    (err: unknown) =>
      err instanceof IntentdRpcError &&
      err.code === -32603 &&
      err.rpcMessage.includes("Note is not a task"),
  );
});

test("IntentdCliClient reports IntentdUnavailableError on daemon down, ENOENT, and timeout", async () => {
  const downExec: ExecFileFn = (_file, _args, _options, callback) => {
    const err = Object.assign(new Error("Command failed"), { code: 1 });
    callback(
      err,
      "",
      "error: cannot connect to daemon at /tmp/intentd/intentd.sock: No such file or directory (os error 2)\n",
    );
  };
  const downClient = new IntentdCliClient(loadConfig({}), downExec, {});
  await assert.rejects(
    () => downClient.call("workspace.list"),
    (err: unknown) =>
      err instanceof IntentdUnavailableError &&
      err.message.includes("cannot connect") &&
      err.message.includes("Intent"),
  );

  const missingBinExec: ExecFileFn = (_file, _args, _options, callback) => {
    const err = Object.assign(new Error("spawn ENOENT"), { code: "ENOENT" });
    callback(err, "", "");
  };
  const missingBinClient = new IntentdCliClient(loadConfig({}), missingBinExec, {});
  await assert.rejects(
    () => missingBinClient.call("workspace.list"),
    (err: unknown) =>
      err instanceof IntentdUnavailableError && err.message.includes("INTENTD_BIN"),
  );

  const timeoutExec: ExecFileFn = (_file, _args, _options, callback) => {
    const err = Object.assign(new Error("timed out"), {
      killed: true,
      signal: "SIGTERM",
    });
    callback(err, "", "");
  };
  const timeoutClient = new IntentdCliClient(loadConfig({}), timeoutExec, {});
  await assert.rejects(
    () => timeoutClient.call("workspace.list"),
    (err: unknown) =>
      err instanceof IntentdUnavailableError && err.message.includes("timed out"),
  );
});

test("pre-spawn: real absent executable is definite no-submission", async (t) => {
  const dir = await mkdtemp(join(tmpdir(), "bridge-pre-spawn-"));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const client = new IntentdCliClient(loadConfig({ intentdBin: join(dir, "missing") }));
  await assert.rejects(client.call("workspace.list"), err =>
    err instanceof IntentdPreSpawnError && err.definiteNoSubmission);
});

test("synchronous E2BIG is a definite refusal, not an ambiguous append", async () => {
  const client = new IntentdCliClient(loadConfig({}), () => {
    throw Object.assign(Error("spawn E2BIG"), { code: "E2BIG", syscall: "spawn" });
  });
  await assert.rejects(client.call("note.add", { content: "private" }), err =>
    err instanceof IntentdPreSpawnError && /E2BIG/.test(err.message) && !err.message.includes("private"));
});

test("pre-spawn: only the clean uv_spawn signature is definite", async () => {
  for (const code of ["ENOENT", "ENOTDIR", "ENOEXEC", "EACCES", "E2BIG"]) {
    const client = new IntentdCliClient(loadConfig({}), (_file, _args, _opts, callback) =>
      callback(Object.assign(Error("spawn failed"), { code, syscall: "spawn /fixture" }), "", ""));
    await assert.rejects(client.call("workspace.list"), IntentdPreSpawnError);
  }
  const rpcRefusal = '{"code":-32601,"message":"not submitted"}';
  const outcomes = [
    { syscall: "read" },
    { spawned: true },
    { killed: true },
    { signal: "SIGKILL" },
    { stdout: "{}" },
    { stderr: " " },
    { code: "ERR_CHILD_PROCESS_STDIO_MAXBUFFER", stderr: rpcRefusal },
    { code: 2 },
    { code: 2, signal: "SIGKILL", stderr: rpcRefusal },
    { spawnEvent: true },
    { spawnEvent: true, code: "E2BIG" },
  ];
  for (const { stdout = "", stderr = "", spawnEvent, ...details } of outcomes) {
    const client = new IntentdCliClient(loadConfig({}), (_file, _args, _opts, callback) => {
      const child = new ChildProcess();
      queueMicrotask(() => {
        if (spawnEvent) child.emit("spawn");
        callback(Object.assign(Error("transport failed"), { code: "ENOENT", ...details }), stdout, stderr);
      });
      return child;
    });
    await assert.rejects(client.call("workspace.list"), err =>
      err instanceof Error && !(err instanceof IntentdPreSpawnError || err instanceof IntentdRpcError));
  }
});
