---
name: codebase-audit
description: "Read-only repository audits for coherence drift (inconsistencies, unfinished migrations, recurring mistakes, orphaned scaffolding) or benchmark/performance vetting and hillclimb planning. Explicit invocation only."
---

# Codebase Audit

**Explicit invocation only**: abstain on routine edits, cleanups, or unrequested perf asks; never auto-load.
**Strictly read-only**: `0` repo/config/dep/branch/data edits or commits, `0` unauthorized delegation, `0` hillclimb/bench runs (scratch fixture probes only; never touch prod data).
**Full scope & SHA grounding**: audit full requested scope (never narrow repo-wide asks to recent diffs); record branch/`HEAD` SHA, dirty state, exclusions, and limits; separate witness vs. proposed check vs. hypothesis.

## Mode Routing

Load **only** the requested mode reference; load **both** strictly on explicit dual-mode requests (keep findings separated; proposed codemods/hillclimbs never authorize edits or runs):

| Mode | Reference & Core Rule |
|---|---|
| Coherence | [references/coherence.md](references/coherence.md) — *Under accepted current requirements, do all paths enforce compatible rules, and does every mechanism still earn existence?* 6 drift classes, 5-rung ladder, alibi/suppression keep-list. |
| Performance | [references/performance.md](references/performance.md) — Measured hot paths only, 7-step mantra, 7-Q benchmark audit (never invent `%`; `"no worthwhile change established"` valid), **propose (never run)** hillclimb contract. |

## Boundaries & Hillclimb Ledger Check

- `0` style nits; split bugs, product decisions (flag, never rule), cleanup, and optimization. Do not absorb security (`defensive-code-assessment`), OSS research (`evaluate-open-source`), or doc ablation (`maintain-docs`).
- **Hillclimb ledger**: check out-of-tree `decision.tsv` via `python3 skills/codebase-audit/scripts/validate_hillclimb_ledger.py <decision.tsv>` ([scripts/validate_hillclimb_ledger.py](scripts/validate_hillclimb_ledger.py); exit `0` pass, `1` fail, `2` malformed/missing; `0` hooks, never runs benchmarks). Missing `python3`/ledger -> report unvalidated, **never claim `keep`**.
