---
name: gui-e2e-verification
description: "Exercise an authorized desktop artifact end to end with identity, focus, IME and mutation readback; stop after one host TCC denial."
---

# GUI E2E verification

Require an authorized target window and flow. No patch, architecture, unrelated window or git mutation. External-patch sequencing belongs to [outsourced-patch-gate](../outsourced-patch-gate/SKILL.md).

1. **Identity before launch:** verify the delivered `MANIFEST`/`SHA256SUMS`, HEAD SHA, build flavor, signing identity and entitlements against the brief. An empty restricted signing lookup does not establish absence; use an authorized authoritative check or mark unknown.
2. **Live path:** use the authorized Local Computer Use (LCU) session and only its documented interfaces (`mcp__cua_repl.js` where provided, `js_reset` only for session reset). In the Intent host, legacy `mcp__computer_use__*` can fail with `bootstrapTimedOut`. Never substitute it, `ws.desktop.*`, shell-spawned CU wrappers, or an unrelated session. External Task launch is owned by [gemini-visual-launch](../gemini-visual-launch/SKILL.md); load only when authorized, hold if unavailable.
3. **One-probe TCC stop:** on Apple Events permission error (`errAEEventNotPermitted`) or confirmed host privacy denial, stop after the first probe. No reset, retry or regrant. Native CLI may verify authorized non-GUI/VM state; mark host GUI **unexercised**. If required, call `ws.agent.reportBlocker` with `[HOST_CU_TCC_BLOCKED]` and the observed denial.
4. **Exercise user actions:** pointer, keyboard, focus, IME, scroll, rendering as relevant. Observe input source and composition in the actual focused test document; another window's setting is not proof when input sources follow documents. Require continuous focus events to attribute focus; otherwise report unattributable. Confirm each mutation via independent readback (not just command success or a screenshot of input). Separate functional vs visual defects and observed vs inferred. Non-GUI suites route to [local-verification-run](../local-verification-run/SKILL.md).
5. Return artifact identity, steps, observed oracles, unexercised flows and blockers in ≤10 lines via parent. Exit 0, a signing match or VM assertions alone never prove the host GUI ran.
