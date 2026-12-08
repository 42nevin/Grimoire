import { after } from "node:test";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { loadConfig as loadPolicy } from "../src/config.js";

const dir = mkdtempSync(join(tmpdir(), "bridge-test-"));
after(() => rmSync(dir, { recursive: true, force: true }));

export function policyFixture(policy: Record<string, unknown> = {}) {
  const root = mkdtempSync(join(dir, "policy-"));
  const policyDir = join(root, ".config", "intent-bridge");
  mkdirSync(policyDir, { recursive: true });
  const path = join(policyDir, "config.json");
  writeFileSync(path, JSON.stringify({
    schemaVersion: 1,
    workspaceScope: { mode: "unrestricted" },
    leaseDir: join(root, "claims"),
    ...policy,
  }), { mode: 0o600 });
  return root;
}

export const loadConfig = (policy: Record<string, unknown> = {}) =>
  loadPolicy({}, policyFixture(policy));
