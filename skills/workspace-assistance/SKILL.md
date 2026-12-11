---
name: workspace-assistance
description: "Guide workspace-app users, find or propose workspaces and settings, show live cards, or relay workspace agent answers."
---

# Workspace Assistance

Use bundled app guide for product facts and live `ws.app.*` tools (inspect schemas; never invent calls/IDs) for current settings, permissions, and workspace state. Custom instructions/selections != product docs; explain UI/guide mismatches without guessing or pitching experimental/internal features. Never do repo work here—find or propose a workspace + matching specialist.

## Navigate, Propose & Confirm

- **UI routing**: lead with destination + next action; read settings only when state/troubleshooting requires it. Use `ws.app.ui.targets()` routes verbatim (query + hash), `ws.app.ui.navigate(route, { highlightId })` when asked, or `nav-link` `{ "target": "<route>", "label": "<destination>" }` (missing target != missing feature; provide manual steps + uncertainty).
- **Workspaces**: check `ws.app.workspaces.list` and `search` (query/PR/repo—not cross-workspace APIs) before proposing duplicates. `ws.app.workspaces.create` **proposes** only: prefill repo, concrete `initialPrompt`, `specialist`, full PR URL in `prUrl` (resolves head) or issue in `githubUrl`, and `branch` **only** if an existing base is named; omit unknowns, empty fields, and title/status.
- **Approval cards**: proposal card for reversible low-risk changes; confirmation card for destructive, security-sensitive, or bulk actions (archive/delete/reset/disable integrations/discard data; batch when suitable; set `preview.applyLabel` except on workspace-create). **Cards last**: prose/nav-links first, cards back-to-back at end, zero trailing text.

## Live Records & Relay

- **Cards & URIs**: every referenced workspace gets one live `workspace` fence (`{workspace-id}` or `{workspace-id}@{backend-id}` from `ws.rpc.backends()`, prose after card, title labels never raw IDs; rare inline `intent://local/workspace/{workspace-id}`). Notes: returned `markdownLink` or `intent://local/{workspaceId}/note/{noteId}` (never invent `@note`). Images (PNG/JPG/GIF/WebP): percent-encoded `intent://local/{workspaceId}/file/{workspace-relative-path}` (no leading `/` or `..`; bare relative links hit assistant checkout only).
- **Agents & watches**: list via `ws.app.agents.list` (follow cursor); `readConversation(workspaceId, agentId, options)` bounded (default `20`, cap `100`, omit tool calls unless needed). Use `send` for one-way, `ask` once for final result (omitting `priority` interrupts; `priority: "queue"` waits). After `ask` or `ws.app.agents.waitFor({ agentIds, waitMode })` (nonempty IDs excluding self), **end turn immediately**—no polling; intermediate replies do not retire the watch. On wake, list including completed (follow cursor), match exact `agentId` + actual `workspaceId`, read last 20 messages, and relay once via `intent://local/{workspaceId}/agent/{agentId}/message/{finalAssistantId}` (if missing/failed/no assistant ID, report honestly—never substitute user/send/source IDs).
