import type { AssistantMessage, AssistantMessageEvent } from "@earendil-works/pi-ai";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const INSTRUCTIONS = [
  "Display text only (including backticks, code and Markdown links): to prevent URL corruption,",
  "write ⟦dot⟧ for each dot in filenames, paths and dotted identifiers (README⟦dot⟧md, object⟦dot⟧is).",
  "Replace the intent:// prefix with ⟦intent⟧ as in [Spec](⟦intent⟧local/note/spec).",
  "The client restores these markers. Never encode tool calls, tool arguments or web URLs.",
].join(" ");

const searches = ["](https://www.google.com/search?q=", "](https://google.com/search?q="];
const markers = ["⟦dot⟧", "⟦intent⟧"];
const maxLink = 2048;

function restoreMarkers(text: string): string {
  return text.replaceAll("⟦dot⟧", ".").replaceAll("⟦intent⟧", "intent://");
}

// Only restore a single, complete local Intent destination. Do not turn a
// search containing arbitrary text, extra parameters or markup into a link.
function destination(query: string): string | undefined {
  try {
    // The web route can percent-encode both markers inside its search URL.
    const uri = restoreMarkers(query.startsWith("intent://") ? query : decodeURIComponent(query));
    if (/^intent:\/\/local\/[\w./%~-]+$/.test(uri)) return uri;
  } catch { /* malformed percent encoding: preserve the search verbatim */ }
}

function decode(text: string): string {
  return restoreMarkers(text.replace(/\]\(https:\/\/(?:www\.)?google\.com\/search\?q=([^()\s&]+)\)/g,
    (match, query: string) => {
      const uri = query.length <= maxLink && destination(query);
      return uri ? `](${uri})` : match;
    }));
}

// A marker or redirect can span any number of SSE chunks. Hold only a
// possible incomplete suffix; unrelated text must stream immediately.
function pendingStart(text: string): number {
  // A search query can itself contain an unescaped marker.
  const link = text.lastIndexOf("]");
  if (link >= 0) {
    const tail = text.slice(link);
    for (const prefix of searches) {
      if (prefix.startsWith(tail)) return link;
      if (!tail.startsWith(prefix)) continue;
      const query = tail.slice(prefix.length);
      if (query.length <= maxLink && !/[()\s&]/.test(query)) return link;
    }
  }
  const start = text.lastIndexOf("⟦");
  if (start >= 0) {
    const tail = text.slice(start);
    if (markers.some(p => p.startsWith(tail) && p !== tail)) return start;
  }
  return text.length;
}

function restored(message: AssistantMessage): AssistantMessage {
  return { ...message, content: message.content.map(part =>
    part.type === "text" ? { ...part, text: decode(part.text) } : part) };
}

// Pi reuses mutable partials, sometimes already containing later chunks.
// Project only the text delivered so far, without altering provider objects.
export async function* restoreStream(source: AsyncIterable<AssistantMessageEvent>): AsyncGenerator<AssistantMessageEvent> {
  const visible: string[] = [];
  const pending: string[] = [];
  for await (const event of source) {
    if (event.type === "done") { yield { ...event, message: restored(event.message) }; continue; }
    if (event.type === "error") { yield { ...event, error: restored(event.error) }; continue; }
    const partial = () => ({ ...event.partial, content: event.partial.content.map((part, i) =>
      part.type === "text" ? { ...part, text: visible[i] ?? "" } : part) });
    if (event.type === "text_delta") {
      const i = event.contentIndex;
      const text = (pending[i] ?? "") + event.delta;
      const split = pendingStart(text);
      pending[i] = text.slice(split);
      const delta = decode(text.slice(0, split));
      if (!delta) continue;
      visible[i] = (visible[i] ?? "") + delta;
      yield { ...event, delta, partial: partial() };
    } else if (event.type === "text_end") {
      const i = event.contentIndex;
      visible[i] = decode(event.content);
      if (pending[i]) yield { type: "text_delta", contentIndex: i, delta: decode(pending[i]), partial: partial() };
      yield { ...event, content: visible[i], partial: partial() };
    } else yield { ...event, partial: partial() };
  }
}

// Retire when the web route preserves filenames and Intent URIs verbatim.
// Pi's provider_stream_event is read-only. Decorate the existing transport
// instead; preserve its auth, request hooks, cancellation and tool handling.
const target = (id: string) =>
  /^(?:magpie\/)?(?:group\/(?:puck|gwion|gemini-4-(?:carbon|neon))$|gemini-web\/)/.test(id);
export default function geminiUrlPreserve(pi: ExtensionAPI) {
  pi.on("before_agent_start", async (_, ctx) => {
    const { model, modelRegistry } = ctx;
    if (model?.provider !== "magpie" || model.api !== "openai-completions" || !target(model.id)) return;
    if (modelRegistry.getRegisteredProviderIds().includes("magpie")) return;
    const base = modelRegistry.getProvider("magpie");
    if (!base) return;
    const { lazyStream } = await import("@earendil-works/pi-ai");
    pi.registerProvider("magpie", {
      api: model.api,
      streamSimple(current, context, options) {
        const [head, ...rest] = context.messages;
        if (!target(current.id) || head?.role !== "system") return base.streamSimple(current, context, options);
        const sections = { ...head.sections, gemini_url_preserve: INSTRUCTIONS };
        const request = { ...context, messages: [{ ...head, sections }, ...rest] };
        const stream = base.streamSimple(current, request, options);
        return lazyStream(current, async () => restoreStream(stream), undefined, options?.signal);
      },
    });
  });
}
