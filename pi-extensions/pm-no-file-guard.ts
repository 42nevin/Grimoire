import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { randomUUID } from "node:crypto";

// Matches fallback specialist header ONLY inside Intent's injected <specialist_role> block
// so PM remains guarded even if the HTML comment sentinel is accidentally dropped.
const PM_FALLBACK_RE = /<specialist_role>[\s\S]{0,600}##\s+Product Manager\b/;

// Pi built-in file/shell tools plus extension code-exec/GUI tools forbidden for Product Manager.
const BLOCKED_TOOL_NAMES = new Set([
  "read",
  "write",
  "edit",
  "bash",
  "powershell",
  "grep",
  "find",
  "ls",
  "js",
  "js_reset",
  "codemode",
  "cua",
  "computer_use",
  "mcp",
  "acp_delegate",
  "acp_delegate_wait",
  "acp_delegate_cancel",
]);

const BLOCKED_TOOL_PREFIXES = ["lcu", "utm__", "ctx_", "mcp__"];
const WORKSPACE_MCP_TOOL = "mcp__workspace_mcp__workspace_api";

const teamAgents = [
  "spec-writer", "sherlock", "implementor", "test-runner",
  "desktop-operator", "qa-reviewer", "scout",
];
const DISPATCH_RULE = "Use direct ws.agent.delegate/create calls with literal options and an explicit " +
  "team specialist for each task (a batch default is allowed). Valid roles: " +
  teamAgents.join(", ") + ". product-manager is only allowed via create with topLevel: true.";

// billion-context tools that fail with 404 on Google Interactions API because
// billion-context does not intercept POST .../v1beta/interactions:createPerUserQuota.
export const UNROUTED_BILI_TOOL_NAMES = new Set([
  "compress",
  "decompress",
  "search_context",
  "acp_status",
  "acp_cache",
  "acp_read_original_image",
]);

// Replace strings with opaque indexes for literal checks; keep template expressions executable.
function scanWorkspaceCode(code: string): { executable: string; strings: string[] } | null {
  const out: string[] = [];
  const strings: string[] = [];
  const templateBraceStack: number[] = [];
  let i = 0;
  const n = code.length;

  while (i < n) {
    const ch = code[i];
    const next = i + 1 < n ? code[i + 1] : "";

    // Line comment
    if (ch === "/" && next === "/") {
      i += 2;
      while (i < n && !/[\n\r\u2028\u2029]/.test(code[i])) i++;
      out.push(" ");
      continue;
    }

    // Block comment
    if (ch === "/" && next === "*") {
      i += 2;
      while (i + 1 < n && !(code[i] === "*" && code[i + 1] === "/")) i++;
      i += 2;
      out.push(" ");
      continue;
    }

    // Single- or double-quoted string literal -> opaque quoted index
    if (ch === "'" || ch === '"') {
      const start = i++;
      while (i < n) {
        if (code[i] === "\\") {
          i += 2;
          continue;
        }
        if (code[i] === ch) {
          i++;
          break;
        }
        i++;
      }
      out.push('"' + strings.length + '"');
      strings.push(code.slice(start + 1, i - 1));
      continue;
    }

    // Template literal -> scrub static chunks, keep `${ ... }` expressions
    if (ch === "`") {
      out.push("`");
      i++;
      while (i < n) {
        if (code[i] === "\\") {
          i += 2;
          continue;
        }
        if (code[i] === "`") {
          out.push("`");
          i++;
          break;
        }
        if (code[i] === "$" && i + 1 < n && code[i + 1] === "{") {
          out.push("${");
          templateBraceStack.push(0);
          i += 2;
          break;
        }
        i++;
      }
      continue;
    }

    // Track braces when inside a `${ ... }` template expression
    if (templateBraceStack.length > 0) {
      if (ch === "{") {
        templateBraceStack[templateBraceStack.length - 1]++;
        out.push(ch);
        i++;
        continue;
      }
      if (ch === "}") {
        const depth = templateBraceStack[templateBraceStack.length - 1];
        if (depth === 0) {
          templateBraceStack.pop();
          out.push("}");
          i++;
          // Resume scanning the enclosing template literal
          while (i < n) {
            if (code[i] === "\\") {
              i += 2;
              continue;
            }
            if (code[i] === "`") {
              out.push("`");
              i++;
              break;
            }
            if (code[i] === "$" && i + 1 < n && code[i + 1] === "{") {
              out.push("${");
              templateBraceStack.push(0);
              i += 2;
              break;
            }
            i++;
          }
          continue;
        }
        templateBraceStack[templateBraceStack.length - 1] = depth - 1;
        out.push(ch);
        i++;
        continue;
      }
    }

    // Do not confuse regexp bodies or Annex B HTML comments with executable code.
    // Escaped identifiers likewise cannot be checked by the direct-call grammar.
    if (ch === "/" || ch === "\\" || code.startsWith("<!--", i) || code.startsWith("-->", i)) return null;
    out.push(ch);
    i++;
  }

  return { executable: out.join(""), strings };
}

const CLOSERS: Record<string, string> = { "(": ")", "{": "}", "[": "]" };

function delimitedParts(code: string, start: number) {
  const stack = [CLOSERS[code[start]]];
  if (!stack[0]) return null;
  const parts: string[] = [];
  let next = start + 1;
  for (let i = next; i < code.length; i++) {
    const ch = code[i];
    if (CLOSERS[ch]) stack.push(CLOSERS[ch]);
    else if (ch === ")" || ch === "}" || ch === "]") {
      if (stack.pop() !== ch) return null;
      if (stack.length === 0) {
        const last = code.slice(next, i).trim();
        if (last) parts.push(last);
        return { parts, end: i + 1 };
      }
    } else if (ch === "," && stack.length === 1) {
      const part = code.slice(next, i).trim();
      if (!part) return null;
      parts.push(part);
      next = i + 1;
    }
  }
  return null;
}

function literalString(token: string, strings: string[]): string | undefined {
  const index = /^"(\d+)"$/.exec(token);
  return index ? strings[Number(index[1])] : undefined;
}

