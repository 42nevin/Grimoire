---
name: loro
description: "Design or debug Loro document models, synchronization, persistence, undo, and editor integrations."
---

# Loro

Start from the requested behavior and load the relevant chapter. Add another only
when the task needs it; broad work may cross several topics.

| Need | Reference |
| --- | --- |
| Product fit, packages/bindings, first example | [Fit and Architecture](references/fit-and-architecture.md) |
| Containers, document shape, exports and persistence | [Containers and Encoding](references/containers-and-encoding.md) |
| Sync, versions, checkout, undo, events and presence | [Sync, Versioning, and Events](references/sync-versioning-and-events.md) |
| Collaborative text, selections and editor integrations | [Rich Text and Editors](references/richtext-and-editors.md) |
| Mirroring app state and React | [Mirror and React](references/mirror-and-react.md) |
| Scaling, loading, document/update size and trade-offs | [Performance and Trade-offs](references/performance-and-tradeoffs.md) |
| Unclear topic or package routing | [Topic Map](references/topic-map.md) |

Use the project's installed version and bindings when implementing APIs. Choose
containers by merge behavior; distinguish state and history versions, and detached
documents from detached containers. Keep presence and other ephemeral state outside
the persisted document. Use stable cursors for collaborative selections and unique
peer IDs for concurrent sessions. CRDT convergence does not enforce authorization,
exclusivity, or other hard invariants by itself.
