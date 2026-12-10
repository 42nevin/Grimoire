import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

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
  if (call?.parts.length !== 1) return false;
  const options = objectFields(call.parts[0], strings);
  if (!options) return false;
  const specialist = literalString(options.get("specialist") ?? "", strings);
  const allowed = specialist !== undefined && teamAgents.includes(specialist);
  if (method === "create") {
    return allowed || (specialist === "product-manager" && options.get("topLevel") === "true");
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

export function isGuardedPmSession(
  ctx: ExtensionContext,
  systemPrompt?: string,
  userPrompt?: string,
): boolean {
  const prompt = systemPrompt ?? ctx.getSystemPrompt?.() ?? "";
  if (textHasPmMarker(prompt)) return true;
  if (typeof userPrompt === "string" && textHasPmMarker(userPrompt)) return true;

  // Intent injects <specialist_role> (including the PM sentinel) in the first user message.
  // Inspect session branch entries so resumed sessions and tool_call hooks stay guarded.
  const entries = ctx.sessionManager?.getBranch?.();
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
  if (!scanned || hasInvalidDispatch(scanned.executable, scanned.strings)) return DISPATCH_RULE;
  for (const { re, label } of BLOCKED_WS_PATTERNS) {
    if (re.test(scanned.executable)) return label;
  }
  return null;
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

  pi.on("session_start", (_event, ctx) => {
    active = isGuardedPmSession(ctx);
    if (active) syncActiveTools(ctx.model);
  });

  pi.on("before_agent_start", (event, ctx) => {
    const userPrompt = event.messageType === "user" ? event.prompt : undefined;
    active = active || isGuardedPmSession(ctx, event.systemPrompt, userPrompt);
    if (!active) return;
    syncActiveTools(ctx.model);
  });

  pi.on("model_select", (event, ctx) => {
    if (!active && !isGuardedPmSession(ctx)) return;
    active = true;
    syncActiveTools(event.model ?? ctx.model);
  });

  pi.on("tool_call", (event, ctx) => {
    if (!active && !isGuardedPmSession(ctx)) return;
    active = true;

    const toolName = event.toolName;

    if (isBlockedToolName(toolName)) {
      return {
        block: true,
        reason: `[pm-no-file-guard] Product Manager is forbidden from calling "${toolName}". Use workspace_api for coordination; delegate file inspection to test-runner or scout, and file edits to implementor.`,
      };
    }

    if (isGoogleInteractionsModel(ctx.model) && UNROUTED_BILI_TOOL_NAMES.has(toolName)) {
      return {
        block: true,
        reason: `[pm-no-file-guard] Tool "${toolName}" is unavailable on google-interactions (billion-context does not intercept Google Interactions API). Rely on native 1M context, implicit prompt caching, and PM self-rotation (< 180 msgs / 2 MB).`,
      };
    }

    if (isWorkspaceApi(toolName)) {
      const code =
        event.input &&
        typeof event.input === "object" &&
        typeof (event.input as Record<string, unknown>).code === "string"
          ? ((event.input as Record<string, unknown>).code as string)
          : "";
      const violation = checkWorkspaceApiCode(code);
      if (violation) {
        return {
          block: true,
          reason: violation === DISPATCH_RULE ? "[pm-no-file-guard] " + violation :
            `[pm-no-file-guard] Product Manager is forbidden from using ${violation} inside workspace_api. Delegate file/hash/git-status verification to test-runner, and use only pure ws.git.commit(message, { files, userRequested: true }) after verification PASS.`,
        };
      }
    }
  });
}
