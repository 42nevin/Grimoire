---
name: agent-eval-design
description: "Design, isolate, calibrate, harden agent evaluations, task suites, deterministic state verifiers, human-calibrated LLM rubric judges (coding, tool-use, UI, retrieval, knowledge-work benchmarks)."
---

# Agent Eval Design

A pass must demonstrate the target capability; distinguish genuine failures from ambiguous instructions, verifier errors and measurement noise.

Companions: `verification-craft` (`verification-craft/references/harness.md` M1–M6 deterministic runner/cache hygiene; `verification-craft/references/unit.md` unit assertions), `find-code-optimization-opportunities` (benchmark ceilings & trials). Task layout and worked scoring examples: [references/containerized-task-and-judge-contracts.md](references/containerized-task-and-judge-contracts.md).

## 1. Decision Scope, `(Model, Harness)` Coupling & Real-Data Sourcing

- **Match target band & metric to the decision**:
  - **Capability benchmark**: target `~30–70%` pass rate so improvements have headroom without floor noise.
  - **Regression guard**: target `~100%` pass rate on solved behaviors.
  - **Reliability**: report **`pass@k`** ($\ge 1$ of $k$ trials pass) for human-reviewed workflows, and **`pass^k`** (all $k$ trials pass) for unattended production pipelines (`0.7^5 ≈ 17%` only for independent trials with the same 70% pass probability; otherwise measure all-pass groups directly).
- **Measure the `(model, agent harness, provider pin)` tuple**: changing the agent CLI, tool gateway (native CLI vs. neutral minimal harness vs. MCP server vs. domain SDK vs. deterministic simulated user), or inference provider quantization can change scores independently of model capability. Keep harness flags identical across compared models and pin model IDs, inference providers, and container image `@sha256` digests.
- **Seed from real failures & point-in-time cuts**:
  - **Production traces**: manually open-code `>= 30` traces before guessing causes; log the **first upstream wrong step** (`last_ok_state -> first_fail_state` transition matrix) and fix plain product/tool bugs directly instead of wrapping them in an eval.
  - **Git incidents & temporal-cut domain records**: export the pre-fix tree without Git metadata and check the exported inputs for sensitive files or later answers; `git fsck` checks integrity, not redaction. For document/knowledge tasks, seed from real case chronologies redacted offline across bodies, filenames, and metadata (preserving dates/amounts/jurisdictions), cut at a fixed timestamp (pre-cut inputs in workspace, golden deliverable withheld in reference solution, post-cut files excluded). When synthetic tuples are unavoidable, generate structured ground-truth IDs/amounts in seeded host code first and pass only allowed fact IDs—never answers or rubrics—to prose renderers.

## 2. Five-Part Isolation, Clean-Copy Grading & Outage Separation

