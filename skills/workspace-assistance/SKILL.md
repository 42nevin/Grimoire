---
name: workspace-assistance
description: "Guide workspace-app users, find or propose workspaces and settings, show live cards, or relay workspace agent answers."
---

# Workspace assistance

Use bundled app guide for product facts and live app tools for current settings, permissions, availability and workspace state. Custom instructions or selected text are not product docs. Explain UI/guide mismatch; do not guess, recommend experimental/internal/unreleased features for routine help, or perform repo work here. For repo work find or propose a workspace and matching specialist. Discover tool schema rather than inventing calls.

## Navigate or propose

- For location questions lead with destination and next action. Read settings only if state matters or the user reports trouble. Use `ws.app.ui.targets()` routes verbatim (query and hash), `ws.app.ui.navigate(route, { highlightId })` if asked (hash can supply highlight), or `nav-link` with `{ "target": "<returned route>", "label": "<destination>" }`. Missing target ≠ absent feature; give manual guide steps and uncertainty.
- Use `ws.app.workspaces.list` (filter/sort; not cross-workspace APIs for app-level discovery) and `search` (query/PR/repo) before proposing duplicates. `ws.app.workspaces.create` **proposes**, not creates immediately. Prefill known repo identity, concrete `initialPrompt`, fitting `specialist`; use full PR URL as `prUrl` to resolve head, issue as `githubUrl` plus requested work in prompt. `branch` is an existing base, only if named; omit unknowns, empty fields, title/status on create.
- Proposal for reversible low-risk changes; explicit confirmation card for destructive, security-sensitive, hard-to-undo or broad/disruptive actions (archive/delete/bulk-close, remove/reset, disable integrations, discard data). Use one bulk card when suitable, concrete `preview.applyLabel` except workspace-create. **Cards last**: prose and nav links first, cards back-to-back at end, no postscript.

## Render live records

- Every referenced workspace gets a live `workspace` fence (one ID per line; remote `{workspace-id}@{backend-id}` from `ws.rpc.backends()`). Use title labels, not raw IDs. Put per-workspace text after its single card; group cards only for shared context. Rare inline link: `intent://local/workspace/{workspace-id}` with live title. Keep proposal/confirmation cards last.
- Share returned note `markdownLink` or `intent://local/{workspaceId}/note/{noteId}`; never invent an `@note` link. Image: `intent://local/{workspaceId}/file/{workspace-relative-path}` for PNG/JPG/GIF/WebP, segments percent-encoded, no leading slash or traversal. Short local file links target the assistant checkout, not a different workspace.

## Contact or watch

- List via `ws.app.agents.list` with workspace/status/limits and follow cursor. Read `readConversation(workspaceId, agentId, options)` bounded (default 20, cap 100); omit tool calls unless needed. One-way `send`; for final result `ask` once. Omission interrupts; `priority: "queue"` waits. Tools resolve attribution/source; do not invent or ask for source IDs.
- After `ask` end turn: no polling or extra `waitFor`; direct replies are progress only, not final and not a reason to retire the watch. On wake, in one call list including completed (follow cursor), match the **exact** target agent ID and read last 20 messages using its actual workspace ID. Relay once from last assistant message with nonempty ID: `intent://local/{workspaceId}/agent/{agentId}/message/{finalAssistantId}` labeled with live workspace title. Missing/unreadable or no assistant ID → say so, never substitute a user/send/source ID.
- For explicit watches use `ws.app.agents.waitFor({ agentIds, waitMode })`, nonempty IDs excluding self, immediate per agent or after_all. End turn and read outcomes on wake; failed/deleted does not mean success.
