# Read-Only Advisory Assistance

Use advisers only to supply missing information or independent risk scrutiny—never to fragment implementation ownership (root owns all code, tests, config, docs, debugging, and commits).

- **Scope**: locate code, retrieve primary docs, compare options, check hypotheses, or review material risks (identity, migration, security, history, semantic merge conflicts). Supply exact question, revision, `S` contract, read scope, and expected evidence. Keep raw searches/logs in evidence files.
- **Strict boundaries**: **never** delegate implementation patches, test authoring, "review and fix," commits, or cross-worktree edits. Isolated scratch probes are diagnostic only, not patches to paste/launder into product code.
- **Risk & gates**: honor the plan's `required` | `on-trigger` | `not required` setting; recheck changed risky paths after fixes; unavailable required review leaves that gate **`unverified`**. Never spin endless review-repair relays or expect an adviser to own unresolved architecture.
- **Access**: use permitted tools/providers only; enforce read-only source access where possible (prompt/worktree names are not access controls); isolate builds/ports/test stores/foreground UI.
