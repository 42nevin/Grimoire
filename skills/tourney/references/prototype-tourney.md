# Prototype Tourney Reference

Companion to [tourney](../SKILL.md) for **Prototype Tourney** runs testing contested runtime, memory, concurrency, or storage physics in isolated scratch.

## 1. Phase 0 Domain Completeness (Freeze in `00–0N` & `DECISIONS.md` Pre-R1a)

1. **Semantic Fidelity**: full target domain/data model—ban toy scalar stand-ins that alter algorithmic/memory layout.
2. **Constitutional Boundaries**: explicit admission tests for contested constraints (cachelessness, durability barriers, fault detection, allowed deps).
3. **Workload & Scale Envelope**: cold-open, early/steady/peak scale, worst-case stress (undo/conflict/fragmentation), reclamation/GC, clean-close.
4. **4-Way Comparator**: separate (i) mandatory observable guarantees, (ii) quantitative budgets/clocks, (iii) replaceable incumbent mechanisms (equivalent != weaker), (iv) Tier-2 guarantee changes + independent oracle.
5. **Prototype Contract & Telemetry**: pin `verify` + `bench` CLI, `schema_version`, raw uncompacted paired arrays (`sub_stages`, `total`, `ru_maxrss`), lockfile/toolchain parity, negative controls, forbidden shortcuts.
6. **Disqualifiers & Ceilings**: Principal-approved `max_bench_waves`, `max_wall_hours`, `max_external_sends`, pre-bench vetoes, and 5-state scoring (`PASS (Evidenced) | CONDITIONAL | UNTESTED | MISSING | FAIL`).

## 2. Hard Stop Ceilings & Neutral Addenda

- **Neutral Addenda Only**: fix omissions via numbered, immutable, seat-neutral Common Addenda + versioned Contracts delivered identically to fresh seat sessions.
- **Ceilings (breach halts for Principal Tier-2 ruling)**:
  - **Pre-reveal resets**: `<= 1` (incl. `<= 1` Nested Debate).
  - **Pre-reveal grounding** (`none` vs `1-pass` in Proposal): `<= 1` (`R1a → scratch proto + 3-party bench → own private results → 1 blind self-revision R1b → same-implementor re-test`), frozen before R2.
  - **Pre-bench static QA Delta-Lock**: `<= 3` rechecks/wave (2nd failed fix/defect → `sherlock`; unresolved after 3 → `FAILED-TO-QUALIFY`).
  - **Round 3**: default `0` (max `1` on Principal waiver).
  - **`T2-SPIKE`**: Pass 1 + `<= 1` Principal-approved Pass 2 (separate output dir keeping Pass 1 immutable).

## 3. Mandatory 3-Party Execution Separation

Required for every official benchmark wave and `T2-SPIKE` (exempting Design-Only `sherlock` micro-spikes):
1. **Implementor (`implementor`, or `sherlock` on spikes)**: writes strictly inside its isolated scratch dir (`0` prod edits, blind to peers); pins identical lockfile + release/offline flags; runs unit tests + `<= 1` deleted `verify` smoke; **never runs official `bench`**; reuses per-seat `implementor` across `R1a → R1b` only inside that seat's blind boundary.
2. **Pre-Bench Static QA (`pr-reviewer`, Built-Wave QA mode)**: if external/outsourced patches enter a candidate, independent local build/test (`test-runner`) + applicable separate Reviewer live GUI verification (`gui-e2e-verification`) matching exact local tree/artifact run **before** QA per [change-review/references/wave-qa.md](../../change-review/references/wave-qa.md) (external claims/screenshots never self-certify). Pre-bench static QA itself is a read-only Rung-3 check of source, notes, lockfile parity, binary SHA-256, clocks, schemas, and probes running **before** the later official serial `bench` run (`0` builds/reruns; no `bench.json` yet; static pre-bench != delivery). Flags contract/oracle/lockfile/clock/shortcut breaches as 🔴 while **preserving the candidate's own sealed-spec design flaws**. Loops on one persistent thread under **Delta-Lock** to `QA-GREEN (0 BLOCKERS)`.
3. **Neutral Serial Runner (`test-runner`, official `bench` after static QA)**: fail-closed pre-run SHA-256 check (release binary, lockfile parity, frozen contract, `QA-GREEN` receipt, prior digests, clean prod `git status`). Runs `verify` + `bench` in **one serial unretried window** (`0` rebuilds/edits) from empty `$TMPDIR` cwd into empty output dir under `headless-run` (`HEADLESS_IDLE_TIMEOUT > per_cmd_timeout`). `run-serial.sh` runs `audit.py` → `audit-report.txt`, hashes `{run-serial.sh, raw reports, audit.py, audit-report.txt}` into `artifact-sha256.txt`, re-verifies post-run immutability, and logs aborted attempts verbatim in `SERIAL-RUN-RECEIPT.md`.

## 4. De-Seated Spikes, Paired Telemetry & `T2-SPIKE`

- **De-seated `sherlock` spikes**: de-seat findings into a neutral Common Addendum before candidate distribution (`0` merged code).
- **Paired telemetry** (per [verification-craft](../../verification-craft/SKILL.md) `verification-craft/references/harness.md` M5): verify `sum(sub_stages) == total` and `p95 == sorted[rank]` on raw uncompacted arrays via `python3 tools/tourney_verify.py check-paired` (never subtract marginal quantiles or drop jitter outliers).
- **`T2-SPIKE`** (Trigger B, Principal-approved): (1) **Pre-Bench Hard Veto** (negative boundary controls before timing); (2) **Matched Diagnostic Twin** (alternating `Primary / Twin` on identical images proving speedup + `0` missed faults); (3) **Fail-Closed Falsification** (halt via `requestDiscussion` on unexecutable schedules → hashed Amendment keeping original as negative control); (4) **Bounded Pass 2** (`<= 1` in separate dir after green Pass 1).

## 5. `run-serial.sh` Skeleton

```sh
#!/usr/bin/env bash
set -euo pipefail
# Pre-verify clean prod repo + SHA-256(binary, lockfile, contract, QA-GREEN, prior artifacts), empty "$RESULTS_DIR", fresh "$TMPDIR" cwd, HEADLESS_IDLE_TIMEOUT > PER_CMD_TIMEOUT.
"$BIN" verify --out "$RESULTS_DIR/verify.json" > "$RESULTS_DIR/verify.log" 2>&1
"$BIN" bench  --out "$RESULTS_DIR/bench.json"  > "$RESULTS_DIR/bench.log"  2>&1
python3 "$RESULTS_DIR/audit.py" "$RESULTS_DIR/verify.json" "$RESULTS_DIR/bench.json" | tee "$RESULTS_DIR/audit-report.txt"
(cd "$RESULTS_DIR" && shasum -a 256 run-serial.sh verify.json bench.json audit.py audit-report.txt > artifact-sha256.txt)
# Post-verify clean prod repo, binary SHA-256, and prior-artifact immutability.
```
