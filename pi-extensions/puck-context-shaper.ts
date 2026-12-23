import { createHash } from "node:crypto";
import { isDeepStrictEqual } from "node:util";
import type { ContextEvent, ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { captured } from "./puck-pre-capture.ts";
import { isGuardedPmSession } from "./pm-no-file-guard.ts";

const BATCH = [
  "One tool per turn: combine shell/file probes in one ctx_execute or ctx_batch.",
  "Batch independent API calls with workspace_api Promise.all; combine lookups in ctx_search({queries:[...]}).",
].join("\n");
const BYTE_CUT = /^Cut, (\d+) B\. Call ctx_search\(\{queries:\[.*\],\s*source:\s*"(s[0-9a-z]+)"\}\)(?: \((?:\[""\] )?in order\))?$/;
const READ_CUT = /^Cut, stored whole\. Call ctx_search\(\{queries:\[.*\],\s*source:\s*"(s[0-9a-z]+)"\}\) \((?:\[""\]: )?all (\d+) lines?\)$/;
const INLINE = 24 * 1024;
const PREVIEW = 4096;

// Remove a route as soon as it gains prefix caching. Never infer this from
// the Gemini family alone: API and Web deployments need not share a cache.
function stateless({ model }: ExtensionContext) {
  if (!model || (model.provider && model.provider !== "magpie")) return false;
  return /^(?:magpie\/)?(?:group\/(?:puck|gwion|gemini-4-(?:carbon|neon))|gemini-web\/gemini-4-(?:carbon|neon))$/.test(model.id);
}

function cutSource(stub: string, tool: string, raw: { text: string; rawBytes: number }) {
  const bytes = BYTE_CUT.exec(stub);
  if (bytes) return Number(bytes[1]) === raw.rawBytes ? bytes[2] : undefined;
  // Newer whole-file pointers report lines instead of bytes. A trailing
  // newline terminates the last line; it does not add an empty one.
  const read = tool === "read" && READ_CUT.exec(stub);
  if (!read) return;
  let lines = raw.text.endsWith("\n") ? 0 : 1;
  for (let i = raw.text.indexOf("\n"); i !== -1; i = raw.text.indexOf("\n", i + 1)) lines++;
  if (lines === Number(read[2])) return read[1];
}

function preview(raw: string, footer: string) {
  const separator = "\n[… middle omitted …]\n";
  const budget = PREVIEW - Buffer.byteLength(separator + "\n" + footer);
  if (budget < 128) return;
  const bytes = Buffer.from(raw);
  let head = Math.floor(budget * 0.7);
  let tail = bytes.length - (budget - head);
  // Never display half a UTF-8 code point at either cut.
  while ((bytes[head] & 0xc0) === 0x80) head--;
  while ((bytes[tail] & 0xc0) === 0x80) tail++;
  return bytes.toString("utf8", 0, head) + separator + bytes.toString("utf8", tail) + "\n" + footer;
}

type Fold = {
  sourceHandle: string; stubText: string; rawBytes: number; toolName: string; digest: string;
};
const digest = (text: string) => createHash("sha256").update(text).digest("hex");

// Only whole direct reads qualify. Keep projections, mixed batches, different
// slices and failed refreshes: they need not contain the earlier evidence.
function snapshotKey(name: string, args: Record<string, unknown>) {
  if (name === "read" && typeof args.path === "string") {
    return JSON.stringify(["read", args.path, args.offset, args.limit]);
  }
  if (name !== "workspace_api" && !name.endsWith("__workspace_api")) return;
  if (typeof args.code !== "string") return;
  const call = args.code.trim().replace(/^(?:return\s+)?(?:await\s+)?/, "").replace(/;$/, "").trim();
  const note = /^ws\.note\.read\(\s*(["'])([^"'\\]+)\1\s*\)$/.exec(call);
  if (note) return "note:" + note[2];
  const agent = /^ws\.agent\.(list|snapshot|listSpecialists)\(\s*\)$/.exec(call);
  if (agent) return "agent:" + agent[1];
}

function shape(messages: ContextEvent["messages"], restored: Map<string, Fold>) {
  const calls = new Map<string, { name: string; key: string }>();
  const snapshots = new Map<number, string>();
  for (const [index, message] of messages.entries()) {
    if (message.role === "user" || message.role === "assistant") calls.clear();
    if (message.role === "toolResult") {
      const call = calls.get(message.toolCallId);
      if (call?.name === message.toolName) snapshots.set(index, call.key);
    }
    if (message.role !== "assistant") continue;
    for (const part of message.content) {
      if (part.type !== "toolCall") continue;
      const key = snapshotKey(part.name, part.arguments);
      if (key) calls.set(part.id, { name: part.name, key });
    }
  }

  const latest = new Map<string, Extract<ContextEvent["messages"][number], { role: "toolResult" }>>();
  const outbound = messages.slice();
  let turns = 0;
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    if (m.role === "user") turns = 2;
    if (m.role === "assistant" && m.content.some(p => p.type === "toolCall")) turns++;
    if (m.role !== "toolResult") continue;
    const key = snapshots.get(i);
    if (m.isError) {
      if (key) latest.delete(key);
      continue;
    }
    if (key) {
      const next = latest.get(key);
      latest.set(key, m);
      // A → B → A has two changes. Changed observations retain the normal
      // age-based summary and search handle, not a superseded marker.
      if (next && isDeepStrictEqual(m.content, next.content) && isDeepStrictEqual(m.details, next.details)) {
        outbound[i] = { ...m, content: [{ type: "text", text: "[superseded by later call]" }] };
        continue;
      }
    }
    if (turns < 2) continue;
    const fold = restored.get(m.toolCallId);
    const part = m.content[0];
    if (!fold || fold.toolName !== m.toolName || m.content.length !== 1 ||
      part?.type !== "text" || digest(part.text) !== fold.digest) continue;
    const summary = part.text.slice(0, 140).replace(/\s+/g, " ").trim();
    outbound[i] = { ...m, content: [{ type: "text", text: m.toolName + ": " + summary + "…\n" + fold.stubText }] };
  }
  return outbound;
}

export default function puckContextShaper(pi: ExtensionAPI) {
  const restored = new Map<string, Fold>();
  let pm = false;
  let sessionId = "";

  function syncSession(ctx: ExtensionContext) {
    const id = ctx.sessionManager?.getSessionId?.() ?? "";
    if (id !== sessionId) {
      sessionId = id;
      restored.clear();
      pm = false;
    }
  }

  const refreshSession = (_event: unknown, ctx: ExtensionContext) => {
    syncSession(ctx);
    pm = isGuardedPmSession(ctx);
  };

  pi.on("session_start", refreshSession);
  pi.on("session_tree", refreshSession);
  pi.on("before_agent_start", (event, ctx) => {
    syncSession(ctx);
    pm ||= isGuardedPmSession(ctx, event.systemPrompt, event.messageType === "user" ? event.prompt : undefined);
    const sections = event.systemPromptOptions?.sections;
    if (sections && !pm && stateless(ctx)) sections.puck_batch = BATCH;
  });
  pi.on("tool_result", (event, ctx) => {
    if (!stateless(ctx) || event.parentToolCallId || event.content.length !== 1) return;
    const raw = captured(event);
    const part = event.content[0];
    if (!raw || part.type !== "text" || part.text === raw.text) return;
    const stubText = part.text.trimEnd().split("\n").at(-1) ?? "";
    if (Buffer.byteLength(stubText) > PREVIEW) return;
    const sourceHandle = cutSource(stubText, event.toolName, raw);
    if (!sourceHandle) return;

    const text = raw.rawBytes <= INLINE ? raw.text : preview(raw.text, stubText);
    if (!text) return;
    if (raw.rawBytes <= INLINE) {
      restored.set(event.toolCallId, { sourceHandle, stubText, rawBytes: raw.rawBytes,
        toolName: event.toolName, digest: digest(raw.text) });
      if (restored.size > 512) restored.delete(restored.keys().next().value!);
    }
    return { content: [{ type: "text", text }], structuredContent: event.structuredContent };
  });
  pi.on("context", (event, ctx) => {
    if (!stateless(ctx)) return;
    return { messages: shape(event.messages, restored) };
  });
}
