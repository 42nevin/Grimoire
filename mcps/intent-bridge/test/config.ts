import { after } from "node:test";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { loadConfig as loadPolicy } from "../src/config.js";

const dir = mkdtempSync(join(tmpdir(), "bridge-test-"));
after(() => rmSync(dir, { recursive: true, force: true }));

export function policyFixture(policy: Record<string, unknown> = {}) {
  const root = mkdtempSync(join(dir, "policy-"));
  const path = join(root, "config.json");
  writeFileSync(path, JSON.stringify({
    schemaVersion: 1,
    workspaceScope: { mode: "unrestricted" },
    leaseDir: join(root, "claims"),
    ...policy,
  }), { mode: 0o600 });
  return path;
}

export const loadConfig = (policy: Record<string, unknown> = {}) =>
  loadPolicy({ INTENT_BRIDGE_CONFIG_PATH: policyFixture(policy) });
