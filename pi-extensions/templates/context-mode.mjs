// Opt-in worktree settings diff (example):
// - "contextMode": { "excludeTools": ["read", "workspace_api", "write"] }
// + "contextMode": { "excludeTools": ["read", "write"] }
// From this directory, preview the new list without writing settings:
// node --input-type=module -e 'import { includeWorkspace } from "./context-mode.mjs";
//   import { readFileSync } from "node:fs";
//   console.log(includeWorkspace(JSON.parse(readFileSync(0, "utf8"))).contextMode?.excludeTools)' < settings.json
// In a local profile copy, remove only the matching entries.
// Keep capture → context-mode → shaper order.
// Restart and check ctx_search on a large receipt. Undo: discard the copy.
export function includeWorkspace(settings) {
  const mode = settings.contextMode;
  if (!mode?.excludeTools) return settings;
  const excludeTools = mode.excludeTools.filter(name => name !== "workspace_api");
  return { ...settings, contextMode: { ...mode, excludeTools } };
}
