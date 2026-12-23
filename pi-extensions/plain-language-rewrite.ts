import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const HEADING = "## Plain language for the user";
const ENGLISH = "Use plain English for questions, blockers, updates, and handoffs";
const PLAIN_LANGUAGE = "Use plain language (in the user's configured language from AGENTS.md) " +
  "for questions, blockers, updates, and handoffs";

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
    if (rest && !/^\.(?:\s|$)/.test(rest)) continue;
    lines[paragraph] = PLAIN_LANGUAGE + rest;
    changed = true;
  }
  if (changed) return lines.join("");
}

export default function plainLanguageRewrite(pi: ExtensionAPI) {
  // Replacing the rendered prompt also rewrites project quotes and freezes
  // later extensions' sections. Retire on native language precedence.
  pi.on("before_agent_start", ({ systemPromptOptions: options }) => {
    if (!options || options.forceSystemPrompt !== undefined) return;
    for (const key of ["customPrompt", "appendSystemPrompt"] as const) {
      const text = options[key];
      if (text) options[key] = rewrite(text) ?? text;
    }
  });
}
