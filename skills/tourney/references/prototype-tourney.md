# Prototype Tourney Reference

Companion to [tourney](../SKILL.md) for **Prototype Tourney** runs where executable scratch prototypes test contested runtime physics, memory, concurrency, or storage invariants.

## 1. Phase 0 Domain Completeness Checklist (Freeze Before Round 1a)

Complete all 6 items in `00–0N` and `DECISIONS.md` before sealing Round 1a to prevent multi-wave pre-reveal hardening:

1. **Irreducible Semantic Fidelity**: freeze the full target data/domain model—ban toy scalar stand-ins that alter algorithmic or memory structure.
2. **Constitutional Boundaries**: state explicit admission tests for contested constraints (e.g., derived-state/cachelessness criteria, durability barriers, fault-detection model, allowed/forbidden dependency policies).
3. **Full Workload & Scale Envelope**: freeze cold-open, early/steady/peak scale, worst-case stress (undo/conflict/branching/fragmentation), reclamation/GC, and clean-close arms.
4. **Four-Way Comparator Boundary**: separate (i) mandatory observable guarantees, (ii) quantitative acceptance budgets/clocks, (iii) replaceable incumbent mechanisms (equivalent replacement != weaker semantics), and (iv) proposed guarantee changes admissible only with explicit Tier-2 disclosure + independent semantic oracle.
5. **Frozen Prototype Contract & Telemetry Schema**: pin exact CLI (`verify` + `bench`), versioned JSON schema (`schema_version`), raw uncompacted per-sample paired arrays (`sub_stages`, `total`, resource counters like `ru_maxrss`), lockfile/toolchain parity, negative controls, and forbidden shortcuts.
6. **Hard Disqualifiers & Stop Ceilings**: pre-declare Principal-approved ceilings (`max_bench_waves`, `max_wall_hours`, `max_external_sends`), pre-bench vetoes, and five-state scoring (`PASS (Evidenced) | CONDITIONAL | UNTESTED | MISSING | FAIL`).

## 2. Hard Stop Rules & Immutable Neutral Addenda

- **Neutral Addenda Only**: if an omission surfaces mid-Tourney, never patch an individual seat prompt informally. Publish a numbered, immutable, seat-neutral Common Addendum and versioned Prototype Contract delivered identically to every seat in fresh sessions.
- **Stop Ceilings (crossing any ceiling halts for Principal Tier-2 ruling)**:
  - **Pre-reveal constitutional/contract resets**: `<= 1` (including at most 1 Nested Constitutional Debate); a 2nd major schema reset requires Principal stop-or-relaunch ruling.
  - **Pre-reveal grounding loop** (optional; Principal chooses `none` vs. `1-pass` in Proposal): `<= 1` cycle (`R1a → isolated proto + 3-party bench → own private results only → 1 blind self-revision R1b → same-implementor re-test`), hard-frozen before Round 2.
  - **Pre-bench static QA Delta-Lock**: `<= 3` recheck passes per prototype wave (2nd failed fix of the same defect routes to `sherlock` per `delivery-authority` 2-attempt breaker; unresolved after 3 passes → mark prototype `FAILED-TO-QUALIFY`).
  - **Round 3 rebuttal/revision**: default `0`; max `1` on explicit Principal waiver.
  - **Confirmation Spike (`T2-SPIKE`)**: Pass 1 + max `1` Principal-authorized bounded optimization Pass 2 (written to a separate output directory leaving Pass 1 immutable).

## 3. Mandatory 3-Party Execution Separation

Enforce across every official Prototype Tourney benchmark wave and `T2-SPIKE` (ordinary `sherlock` root-cause/Design-Only micro-spikes remain exempt):

1. **Implementor (`implementor`, or `sherlock` for spike prototypes)**:
   - Writes strictly inside its assigned isolated scratch prototype directory (blind to peer seats; zero production repo edits).
   - Pins byte-identical dependency lockfile & release/offline build flags across seats.
   - Runs unit tests + at most **one** temporary `verify` smoke (deleted afterward); **strictly forbidden to run official `bench`**.
   - Reuses the same per-seat `implementor` across `R1a → R1b` only within that seat's own blind boundary.
