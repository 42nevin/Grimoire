// Opt-in installation check. The offline sentinel suite controls hook order
// itself, so it cannot detect an installed shaper running before indexing.
import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [core, agent] = process.argv.slice(2);
assert.ok(core && agent, "Pass Pi's dist/core and the trusted Pi agent directory.");
const agentDir = resolve(agent);
const moduleAt = name => pathToFileURL(resolve(core, name)).href;
const settings = JSON.parse(readFileSync(join(agentDir, "settings.json"), "utf8"));
const cwd = process.cwd();
const root = mkdtempSync(join(tmpdir(), "pi-context-"));
try {
  // Resolve the real profile, but only execute the relevant handlers.
  for (const key of Object.keys(process.env)) if (key !== "PATH") delete process.env[key];
  Object.assign(process.env, { HOME: root, TMPDIR: root, PI_OFFLINE: "1" });
  const { DefaultPackageManager } = await import(moduleAt("package-manager.js"));
  const { SettingsManager } = await import(moduleAt("settings-manager.js"));
  const { loadExtensions } = await import(moduleAt("extensions/loader.js"));
  const { ExtensionRunner } = await import(moduleAt("extensions/runner.js"));
  process.chdir(root);
  const manager = new DefaultPackageManager({
    agentDir, cwd: root, settingsManager: SettingsManager.inMemory(settings),
  });
  const { extensions } = await manager.resolve(() => "skip");
  const names = new Map([
    ["extensions/puck-pre-capture.ts", "capture"],
    ["npm/node_modules/context-mode/pi/index.js", "index"],
    ["extensions/pm-no-file-guard.ts", "PM"],
    ["extensions/puck-context-shaper.ts", "shape"],
  ].map(([path, name]) => [join(agentDir, path), name]));
  const paths = extensions.filter(e => e.enabled && names.has(e.path)).map(e => e.path);
  const order = paths.map(path => names.get(path));
  console.log("Resolved:", order.join(" → "));
  assert.equal(new Set(paths).size, names.size, "expected all four installed handlers");
  const loaded = await loadExtensions(paths, root);
  assert.deepEqual(loaded.errors, []);
  const session = { getSessionId: () => "probe", getBranch: () => [] };
  const runner = new ExtensionRunner(loaded.extensions, loaded.runtime, root, session, {});
  runner.onError(error => loaded.errors.push(error));
  loaded.runtime.getSettings = () => settings;
  loaded.runtime.getActiveTools = () => ["workspace_api", "ctx_search", "ctx_resume"];
  runner.getModel = () => ({ provider: "magpie", id: "group/puck", api: "openai-completions" });
  await runner.emit({ type: "session_start", reason: "startup" });
  const start = await runner.emitBeforeAgentStart({
    messageType: "user", prompt: "<specialist_role>\n## Product Manager\n</specialist_role>",
  }, { cwd: root, sections: {}, tools: [] });
  const cue = start.systemPromptOptions.sections.context_mode;
  assert.ok(cue?.includes('scope:"session"') && !cue.includes("ctx_execute"), "expected the PM session cue");
  const raw = "indexed example\n".repeat(450);
  const message = { toolName: "workspace_api", toolCallId: "example", isError: false,
    content: [{ type: "text", text: raw }] };
  const patch = await runner.emitToolResult({ ...message, type: "tool_result", input: { code: "return ws.agent.list()" } });
  assert.ok(patch?.content[0].text === raw, "expected an indexed result restored inline");
  const [folded] = await runner.emitContext([{ role: "toolResult", ...message }, { role: "user", content: "next" }]);
  assert.match(folded.content[0].text, /Call ctx_search.*source:"s[0-9a-z]+"/);
  assert.deepEqual(loaded.errors, []);
  console.log("PASS: PM session cue, inline restore and next-wake recall pointer");
} finally {
  process.chdir(cwd);
  rmSync(root, { recursive: true, force: true });
}
