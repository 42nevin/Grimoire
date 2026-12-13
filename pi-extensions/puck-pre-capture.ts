import type { ExtensionAPI, ToolResultEvent } from "@earendil-works/pi-coding-agent";

export type Capture = { text: string; rawBytes: number; single: boolean };
const key = Symbol.for("grimoire.pi.raw-result.v1");
type Bridge = Map<string, WeakMap<ToolResultEvent, Capture>>;
const host: typeof globalThis & { [key]?: Bridge } = globalThis;

export function captured(event: ToolResultEvent) {
  return host[key]?.get(event.toolCallId)?.get(event);
}

export default function preCapture(pi: ExtensionAPI) {
  // Pi reuses the event across ordered handlers. Weak keys release even huge
  // payloads after dispatch and distinguish concurrent sessions reusing an ID.
  const calls = host[key] ??= new Map();
  pi.on("tool_result", (event) => {
    if (!event.toolCallId || !event.content.every(part => part.type === "text")) return;
    const text = event.content.map(part => part.text).join("");
    const rawBytes = Buffer.byteLength(text);
    if (rawBytes <= 4096) return;
    const bucket = calls.get(event.toolCallId) ?? new WeakMap<ToolResultEvent, Capture>();
    bucket.set(event, { text, rawBytes, single: event.content.length === 1 });
    calls.delete(event.toolCallId);
    calls.set(event.toolCallId, bucket);
    if (calls.size > 64) calls.delete(calls.keys().next().value!);
  });
}
