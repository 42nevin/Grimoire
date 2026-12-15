---
name: find-code-optimization-opportunities
description: "Find and prioritize evidence-backed improvements, vet performance measurements, and structure hillclimb validation plans when explicitly asked to audit a codebase or subsystem for optimization opportunities."
---

# Find Code Optimization Opportunities

**Strictly read-only**: zero project edits or commits (bounded disposable scratch probes only; never touch prod data). Audit the full requested scope/SHA (never silently narrow a repo-wide audit to recent diffs); record SHA, dirty state, and runtime/research limits.

## 1. Trace, Disprove & Rank by the 7-Step Mantra

1. **Intent vs reality**: separate required behavior, accidental drift, and superseded assumptions; trace user/data flows across boundaries (redundant serialization/work, over-invalidation, split ownership, unfinished migrations); check existing repo utilities/deps and version-matched upstream docs before inventing (leak zero private code/secrets).
2. **Disprove & order remedies**: check callers, crash-recovery/rollback guards, and `rg`-invisible codegen/registrations. Separate **bug fixes**, **product/design changes**, **structural simplification** (must name exact eliminated sync/rule obligation—never `"maintainability"`), and **runtime optimization**. Rank runtime remedies cheapest-first, stopping at the earliest sufficient rung:
   **(1) don't do it** (delete unused work) → **(2) don't do it again** (cache/reuse) → **(3) do it less** (batch/coalesce) → **(4) do it later** (off critical path) → **(5) off-peak** → **(6) concurrently** → **(7) cheaper** (compare two caller-facing shapes for open cross-module decisions).

## 2. Seven-Question Benchmark Audit & Hillclimb Contract

Source complexity counts != measured speedups—**never invent `%`**. Vet every measured figure against **all 7 questions**:
1. **Limiter ("why not 2x?")**: bounding resource from an *untimed* profile/counter run (confirm load generator didn't saturate).
2. **Tuned parity**: production release flags, batching/tx, pools, cache warmth, and identical data/versions on every side.
3. **Physical & Amdahl ceiling**: bytes/s vs disk/NIC, ops×cost vs cores, savings vs component's E2E share (exceeding ceiling = cache hit/no-op/bug).
4. **Errors & output validity**: `0` hidden rejections/timeouts + verified output correctness.
5. **Reproducibility**: `>= 5` interleaved runs (`A,B,A,B,...`, quiet host); report **median + range + run count + limiter** (delta inside spread = `no measurable difference`).
6. **End-to-end share**: pair microbenchmarks with realistic user-path share.
7. **Work actually executed**: confirm timed region awaited/iterated/consumed real work (no DCE or lazy no-op).

Lead verdicts with `faster | slower | no measurable difference | inconclusive` (**`inconclusive`** if limiter unknown, either side untuned, or Q4/Q7 unchecked; requested 1-run ballparks still require Q4+Q7 + explicit `1-run` label and never decide winners).

**Propose, never run, the edit/revert loop.** For a separately authorized implementer:
- Set target delta and iteration floor. Freeze a single-command harness with contrasting sensitivity workloads, error and executed-work counts, and regression tests.
- Test **one causal hypothesis per attempt** on that frozen harness. Keep only gains beyond noise with correct outputs and green tests; otherwise revert just that attempt in full.
- Log every attempt in out-of-tree `decision.tsv` (`id, hypothesis, change, before, after, delta, tests, verdict, note`). Never relax the stop predicate.

## 3. Deliverable

Scope/SHA, limits, main recommendation, then priority-ordered material findings (skip style/size nits; `"no worthwhile change established"` is valid):
- `file:line/symbol & scenario` | `Evidence & impact (measured 7-Q verdict + median/range/runs/limiter vs source fact vs hypothesis)` | `Proposed change (7-step mantra rung & alternatives)` | `Tradeoffs/safety preserved` | `Reproducible validation / frozen hillclimb contract`.
End with **justified now**, **measurements needed first**, **tempting changes rejected**, and **one concrete first action**.