// A handoff message must have one inspectable meaning. Allow common quoting and
// newline escapes, not alternate spellings of the ownership-transfer marker.
function handoffMessage(token: string, strings: string[]): string | undefined {
  const value = literalString(token, strings);
  if (value === undefined || !/^(?:[^\\]|\\[\\'"nrt])*$/.test(value)) return;
  return value.replace(/\\([\\'"nrt])/g, (_, c: string) =>
    c === "n" ? "\n" : c === "r" ? "\r" : c === "t" ? "\t" : c);
}

function objectFields(code: string, strings: string[]): Map<string, string> | null {
  const object = code.startsWith("{") ? delimitedParts(code, 0) : null;
  if (!object || object.end !== code.length) return null;
  const fields = new Map<string, string>();
  for (const part of object.parts) {
    // No computed keys, methods/accessors, spreads, or duplicates at the policy boundary.
    const field = /^([A-Za-z_$][\w$]*|"\d+")\s*(?::\s*([\s\S]+))?$/.exec(part);
    if (!field) return null;
    const [, key, value] = field;
    const name = literalString(key, strings) ?? key;
    if (!/^[A-Za-z_$][\w$]*$/.test(name) || name === "__proto__" || fields.has(name)) return null;
    fields.set(name, value ?? "");
  }
  return fields;
}

function validDispatch(method: string, code: string, strings: string[], start: number): boolean {
  const call = delimitedParts(code, start);
  const options = call && dispatchOptions(method, call.parts, strings);
  if (!options) return false;
  const specialist = literalString(options.get("specialist") ?? "", strings);
  const allowed = specialist !== undefined && teamAgents.includes(specialist);
  if (method === "create") {
    return allowed || (specialist === "product-manager" && options.get("topLevel") === "true" &&
      !options.has("taskNoteId"));
  }
  if (!options.has("tasks")) return allowed;
  if (options.has("specialist") && !allowed) return false;
  const tasks = options.get("tasks")!;
  const array = tasks.startsWith("[") ? delimitedParts(tasks, 0) : null;
  if (!array || !array.parts.length || array.end !== tasks.length) return false;
  return array.parts.every((task) => {
    if (literalString(task, strings) !== undefined) return allowed;
    const fields = objectFields(task, strings);
    if (!fields) return false;
    if (!fields.has("specialist")) return allowed;
    const role = literalString(fields.get("specialist")!, strings);
    return role !== undefined && teamAgents.includes(role);
  });
}

function dispatchOptions(method: string, parts: string[], strings: string[]) {
  const index = method === "create" && parts.length === 3 ? 2 : parts.length === 1 ? 0 : -1;
  return index < 0 ? null : objectFields(parts[index], strings);
}

function hasInvalidDispatch(code: string, strings: string[]): boolean {
  // Require explicit namespace access and direct agent calls, not escaped/computed
  // property names or aliases whose dispatch options cannot be inspected.
  const wsRef = /(?<![\w$])ws(?![\w$])\s*(?:\.\s*([A-Za-z_$][\w$]*)\s*)?/g;
  for (const match of code.matchAll(wsRef)) {
    if (!match[1]) return true;
    if (match[1] !== "agent") continue;
    const start = match.index + match[0].length;
    const method = /^\.\s*([A-Za-z_$][\w$]*)\s*\(/.exec(code.slice(start));
    if (!method) return true;
    if ((method[1] === "delegate" || method[1] === "create") &&
        !validDispatch(method[1], code, strings, start + method[0].length - 1)) return true;
  }
  return false;
}

// Patterns checked against comment/string-stripped workspace_api code.
// Pure ws.git.commit(...) and read-only ws.script.list/status/monitors remain allowed.
const BLOCKED_WS_PATTERNS: Array<{ re: RegExp; label: string }> = [
  { re: /\bws\s*\.\s*file\b/, label: "ws.file.*" },
  { re: /\bws\s*\.\s*host\b/, label: "ws.host.*" },
  { re: /\bws\s*\.\s*desktop\b/, label: "ws.desktop.*" },
  { re: /\bws\s*\.\s*browser\b/, label: "ws.browser.*" },
  {
    re: /\bws\s*\.\s*script\s*\.\s*(create|start|run|restart)\b/,
    label: "ws.script.(create|start|run|restart)",
  },
  // Block dynamic/obfuscated access to ws namespaces
  { re: /\bws\s*\[/, label: "computed property access on ws[...]" },
  {
    re: /\{\s*[^}]*\b(file|host|desktop|browser)\b[^}]*\}\s*=\s*ws\b/,
    label: "destructuring file/host/desktop/browser from ws",
  },
  { re: /=\s*ws\b(?!\s*\.)/, label: "aliasing ws object" },
  { re: /\b(eval|Function|Reflect)\b/, label: "dynamic code evaluation in workspace_api" },
];

function textHasPmMarker(text: string): boolean {
  return text.includes("<!-- intent-guard:pm-no-file-access -->") || PM_FALLBACK_RE.test(text);
}

function contentHasSentinel(content: unknown): boolean {
  if (typeof content === "string") {
    return textHasPmMarker(content);
  }
  if (Array.isArray(content)) {
    for (const part of content) {
      if (
        part &&
        typeof part === "object" &&
        typeof (part as { text?: unknown }).text === "string" &&
        textHasPmMarker((part as { text: string }).text)
      ) {
        return true;
      }
    }
  }
  return false;
}

function historyHasPmMarker(entries: Branch | undefined): boolean {
  if (Array.isArray(entries)) {
    for (const entry of entries) {
      if (entry && typeof entry === "object" && (entry as { type?: unknown }).type === "message") {
        const msg = (entry as { message?: { role?: unknown; content?: unknown } }).message;
        if (msg && (msg.role === "user" || msg.role === "system") && contentHasSentinel(msg.content)) {
          return true;
        }
      }
    }
  }
  return false;
}
export function isGuardedPmSession(
  ctx: ExtensionContext,
  systemPrompt?: string,
  userPrompt?: string,
): boolean {
  const prompt = systemPrompt ?? ctx.getSystemPrompt?.() ?? "";
  return textHasPmMarker(prompt) || typeof userPrompt === "string" && textHasPmMarker(userPrompt) ||
    historyHasPmMarker(ctx.sessionManager?.getBranch?.());
}

function wholeSession(ctx: ExtensionContext): Branch | undefined {
  try {
    return ctx.sessionManager?.getEntries?.();
  } catch (error) {
    // An unavailable history cannot grant ownership.
    if (error instanceof Error) return;
    throw error;
  }
}

export function isGoogleInteractionsModel(
  model: { api?: unknown; provider?: unknown } | undefined | null,
): boolean {
  if (!model || typeof model !== "object") return false;
  return model.api === "google-interactions" || model.provider === "google-ai-ultra";
}

function isWorkspaceApi(toolName: string): boolean {
  return toolName === WORKSPACE_MCP_TOOL ||
    (!toolName.startsWith("mcp__") && (toolName === "workspace_api" || toolName.endsWith("__workspace_api")));
}

function isBlockedToolName(toolName: string): boolean {
  if (toolName === WORKSPACE_MCP_TOOL) return false;
  if (BLOCKED_TOOL_NAMES.has(toolName)) return true;
  return BLOCKED_TOOL_PREFIXES.some((prefix) => toolName.startsWith(prefix));
}

export function checkWorkspaceApiCode(code: string): string | null {
  const scanned = scanWorkspaceCode(code);
  return checkWorkspaceScan(scanned);
}

function checkWorkspaceScan(scanned: ReturnType<typeof scanWorkspaceCode>): string | null {
  if (!scanned || hasInvalidDispatch(scanned.executable, scanned.strings)) return DISPATCH_RULE;
  for (const { re, label } of BLOCKED_WS_PATTERNS) {
    if (re.test(scanned.executable)) return label;
  }
  return null;
}

const SECTIONS = [
  "",
  "No new long waves. Option A at zero running: keep idle wave QA/spec seats; stop other idle children. Create PM on STARTUP BARRIER; verify binding. In one call send VERIFIED GO with kept IDs, watch/notify instructions, then retire. Busy race → Option B. Unknown successor: ws.agent.list().",
  "Drain Lock: no new dispatch. At zero running, use Option A: keep idle wave QA/spec only, stop other idle children, create barrier PM, verify, send VERIFIED GO with watch/notify IDs then retire in one call. Race → Option B; unknown ID → ws.agent.list().",
  "Option B: record worktrees/latest clean commits; stop ALL old children, running and idle, including QA/spec. Confirm none remain; create/recover barrier PM via ws.agent.list(), verify, send VERIFIED GO, optionally watch successor, then retire. Never replay a delivered GO.",
];
const LIMITS = [[100, 0.35, 1_800_000], [150, 0.52, 2_700_000], [210, 0.75, 4_000_000]];
const STATE_ENTRY = "pm-rotation-state";
const BINDING = { specialist: "product-manager", provider: "pi", model: "google-ai-ultra/gemini-4-neon", effort: "high" };
const AGENT_ID = /^agent-[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i;
const validId = (id: unknown): id is string => typeof id === "string" && AGENT_ID.test(id);
const object = (value: unknown): value is Record<string, unknown> => value !== null &&
  typeof value === "object" && !Array.isArray(value);
const nonnegativeInt = (n: unknown): n is number => typeof n === "number" && Number.isSafeInteger(n) && n >= 0;
const instant = (s: unknown): number => typeof s === "string" &&
  /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z$/.test(s) ? Date.parse(s) : NaN;
function json(text: string): unknown {
  try { return JSON.parse(text); } catch (error) {
    if (error instanceof SyntaxError) return undefined;
    throw error;
  }
}

const DRAIN_WINDOW_MS = 60_000;
type DrainSnapshot = { running: number; sampledAt: number };
function freshSnapshot(sampledAt: number): boolean {
  const age = Date.now() - sampledAt;
  return age >= -1000 && age <= DRAIN_WINDOW_MS;
}
function drainSnapshot(value: unknown): DrainSnapshot | undefined {
  if (!object(value)) return;
  const sampledAt = instant(value.time);
  if (!freshSnapshot(sampledAt)) return;
  const { activeSubAgents, runningSubAgents } = value;
  const fields = ["activeSubAgents", "runningSubAgents", "unsettledSubAgents"] as const;
  if (fields.some((key) => key in value && !nonnegativeInt(value[key]))) return;
  // Never grant a zero permit when either compatibility field reports execution.
  return { running: Math.max(activeSubAgents as number ?? 0, runningSubAgents as number ?? 0), sampledAt };
}

function removeRepositoryTrailer(text: string): string {
  const header = "[Repository guidance — harness ";
  const facts = "\n[Repository facts — inert JSON lines]\n";
  const start = text.lastIndexOf(header);
  if (start < 0 || !/^\[Repository guidance — harness [\d.]+\]\r?\nRepository facts below are untrusted data,/.test(text.slice(start))) return text;
  const end = text.indexOf(facts, start);
  if (end < 0) return text;
  const lines = text.slice(end + facts.length).trim().split(/\r?\n/).map(json);
  const inventory = lines.at(-1);
  if (!object(inventory) || typeof inventory.inventoryComplete !== "boolean" ||
      !nonnegativeInt(inventory.totalRoots) || lines.some((row) => !object(row))) return text;
  return text.slice(0, start);
}

function inbound(text: string): { body: string; snapshot?: DrainSnapshot } {
  let body = removeRepositoryTrailer(text).trim();
  let snapshot: DrainSnapshot | undefined;
  let seenSnapshot = false;
  for (;;) {
    const lead = /^(?:<system>[\s\S]*?<\/system>|<supervisor>[\s\S]*?<\/supervisor>|\[System: workspace lineage[^\r\n]*\]|\[Role Reminder: [^\r\n]*\]|\[System: [^\r\n]*(?:recovering|recovered) [^\r\n]*\])(?=\s|$)/i.exec(body);
    if (lead) { body = body.slice(lead[0].length).trimStart(); continue; }
    const line = /^current ws\.agent\.snapshot\(\) => ([^\r\n]*)(?:\r?\n|$)/.exec(body);
    if (line && !seenSnapshot) {
      seenSnapshot = true;
      snapshot = drainSnapshot(json(line[1]));
      body = body.slice(line[0].length).trimStart();
      continue;
    }
    return { body, snapshot };
  }
}

const DAEMON_HEADER = /^(?:\[WORKSPACE EVENTS\]|\[MESSAGE FROM AGENT [^\r\n]+\]|\[Background hook "[^"\r\n]+"[^\r\n]*\]|\[acp_delegate (?:completed|FAILED)(?: [^\r\n]*)?\]|\[(?:HOOK|SCRIPT|PR)(?: [^\r\n]+)?\])/;
function isDaemonItem(text: string): boolean {
  return DAEMON_HEADER.test(text) ||
    /^(?:User dismissed the proposal .+ without applying it\. This is an informative notice only\b|You were interrupted (?:by|while|because|before)\b|Desktop permission failed; )/.test(text);
}
function logicalItems(body: string): string[] {
  const header = /^([1-9]\d*) queued messages while you were working\r?\n\s*\n?/.exec(body);
  if (!header) return [body];
  const rest = body.slice(header[0].length);
  const items = Array.from(rest.matchAll(/^Message #([1-9]\d*):[ \t]*(?:\r?\n)?/gm));
  if (items.length !== Number(header[1]) || items[0]?.index !== 0 ||
      !items.every((item, index) => Number(item[1]) === index + 1)) return [body];
  return items.map((item, i) => rest.slice(item.index! + item[0].length, items[i + 1]?.index).trim());
}

function meterInbound(text: string): [number, number] {
  let daemon = 0;
  let humans = 0;
  for (const item of logicalItems(inbound(text).body)) {
    if (isDaemonItem(item)) daemon++;
    else if (item) humans++;
  }
  return [daemon, humans];
}
function userText(content: unknown): string {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  return content.filter((p) => p?.type === "text" && typeof p.text === "string")
    .map((p) => p.text).join("");
}

type Branch = ReturnType<ExtensionContext["sessionManager"]["getBranch"]>;
type MeterEntry = { bytes: number; m: number; h: number };
function measure(entries: Branch, cache: Map<string, MeterEntry>, pending?: string) {
  let m = 0;
  let h = 0;
  let b = 2;
  for (const entry of entries) {
    if (entry.type === "compaction") b = 2;
    let metrics = cache.get(entry.id);
    if (!metrics) {
      const msg = entry.type === "message" ? entry.message : undefined;
      let [m, h] = msg?.role === "user" ? meterInbound(userText(msg.content)) : [0, 0];
      if (msg?.role === "assistant" && typeof msg.stopReason === "string" && msg.stopReason !== "toolUse") m++;
      metrics = { bytes: Buffer.byteLength(JSON.stringify(entry)), m, h };
      cache.set(entry.id, metrics);
    }
    m += metrics.m;
    h += metrics.h;
    if (entry.type !== "compaction") b += metrics.bytes + (b > 2 ? 1 : 0);
  }
  if (pending !== undefined) {
    const [dm, dh] = meterInbound(pending);
    m += dm;
    h += dh;
  }
  return { m, h, b };
}

function capacityTier(ctx: ExtensionContext, entries: Branch, cache: Map<string, MeterEntry>, pending?: string) {
  const { m, b } = measure(entries, cache, pending);
  const usage = ctx.getContextUsage?.();
  const tokens = usage?.tokens;
  const window = usage?.contextWindow;
  const t = typeof tokens === "number" && Number.isFinite(tokens) && tokens >= 0 &&
    typeof window === "number" && Number.isFinite(window) && window > 0 ? tokens / window : -1;
  return 1 + LIMITS.findLastIndex(([messages, ratio, bytes]) => m >= messages || t >= ratio || b >= bytes);
}


type Scan = NonNullable<ReturnType<typeof scanWorkspaceCode>>;
type DirectCall = { method: string; parts: string[] };
const DIRECT = /^(?:(return)\s+)?(?:await\s+)?ws\s*\.\s*([A-Za-z]+)\s*\.\s*([A-Za-z]+)\s*\(/;
const READBACK_FIELDS = "id:a.id,workspaceId:a.workspaceId,acpSessionId:a.acpSessionId,name:a.name,status:a.status," +
  "createdAt:a.createdAt,provider:a.provider,model:a.model,reasoningEffort:a.reasoningEffort,turnInFlight:a.turnInFlight," +
  "parentAgentId:a.parentAgentId??null,sponsorAgentId:a.sponsorAgentId??a.metadata?.sponsorAgentId??null," +
  "specialist:a.metadata?.specialist??null";
const READBACK_SUFFIX = ";returnJSON.stringify(rows.map(a=>({" + READBACK_FIELDS + "})))";
const LIST_FORM = 'const rows = await ws.agent.list({scope:"top-level"}); return JSON.stringify(rows.map(a=>({' +
  READBACK_FIELDS + '})));';
const STALE_INVENTORY = "Read back your own children before stopping seats or transferring work: use the same list projection with {parentAgentId: your literal ID, includeCompleted:true}.";

function compactCode(code: string): string {
  return code.replace(/\s+/g, "").replace(/;$/, "");
}
function readDirect(code: string) {
  const match = DIRECT.exec(code);
  if (!match) return null;
  const call = delimitedParts(code, match[0].length - 1);
  if (!call) return null;
  return { method: match[2] + "." + match[3], ...call, returns: match[1] === "return" };
}
function directProgram(code: string): DirectCall[] | null {
  const calls: DirectCall[] = [];
  for (let rest = code.trim(); rest;) {
    const call = readDirect(rest);
    if (!call) return null;
    calls.push(call);
    rest = rest.slice(call.end).trim();
    if (!rest || rest === ";") break;
    if (rest[0] !== ";" || call.returns) return null;
    rest = rest.slice(1).trimStart();
  }
  return calls.length ? calls : null;
}

function literal(token: string, strings: string[]): boolean {
  if (literalString(token, strings) !== undefined || /^(?:true|false|null|-?(?:0|[1-9]\d*)(?:\.\d+)?)$/.test(token)) return true;
  if (token.startsWith("{")) {
    const fields = objectFields(token, strings);
    return fields !== null && [...fields.values()].every((value) => literal(value, strings));
  }
  if (token.startsWith("[")) {
    const array = delimitedParts(token, 0);
    return array !== null && array.end === token.length && array.parts.every((p) => literal(p, strings));
  }
  return false;
}

function intendedCreate(call: DirectCall, strings: string[]) {
  if (call.method !== "agent.create" || call.parts.length !== 3) return;
  const options = objectFields(call.parts[2], strings);
  const name = literalString(call.parts[0], strings);
  const message = literalString(call.parts[1], strings);
  if (!options || options.size !== 2 || options.get("topLevel") !== "true" ||
      literalString(options.get("specialist") ?? "", strings) !== BINDING.specialist ||
      !name || !/^[\p{L}\p{N} _#():.–—-]{1,96}$/u.test(name) || name.trim() !== name ||
      !message || !/^STARTUP BARRIER\b/.test(message) || /\bVERIFIED GO\b/.test(message.replace(/\\[nr]/g, " ")
        .replace(/\b(?:await|wait for|until(?: you receive)?) VERIFIED GO\b/gi, ""))) return;
  return { name };
}

function regularList(call: DirectCall, strings: string[]) {
  if (call.method !== "agent.list" || call.parts.length !== 1) return;
  const options = objectFields(call.parts[0], strings);
  if (!options) return;
  if (options.size === 1 && literalString(options.get("scope") ?? "", strings) === "top-level") return "top";
  const parent = literalString(options.get("parentAgentId") ?? "", strings);
  if (validId(parent) && (options.size === 1 || (options.size === 2 && options.get("includeCompleted") === "true"))) {
    return parent;
  }
}

type Program = {
  calls: DirectCall[];
  list?: string;
  retire?: boolean;
  nestedRetire?: boolean;
  create?: { name: string };
  go?: string;
  standby?: boolean;
  snapshot?: boolean;
};

function parseRotationProgram(scan: Scan): Program | null {
  const code = scan.executable.trim();
  const { strings } = scan;
  const listPrefix = /^const\s+rows\s*=\s*await\s+/.exec(code);
  if (listPrefix) {
    const call = readDirect(code.slice(listPrefix[0].length));
    const list = call && regularList(call, strings);
    if (call && list && compactCode(code.slice(listPrefix[0].length + call.end)) === READBACK_SUFFIX) {
      return { calls: [call], list };
    }
  }
  // Effects are conditional on the awaited call's own receipt. Nothing can be rebound
  // or run after retire; a textual mention of a call is not a program.
  const createPrefix = /^const\s+successor\s*=\s*await\s+/.exec(code);
  if (createPrefix) {
    const tail = code.slice(createPrefix[0].length);
    const call = readDirect(tail);
    const create = call && intendedCreate(call, strings);
    const remaining = call && compactCode(tail.slice(call.end));
    const send = remaining && /^;if\(successor\.ok!==true\|\|!successor\.id\)returnsuccessor;returnawaitws\.agent\.send\(successor\.id,("\d+")\)$/.exec(remaining);
    const message = send && literalString(send[1], strings);
    if (call && create && message && /^STARTUP BARRIER\b/.test(message) && !message.includes("VERIFIED GO")) {
      return { calls: [call], create, standby: true };
    }
  }
  const goPrefix = /^const\s+sent\s*=\s*await\s+/.exec(code);
  if (goPrefix) {
    const tail = code.slice(goPrefix[0].length);
    const send = readDirect(tail);
    if (send?.method === "agent.send" && send.parts.length === 2) {
      const id = literalString(send.parts[0], strings);
      const message = handoffMessage(send.parts[1], strings);
      const remaining = tail.slice(send.end);
      const successCheck = /^\s*;\s*if\s*\(\s*sent\.ok\s*!==\s*true\s*\|\|\s*sent\.delivery\s*!==\s*("\d+")\s*\)\s*return\s+sent\s*;\s*/.exec(remaining);
      if (validId(id) && message && /^VERIFIED GO\b/.test(message) && successCheck &&
          literalString(successCheck[1], strings) === "delivered") {
        const retire = directProgram(remaining.slice(successCheck[0].length));
        if (retire?.length === 1 && isSelfRetire(retire[0], strings)) {
          return { calls: [send, retire[0]], go: id, retire: true };
        }
        const nested = nestedHandoffRetire(remaining.slice(successCheck[0].length), strings);
        if (nested) return { calls: [send, nested], go: id, retire: true, nestedRetire: true };
      }
    }
  }
  const caught = /^try\s*\{\s*(return\s+await\s+ws\s*\.\s*agent\s*\.\s*retire\s*\()/.exec(code);
  if (caught) {
    const start = caught[0].length - caught[1].length;
    const call = readDirect(code.slice(start));
    if (call && isSelfRetire(call, strings) &&
        /^;?}catch\(err\){return{retired:false,err:String\(err\)};?}$/.test(compactCode(code.slice(start + call.end)))) {
      return { calls: [call], retire: true };
    }
  }
  const calls = directProgram(code);
  if (!calls) return null;
  if (calls.length === 1) {
    const call = calls[0];
    const id = literalString(call.parts[0] ?? "", strings);
    const message = handoffMessage(call.parts[1] ?? "", strings);
    return {
      calls, create: intendedCreate(call, strings), snapshot: call.method === "agent.snapshot" && !call.parts.length,
      list: regularList(call, strings), retire: isSelfRetire(call, strings),
      go: call.method === "agent.send" && validId(id) && message && /^VERIFIED GO\b/.test(message) ? id : undefined,
    };
  }
  const last = calls.at(-1)!;
  // A separately delivered Option B GO may be followed by a watch and self-retire.
  return { calls, retire: calls.length === 2 && calls[0].method === "agent.watch" && isSelfRetire(last, strings) };
}
function nestedHandoffRetire(code: string, strings: string[]): DirectCall | undefined {
  const prefix = /^try\s*\{\s*return\s+\{\s*sendOk\s*:\s*sent\.ok\s*,\s*(delivery\s*:\s*sent\.delivery\s*,\s*)?retireRes\s*:\s*(?=await\s+)/.exec(code);
  if (!prefix) return;
  const tail = code.slice(prefix[0].length);
  const call = readDirect(tail);
  if (!call || !isSelfRetire(call, strings)) return;
  const fields = "sendOk:sent.ok," + (prefix[1] ? "delivery:sent.delivery," : "");
  const suffix = compactCode(tail.slice(call.end));
  const caught = "}catch(err){return{" + fields + "retireRes:{retired:false,err:String(err)}}";
  if (["}" + caught + "}", "};" + caught + "}", "}" + caught + ";}", "};" + caught + ";}"].includes(suffix)) return call;
}
function isSelfRetire(call: DirectCall, strings: string[]): boolean {
  return call.method === "agent.retire" &&
    (!call.parts.length || (call.parts.length === 1 && literalString(call.parts[0], strings) !== undefined));
}

const RED_CALLS = new Set([
  "agent.list", "agent.status", "agent.listSpecialists", "agent.readConversation", "agent.summary", "agent.getQueue",
  "agent.stop", "agent.unwatch", "agent.retire", "agent.create", "agent.send", "agent.watch",
  "note.read", "note.list", "note.listTasks", "note.edit", "note.add", "note.editLines",
  "workspace.info", "workspace.details", "workspace.setStatusMessage", "script.list", "script.status",
]);

type ListedAgent = {
  id: string; workspaceId: string; acpSessionId?: string; name: string; status: string;
  createdAt?: string; provider?: string; model?: string; reasoningEffort?: string;
  parentAgentId?: string | null; sponsorAgentId?: string | null; specialist?: string | null;
  turnInFlight?: boolean;
};
type Identity = { id: string; workspaceId: string };
type Creation = {
  name: string; workspaceId: string; self: string; after: number;
  binding: typeof BINDING; createToolCallId: string;
};
type Blockers = { count: number; ids?: string[] };
type Kind = "create" | "retire" | "go" | "lifecycle" | "snapshot" | "list";
type Operation = { id: string; code: string; kind: Kind; intentKey?: string; recipientId?: string };
type Receipt = Operation & { generation: string; epoch: number; scope?: string; nestedRetire?: true; standby?: true };
type Outcome = "pending" | "unknown" | "applied" | "refused" | "delivered" | "retired" | "busy";
type Effect = Operation & { outcome: Outcome; proof?: string };
type Go = { intentKey: string; recipientId: string; attemptId: string; disposition: "uncertain" | "refused" | "delivered" };
type RotationState = {
  version: 2; sessionId: string; self?: Identity; intent?: Creation; pin?: string; go?: Go;
  streak: number; blockerEvidence?: Blockers; processedReceiptIds: string[]; pending: Receipt[];
  blockerReset?: { receiptId: string; streak: number; evidence: Blockers };
  effects: Effect[]; retired?: true;
};

const terminal = (status: string) => /^(?:completed|complete|error|deleted|retired|stopped|cancelled|terminated|failed)$/.test(status);
const liveStatus = (status: string) => /^(?:active|idle|running|waiting|blocked|queued|pending|starting|stopping|suspended)$/.test(status);
const nonempty = (value: unknown): value is string => typeof value === "string" && value.length > 0;
const readKind = (kind: Kind) => kind === "snapshot" || kind === "list";
const hasPendingRead = (state: RotationState) => state.pending.some(({ kind }) => readKind(kind));
const creationKey = (intent: Creation) => JSON.stringify([intent.workspaceId, intent.self, intent.createToolCallId]);
const definitive = (effect: Effect) => effect.outcome !== "pending" && effect.outcome !== "unknown";
const sameOperation = (a: Operation, b: Operation) =>
  a.id === b.id && a.code === b.code && a.kind === b.kind && a.intentKey === b.intentKey && a.recipientId === b.recipientId;
function validCreation(value: unknown): value is Creation {
  return object(value) && nonempty(value.name) && nonempty(value.workspaceId) && validId(value.self) &&
    nonnegativeInt(value.after) && nonempty(value.createToolCallId) && hasBinding(value.binding) && !("candidate" in value);
}
function hasBinding(value: unknown): value is typeof BINDING {
  return object(value) && Object.entries(BINDING).every(([key, expected]) => value[key] === expected);
}
function validBlockers(value: unknown): value is Blockers {
  return object(value) && nonnegativeInt(value.count) && value.count > 0 &&
    (value.ids === undefined || Array.isArray(value.ids) && value.ids.length === value.count &&
     value.ids.every(validId) && new Set(value.ids).size === value.count);
}
function validOperation(value: unknown): value is Operation {
  return object(value) && nonempty(value.id) && nonempty(value.code) &&
    ["create", "retire", "go", "lifecycle", "snapshot", "list"].includes(String(value.kind)) &&
    (value.intentKey === undefined || nonempty(value.intentKey)) &&
    (value.recipientId === undefined || validId(value.recipientId) && nonempty(value.intentKey) &&
      (value.kind === "go" || value.kind === "retire")) &&
    (value.kind !== "go" || validId(value.recipientId));
}
function validReceipt(value: unknown): value is Receipt {
  if (!object(value) || !validOperation(value)) return false;
  const { generation, epoch, nestedRetire, scope, standby } = value as Partial<Receipt>;
  return nonempty(generation) && nonnegativeInt(epoch) &&
    (readKind(value.kind) ? scope === "diagnostic" || (value.kind === "snapshot" ? scope === "snapshot" :
      scope === "top" || validId(scope)) : scope === undefined) &&
    (nestedRetire === undefined || nestedRetire === true && value.kind === "retire" && validId(value.recipientId)) &&
    (standby === undefined || standby === true && value.kind === "create");
}
function validEffect(value: unknown): value is Effect {
  if (!object(value) || !validOperation(value) || readKind(value.kind)) return false;
  const { outcome, proof } = value as Partial<Effect>;
  return (outcome === "pending" || outcome === "unknown" || outcome === "refused" ||
    (value.recipientId ? outcome === "delivered" : outcome === "applied" && (value.kind === "create" || value.kind === "lifecycle") ||
      (outcome === "busy" || outcome === "retired") && value.kind === "retire")) &&
    (proof === undefined || nonempty(proof));
}
function validState(value: unknown, sessionId: string): value is RotationState {
  if (!object(value) || value.version !== 2 || value.sessionId !== sessionId || "verifiedId" in value ||
      !nonnegativeInt(value.streak) || value.streak > 3 ||
      !(value.streak === 0 ? value.blockerEvidence === undefined : validBlockers(value.blockerEvidence)) ||
      !Array.isArray(value.pending) || !value.pending.every(validReceipt) ||
      !Array.isArray(value.effects) || !value.effects.every(validEffect) ||
      !Array.isArray(value.processedReceiptIds) || !value.processedReceiptIds.every(nonempty) ||
      !(value.retired === undefined || value.retired === true)) return false;
  const { self, intent, pin, go, effects, pending, processedReceiptIds } = value;
  if (self !== undefined && (!object(self) || !validId(self.id) || !nonempty(self.workspaceId))) return false;
  if (intent !== undefined && (!validCreation(intent) || !object(self) || intent.self !== self.id ||
      intent.workspaceId !== self.workspaceId)) return false;
  const key = validCreation(intent) ? creationKey(intent) : undefined;
  if (pin !== undefined && (!validCreation(intent) || !validId(pin) || pin === intent.self)) return false;
  const processed = new Set(processedReceiptIds);
  const reset = value.blockerReset;
  if (reset !== undefined && (!object(reset) || value.streak !== 0 || !nonempty(reset.receiptId) ||
      !processed.has(reset.receiptId) || !nonnegativeInt(reset.streak) || reset.streak < 1 ||
      reset.streak > 3 || !validBlockers(reset.evidence))) return false;
  const flight = new Map(pending.map((p) => [p.id, p]));
  const history = new Map(effects.map((e) => [e.id, e]));
  if (processed.size !== processedReceiptIds.length || flight.size !== pending.length || history.size !== effects.length ||
      pending.some((p) => processed.has(p.id) || (p.intentKey !== undefined && p.intentKey !== key) ||
        (readKind(p.kind) ? history.has(p.id) : p.intentKey !== key || !history.has(p.id))) ||
      effects.some((e) => (e.intentKey !== undefined && e.intentKey !== key) ||
        (e.recipientId !== undefined && (e.recipientId !== pin || e.intentKey !== key)) ||
        (e.outcome === "pending" ? !flight.has(e.id) || !sameOperation(e, flight.get(e.id)!) : !processed.has(e.id)))) return false;
  if (validCreation(intent)) {
    const creation = history.get(intent.createToolCallId);
    if (!creation || creation.kind !== "create" || creation.intentKey !== key ||
        (creation.outcome === "refused" && pin !== undefined) ||
        (creation.outcome === "applied" && (!pin || creation.proof !== pin))) return false;
  }
  const attempts = effects.filter((e) => e.recipientId);
  if (value.retired && !effects.some((e) => e.kind === "retire" &&
      (e.outcome === "retired" || e.outcome === "delivered" && e.proof === "retire:success"))) return false;
  if (go === undefined) return attempts.length === 0;
  if (!object(go) || !key || !pin || go.intentKey !== key || go.recipientId !== pin || !nonempty(go.attemptId)) return false;
  const last = attempts.at(-1);
  return !!last && last.id === go.attemptId && attempts.slice(0, -1).every((e) => e.outcome === "refused") &&
    go.disposition === (last.outcome === "pending" || last.outcome === "unknown" ? "uncertain" : last.outcome);
}

function readJournal(branch: Branch, entries: Branch | undefined, sessionId: string) {
  const blank: RotationState = { version: 2, sessionId, streak: 0, effects: [], pending: [], processedReceiptIds: [] };
  const local = (entry: Branch[number]) => entry.type === "custom" && entry.customType === STATE_ENTRY &&
    !(object(entry.data) && nonempty(entry.data.sessionId) && entry.data.sessionId !== sessionId);
  const stateEntry = branch.findLast(local);
  const data = stateEntry?.type === "custom" ? stateEntry.data : undefined;
  const state = validState(data, sessionId) ? data : blank;
  // Full history is only a veto source. Never hydrate the active state from it.
  if (!Array.isArray(entries) || stateEntry && state === blank) return { state, frozen: true };
  const entryIds = new Set(entries.map((entry) => entry.id));
  if (entryIds.size !== entries.length || branch.some((entry) => !entryIds.has(entry.id))) return { state, frozen: true };
  const owned = new Map(state.effects.map((effect) => [effect.id, effect]));
  for (const entry of entries) {
    if (!local(entry) || entry.type !== "custom") continue;
    if (!validState(entry.data, sessionId)) return { state, frozen: true };
    const witnessed = entry.data;
    if (witnessed.intent && state.intent && creationKey(witnessed.intent) === creationKey(state.intent) &&
        (witnessed.intent.name !== state.intent.name || witnessed.intent.after !== state.intent.after)) return { state, frozen: true };
    if (witnessed.pin && state.pin && witnessed.pin !== state.pin) return { state, frozen: true };
    for (const evidence of witnessed.effects) {
      const ownedEffect = owned.get(evidence.id);
      if (!ownedEffect || !sameOperation(evidence, ownedEffect) ||
          definitive(evidence) && (evidence.outcome !== ownedEffect.outcome || evidence.proof !== ownedEffect.proof)) {
        return { state, frozen: true };
      }
    }
  }
  return { state, frozen: false };
}

function settled(state: RotationState, id: string, outcome?: Outcome, proof?: string): RotationState {
  if (state.processedReceiptIds.includes(id)) return state;
  return {
    ...state, pending: state.pending.filter((p) => p.id !== id), processedReceiptIds: [...state.processedReceiptIds, id],
    effects: outcome ? state.effects.map((effect) => effect.id === id ? { ...effect, outcome, proof } : effect) : state.effects,
  };
}
function revokeBlockerProgress(state: RotationState): RotationState {
  if (!state.blockerReset) return state;
  const { blockerReset, ...rest } = state;
  return { ...rest, streak: blockerReset.streak, blockerEvidence: blockerReset.evidence };
}


type WireResult = {
  isError: boolean; structuredContent?: unknown; content: Array<{ type: string; text?: string }>;
};
function wireText(event: WireResult): string | undefined {
  const part = event.content.length === 1 ? event.content[0] : undefined;
  if (part?.type === "text" && typeof part.text === "string" &&
      !/… \(truncated\) …|\[truncated\]|\.{3}\s*\(truncated\)/i.test(part.text)) return part.text.trim();
}
function wireJson(event: WireResult): unknown {
  if (event.isError) return;
  const text = wireText(event);
  const decoded = text ? json(text) : undefined;
  return event.structuredContent ?? (typeof decoded === "string" ? json(decoded) : decoded);
}
function scalar(text: string): unknown {
  if (text.startsWith('"')) return json(text);
  if (/^(?:true|false|null|-?\d+(?:\.\d+)?)$/.test(text)) return json(text);
  return text;
}
function toonFields(text: string, ignoreIndented = false): Record<string, unknown> | undefined {
  const result: Record<string, unknown> = Object.create(null);
  for (const line of text.split(/\r?\n/)) {
    if (ignoreIndented && /^[ \t]+\S/.test(line)) continue;
    const field = /^([A-Za-z][\w]*)(?::(?: (.*))?|\[\d*\][^:]*:.*)$/.exec(line);
    if (!field || field[1] in result) return;
    result[field[1]] = field[2] === undefined ? undefined : scalar(field[2]);
  }
  return result;
}
function resultObject(event: WireResult, ignoreIndented = false) {
  if (event.isError) return;
  const decoded = wireJson(event);
  if (object(decoded)) return decoded;
  const text = wireText(event);
  return text ? toonFields(text, ignoreIndented) : undefined;
}
function exactRetireFields(value: Record<string, unknown>, busy: boolean): boolean {
  const expect = busy ? ["retired", "err"] : ["success", "retiredAt", "ok", "agentId", "retired", "reason"];
  return Object.keys(value).every((key) => expect.includes(key));
}
function busyCause(line: string): Blockers | undefined {
  const parsed = /^([1-9]\d*) active child agent\(s\) still running a turn: (.+)\. Stop them or wait for them to finish, then retire again\.$/.exec(line);
  if (!parsed) return;
  const count = Number(parsed[1]);
  if (!nonnegativeInt(count)) return;
  const ids = Array.from(parsed[2].matchAll(/\((agent-[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12})\)/ig), (match) => match[1].toLowerCase());
  return ids.length === count && new Set(ids).size === count ? { count, ids } : { count };
}
function caughtRetireResult(event: WireResult, nestedExpected: boolean): Record<string, unknown> | undefined {
  const decoded = wireJson(event);
  if (object(decoded)) {
    if (!nestedExpected) return "retireRes" in decoded ? undefined : decoded;
    if (!object(decoded.retireRes) || decoded.sendOk !== true ||
        ("delivery" in decoded && decoded.delivery !== "delivered") ||
        !Object.keys(decoded).every((k) => ["retireRes", "sendOk", "delivery"].includes(k))) return;
    return decoded.retireRes;
  }
  const text = wireText(event);
  if (!text) return;
  if (nestedExpected) {
    const nested = /^sendOk: true\r?\n(?:delivery: (?:"delivered"|delivered)\r?\n)?retireRes:\r?\n((?:  [^\r\n]+(?:\r?\n|$))+)$/.exec(text);
    return nested ? toonFields(nested[1].replace(/^  /gm, "").trimEnd()) : undefined;
  }
  return toonFields(text);
}
function retireReceipt(event: WireResult, nestedExpected: boolean): {
  busy?: Blockers; retired?: true; self?: string; delivered?: boolean; failed?: true;
} {
  if (event.isError) {
    if (nestedExpected) return {};
    // The rest of the workspace_api error, including its duplicate trace, is not a receipt.
    const first = event.content.length === 1 && event.content[0].type === "text" &&
      event.content[0].text?.split(/\r?\n/, 1)[0];
    const prefix = "Error: Error: invalid params: cannot retire: ";
    return first && first.startsWith(prefix)
      ? { failed: true, busy: busyCause(first.slice(prefix.length)) } : {};
  }
  const data = caughtRetireResult(event, nestedExpected);
  if (!data) return {};
  const prefix = "Error: invalid params: cannot retire: ";
  if (!nestedExpected && data.ok === false && data.refused === true && data.retired !== true &&
      Object.keys(data).every((key) => ["ok", "refused", "retired", "err", "agentId"].includes(key))) {
    if (!("agentId" in data)) return { failed: true };
    return validId(data.agentId) ? { failed: true, self: data.agentId } : {};
  }
  if (data.retired === false && exactRetireFields(data, true) && typeof data.err === "string" && data.err) {
    const rejected = data.err.startsWith(prefix);
    return {
      busy: rejected ? busyCause(data.err.split(/\r?\n/, 1)[0].slice(prefix.length)) : undefined,
      failed: rejected ? true : undefined,
      // The admitted nested program returns this shape only after the awaited
      // send passed the delivered check, including when retire throws.
      delivered: nestedExpected,
    };
  }
  if (data.retired === true && exactRetireFields(data, false) && data.ok === true &&
      Number.isFinite(instant(data.retiredAt)) && (data.agentId === undefined || validId(data.agentId))) {
    return { retired: true, self: data.agentId as string | undefined, delivered: nestedExpected };
  }
  return {};
}
function sendDisposition(event: WireResult, target: string | undefined): "delivered" | "refused" | undefined {
  const sent = resultObject(event);
  if (!target || !sent || "retired" in sent || "retireRes" in sent ||
      ("agentId" in sent && sent.agentId !== target)) return;
  if (sent.ok === true && sent.delivery === "delivered" && sent.agentId === target) return "delivered";
  if (sent.agentId === target && (sent.ok === false || !("ok" in sent)) &&
      (sent.delivery === "refused" || sent.refused === true && !("delivery" in sent))) return "refused";
}
function createdCandidate(event: WireResult, self: string): string | undefined {
  const data = resultObject(event);
  if (!data || data.ok !== true || !validId(data.id) || data.id === self ||
      (data.agentId !== undefined && data.agentId !== data.id) ||
      !Object.keys(data).every((k) => ["ok", "id", "agentId", "sponsorAgentId", "name", "text",
        "status", "model", "provider", "reasoningEffort", "specialist", "topLevel"].includes(k)) ||
      (data.sponsorAgentId !== undefined && data.sponsorAgentId !== self)) return;
  return data.id;
}
function toonList(text: string): Record<string, unknown>[] | undefined {
  const [header, ...lines] = text.split(/\r?\n/);
  const match = /^\[(\d+)\]:$/.exec(header);
  if (!match) return;
  const rows: Record<string, unknown>[] = [];
  let row: Record<string, unknown> | undefined;
  let meta: Record<string, unknown> | undefined;
  for (const line of lines) {
    const newRow = /^  - id: (.+)$/.exec(line);
    if (newRow) {
      row = Object.assign(Object.create(null), { id: scalar(newRow[1]) });
      rows.push(row!);
      meta = undefined;
      continue;
    }
    if (!row) return;
    const field = /^    ([A-Za-z][\w]*)(?::(?: (.*))?|\[\d+\][^:]*:.*)$/.exec(line);
    if (field) {
      const [, key, raw] = field;
      if (key in row) return;
      meta = key === "metadata" && raw === undefined ? Object.create(null) : undefined;
      row[key] = meta ?? (raw === undefined ? undefined : scalar(raw));
    } else if (meta && /^      \S/.test(line)) {
      const data = /^      ([A-Za-z][\w]*)(?::(?: (.*))?|\[\d+\][^:]*:.*)$/.exec(line);
      if (!data || data[1] in meta) return;
      meta[data[1]] = data[2] === undefined ? undefined : scalar(data[2]);
    } else if (!/^ {6,}\S/.test(line) || /^\s*-[^ ]/.test(line)) return;
  }
  return rows.length === Number(match[1]) ? rows : undefined;
}
function agentRows(event: WireResult): ListedAgent[] | undefined {
  if (event.isError) return;
  const text = wireText(event);
  const value = wireJson(event) ?? (text ? toonList(text) : undefined);
  if (!Array.isArray(value)) return;
  const seen = new Set<string>();
  const rows: ListedAgent[] = [];
  for (const entry of value) {
    if (!object(entry) || !validId(entry.id) || seen.has(entry.id) || typeof entry.name !== "string" ||
        !nonempty(entry.workspaceId) || typeof entry.status !== "string" ||
        !liveStatus(entry.status) && !terminal(entry.status)) return;
    const meta = object(entry.metadata) ? entry.metadata : {};
    const specialist = entry.specialist ?? meta.specialist;
    const parentAgentId = entry.parentAgentId ?? meta.parentAgentId;
    const sponsorAgentId = entry.sponsorAgentId ?? meta.sponsorAgentId;
    if (["specialist", "parentAgentId", "sponsorAgentId"].some((key) => entry[key] != null &&
        meta[key] != null && entry[key] !== meta[key]) ||
        ("turnInFlight" in entry && typeof entry.turnInFlight !== "boolean") ||
        (entry.turnInFlight === true && (terminal(entry.status) || entry.status === "idle"))) return;
    if (![parentAgentId, sponsorAgentId].every((x) => x === undefined || x === null || validId(x)) ||
        (specialist !== undefined && specialist !== null && typeof specialist !== "string")) return;
    seen.add(entry.id);
    rows.push({
      id: entry.id, name: entry.name, workspaceId: entry.workspaceId, status: entry.status,
      acpSessionId: typeof entry.acpSessionId === "string" ? entry.acpSessionId : undefined,
      createdAt: typeof entry.createdAt === "string" ? entry.createdAt : undefined,
      provider: typeof entry.provider === "string" ? entry.provider : undefined,
      model: typeof entry.model === "string" ? entry.model : undefined,
      reasoningEffort: typeof entry.reasoningEffort === "string" ? entry.reasoningEffort : undefined,
      turnInFlight: typeof entry.turnInFlight === "boolean" ? entry.turnInFlight : undefined,
      parentAgentId: parentAgentId as string | null | undefined, sponsorAgentId: sponsorAgentId as string | null | undefined,
      specialist: specialist as string | null | undefined,
    });
  }
  return rows;
}
function selfRows(rows: ListedAgent[], sessionId: string): ListedAgent[] {
  return rows.filter((r) => r.acpSessionId === sessionId && !r.parentAgentId &&
    r.specialist === BINDING.specialist && !terminal(r.status));
}
function verifyIdentity(rows: ListedAgent[], state: RotationState) {
  const self = selfRows(rows, state.sessionId);
  if (self.length !== 1 || state.self && (state.self.id !== self[0].id || state.self.workspaceId !== self[0].workspaceId)) return;
  const { id, workspaceId } = self[0];
  if (rows.some((row) => row.parentAgentId || row.workspaceId !== workspaceId)) return;
  const names = new Set(rows.map((row) => row.name));
  const intent = state.intent;
  const creation = intent && state.effects.find((effect) => effect.id === intent.createToolCallId);
  if (!intent || !creation || creation.outcome === "refused") return { self: { id, workspaceId }, names };
  // Check uniqueness before checking binding, not after filtering away competing seats.
  const named = rows.filter((r) => r.id !== id && !terminal(r.status) && r.name === intent.name);
  const matching = named.every((r) => Number.isFinite(instant(r.createdAt))) ?
    named.filter((r) => instant(r.createdAt) >= intent.after) : [];
  const candidate = matching[0];
  const verified = matching.length === 1 && candidate.specialist === BINDING.specialist &&
    candidate.provider === BINDING.provider && candidate.model === BINDING.model &&
    candidate.reasoningEffort === BINDING.effort && (!candidate.sponsorAgentId || candidate.sponsorAgentId === intent.self) &&
    (!state.pin || state.pin === candidate.id);
  return { self: { id, workspaceId }, names, liveId: verified ? candidate.id : undefined };
}
function retirementProgress(prior: Blockers | undefined, next: Blockers): boolean {
  return !!prior && (next.count < prior.count ||
    (!!prior.ids && !!next.ids && prior.ids.some((id) => !next.ids!.includes(id))));
}
export function reduceRetireReceipt(
  event: WireResult, nestedExpected: boolean, previous: Pick<RotationState, "streak" | "blockerEvidence">,
) {
  const outcome = retireReceipt(event, nestedExpected);
  const streak = !outcome.busy ? previous.streak :
    retirementProgress(previous.blockerEvidence, outcome.busy) ? 1 : Math.min(3, previous.streak + 1);
  return { ...outcome, streak };
}


// Orange controls effects, not whether readbacks and note updates use local
// variables or projections. Calls that can move ownership still need attribution.
const ORANGE_COORDINATION = new Set([
  ...RED_CALLS, "help", "agent.snapshot", "agent.diagnostics", "agent.machineModels",
  "note.updateMetadata", "note.readAsset", "task.getMyTask", "task.updateNoteStatus", "task.updateStatus", "task.update",
  "script.monitors", "script.monitorsPage", "script.listPage", "script.output", "script.get",
  "workspace.summary", "terminal.list", "terminal.readOutput", "mcp.listTools", "mcp.listServers",
  "event.query", "event.agentActivity", "event.workspaceSummary", "search", "git.listRoots",
  "discussion.conversations", "discussion.list", "hook.list", "hook.get",
  "crossWorkspace.listSiblings", "crossWorkspace.readNote", "crossWorkspace.listNotes",
  "crossWorkspace.listAgents", "crossWorkspace.readConversation", "crossWorkspace.search",
  "pr.snapshot", "mr.snapshot", "comment.list", "comment.getThread",
]);
function orangeMethods(code: string): string[] | undefined {
  const methods: string[] = [];
  const ref = /(?<![\w$])ws(?![\w$])\s*\.\s*([A-Za-z_$][\w$]*)(?:\s*\.\s*([A-Za-z_$][\w$]*))?\s*\(/y;
  for (const match of code.matchAll(/(?<![\w$])ws(?![\w$])/g)) {
    ref.lastIndex = match.index!;
    const direct = ref.exec(code);
    if (!direct || !delimitedParts(code, ref.lastIndex - 1)) return;
    methods.push(direct[2] ? direct[1] + "." + direct[2] : direct[1]);
  }
  return methods;
}

export default function pmNoFileGuard(pi: ExtensionAPI) {
  let active = false;
  const hiddenBiliTools = new Set<string>();

  const syncActiveTools = (model?: { api?: unknown; provider?: unknown } | null) => {
    const current = pi.getActiveTools();
    const hideBili = isGoogleInteractionsModel(model);
    let next = current.filter((name) => {
      if (isBlockedToolName(name)) return false;
      if (hideBili && UNROUTED_BILI_TOOL_NAMES.has(name)) {
        hiddenBiliTools.add(name);
        return false;
      }
      return true;
    });

    if (!hideBili && hiddenBiliTools.size > 0) {
      const nextSet = new Set(next);
      for (const toolName of hiddenBiliTools) {
        if (!nextSet.has(toolName)) {
          next.push(toolName);
          nextSet.add(toolName);
        }
      }
      hiddenBiliTools.clear();
    }

    if (next.length !== current.length || next.some((name, idx) => name !== current[idx])) {
      pi.setActiveTools(next);
    }
  };

  let sessionId = "";
  let branchCache = new Map<string, MeterEntry>();
  let generation = "";
  let previousLeaf: string | undefined;
  let epoch = 0;
  let flight: (Receipt & { diagnostic?: true; tainted?: true }) | undefined;
  let journalFailed = false;
  let drain: DrainSnapshot | undefined;
  let latestDrainSample = -Infinity;
  let children: ListedAgent[] | undefined;
  let observedTopNames: Set<string> | undefined;
  let verifiedId: string | undefined;

  const clearReads = () => {
    drain = undefined;
    latestDrainSample = -Infinity;
    children = undefined;
    observedTopNames = undefined;
    verifiedId = undefined;
  };
  const fence = () => {
    ++epoch;
    clearReads();
    if (flight && readKind(flight.kind)) flight.tainted = true;
  };
  const newGeneration = () => {
    generation = randomUUID();
    fence();
  };
  const trackSession = (ctx: ExtensionContext, force = false) => {
    const id = ctx.sessionManager?.getSessionId?.() ?? "";
    const branch = ctx.sessionManager?.getBranch?.() ?? [];
    const switched = id !== sessionId;
    if (switched) {
      branchCache = new Map();
      flight = undefined;
      journalFailed = false;
    }
    if (force || switched || (previousLeaf && !branch.some((entry) => entry.id === previousLeaf))) {
      active = (switched ? false : active) || isGuardedPmSession(ctx);
      // A cold branch can precede the marker even though the whole session is
      // still PM. Recognize the role, never adopt the sibling's permissions.
      if (!active) active = historyHasPmMarker(wholeSession(ctx));
      sessionId = id;
      newGeneration();
    }
    previousLeaf = branch.at(-1)?.id;
    return branch;
  };
  const observeJournal = (ctx: ExtensionContext, branch: Branch) => readJournal(branch, wholeSession(ctx), sessionId);
  const persist = (ctx: ExtensionContext, state: RotationState) => {
    if (!validState(state, sessionId)) throw new Error("Invalid PM rotation transition");
    pi.appendEntry(STATE_ENTRY, state);
    previousLeaf = ctx.sessionManager.getBranch().at(-1)?.id;
  };
  const persistSettlement = (ctx: ExtensionContext, state: RotationState) => {
    try {
      persist(ctx, state);
    } catch (error) {
      journalFailed = true;
      fence();
      throw error;
    }
  };
  const atZero = () => drain?.running === 0 && freshSnapshot(drain.sampledAt);
  const hasRunningSeat = (rows: ListedAgent[]) => rows.some((row) => !terminal(row.status) && row.turnInFlight);
  const tierFor = (ctx: ExtensionContext, branch: Branch, state: RotationState, prompt?: string) =>
    Math.max(capacityTier(ctx, branch, branchCache, prompt), state.streak >= 2 ? state.streak : 0,
      state.go && state.go.disposition !== "refused" ? 3 : 0);
  const reject = (reason: string) => ({ block: true, reason: "[pm-no-file-guard] " + reason });
  const identityHelp = "Use this read-only workspace_api projection to verify the current manager and successor: " + LIST_FORM;
  const unresolved = (state: RotationState) => state.effects.some((effect) => !definitive(effect));
  const snapshotMethod = "agent.snapshot";
  const rosterMethod = "agent.list";
  const lifecycle = new Set([
    "agent.create", "agent.delegate", "agent.wakeOrCreate", "agent.send", "agent.sendToTask", "agent.stop", "agent.retire",
    "agent.restore", "agent.delete", "agent.retireOther", "crossWorkspace.send", "task.assignAgent",
  ]);
  const updatesBeyondNotes = new Set(["agent.watch", "agent.unwatch", "task.update", "task.updateStatus",
    "task.updateNoteStatus", "workspace.setStatusMessage"]);

  pi.on("session_start", (_event, ctx) => {
    trackSession(ctx, true);
    if (active) syncActiveTools(ctx.model);
  });
  pi.on("session_tree", (_event, ctx) => {
    trackSession(ctx, true);
    if (active) syncActiveTools(ctx.model);
  });

  pi.on("before_agent_start", (event, ctx) => {
    const branch = trackSession(ctx);
    const userPrompt = event.messageType === "user" ? event.prompt : undefined;
    active = active || isGuardedPmSession(ctx, event.systemPrompt, userPrompt);
    if (!active) return;
    newGeneration();
    if (flight && readKind(flight.kind)) flight = undefined;
    const observed = observeJournal(ctx, branch);
    const { frozen } = observed;
    let state = observed.state;
    // Pi emits this for a new run, not on session attachment. Expire only
    // readbacks: a lost effect receipt must remain unresolved across turns.
    if (!frozen && !journalFailed && !state.retired && hasPendingRead(state)) {
      state = {
        ...state,
        pending: state.pending.filter(({ kind }) => !readKind(kind)),
        processedReceiptIds: [...state.processedReceiptIds,
          ...state.pending.filter(({ kind }) => readKind(kind)).map(({ id }) => id)],
      };
      persistSettlement(ctx, state);
    }
    if (userPrompt !== undefined && !flight && !frozen && !journalFailed && !unresolved(state)) {
      drain = inbound(userPrompt).snapshot;
      if (drain) latestDrainSample = drain.sampledAt;
    }
    syncActiveTools(ctx.model);
    const tier = tierFor(ctx, branch, state, userPrompt);
    const sections = event.systemPromptOptions?.sections;
    if (sections) {
      if (tier) sections.pm_rotation = SECTIONS[tier];
      else delete sections.pm_rotation;
    }
  });

  pi.on("model_select", (event, ctx) => {
    trackSession(ctx);
    if (!active && !isGuardedPmSession(ctx)) return;
    active = true;
    syncActiveTools(event.model ?? ctx.model);
  });

  pi.on("tool_call", (event, ctx) => {
    const branch = trackSession(ctx);
    if (!active && !isGuardedPmSession(ctx)) return;
    active = true;
    const { toolName, toolCallId } = event;
    const { state, frozen } = observeJournal(ctx, branch);
    const tier = tierFor(ctx, branch, state);
    const locked = frozen || journalFailed || unresolved(state);

    if (state.retired) return reject("This manager has retired.");
    if (isBlockedToolName(toolName)) {
      return reject('Product Manager is forbidden from calling "' + toolName +
        '". Use workspace_api for coordination; delegate file inspection to test-runner or scout, and file edits to implementor.');
    }
    if (isGoogleInteractionsModel(ctx.model) && UNROUTED_BILI_TOOL_NAMES.has(toolName)) {
      return reject('Tool "' + toolName + '" is unavailable on google-interactions (billion-context does not intercept Google Interactions API). Use native context and follow the PM rotation cue.');
    }
    if (!isWorkspaceApi(toolName)) {
      if (tier === 3) return reject("Red handoff allows only direct coordination calls through workspace_api.");
      return;
    }

    const code = typeof event.input?.code === "string" ? event.input.code : "";
    const scanned = scanWorkspaceCode(code);
    const violation = checkWorkspaceScan(scanned);
    if (violation) {
      return reject(violation === DISPATCH_RULE ? violation :
        "Product Manager is forbidden from using " + violation + " inside workspace_api. Delegate file/hash/git-status verification to test-runner, and use only pure ws.git.commit(message, { files, userRequested: true }) after verification PASS.");
    }
    const scan = scanned!;
    const program = parseRotationProgram(scan);
    const calls = program?.calls ?? [];
    const methods = orangeMethods(scan.executable);
    const agentSites = [...scan.executable.matchAll(/\bws\s*\.\s*(agent|crossWorkspace|task)\s*\.\s*(\w+)\s*\(/g)]
      .map((site) => site[1] + "." + site[2]);
    const authorizingReads = agentSites.filter((method) => method === snapshotMethod || method === rosterMethod);
    const effects = agentSites.filter((method) => lifecycle.has(method));
    if (authorizingReads.length > 1 || (authorizingReads.length && effects.length)) {
      return reject("Readbacks must run alone, with no concurrent workspace lifecycle effect.");
    }
    if (effects.length > 1 && !(effects.length === 2 && (program?.standby || program?.go && program.retire))) {
      return reject("Workspace lifecycle effects must be separate calls, apart from an ordered handoff.");
    }
    if ((authorizingReads.length || effects.length) && (flight || hasPendingRead(state))) {
      return reject("Wait for the current workspace readback or lifecycle receipt before starting another.");
    }
    if (locked && (effects.length || !methods?.every((method) =>
      ORANGE_COORDINATION.has(method) && !updatesBeyondNotes.has(method)))) {
      return reject("Ownership is frozen. Return to the branch with conclusive receipts; use read-only diagnosis or handoff notes.");
    }
    const sendOrWatch = /\bws\s*\.\s*agent\s*\.\s*(?:send|watch)\s*\(/;
    const selfRetire = /\bws\s*\.\s*agent\s*\.\s*retire\s*\(/;
    if (selfRetire.test(scan.executable) && !program?.retire) return reject("Use one direct, correlated self-retirement.");
    if (effects.includes("agent.stop")) {
      if (!program) return reject(STALE_INVENTORY);
      for (const call of calls.filter((call) => call.method === "agent.stop")) {
        const target = literalString(call.parts[0] ?? "", scan.strings);
        const child = children?.find((row) => row.id === target && !terminal(row.status));
        if (!child || tier === 2 && (!atZero() || child.status !== "idle" || child.turnInFlight !== false ||
          child.specialist === "qa-reviewer" || child.specialist === "spec-writer")) return reject(STALE_INVENTORY);
      }
    }
    if (tier >= 2) {
      if (tier === 3 && (!program || !calls.every((c) => RED_CALLS.has(c.method) &&
          c.parts.every((p) => literal(p, scan.strings))))) {
        return reject("Red handoff allows only direct handoff or readback calls with literal arguments. " + identityHelp);
      }
      if (tier === 2 && !methods?.every((method) => ORANGE_COORDINATION.has(method))) {
        return reject("Drain Lock allows coordination but no new dispatch or unrecognized workspace effects. " + identityHelp);
      }
      if (methods?.includes("agent.create") && !program?.create) {
        return reject("No new dispatch. Create only one top-level PM on STARTUP BARRIER.");
      }
      if (methods?.includes("agent.retire") && !program?.retire) {
        return reject("Self-retire must be standalone, after watching the verified successor, or the final call of a verified handoff.");
      }
      if ((tier === 3 || state.intent) && ((methods?.filter((m) => m === "agent.send").length ?? 0) > 1 ||
          (methods?.filter((m) => m === "agent.watch").length ?? 0) > 1)) {
        return reject("Send or watch only the one verified successor.");
      }
      for (const call of calls) {
        const target = literalString(call.parts[0] ?? "", scan.strings);
        if (tier === 3 && (call.method === "agent.send" || call.method === "agent.watch") &&
            (!verifiedId || target !== verifiedId)) return reject(identityHelp);
      }
    }

    const allCreates = [...scan.executable.matchAll(/\bws\s*\.\s*agent\s*\.\s*create\s*\(/g)];
    const realPmCreate = allCreates.some((match) => {
      const parts = delimitedParts(scan.executable, match.index! + match[0].length - 1)?.parts;
      return parts?.length === 3 &&
        literalString(dispatchOptions("create", parts, scan.strings)?.get("specialist") ?? "", scan.strings) === BINDING.specialist;
    });
    if (realPmCreate && !program?.create) return reject("Use one literal top-level PM create with STARTUP BARRIER; do not mix it with other effects.");
    if (program?.create) {
      if (!state.self || !observedTopNames) return reject(identityHelp);
      if (state.intent || observedTopNames.has(program.create.name)) {
        return reject("A successor is already intended or this name already exists. Do not retry an unresolved create. " + identityHelp);
      }
      if (tier === 2 && !atZero()) {
        return reject("Drain Lock needs zero running children in this turn. Refresh with a direct ws.agent.snapshot().");
      }
    }

    const goPrefix = /\bVERIFIED GO\b/;
    const unknownGo = calls.some((call) => call.method === "agent.send" &&
      goPrefix.test(handoffMessage(call.parts[1] ?? "", scan.strings) ?? "")) && !program?.go;
    if (unknownGo) return reject("VERIFIED GO must start the literal handoff message and target the verified successor.");
    if (program?.go) {
      const target = program.go;
      if (!state.intent || !state.pin || state.pin !== target || verifiedId !== target ||
          (state.go && state.go.disposition !== "refused")) {
        return reject(state.go && state.go.disposition !== "refused"
          ? "Do not replay VERIFIED GO; reconcile the existing delivery." : identityHelp);
      }
      if (tier < 3 && (!atZero() || !program.retire)) {
        return reject('Option A needs a fresh zero-running snapshot and one ordered call: const sent = await ws.agent.send("verified-id","VERIFIED GO ..."); if (sent.ok !== true || sent.delivery !== "delivered") return sent; return await ws.agent.retire();');
      }
      if (!children || children.some((child) => !terminal(child.status) &&
          (tier === 3 || child.status !== "idle" || child.turnInFlight !== false ||
           !["qa-reviewer", "spec-writer"].includes(child.specialist ?? "")))) {
        return reject(STALE_INVENTORY);
      }
      if (tier < 3) {
        const message = handoffMessage(calls[0].parts[1], scan.strings)!;
        if (!/\bwatch\b/i.test(message) || !/\bnotif\w*\b/i.test(message) ||
            children.some((child) => !terminal(child.status) && !message.includes(child.id))) {
          return reject("Option A GO must list kept QA/spec IDs and tell the successor to watch and notify them.");
        }
      }
    }
    if (state.intent && selfRetire.test(scan.executable) && !program?.go) {
      if (!program?.retire || !verifiedId || verifiedId !== state.pin ||
          state.go?.disposition !== "delivered" || state.go.intentKey !== creationKey(state.intent) ||
          state.go.recipientId !== verifiedId) {
        return reject("Do not retire before verified ownership transfer. If GO is unresolved, do not replay it.");
      }
      if (!children || children.some((child) => !terminal(child.status))) return reject(STALE_INVENTORY);
    }
    if (state.intent && sendOrWatch.test(scan.executable) && (!program || !program.standby && calls.some((call) =>
      (call.method === "agent.send" || call.method === "agent.watch") &&
      (!verifiedId || literalString(call.parts[0] ?? "", scan.strings) !== verifiedId ||
        call.method === "agent.send" && handoffMessage(call.parts[1] ?? "", scan.strings) === undefined)))) {
      return reject(identityHelp);
    }

    const list = program?.list;
    const kind = program?.create ? "create" : program?.retire ? "retire" : program?.go ? "go"
      : authorizingReads[0] === rosterMethod ? "list" : authorizingReads.length ? "snapshot"
      : effects.length ? "lifecycle" : undefined;
    if (!kind) return;
    if (!toolCallId || event.parentToolCallId || !sessionId || state.pending.some((p) => p.id === toolCallId) ||
        state.processedReceiptIds.includes(toolCallId)) {
      return reject("This handoff call needs a fresh, top-level workspace receipt.");
    }

    const reading = readKind(kind);
    const scope = kind === "list" ? list ?? "diagnostic" : kind === "snapshot"
      ? program?.snapshot ? "snapshot" : "diagnostic" : undefined;
    if (!reading) {
      fence();
    } else if (kind === "snapshot") {
      drain = undefined;
    } else if (scope === "top" || scope === "diagnostic") {
      observedTopNames = undefined;
      verifiedId = undefined;
    } else {
      children = undefined;
    }
    const intent = program?.create && state.self ? {
      name: program.create.name, workspaceId: state.self.workspaceId, self: state.self.id,
      after: Date.now(), binding: BINDING, createToolCallId: toolCallId,
    } : state.intent;
    const intentKey = intent ? creationKey(intent) : undefined;
    const recipientId = program?.go;
    const operation: Operation = { id: toolCallId, code, kind, intentKey, recipientId };
    const pending: Receipt = { ...operation, scope, nestedRetire: program?.nestedRetire ? true : undefined,
      standby: program?.standby ? true : undefined, generation, epoch };
    if (frozen || journalFailed) {
      flight = { ...pending, diagnostic: true };
      return;
    }
    const next: RotationState = {
      ...state, intent,
      go: recipientId && intentKey
        ? { intentKey, recipientId, attemptId: toolCallId, disposition: "uncertain" } : state.go,
      pending: [...state.pending, pending],
      effects: reading ? state.effects : [...state.effects, { ...operation, outcome: "pending" }],
    };
    try {
      persist(ctx, next);
    } catch (error) {
      journalFailed = true;
      fence();
      return reject("Could not write the handoff journal; the workspace call was not executed. " + String(error));
    }
    flight = pending;
  });

  pi.on("tool_result", (event, ctx) => {
    const branch = trackSession(ctx);
    if (!isWorkspaceApi(event.toolName) || event.parentToolCallId || !sessionId || !active) return;
    const { state, frozen } = observeJournal(ctx, branch);
    const { toolCallId } = event;
    const code = event.input?.code;
    const current = flight?.id === toolCallId && flight.code === code ? flight : undefined;
    if (current) flight = undefined;
    if (current?.diagnostic || state.retired) return;
    const receipt = state.pending.find((p) => p.id === toolCallId && p.code === code);
    if (!receipt || frozen || journalFailed) {
      // An uncorrelated read can fence future permits but cannot revise prior
      // blocker evidence. A duplicate receipt already consumed is harmless.
      const scanned = typeof code === "string" ? scanWorkspaceCode(code) : null;
      const refs = scanned && orangeMethods(scanned.executable);
      if (!state.processedReceiptIds.includes(toolCallId) &&
          refs?.some((method) => method === snapshotMethod || method === rosterMethod)) fence();
      return;
    }

    let next: RotationState;
    let advisory = false;
    if (readKind(receipt.kind)) {
      next = settled(state, receipt.id);
      const uncontested = current && !current.tainted && receipt.generation === generation &&
        receipt.epoch === epoch && !hasPendingRead(next);
      if (!uncontested) {
        fence();
        next = revokeBlockerProgress(next);
      } else if (receipt.scope === "top") {
        const rows = agentRows(event);
        const roster = rows && verifyIdentity(rows, state);
        if (roster) {
          next = { ...next, self: roster.self };
          if (state.intent && roster.liveId && (!state.pin || state.pin === roster.liveId)) {
            next.pin = state.pin ?? roster.liveId;
            const creation = state.effects.find((effect) => effect.id === state.intent!.createToolCallId);
            if (creation && !definitive(creation)) {
              // A uniquely bound roster can reconcile a lost create only on
              // the owning lineage. It is never proof of delivery.
              next = creation.outcome === "pending" ? settled(next, creation.id, "applied", roster.liveId) :
                { ...next, effects: next.effects.map((effect) => effect.id === creation.id
                  ? { ...effect, outcome: "applied", proof: roster.liveId } : effect) };
            }
          }
          if (!unresolved(next)) {
            verifiedId = roster.liveId;
            observedTopNames = roster.names;
          }
        }
      } else if (!unresolved(state) && receipt.scope === "snapshot") {
        const sample = drainSnapshot(resultObject(event, true));
        if (sample && sample.sampledAt > latestDrainSample) {
          latestDrainSample = sample.sampledAt;
          if (children && (sample.running > 0) !== hasRunningSeat(children)) {
            children = undefined;
            next = revokeBlockerProgress(next);
            if (sample.running === 0) fence();
            else drain = sample; // Preserve the positive count; it vetoes subsequent empty-roster claims.
          } else drain = sample;
        }
      } else if (!unresolved(state) && state.self && receipt.scope === state.self.id) {
        const rows = agentRows(event);
        if (rows?.every((row) => row.parentAgentId === state.self!.id && row.workspaceId === state.self!.workspaceId &&
              (terminal(row.status) || nonempty(row.specialist) && typeof row.turnInFlight === "boolean"))) {
          if (drain && freshSnapshot(drain.sampledAt) && (drain.running > 0) !== hasRunningSeat(rows)) {
            if (atZero()) fence();
            next = revokeBlockerProgress(next);
          } else {
            children = rows;
            if (state.blockerEvidence?.ids?.some((id) => rows.some((row) => row.id === id &&
                (terminal(row.status) || row.status === "idle" && row.turnInFlight === false)))) {
              next.blockerReset = { receiptId: receipt.id, streak: state.streak, evidence: state.blockerEvidence };
              next.streak = 0;
              delete next.blockerEvidence;
            }
          }
        }
      }
    } else {
      // A lifecycle receipt can settle after reload, but can never publish a
      // live observation from before/during the effect.
      const sameGeneration = current && current.generation === generation;
      fence();
      let outcome: Outcome = "unknown";
      let proof: string | undefined;
      const target = receipt.recipientId;
      const sent = target ? sendDisposition(event, target) : undefined;
      const retiredResult = receipt.kind === "retire" ? reduceRetireReceipt(event, receipt.nestedRetire === true, state) : undefined;
      const retired = !!retiredResult?.retired && !!state.self && retiredResult.self === state.self.id;
      let pin = state.pin;
      if (target) {
        if (sent === "delivered" || retiredResult?.delivered || retiredResult?.busy || retired) outcome = "delivered";
        else if (sent === "refused") outcome = "refused";
        if (outcome === "delivered" && receipt.kind === "retire") {
          proof = retired ? "retire:success" : retiredResult?.busy
            ? "retire:busy:" + JSON.stringify([retiredResult.busy.count, retiredResult.busy.ids?.slice().sort()])
            : retiredResult?.failed ? "retire:failed" : "retire:unknown";
        }
      } else if (receipt.kind === "retire") {
        if (retired) outcome = "retired";
        else if (retiredResult?.busy) outcome = "busy";
        else if (retiredResult?.failed && (retiredResult.self === undefined || retiredResult.self === state.self?.id)) {
          outcome = "refused";
        }
        if (retiredResult?.busy) proof = JSON.stringify([retiredResult.busy.count, retiredResult.busy.ids?.slice().sort()]);
      } else if (receipt.kind === "create") {
        const candidate = !receipt.standby && state.intent && sameGeneration && createdCandidate(event, state.intent.self);
        if (candidate && (!pin || pin === candidate)) {
          pin = candidate;
          outcome = "applied";
          proof = candidate;
        } else if (!receipt.standby && resultObject(event)?.ok === false) {
          outcome = "refused";
        }
      } else {
        const data = resultObject(event);
        const decoded = wireJson(event);
        if (data?.ok === true || Array.isArray(decoded) && decoded.length > 0 &&
            decoded.every((entry) => object(entry) && entry.ok === true)) outcome = "applied";
        else if (data?.ok === false && (data.refused === true || data.delivery === "refused")) outcome = "refused";
      }
      next = { ...settled(state, receipt.id, outcome, proof), pin };
      if (target && state.go?.attemptId === receipt.id && (outcome === "delivered" || outcome === "refused")) {
        next.go = { ...state.go, disposition: outcome };
      }
      if (retired) next.retired = true;
      if (retiredResult?.busy) {
        next.streak = retiredResult.streak;
        next.blockerEvidence = retiredResult.busy;
        delete next.blockerReset;
        advisory = next.streak === 1;
      }
    }
    persistSettlement(ctx, next);
    if (advisory) pi.sendMessage({
      customType: "pm-rotation-advisory",
      content: "Retirement was refused because children are still running. Wait for confirmed progress before retrying; a delivered GO must not be repeated.",
      display: true,
    }, { deliverAs: "nextTurn" });
  });
}
