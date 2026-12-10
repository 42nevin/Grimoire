import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, parse, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const dir = process.argv[2];
const markers = JSON.parse(readFileSync(0, "utf8"));
const extensions = [];
for (const file of readdirSync(dir).filter((file) => file.endsWith(".ts")).sort()) {
  const { default: install } = await import(pathToFileURL(join(dir, file)));
  if (typeof install !== "function") throw new Error(`${file} has no default Pi extension function`);
  extensions.push({ file, install });
}

async function mockPiSession(install, marker) {
  const events = new Map();
  let activeTools = ["read", "write", "edit", "bash", "workspace_api", "mcp",
    "mcp__workspace_mcp__workspace_api", "mcp__magpie__meta_skill__load"];
  await install({
    on(event, handler) {
      if (!events.has(event)) events.set(event, []);
      events.get(event).push(handler);
    },
    getActiveTools: () => activeTools,
    setActiveTools: (tools) => { activeTools = tools; },
  });
  const cwd = parse(resolve(tmpdir())).root; // Model a checkout outside the allowed temp tree.
  const ctx = { cwd, getSystemPrompt: () => "", sessionManager: { getBranch: () => [] } };
  for (const handler of events.get("session_start") ?? []) await handler({}, ctx);
  const prompt = { prompt: marker, messageType: "user", systemPrompt: "" };
  for (const handler of events.get("before_agent_start") ?? []) await handler(prompt, ctx);
  const call = async (toolName, input) => {
    for (const handler of events.get("tool_call") ?? []) {
      const result = await handler({ toolName, input }, ctx);
      if (result?.block === true) return result;
    }
  };
  const emit = async (name, event) => {
    const results = [];
    for (const handler of events.get(name) ?? []) {
      const result = await handler(event, ctx);
      if (result !== undefined) results.push(result);
    }
    return results;
  };
  return { call, activeTools, emit };
}

const PM_MARKER = "<!-- intent-guard:pm-no-file-access -->";
const TEAM_ROLES = [
  "spec-writer", "sherlock", "implementor", "test-runner",
  "desktop-operator", "qa-reviewer", "scout",
];

async function probePm(file, install) {
  const { call: pm, activeTools } = await mockPiSession(install, PM_MARKER);
  const { call: unmarked } = await mockPiSession(install, "");
  const check = async (session, label, toolName, input, expected) => {
    const result = await session(toolName, input);
    if (expected !== Boolean(result)) {
      throw new Error(`${file}: ${label} expected ${expected ? "blocked" : "allowed"}`);
    }
    return result;
  };
  const invalid = {
    "delegate developer": 'ws.agent.delegate({taskNoteId: "task", specialist: "developer"})',
    "create verifier": 'ws.agent.create({specialist: "verifier"})',
    "create unknown role": 'ws.agent.create({specialist: "other"})',
    "non-top-level PM": 'ws.agent.create({specialist: "product-manager"})',
    "string topLevel": 'ws.agent.create({specialist: "product-manager", topLevel: "true"})',
    "delegate PM": 'ws.agent.delegate({specialist: "product-manager", topLevel: true})',
    "missing specialist": 'ws.agent.delegate({taskNoteId: "task"})',
    "computed specialist value": 'ws.agent.delegate({specialist: "imple" + "mentor"})',
    "computed specialist key": 'ws.agent.create({["specialist"]: "implementor"})',
    "spread after specialist": 'ws.agent.create({specialist: "implementor", ...opts})',
    "duplicate specialist": 'ws.agent.create({specialist: "implementor", specialist: "verifier"})',
    "nonliteral dispatch options": 'const opts = {specialist: "implementor"}; ws.agent.create(opts)',
    "aliased dispatch": 'const agent = ws.agent; agent.create({specialist: "verifier"})',
    "parenthesized workspace alias": 'const api = (ws); api.agent.create({specialist: "verifier"})',
    "computed method": 'ws.agent["create"]({specialist: "verifier"})',
    "optional method": 'ws.agent?.create({specialist: "verifier"})',
    "escaped namespace": String.raw`ws.\u0061gent.create({specialist: "verifier"})`,
    "batch missing per-task role and default": 'ws.agent.delegate({tasks: [{specialist: "scout"}, "task"]})',
    "batch invalid override": 'ws.agent.delegate({specialist: "implementor", tasks: [{specialist: "verifier"}]})',
    "batch dynamic entry": 'ws.agent.delegate({specialist: "implementor", tasks: [item]})',
    "batch empty entry": 'ws.agent.delegate({specialist: "implementor", tasks: [, "task"]})',
    "mixed calls": 'ws.agent.create({specialist: "scout"}); ws.agent.create({specialist: "verifier"})',
    "ambiguous regular expression": '/"/; ws.agent.create({specialist: "verifier"}); /"/',
    "template expression dispatch": 'return `text ${ws.agent.create({specialist: "verifier"})}`',
  };
  for (const [label, code] of Object.entries(invalid)) {
    const result = await check(pm, label, "workspace_api", { code }, true);
    if (!TEAM_ROLES.every((role) => result.reason?.includes(role))) {
      throw new Error(`${file}: ${label} block reason did not list the team roles`);
    }
  }
  const valid = {
    "delegate implementor": 'return await ws.agent.delegate({taskNoteId: id, specialist: "implementor"})',
    "commented direct dispatch": 'ws.agent./* comment */create({name, specialist: "scout"})',
    "top-level PM": "ws.agent.create({name: label, 'specialist': 'product-manager', topLevel: true,})",
    "batch per-task specialists": 'ws.agent.delegate({tasks: [{taskNoteId: a, specialist: "scout"}, {taskNoteId: b, specialist: "sherlock"}]})',
    "batch default and override": 'ws.agent.delegate({tasks: ["a", {taskNoteId: b}, {taskNoteId: "c", specialist: "test-runner"},], specialist: "implementor"})',
    "parallel team calls": 'Promise.all([ws.agent.create({specialist: "qa-reviewer", instructions: "use commas, braces } and )"}), ws.agent.delegate({specialist: "desktop-operator"})])',
    "non-dispatch with prose and comments": '/* ws.agent.create({specialist: "verifier"}) */ return ws.agent.send(id, `ws.agent.delegate: ${name}`)',
    "workspace MCP route": 'ws.mcp.listTools()',
    "ordinary workspace commit": 'ws.git.commit(message, {files, userRequested: true})',
  };
  for (const [label, code] of Object.entries(valid)) {
    await check(pm, label, "workspace_api", { code }, false);
  }
  for (const toolName of ["mcp", "mcp__magpie__meta_skill__load", "mcp__magpie__workspace_api"]) {
    await check(pm, `native ${toolName}`, toolName, { tool: "meta_skill__load" }, true);
    await check(unmarked, `unmarked ${toolName}`, toolName, { tool: "meta_skill__load" }, false);
  }
  if (!activeTools.includes("mcp__workspace_mcp__workspace_api")) {
    throw new Error(`${file}: namespaced workspace API was removed from active tools`);
  }
  await check(pm, "namespaced workspace API", "mcp__workspace_mcp__workspace_api",
    { code: valid["delegate implementor"] }, false);
  await check(unmarked, "unmarked workspace API", "workspace_api",
    { code: invalid["delegate developer"] }, false);
}

