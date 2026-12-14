// Headless-Exec Pi extension — wraps batch build/test commands in headless-run
// while composing safely alongside rtk. Fails open if headless-hook/headless-run is absent.

import type {
  BashToolCallEvent,
  ExtensionAPI,
  ToolCallEvent,
} from "@earendil-works/pi-coding-agent"

const REWRITE_TIMEOUT_MS = 2_000
const OPT_OUT_RE = /^(?:1|true|yes)$/i
const ALREADY_WRAPPED_RE = /^\s*(?:headless-run|headless-exec|headless_exec\.py|nohup|script)\b/
const QUOTED_OR_ESCAPED_RE = /['"\\]/
const UNQUOTED_COMPOUND_OR_REDIRECT_RE = /[;|<>`()]|\$\(|[\r\n]/
const BATCH_CANDIDATE_TOKEN_RE =
  /\b(?:rtk|cargo|pytest|py\.test|ctest|mvn|gradlew?|python3?(?:\.\d+)?|python|uv|swift|xcodebuild|npm|pnpm|yarn|bun|go|cmake|bazel)\b/

function isBashToolCallEvent(event: ToolCallEvent): boolean {
  return event.toolName === "bash"
}

/**
 * Fast conservative pre-filter that skips spawning `headless-hook` for obvious
 * non-batch commands (read-only shell utilities, pipelines, redirections, and
 * already-wrapped invocations) while delegating every possible batch candidate
 * or quoted command to `headless_hook.py` as the single source of truth.
 */
export function mayNeedHeadlessRewrite(
  cmd: string,
  env: NodeJS.ProcessEnv = process.env
): boolean {
  const trimmed = cmd.trim()
  if (!trimmed) return false
  if (OPT_OUT_RE.test(env.HEADLESS_DISABLED ?? "")) return false
  if (ALREADY_WRAPPED_RE.test(trimmed)) return false

  if (!QUOTED_OR_ESCAPED_RE.test(trimmed)) {
    if (UNQUOTED_COMPOUND_OR_REDIRECT_RE.test(trimmed)) return false
    if (!BATCH_CANDIDATE_TOKEN_RE.test(trimmed)) return false
  }
  return true
}

async function rewriteHeadlessCommand(
  pi: ExtensionAPI,
  cmd: string,
  signal?: AbortSignal
): Promise<string | null> {
  const result = await pi.exec("headless-hook", ["rewrite", `--cmd=${cmd}`], {
    timeout: REWRITE_TIMEOUT_MS,
    signal,
  })
  if (result.killed) return null
  if (result.code !== 0) return null
  return result.stdout.trim() || null
}

export default async function (pi: ExtensionAPI) {
  const probe = await pi.exec("which", ["headless-hook"], { timeout: REWRITE_TIMEOUT_MS })
  if (probe.code !== 0) {
    return
  }

  pi.on("tool_call", async (event, ctx) => {
    try {
      if (!isBashToolCallEvent(event)) return

      const bashEvent = event as BashToolCallEvent
      const cmd = bashEvent.input.command
      if (typeof cmd !== "string" || !mayNeedHeadlessRewrite(cmd)) return

      const rewritten = await rewriteHeadlessCommand(pi, cmd, ctx.signal)
      if (rewritten && rewritten !== cmd) {
        bashEvent.input.command = rewritten
      }
    } catch (err) {
      // Fail open: never block execution on an unexpected error.
      console.warn("[headless-exec] unexpected error in tool_call handler; passing through command", err)
      return
    }
  })
}
