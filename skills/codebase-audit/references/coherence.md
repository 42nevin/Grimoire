# Codebase Audit — Coherence Mode

Mode reference for `codebase-audit`. Core explicit-only, read-only (`0` edits/commits/delegation), full-scope `HEAD` SHA grounding, and mode-selection boundaries live in [../SKILL.md](../SKILL.md). Scan repo-wide before tracing candidates.

## 1. End-to-End Trace & Six Failure Classes

Separate accepted requirements, experiments, active migrations, and obsolete assumptions (flag product conflicts rather than ruling; Git co-change = lead, not proof). Trace **`Contract -> owner -> producers/consumers -> lifecycle/recovery/concurrency -> retirement -> verification`**:

1. **Incomplete propagation**: new rule on path A, legacy on path B—cite **both sides + connecting path** + siblings.
2. **Multiple authorities**: diverging duplicate rules/defaults/state (**DRY** = single authoritative knowledge; never merge distinct domain/platform/trust/snapshot rules just because syntax looks similar).
3. **Unfinished Parallel Change**: trace old reads as well as new writes. A supported import, offline client, or backup still needs its reader even with no current legacy writes or test hits. **Retain** until support has ended or a compatible replacement is proved **and** all affected data and clients are accounted for. Name coverage gaps and propose a **disposable scratch** restore of a legacy fixture through the real consumer.
4. **Compensating patches**: downstream overrides bypassing owners, commented-out code, or bug-masking workarounds/suppressions.
5. **Orphaned scaffolding**: reachable purpose-expired config/fields/shims/deps (`rg` `0` hits != dead—check `build.rs`/codegen, features, registrations, external callers, persisted data).
6. **Guardrail drift**: stale tests/docs, or `>= 2` recurring contributor/agent mistakes or violated `AGENTS.md` rules left structurally unencoded.

## 2. Smallest Complete Correction & 5-Rung Encoding

- **Alibis & suppressions**: fix self-owned workarounds at root before removing comments; preserve valid ownership/order notes, licenses, external quirks, confirmed FP/style ignores, API contracts, RFC links, and single-diagnostic negative tests.
- **Complete surface**: name the obligation eliminated (not "cleaner" or unmeasured speed), owner, affected consumers, schemas, tests, docs, retirement rule, and counterexample. Only when scattered sites warrant automation, propose (never execute during audit) an idempotent audit/codemod; pilot one manually checked site before any separately authorized sweep.
- **Enforcing a correction (`>= 2` recurring mistakes / violated prose)**: encode at the **highest viable rung** and explain skipped higher rungs:
  1. **Architecture** (1 owner, 1 path, private internals, delete bad copyable examples)
  2. **Static types** (make bad states unrepresentable)
  3. **Executable lint/CI gate** (names **exact replacement file/type/fn**; ratchet legacy; exceptions need reason + expiry + human sign-off)
  4. **Behavior test**
  5. **Prose** (judgment only)
  Rung 2–4 gates must **fail red on a real past mistake** in local+CI; **delete duplicate prose** once enforced.

## 3. Canonical Method References

- **Parnas** (*Information Hiding*): encapsulate volatile design decisions behind one owner boundary.
- **Hunt & Thomas** (*DRY*): single authoritative representation of domain knowledge—never merge coincidentally similar code with distinct lifecycles.
- **Sato / Fowler** (*Parallel Change*): `Expand -> Migrate -> Contract` (incomplete without contraction/retirement).
- **Fowler** (*Code Smells*): heuristic leads requiring disproof against platform/compat/safety obligations before action.
- **Tornhill** (*Logical Coupling*): Git co-change flags hidden cross-module dependencies as investigative leads, not proof of defect.

## 4. Coherence Deliverable

- **Per finding**: scope/revision and limits, contract and both sites, impact, evidence (including contrary evidence), owner-level remedy, verification, and **first move**. Distinguish a proposed check from an observed witness. No implementation checklist. Disposition: `act now | verify first | seek product decision | retain intentionally`.
- **Full audit**: add coverage, confidence, rejected temptations, and correction order. Separate bugs from behavior-preserving cleanup and product rulings.
