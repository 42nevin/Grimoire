import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import install, { restoreStream } from "../pi-extensions/gemini-url-preserve.ts";

const extension = fileURLToPath(new URL("../pi-extensions/gemini-url-preserve.ts", import.meta.url));
const lines = text => text.trim().split("\n").map(line => JSON.parse(line));
const textOf = message => message.content.filter(p => p.type === "text").map(p => p.text).join("");

// Real Pi transport, extension loader, public JSON events and persisted transcript.
// Only the upstream service is a fixture. No user configuration or live provider.
async function run(t, id, chunks) {
  const root = mkdtempSync(join(tmpdir(), "pi url "));
  const sessions = join(root, "sessions");
  const requests = [];
  const server = createServer(async (request, response) => {
    let data = "";
    for await (const chunk of request) data += chunk;
    requests.push(JSON.parse(data));
    response.writeHead(200, { "Content-Type": "text/event-stream" });
    for (const content of [...chunks, null]) {
      const choice = { index: 0, delta: { content }, finish_reason: content === null ? "stop" : null };
      response.write("data: " + JSON.stringify({ id: "fixture", choices: [choice] }) + "\n\n");
    }
    response.end("data: [DONE]\n\n");
  });
  t.after(() => {
    server.close();
    rmSync(root, { recursive: true, force: true });
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const magpie = {
    baseUrl: "http://127.0.0.1:" + server.address().port + "/v1",
    apiKey: "fixture", api: "openai-completions", models: [{ id }], compat: { sendSessionAffinityHeaders: true },
  };
  writeFileSync(join(root, "models.json"), JSON.stringify({ providers: { magpie } }));
  const pi = promisify(execFile)("pi", [
    "--agent-dir", root, "--session-dir", sessions, "--offline", "--no-extensions",
    "--no-tools", "--no-mcp", "--no-skills", "--no-context-files", "--no-approve",
    "--mode", "json", "--model", "magpie/" + id, "-e", extension,
    "--system-prompt", "Preserve this instruction.", "Echo demo.py",
  ], { cwd: root, env: { HOME: root, TMPDIR: root, PATH: process.env.PATH }, timeout: 12000 });
  pi.child.stdin.end();
  const { stdout, stderr } = await pi;
  assert.equal(requests.length, 1, stderr);
  const { model, messages } = requests[0];
  assert.equal(model, id);
  assert.match(JSON.stringify(messages.at(-1)), /Echo demo\.py/);
  const prompt = JSON.stringify(messages[0]);
  assert.match(prompt, /Preserve this instruction/);
  const events = lines(stdout);
  const updates = events.filter(e => e.type === "message_update").map(e => e.assistantMessageEvent);
  const delta = updates.filter(e => e.type === "text_delta").map(e => e.delta).join("");
  const end = updates.find(e => e.type === "text_end").content;
  const final = textOf(events.find(e => e.type === "message_end" && e.message.role === "assistant").message);
  const files = readdirSync(sessions).filter(f => f.endsWith(".jsonl"));
  assert.equal(files.length, 1);
  const log = lines(readFileSync(join(sessions, files[0]), "utf8"));
  const saved = textOf(log.find(e => e.message?.role === "assistant").message);
  return { prompt, events, outputs: [delta, end, final, saved] };
}

test("Puck preserves references across SSE boundaries through delivery and storage", async t => {
  const wire = "`README⟦dot⟧md` build⟦dot⟧sh lib⟦dot⟧rs demo⟦dot⟧py sample⟦dot⟧app object⟦dot⟧is " +
    "[Spec](⟦intent⟧local/note/spec) [File](https://www.google.com/search?q=intent%3A%2F%2Flocal%2Ffile%2Fa%2520b) " +
    "[Mixed](https://google.com/search?q=⟦intent⟧local/file/demo⟦dot⟧py) " +
    "https://example.org [invalid URL] unfinished ⟦do";
  const expected = "`README.md` build.sh lib.rs demo.py sample.app object.is " +
    "[Spec](intent://local/note/spec) [File](intent://local/file/a%20b) [Mixed](intent://local/file/demo.py) " +
    "https://example.org [invalid URL] unfinished ⟦do";
  const { prompt, events, outputs } = await run(t, "group/puck", [...wire]);
  assert.match(prompt, /⟦dot⟧/);
  assert.match(prompt, /⟦intent⟧/);
  for (const output of outputs) assert.equal(output, expected);
  assert.doesNotMatch(JSON.stringify(events), /⟦dot⟧|⟦intent⟧|google\.com\/search/);
});

for (const id of ["group/gwion", "group/gemini-4-carbon", "group/gemini-4-neon", "gemini-web/gemini-4-carbon"]) {
  test(id + " preserves references without changing the requested model", async t => {
    const { prompt, outputs } = await run(t, id, ["demo⟦dot⟧py"]);
    assert.match(prompt, /⟦dot⟧/);
    for (const output of outputs) assert.equal(output, "demo.py");
  });
}

test("other Magpie models do not acquire instructions or decode markers", async t => {
  const text = "example⟦dot⟧md [Spec](⟦intent⟧local/note/spec)";
  const { prompt, outputs } = await run(t, "group/other", [text]);
  assert.doesNotMatch(prompt, /⟦dot⟧/);
  for (const output of outputs) assert.equal(output, text);
});

test("Google Search percent-encodes the markers inside Markdown destinations", async t => {
  const wire = "[Spec](https://www.google.com/search?q=%E2%9F%A6intent%E2%9F%A7local/note/spec) " +
    "[File](https://www.google.com/search?q=%E2%9F%A6intent%E2%9F%A7local/file/demo%E2%9F%A6dot%E2%9F%A7py) " +
    "[Docs](https://example.org/docs)";
  const expected = "[Spec](intent://local/note/spec) [File](intent://local/file/demo.py) [Docs](https://example.org/docs)";
  const { outputs } = await run(t, "group/puck", [...wire]);
  for (const output of outputs) assert.equal(output, expected);
});

test("direct web model leaves unrelated searches, malformed targets and nonlocal URIs alone", async t => {
  const wire = "[a](https://google.com/search?q=intent://local/note/abc) ";
  const literal = [
    "[b](https://www.google.com/search?q=intent%3A%2F%2Flocal%2Fbad%GG)",
    "[c](https://google.com/search?q=intent%3A%2F%2Fother%2Ffile)",
    "[d](https://google.com/search?q=intent://local/note/abc&other=1)",
    "[e](https://google.com/search?q=ordinary)",
    "[f](https://google.com/search?q=intent%3A%2F%2Flocal%2Fx%29%28)",
    "unfinished ⟦intent",
  ].join(" ");
  const { outputs } = await run(t, "gemini-web/fixture", [wire, literal]);
  for (const output of outputs) assert.equal(output, "[a](intent://local/note/abc) " + literal);
});

test("tool arguments, reasoning and provider-owned objects survive an aborted stream", async () => {
  const raw = "x⟦dot⟧py";
  const content = [{ type: "thinking", thinking: raw }, { type: "text", text: raw },
    { type: "toolCall", name: "example", arguments: { code: raw } }];
  const partial = { role: "assistant", content, stopReason: "aborted", usage: { input: 20 } };
  const source = [
    { type: "start", partial },
    { type: "text_delta", contentIndex: 1, delta: raw, partial },
    { type: "toolcall_delta", contentIndex: 2, delta: raw, partial },
    { type: "error", reason: "aborted", error: partial },
  ];
  const before = structuredClone(source);
  const events = await Array.fromAsync(restoreStream(source));
  assert.equal(events[0].partial.content[1].text, "");
  assert.equal(events[1].delta, "x.py");
  assert.equal(events[2].delta, raw);
  assert.deepEqual(events[3].error, { ...partial, content: [content[0], { type: "text", text: "x.py" }, content[2]] });
  assert.deepEqual(source, before);
});

test("never replace an existing extension's Magpie provider", async () => {
  let start;
  install({ on: (_, handler) => { start = handler; }, registerProvider: () => assert.fail("provider replaced") });
  await start({}, { model: { provider: "magpie", api: "openai-completions", id: "group/puck" },
    modelRegistry: { getRegisteredProviderIds: () => ["magpie"] } });
});
