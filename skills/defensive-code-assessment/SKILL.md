---
name: defensive-code-assessment
description: "Assess authorized source for concrete security control failures and recommend mitigations without exploit development or reproduction."
---

# Defensive code assessment

Read authorized shipping source only. No live probing, exploit development, payloads, bypass instructions or vulnerability reproduction, even in a lab. Report to the responsible maintainer; no patch, remote posting or disclosure from this workflow alone.

1. Map stack, documented inputs, trust/privilege boundaries and sensitive operations. Prioritize missing authentication/authorization, validation/escaping and unsafe data handling. Check sinks (SQL/shell/templates/files/memory/redirects/crypto), path traversal, SSRF, deserialization, TOCTOU, integer bounds and allocation/lookup failures. Skip non-shipping mocks/examples, unchanged vendored code, privileged-only DoS and best-practice gaps without concrete risk.
2. Read actual source at each relevant control boundary. Establish reachability and whether validation, escaping or authorization protects the operation; don't infer from names/comments. Reject theoretical findings or paths stopped by an adequate defense. Keep findings source-grounded without compiling an attack recipe: cite the affected operation and missing/inadequate control, not a runnable input, operational sequence or how to bypass a partial defense. Mark uncertainty rather than inventing evidence.
3. One section per root cause; highest-impact affected site first, note related sites. Include specific standard `vul_type` (or Other + rationale), severity, verified `file:line`, affected protection and impact, bounded source evidence and 1–3 concrete remediation sentences. Recommend protective checks (e.g., parameterized queries) without writing exploit or fix code.
4. Save permitted private note `Vuln Report: <scope>` or `Vuln Report: No findings` with inspected areas/limits and why no item qualified. Delegated: report to parent in 1–2 sentences; top-level: summarize directly. No more tool actions after completion.
