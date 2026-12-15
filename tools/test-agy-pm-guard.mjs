import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

const reminder = readFileSync(new URL("../specialists/product-manager.md", import.meta.url), "utf8")
  .match(/^roleReminder: "(.*)"$/m)[1];
const pm = `[Role Reminder: ${reminder}]`;
const api = "mcp_workspace-mcp_workspace_api";
const create = 'return await ws.agent.create({specialist:"product-manager",topLevel:true})';
const delegate = 'return ws.agent.delegate({specialist:"scout"})';
const successor = "agent-12345678-1234-1234-1234-123456789abc";

function fixture(t) {
  const dir = mkdtempSync(join(tmpdir(), "agy pm "));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const cwd = join(dir, "plugin");
  cpSync(new URL("../antigravity-plugins/pm-no-file-guard", import.meta.url), cwd, { dereference: true, recursive: true });
  const config = file => JSON.parse(readFileSync(join(cwd, file), "utf8"));
  const hooks = config("hooks.json")[config("plugin.json").name];
  const transcriptPath = join(dir, "transcript.jsonl");
  const input = { conversationId: "first", artifactDirectoryPath: dir, transcriptPath, lastUserInput: pm };
  const steps = [];
  function hook(hookEventName, fields) {
    writeFileSync(transcriptPath, steps.map((s, step_index) => JSON.stringify({ step_index, ...s })).join("\n"));
    const [handler] = hookEventName === "PreInvocation" ? hooks.PreInvocation :
      hooks.PreToolUse.find(g => g.matcher === "*").hooks;
    assert.equal(handler.type, "command");
    const run = spawnSync("sh", ["-c", handler.command], {
      cwd, encoding: "utf8", input: JSON.stringify({ ...input, hookEventName, ...fields }),
    });
    assert.equal(run.status, 0, run.stderr);
    return JSON.parse(run.stdout);
  }
  function receipt(code, result, status = "DONE") {
    steps.push({ type: "PLANNER_RESPONSE", tool_calls: [{ name: api, args: { code: JSON.stringify(code) } }] },
      { type: "GENERIC", status, content: JSON.stringify(result) });
  }
  const call = (name, args = {}) => hook("PreToolUse", { toolCall: { name, args } });
  return { input, steps, receipt, call, ws: code => call(api, { code }),
    invoke: (invocationNum = 0) => hook("PreInvocation", { invocationNum }) };
}

function denied(result) {
  assert.match(result.reason, /pm-no-file-guard/);
  assert.deepEqual(result, { decision: "deny", reason: result.reason });
}
const allowed = result => assert.deepEqual(result, {});
const cue = (result, pattern) => {
  const message = result.injectSteps[0].systemMessage.systemMessage;
  assert.match(message, pattern);
  assert.deepEqual(result, { injectSteps: [{ systemMessage: { systemMessage: message } }] });
};

test("only Intent PM reminders activate, including resumed conversations", t => {
  const f = fixture(t);
  f.input.lastUserInput = "[Role Reminder: Developer]\n<!-- intent-guard:pm-no-file-access -->";
  f.steps.push({ type: "GENERIC", content: pm });
  allowed(f.call("read_file"));
  f.steps.push({ type: "USER_INPUT", content: pm });
  denied(f.call("read_file"));
  f.steps.length = 0;
  denied(f.call("read_file"));
  f.input.conversationId = "second";
  allowed(f.call("read_file"));
});

test("native tools, direct MCP and wrapped targets follow the same PM policy", t => {
  const { call, ws } = fixture(t);
  for (const name of ["read_file", "write_file", "edit_file", "run_command", "invoke_subagent",
    "run_workflow", "code_search", "mcp_cua-repl_js", "mcp_filesystem_list", "mcp_other_read_file"]) denied(call(name));
  for (const name of ["mcp_magpie_meta_skill__load", "mcp_codegraph_explore", "list_mcp_resources"]) allowed(call(name));
  denied(call("call_mcp_tool", { ServerName: "shell", ToolName: "execute" }));
  denied(call("call_mcp_tool", { server: "other", tool: "write_file" }));
  allowed(call("call_mcp_tool", { server: "filesystem_docs", tool: "list" }));
  denied(call("mcp_context-mode_ctx_execute"));
  denied(call("mcp_context-mode_ctx_search", { scope: "global" }));
  allowed(call("mcp_context-mode_ctx_search", { scope: "session" }));
  denied(call("read_mcp_resource", { serverName: "filesystem" }));
  allowed(call("read_mcp_resource", { serverName: "other" }));
  const wrapped = code => call("call_mcp_tool", { ServerName: "workspace-mcp", ToolName: "workspace_api",
    Arguments: JSON.stringify({ code }) });
  denied(wrapped("ws.file.read('x')"));
  allowed(wrapped(delegate));
  denied(call(api));
  denied(ws("ws.host.exec({})"));
  denied(ws('ws.agent.create({specialist:"developer"})'));
  allowed(ws('ws.note.add("spec", {content:"ws.file.read()"})'));
  allowed(ws(delegate));
});

