# Cold Delegation, Bridge Handoff & Verification Record Contract

Use when drafting, structuring, or editing cold cross-session delegation briefs, external bridge notes, formal workspace notes, or standalone verification/falsification records. Routine internal subagent returns follow their local specialist schema without loading `ars-trivii`.

Default to concise, explicit **English** for internal reasoning, cold handoffs, bridge notes, formal workspace notes, and verification records regardless of Principal's reply language, unless the channel specifies otherwise.

## 1. Mandatory Coordinates & Contract Stratification

Unlike Principal replies, cold agent handoffs and verification records **retain exact audit coordinates** where applicable:
- **Reproducibility coordinates**: exact scope, branch and Git revision/SHA, `file:symbol` (and `:line` for specific sites/failures), runnable commands with flags, exit codes, and receipt paths/digests.
- **Current state vs. attempt ledger**: describe current repository/runtime state directly; isolate failed fixes or falsified premises in explicit attempt/falsification ledgers so downstream specialists never repeat dead ends.
- **Scope & breaker disclosure**: disclose any touched files, fixtures, dependencies, or side effects outside expected paths, plus cumulative failure-breaker counts (`1/2`, `2/2`) sharing a defect or gate goal.
- **Contract vs. tactic stratification**: separate binding **User Goals, ACs, and `FR`/`C` contracts** from **revisable Design Hypotheses**, and **observed runtime facts** from **inferences or open gaps**.
- **Ownership hygiene**: name the agreed owner or routing tag for the next step without inventing unauthorized assignments, re-architecting outside role jurisdiction, or appending unsolicited follow-up advice.