2. **Independent Static QA Reviewer (`qa-reviewer`, Pre-Bench Static Mode)**:
   - Read-only Rung-3 static inspection of prototype source, implementation notes, lockfile parity, binary SHA-256, clocks, schemas, and probes **before** `test-runner` executes (zero builds/reruns; do not require `bench.json` yet).
   - **Sealed-Spec Fidelity**: flag contract, oracle, lockfile, clock, or shortcut violations as 🔴, while **explicitly preserving the candidate's own sealed-spec design flaws** (never stealth-patch a candidate's architecture).
   - Loops on the **same persistent QA thread under Delta-Lock** (prior reds + fix blast radius only) until **`QA-GREEN (0 BLOCKERS)`**.
3. **Neutral Serial Test Runner (`test-runner`)**:
   - Fail-closed pre-run SHA-256 verification: release binary, dependency lockfile parity, frozen contract, `QA-GREEN` receipt, prior-artifact digests, and clean production `git status`.
   - Executes `verify` + `bench` in **one strictly serial, unretried window** (`0` rebuilds, `0` source edits) from a fresh empty `$TMPDIR` cwd into a fresh empty output dir, under `headless-run` with `HEADLESS_IDLE_TIMEOUT > per_cmd_timeout`.
   - **Self-executing audit binding**: `run-serial.sh` itself invokes the archived `audit.py` (teeing to `audit-report.txt`) and hashes `run-serial.sh`, raw reports, `audit.py`, and `audit-report.txt` together into `artifact-sha256.txt`, then verifies post-run binary & prior-artifact immutability.
   - Preserves and discloses any aborted harness attempt logs verbatim in `SERIAL-RUN-RECEIPT.md`.

## 4. Sherlock De-Seating, Telemetry Conservation & `T2-SPIKE`

- **Sherlock Ground-Truth Spikes**: any mid-Tourney `sherlock` probe must have its findings **de-seated** into a neutral Common Addendum before sharing with candidates; spike code is never merged.
- **Raw Uncompacted Paired Telemetry** (aligned with [verification-harness-design](../../verification-harness-design/SKILL.md) M5): persist raw uncompacted per-sample arrays (`sub_stages`, `total`, resource counters, original index); verify `sum(sub_stages) == total` and exact rank (`p95 == sorted[rank]`) via `python3 tools/tourney_verify.py check-paired`. Never subtract marginal quantiles (`T_p95 - q_p95`) and never filter host-jitter outliers—explain spikes via paired sub-stage attribution.
- **Disposable Pre-Spec Confirmation Spike (`T2-SPIKE`)** (Trigger B, Principal-approved before permanent Tier-2 rulings):
  1. **Pre-Bench Hard Veto**: prove tight memory/capacity invariants with negative boundary controls *before* spending a timing window.
  2. **Matched Diagnostic Twin**: when validating a fast-path or verification shortcut, execute alternating `Primary / Twin` pairs on identical stored images differing only in that mechanism to prove both real speedup and `0` missed faults.
  3. **Fail-Closed Contract Falsification**: if implementation proves a frozen workload/schedule is mathematically unexecutable, halt via `requestDiscussion` (never silently clamp); Marshal issues a hash-recorded surgical Amendment keeping the original broken schedule as a negative-control test.
  4. **Single Bounded Pass 2**: if Pass 1 clears correctness/integrity gates and isolates one bounded optimization gap, Principal may authorize at most one Pass 2 in a separate output dir preserving Pass 1 intact.

## 5. Minimal Portable `run-serial.sh` Skeleton

```sh
#!/usr/bin/env bash
set -euo pipefail
# Verify clean prod repo + expected SHA-256 of binary, lockfile parity, contract, QA-GREEN receipt, and prior artifacts.
# Require empty "$RESULTS_DIR"; run from fresh "$TMPDIR" cwd under HEADLESS_IDLE_TIMEOUT > PER_CMD_TIMEOUT.
"$BIN" verify --out "$RESULTS_DIR/verify.json" > "$RESULTS_DIR/verify.log" 2>&1
"$BIN" bench  --out "$RESULTS_DIR/bench.json"  > "$RESULTS_DIR/bench.log"  2>&1
python3 "$RESULTS_DIR/audit.py" "$RESULTS_DIR/verify.json" "$RESULTS_DIR/bench.json" | tee "$RESULTS_DIR/audit-report.txt"
(cd "$RESULTS_DIR" && shasum -a 256 run-serial.sh verify.json bench.json audit.py audit-report.txt > artifact-sha256.txt)
# Re-verify clean prod repo, binary SHA-256, and prior-artifact immutability.
```
