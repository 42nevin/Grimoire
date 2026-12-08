import assert from "node:assert/strict";
import test from "node:test";
import {
  chmod,
  copyFile,
  mkdtemp,
  readFile,
  rm,
  writeFile,
} from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

test("two independent stdio servers race to claim one task; exactly one daemon update", async () => {
  const dir = await mkdtemp(join(tmpdir(), "stdio-race-"));
  const clients = [0, 1].map(
    (i) => new Client({ name: "worker-" + i, version: "1" }),
  );
  try {
    const bin = join(dir, "intentd.cjs");
    await copyFile(new URL("./fixtures/intentd.cjs", import.meta.url), bin);
    await chmod(bin, 0o700);
    const noteId = "race";
    await writeFile(
      join(dir, "note.json"),
      JSON.stringify({
        id: noteId,
        workspaceId: "demo",
        tags: ["gemini-handoff"],
        content: "Do the task.",
        rev: 1,
        metadata: { task: { status: "not_started" } },
      }),
    );
    const env = {
      INTENTD_BIN: bin,
      INTENTD_DATA_DIR: dir,
      INTENT_BRIDGE_STATE_DIR: join(dir, "claims"),
    };
    await Promise.all(
      clients.map((c) =>
        c.connect(
          new StdioClientTransport({
            command: process.execPath,
            args: [resolve("dist/index.js")],
            env,
          }),
        ),
      ),
    );
    const replies = await Promise.all([
      clients[0].callTool({
        name: "claim_next_handoff",
        arguments: { workspaceFolder: "/demo" },
      }),
      clients[1].callTool({ name: "claim_handoff", arguments: { noteId } }),
    ]);
    const claims = replies.map((r) => {
      assert.ok(!r.isError, r.content[0].text);
      return JSON.parse(r.content[0].text);
    });
    assert.equal(claims.filter((c) => c.claimed).length, 1);
    assert.equal(claims.find((c) => c.claimed).handoff.noteId, noteId);
    assert.equal(await readFile(join(dir, "writes"), "utf8"), "in_progress\n");
  } finally {
    await Promise.allSettled(clients.map((c) => c.close()));
    await rm(dir, { recursive: true, force: true });
  }
});
