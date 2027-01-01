import type { ExtensionAPI, ExtensionContext, ToolResultEvent } from "@earendil-works/pi-coding-agent";
import type { Capture } from "./puck-pre-capture.ts";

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
  "acp_delegate",
  "acp_delegate_wait",
  "acp_delegate_cancel",
  "ctx_execute", "ctx_batch", "ctx_index", "ctx_purge", "ctx_upgrade", "ctx_doctor",
]);

const BLOCKED_TOOL_PREFIXES = ["lcu", "utm__"];
const PM_CONTEXT = [
  'Recall only this session: ctx_search({queries:[...], source, scope:"session"}) or ctx_resume.',
  "Aim for ≤2 workspace_api calls per wake: one Promise.all delta read, then batch notes, dispatch and status writes.",
  "After dispatch/send succeeds, do not immediately poll status/snapshot. Avoid digging through scripts, logs or long notes; ask the worker or route missing facts to scout/sherlock.",
].join("\n");
const WORKSPACE_MCP_TOOL = "mcp__workspace_mcp__workspace_api";
const BLOCKED_MCP_SERVERS = new Set([
  "cua_repl", "computer_use", "lcu",
  "desktop", "gui", "browser", "playwright", "file", "filesystem", "shell", "bash", "powershell", "terminal",
]);
const BLOCKED_MCP_TOOLS = new Set([
  "read_file", "write_file", "edit_file", "list_directory",
  "execute_command", "run_command", "execute_shell", "run_shell",
]);
const MCP_TARGET_TOOLS = new Set(["mcp", "list_mcp_resources", "list_mcp_resource_templates", "read_mcp_resource"]);

const teamAgents = [
  "spec-writer", "sherlock", "implementor", "test-runner",
  "desktop-operator", "qa-reviewer", "scout", "ui-designer",
];
const DISPATCH_RULE = "Use direct ws.agent.delegate/create calls with literal options and an explicit " +
  "team specialist for each task (a batch default is allowed). Valid roles: " +
  teamAgents.join(", ") + ". product-manager is only allowed via create with topLevel: true.";

// Keep executable template substitutions but make strings, comments and regex
// bodies opaque to the workspace call parser. A slash after a value is division.
const REGEX_KEYWORDS = new Set("return case throw typeof void delete in instanceof await yield".split(" "));
export function scanWorkspaceCode(code: string): { executable: string; strings: string[] } | null {
  const out: string[] = [];
  const strings: string[] = [];
  let i = 0;

  function template(): boolean {
    out.push("`");
    i++;
    while (i < code.length) {
      const ch = code[i++];
      if (ch === "\\") i++;
      else if (ch === "`") { out.push("`"); return true; }
      else if (ch === "$" && code[i] === "{") {
        i++;
        out.push("${");
        if (!expression(true)) return false;
      }
    }
    return false;
  }

  function expression(substitution = false): boolean {
    let braces = 0;
    let expectsValue = true;
    let member = false;
    let previousToken = "";
    const forHeaders: boolean[] = [];
    while (i < code.length) {
      const ch = code[i], next = code[i + 1];
      if (/\s/u.test(ch)) { out.push(ch); i++; continue; }
      if (ch === "/" && next === "/") {
        while (i < code.length && !/[\r\n\u2028\u2029]/.test(code[i])) i++;
        out.push(" ");
        continue;
      }
      if (ch === "/" && next === "*") {
        const end = code.indexOf("*/", i + 2);
        if (end < 0) return false;
        out.push(code.slice(i, end).replace(/[^\r\n\u2028\u2029]+/g, " "));
        i = end + 2;
        continue;
      }
      const prior = previousToken;
      previousToken = "";
      if (ch === '"' || ch === "'") {
        const start = ++i;
        while (i < code.length && code[i] !== ch) i += code[i] === "\\" ? 2 : 1;
        if (i >= code.length) return false;
        out.push('"' + strings.length + '"');
        strings.push(code.slice(start, i++));
        expectsValue = false;
      } else if (ch === "`") {
        if (!template()) return false;
        expectsValue = false;
      } else if (ch === "/" && expectsValue) {
        let inClass = false;
        for (i++; i < code.length; i++) {
          const c = code[i];
          if (/[\r\n\u2028\u2029]/.test(c)) return false;
          if (c === "\\") i++;
          else if (c === "[") inClass = true;
          else if (c === "]") inClass = false;
          else if (c === "/" && !inClass) break;
        }
        if (i++ >= code.length) return false;
        while (i < code.length && /[A-Za-z]/.test(code[i])) i++;
        out.push(" 0 ");
        expectsValue = false;
      } else {
        // Keep identifiers whole (including Unicode); keywords after a dot are property names.
        IDENT.lastIndex = i;
        const word = IDENT.exec(code)?.[0];
        if (word) {
          out.push(word);
          i += word.length;
          previousToken = member ? "." + word : word === "await" && prior === "for" ? "for await" : word;
          const forOf = !member && word === "of" && prior !== "" && forHeaders.at(-1) === true &&
            !REGEX_KEYWORDS.has(prior) && !/^(?:new|const|let|var)$/.test(prior);
          if (forOf) forHeaders[forHeaders.length - 1] = false;
          expectsValue = forOf || !member && REGEX_KEYWORDS.has(word);
        } else {
          if (ch === "\\" || code.startsWith("<!--", i) || code.startsWith("-->", i)) return false;
          out.push(ch);
          i++;
          if (ch === "}" && substitution && braces === 0) return true;
          if (ch === "{") braces++;
          if (ch === "}") braces--;
          // A top-level assignment or semicolon rules out for-of; nested defaults don't.
          if ("([{".includes(ch)) forHeaders.push(ch === "(" && (prior === "for" || prior === "for await"));
          if (")]}".includes(ch)) { forHeaders.pop(); previousToken = ch; }
          if ((ch === ";" || ch === "=") && forHeaders.length) forHeaders[forHeaders.length - 1] = false;
          if ((ch === "+" || ch === "-") && next === ch) {
            out.push(ch);
            i++;
            // Prefix ++/-- still expect an operand, postfix ++/-- still end one.
          } else expectsValue = "([{,;:?!=&|^~+-*/%<>".includes(ch);
        }
      }
      member = ch === ".";
    }
    return !substitution;
  }

  return expression() ? { executable: out.join(""), strings } : null;
}
const IDENT = /[\p{ID_Start}_$][\p{ID_Continue}$\u200c\u200d]*/uy;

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

