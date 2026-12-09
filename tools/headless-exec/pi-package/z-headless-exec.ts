// Headless-Exec Pi extension — wraps batch build/test commands in headless-run
// while composing safely alongside rtk. Fails open if headless-hook/headless-run is absent.

import type {
  BashToolCallEvent,
  ExtensionAPI,
  ToolCallEvent,
} from "@earendil-works/pi-coding-agent"

const REWRITE_TIMEOUT_MS = 2_000

function isBashToolCallEvent(event: ToolCallEvent): event is BashToolCallEvent {
  return event.toolName === "bash"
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

      const cmd = event.input.command
      if (typeof cmd !== "string" || cmd.trim() === "") return
      if (process.env.HEADLESS_DISABLED === "1") return

      const rewritten = await rewriteHeadlessCommand(pi, cmd, ctx.signal)
      if (rewritten && rewritten !== cmd) {
        event.input.command = rewritten
      }
    } catch (err) {
      // Fail open: never block execution on an unexpected error.
      console.warn("[headless-exec] unexpected error in tool_call handler; passing through command", err)
      return
    }
  })
}
