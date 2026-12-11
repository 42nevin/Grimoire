---
name: codebase-coherence-audit
description: "Audit accumulated inconsistencies, incomplete migrations, redundant mechanisms, workaround alibis, recurring agent mistake classes, and obsolete scaffolding after sustained incremental or agent-assisted development."
---

# Codebase Coherence Audit

Ask: **Under accepted present-day requirements, do all paths enforce compatible rules, and does every mechanism still earn its existence?**
**Strictly read-only**: zero source/config/dep/branch/data edits or commits (disposable scratch probes on safe fixtures only; zero unauthorized delegation). Record branch/SHA, dirty state, exclusions, and access limits; scan broadly before tracing top candidates (never restrict a repo-wide audit to recent diffs). Optional background: [references/methods.md](references/methods.md).

## 1. End-to-End Tracing & Six Failure Classes

Separate accepted requirements, experiments, in-flight transitions, and superseded assumptions (neither old docs nor current code/tests are auto-truth; flag product conflicts instead of inventing rulings; treat Git co-change as lead, never proof). Trace candidates across **`Contract -> owner -> producers/consumers -> lifecycle/recovery/concurrency variants -> retirement -> verification`**:

1. **Incomplete propagation**: new rule on path A, legacy meaning on path B—cite **both sides + connecting path** + sibling paths.
2. **Multiple authorities**: diverging duplicate rules/defaults/state (**DRY** = single authoritative knowledge, never consolidate genuinely distinct domain/platform/trust/snapshot rules just because text looks similar).
3. **Unfinished Parallel Change**: coexisting old/new writers/readers/flags lacking a live compat obligation or exit condition.
4. **Compensating patches, workaround alibis & suppressions**: downstream repairs bypassing owners, `IMPORTANT: do not remove / too risky` sermons, commented-out corpses, or bug/safety lint/type suppressions (`@ts-ignore`, `@ts-expect-error`, `eslint-disable`, `#[allow]` on correctness/safety rules).
5. **Orphaned scaffolding**: reachable yet purpose-expired config, fields, shims, or deps (`rg` `0` hits != dead—check `build.rs`/codegen, feature flags, registrations, external callers, persisted data).
6. **Verification & agent-guardrail drift**: stale tests/docs, or recurring contributor/agent mistakes (`>= 2` commits/reverts/reviews/violated `AGENTS.md` prose rules) left structurally unguarded.

## 2. Comment Keep-List, Lever & 5-Rung Mistake Encoding

- **5-exception comment keep-list**: retain comments only for (1) license headers, (2) live-verified external vendor/OS/protocol quirks we cannot reshape, (3) style/faulty-lint ignores (`prettier-ignore`), (4) public API doc contracts, (5) issue/RFC links for unencodable constraints. Never shorten a self-owned workaround alibi—reshape the guilty boundary and delete the alibi.
- **Smallest complete correction & lever**: require a concrete eliminated obligation (never `"cleaner"` or unmeasured speedups). Specify **(a)** authoritative contract/owner, **(b)** full surface (producers, consumers, schemas, tests, active docs, unverified edges), **(c)** transition & retirement condition (checking persisted/offline compat first; for multi-site sweeps beyond 1–2 edits, **build the lever**—verify 1 unit manually, then write an idempotent codemod/audit script), and **(d)** reproducible check + counterexample.
- **5-rung structural encoding (for `>= 2` recurring mistakes or violated prose rules)**: fix at the **highest viable rung** and state why skipped higher rungs failed: **(1) Architecture** (1 state owner, 1 canonical path, private internals, delete copyable legacy examples) → **(2) Static types** (illegal state unrepresentable) → **(3) Executable lint/CI gate** (error names **exact replacement file/type/fn**; ratchet legacy sites; line exceptions need reason + expiry + human sign-off) → **(4) Behavior-bound test** → **(5) Agent/doc prose** (irreducible judgment only). Require Rung 2–4 gates to **fail red on a real past mistake** in local+CI runs, and **retire duplicate prose** once mechanically enforced.

## 3. Deliverable

Open with scope/SHA, limits, conclusion, and coverage map. Group findings by root cause (skip style/size nits and speculative abstractions; keep bug fixes, behavior-preserving cleanup, and product decisions separate):
- **`[ID]` Title**: `Contract & file:symbol evidence (both sides / repeat count)` | `Consequence, confidence & counterevidence` | `Complete correction (owner, enforcement rung + skipped-rung rationale, codemod lever, retirements)` | `Validation (past-mistake red proof) & disposition (act now | verify first | seek product decision | retain intentionally)`.
Close with ordered correction sequence, rejected tempting changes, and **first concrete action**.
