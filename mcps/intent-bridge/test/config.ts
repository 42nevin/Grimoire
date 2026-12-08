import { after } from "node:test";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { loadConfig as defaults } from "../src/config.js";

const dir = mkdtempSync(join(tmpdir(), "bridge-test-"));
after(() => rmSync(dir, { recursive: true, force: true }));
export const loadConfig = (env: NodeJS.ProcessEnv) =>
  defaults({ INTENT_BRIDGE_STATE_DIR: dir, ...env });
