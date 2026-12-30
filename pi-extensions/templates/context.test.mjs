import assert from "node:assert/strict";
import test from "node:test";
import { includeWorkspace } from "./context-mode.mjs";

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