Align all five components ([task contract](references/containerized-task-and-judge-contracts.md#1-containerized-task-directory-contract)): **(1) `instruction.md`** (outcomes, limits, and output contract without dictating methods or leaking hidden criteria), **(2) `environment/`**, **(3) agent interface**, **(4) `tests/` verifier**, and **(5) `solution/` reference oracle**.

- **Isolate by default**: run the solver as non-root (`agent`) with **`no-network`** (or narrow endpoint `allowlist` / date-pinned search proxy rather than drifting live websites) and run the verifier in a **separate container/process** after flushing DB WALs and service buffers. Wipe stale reward/grade files before grading; run backing mock APIs/MCP stores in a separate service container (or `root`-owned `0700` directory) so the solver cannot edit service state directly.
- **Defend against untrusted solver code & repo hooks**:
  - Copy only allowlisted regular files onto a clean `/tests/start` snapshot without `.git`; reject symlinks along every artifact path.
  - Execute submitted code **out-of-process** as unprivileged `nobody` in its own session/process group with a hard timeout, comparing serialized non-error outputs in the verifier—**never `import` solver code into the verifier process** and **never run `git` on a solver-writable repository** (`core.fsmonitor` / `--skip-worktree` execution and diff hiding). Exclude `/tmp` or untracked scratch tests from edit-scope penalties so agents are not punished for testing their work.
- **Grade persisted final state & collateral scope**: recompute outcomes from raw files, read-only DB connections (`?mode=ro`), or service ledgers—never agent self-claims. Diff untouched records against starting snapshots so solvers cannot pass via collateral deletions. Bind parsed values to their field/unit labels (**ban bare substring checks**, which pass `"not 42"` and `"41, 42, 43"`).
- **Separate validity from score**: solver crashes, timeouts, missing or oversized submissions and failed required checks score `0.0`. For binary tasks log the fraction passed as `partial_score`; for graded work, a failed dealbreaker sets the reward to zero, otherwise use the weighted fraction passed. For valid optimizations, report `1 - cost/baseline` or `1 - 1/speedup` on deterministic counters, not wall time. Preserve negative regressions and report validity separately.
- **Unscored errors**: judge timeout, refusal, `unknown`, malformed output or service outage → exit non-zero **without writing a reward**; retry grading, not the solver.

## 3. Bidirectional Verification, Trace Calibration & Realistic Hardening

- **Prove verifiers in both directions**: require the `oracle` and at least one distinct valid alternative to pass the binary correctness gate (`1.0`); check graded scores against their own expected values. Confirm `nop` (untouched starter state), empty/non-UTF-8 outputs, plausible near misses, right-answer-with-collateral-damage, zero-context `instruction.md`-only runs (prompt-leak probe), and cheap shortcuts score `0.0` deterministically without crashing the verifier. Scan built solver images to confirm zero answer keys, rubrics, or reference patches leaked outside verifier-only paths.
- **Calibrate by mining traces; freeze before measuring**:
  - Run one cheap model for plumbing checks, then `2–3` distinct model families while **holding out** at least one target model.
  - Read **shortest/fastest passing traces first** to catch shortcuts or state leaks; read **failing traces at the first upstream wrong step** and use offline artifact regrading to separate real capability misses from unstated prompt rules / valid second readings, UI-label mismatches, or unflushed WAL state.
  - **Never report tuning runs as benchmark scores**: freeze task files and container digests, run fresh multi-trial evaluations keeping the first `N` clean runs in start order, exclude verified provider rate-limits/sandbox OOMs while keeping solver timeouts/context-overflows/refusals in the denominator, and report tokens, wall duration, early stops and false-success claims beside pass rates. Separate blind model solves from human expert baselines.
- **Harden realistically**: once target models pass validly, keep the task as a regression check and harden a **copy** via closer decoys paired with ruling-out evidence, newer superseding documents, earlier temporal cuts, reticent simulated-user constraints, or tighter deterministic instruction/row budgets—never `10x` file bloat, trick phrasing, or hiding upfront practitioner specs.

## 4. Model-Based Rubric Judges & `(TPR, TNR)` Calibration

- **Code first, isolated binary judges last**: grade counts, schemas, IDs, and tool/DB state in deterministic code; use pinned `temperature=0` LLM judges only for narrow semantic requirements (rejecting generic `ROUGE`/`BERTScore`/"coherence"). Issue **one binary call per criterion** (JSON `critique` before `verdict` (`pass` / `fail`; `unknown` is unscored), strict submission character cap, explicit untrusted-data framing) over the minimal required source slice, and always include a source-first **faithfulness (no-contradiction)** check.
- **Cross-family rubric mining (golden hidden)**: to avoid rewarding a model for meeting its own criteria, run `>= 2` distinct families blind on subjective tasks and have a **different-family critic** extract evidence-cited binary criteria (`dealbreaker | standard`) from consequential errors **without seeing `solution/`**, ensuring rubrics credit any defensible approach rather than one phrasing. Keep full-trajectory shortcut auditing separate from deliverable rubric calls.
- **Human calibration**: mark uncalibrated results `PROVISIONAL`. For decision-grade results, start with 100–200 human labels per failure mode. Reserve 10–20% for prompt anchors; split the rest equally between tuning and single-use test. Target 30–50 test examples **per class**; verify actual counts and collect more before testing if either class has fewer than 30. Report the pinned judge, provider, test TPR (judge passes among human passes) and TNR (judge fails among human fails) separately.
- **Prevalence**: only when `TPR + TNR > 1`, compute `raw = (p_obs + TNR - 1) / (TPR + TNR - 1)`. Report prevalence clipped to [0, 1]; flag out-of-range raw values and recheck calibration rather than treating the boundary as certain.
