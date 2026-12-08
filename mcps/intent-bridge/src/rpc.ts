import { execFile as nodeExecFile, type ExecFileOptions } from "node:child_process";
import type { BridgeConfig } from "./config.js";

/** Hard allowlist of Intent JSON-RPC methods reachable through intent-bridge. */
export const ALLOWED_RPC_METHODS = [
  "workspace.list",
  "note.list",
  "note.get",
  "note.add",
  "task.updateNoteStatus",
  "task.markAsTask",
  "agent.get",
  "agent.queueMessage",
] as const;

export type AllowedRpcMethod = (typeof ALLOWED_RPC_METHODS)[number];

const ALLOWED_RPC_SET: ReadonlySet<string> = new Set(ALLOWED_RPC_METHODS);

const INHERITED_ENV_KEYS = ["PATH", "HOME", "USER", "LOGNAME", "TMPDIR"] as const;

/** Raised when code attempts to invoke an RPC method outside the hard allowlist. */
export class DisallowedRpcMethodError extends Error {
  constructor(method: string) {
    super(`RPC method '${method}' is blocked by the intent-bridge allowlist.`);
    this.name = "DisallowedRpcMethodError";
  }
}

/** Raised when the local intentd CLI or daemon socket is unreachable or times out. */
export class IntentdUnavailableError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "IntentdUnavailableError";
  }
}

/** Raised when intentd returns a structured JSON-RPC error envelope. */
export class IntentdRpcError extends Error {
  readonly code: number;
  readonly rpcMessage: string;
  readonly data?: unknown;

  constructor(code: number, rpcMessage: string, data?: unknown) {
    super(`intentd RPC error (${code}): ${rpcMessage}`);
    this.name = "IntentdRpcError";
    this.code = code;
    this.rpcMessage = rpcMessage;
    this.data = data;
  }
}

export interface IntentdClient {
  call<T = unknown>(
    method: AllowedRpcMethod,
    params?: Record<string, unknown>,
  ): Promise<T>;
}

export type ExecFileFn = (
  file: string,
  args: readonly string[],
  options: ExecFileOptions,
  callback: (error: Error | null, stdout: string, stderr: string) => void,
) => void;

/** Assert fail-closed that `method` belongs to ALLOWED_RPC_METHODS. */
export function assertAllowedRpcMethod(
  method: string,
): asserts method is AllowedRpcMethod {
  if (!ALLOWED_RPC_SET.has(method)) {
    throw new DisallowedRpcMethodError(method);
  }
}

/** Build a minimal child process environment without forwarding external API or auth tokens. */
export function buildSanitizedChildEnv(
  parentEnv: NodeJS.ProcessEnv,
  dataDir?: string,
): NodeJS.ProcessEnv {
  const clean: NodeJS.ProcessEnv = {};
  for (const key of INHERITED_ENV_KEYS) {
    const value = parentEnv[key];
    if (value !== undefined && value.length > 0) {
      clean[key] = value;
    }
  }
  if (dataDir && dataDir.length > 0) {
    clean.INTENTD_DATA_DIR = dataDir;
  }
  return clean;
}

function tryParseRpcErrorFromStderr(stderr: string): IntentdRpcError | null {
  const start = stderr.indexOf("{");
  const end = stderr.lastIndexOf("}");
  if (start === -1 || end <= start) {
    return null;
  }
  try {
    const parsed = JSON.parse(stderr.slice(start, end + 1)) as Record<
      string,
      unknown
    >;
    if (typeof parsed.code === "number" && typeof parsed.message === "string") {
      return new IntentdRpcError(parsed.code, parsed.message, parsed.data);
    }
  } catch {
    return null;
  }
  return null;
}

function boundedSnippet(text: string, maxChars = 500): string {
  const trimmed = text.trim();
  if (trimmed.length <= maxChars) {
    return trimmed;
  }
  return `${trimmed.slice(0, maxChars)}...`;
}

/** Local Intent daemon client invoking `intentd call` directly with `shell: false`. */
export class IntentdCliClient implements IntentdClient {
  private readonly config: BridgeConfig;
  private readonly execFileFn: ExecFileFn;
  private readonly childEnv: NodeJS.ProcessEnv;

  constructor(
    config: BridgeConfig,
    execFileFn: ExecFileFn = nodeExecFile as unknown as ExecFileFn,
    parentEnv: NodeJS.ProcessEnv = process.env,
  ) {
    this.config = config;
    this.execFileFn = execFileFn;
    this.childEnv = buildSanitizedChildEnv(parentEnv, config.intentdDataDir);
  }

  async call<T = unknown>(
    method: AllowedRpcMethod,
    params?: Record<string, unknown>,
  ): Promise<T> {
    assertAllowedRpcMethod(method);

    const args: string[] = ["call", method];
    if (params !== undefined) {
      args.push("--params", JSON.stringify(params));
    }

    return new Promise<T>((resolve, reject) => {
      this.execFileFn(
        this.config.intentdBin,
        args,
        {
          shell: false,
          timeout: this.config.timeoutMs,
          maxBuffer: 4 * 1024 * 1024,
          env: this.childEnv,
        },
        (error, stdout, stderr) => {
          if (error) {
            const nodeErr = error as NodeJS.ErrnoException & {
              killed?: boolean;
              signal?: string;
            };
            if (nodeErr.code === "ENOENT") {
              reject(
                new IntentdUnavailableError(
                  `Intent CLI binary not found at '${this.config.intentdBin}'. Set INTENTD_BIN to the intentd executable path.`,
                ),
              );
              return;
            }
            if (nodeErr.killed || nodeErr.signal === "SIGTERM") {
              reject(
                new IntentdUnavailableError(
                  `intentd call '${method}' timed out after ${this.config.timeoutMs} ms. Check whether the Intent daemon is responsive.`,
                ),
              );
              return;
            }

            const rpcErr = tryParseRpcErrorFromStderr(stderr);
            if (rpcErr) {
              reject(rpcErr);
              return;
            }

            if (
              /cannot connect to daemon|no such file or directory|connection refused|socket/i.test(
                stderr,
              )
            ) {
              reject(
                new IntentdUnavailableError(
                  `Intent daemon is not reachable (${boundedSnippet(stderr)}). Open Intent.app or start intentd, or configure INTENTD_DATA_DIR.`,
                ),
              );
              return;
            }

            const detail = boundedSnippet(stderr || error.message);
            reject(
              new Error(`intentd call '${method}' failed: ${detail}`),
            );
            return;
          }

          try {
            const parsed = JSON.parse(stdout) as T;
            resolve(parsed);
          } catch (parseErr) {
            reject(
              new Error(
                `Failed to parse JSON response from intentd call '${method}': ${
                  parseErr instanceof Error ? parseErr.message : String(parseErr)
                }`,
              ),
            );
          }
        },
      );
    });
  }
}
