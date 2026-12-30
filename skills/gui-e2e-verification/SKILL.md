---
name: gui-e2e-verification
description: "Exercise an authorized desktop/UI artifact end to end or scaffold a repo-local user-flow verifier with identity, focus, IME, mutation readback, and surviving-evidence cleanup; stop after one host TCC denial."
---

# GUI E2E Verification

Verifier authoring and live exercise require separate authority (`desktop-operator` never edits code, architecture, or Git). External patches: [outsourced-patch-gate](../outsourced-patch-gate/SKILL.md). For dedicated campaigns apply [delivery-authority](../delivery-authority/SKILL.md) §1 at launch and teardown.

1. **Identity preflight**: verify `MANIFEST`/`SHA256SUMS`, `HEAD` SHA, build flavor, signing identity, and entitlements (restricted lookup != unsigned; check authoritatively or mark unknown).
2. **LCU boundary**: use documented Local Computer Use (`mcp__cua_repl.js`; `js_reset` for session state only)—never legacy `mcp__computer_use__*`, `ws.desktop.*`, or shell CU wrappers. External visual handoffs use [gemini-visual-launch](../gemini-visual-launch/SKILL.md).
3. **1-probe TCC stop**: on `errAEEventNotPermitted` or privacy denial, **stop on probe 1** (`0` retries/resets/regrants), mark host GUI **`unexercised`** (`exit 0`/signing/VM checks != host GUI proof), and call `ws.agent.reportBlocker` (`[HOST_CU_TCC_BLOCKED]`) if required.
4. **Action & readback**: verify per-document input source + continuous focus events, and confirm every mutation via independent readback. Compose [multi-surface-ui-verification](../multi-surface-ui-verification/SKILL.md) for semantic geometry, out-of-process native modals, TUI cell-buffer/legacy-first matrices, and split core/renderer protocols; route non-GUI suites to [local-verification-run](../local-verification-run/SKILL.md).
5. **Repo-local `verify-<app>` contract**: `0` `<PLACEHOLDER>` tokens; **(a) Launch & Isolate**—reach usable ready state from empty data dir (migrations/seeds complete, never shallow port ping; isolate single-instance locks); **(b) Doctor**—read-only process/build/port/auth check; **(c) Drive & Feature Map**—drive real UI via ARIA/data-attr/route handles (ban `(x,y)` coords or `__TEST_SET_*` hooks) with user-POV `Sub-features / How to get to it / Driving it / Gotchas` failing loud on missing seed state; **(d) Evidence**—record action + end state + durable side effects, observing real file/net/git touches of `--dry-run*`; **(e) Teardown & Self-Proof**—kill **only** owned PIDs/PGIDs (never `pkill` by name) so **proof artifacts survive**, run 1 mapped E2E journey before delivery, and mark stand-in env gaps `unverified`; **(f) Drift Maintenance**—on route/UI/CLI evolution, diff Feature Map vs live entrypoints, update stale handles on intentional UX changes without weakening oracles, keep failing rows on regressions, and re-prove red on a seeded break.
6. **Return** (`<= 10` lines via parent): artifact identity, steps, observed oracles, unexercised flows, blockers.
