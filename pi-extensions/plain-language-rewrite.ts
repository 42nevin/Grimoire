import type { ContextEvent, ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

const HEADING = "## Plain language for the user";
const ENGLISH = "Use plain English for questions, blockers, updates, and handoffs";
const PLAIN_LANGUAGE = "Use plain language (in the user's configured language from AGENTS.md) " +
  "for questions, blockers, updates, and handoffs";
const LEAD_SYSTEM_RE = /^(\s*<system>[ \t]*\r?\n)([\s\S]*?)(\r?\n<\/system>(?=\r?\n|$)[\s\S]*)$/;

function rewrite(text: string): string | undefined {
  if (!text.includes(ENGLISH)) return;
  // Keep original line endings and do not treat a fenced example as a harness section.
  const lines = text.split(/(\r?\n)/);
  let fence = "";
  let changed = false;
  for (let i = 0; i < lines.length; i += 2) {
    const line = lines[i];
    const marker = /^ {0,3}(`{3,}|~{3,})(.*)$/.exec(line);
    if (fence) {
      if (marker && marker[1].startsWith(fence) && /^[ \t]*$/.test(marker[2])) fence = "";
      continue;
    }
    if (marker && (marker[1][0] === "~" || !marker[2].includes("`"))) {
      fence = marker[1];
      continue;
    }
    if (line !== HEADING) continue;
    const paragraph = lines[i + 2] === "" ? i + 4 : i + 2;
    const firstLine = lines[paragraph];
    if (!firstLine?.startsWith(ENGLISH)) continue;
    const rest = firstLine.slice(ENGLISH.length);
    if (rest && !/^[.,](?:\s|$)/.test(rest)) continue;
    lines[paragraph] = PLAIN_LANGUAGE + rest;
    changed = true;
  }
  if (changed) return lines.join("");
}

function rewriteBootstrap(text: string): string | undefined {
  const match = LEAD_SYSTEM_RE.exec(text);
  if (!match) return;
  const body = rewrite(match[2]);
  if (body !== undefined) return match[1] + body + match[3];
}

function hasUserMessage(ctx: ExtensionContext): boolean {
  return (ctx.sessionManager?.getBranch?.() ?? []).some(
    (entry) => entry.type === "message" && entry.message.role === "user",
  );
}

function rewriteOpeningUser(messages: ContextEvent["messages"]) {
  const index = messages.findIndex((m) => m.role === "user");
  if (index < 0) return;
  const msg = messages[index];
  if (typeof msg.content === "string") {
    const next = rewriteBootstrap(msg.content);
    if (next === undefined) return;
    const outbound = messages.slice();
    outbound[index] = { ...msg, content: next };
    return outbound;
  }
  if (!Array.isArray(msg.content)) return;
  const textIndex = msg.content.findIndex((p) => p?.type === "text" && typeof p.text === "string");
  if (textIndex < 0) return;
  const part = msg.content[textIndex];
  if (part.type !== "text") return;
  const next = rewriteBootstrap(part.text);
  if (next === undefined) return;
  const content = msg.content.slice();
  content[textIndex] = { ...part, text: next };
  const outbound = messages.slice();
  outbound[index] = { ...msg, content };
  return outbound;
}

export default function plainLanguageRewrite(pi: ExtensionAPI) {
  // Intent ACP delivers the harness bootstrap inside a leading <system> block
  // on the opening user turn; rewrite once at ingress on new sessions and via
  // context for already-started/resumed sessions without touching later turns
  // or replacing Pi's rendered systemPrompt. Retire on native language precedence.
  pi.on("input", (event, ctx) => {
    if (hasUserMessage(ctx)) return;
    const text = rewriteBootstrap(event.text);
    if (text !== undefined) return { action: "transform", text };
  });

  pi.on("before_agent_start", ({ systemPromptOptions: options }) => {
    if (!options || options.forceSystemPrompt !== undefined) return;
    for (const key of ["customPrompt", "appendSystemPrompt"] as const) {
      const text = options[key];
      if (text) options[key] = rewrite(text) ?? text;
    }
  });

  pi.on("context", ({ messages }) => {
    const outbound = rewriteOpeningUser(messages);
    if (outbound) return { messages: outbound };
  });
}
