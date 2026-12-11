---
name: defensive-code-assessment
description: "Assess authorized source for concrete security control failures and recommend mitigations without exploit development or reproduction."
---

# Defensive Code Assessment

Read-only shipping source assessment—**zero** live probing, exploit/payload crafting, bypass recipes, lab reproduction, patches, remote posting, or public disclosure.

1. **Scope & sinks**: trace documented inputs across trust/privilege boundaries into SQL/shell/template/file/memory/redirect/crypto/SSRF/deserialization/TOCTOU/bounds sinks. Skip non-shipping mocks/examples, unchanged vendored trees, privileged-only DoS, and theoretical best-practice nits.
2. **Verify controls in code**: confirm reachability and whether authz/validation/escaping actually guards the sink (never trust symbol names/comments; drop adequately defended paths). Cite the unguarded operation without runnable attack inputs or bypass steps.
3. **Report**: one entry per root cause (highest-impact site + sibling sites): standard `vul_type` (or `Other` + reason), severity, `file:line`, broken control & impact, bounded snippet, and 1–3 defensive remediation sentences. Save private note `Vuln Report: <scope>` (or `Vuln Report: No findings` with inspected bounds), return 1–2 sentences to parent (or user if top-level), and stop.
