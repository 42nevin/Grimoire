#!/usr/bin/env python3
"""Independent fail-closed Route A v2 conformance, supplement, and seal auditor.

Standard-library only. Preserves full compatibility with the frozen base harness
outputs (18 verify cases V01-V18, 9 bench series B1-B5) while enforcing:
  - Duplicate JSON key & non-finite constant rejection across all inputs.
  - Exact 126-entry bijection of v2_inventory_map.json against cases.json + digest.
  - Non-vacuous base verify checks (actual exit status/passed flags, V07 proves 129,
    V13 proves 50/50 + 0 leaks, V14 proves actual evidence, V15 proves full fd frame).
  - Exact 5-case supplement verify checks (V11b, V15b, V16_unconditional, V19, V20).
  - Paired telemetry conservation (<= 1e-6), exact nearest-rank p95, and 3-window
    quiescent B4_timed checks (zero probe starts on true, positive sleeper probe).
  - Portable SHA-256 artifact/result seal creation and fail-closed verification.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

CONFORMANCE_DIR = Path(__file__).resolve().parent
if str(CONFORMANCE_DIR) not in sys.path:
    sys.path.insert(0, str(CONFORMANCE_DIR))

import oracles
import v2_supplement as supp

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

EXPECTED_BASE_VERIFY_IDS: tuple[str, ...] = (
    "V01_no_controlling_tty",
    "V02_env_baseline_and_clean",
    "V03_byte_exact_set_env_qa2",
    "V04_idle_timeout_and_reset",
    "V05_wall_timeout_despite_output",
    "V06_pipe_holding_grandchild_reaped",
    "V07_caller_death_fate_sharing",
    "V08_wrapper_sigterm_exit_code",
    "V09_spawn_error_posix_codes",
    "V10_slow_sink_bounded_and_fd_flags_intact",
    "V11_shared_blocking_pipe_probe",
    "V12_lease_isolation_and_reap_safety",
    "V13_concurrent_spawn_stress_and_fd_leak",
    "V14_forensics_capture_and_discard",
    "V15_receipt_happy_path_and_negatives",
    "V16_qa10_vfs_stall_cancellation_physics",
    "V17_hook_rewrite_rtk_crlf_qa3",
    "V18_alias_headless_run_smoke",
)

EXPECTED_BASE_BENCH_WINDOWS: tuple[str, ...] = (
    "B1_hook_passthrough_first",
    "B1_hook_passthrough_warm",
    "B2_hook_wrap_first",
    "B2_hook_wrap_warm",
    "B3_exec_true_first",
    "B3_exec_true_warm",
    "B4_exec_lease_receipt_first",
    "B4_exec_lease_receipt_warm",
    "B5_flood_slow_sink_wall",
)

EXPECTED_BASE_BENCH_COUNTS: Mapping[str, int] = {
    "B1_hook_passthrough_first": 1,
    "B1_hook_passthrough_warm": 30,
    "B2_hook_wrap_first": 1,
    "B2_hook_wrap_warm": 30,
    "B3_exec_true_first": 1,
    "B3_exec_true_warm": 30,
    "B4_exec_lease_receipt_first": 1,
    "B4_exec_lease_receipt_warm": 30,
    "B5_flood_slow_sink_wall": 5,
}

EXPECTED_B4_TIMED_COUNTS: Mapping[str, int] = {
    "B4_timed_control_first": 1,
    "B4_timed_control_warm": 30,
    "B4_timed_180_900_first": 1,
    "B4_timed_180_900_warm": 30,
}

VALID_DISPOSITIONS = frozenset({"preserved_v2", "replaced_v2", "retired_ratified"})
VALID_RETIREMENT_CATEGORIES = frozenset({
    "legacy_python_parity",
    "path_receipt_protocol",
    "fixture_fd_fault_protocol",
    "subprocess_forensic_helper_ipc",
})


def _exact_int_eq(val: Any, expected: int) -> bool:
    """Return True iff val is an exact int (never bool or float) equal to expected."""
    return supp.is_exact_int(val) and val == expected


def _load_strict_json_object(path: Path, label: str) -> tuple[dict[str, Any] | None, list[str]]:
    if not path.is_file():
        return None, [f"{label}: missing file {path}"]
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return None, [f"{label}: unreadable UTF-8 ({exc})"]
    try:
        parsed = supp.strict_loads(raw)
    except (json.JSONDecodeError, supp.StrictJsonError) as exc:
        return None, [f"{label}: strict JSON parse error ({exc})"]
    if not isinstance(parsed, dict):
        return None, [f"{label}: root must be a JSON object, got {type(parsed).__name__}"]
    return parsed, []


# ---------------------------------------------------------------------------
# 1. Inventory mapping audit (126/126 exact bijection against cases.json)
# ---------------------------------------------------------------------------


def audit_inventory_map(
    map_path: Path,
    cases_path: Path,
    *,
    reference_dir: Path | None = None,
) -> dict[str, Any]:
    errors: list[str] = []
    map_data, map_errs = _load_strict_json_object(map_path, "inventory_map")
    cases_data, cases_errs = _load_strict_json_object(cases_path, "cases_json")
    errors.extend(map_errs)
    errors.extend(cases_errs)
    if errors or map_data is None or cases_data is None:
        return {"ok": False, "errors": errors}

    if not _exact_int_eq(map_data.get("schema_version"), 2):
        errors.append(f"inventory_map: expected schema_version=2, got {map_data.get('schema_version')!r}")

    actual_file_sha = supp.sha256_file(cases_path)
    actual_schema_digest = oracles.compute_schema_digest(cases_data)
    if map_data.get("source_cases_sha256") != actual_file_sha:
        errors.append(
            f"inventory_map: source_cases_sha256 mismatch ({map_data.get('source_cases_sha256')!r} != {actual_file_sha!r})"
        )
    if map_data.get("source_schema_digest") != actual_schema_digest:
        errors.append(
            f"inventory_map: source_schema_digest mismatch ({map_data.get('source_schema_digest')!r} != {actual_schema_digest!r})"
        )

    if reference_dir is not None:
        try:
            oracles.validate_cases_inventory(cases_data, reference_dir)
        except Exception as exc:
            errors.append(f"inventory_map: reference AST validation failed: {exc}")

    expected_sections: dict[str, str] = {}
    expected_order: list[str] = []
    for row in cases_data.get("cases", []):
        cid = row["id"]
        expected_sections[cid] = "cases"
        expected_order.append(cid)
    for row in cases_data.get("release_controls", []):
        cid = row["id"]
        expected_sections[cid] = "release_controls"
        expected_order.append(cid)
    extras = cases_data.get("extra_suites", {})
    for sub_name in ("w1_wrapper", "cli_aliases_and_subcommands"):
        for row in extras.get(sub_name, []):
            cid = row["id"]
            expected_sections[cid] = f"extra_suites.{sub_name}"
            expected_order.append(cid)

    entries = map_data.get("entries")
    if not isinstance(entries, list):
        errors.append("inventory_map: 'entries' must be a list")
        return {"ok": False, "errors": errors}

    seen_ids: set[str] = set()
    got_order: list[str] = []
    disp_counts = {"preserved_v2": 0, "replaced_v2": 0, "retired_ratified": 0}
    ret_counts: dict[str, int] = {}

    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            errors.append(f"inventory_map: entries[{idx}] must be an object")
            continue
        cid = entry.get("id")
        if not isinstance(cid, str) or not cid:
            errors.append(f"inventory_map: entries[{idx}] invalid id {cid!r}")
            continue
        if cid in seen_ids:
            errors.append(f"inventory_map: duplicate entry id {cid!r}")
            continue
        seen_ids.add(cid)
        got_order.append(cid)

        exp_sec = expected_sections.get(cid)
        if exp_sec is None:
            errors.append(f"inventory_map: unknown extra id not in cases.json: {cid!r}")
        elif entry.get("section") != exp_sec:
            errors.append(f"inventory_map: {cid} section {entry.get('section')!r} != {exp_sec!r}")

        disp = entry.get("disposition")
        if disp not in VALID_DISPOSITIONS:
            errors.append(f"inventory_map: {cid} invalid disposition {disp!r}")
            continue
        disp_counts[disp] += 1

        targets = entry.get("v2_targets")
        ret_cat = entry.get("retirement_category")
        delta = entry.get("assertion_delta")
        if not isinstance(targets, list) or not all(isinstance(t, str) and t.strip() for t in targets):
            errors.append(f"inventory_map: {cid} v2_targets must be a list of non-empty strings")
        if not isinstance(delta, str) or not delta.strip():
            errors.append(f"inventory_map: {cid} assertion_delta must be non-empty")

        if disp in ("preserved_v2", "replaced_v2"):
            if not targets:
                errors.append(f"inventory_map: {cid} ({disp}) must name at least one v2_target")
            if ret_cat is not None:
                errors.append(f"inventory_map: {cid} ({disp}) must have retirement_category=null")
        else:
            if targets:
                errors.append(f"inventory_map: {cid} (retired_ratified) must have empty v2_targets")
            if ret_cat not in VALID_RETIREMENT_CATEGORIES:
                errors.append(f"inventory_map: {cid} invalid retirement_category {ret_cat!r}")
            else:
                ret_counts[ret_cat] = ret_counts.get(ret_cat, 0) + 1

    missing = [cid for cid in expected_order if cid not in seen_ids]
    if missing:
        errors.append(f"inventory_map: missing {len(missing)} case(s) from cases.json: {missing[:5]}")
    if not missing and not errors and got_order != expected_order:
        errors.append("inventory_map: entry order does not match cases.json order")

    if not _exact_int_eq(map_data.get("expected_total_entries"), len(expected_order)):
        errors.append(
            f"inventory_map: expected_total_entries={map_data.get('expected_total_entries')!r} != {len(expected_order)}"
        )
    if map_data.get("disposition_counts") != disp_counts:
        errors.append(f"inventory_map: disposition_counts mismatch: declared={map_data.get('disposition_counts')} actual={disp_counts}")
    if map_data.get("retirement_counts") != ret_counts:
        errors.append(f"inventory_map: retirement_counts mismatch: declared={map_data.get('retirement_counts')} actual={ret_counts}")

    return {
        "ok": not errors,
        "total_entries": len(expected_order),
        "disposition_counts": disp_counts,
        "retirement_counts": ret_counts,
        "cases_sha256": actual_file_sha,
        "cases_schema_digest": actual_schema_digest,
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# 2. Base frozen harness verify.json & bench.json audit (18 cases / 9 series)
# ---------------------------------------------------------------------------


def audit_base_verify(verify_path: Path) -> dict[str, Any]:
    errors: list[str] = []
    data, load_errs = _load_strict_json_object(verify_path, "base_verify")
    errors.extend(load_errs)
    if errors or data is None:
        return {"ok": False, "errors": errors}

    if not _exact_int_eq(data.get("schema_version"), 1) or data.get("kind") != "verify":
        errors.append(f"base_verify: expected schema_version=1 kind='verify', got {data.get('schema_version')!r}/{data.get('kind')!r}")

    cand = data.get("candidate")
    if isinstance(cand, dict):
        errors.extend("base_verify.candidate: " + e for e in supp.validate_product_manifest(cand, check_files=False))
    else:
        errors.append("base_verify: missing candidate manifest object")

    results = data.get("results")
    if not isinstance(results, list):
        errors.append("base_verify: results must be a list")
        return {"ok": False, "errors": errors}

    seen: set[str] = set()
    got_ids: list[str] = []
    by_id: dict[str, dict[str, Any]] = {}
    actual_failed: list[str] = []

    for idx, row in enumerate(results):
        if not isinstance(row, dict):
            errors.append(f"base_verify: results[{idx}] not an object")
            continue
        cid = row.get("id")
        if not isinstance(cid, str) or not cid:
            errors.append(f"base_verify: results[{idx}] invalid id {cid!r}")
            continue
        if cid in seen:
            errors.append(f"base_verify: duplicate test id {cid!r}")
            continue
        seen.add(cid)
        got_ids.append(cid)
        by_id[cid] = row
        if row.get("passed") is not True or row.get("status") != "PASS":
            actual_failed.append(cid)
            errors.append(f"base_verify: failed base case {cid} (status={row.get('status')!r}, passed={row.get('passed')!r})")

    expected_list = list(EXPECTED_BASE_VERIFY_IDS)
    missing = [cid for cid in expected_list if cid not in seen]
    extra = [cid for cid in got_ids if cid not in set(expected_list)]
    if missing:
        errors.append(f"base_verify: missing required test(s): {missing}")
    if extra:
        errors.append(f"base_verify: unexpected extra test(s): {extra}")
    if not missing and not extra and len(got_ids) == len(expected_list) and got_ids != expected_list:
        errors.append("base_verify: result ID order does not match expected V01-V18 order")

    if not _exact_int_eq(data.get("executed_test_count"), len(expected_list)):
        errors.append(f"base_verify: executed_test_count={data.get('executed_test_count')!r} != {len(expected_list)}")
    if not _exact_int_eq(data.get("passed_count"), len(expected_list)):
        errors.append(f"base_verify: passed_count={data.get('passed_count')!r} != {len(expected_list)}")
    if not _exact_int_eq(data.get("failed_count"), 0):
        errors.append(f"base_verify: failed_count={data.get('failed_count')!r} != 0")
    if data.get("failed_ids") != []:
        errors.append(f"base_verify: failed_ids={data.get('failed_ids')!r} != []")

    # Non-vacuity proofs mandated by Gate 3 Proof Matrix
    v07 = by_id.get("V07_caller_death_fate_sharing", {}).get("detail", {})
    if not _exact_int_eq(v07.get("receipt_exit_code"), 129) or v07.get("both_dead") is not True:
        errors.append(
            f"base_verify: V07 must actually prove receipt_exit_code==129 and both_dead==True (got {v07!r})"
        )

    v13 = by_id.get("V13_concurrent_spawn_stress_and_fd_leak", {}).get("detail", {})
    if not _exact_int_eq(v13.get("passed_runs"), 50) or not _exact_int_eq(v13.get("failed_runs"), 0) or v13.get("leftover_leases") != []:
        errors.append(f"base_verify: V13 must prove 50/50 concurrent invocations with 0 leaks (got {v13!r})")

    v14 = by_id.get("V14_forensics_capture_and_discard", {}).get("detail", {})
    if (
        v14.get("has_evidence") is not True
        or v14.get("mode_0700") is not True
        or v14.get("bounds_ok") is not True
        or not v14.get("captured_dirs")
        or v14.get("completed_leftover") != []
    ):
        errors.append(f"base_verify: V14 must prove actual bounded 0700 evidence and clean discard (got {v14!r})")

    v15 = by_id.get("V15_receipt_happy_path_and_negatives", {}).get("detail", {})
    v15_fd = v15.get("fd") if isinstance(v15, dict) else None
    if (
        v15.get("receipt_mode") != "fd"
        or not isinstance(v15_fd, dict)
        or v15_fd.get("ok") is not True
        or v15_fd.get("valid") is not True
        or not supp.is_exact_int(v15_fd.get("bytes"))
        or not (0 < int(v15_fd["bytes"]) <= supp.RECEIPT_MAX_BYTES)
        or not _exact_int_eq(v15_fd.get("rc"), 0)
        or not _exact_int_eq(v15_fd.get("epipe_rc"), 0)
    ):
        errors.append(f"base_verify: V15 must prove full valid fd receipt frame <= 512 B (got {v15!r})")

    v16 = by_id.get("V16_qa10_vfs_stall_cancellation_physics", {}).get("detail", {})
    if (
        not isinstance(v16.get("release_discrimination"), dict)
        or v16["release_discrimination"].get("ok") is not True
        or v16.get("receipt_mode") != "fd"
        or not isinstance(v16.get("fd_full_pipe_stall"), dict)
        or not _exact_int_eq(v16["fd_full_pipe_stall"].get("rc"), 0)
    ):
        errors.append(f"base_verify: V16 must prove release discrimination and fd full-pipe stall (got {v16!r})")

    return {
        "ok": not errors,
        "executed_test_count": len(got_ids),
        "failed_ids": sorted(set(actual_failed)),
        "errors": errors,
    }


def audit_paired_windows(
    windows: Any,
    *,
    expected_names: Sequence[str],
    expected_counts: Mapping[str, int] | None = None,
    required_substages: int = 2,
    label: str,
    tolerance: float = 1e-6,
) -> tuple[int, list[str]]:
    errors: list[str] = []
    if not isinstance(windows, list) or not windows:
        return 0, [f"{label}: missing or empty 'windows' array"]

    seen_names: set[str] = set()
    got_names: list[str] = []
    total_samples = 0

    for w_idx, win in enumerate(windows):
        if not isinstance(win, dict):
            errors.append(f"{label}: window[{w_idx}] must be an object")
            continue
        name = win.get("name")
        if not isinstance(name, str) or not name:
            errors.append(f"{label}: window[{w_idx}] invalid name {name!r}")
            continue
        if name in seen_names:
            errors.append(f"{label}: duplicate window name {name!r}")
            continue
        seen_names.add(name)
        got_names.append(name)

        samples = win.get("samples")
        if not isinstance(samples, list) or not samples:
            errors.append(f"{label}.{name}: missing or empty samples array")
            continue

        expected_n = win.get("expected_samples")
        req_count = expected_counts.get(name) if expected_counts is not None else None
        if req_count is not None:
            if not supp.is_exact_int(expected_n) or expected_n != req_count:
                errors.append(f"{label}.{name}: expected_samples={expected_n!r} != required {req_count}")
            if len(samples) != req_count:
                errors.append(f"{label}.{name}: sample count {len(samples)} != required {req_count}")
        elif expected_n is not None:
            if not supp.is_exact_int(expected_n) or expected_n <= 0:
                errors.append(f"{label}.{name}: expected_samples must be positive int, got {expected_n!r}")
            elif len(samples) != expected_n:
                errors.append(f"{label}.{name}: sample count {len(samples)} != expected_samples {expected_n}")

        totals: list[float] = []
        seen_indices: set[int] = set()
        got_indices: list[int] = []
        for s_idx, sample in enumerate(samples):
            total_samples += 1
            if not isinstance(sample, dict):
                errors.append(f"{label}.{name}[{s_idx}]: sample must be an object")
                continue
            if "index" not in sample or not supp.is_exact_nonneg_int(sample["index"]):
                errors.append(f"{label}.{name}[{s_idx}]: missing or invalid integer index {sample.get('index')!r}")
            elif sample["index"] in seen_indices:
                errors.append(f"{label}.{name}[{s_idx}]: duplicate sample index {sample['index']!r}")
            else:
                seen_indices.add(sample["index"])
                got_indices.append(sample["index"])

            total = sample.get("total")
            stages = sample.get("sub_stages")
            if not supp.is_finite_nonneg(total):
                errors.append(f"{label}.{name}[{s_idx}]: invalid total {total!r}")
                continue
            if (
                not isinstance(stages, list)
                or len(stages) != required_substages
                or not all(supp.is_finite_nonneg(v) for v in stages)
            ):
                errors.append(
                    f"{label}.{name}[{s_idx}]: sub_stages must have exact length {required_substages}, got {stages!r}"
                )
                continue
            stage_sum = sum(float(v) for v in stages)
            if abs(stage_sum - float(total)) > tolerance:
                errors.append(
                    f"{label}.{name}[{s_idx}]: sub_stages sum {stage_sum} != total {total} (tol={tolerance})"
                )
            totals.append(float(total))

        expected_idx_seq = list(range(len(samples)))
        if got_indices != expected_idx_seq:
            errors.append(
                f"{label}.{name}: sample indices {got_indices[:10]} != contiguous 0..{len(samples) - 1}"
            )

        if "reported_quantile" not in win:
            errors.append(f"{label}.{name}: missing reported_quantile")
        elif totals:
            q = win.get("quantile", 0.95)
            if not (isinstance(q, (int, float)) and not isinstance(q, bool) and 0 < q <= 1):
                errors.append(f"{label}.{name}: invalid quantile {q!r}")
            else:
                rep_q = win["reported_quantile"]
                if not supp.is_finite_nonneg(rep_q):
                    errors.append(f"{label}.{name}: invalid reported_quantile {rep_q!r}")
                else:
                    calc_q = supp.nearest_rank(totals, float(q))
                    if abs(float(rep_q) - calc_q) > tolerance:
                        errors.append(
                            f"{label}.{name}: reported_quantile {rep_q} != nearest_rank({q}) {calc_q}"
                        )

    expected_list = list(expected_names)
    missing = [n for n in expected_list if n not in seen_names]
    extra = [n for n in got_names if n not in set(expected_list)]
    if missing:
        errors.append(f"{label}: missing required window(s): {missing}")
    if extra:
        errors.append(f"{label}: unexpected extra window(s): {extra}")
    if not missing and not extra and len(got_names) == len(expected_list) and got_names != expected_list:
        errors.append(f"{label}: window order mismatch: got {got_names}")

    return total_samples, errors


def _audit_host_quiescence(host: Any, label: str, *, require_clean: bool) -> tuple[str, list[str]]:
    errors: list[str] = []
    if not isinstance(host, dict):
        return "UNKNOWN", [f"{label}: missing host metadata"]
    ncpu = host.get("ncpu")
    lb = host.get("loadavg_before")
    la = host.get("loadavg_after")
    declared = host.get("quiescence")
    if not supp.is_exact_int(ncpu) or ncpu <= 0:
        errors.append(f"{label}: invalid host.ncpu {ncpu!r}")
        return str(declared or "UNKNOWN"), errors
    if not (isinstance(lb, list) and len(lb) >= 1 and supp.is_finite_nonneg(lb[0])):
        errors.append(f"{label}: invalid host.loadavg_before {lb!r}")
        return str(declared or "UNKNOWN"), errors
    if not (isinstance(la, list) and len(la) >= 1 and supp.is_finite_nonneg(la[0])):
        errors.append(f"{label}: invalid host.loadavg_after {la!r}")
        return str(declared or "UNKNOWN"), errors
    actual_clean = (float(lb[0]) <= ncpu * 1.5) and (float(la[0]) <= ncpu * 1.5)
    expected_q = "CLEAN" if actual_clean else "DIRTY"
    if declared != expected_q:
        errors.append(f"{label}: host.quiescence={declared!r} contradicts loadavg ({lb[0]}, {la[0]} vs 1.5*{ncpu})")
    if require_clean and expected_q != "CLEAN":
        errors.append(f"{label}: host window is DIRTY (loadavg {lb[0]} -> {la[0]}, limit {1.5 * ncpu})")
    return expected_q, errors


def audit_base_bench(bench_path: Path, *, require_clean_quiescence: bool = True) -> dict[str, Any]:
    errors: list[str] = []
    data, load_errs = _load_strict_json_object(bench_path, "base_bench")
    errors.extend(load_errs)
    if errors or data is None:
        return {"ok": False, "errors": errors}

    if not _exact_int_eq(data.get("schema_version"), 1) or data.get("kind") != "bench":
        errors.append(f"base_bench: expected schema_version=1 kind='bench', got {data.get('schema_version')!r}/{data.get('kind')!r}")

    samples_checked, win_errs = audit_paired_windows(
        data.get("windows"),
        expected_names=EXPECTED_BASE_BENCH_WINDOWS,
        expected_counts=EXPECTED_BASE_BENCH_COUNTS,
        required_substages=2,
        label="base_bench",
    )
    errors.extend(win_errs)
    quiescence, q_errs = _audit_host_quiescence(data.get("host"), "base_bench", require_clean=require_clean_quiescence)
    errors.extend(q_errs)

    arts = data.get("artifacts", {})
    if not isinstance(arts, dict) or not isinstance(arts.get("exec_bin_sha256"), str) or not SHA256_RE.match(arts["exec_bin_sha256"]):
        errors.append("base_bench: artifacts.exec_bin_sha256 missing or invalid")

    return {
        "ok": not errors,
        "samples_checked": samples_checked,
        "quiescence": quiescence,
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# 3. Compulsory v2 supplement verify & B4_timed 3-window audit
# ---------------------------------------------------------------------------


def audit_supplement_verify(supp_path: Path) -> dict[str, Any]:
    errors: list[str] = []
    data, load_errs = _load_strict_json_object(supp_path, "supp_verify")
    errors.extend(load_errs)
    if errors or data is None:
        return {"ok": False, "errors": errors}

    if not _exact_int_eq(data.get("schema_version"), supp.SUPPLEMENT_SCHEMA_VERSION) or data.get("kind") != "verify_supplement":
        errors.append(
            f"supp_verify: expected schema_version={supp.SUPPLEMENT_SCHEMA_VERSION} kind='verify_supplement', "
            f"got {data.get('schema_version')!r}/{data.get('kind')!r}"
        )

    results = data.get("results")
    if not isinstance(results, list):
        errors.append("supp_verify: results must be a list")
        return {"ok": False, "errors": errors}

    seen: set[str] = set()
    got_ids: list[str] = []
    by_id: dict[str, dict[str, Any]] = {}
    actual_failed: list[str] = []

    for idx, row in enumerate(results):
        if not isinstance(row, dict):
            errors.append(f"supp_verify: results[{idx}] not an object")
            continue
        cid = row.get("id")
        if not isinstance(cid, str) or not cid:
            errors.append(f"supp_verify: results[{idx}] invalid id {cid!r}")
            continue
        if cid in seen:
            errors.append(f"supp_verify: duplicate supplement test id {cid!r}")
            continue
        seen.add(cid)
        got_ids.append(cid)
        by_id[cid] = row
        if row.get("passed") is not True or row.get("status") != "PASS":
            actual_failed.append(cid)
            errors.append(f"supp_verify: failed case {cid}")

    expected = list(supp.EXPECTED_SUPPLEMENT_VERIFY_IDS)
    missing = [cid for cid in expected if cid not in seen]
    extra = [cid for cid in got_ids if cid not in set(expected)]
    if missing:
        errors.append(f"supp_verify: missing supplement test(s): {missing}")
    if extra:
        errors.append(f"supp_verify: unexpected supplement test(s): {extra}")
    if not missing and not extra and len(got_ids) == len(expected) and got_ids != expected:
        errors.append("supp_verify: supplement ID order mismatch")

    if not _exact_int_eq(data.get("executed_test_count"), len(expected)):
        errors.append(f"supp_verify: executed_test_count={data.get('executed_test_count')!r} != {len(expected)}")
    if not _exact_int_eq(data.get("passed_count"), len(expected)):
        errors.append(f"supp_verify: passed_count={data.get('passed_count')!r} != {len(expected)}")
    if not _exact_int_eq(data.get("failed_count"), 0) or data.get("failed_ids") != []:
        errors.append(f"supp_verify: non-zero failure summary (failed_count={data.get('failed_count')!r}, failed_ids={data.get('failed_ids')!r})")

    # Decisive non-vacuous sub-oracle verification
    d11b = by_id.get("V11b", {}).get("detail", {})
    r11b = d11b.get("resuming_shared_pipe", {}) if isinstance(d11b, dict) else {}
    if (
        r11b.get("ok") is not True
        or not _exact_int_eq(r11b.get("rc"), 125)
        or r11b.get("term_witnessed") is not True
        or r11b.get("receipt_ok") is not True
        or r11b.get("flags_intact") is not True
        or not isinstance(r11b.get("stream"), dict)
        or r11b["stream"].get("alert_complete_within_1024b") is not True
        or r11b["stream"].get("incomplete_delivery_warning_seen") is not True
        or not isinstance(d11b.get("never_read_v11_control"), dict)
        or d11b["never_read_v11_control"].get("ok") is not True
        or not _exact_int_eq(d11b["never_read_v11_control"].get("rc"), 125)
    ):
        errors.append("supp_verify: V11b missing decisive TERM-witness/1024B-timeout/incomplete-warning/receipt/never-read proofs")

    d15b = by_id.get("V15b", {}).get("detail", {})
    for req_k in ("writable_pipe", "writable_socket", "full_and_epipe", "readiness_stolen", "constrained_short_socket", "max_width_counters"):
        if not isinstance(d15b.get(req_k), dict) or d15b[req_k].get("ok") is not True:
            errors.append(f"supp_verify: V15b missing/failed required check {req_k}")
    if isinstance(d15b.get("readiness_stolen"), dict) and d15b["readiness_stolen"].get("flags_intact") is not True:
        errors.append("supp_verify: V15b.readiness_stolen must prove OFD flags intact")
    if isinstance(d15b.get("constrained_short_socket"), dict):
        css = d15b["constrained_short_socket"]
        if (
            css.get("short_transfer_proven") is not True
            or not supp.is_exact_int(css.get("after_prefill_bytes"))
            or int(css["after_prefill_bytes"]) <= 0
            or css.get("caller_holder_not_shutdown") is not True
        ):
            errors.append("supp_verify: V15b.constrained_short_socket must prove >0 short non-LF transfer without shutdown")
    live_rej = d15b.get("unsupported_live_fds", {})
    for req_live in ("regular_file", "device_devnull", "directory", "pipe_read_end", "dup_0", "dup_1", "dup_2"):
        if not isinstance(live_rej.get(req_live), dict) or live_rej[req_live].get("ok") is not True:
            errors.append(f"supp_verify: V15b missing/failed live FD rejection {req_live}")
    cli_rej = d15b.get("cli_usage_rc2", {})
    for req_cli in ("fd_0", "fd_1", "fd_2", "fd_unopened", "legacy_path_flag"):
        if not isinstance(cli_rej.get(req_cli), dict) or cli_rej[req_cli].get("ok") is not True:
            errors.append(f"supp_verify: V15b missing/failed CLI rc=2 check {req_cli}")

    d16 = by_id.get("V16_unconditional", {}).get("detail", {})
    c16 = d16.get("lease_stall_probe_cancelled", {}) if isinstance(d16, dict) else {}
    u16 = d16.get("lease_stall_probe_uncancelled", {}) if isinstance(d16, dict) else {}
    if (
        not isinstance(d16.get("release_ignores_injection"), dict)
        or d16["release_ignores_injection"].get("ok") is not True
        or not _exact_int_eq(d16["release_ignores_injection"].get("rc"), 0)
        or not isinstance(d16.get("release_full_pipe"), dict)
        or d16["release_full_pipe"].get("ok") is not True
        or not _exact_int_eq(d16["release_full_pipe"].get("rc"), 0)
        or c16.get("ok") is not True
        or c16.get("locked_stage_witnessed") is not True
        or not _exact_int_eq(c16.get("rc"), 143)
        or c16.get("marker_exists_after_expiry") is not False
        or c16.get("leftover_files") != []
        or u16.get("ok") is not True
        or not _exact_int_eq(u16.get("rc"), 0)
        or not _exact_int_eq(u16.get("run_count"), 1)
    ):
        errors.append("supp_verify: V16_unconditional missing decisive release or lease_stall_probe proofs")

    d19 = by_id.get("V19", {}).get("detail", {})
    for leg19 in ("separate_s_isreg", "dup_merged_s_isreg"):
        row19 = d19.get(leg19, {}) if isinstance(d19, dict) else {}
        if (
            row19.get("ok") is not True
            or not _exact_int_eq(row19.get("bytes"), supp.V19_TOTAL_BYTES)
            or row19.get("sha256_match") is not True
            or row19.get("eof_confirmed") is not True
            or not _exact_int_eq(row19.get("stdout_loss"), 0)
        ):
            errors.append(f"supp_verify: V19.{leg19} missing exact 33,554,432 B lossless + EOF proof")
    for leg19_f in ("failed_write_s_isreg", "v10_stalled_stdout_live_stderr"):
        row19 = d19.get(leg19_f, {}) if isinstance(d19, dict) else {}
        if (
            row19.get("ok") is not True
            or row19.get("live_stderr_timeout") is not True
            or row19.get("live_stderr_loss") is not True
            or not supp.is_exact_int(row19.get("stdout_loss"))
            or int(row19["stdout_loss"]) <= 0
        ):
            errors.append(f"supp_verify: V19.{leg19_f} missing decisive failed/stalled write or live stderr loss proof")

    d20 = by_id.get("V20", {}).get("detail", {})
    gc20 = d20.get("term_resistant_grandchild_receipt_probe", {}) if isinstance(d20, dict) else {}
    ext_total = gc20.get("external_observed_total_ms")
    ext_post = gc20.get("external_observed_post_group_exit_ms")
    ext_timing_ok = (
        gc20.get("timing_scope") == "external_observed_cleanup_exit_not_internal_100ms_request_bound"
        and supp.is_finite_nonneg(ext_total)
        and 600.0 <= float(ext_total) <= 2500.0
        and supp.is_finite_nonneg(ext_post)
        and float(ext_post) <= 500.0
    )
    if not (
        gc20.get("ok") is True
        and _exact_int_eq(gc20.get("rc"), 125)
        and gc20.get("gc_dead") is True
        and gc20.get("pg_dead") is True
        and gc20.get("probe_ok") is True
        and gc20.get("receipt_ok") is True
        and ext_timing_ok
    ):
        errors.append("supp_verify: V20 missing TERM-resistant grandchild (rc==125, external_observed_total_ms in [600,2500]) + receipt + probe + observed cleanup timing proof")
    pp20 = d20.get("pre_g_caller_death_and_expected_ppid", {}) if isinstance(d20, dict) else {}
    pre_g_129_proven = (pp20.get("pre_g_receipt_129") is True) or _exact_int_eq(pp20.get("pre_g_wrapper_rc"), 129)
    # Producer checks unrounded pg_ms < 1300.0 and serializes round(pg_ms, 2),
    # whose exact reachable range is [0.0, 1300.0] (e.g., 1299.996 -> 1300.0; >=1300.01 impossible).
    pre_g_ms_val = pp20.get("pre_g_ms")
    pre_g_ms_ok = supp.is_finite_nonneg(pre_g_ms_val) and float(pre_g_ms_val) <= 1300.0
    if not (
        pp20.get("ok") is True
        and pp20.get("pre_g_death_ok") is True
        and pp20.get("pre_g_stage_locked_witnessed") is True
        and pp20.get("pre_g_wrap_dead") is True
        and pre_g_ms_ok
        and pre_g_129_proven
        and pp20.get("fast_completion_recheck_129") is True
        and _exact_int_eq(pp20.get("mismatch_rc"), 129)
        and _exact_int_eq(pp20.get("invalid_0_rc"), 2)
        and _exact_int_eq(pp20.get("invalid_alpha_rc"), 2)
        and pp20.get("valid_stripped") is True
    ):
        errors.append(
            "supp_verify: V20 missing pre-G caller death proof (requires locked-staging witness, pre_g_wrap_dead=True, pre_g_ms<=1300 matching round(pg_ms,2) of <1300ms bound, caller_died/129 receipt or wrapper rc=129, and exact non-bool integer rcs)"
        )
    rtk20 = d20.get("rtk_25ms_eof_cutoff", {}) if isinstance(d20, dict) else {}
    if not (
        rtk20.get("ok") is True
        and _exact_int_eq(rtk20.get("rc_0"), 0)
        and _exact_int_eq(rtk20.get("rc_3"), 0)
        and _exact_int_eq(rtk20.get("held_eof_rc"), 0)
        and rtk20.get("descendant_started") is True
        and rtk20.get("descendant_dead") is True
        and supp.is_finite_nonneg(rtk20.get("held_eof_ms"))
        and float(rtk20["held_eof_ms"]) < 100.0
    ):
        errors.append("supp_verify: V20 missing 25 ms rtk EOF cutoff / exact rc / descendant termination proof")
    prod20 = d20.get("production_path_controls", {}) if isinstance(d20, dict) else {}
    for ctrl_k in (
        "watched_event_ties",
        "stale_identity_change",
        "no_delivery_after_echild_reap",
        "inherited_ignored_chld",
        "sparse_high_fds",
        "guard_refusal",
        "startup_quarantine_vs_explicit_reap",
    ):
        if not isinstance(prod20.get(ctrl_k), dict) or prod20[ctrl_k].get("ok") is not True:
            errors.append(f"supp_verify: V20 missing/failed production-path control {ctrl_k}")
    si20 = prod20.get("stale_identity_change")
    if isinstance(si20, dict):
        if not (
            si20.get("decoy_survived") is True
            and si20.get("zero_signal_to_decoy") is True
            and si20.get("lease_retained") is True
            and si20.get("boot_id_valid") is True
            and _exact_int_eq(si20.get("rc"), 1)
            and si20.get("unresolved_reason") == "birth_mismatch"
            and si20.get("birth_mismatch_exercised") is True
        ):
            errors.append(
                "supp_verify: V20.stale_identity_change must prove retained decoy (decoy_survived=True, zero_signal_to_decoy=True, exact int rc=1, unresolved_reason='birth_mismatch')"
            )
    wt20 = prod20.get("watched_event_ties")
    if isinstance(wt20, dict) and not _exact_int_eq(wt20.get("rc"), 124):
        errors.append("supp_verify: V20.watched_event_ties must prove exact int rc=124")
    nd20 = prod20.get("no_delivery_after_echild_reap")
    if isinstance(nd20, dict) and not _exact_int_eq(nd20.get("rc"), 7):
        errors.append("supp_verify: V20.no_delivery_after_echild_reap must prove exact int rc=7")
    ic20 = prod20.get("inherited_ignored_chld")
    if isinstance(ic20, dict) and not _exact_int_eq(ic20.get("rc"), 42):
        errors.append("supp_verify: V20.inherited_ignored_chld must prove exact int rc=42")
    sf20 = prod20.get("sparse_high_fds")
    if isinstance(sf20, dict) and not (_exact_int_eq(sf20.get("unleased_rc"), 0) and _exact_int_eq(sf20.get("leased_rc"), 0)):
        errors.append("supp_verify: V20.sparse_high_fds must prove exact int unleased_rc=0 and leased_rc=0")
    gr20 = prod20.get("guard_refusal")
    if isinstance(gr20, dict) and not (
        _exact_int_eq(gr20.get("clean_path_rc"), 2)
        and _exact_int_eq(gr20.get("zero_timeout_rc"), 2)
        and _exact_int_eq(gr20.get("fixture_fd_release_rc"), 2)
        and _exact_int_eq(gr20.get("fixture_fd_fault_rc"), 2)
    ):
        errors.append("supp_verify: V20.guard_refusal must prove exact int rc=2 across all guard checks")
    sq20 = prod20.get("startup_quarantine_vs_explicit_reap")
    if isinstance(sq20, dict) and not (
        sq20.get("moved_to_0700_quarantine") is True
        and sq20.get("survivor_untouched") is True
        and _exact_int_eq(sq20.get("startup1_rc"), 0)
        and _exact_int_eq(sq20.get("startup2_rc"), 0)
        and _exact_int_eq(sq20.get("explicit_reap_rc"), 1)
    ):
        errors.append("supp_verify: V20.startup_quarantine_vs_explicit_reap must prove exact int rcs (0, 0, 1) and quarantine/survivor safety")

    return {
        "ok": not errors,
        "executed_test_count": len(got_ids),
        "failed_ids": sorted(set(actual_failed)),
        "errors": errors,
    }


def audit_b4_timed(
    window_paths: Sequence[Path],
    *,
    expected_windows: int = 3,
    require_clean_quiescence: bool = True,
) -> dict[str, Any]:
    errors: list[str] = []
    if len(window_paths) != expected_windows:
        errors.append(f"b4_timed: expected {expected_windows} independent serial windows, got {len(window_paths)}")

    seen_indices: set[int] = set()
    seen_run_dirs: set[str] = set()
    quiescence_states: list[str] = []
    total_samples = 0

    for pos, wp in enumerate(window_paths, start=1):
        label = f"b4_timed[w{pos}]"
        data, load_errs = _load_strict_json_object(wp, label)
        errors.extend(load_errs)
        if load_errs or data is None:
            continue
        if not _exact_int_eq(data.get("schema_version"), supp.SUPPLEMENT_SCHEMA_VERSION) or data.get("kind") != "bench_b4_timed_window":
            errors.append(f"{label}: invalid schema_version/kind")
        w_idx = data.get("window_index")
        if not supp.is_exact_int(w_idx) or w_idx in seen_indices:
            errors.append(f"{label}: invalid or duplicate window_index {w_idx!r}")
        else:
            seen_indices.add(w_idx)

        rdir = data.get("run_dir_basename")
        if not isinstance(rdir, str) or not rdir or rdir in seen_run_dirs:
            errors.append(f"{label}: missing or reused run_dir_basename {rdir!r}")
        else:
            seen_run_dirs.add(rdir)

        s_cnt, win_errs = audit_paired_windows(
            data.get("windows"),
            expected_names=supp.EXPECTED_B4_TIMED_WINDOW_SERIES,
            expected_counts=EXPECTED_B4_TIMED_COUNTS,
            required_substages=2,
            label=label,
        )
        total_samples += s_cnt
        errors.extend(win_errs)

        q_state, q_errs = _audit_host_quiescence(data.get("host"), label, require_clean=require_clean_quiescence)
        quiescence_states.append(q_state)
        errors.extend(q_errs)

        pc = data.get("probe_controls", {})
        if not isinstance(pc, dict):
            errors.append(f"{label}: missing probe_controls")
        else:
            if not _exact_int_eq(pc.get("control_probe_starts_on_true"), 0) or not _exact_int_eq(pc.get("explicit_probe_starts_on_true"), 0):
                errors.append(f"{label}: expected 0 probe starts on /usr/bin/true, got {pc!r}")
            if pc.get("control_zero_probe_starts_verified") is not True or pc.get("explicit_zero_probe_starts_verified") is not True:
                errors.append(f"{label}: zero-probe-starts dir-mtime/canary verification missing or false")
            if pc.get("positive_sleeper_probe_started") is not True:
                errors.append(f"{label}: positive sleeper probe control did not capture evidence")
            if pc.get("control_leftover_leases") != [] or pc.get("explicit_leftover_leases") != []:
                errors.append(f"{label}: leftover leases detected in B4_timed window")

        # Validate paired warm deltas match sample-by-sample differences (no marginal quantile subtraction)
        wins_by_name = {w["name"]: w for w in data.get("windows", []) if isinstance(w, dict) and "name" in w}
        ctrl_w = wins_by_name.get("B4_timed_control_warm", {}).get("samples", [])
        exp_w = wins_by_name.get("B4_timed_180_900_warm", {}).get("samples", [])
        pd = data.get("paired_warm_delta_ms", {})
        if (
            not isinstance(pd, dict)
            or pd.get("method") != "paired_sample_index_difference_not_marginal_quantile_subtraction"
            or not isinstance(pd.get("raw_deltas"), list)
            or len(pd["raw_deltas"]) != len(ctrl_w)
            or len(ctrl_w) != len(exp_w)
        ):
            errors.append(f"{label}: paired_warm_delta_ms missing or length mismatch")
        else:
            for i, d_val in enumerate(pd["raw_deltas"]):
                if not (isinstance(d_val, (int, float)) and not isinstance(d_val, bool) and math.isfinite(d_val)):
                    errors.append(f"{label}: non-finite paired delta at index {i}")
                    break
                expected_delta = float(exp_w[i]["total"]) - float(ctrl_w[i]["total"])
                if abs(float(d_val) - expected_delta) > 1e-5:
                    errors.append(f"{label}: paired delta[{i}]={d_val} != {expected_delta}")
                    break

    if total_samples <= 0:
        errors.append("b4_timed: zero samples verified")

    return {
        "ok": not errors,
        "windows_checked": len(window_paths),
        "samples_checked": total_samples,
        "quiescence_states": quiescence_states,
        "errors": errors,
    }


def audit_causal_rust_controls(cargo_unit_json: Path) -> dict[str, Any]:
    """Verify every required causal v2 Rust unit control passed cleanly (no missing/dup/failed)."""
    errors: list[str] = []
    if not cargo_unit_json.is_file():
        return {"ok": False, "errors": [f"cargo_unit_controls: missing file {cargo_unit_json}"]}
    try:
        raw_text = cargo_unit_json.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return {"ok": False, "errors": [f"cargo_unit_controls: unreadable UTF-8 ({exc})"]}

    occurrences: dict[str, list[str]] = {}
    failed_any: list[str] = []
    for lineno, line in enumerate(raw_text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            ev = supp.strict_loads(stripped)
        except (json.JSONDecodeError, supp.StrictJsonError) as exc:
            errors.append(f"cargo_unit_controls: line {lineno} strict JSON error ({exc})")
            continue
        if not isinstance(ev, dict):
            errors.append(f"cargo_unit_controls: line {lineno} must be a JSON object")
            continue
        if ev.get("type") == "test" and isinstance(ev.get("name"), str):
            st = ev.get("event")
            if st in ("ok", "failed", "ignored"):
                occurrences.setdefault(ev["name"], []).append(st)
                if st == "failed":
                    failed_any.append(ev["name"])

    if failed_any:
        errors.append(f"cargo_unit_controls: failing test event(s) present: {sorted(set(failed_any))[:5]}")

    required_symbols = sorted({
        sym
        for syms in supp.REQUIRED_CAUSAL_RUST_UNIT_CONTROLS.values()
        for sym in syms
    })
    for sym in required_symbols:
        got = occurrences.get(sym, [])
        if got != ["ok"]:
            errors.append(f"cargo_unit_controls: {sym} expected ['ok'], got {got!r}")

    return {
        "ok": not errors,
        "required_count": len(required_symbols),
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# 4. Portable SHA-256 seal manifest creation & fail-closed verification
# ---------------------------------------------------------------------------


def _safe_rel_path(root: Path, raw: str) -> tuple[str, Path]:
    """Validate path under root WITHOUT dereferencing the final symlink entry (preserves aliases)."""
    root_real = root.resolve(strict=True)
    if not raw or os.path.isabs(raw):
        raise ValueError(f"path must be relative to root: {raw}")
    norm = os.path.normpath(raw)
    if norm in (".", "..") or norm.startswith("../") or norm.startswith("/"):
        raise ValueError(f"path escapes root: {raw}")
    candidate = root_real / norm
    parent_real = candidate.parent.resolve(strict=False)
    try:
        parent_real.relative_to(root_real)
    except ValueError as exc:
        raise ValueError(f"path parent escapes root: {raw}") from exc
    rel = Path(norm).as_posix()
    return rel, candidate


def _aggregate_digest(entries: Sequence[Mapping[str, Any]]) -> str:
    lines = "".join(
        f"{e['sha256']}  {e.get('kind', 'file')}  {e['path']}\n" for e in entries
    )
    return hashlib.sha256(lines.encode("utf-8")).hexdigest()


def create_seal_manifest(root: Path, files: Sequence[str], *, out: Path | None = None) -> dict[str, Any]:
    root_real = root.resolve(strict=True)
    seen: set[str] = set()
    entries: list[dict[str, Any]] = []
    for raw in files:
        rel, target = _safe_rel_path(root, raw)
        if rel in seen:
            raise ValueError(f"duplicate file in seal list: {rel}")
        if target.is_symlink():
            link_target = os.readlink(target)
            resolved = target.resolve(strict=False)
            try:
                resolved.relative_to(root_real)
            except ValueError as exc:
                raise ValueError(f"symlink {rel} escapes root: {link_target}") from exc
            if not target.exists():
                raise ValueError(f"dangling symlink: {rel} -> {link_target}")
            seen.add(rel)
            link_bytes = link_target.encode("utf-8")
            entries.append({
                "path": rel,
                "kind": "symlink",
                "link_target": link_target,
                "bytes": len(link_bytes),
                "sha256": hashlib.sha256(b"symlink:" + link_bytes).hexdigest(),
            })
        elif target.is_file():
            seen.add(rel)
            raw_bytes = target.read_bytes()
            entries.append({
                "path": rel,
                "kind": "file",
                "bytes": len(raw_bytes),
                "sha256": hashlib.sha256(raw_bytes).hexdigest(),
            })
        else:
            raise ValueError(f"file not found: {rel}")
    entries.sort(key=lambda e: e["path"])
    manifest = {
        "schema_version": 1,
        "entries": entries,
        "aggregate_sha256": _aggregate_digest(entries),
    }
    if out is not None:
        supp.atomic_write_json(out, manifest)
    return manifest


def verify_seal_manifest(root: Path, seal_path: Path) -> dict[str, Any]:
    errors: list[str] = []
    data, load_errs = _load_strict_json_object(seal_path, "seal_manifest")
    errors.extend(load_errs)
    if errors or data is None:
        return {"ok": False, "errors": errors}
    if not _exact_int_eq(data.get("schema_version"), 1) or not isinstance(data.get("entries"), list) or not data["entries"]:
        return {"ok": False, "errors": ["seal_manifest: invalid schema_version or empty entries"]}

    root_real = root.resolve(strict=True)
    seen: set[str] = set()
    for idx, entry in enumerate(data["entries"]):
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            errors.append(f"seal_manifest: entries[{idx}] missing path")
            continue
        raw_rel = entry["path"]
        try:
            rel, target = _safe_rel_path(root, raw_rel)
        except ValueError as exc:
            errors.append(f"seal_manifest: {exc}")
            continue
        if rel in seen:
            errors.append(f"seal_manifest: duplicate path {rel}")
            continue
        seen.add(rel)
        kind = entry.get("kind", "file")
        if kind == "symlink":
            if not target.is_symlink():
                errors.append(f"seal_manifest: {rel} expected symlink, found non-symlink")
                continue
            actual_target = os.readlink(target)
            if actual_target != entry.get("link_target"):
                errors.append(f"seal_manifest: {rel} symlink target {actual_target!r} != expected {entry.get('link_target')!r}")
            resolved = target.resolve(strict=False)
            try:
                resolved.relative_to(root_real)
            except ValueError:
                errors.append(f"seal_manifest: {rel} symlink escapes root")
            link_bytes = actual_target.encode("utf-8")
            if not _exact_int_eq(entry.get("bytes"), len(link_bytes)):
                errors.append(f"seal_manifest: {rel} symlink length mismatch")
            digest = hashlib.sha256(b"symlink:" + link_bytes).hexdigest()
            if digest != entry.get("sha256"):
                errors.append(f"seal_manifest: {rel} symlink sha256 {digest} != expected {entry.get('sha256')}")
        elif kind == "file":
            if target.is_symlink() or not target.is_file():
                errors.append(f"seal_manifest: missing sealed regular file {rel}")
                continue
            raw_bytes = target.read_bytes()
            if not _exact_int_eq(entry.get("bytes"), len(raw_bytes)):
                errors.append(f"seal_manifest: {rel} byte length {len(raw_bytes)} != expected {entry.get('bytes')}")
            digest = hashlib.sha256(raw_bytes).hexdigest()
            if digest != entry.get("sha256"):
                errors.append(f"seal_manifest: {rel} sha256 {digest} != expected {entry.get('sha256')}")
        else:
            errors.append(f"seal_manifest: {rel} unsupported kind {kind!r}")

    if not errors:
        expected_agg = _aggregate_digest(data["entries"])
        if data.get("aggregate_sha256") != expected_agg:
            errors.append(f"seal_manifest: aggregate_sha256 mismatch ({data.get('aggregate_sha256')!r} != {expected_agg!r})")

    return {"ok": not errors, "entries_checked": len(data["entries"]), "errors": errors}


# ---------------------------------------------------------------------------
# 5. CLI entrypoint
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("inventory", help="Audit v2_inventory_map.json bijection against cases.json.")
    pi.add_argument("--map", dest="map_path", default=str(CONFORMANCE_DIR / "v2_inventory_map.json"))
    pi.add_argument("--cases", default=str(CONFORMANCE_DIR / "cases.json"))
    pi.add_argument("--reference", default=None, help="Optional reference dir for AST verification.")

    ps = sub.add_parser("seal", help="Create or verify a SHA-256 seal manifest.")
    ps.add_argument("--root", required=True)
    ps.add_argument("--verify", default=None)
    ps.add_argument("--out", default=None)
    ps.add_argument("files", nargs="*")

    pa = sub.add_parser("audit", help="Run fail-closed v2 audit across all provided evidence artifacts.")
    pa.add_argument("--map", dest="map_path", default=None)
    pa.add_argument("--cases", default=str(CONFORMANCE_DIR / "cases.json"))
    pa.add_argument("--reference", default=None)
    pa.add_argument("--base-verify", default=None)
    pa.add_argument("--base-bench", default=None)
    pa.add_argument("--supp-verify", default=None)
    pa.add_argument("--b4-timed-window", action="append", default=[], help="Path to one B4_timed window JSON (repeatable; 3 required).")
    pa.add_argument("--allow-dirty-quiescence", action="store_true", help="Label DIRTY windows without failing exit code.")
    pa.add_argument("--seal-root", default=None)
    pa.add_argument("--seal-manifest", default=None)
    pa.add_argument("--cargo-unit-json", default=None, help="Cargo test JSON lines verifying causal v2 Rust controls (mandatory for combined qualification).")
    pa.add_argument("--require-causal-controls", action="store_true", help="Fail closed if --cargo-unit-json is omitted.")
    return ap


def main(argv: list[str] | None = None) -> int:
    ns = build_parser().parse_args(argv)

    if ns.cmd == "inventory":
        ref = Path(ns.reference) if ns.reference else None
        res = audit_inventory_map(Path(ns.map_path), Path(ns.cases), reference_dir=ref)
        sys.stdout.write(json.dumps(res, indent=2) + "\n")
        return 0 if res["ok"] else 1

    if ns.cmd == "seal":
        root = Path(ns.root)
        if ns.verify:
            res = verify_seal_manifest(root, Path(ns.verify))
            sys.stdout.write(json.dumps(res, indent=2) + "\n")
            return 0 if res["ok"] else 1
        if not ns.files:
            sys.stderr.write("ERROR: seal requires file paths or --verify\n")
            return 2
        try:
            manifest = create_seal_manifest(root, ns.files, out=Path(ns.out) if ns.out else None)
        except ValueError as exc:
            sys.stderr.write(f"ERROR: {exc}\n")
            return 2
        sys.stdout.write(json.dumps(manifest, indent=2) + "\n")
        return 0

    if ns.cmd == "audit":
        report: dict[str, Any] = {"ok": True, "sections": {}, "errors": []}
        any_section = False
        require_clean = not ns.allow_dirty_quiescence

        if ns.map_path:
            any_section = True
            ref = Path(ns.reference) if ns.reference else None
            r = audit_inventory_map(Path(ns.map_path), Path(ns.cases), reference_dir=ref)
            report["sections"]["inventory_map"] = r
            report["errors"].extend(r["errors"])

        if ns.base_verify:
            any_section = True
            r = audit_base_verify(Path(ns.base_verify))
            report["sections"]["base_verify"] = r
            report["errors"].extend(r["errors"])

        if ns.base_bench:
            any_section = True
            r = audit_base_bench(Path(ns.base_bench), require_clean_quiescence=require_clean)
            report["sections"]["base_bench"] = r
            report["errors"].extend(r["errors"])

        if ns.supp_verify:
            any_section = True
            r = audit_supplement_verify(Path(ns.supp_verify))
            report["sections"]["supp_verify"] = r
            report["errors"].extend(r["errors"])

        if ns.b4_timed_window:
            any_section = True
            r = audit_b4_timed([Path(p) for p in ns.b4_timed_window], require_clean_quiescence=require_clean)
            report["sections"]["b4_timed"] = r
            report["errors"].extend(r["errors"])

        if ns.seal_manifest or ns.seal_root:
            any_section = True
            if not (ns.seal_manifest and ns.seal_root):
                report["errors"].append("seal: both --seal-root and --seal-manifest are required")
            else:
                r = verify_seal_manifest(Path(ns.seal_root), Path(ns.seal_manifest))
                report["sections"]["seal"] = r
                report["errors"].extend(r["errors"])

        is_combined_qualification = bool(
            (ns.base_verify or ns.base_bench) and (ns.supp_verify or ns.b4_timed_window)
        )
        if ns.cargo_unit_json:
            any_section = True
            r = audit_causal_rust_controls(Path(ns.cargo_unit_json))
            report["sections"]["cargo_unit_controls"] = r
            report["errors"].extend(r["errors"])
        elif is_combined_qualification or ns.require_causal_controls:
            any_section = True
            err_msg = (
                "cargo_unit_controls: --cargo-unit-json is mandatory for combined qualification "
                "(supplement binds required causal Rust controls)"
            )
            report["sections"]["cargo_unit_controls"] = {"ok": False, "errors": [err_msg]}
            report["errors"].append(err_msg)

        if not any_section:
            sys.stderr.write("ERROR: audit requires at least one evidence artifact flag\n")
            return 2

        report["ok"] = (len(report["errors"]) == 0) and all(
            bool(sec.get("ok")) for sec in report["sections"].values()
        )
        sys.stdout.write(json.dumps(report, indent=2) + "\n")
        return 0 if report["ok"] else 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