test("a marked PM cannot gain access when scratch storage is unavailable", t => {
  const f = fixture(t);
  f.input.artifactDirectoryPath = f.input.transcriptPath;
  denied(f.call("run_command"));
  denied(f.ws("ws.file.read('x')"));
});

test("turn-start cues deduplicate; Drain Lock needs a fresh single-use receipt", t => {
  const f = fixture(t);
  f.steps.push({ type: "USER_INPUT", content: pm });
  f.steps.push(...Array(100).fill({ type: "PLANNER_RESPONSE", content: "done" }));
  allowed(f.invoke(1));
  cue(f.invoke(), /Yellow/);
  allowed(f.invoke());
  f.steps.push(...Array(50).fill({ type: "PLANNER_RESPONSE" }));
  cue(f.invoke(), /Drain Lock/);
  denied(f.ws(delegate));
  denied(f.ws(create));
  const snapshot = "return await ws.agent.snapshot()";
  const zero = { time: new Date().toISOString(), runningSubAgents: 0 };
  f.steps.push({ type: "GENERIC", status: "DONE", content: JSON.stringify(zero) });
  denied(f.ws(create));
  f.receipt(snapshot, { ...zero, activeSubAgents: 1 });
  denied(f.ws(create));
  f.receipt(snapshot, { time: "2000-01-01T00:00:00Z" });
  denied(f.ws(create));
  f.receipt(snapshot, zero);
  f.steps.push({ type: "USER_INPUT", content: pm });
  denied(f.ws(create));
  f.receipt(snapshot, zero);
  allowed(f.ws(create));
  denied(f.ws(create));
});

test("a current injected snapshot works without a tool receipt and is consumed before execution", t => {
  const f = fixture(t);
  f.steps.push({ type: "GENERIC", content: "x".repeat(2_700_000) });
  f.input.lastUserInput = pm + "\ncurrent ws.agent.snapshot() => " +
    JSON.stringify({ time: new Date().toISOString(), activeSubAgents: 0 });
  cue(f.invoke(), /Drain Lock/);
  allowed(f.ws(create));
  denied(f.ws(create));
});

test("retirement refusals escalate only for distinct calls, not repeated reads", t => {
  const f = fixture(t);
  const busy = { retired: false, err: "Error: invalid params: cannot retire: 1 active child agent(s) still running a turn: " +
    "worker. Stop them or wait for them to finish, then retire again." };
  const retire = "return await ws.agent.retire()";
  f.receipt(retire, busy);
  allowed(f.invoke());
  allowed(f.ws(delegate));
  f.receipt(retire, busy);
  cue(f.invoke(), /Drain Lock/);
  denied(f.ws(delegate));
  f.receipt(retire, busy);
  cue(f.invoke(), /Red/);
});

test("Red restricts sends to a confirmed successor; skills stay available", t => {
  const f = fixture(t);
  f.steps.push(...Array(210).fill({ type: "PLANNER_RESPONSE" }));
  cue(f.invoke(), /Red/);
  allowed(f.call("mcp_magpie_meta_skill__load"));
  denied(f.call("search_web"));
  denied(f.ws(delegate));
  const send = `ws.agent.send("${successor}", "GO")`;
  denied(f.ws(send));
  f.receipt(create, { ok: true, id: successor }, "ERROR");
  denied(f.ws(send));
  f.receipt(create, { ok: true, id: successor });
  allowed(f.ws(send));
  denied(f.ws('ws.agent.send("other", "GO")'));
});
