import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import {
  BLOCKED_MCP_SERVERS, BLOCKED_MCP_TOOLS, SECTIONS, drainSnapshot, inbound,
  isBlockedMcpRequest, isBlockedToolName, meterInbound, planWorkspaceCall,
  reduceRetireReceipt, successorFromReceipt, tierFromUsage, wireValue,
} from "./pm-no-file-guard.ts";

const marker = /^\[Role Reminder: PM:no-files\. [^\r\n]*\]$/m;
const native = new Set([
  "view_file", "view_file_outline", "write_to_file", "replace_file_content", "multi_replace_file_content",
  "list_dir", "find_by_name", "grep_search", "code_search", "command_status", "send_command_input",
  "manage_task", "run_interactive_loop", "run_workflow", "invoke_subagent", "browser_subagent",
]);
const deny = reason => ({ decision: "deny", reason: "[pm-no-file-guard] " + reason });
const blocked = deny("Delegate file, shell, GUI and implementation work through workspace_api.");
const workspace = new Set(["workspace_api", "mcp_workspace-mcp_workspace_api",
  "mcp_workspace_mcp_workspace_api", "mcp__workspace_mcp__workspace_api"]);

function decode(value) {
  if (typeof value !== "string") return value;
  try { return JSON.parse(value); } catch { return undefined; }
}

// The single-underscore wire format flattens server and tool IDs. Check only
// known boundaries; a denylisted word inside arbitrary arguments is not a target.
function classify({ name, args = {} }) {
  const server = args.ServerName ?? args.serverName ?? args.server_name ?? args.server;
  const tool = args.ToolName ?? args.toolName ?? args.tool_name ?? args.tool;
  if (name === "call_mcp_tool") {
    if (typeof tool !== "string" || !tool || isBlockedMcpRequest("mcp", { server, tool })) return blocked;
    // Don't flatten known boundaries: filesystem_docs isn't filesystem.
    if (!workspace.has(tool) && !tool.startsWith("mcp_") && !tool.startsWith("ctx_")) return {};
    name = tool;
    args = decode(args.Arguments ?? args.arguments ?? args.args) ?? {};
  }
  if (workspace.has(name)) return typeof args.code === "string" && args.code.trim()
    ? { code: args.code } : deny("Provide workspace_api code for inspection.");
  if (native.has(name) || isBlockedMcpRequest(name, { server, tool })) return blocked;
  if (name.startsWith("mcp_")) {
    if (name.startsWith("mcp__")) return isBlockedToolName(name) ? blocked : {};
    const id = name.slice(4).replaceAll("-", "_").toLowerCase();
    for (const server of BLOCKED_MCP_SERVERS) if (id.startsWith(server + "_")) return blocked;
    for (const tool of BLOCKED_MCP_TOOLS) if (id.endsWith("_" + tool)) return blocked;
    if (id.startsWith("context_mode_")) name = id.slice("context_mode_".length);
    else return {};
  }
  if (isBlockedToolName(name)) return blocked;
  if (name === "ctx_search" && args.scope !== "session") return deny('Use ctx_search with scope:"session".');
  if (["ctx_search", "ctx_resume", "codegraph", "load_skill", "meta_skill",
    "list_mcp_resources", "list_mcp_resource_templates", "read_mcp_resource"].includes(name)) return {};
  return { native: true };
}

function transcript(path) {
  const text = path && existsSync(path) ? readFileSync(path, "utf8") : "";
  return { bytes: Buffer.byteLength(text), steps: text.trimEnd().split("\n").map(decode) };
}

