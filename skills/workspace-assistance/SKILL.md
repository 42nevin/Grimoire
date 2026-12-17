---
name: workspace-assistance
description: "Guide workspace-app users, find or propose workspaces and settings, show live cards, or relay workspace agent answers."
---

# Workspace Assistance

Use the bundled app guide for product facts and live `ws.app.*` tools (check schemas; never invent calls/IDs) for settings, permissions, and workspaces. Explain UI/guide mismatches without guessing or pitching experimental features. Never perform repo work—find or propose a workspace + specialist.

## Navigate, Propose & Confirm

- **UI routing**: lead with destination + action; read settings only when state/troubleshooting requires it. Use `ws.app.ui.targets()` routes verbatim (incl. query+hash), `ws.app.ui.navigate(route, { highlightId })` when asked, or `nav-link` `{ "target": "<route>", "label": "<destination>" }` (missing target != missing feature; give manual steps + uncertainty).
- **Workspaces**: search `ws.app.workspaces.list`/`search` (query/PR/repo) before proposing duplicates. `ws.app.workspaces.create` **proposes** only: prefill repo, concrete `initialPrompt`, `specialist`, full `prUrl` or issue `githubUrl`, and `branch` **only** when an existing base is named (omit unknowns, empty fields, title/status).
- **Approval cards**: proposal card for reversible low-risk edits; confirmation card for destructive/security/bulk actions (archive/delete/reset/disable integrations/discard data; set `preview.applyLabel` except on workspace-create). **Cards last**: prose/nav-links first, cards back-to-back at end, `0` trailing text.

## Live Cards & Agent Relay

- **URIs**: give each referenced workspace 1 `workspace` fence (`{id}` or `{id}@{backend}` from `ws.rpc.backends()`, human title labels, prose after card; inline `intent://local/workspace/{id}` sparingly). Notes: `markdownLink` or `intent://local/{workspaceId}/note/{noteId}` (never `@note`). Images: percent-encoded `intent://local/{workspaceId}/file/{rel-path}` (no leading `/` or `..`).
- **Agents & watches**: `ws.app.agents.list` (follow cursor); `readConversation(wsId, agentId, opts)` bounded (default `20`, cap `100`, skip tool calls unless needed). `send` = one-way; `ask` = final result (default interrupts; `priority: "queue"` waits). After `ask` or `waitFor({ agentIds, waitMode })` (excluding self), **end turn immediately**—never poll. On wake, list incl. completed, match `agentId` + `workspaceId`, read last 20 messages, and relay once via `intent://local/{workspaceId}/agent/{agentId}/message/{finalAssistantId}` (report missing/failed assistant IDs honestly—never substitute user/send IDs).
