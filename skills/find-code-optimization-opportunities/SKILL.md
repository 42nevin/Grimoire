---
name: find-code-optimization-opportunities
description: "Find and prioritize evidence-backed improvements, vet performance measurements, and structure hillclimb validation plans when explicitly asked to audit a codebase or subsystem for optimization opportunities."
---

# Find Code Optimization Opportunities

**Strictly read-only**: `0` project edits or commits (disposable scratch probes only; never touch prod data). Audit the full requested scope/SHA (never narrow repo-wide asks to recent diffs); record SHA, dirty state, and limits.

## 1. Trace, Disprove & Rank by the 7-Step Mantra

1. **Intent vs reality**: separate required behavior, drift, and obsolete assumptions; trace cross-boundary flows (redundant serialization/work, over-invalidation, split ownership, unfinished migrations); check existing repo/dep facilities and version-matched upstream docs (`0` private code leaks).
2. **Disprove & order**: verify callers, crash/rollback guards, and `rg`-invisible codegen/registrations. Separate **bug fixes**, **product changes**, **structural simplification** (name exact eliminated sync/rule obligation—never `"maintainability"`), and **runtime optimization** ordered cheapest-first:
   **(1) don't do it** → **(2) don't do it again** (cache/reuse) → **(3) do it less** (batch/coalesce/bulk APIs) → **(4) do it later** → **(5) off-peak** → **(6) concurrently** (thread-compatible defaults, sharded locks, false-sharing isolation) → **(7) cheaper** (flat contiguous/open-addressed layouts, `u32` indices over `64b` pointers, compound-key flat maps, SBO/scratch `.clear()` reuse, `0/1`-item fast paths, and outlined `#[cold]` failure formatting; when profiles are flat, stack compound `1%–2%` cuts—see [references/data-layout-and-allocation-tactics.md](references/data-layout-and-allocation-tactics.md)).

## 2. Seven-Question Benchmark Audit & Hillclimb Contract

Never invent `%` from static complexity; vet every figure against **all 7 questions**:
1. **Limiter ("why not 2x?")**: bounding resource from an *untimed* profile/counter run (load generator unsaturated).
2. **Tuned parity**: prod release flags, batching/tx, pools, cache warmth, identical data/versions on all sides.
3. **Physical & Amdahl ceiling**: bytes/s vs disk/NIC, ops×cost vs cores, savings vs E2E share (`>` ceiling = cache/no-op/bug).
4. **Errors & validity**: `0` hidden errors/timeouts + verified outputs.
5. **Reproducibility**: `>= 5` interleaved runs (`A,B,A,B,...`, quiet host) reporting **median + range + runs + limiter** (inside spread = `no measurable difference`).
6. **E2E share**: pair microbenchmarks with user-path weight.
7. **Executed work**: timed region actually awaited/consumed real work (`0` DCE / lazy no-op).

Verdicts lead with `faster | slower | no measurable difference | inconclusive` (`inconclusive` if limiter unknown, untuned, or Q4/Q7 unchecked; 1-run ballparks still need Q4+Q7 + `1-run` tag and never pick winners).

**Propose (never run) the hillclimb contract** for an authorized implementer: target delta + iteration floor; frozen 1-command harness (sensitivity workloads, error + work counts, regression tests); **1 causal hypothesis/attempt** (keep only above-noise valid greens, else full revert); out-of-tree `decision.tsv` (`id, hypothesis, change, before, after, delta, tests, verdict, note`); fixed stop predicate.

## 3. Deliverable

Scope/SHA, limits, main recommendation, then ranked findings (`"no worthwhile change established"` valid; `0` style nits): `file:line/symbol & scenario` | `Evidence (7-Q verdict + median/range/runs/limiter vs source fact vs hypothesis)` | `Change (7-step rung & alternatives)` | `Safety/tradeoffs` | `Validation / hillclimb contract`, closing with **justified now**, **measure first**, **rejected temptations**, and **first concrete action**.
