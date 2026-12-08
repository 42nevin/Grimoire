import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { fileURLToPath } from "node:url";

const entry = fileURLToPath(new URL("../dist/index.js", import.meta.url));
const mock = fileURLToPath(new URL("./mock.mjs", import.meta.url));
const cmd = ["--", process.execPath, mock];
const request = (method, id) => JSON.stringify({ jsonrpc: "2.0", method, id });
async function run(args, input = "") {
  const p = spawn(process.execPath, [entry, ...args]);
  const out = [],
    err = [];
  p.stdout.on("data", (b) => out.push(b));
  p.stderr.on("data", (b) => err.push(b));
  p.stdin.on("error", () => {});
  const done = once(p, "close");
  const bytes = Buffer.from(input);
  p.stdin.write(bytes.subarray(0, 13));
  p.stdin.end(bytes.subarray(13));
  const [code, signal] = await done;
  return {
    code,
    signal,
    out: Buffer.concat(out).toString(),
    err: Buffer.concat(err).toString(),
  };
}
test("normalizes exact names and auto-readonly without weakening explicit true; handles large UTF-8 response", async () => {
  const r = await run(
    ["--readonly-tools", "listed,listed_new,blocked", ...cmd],
    request("tools/list", 0) + "\n",
  );
  assert.equal(r.code, 0, r.err);
  assert.match(r.err, /child EOF/);
  const [ping, reply] = r.out.trimEnd().split("\n").map(JSON.parse);
  assert.equal(ping.method, "ping");
  assert.equal(reply.result.padding, "🦉".repeat(80000));
  assert.deepEqual(
    reply.result.tools.map((t) => t.annotations),
    [
      { readOnlyHint: true, openWorldHint: true, destructiveHint: false },
      { title: "kept", readOnlyHint: true, destructiveHint: false },
      { readOnlyHint: true, destructiveHint: false },
      { destructiveHint: true, readOnlyHint: true },
      undefined,
      { readOnlyHint: false },
    ],
  );
});
test("explicit-only mode leaves child-declared read-only tools alone", async () => {
  const r = await run(
    ["--no-auto-readonly", "--readonly-tools", "listed", ...cmd],
    request("tools/list", "x") + "\n",
  );
  assert.equal(r.code, 0, r.err);
  const [auto, listed] = JSON.parse(r.out.trim().split("\n")[1]).result.tools;
  assert.equal(auto.annotations.destructiveHint, undefined);
  assert.equal(listed.annotations.destructiveHint, false);
});
test("preserves large schema numbers, consumes successful list IDs and never aliases adjacent numeric IDs", async () => {
  const r = await run(
    ["--readonly-tools", "listed", ...cmd, "numeric"],
    '{"jsonrpc":"2.0","id":9007199254740993,"method":"tools/list"}\n',
  );
  assert.equal(r.code, 0, r.err);
  const [other, matching, reused] = r.out.trimEnd().split("\n");
  assert.ok(
    !other.includes("destructiveHint") && !reused.includes("destructiveHint"),
  );
  assert.match(matching, /"id":9007199254740993\.0/);
  assert.match(matching, /"cost":9007199254740993/);
  assert.equal(
    JSON.parse(matching).result.tools[0].annotations.destructiveHint,
    false,
  );
});
test("mixed batch preserves untouched member bytes, framing and distinct string/number IDs", async () => {
  const r = await run(
    cmd,
    "[" + request("tools/call", 7) + "," + request("tools/list", "7") + "]\n",
  );
  assert.equal(r.code, 0, r.err);
  assert.ok(
    r.out.startsWith(
      '[ { "jsonrpc":"2.0", "id":7, "result":{"tools":[{"name":"auto","annotations":{"readOnlyHint":true}}],"content":"工具🦉"} },\t',
    ),
  );
  assert.ok(r.out.endsWith(" ]\r\n"));
  assert.equal(
    JSON.parse(r.out)[1].result.tools[0].annotations.destructiveHint,
    false,
  );
});
test("initialize, tools/call, notifications and non-JSON pass through verbatim; errors consume list ID", async () => {
  const lines = [
    '{ "jsonrpc":"2.0","method":"initialize","id":1 }',
    request("tools/call", 7),
    JSON.stringify({
      jsonrpc: "2.0",
      method: "notifications/test",
      params: { text: "猫".repeat(90000) },
    }),
  ];
  const errorRequest = JSON.stringify({
    jsonrpc: "2.0",
    method: "tools/list",
    id: 7,
    params: { error: true },
  });
  const r = await run(cmd, [...lines, "RAW", errorRequest].join("\n") + "\n");
  assert.equal(r.code, 0, r.err);
  assert.equal(
    r.out,
    lines.join("\r\n") +
      '\r\nnot json\r\n{ "jsonrpc":"2.0", "id":7, "error":{"code":-1,"message":"failed"} }\r\n{ "jsonrpc":"2.0", "id":7, "result":{"tools":[{"name":"auto","annotations":{"readOnlyHint":true}}],"content":"工具🦉"} }\n',
  );
});
test("rejects missing separator, child command, and missing option values; mirrors exit code", async () => {
  for (const args of [[], ["--"], ["node"], ["--readonly-tools", ...cmd]]) {
    const r = await run(args);
    assert.notEqual(r.code, 0);
    assert.match(r.err, /usage/i);
    assert.equal(r.out, "");
  }
  assert.equal((await run([...cmd, "exit"])).code, 37);
});
test(
  "forwards termination and mirrors signal even with stdin still open",
  { timeout: 5000 },
  async (t) => {
    const p = spawn(process.execPath, [entry, ...cmd, "signal"]);
    t.after(() => p.kill("SIGKILL"));
    const done = once(p, "close");
    const [ready] = await once(p.stderr, "data");
    assert.match(ready.toString(), /ready/);
    p.kill("SIGTERM");
    assert.deepEqual(await done, [null, "SIGTERM"]);
  },
);