function validDispatch(method: string, parts: string[], strings: string[]): boolean {
  const options = dispatchOptions(method, parts, strings);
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
  // A positional spread makes effective arity unknowable from the parsed parts.
  if (parts.some((part) => part.startsWith("..."))) return null;
  const index = method === "create" && parts.length === 3 ? 2 : parts.length === 1 ? 0 : -1;
  return index < 0 ? null : objectFields(parts[index], strings);
}

function workspaceCalls(code: string) {
  // Parse call nodes from the scrubbed source, including nested argument calls.
  // Retain indirect references separately: Red cannot verify their targets.
  const calls: { method: string; parts: string[]; offset: number; end: number }[] = [];
  let indirect = false;
  let indirectAgent = false;
  const ref = /(?<![\p{ID_Continue}$\u200c\u200d])ws(?![\p{ID_Continue}$\u200c\u200d])\s*(?:\.\s*([A-Za-z_$][\w$]*)\s*)?/gu;
  for (const match of code.matchAll(ref)) {
    const [site, namespace] = match;
    const offset = match.index!;
    const tail = code.slice(offset + site.length);
    const member = /^\.\s*([A-Za-z_$][\w$]*)\s*\(/.exec(tail);
    const open = offset + site.length + (member ? member[0].length - 1 : 0);
    const call = namespace && delimitedParts(code, open);
    if (!call || (!member && namespace !== "help")) {
      indirect = true;
      if (!namespace || namespace === "agent") indirectAgent = true;
    } else calls.push({ method: member ? namespace + "." + member[1] : namespace, offset, ...call });
  }
  return { calls, indirect, indirectAgent };
}
type WorkspaceCall = ReturnType<typeof workspaceCalls>["calls"][number];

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

// Accept a system sentinel, a leading <specialist_role> envelope, or Intent's
// leading <system> bootstrap envelope on the opening user turn, not quoted
// prose or later user turns. Retire this text fallback when the host supplies
// role IDs across resume.
const assignments = new Map<string, "pm" | "scout" | "verifier">([
  ["<!-- intent-guard:pm-no-file-access -->", "pm"],
  ["<!-- intent-guard:scout-readonly -->", "scout"],
  ["<!-- intent-guard:test-runner-readonly -->", "verifier"],
  ["<!-- intent-guard:verifier-readonly -->", "verifier"],
  ["## Product Manager", "pm"], ["## Scout", "scout"],
  ["## Test Runner", "verifier"], ["## Verifier", "verifier"],
]);
const BOOTSTRAP_ROLE_RE =
  /(?:^|\r?\n)# Your Specialist Role[ \t]*\r?\n+<specialist_role>\s*((?:(?!<\/?specialist_role>)[\s\S])*?)\s*<\/specialist_role>(?=\r?\n|$)/g;

function roleFromBody(body: string) {
  return assignments.get(body.split(/\r?\n/, 1)[0].trim());
}

function assignment(text: string, system: boolean) {
  const trimmed = text.trim();
  const block = /^<specialist_role>\s*([\s\S]*?)\s*<\/specialist_role>(?=\s|$)/.exec(trimmed);
  if (block) return roleFromBody(block[1]);
  const leadSys = /^<system>[ \t]*\r?\n([\s\S]*?)\r?\n<\/system>(?=\r?\n|$)/.exec(trimmed);
  if (leadSys) {
    let last: RegExpExecArray | null = null;
    for (const match of leadSys[1].matchAll(BOOTSTRAP_ROLE_RE)) last = match;
    if (last) return roleFromBody(last[1]);
  }
  if (!system || !trimmed.includes("<!-- intent-guard:")) return;
  // System profiles can follow host instructions. PM puts its title first;
  // the read-only profiles put the sentinel first.
  const lines = trimmed.split(/\r?\n/).map(line => line.trim());
  for (const [i, line] of lines.entries()) {
    if (!line.startsWith("<!-- intent-guard:")) continue;
    const role = assignments.get(line);
    if (role && (i === 0 || [lines[i - 1], lines[i + 1]].some(
      title => title?.startsWith("## ") && assignments.get(title) === role,
    ))) return role;
  }
}

export function assignedRole(ctx: ExtensionContext, systemPrompt?: string, userPrompt?: string) {
  const system = assignment(systemPrompt ?? ctx.getSystemPrompt?.() ?? "", true);
  if (system) return system;
  // On resume use the active branch, never another session or tool output.
  // Only the opening user message can carry Intent's ACP bootstrap envelope.
  let seenUser = false;
  for (const entry of ctx.sessionManager?.getBranch?.() ?? []) {
    if (entry.type !== "message") continue;
    const msg = entry.message;
    if (msg.role === "system") {
      const role = assignment(userText(msg.content), true);
      if (role) return role;
    } else if (msg.role === "user" && !seenUser) {
      seenUser = true;
      const role = assignment(userText(msg.content), false);
      if (role) return role;
    }
  }
  return !seenUser ? (assignment(userPrompt ?? "", false) ?? null) : null;
}

export function isGuardedPmSession(ctx: ExtensionContext, systemPrompt?: string, userPrompt?: string) {
  return assignedRole(ctx, systemPrompt, userPrompt) === "pm";
}

function isWorkspaceApi(toolName: string): boolean {
  return toolName === WORKSPACE_MCP_TOOL ||
    (!toolName.startsWith("mcp__") && (toolName === "workspace_api" || toolName.endsWith("__workspace_api")));
}

function isSkillTool(toolName: string): boolean {
  return toolName === "meta_skill" || toolName.startsWith("meta_skill__");
}

function mcpId(name: string): string {
  return name.trim().toLowerCase().replaceAll("-", "_");
}

// These IDs resolve to the catalog's bounded companion reader, not
// filesystem.read_file. The catalog validates canonical paths and ranges.
const COMPANION_READERS = new Set([
  "meta_skill__read_file", "mcp__meta_skill__read_file", "mcp__magpie__meta_skill__read_file",
]);

function isBlockedMcpTarget(target: unknown): boolean {
  if (typeof target !== "string") return false;
  if (COMPANION_READERS.has(target)) return false;
  const name = mcpId(target).replace(/^mcp__/, "");
  // Match complete IDs; a different server such as filesystem_docs stays allowed.
  const qualified = /^(.+?)(?:__|[/:.])(.+)$/.exec(name);
  return qualified
    ? BLOCKED_MCP_SERVERS.has(qualified[1]) || BLOCKED_MCP_TOOLS.has(qualified[2].split("__").at(-1)!)
    : BLOCKED_MCP_SERVERS.has(name) || BLOCKED_MCP_TOOLS.has(name);
}

function isBlockedToolName(toolName: string): boolean {
  return BLOCKED_TOOL_NAMES.has(toolName) || isBlockedMcpTarget(toolName) ||
    BLOCKED_TOOL_PREFIXES.some((prefix) => toolName.startsWith(prefix));
}

function isBlockedMcpRequest(toolName: string, input: unknown): boolean {
  if (!MCP_TARGET_TOOLS.has(toolName) || !object(input)) return false;
  const server = typeof input.server === "string" ? mcpId(input.server).replace(/^mcp__/, "") : "";
  if (BLOCKED_MCP_SERVERS.has(server)) return true;
  if (server === "meta_skill" && input.tool === "read_file") return false;
  if (server && typeof input.tool === "string" && COMPANION_READERS.has(input.tool)) {
    return server !== "meta_skill" && server !== "magpie";
  }
  return isBlockedMcpTarget(input.tool);
}

export function checkWorkspaceApiCode(code: string): string | null {
  const scan = scanWorkspaceCode(code);
  return scan ? baselineViolation(scan, workspaceCalls(scan.executable)) : DISPATCH_RULE;
}

type Scan = NonNullable<ReturnType<typeof scanWorkspaceCode>>;
function baselineViolation({ executable, strings }: Scan, { calls, indirectAgent }: ReturnType<typeof workspaceCalls>) {
  if (indirectAgent || calls.some(({ method, parts }) =>
    (method === "agent.create" || method === "agent.delegate") &&
      !validDispatch(method.slice(6), parts, strings))) return DISPATCH_RULE;
  return BLOCKED_WS_PATTERNS.find(({ re }) => re.test(executable))?.label ?? null;
}

const ROTATION_TRIGGER = "Load trusted delivery-authority and read its manifest-bound references/pm-rotation.md via your skill tools before handoff (if unavailable, hold rotation-dependent actions only). " +
  "Keep the successor behind STARTUP BARRIER until binding is verified; never replay VERIFIED GO.";
const SECTIONS = [
  "",
  `Yellow: No new long waves. ${ROTATION_TRIGGER}`,
  `Drain Lock: No new dispatch; creating a successor requires a fresh zero-running snapshot. ${ROTATION_TRIGGER}`,
  `Red: Retirement coordination only; send/watch only the verified successor. ${ROTATION_TRIGGER}`,
];
// Lifetime turns are a rotation heuristic, not a context estimate. Compaction
// resets bytes only. Retire the turn proxy once occupancy alone predicts stalls
// and handoff loss as well across resumed and compacted sessions.
const LIMITS = [[100, 0.35, 1_800_000], [150, 0.52, 2_700_000], [210, 0.75, 4_000_000]];
const STATE_ENTRY = "pm-rotation-state";
const AGENT_ID = /^agent-[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i;
const validId = (id: unknown): id is string => typeof id === "string" && AGENT_ID.test(id);
const object = (value: unknown): value is Record<string, unknown> => value !== null &&
  typeof value === "object" && !Array.isArray(value);
const nonnegativeInt = (n: unknown): n is number => typeof n === "number" && Number.isSafeInteger(n) && n >= 0;
const canonicalId = (id: string) => id.toLowerCase();
const nonblankString = (v: unknown): v is string => typeof v === "string" && v.trim().length > 0;
const LIVE_STATUSES = new Set([
  "active", "idle", "running", "waiting", "blocked", "queued", "pending", "starting", "suspended",
]);
const TERMINAL_STATUSES = new Set(["completed", "error", "deleted", "retired"]);
const ISO_UTC = /^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(?:\.(\d+))?Z$/;
type PreciseInstant = { ms: number; sec: number; frac: string };
function parseInstant(s: unknown): PreciseInstant | undefined {
  if (typeof s !== "string") return undefined;
  const match = ISO_UTC.exec(s);
  if (!match) return undefined;
  const [, yr, mo, dy, hr, mi, sc] = match.map(Number);
  if (mo < 1 || mo > 12 || dy < 1 || dy > 31 || hr > 23 || mi > 59 || sc > 59) return undefined;
  const wholeMs = Date.UTC(yr, mo - 1, dy, hr, mi, sc);
  const utc = new Date(wholeMs);
  if (utc.getUTCFullYear() !== yr || utc.getUTCMonth() !== mo - 1 || utc.getUTCDate() !== dy) return undefined;
  const rawFrac = match[7] ?? "";
  const frac = rawFrac.replace(/0+$/, "");
  const ms = wholeMs + Number(rawFrac.slice(0, 3).padEnd(3, "0"));
  return Number.isFinite(ms) ? { ms, sec: wholeMs / 1000, frac } : undefined;
}
const instant = (s: unknown): number => parseInstant(s)?.ms ?? NaN;
function compareInstant(a: PreciseInstant, b: PreciseInstant): number {
  if (a.sec !== b.sec) return a.sec < b.sec ? -1 : 1;
  return a.frac === b.frac ? 0 : a.frac < b.frac ? -1 : 1;
}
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
  if (!object(value) || value.ok === false || value.truncated === true || "error" in value) return;
  const sampledAt = instant(value.time);
  if (!freshSnapshot(sampledAt)) return;
  const { activeSubAgents, runningSubAgents } = value;
  const fields = ["activeSubAgents", "runningSubAgents"] as const;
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
  for (;;) {
    const lead = /^(?:<system>[\s\S]*?<\/system>|<supervisor>[\s\S]*?<\/supervisor>|\[System: workspace lineage[^\r\n]*\]|\[Role Reminder: [^\r\n]*\]|\[System: [^\r\n]*(?:recovering|recovered) [^\r\n]*\])(?=\s|$)/i.exec(body);
    if (lead) { body = body.slice(lead[0].length).trimStart(); continue; }
    const line = /^current ws\.agent\.snapshot\(\) => ([^\r\n]*)(?:\r?\n|$)/.exec(body);
    if (line) {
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

const RED_CALLS = new Set([
  "agent.list", "agent.status", "agent.listSpecialists", "agent.readConversation", "agent.summary", "agent.getQueue",
  "agent.snapshot", "agent.stop", "agent.create", "agent.unwatch", "agent.retire", "agent.send", "agent.watch",
  "agent.reportBlocker", "agent.requestDiscussion", "note.read", "note.list", "note.listTasks", "note.edit",
  "note.add", "note.editLines", "workspace.info", "workspace.details", "workspace.setStatusMessage",
  "script.list", "script.status", "help",
]);
const ORANGE_DISPATCH = new Set(["agent.delegate", "agent.wakeOrCreate", "agent.sendToTask"]);
const CHILD_ACTIVITY_CALLS = new Set([
  "agent.create", "agent.delegate", "agent.wakeOrCreate", "agent.send", "agent.sendToTask",
  "agent.stop", "agent.delete", "agent.retire", "script.start", "script.restart", "hook.runNow",
]);
function standaloneSnapshot(code: string, call: WorkspaceCall): boolean {
  return call.method === "agent.snapshot" && call.parts.length === 0 &&
    /^\s*return\s+await\s+$/.test(code.slice(0, call.offset)) &&
    /^\s*;?\s*$/.test(code.slice(call.end));
}
function topLevelCreate(call: WorkspaceCall, strings: string[]) {
  const opts = call.method === "agent.create" && dispatchOptions("create", call.parts, strings);
  return !!opts && literalString(opts.get("specialist") ?? "", strings) === "product-manager" &&
    opts.get("topLevel") === "true" && !opts.has("taskNoteId");
}

function atomicHandoff(scan: Scan, calls: WorkspaceCall[]) {
  if (calls.length !== 2) return false;
  const [create, send] = calls;
  if (!topLevelCreate(create, scan.strings) || send.method !== "agent.send" || send.parts.length !== 2) return false;
  const source = scan.executable;
  const name = /^\s*const\s+([A-Za-z_$][\w$]*)\s*=\s*await\s+$/.exec(source.slice(0, create.offset))?.[1];
  if (!name || name === "ws" || send.parts[0].replace(/\s+/g, "") !== name + ".id") return false;
  const between = source.slice(create.end, send.offset).replace(/\s+/g, "");
  return [";await", ";returnawait", `;if(${name}.ok!==true||!${name}.id)return${name};returnawait`].includes(between) &&
    /^\s*;?\s*$/.test(source.slice(send.end));
}

const LIST_FIELDS = "id:a.id,workspaceId:a.workspaceId,acpSessionId:a.acpSessionId,name:a.name,status:a.status," +
  "createdAt:a.createdAt,provider:a.provider,model:a.model,reasoningEffort:a.reasoningEffort,turnInFlight:a.turnInFlight," +
  "parentAgentId:a.parentAgentId??null,sponsorAgentId:a.sponsorAgentId??a.metadata?.sponsorAgentId??null," +
  "specialist:a.metadata?.specialist??null";
function returnsReceipt(code: string, call: WorkspaceCall): boolean {
  const prefix = code.slice(0, call.offset);
  const suffix = code.slice(call.end);
  if (/^\s*return\s+(?:await\s+)?$/.test(prefix)) return /^\s*;?\s*$/.test(suffix);
  const binding = /^\s*const\s+([A-Za-z_$][\w$]*)\s*=\s*await\s+$/.exec(prefix)?.[1];
  if (binding && /^\s*;\s*return\s+([A-Za-z_$][\w$]*)\s*;?\s*$/.exec(suffix)?.[1] === binding) return true;
  // The canonical list projection preserves identity fields from the actual list.
  return call.method === "agent.list" && /^\s*const\s+rows\s*=\s*await\s+$/.test(prefix) &&
    suffix.replace(/\s+/g, "").replace(/;$/, "") === ";returnJSON.stringify(rows.map(a=>({" + LIST_FIELDS + "})))";
}

type Blockers = { count: number; ids?: string[] };
type RotationState = {
  version: 1; sessionId: string; successorId?: string; retireBusyStreak: number; lastBlockers?: Blockers;
};
function rotationState(branch: Branch, sessionId: string): RotationState {
  for (let i = branch.length - 1; i >= 0; i--) {
    const entry = branch[i];
    if (entry.type !== "custom" || entry.customType !== STATE_ENTRY || !object(entry.data)) continue;
    const { version, sessionId: id, successorId, retireBusyStreak, lastBlockers } = entry.data;
    if (id !== sessionId || version !== 1 || !nonnegativeInt(retireBusyStreak) || retireBusyStreak > 3 ||
        (successorId !== undefined && !validId(successorId))) continue;
    const canonicalSuccessor = successorId === undefined ? undefined : canonicalId(successorId);
    if (!retireBusyStreak && lastBlockers === undefined) {
      return { version, sessionId, successorId: canonicalSuccessor, retireBusyStreak };
    }
    if (retireBusyStreak && object(lastBlockers) && nonnegativeInt(lastBlockers.count) && lastBlockers.count > 0) {
      const { count, ids } = lastBlockers;
      if (ids === undefined || Array.isArray(ids) && ids.length === count && ids.every(validId) && new Set(ids).size === count) {
        return { version, sessionId, successorId: canonicalSuccessor, retireBusyStreak, lastBlockers: { count, ids } };
      }
    }
  }
  return { version: 1, sessionId, retireBusyStreak: 0 };
}

type WireResult = {
  isError: boolean; structuredContent?: unknown; content: Array<{ type: string; text?: string }>;
};
// The PM guard must also load standalone, without the optional Pi package.
const rawKey = Symbol.for("grimoire.pi.raw-result.v1");
function receiptWire(event: ToolResultEvent): WireResult {
  const host: typeof globalThis & { [rawKey]?: Map<string, WeakMap<ToolResultEvent, Capture>> } = globalThis;
  const raw = host[rawKey]?.get(event.toolCallId)?.get(event);
  if (!raw) return event;
  return { ...event, content: raw.single ? [{ type: "text", text: raw.text }] : [] };
}
function wireText(event: WireResult) {
  const part = event.content.length === 1 ? event.content[0] : undefined;
  return part?.type === "text" ? part.text?.trim() : undefined;
}
const scalar = (text: string) => /^(?:"|(?:true|false|null|-?\d+(?:\.\d+)?)$)/.test(text) ? json(text) : text;
function toonRecord(text: string): Record<string, unknown> | undefined {
  const data: Record<string, unknown> = Object.create(null);
  const field = /^([A-Za-z][\w]*)(?::(?: (.*))?|(\[\d*\][^:]*:.*))$/;
  let current: Record<string, unknown> | null = data;
  for (const line of text.split(/\r?\n/)) {
    const indent = /^( *)/.exec(line)![1].length;
    if (indent === 0) {
      current = data;
      const match = field.exec(line);
      if (!match || match[1] in data) return;
      const [, key, raw, arrayHead] = match;
      if (arrayHead !== undefined) {
        data[key] = [];
        current = null; // Skip indented table/list rows under root array fields.
      } else {
        data[key] = raw === undefined ? Object.create(null) : scalar(raw);
        if (raw === undefined) current = data[key] as Record<string, unknown>;
      }
    } else if (current === null) {
      continue;
    } else if (indent === 2 && current !== data) {
      const match = field.exec(line.slice(2));
      if (!match || match[1] in current) return;
      const [, key, raw, arrayHead] = match;
      current[key] = arrayHead !== undefined ? [] : raw === undefined ? Object.create(null) : scalar(raw);
    } else if (indent >= 4 && current !== data) {
      continue; // Ignore grandchild fields (e.g. created.runsOn.target) without lifting keys.
    } else {
      return;
    }
  }
  return data;
}
function toonList(text: string) {
  const [header, ...lines] = text.split(/\r?\n/);
  const count = /^\[(\d+)\]:$/.exec(header);
  if (!count) return;
  const rows: string[][] = [];
  let inMetadata = false;
  for (const line of lines) {
    const first = /^  - ([A-Za-z].*)$/.exec(line);
    if (first) {
      rows.push([first[1]]);
      inMetadata = first[1] === "metadata:";
      continue;
    }
    const row = rows.at(-1);
    if (!row) return;
    // Only row fields and direct metadata fields carry identity evidence.
    // Ignore descendants of unrelated objects without lifting their keys.
    const field = /^ {4}(\S.*)$/.exec(line);
    if (field) {
      row.push(field[1]);
      inMetadata = field[1] === "metadata:";
    } else if (inMetadata && /^ {6}[A-Za-z]/.test(line)) {
      row.push(line.slice(4));
    } else if (!/^ {6,}\S/.test(line)) return;
  }
  if (rows.length !== Number(count[1])) return;
  const records = rows.map((row) => toonRecord(row.join("\n")));
  return records.every(object) ? records : undefined;
}

const TRUNCATED = /… \(truncated\) …|\[truncated\]|\.{3}\s*\(truncated\)/i;
const TRACE_FOOTER = /\r?\nws\.\* calls this script made before it failed \(their results were not returned\):/;
function wireValue(event: WireResult, retireDiagnostic = false): unknown {
  if (event.isError) return;
  if (event.structuredContent !== undefined) return event.structuredContent;
  const raw = wireText(event);
  const text = retireDiagnostic ? raw?.split(TRACE_FOOTER, 1)[0].trimEnd() : raw;
  if (!text || (!retireDiagnostic && TRUNCATED.test(text))) return;
  const parsed = json(text);
  return typeof parsed === "string" ? json(parsed) : parsed ?? (toonList(text) ?? toonRecord(text));
}

function createId(value: unknown, sessionId: string): string | undefined {
  return object(value) && value.ok === true && validId(value.id) && value.acpSessionId !== sessionId &&
    (value.agentId === undefined || (validId(value.agentId) && canonicalId(value.agentId) === canonicalId(value.id))) &&
    (value.specialist === undefined || value.specialist === "product-manager") &&
    (value.topLevel === undefined || value.topLevel === true) ? canonicalId(value.id) : undefined;
}

function createSuccessor(result: unknown, sessionId: string): string | undefined {
  const direct = createId(result, sessionId);
  if (direct) return direct;
  if (!object(result)) return;
  const ids = new Set<string>();
  for (const value of Object.values(result)) {
    const id = createId(value, sessionId);
    if (id) ids.add(id);
  }
  return ids.size === 1 ? [...ids][0] : undefined;
}

type ListOutcome =
  | { kind: "successor"; id: string }
  | { kind: "absent" }
  | { kind: "invalid" };

type ResolvedField<T> = { ok: true; value: T | undefined } | { ok: false };
function resolveDualField<T>(
  row: Record<string, unknown>,
  meta: Record<string, unknown> | undefined,
  key: string,
  valid: (v: unknown) => v is T,
  equal: (a: T, b: T) => boolean = (a, b) => a === b,
): ResolvedField<T> {
  const topVal = row[key];
  const metaVal = meta?.[key];
  const hasTop = topVal !== undefined && topVal !== null;
  const hasMeta = metaVal !== undefined && metaVal !== null;
  if (hasTop && !valid(topVal)) return { ok: false };
  if (hasMeta && !valid(metaVal)) return { ok: false };
  if (hasTop && hasMeta && !equal(topVal, metaVal)) return { ok: false };
  return { ok: true, value: hasTop ? topVal : hasMeta ? metaVal : undefined };
}

function classifyListRoster(value: unknown, sessionId: string): ListOutcome {
  if (!Array.isArray(value)) return { kind: "invalid" };
  type ParsedRow = {
    id: string;
    cid: string;
    workspaceId: string;
    acpSessionId: string | undefined;
    status: string;
    createdAt: PreciseInstant | undefined;
    specialist: string | undefined;
    parentAgentId: string | undefined;
    sponsorAgentId: string | undefined;
  };
  const seenIds = new Set<string>();
  const parsed: ParsedRow[] = [];
  const sameId = (a: string, b: string) => canonicalId(a) === canonicalId(b);
  for (const row of value) {
    if (!object(row) || !validId(row.id)) return { kind: "invalid" };
    const cid = canonicalId(row.id);
    if (seenIds.has(cid)) return { kind: "invalid" };
    seenIds.add(cid);
    if (typeof row.status !== "string" ||
        (!LIVE_STATUSES.has(row.status) && !TERMINAL_STATUSES.has(row.status))) {
      return { kind: "invalid" };
    }
    if (!nonblankString(row.workspaceId)) return { kind: "invalid" };
    if (row.metadata !== undefined && row.metadata !== null && !object(row.metadata)) {
      return { kind: "invalid" };
    }
    const meta = object(row.metadata) ? row.metadata : undefined;
    const specialist = resolveDualField(row, meta, "specialist", nonblankString);
    const parentAgentId = resolveDualField(row, meta, "parentAgentId", validId, sameId);
    const sponsorAgentId = resolveDualField(row, meta, "sponsorAgentId", validId, sameId);
    if (!specialist.ok || !parentAgentId.ok || !sponsorAgentId.ok) return { kind: "invalid" };
    if (parentAgentId.value !== undefined && canonicalId(parentAgentId.value) === cid) {
      return { kind: "invalid" };
    }
    let createdAt: PreciseInstant | undefined;
    if (row.createdAt !== undefined) {
      createdAt = parseInstant(row.createdAt);
      if (!createdAt) return { kind: "invalid" };
    }
    let acpSessionId: string | undefined;
    if (row.acpSessionId !== undefined && row.acpSessionId !== null) {
      if (!nonblankString(row.acpSessionId)) return { kind: "invalid" };
      acpSessionId = row.acpSessionId;
    }
    parsed.push({
      id: row.id,
      cid,
      workspaceId: row.workspaceId,
      acpSessionId,
      status: row.status,
      createdAt,
      specialist: specialist.value,
      parentAgentId: parentAgentId.value,
      sponsorAgentId: sponsorAgentId.value,
    });
  }
  const topPm = (row: ParsedRow) =>
    row.specialist === "product-manager" && row.parentAgentId === undefined && LIVE_STATUSES.has(row.status);
  const self = parsed.filter((row) => row.acpSessionId === sessionId);
  if (self.length !== 1 || !topPm(self[0])) return { kind: "invalid" };
  if (parsed.some((row) => row.workspaceId !== self[0].workspaceId)) return { kind: "invalid" };
  const liveTopPms = parsed.filter(topPm);
  const pmSessions = new Set<string>();
  for (const row of liveTopPms) {
    if (!row.acpSessionId || pmSessions.has(row.acpSessionId)) return { kind: "invalid" };
    pmSessions.add(row.acpSessionId);
  }
  const selfAt = self[0].createdAt;
  const candidates = liveTopPms.filter((row) => row.cid !== self[0].cid);
  const eligible = selfAt !== undefined
    ? candidates.filter((row) => !(row.createdAt !== undefined && compareInstant(row.createdAt, selfAt) < 0))
    : candidates;
  if (eligible.length === 0) return { kind: "absent" };
  if (eligible.length === 1) return { kind: "successor", id: eligible[0].cid };
  const sponsored = eligible.filter(
    (row) => row.sponsorAgentId !== undefined && canonicalId(row.sponsorAgentId) === self[0].cid,
  );
  return sponsored.length === 1 ? { kind: "successor", id: sponsored[0].cid } : { kind: "invalid" };
}

function isAuthoritativeRosterList(call: WorkspaceCall, strings: string[]): boolean {
  if (call.method !== "agent.list") return false;
  if (call.parts.length === 0) return true;
  if (call.parts.length !== 1) return false;
  const arg = call.parts[0];
  if (arg === "true" || arg === "false") return true;
  const fields = objectFields(arg, strings);
  if (!fields) return false;
  for (const [key, val] of fields) {
    if (key === "scope") {
      const scope = literalString(val, strings);
      if (scope !== "top-level" && scope !== "all") return false;
    } else if (key === "parentAgentId") {
      if (val !== "null" && val !== "undefined") return false;
    } else if (key === "includeCompleted" || key === "includeRetired") {
      if (val !== "true" && val !== "false") return false;
    } else {
      return false;
    }
  }
  return true;
}

function busyCause(line: string): Blockers | undefined {
  const parsed = /^([1-9]\d*) active child agent\(s\) still running a turn: (.+)\. Stop them or wait for them to finish, then retire again\.$/.exec(line);
  if (!parsed) return;
  const count = Number(parsed[1]);
  if (!nonnegativeInt(count)) return;
  const ids = Array.from(parsed[2].matchAll(/\((agent-[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12})\)/ig), (match) => match[1].toLowerCase());
  return ids.length === count && new Set(ids).size === count ? { count, ids } : { count };
}

export function reduceRetireReceipt(event: WireResult,
  previous: Pick<RotationState, "retireBusyStreak" | "lastBlockers">) {
  const prefix = "Error: invalid params: cannot retire: ";
  function decodeBusy(error: string | undefined, expected: string) {
    const line = error?.split(/\r?\n/, 1)[0];
    return line?.startsWith(expected) && !TRUNCATED.test(line) ? busyCause(line.slice(expected.length)) : undefined;
  }
  let busy: Blockers | undefined;
  let retired = false;
  if (event.isError) {
    // Use the first error line, never its duplicate/truncated trace footer.
    busy = decodeBusy(wireText(event), "Error: " + prefix);
  } else {
    const value = wireValue(event, true);
    const data = object(value) && "retireRes" in value
      ? (value.sendOk === true && (!("delivery" in value) || value.delivery === "delivered") ? value.retireRes : undefined)
      : value;
    if (object(data) && !("retireRes" in data)) {
      if (data.retired === false && typeof data.err === "string") {
        busy = decodeBusy(data.err, prefix);
      }
      retired = data.ok === true && data.retired === true && validId(data.agentId) &&
        Number.isFinite(instant(data.retiredAt)) && !TRUNCATED.test(wireText(event) ?? "");
    }
  }
  const prior = previous.lastBlockers;
  const progress = prior && busy && (busy.count < prior.count ||
    (prior.ids && busy.ids && prior.ids.some((id) => !busy!.ids!.includes(id))));
  const retireBusyStreak = retired ? 0 : !busy ? previous.retireBusyStreak :
    progress ? 1 : Math.min(3, previous.retireBusyStreak + 1);
  return { busy, retired, retireBusyStreak };
}

type SnapshotFlight = {
  sessionId: string;
  turn: number;
  epoch: number;
  pending: Set<string>;
  outcomes: Array<DrainSnapshot | "invalid">;
};
type ListFlight = {
  sessionId: string;
  turn: number;
  pending: Set<string>;
  outcomes: ListOutcome[];
  sawArray: boolean;
};
type Receipt =
  | { kind: "create" | "retire" }
  | { kind: "list"; sessionId: string; turn: number; flight: ListFlight }
  | { kind: "snapshot"; sessionId: string; epoch: number; turn: number; flight: SnapshotFlight };
export default function pmNoFileGuard(pi: ExtensionAPI) {
  let active = false;
  let sessionId = "";
  let drain: DrainSnapshot | undefined;
  let drainEpoch = 0;
  let turnGeneration = 0;
  let lastBusyAt = -Infinity;
  let snapshotFlight: SnapshotFlight | undefined;
  let listFlight: ListFlight | undefined;
  let rosterFenced = false;
  const cache = new Map<string, MeterEntry>();
  const receipts = new Map<string, Receipt>();
  const invalidateDrain = () => {
    drain = undefined;
    drainEpoch++;
    snapshotFlight = undefined;
  };

  function branchFor(ctx: ExtensionContext) {
    const id = ctx.sessionManager?.getSessionId?.() ?? "";
    if (id !== sessionId) {
      sessionId = id;
      active = false;
      turnGeneration++;
      lastBusyAt = -Infinity;
      listFlight = undefined;
      rosterFenced = false;
      invalidateDrain();
      cache.clear();
      receipts.clear();
    }
    return ctx.sessionManager?.getBranch?.() ?? [];
  }
  function syncTools() {
    if (!active) return;
    const current = pi.getActiveTools();
    const next = current.filter((name) => !isBlockedToolName(name));
    if (next.length !== current.length) pi.setActiveTools(next);
  }
  const tierFor = (ctx: ExtensionContext, branch: Branch, state: RotationState, prompt?: string) =>
    Math.max(capacityTier(ctx, branch, cache, prompt), state.retireBusyStreak >= 2 ? state.retireBusyStreak : 0);
  const reject = (reason: string) => ({ block: true, reason: "[pm-no-file-guard] " + reason });
  const attach = (_event: unknown, ctx: ExtensionContext) => {
    branchFor(ctx);
    turnGeneration++;
    lastBusyAt = -Infinity;
    listFlight = undefined;
    invalidateDrain();
    receipts.clear();
    active ||= isGuardedPmSession(ctx);
    syncTools();
  };

  pi.on("session_start", attach);
  pi.on("session_tree", attach);
  pi.on("model_select", (_event, ctx) => {
    branchFor(ctx);
    active ||= isGuardedPmSession(ctx);
    syncTools();
  });

  pi.on("before_agent_start", (event, ctx) => {
    const branch = branchFor(ctx);
    const prompt = event.messageType === "user" ? event.prompt : undefined;
    active ||= isGuardedPmSession(ctx, event.systemPrompt, prompt);
    if (!active) return;
    turnGeneration++;
    lastBusyAt = -Infinity;
    listFlight = undefined;
    invalidateDrain();
    drain = prompt === undefined ? undefined : inbound(prompt).snapshot;
    if (drain && drain.running > 0) lastBusyAt = drain.sampledAt;
    syncTools();
    const sections = event.systemPromptOptions?.sections;
    if (!sections) return;
    sections.context_mode = PM_CONTEXT;
    const tier = tierFor(ctx, branch, rotationState(branch, sessionId), prompt);
    if (tier) sections.pm_rotation = SECTIONS[tier];
    else delete sections.pm_rotation;
  });

  pi.on("tool_call", (event, ctx) => {
    const branch = branchFor(ctx);
    active ||= isGuardedPmSession(ctx);
    if (!active) return;
    const { toolName, toolCallId } = event;
    if (toolName === "ctx_search") {
      const input = event.input;
      if (!object(input) || (input.scope !== undefined && input.scope !== "session")) {
        return reject('Use ctx_search only with scope:"session".');
      }
      // Pi passes these same validated arguments to the tool's execute().
      input.scope = "session";
      return;
    }
    if (toolName === "ctx_resume") return;
    if (isBlockedToolName(toolName)) {
      return reject(`Product Manager cannot call "${toolName}". Coordinate through workspace_api; delegate reads to scout/test-runner and edits to implementor.`);
    }
    if (isBlockedMcpRequest(toolName, event.input)) {
      return reject(`Product Manager cannot target a denylisted MCP server or tool through "${toolName}".`);
    }
    const workspaceApi = isWorkspaceApi(toolName);
    if (!workspaceApi && (toolName.startsWith("mcp__") || MCP_TARGET_TOOLS.has(toolName) ||
      toolName === "codegraph" || isSkillTool(toolName))) return;
    const state = rotationState(branch, sessionId);
    const tier = tierFor(ctx, branch, state);
    if (!workspaceApi) {
      if (tier === 3) return reject("Red handoff allows only retirement coordination through workspace_api.");
      return;
    }
    const code = "code" in event.input ? event.input.code : undefined;
    const scan = scanWorkspaceCode(typeof code === "string" ? code : "");
    if (!scan) return reject(DISPATCH_RULE);
    const parsed = workspaceCalls(scan.executable);
    const violation = baselineViolation(scan, parsed);
    if (violation) return reject(violation === DISPATCH_RULE ? violation :
      "Product Manager is forbidden from using " + violation + " inside workspace_api. Delegate file verification and use only pure ws.git.commit after verification.");
    const { calls, indirect } = parsed;
    const topPm = (call: WorkspaceCall) => topLevelCreate(call, scan.strings);
    const listPending = !!(listFlight && listFlight.sessionId === sessionId &&
      listFlight.turn === turnGeneration && listFlight.pending.size > 0);
    const verifiedSuccessorId = (rosterFenced || listPending) ? undefined : state.successorId;
    // Host shim (retire once Intent splits retireSelf({ reason? }) and checks top-level PM liveness):
    for (const call of calls) {
      if (call.method !== "agent.retire") continue;
      const arg = literalString(call.parts[0] ?? "", scan.strings)?.trim();
      if (arg && validId(arg)) {
        return reject("ws.agent.retire(reason?) only soft-retires YOUR OWN session; use ws.agent.stop(childId) to retire a child agent and free its task.");
      }
      if (!verifiedSuccessorId) {
        return reject('ws.agent.retire() requires a verified successor PM first (create one or run standalone `return await ws.agent.list({ scope: "top-level" });`). To stop a child agent, use ws.agent.stop(childId).');
      }
    }
    if (tier === 2) {
      if (calls.some((c) => ORANGE_DISPATCH.has(c.method) || c.method === "agent.create" && !topPm(c))) {
        return reject("Drain Lock: no new work dispatch. Finish or hand off the work already running.");
      }
      if (calls.some(topPm)) {
        if (indirect || calls.length !== 1) {
          return reject("Drain Lock: create one standalone sibling PM per zero-running snapshot; never combine create with other calls or GO.");
        }
        if (!drain || !freshSnapshot(drain.sampledAt)) return reject("Drain Lock: confirm zero running children in a current-turn snapshot before creating a successor PM.");
        if (drain.running > 0) return reject("Drain Lock: children are still running. Wait for zero before creating a successor PM.");
      }
    }
    if (tier === 3) {
      if (indirect || calls.some((c) => !RED_CALLS.has(c.method) || c.method === "agent.create" && !topPm(c))) {
        return reject("Red handoff allows only retirement coordination; remove calls outside the whitelist.");
      }
      const unverified = calls.some((c) => {
        if (c.method !== "agent.send" && c.method !== "agent.watch") return false;
        const target = literalString(c.parts[0] ?? "", scan.strings);
        return !verifiedSuccessorId || !validId(target) || canonicalId(target) !== verifiedSuccessorId;
      });
      if (unverified && !atomicHandoff(scan, calls)) {
        return reject("Red handoff: send or watch only the verified successor from PM create or ws.agent.list().");
      }
    }

    const isStandaloneSnap = calls.length === 1 && !indirect && standaloneSnapshot(scan.executable, calls[0]);
    if (calls.some((c) => CHILD_ACTIVITY_CALLS.has(c.method)) ||
        (!isStandaloneSnap && calls.some((c) => c.method === "agent.snapshot"))) {
      invalidateDrain();
    } else if (isStandaloneSnap) {
      drain = undefined;
    }

    if (!toolCallId || event.parentToolCallId || !sessionId) return;
    const agentCreates = calls.filter(({ method }) => method === "agent.create");
    if (calls.some(({ method }) => method === "agent.retire")) {
      receipts.set(toolCallId, { kind: "retire" });
    } else if (isStandaloneSnap) {
      if (!snapshotFlight || snapshotFlight.sessionId !== sessionId ||
          snapshotFlight.turn !== turnGeneration || snapshotFlight.epoch !== drainEpoch ||
          snapshotFlight.pending.size === 0) {
        drainEpoch++;
        snapshotFlight = { sessionId, turn: turnGeneration, epoch: drainEpoch, pending: new Set(), outcomes: [] };
      }
      snapshotFlight.pending.add(toolCallId);
      receipts.set(toolCallId, {
        kind: "snapshot", sessionId, epoch: snapshotFlight.epoch, turn: turnGeneration, flight: snapshotFlight,
      });
    } else if (!indirect && agentCreates.length === 1 && topPm(agentCreates[0])) {
      receipts.set(toolCallId, { kind: "create" });
    } else if (!indirect && calls.length === 1 && returnsReceipt(scan.executable, calls[0]) &&
        isAuthoritativeRosterList(calls[0], scan.strings)) {
      if (!listFlight || listFlight.sessionId !== sessionId ||
          listFlight.turn !== turnGeneration || listFlight.pending.size === 0) {
        listFlight = { sessionId, turn: turnGeneration, pending: new Set(), outcomes: [], sawArray: false };
      }
      listFlight.pending.add(toolCallId);
      receipts.set(toolCallId, {
        kind: "list", sessionId, turn: turnGeneration, flight: listFlight,
      });
    }
  });

  pi.on("tool_result", (event, ctx) => {
    const branch = branchFor(ctx);
    if (!active || !isWorkspaceApi(event.toolName) || event.parentToolCallId) return;
    const receipt = receipts.get(event.toolCallId);
    if (!receipt) return;
    receipts.delete(event.toolCallId); // A result may be replayed, but must not count twice.
    const wire = receiptWire(event);
    if (receipt.kind === "snapshot") {
      if (receipt.sessionId !== sessionId || receipt.turn !== turnGeneration ||
          receipt.epoch !== drainEpoch || receipt.flight !== snapshotFlight) {
        return;
      }
      receipt.flight.pending.delete(event.toolCallId);
      const parsed = drainSnapshot(wireValue(wire));
      if (parsed && parsed.running > 0) lastBusyAt = Math.max(lastBusyAt, parsed.sampledAt);
      receipt.flight.outcomes.push(parsed ?? "invalid");
      if (receipt.flight.pending.size > 0) return;
      const outcomes = receipt.flight.outcomes;
      snapshotFlight = undefined;
      if (outcomes.every((o): o is DrainSnapshot => o !== "invalid" && o.running === 0 && o.sampledAt > lastBusyAt)) {
        drain = { running: 0, sampledAt: Math.min(...outcomes.map((o) => o.sampledAt)) };
      } else {
        invalidateDrain();
      }
      return;
    }
    const state = rotationState(branch, sessionId);
    if (receipt.kind === "list") {
      if (receipt.sessionId !== sessionId || receipt.turn !== turnGeneration || receipt.flight !== listFlight) {
        return;
      }
      receipt.flight.pending.delete(event.toolCallId);
      const rawList = wireValue(wire);
      if (Array.isArray(rawList)) receipt.flight.sawArray = true;
      receipt.flight.outcomes.push(classifyListRoster(rawList, sessionId));
      if (receipt.flight.pending.size > 0) return;
      const { outcomes, sawArray } = receipt.flight;
      listFlight = undefined;
      const first = outcomes[0];
      if (first?.kind === "successor" &&
          outcomes.every((o) => o.kind === "successor" && canonicalId(o.id) === canonicalId(first.id)) &&
          (state.successorId === undefined || canonicalId(state.successorId) === canonicalId(first.id))) {
        rosterFenced = false;
        if (first.id !== state.successorId) pi.appendEntry(STATE_ENTRY, { ...state, successorId: first.id });
      } else if (state.successorId === undefined && outcomes.every((o) => o.kind === "absent")) {
        // Validated absence with no prior successor grants nothing and leaves drain intact.
      } else if (outcomes.length > 1 || sawArray) {
        rosterFenced = true;
        invalidateDrain();
        if (state.successorId !== undefined) pi.appendEntry(STATE_ENTRY, { ...state, successorId: undefined });
      }
      return;
    }
    if (receipt.kind === "retire") {
      const { busy, retired, retireBusyStreak } = reduceRetireReceipt(wire, state);
      if (!busy && !retired) return;
      pi.appendEntry(STATE_ENTRY, { ...state, retireBusyStreak, lastBlockers: busy });
      if (busy && retireBusyStreak === 1) pi.sendMessage({
        customType: "pm-rotation-advisory",
        content: "Retirement was refused because children are still running. Wait for progress before retrying; do not repeat a delivered GO.",
        display: true,
      }, { deliverAs: "nextTurn" });
      return;
    }

    const successorId = createSuccessor(wireValue(wire), sessionId);
    if (successorId) {
      rosterFenced = false;
      if (successorId !== state.successorId) pi.appendEntry(STATE_ENTRY, { ...state, successorId });
    }
  });
}
