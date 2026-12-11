---
name: gui-e2e-verification
description: "Exercise an authorized desktop/UI artifact end to end or scaffold a repo-local user-flow verifier with identity, focus, IME, mutation readback, and surviving-evidence cleanup; stop after one host TCC denial."
---

# GUI E2E Verification

Verify only authorized target windows/flows—zero code patches, architecture, unrelated windows, or Git mutations. External-patch trust sequencing: [outsourced-patch-gate](../outsourced-patch-gate/SKILL.md).

1. **Identity preflight**: check `MANIFEST`/`SHA256SUMS`, `HEAD` SHA, build flavor, signing identity, and entitlements (empty restricted lookup != unsigned; use authoritative check or mark unknown).
2. **LCU boundary**: use only documented Local Computer Use (`mcp__cua_repl.js`; `js_reset` for session state only). Never substitute legacy `mcp__computer_use__*` (`bootstrapTimedOut`), `ws.desktop.*`, or shell CU wrappers. External visual bridge handoffs belong to [gemini-visual-launch](../gemini-visual-launch/SKILL.md).
3. **One-probe TCC stop**: on `errAEEventNotPermitted` or host privacy denial, **stop after probe 1**—zero retries, resets, or regrants. Mark host GUI **`unexercised`** (exit `0`, signing match, or VM asserts never prove host GUI ran); if required, call `ws.agent.reportBlocker` with `[HOST_CU_TCC_BLOCKED]`.
4. **Action & readback**: drive pointer/keyboard/focus/IME/scroll; verify per-document input source and continuous focus events (else unattributable); confirm every mutation via independent readback (not command success or input screenshot). Route non-GUI suites to [local-verification-run](../local-verification-run/SKILL.md).
5. **Repo-local `verify-<app>` contract** (when scaffolding/auditing a project verifier): zero `<PLACEHOLDER>` tokens; **(a) Launch & Isolate**—reach genuinely *usable* ready state from an empty data dir (migrations/seeds done, never a shallow port ping) and isolate or declare single-instance locks so live user profiles are never double-driven; **(b) Doctor**—read-only check of process, build identity, owned port, and auth; **(c) Drive & Feature Map**—drive real UI via stable ARIA/data-attribute/route handles (never `(x,y)` coordinates or test-only setters like `__TEST_SET_USER__`), keeping user-POV `Sub-features / How to get to it / Driving it / Gotchas` where missing seed state fails loud; **(d) Evidence**—capture action + end state + durable side effects, observing actual file/network/git touches of `--dry-run*` flags rather than trusting names; **(e) Teardown & Self-Proof**—kill **only** run-spawned PIDs/PGIDs (never `pkill` by process name), ensure **proof artifacts survive cleanup**, run one mapped journey E2E before delivery, and list stand-in env setup gaps (e.g., Docker vs macOS) as `unverified`.
6. **Return** (`<= 10` lines via parent): artifact identity, steps, observed oracles, unexercised flows, blockers.