async function probePlainLanguage(install) {
  const { emit } = await mockPiSession(install, "");
  const heading = "## Plain language for the user";
  const english = "Use plain English for questions, blockers, updates, and handoffs";
  const plain = "Use plain language (in the user's configured language from AGENTS.md) " +
    "for questions, blockers, updates, and handoffs";
  const block = `${heading}\n\n${english}. Assume the user has not read the conversation.`;
  const rewritten = `${heading}\n\n${plain}. Assume the user has not read the conversation.`;
  const prefix = `First draft: ${english}.\n\n`;
  const suffix = "\n\n## Next section\nKeep this section unchanged.";
  const cases = [
    ["exact block", prefix + block + suffix, prefix + rewritten + suffix],
    ["CRLF", block.replaceAll("\n", "\r\n"), rewritten.replaceAll("\n", "\r\n")],
    ["adjacent lines", `${heading}\n${english}`, `${heading}\n${plain}`],
    ["unrelated prose", `## Style notes\n\n${english}.\n`],
    ["inline code", `Code: \`${english}\``],
    ["fenced block", "````md\n" + block + "\n````"],
    ["tilde fenced block", "~~~md\n" + block + "\n~~~"],
    ["diff", block.split("\n").map((line) => "+" + line).join("\n")],
    ["blockquote", block.split("\n").map((line) => "> " + line).join("\n")],
    ["different paragraph under heading", `${heading}\n\nAn example follows.\n\n${english}.`],
    ["phrase is not an exact match", `${heading}\n\n${english} training notes.`],
    ["already rewritten", prefix + rewritten + suffix],
  ];
  for (const [label, text, expected] of cases) {
    assert.deepEqual(await emit("input", { text, source: "extension" }),
      expected === undefined ? [] : [{ action: "transform", text: expected }], `input: ${label}`);
    assert.deepEqual(await emit("before_agent_start", { systemPrompt: text, prompt: "" }),
      expected === undefined ? [] : [{ systemPrompt: expected }], `before_agent_start: ${label}`);
  }
}

async function probeReasoningDedupe(install) {
  const { emit } = await mockPiSession(install, "");
  const message = { role: "assistant" };
  const send = async (delta, api = "openai-completions") => {
    const data = { id: "completion", choices: [{ delta }] };
    await emit("provider_stream_event", { api, data });
    return data.choices[0].delta;
  };
  const summary = "A reasoning summary long enough to be repeated.";
  await emit("message_start", { message });
  assert.deepEqual(await send({ reasoning_content: summary }), { reasoning_content: summary }, "first summary");
  assert.deepEqual(await send({ reasoning_content: summary, reasoning_opaque: "metadata" }),
    { reasoning_opaque: "metadata" }, "duplicate summary");
  assert.deepEqual(await send({ reasoning_content: summary + " New detail." }),
    { reasoning_content: " New detail." }, "cumulative summary");
  assert.deepEqual(await send({ content: "h" }), { content: "h" }, "visible content is emitted unchanged");
  assert.deepEqual(await send({ reasoning_text: "late", content: "ello" }),
    { content: "ello" }, "late reasoning");
  assert.deepEqual(await send({ reasoning_text: "late" }, "openai-responses"),
    { reasoning_text: "late" }, "other provider APIs are untouched");
  await emit("message_end", { message });
  await emit("message_start", { message });
  assert.deepEqual(await send({ reasoning_content: summary }), { reasoning_content: summary }, "new assistant message");
}

const handled = new Set();
const edit = { path: "src/role-guard-probe.ts" };
for (const { file, install } of extensions) {
  if (await (await mockPiSession(install, "")).call("edit", edit)) {
    throw new Error(`${file} blocks source edits even without a specialist marker`);
  }
  for (const marker of markers) {
    if (await (await mockPiSession(install, marker)).call("edit", edit)) handled.add(marker);
  }
  if (file === "pm-no-file-guard.ts" && markers.includes(PM_MARKER)) await probePm(file, install);
  if (file === "plain-language-rewrite.ts") await probePlainLanguage(install);
  if (file === "openai-reasoning-dedupe.ts") await probeReasoningDedupe(install);
}
process.stdout.write(JSON.stringify([...handled]));
