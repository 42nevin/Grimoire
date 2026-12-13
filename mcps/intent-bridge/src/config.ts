import { closeSync, constants, fstatSync, openSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { isAbsolute, join } from "node:path";
import { z } from "zod";

export const DEFAULT_INTENTD_BIN =
  "/Applications/Intent.app/Contents/Resources/intentd/intentd";
export const DEFAULT_TIMEOUT_MS = 15_000;
export const MIN_TIMEOUT_MS = 1_000;
export const DEFAULT_MAX_NOTE_BYTES = 128 * 1024;
export const DEFAULT_MAX_OUTPUT_CHARS = 48_000;
// Standalone read_notes: allow two-unit Markdown escapes plus 64 rows of metadata.
export const DEFAULT_MAX_BATCH_OUTPUT_CHARS = 208_000;
export const DEFAULT_MAX_REPORT_CHARS = 32_000;
export const DEFAULT_MAX_MESSAGE_CHARS = 8_000;
export const DEFAULT_MAX_LIST_PAGES = 20;
const LEASE_TTL_MS = 45 * 60_000;

export interface BridgeConfig {
  readonly leaseDir: string;
  readonly leaseTtlMs: number;
  readonly intentdBin: string;
  readonly intentdDataDir: string | undefined;
  readonly workspaceAllowlist: ReadonlySet<string> | null;
  readonly timeoutMs: number;
  readonly maxNoteBytes: number;
  readonly maxOutputChars: number;
  readonly maxBatchOutputChars: number;
  readonly maxReportChars: number;
  readonly maxMessageChars: number;
  readonly maxListPages: number;
}

const absolutePath = z.string().refine((s) => isAbsolute(s) && !s.includes("\0"));
const policySchema = z.object({
  schemaVersion: z.literal(1),
  workspaceScope: z.discriminatedUnion("mode", [
    z.object({
      mode: z.literal("allowlist"),
      workspaceIds: z.array(z.string().min(1).refine((s) => s.trim() === s && !s.includes("\0"))),
    }).strict(),
    z.object({ mode: z.literal("unrestricted") }).strict(),
  ]),
  intentdBin: absolutePath.optional(),
  intentdDataDir: absolutePath.optional(),
  leaseDir: absolutePath.optional(),
}).strict();

function boundedInt(raw: string | undefined, min: number, max: number): number {
  const value = Number(raw);
  return Number.isSafeInteger(value) && raw?.trim()
    ? Math.min(max, Math.max(min, value))
    : max;
}

export function batchOutputLimit(env: NodeJS.ProcessEnv): number {
  return boundedInt(env.INTENT_BRIDGE_MAX_OUTPUT_CHARS, 1_000, DEFAULT_MAX_BATCH_OUTPUT_CHARS);
}

function readPolicy(path: string) {
  const fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const stat = fstatSync(fd);
    if (!stat.isFile() || (stat.mode & 0o7777) !== 0o600) {
      throw Error("config.json must be a regular file with mode 0600");
    }
    return policySchema.parse(JSON.parse(readFileSync(fd, "utf8")));
  } finally {
    closeSync(fd);
  }
}

export function loadConfig(
  env: NodeJS.ProcessEnv = process.env,
  home: string = homedir(),
): BridgeConfig {
  if ("INTENT_BRIDGE_WORKSPACE_ALLOWLIST" in env) {
    throw Error("CONFIG_LEGACY_ENV_FORBIDDEN: remove INTENT_BRIDGE_WORKSPACE_ALLOWLIST and use config.json");
  }
  const path = join(home, ".config/intent-bridge/config.json");
  let policy: z.infer<typeof policySchema>;
  try {
    policy = readPolicy(absolutePath.parse(path));
  } catch {
    throw Error("CONFIG_INVALID_OR_MISSING: provide a valid schemaVersion 1 intent-bridge config.json (mode 0600)");
  }

  return {
    leaseDir: policy.leaseDir ?? join(home, "Library/Application Support/intent-bridge/claims"),
    leaseTtlMs: boundedInt(env.INTENT_BRIDGE_LEASE_TTL_MS, 1_000, LEASE_TTL_MS),
    intentdBin: policy.intentdBin ?? DEFAULT_INTENTD_BIN,
    intentdDataDir: policy.intentdDataDir,
    workspaceAllowlist: policy.workspaceScope.mode === "allowlist"
      ? new Set(policy.workspaceScope.workspaceIds)
      : null,
    timeoutMs: boundedInt(env.INTENT_BRIDGE_TIMEOUT_MS, MIN_TIMEOUT_MS, DEFAULT_TIMEOUT_MS),
    maxNoteBytes: DEFAULT_MAX_NOTE_BYTES,
    maxOutputChars: boundedInt(env.INTENT_BRIDGE_MAX_OUTPUT_CHARS, 1_000, DEFAULT_MAX_OUTPUT_CHARS),
    maxBatchOutputChars: batchOutputLimit(env),
    maxReportChars: DEFAULT_MAX_REPORT_CHARS,
    maxMessageChars: DEFAULT_MAX_MESSAGE_CHARS,
    maxListPages: DEFAULT_MAX_LIST_PAGES,
  };
}

export function assertConfigCurrent(
  loaded: BridgeConfig,
  env: NodeJS.ProcessEnv = process.env,
  home: string = homedir(),
) {
  const current = loadConfig(env, home);
  const before = loaded.workspaceAllowlist;
  const after = current.workspaceAllowlist;
  const sameScope = before === null || after === null
    ? before === after
    : before.size === after.size && [...before].every((id) => after.has(id));
  if (!sameScope || current.intentdBin !== loaded.intentdBin ||
      current.intentdDataDir !== loaded.intentdDataDir || current.leaseDir !== loaded.leaseDir) {
    throw Error("CONFIG_RESTART_REQUIRED: shared workspace scope or bindings changed; restart all bridge callers");
  }
}
