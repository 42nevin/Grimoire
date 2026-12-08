import { homedir } from "node:os";
import { isAbsolute, join } from "node:path";

export const DEFAULT_INTENTD_BIN =
  "/Applications/Intent.app/Contents/Resources/intentd/intentd";
export const DEFAULT_TIMEOUT_MS = 15_000;
export const MIN_TIMEOUT_MS = 1_000;
export const MAX_TIMEOUT_MS = 120_000;
export const DEFAULT_MAX_NOTE_BYTES = 128 * 1024;
export const DEFAULT_MAX_OUTPUT_CHARS = 48_000;
export const DEFAULT_MAX_REPORT_CHARS = 32_000;
export const DEFAULT_MAX_MESSAGE_CHARS = 8_000;
export const DEFAULT_MAX_LIST_PAGES = 20;

export interface BridgeConfig {
  readonly stateDir: string;
  readonly leaseTtlMs: number;
  readonly intentdBin: string;
  readonly intentdDataDir: string | undefined;
  readonly workspaceAllowlist: ReadonlySet<string> | null;
  readonly timeoutMs: number;
  readonly maxNoteBytes: number;
  readonly maxOutputChars: number;
  readonly maxReportChars: number;
  readonly maxMessageChars: number;
  readonly maxListPages: number;
}

function parseAllowlist(raw: string | undefined): ReadonlySet<string> | null {
  if (raw === undefined) {
    return null;
  }
  const items = raw
    .split(",")
    .map((item) => item.trim())
    .filter((item) => item.length > 0);
  return new Set(items);
}

function parseClampedInt(
  raw: string | undefined,
  fallback: number,
  min: number,
  max: number,
): number {
  if (!raw) {
    return fallback;
  }
  const parsed = Number.parseInt(raw.trim(), 10);
  if (!Number.isFinite(parsed) || Number.isNaN(parsed)) {
    return fallback;
  }
  return Math.min(max, Math.max(min, parsed));
}

/** Load immutable bridge configuration from environment variables. */
export function loadConfig(env: NodeJS.ProcessEnv = process.env): BridgeConfig {
  const rawBin = env.INTENTD_BIN?.trim();
  const rawDataDir = env.INTENTD_DATA_DIR?.trim();
  const stateDir =
    env.INTENT_BRIDGE_STATE_DIR ??
    join(homedir(), "Library/Application Support/intent-bridge/claims");
  if (!isAbsolute(stateDir))
    throw new Error("INTENT_BRIDGE_STATE_DIR must be an absolute path");

  return {
    stateDir,
    leaseTtlMs: parseClampedInt(
      env.INTENT_BRIDGE_LEASE_TTL_MS,
      45 * 60_000,
      1_000,
      86_400_000,
    ),
    intentdBin: rawBin && rawBin.length > 0 ? rawBin : DEFAULT_INTENTD_BIN,
    intentdDataDir:
      rawDataDir && rawDataDir.length > 0 ? rawDataDir : undefined,
    workspaceAllowlist: parseAllowlist(env.INTENT_BRIDGE_WORKSPACE_ALLOWLIST),
    timeoutMs: parseClampedInt(
      env.INTENT_BRIDGE_TIMEOUT_MS,
      DEFAULT_TIMEOUT_MS,
      MIN_TIMEOUT_MS,
      MAX_TIMEOUT_MS,
    ),
    maxNoteBytes: DEFAULT_MAX_NOTE_BYTES,
    maxOutputChars: parseClampedInt(
      env.INTENT_BRIDGE_MAX_OUTPUT_CHARS,
      DEFAULT_MAX_OUTPUT_CHARS,
      1_000,
      200_000,
    ),
    maxReportChars: DEFAULT_MAX_REPORT_CHARS,
    maxMessageChars: DEFAULT_MAX_MESSAGE_CHARS,
    maxListPages: DEFAULT_MAX_LIST_PAGES,
  };
}
