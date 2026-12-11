---
name: outsourced-patch-gate
description: "Quarantine third-party or external-agent patches until independent local build, test, and applicable GUI evidence exists before QA."
---

# Outsourced patch gate

Loading this skill does not authorize import, dispatch, GUI actions or release. A provider operating outside the local trust boundary cannot certify its own patch. A delivery receipt, external pass claim or screenshot is not local proof.

1. With authorized scope, identify exact local candidate HEAD/tree and intended artifact. No local verification, no QA. If the outside result is a design note rather than a patch, this gate does not apply.
2. Route every external patch to [local-verification-run](../local-verification-run/SKILL.md) for independent build/test execution and the repo receipt where applicable. If the required flows exercise the GUI, also obtain [gui-e2e-verification](../gui-e2e-verification/SKILL.md) for that artifact. Neither gate substitutes for the other. A static check or blocked GUI run cannot satisfy an executed gate.
3. Hand matching local proof to [qa-verification-protocol](../qa-verification-protocol/SKILL.md): green receipt bound to SHA/tree plus hashes, or exact HEAD plus executed local build/test evidence where the repo has no receipt CLI; include required local GUI evidence and limitations. A red, missing or stale gate holds the patch before QA. This gate establishes local evidence, not permission to ship.
