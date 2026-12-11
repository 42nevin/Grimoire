---
name: outsourced-patch-gate
description: "Quarantine third-party or external-agent patches until independent local build, test, and applicable GUI evidence exists before QA."
---

# Outsourced Patch Gate

External providers cannot self-certify patches (external receipts, pass claims, or screenshots != local proof; design notes without patches bypass this gate).

1. Pin exact local candidate `HEAD`/tree and target artifact with authorized scope. Zero local proof = zero QA.
2. Run independent build/test verification via [local-verification-run](../local-verification-run/SKILL.md) (sealing repo receipt where supported) **and**, if required flows touch UI, live verification on that artifact via [gui-e2e-verification](../gui-e2e-verification/SKILL.md). Static checks or blocked GUI runs satisfy neither.
3. Forward green SHA/tree-bound receipt + hashes (or exact `HEAD` + executed local build/test output) + local GUI evidence/limits to [qa-verification-protocol](../qa-verification-protocol/SKILL.md). Red, missing, or stale gates hold before QA; green local proof still requires wave release approval.