// PostToolUse has no result. Accept only an adjacent, indexed result of a
// single direct workspace call, never inferred order within a parallel batch.
function rotation({ steps, bytes }, input) {
  let messages = 0, drain, successorId;
  let retirement = { retireBusyStreak: 0 };
  let lastInput;
  for (const [index, step] of steps.entries()) {
    if (!step) { drain = undefined; continue; }
    if (step.type === "USER_INPUT") {
      lastInput = typeof step.content === "string" ? step.content : "";
      messages += meterInbound(lastInput)[0];
      drain = inbound(lastInput).snapshot;
      continue;
    }
    if (step.type !== "PLANNER_RESPONSE") continue;
    const calls = step.tool_calls;
    if (!calls?.length) { messages++; continue; }
    const result = steps[index + 1];
    if (!result) continue;
    if (calls.length !== 1) { drain = undefined; continue; }
    const [call] = calls;
    if (call?.name === "call_mcp_tool") { drain = undefined; continue; }
    if (!workspace.has(call?.name)) continue;
    const raw = call.args?.code;
    const plan = planWorkspaceCall(decode(raw) ?? raw);
    if (plan.invalidate || plan.reason) drain = undefined;
    if (!plan.receipt || !Number.isSafeInteger(step.step_index) || result.step_index !== step.step_index + 1 ||
        result.type !== "GENERIC" || !["DONE", "ERROR"].includes(result.status) || typeof result.content !== "string") continue;
    const wire = { isError: result.status === "ERROR", content: [{ type: "text", text: result.content }] };
    if (plan.receipt === "snapshot") drain = drainSnapshot(wireValue(wire));
    else if (plan.receipt === "retire") {
      const { busy, retireBusyStreak } = reduceRetireReceipt(wire, retirement);
      retirement = { retireBusyStreak, lastBlockers: busy };
    } else successorId = successorFromReceipt(plan.receipt, wire, input.conversationId) ?? successorId;
  }
  if (input.lastUserInput && input.lastUserInput !== lastInput) drain = inbound(input.lastUserInput).snapshot;
  // The hook has no context-window denominator. Don't invent one from model names.
  const tier = Math.max(tierFromUsage(messages, bytes), retirement.retireBusyStreak >= 2 ? retirement.retireBusyStreak : 0);
  return { tier, drain, successorId };
}

function guard(input) {
  const invocation = input.hookEventName === "PreInvocation";
  if (invocation && input.invocationNum > 0) return {};
  const id = createHash("sha256").update(input.conversationId).digest("hex");
  const dir = join(input.artifactDirectoryPath, "scratch", "pm-no-file-guard", id);
  const active = join(dir, "active");
  let log;
  const known = existsSync(active);
  if (!known && !marker.test(input.lastUserInput)) {
    log = transcript(input.transcriptPath);
    if (!log.steps.some(s => s?.type === "USER_INPUT" && marker.test(s.content))) return {};
  }
  try {
    if (!known) {
      mkdirSync(dir, { recursive: true });
      writeFileSync(active, "");
    }
    return evaluate(input, invocation, dir, log);
  } catch (error) {
    // A hook process error would allow the call. Once the role is known,
    // return an explicit decision instead of relying on the host's default.
    console.error("[pm-no-file-guard]", error.message);
    return invocation ? {} : deny("Cannot verify PM guard state. Restore transcript and scratch access.");
  }
}

function evaluate(input, invocation, dir, log) {
  const target = invocation ? undefined : classify(input.toolCall);
  if (!invocation && !target.code && !target.native) return target;
  const { tier, drain, successorId } = rotation(log ?? transcript(input.transcriptPath), input);
  if (invocation) {
    const notice = join(dir, "tier");
    const previous = existsSync(notice) ? Number(readFileSync(notice, "utf8")) : 0;
    if (previous === tier) return {};
    writeFileSync(notice, String(tier));
    if (!tier) return {};
    return { injectSteps: [{ systemMessage: { systemMessage: SECTIONS[tier] } }] };
  }
  if (target.native) return tier === 3 ? deny("Red handoff: coordinate retirement via workspace_api.") : {};
  const plan = planWorkspaceCall(target.code, tier, drain, successorId);
  if (plan.reason) return deny(plan.reason);
  if (tier === 2 && plan.invalidate && drain) {
    // Claim before execution: parallel creates cannot share one permit.
    try { writeFileSync(join(dir, `used-${drain.sampledAt}`), "", { flag: "wx" }); }
    catch (error) {
      if (error.code !== "EEXIST") throw error;
      const retry = planWorkspaceCall(target.code, tier, undefined, successorId);
      if (retry.reason) return deny(retry.reason);
    }
  }
  return {};
}

process.stdout.write(JSON.stringify(guard(JSON.parse(readFileSync(0, "utf8")))));
