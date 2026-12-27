import assert from "node:assert/strict";
import test from "node:test";
import { compressForSnapshot } from "./billion-context.mjs";
import { includeWorkspace } from "./context-mode.mjs";

const span = { start: 1, end: 9 };

for (const error of ["refused", "out-of-bounds", "cancelled"]) {
  test(`${error} stops that span until progress`, async () => {
    const calls = [];
    let committed = false;
    const send = async ({ start, end }) => {
      calls.push([start, end]);
      return start === 1 && !committed ? { error } : { compressed: [start, end] };
    };
    const compress = compressForSnapshot(send);
    for (let i = 0; i < 3; i++) assert.deepEqual(await compress({ ...span }), { error });
    assert.deepEqual(await compress({ start: 2, end: 4 }), { compressed: [2, 4] });
    assert.deepEqual(await compress(span), { error });
    committed = true; // New transcript: the same offsets now name different content.
    assert.deepEqual(await compressForSnapshot(send)(span), { compressed: [1, 9] });
    assert.deepEqual(calls, [[1, 9], [2, 4], [1, 9]]);
  });
}

for (const last of [{ error: "transient" }, { compressed: [1, 9] }]) {
  test(`duplicate calls share one retry budget through ${last.error ?? "success"}`, async () => {
    const events = [];
    let attempts = 0;
    const compress = compressForSnapshot(async () => {
      events.push("send");
      assert.ok(++attempts <= 3, "exceeded the snapshot retry budget");
      return attempts < 3 ? { error: "transient" } : last;
    }, { wait: async ms => events.push(ms) });
    assert.deepEqual(await Promise.all([compress(span), compress(span)]), [last, last]);
    assert.deepEqual(await compress(span), last);
    assert.deepEqual(events, ["send", 100, "send", 200, "send"]);
  });
}

test("aborting during backoff prevents another delivery", async () => {
  const controller = new AbortController();
  let attempts = 0;
  const compress = compressForSnapshot(async () => {
    attempts++;
    return { error: "transient" };
  }, { signal: controller.signal, wait: async () => controller.abort() });
  await assert.rejects(compress(span), { name: "AbortError" });
  assert.equal(attempts, 1);
});

test("remove only exact workspace_api exclusions, preserving order and unrelated settings", () => {
  const keep = ["read", "other__workspace_api", "write"];
  const settings = { packages: ["example"], contextMode: {
    enabled: true, excludeTools: Object.freeze(["workspace_api", ...keep, "workspace_api"]),
  } };
  const expected = { packages: ["example"], contextMode: { enabled: true, excludeTools: keep } };
  assert.deepEqual(includeWorkspace(settings), expected);
  assert.deepEqual(includeWorkspace(expected), expected);
  assert.deepEqual(includeWorkspace({}), {});
});
