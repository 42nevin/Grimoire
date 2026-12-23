---
name: codebase-coherence-audit
description: "Audit accumulated inconsistencies, incomplete migrations, redundant mechanisms, workaround alibis, recurring agent mistake classes, and obsolete scaffolding after sustained incremental or agent-assisted development."
---

# Codebase Coherence Audit

Ask: **Under accepted current requirements, do all paths enforce compatible rules, and does every mechanism still earn its existence?**
**Strictly read-only**: `0` source/config/dep/branch/data edits or commits (safe scratch fixture probes only; `0` unauthorized delegation). Record branch/SHA, dirty state, exclusions, and limits; scan repo-wide before tracing candidates (never narrow to recent diffs). Background: [references/methods.md](references/methods.md).

## 1. End-to-End Trace & Six Failure Classes

Separate accepted requirements, experiments, active migrations, and obsolete assumptions (flag product conflicts rather than ruling; Git co-change = lead, not proof). Trace **`Contract -> owner -> producers/consumers -> lifecycle/recovery/concurrency -> retirement -> verification`**:
1. **Incomplete propagation**: new rule on path A, legacy on path B—cite **both sides + connecting path** + siblings.
2. **Multiple authorities**: diverging duplicate rules/defaults/state (**DRY** = single authoritative knowledge; never merge distinct domain/platform/trust/snapshot rules just because syntax looks similar).
3. **Unfinished Parallel Change**: trace old reads as well as new writes. A supported import, offline client or backup still needs its reader even with no current legacy writes or test hits. **Retain** until support has ended or a compatible replacement is proved **and** all affected data and clients are accounted for. Name coverage gaps and propose a **disposable scratch** restore of a legacy fixture through the real consumer.
4. **Compensating patches**: downstream overrides bypassing owners, commented-out code, or bug-masking workarounds/suppressions.
5. **Orphaned scaffolding**: reachable purpose-expired config/fields/shims/deps (`rg` `0` hits != dead—check `build.rs`/codegen, features, registrations, external callers, persisted data).
6. **Guardrail drift**: stale tests/docs, or `>= 2` recurring contributor/agent mistakes or violated `AGENTS.md` rules left structurally unencoded.

## 2. Smallest Complete Correction & 5-Rung Encoding

- **Alibis & suppressions**: fix self-owned workarounds at root before removing comments; preserve valid ownership/order notes, licenses, external quirks, confirmed FP/style ignores, API contracts, RFC links, and single-diagnostic negative tests.
- **Complete surface**: name the obligation eliminated (not "cleaner" or unmeasured speed), owner, affected consumers, schemas, tests, docs, retirement rule and counterexample. Only when scattered sites warrant automation, propose an idempotent audit/codemod; pilot one site before running it.
- **Enforcing a correction (`>= 2` recurring mistakes / violated prose)**: encode at the **highest viable rung** and explain skipped higher rungs: **(1) Architecture** (1 owner, 1 path, private internals, delete bad copyable examples) → **(2) Static types** → **(3) Executable lint/CI gate** (names **exact replacement file/type/fn**; ratchet legacy; exceptions need reason + expiry + human sign-off) → **(4) Behavior test** → **(5) Prose** (judgment only). Rung 2–4 gates must **fail red on a real past mistake** in local+CI; **delete duplicate prose** once enforced.

## 3. Deliverable

For a finding, give scope/revision and limits, contract and both sites, impact, evidence (including contrary evidence), owner-level remedy, verification and **first move**. Distinguish a proposed check from an observed witness. No implementation checklist. Disposition: act now | verify first | seek product decision | retain intentionally.
For a full audit, add coverage, confidence, rejected temptations and correction order. Separate bugs from behavior-preserving cleanup and product rulings. No style nits.
