#!/usr/bin/env python3
"""Independent behavioral oracles, normalizers, and static inventory validator.

Standard-library only. Validates cases.json against the AST of the reference
test suites and fixtures.py, and evaluates true behavioral oracles for P, F, U,
release controls, W1 wrapper, and CLI subcommand/alias suites.
"""

from __future__ import annotations

import ast
import datetime
import errno
import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

import fixtures

EXPECTED_SOURCE_SUBTOTALS = {
    "HeadlessExecTests": 52,
    "ForensicProbeTests": 39,
    "HeadlessHookTests": 8,
    "total": 99,
}
EXPECTED_SELF_ASSERT_SITES = {
    "HeadlessExecTests": 304,
    "ForensicProbeTests": 166,
    "HeadlessHookTests": 26,
    "total": 496,
}

ANCHOR_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*:[1-9][0-9]*:[1-9][0-9]*$")

RECEIPT_V1_TOP_KEYS = frozenset({
    "schema_version",
    "timestamp_utc",
    "command",
    "env_mode",
    "outcome",
    "exit_code",
    "pid",
    "pgid",
    "elapsed_s",
    "idle_s",
    "diagnostics",
    "tail_lines",
})

RECEIPT_V1_DIAG_REQUIRED_KEYS = frozenset({
    "pgid_ps",
    "forensics",
    "stdout_dropped_bytes",
    "stderr_dropped_bytes",
    "stdout_unresolved_bytes",
    "stderr_unresolved_bytes",
})
RECEIPT_V1_DIAG_OPTIONAL_KEYS = frozenset({"error"})

REAP_SUMMARY_KEYS = frozenset({
    "schema_version",
    "reaped",
    "active",
    "skipped_recycled",
    "unresolved",
})

NON_INTERACTIVE_BASELINE_EXPECTED = {
    "CI": "1",
    "NONINTERACTIVE": "1",
    "TERM": "dumb",
    "GIT_TERMINAL_PROMPT": "0",
    "PAGER": "cat",
    "GIT_PAGER": "cat",
    "MANPAGER": "cat",
    "SSH_ASKPASS_REQUIRE": "never",
}


class InventoryValidationError(ValueError):
    """Raised when cases.json, reference AST, or fixture bindings fail validation."""


@dataclass
class OracleResult:
    passed: bool
    checked: list[str]
    failures: list[str] = field(default_factory=list)
    observed: dict[str, Any] = field(default_factory=dict)


def compute_schema_digest(cases_data: Mapping[str, Any]) -> str:
    canonical = json.dumps(cases_data, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def ast_census_reference(reference_dir: Path) -> dict[str, Any]:
    """Independently parse reference test files via AST without importing them."""
    targets = [
        ("test_headless_exec.py", ("HeadlessExecTests", "ForensicProbeTests")),
        ("test_headless_hook.py", ("HeadlessHookTests",)),
    ]
    ordered_ids: list[str] = []
    class_counts: dict[str, int] = {}
    self_assert_counts: dict[str, int] = {}
    for filename, class_names in targets:
        src = (reference_dir / filename).read_text(encoding="utf-8")
        tree = ast.parse(src, filename=filename)
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and node.name in class_names:
                method_count = 0
                assert_count = 0
                for item in node.body:
                    if isinstance(item, ast.FunctionDef):
                        if item.name.startswith("test_"):
                            ordered_ids.append(f"{node.name}.{item.name}")
                            method_count += 1
                        for sub in ast.walk(item):
                            if (
                                isinstance(sub, ast.Call)
                                and isinstance(sub.func, ast.Attribute)
                                and isinstance(sub.func.value, ast.Name)
                                and sub.func.value.id == "self"
                                and sub.func.attr.startswith("assert")
                            ):
                                assert_count += 1
                class_counts[node.name] = method_count
                self_assert_counts[node.name] = assert_count
    class_counts["total"] = sum(class_counts.values())
    self_assert_counts["total"] = sum(self_assert_counts.values())
    return {
        "ordered_ids": ordered_ids,
        "class_counts": class_counts,
        "self_assert_counts": self_assert_counts,
    }


def validate_cases_inventory(cases_data: Mapping[str, Any], reference_dir: Path) -> dict[str, Any]:
    """Fail-closed static validation of cases.json against reference AST and fixtures.py."""
    if not isinstance(cases_data, Mapping):
        raise InventoryValidationError("cases.json root must be a JSON object")
    if cases_data.get("schema_version") != 1:
        raise InventoryValidationError(f"Unsupported schema_version: {cases_data.get('schema_version')!r}")

    census = ast_census_reference(reference_dir)
    if census["class_counts"] != EXPECTED_SOURCE_SUBTOTALS:
        raise InventoryValidationError(
            f"Reference AST class subtotals mismatch: {census['class_counts']} != {EXPECTED_SOURCE_SUBTOTALS}"
        )
    if census["self_assert_counts"] != EXPECTED_SELF_ASSERT_SITES:
        raise InventoryValidationError(
            f"Reference AST self.assert* census mismatch: {census['self_assert_counts']} != {EXPECTED_SELF_ASSERT_SITES}"
        )

    cases = cases_data.get("cases")
    if not isinstance(cases, list) or not cases:
        raise InventoryValidationError("cases.json 'cases' must be a non-empty list")

    seen_case_ids: list[str] = []
    seen_case_set: set[str] = set()
    f_variants: set[tuple[str, str]] = set()
    u_variants_by_case: dict[str, list[str]] = {}
    total_variants = 0
    total_unique_anchors = 0
    lane_variant_counts = {"P": 0, "F": 0, "U": 0}
    backend_variant_counts = {"native": 0, "selector": 0}
    f_only_case_ids: set[str] = set()

    for idx, case in enumerate(cases):
        if not isinstance(case, Mapping):
            raise InventoryValidationError(f"cases[{idx}] must be an object")
        cid = case.get("id")
        if not isinstance(cid, str) or "." not in cid:
            raise InventoryValidationError(f"cases[{idx}].id invalid: {cid!r}")
        if cid in seen_case_set:
            raise InventoryValidationError(f"Duplicate case id: {cid}")
        seen_case_set.add(cid)
        seen_case_ids.append(cid)

        variants = case.get("variants")
        if not isinstance(variants, list) or not variants:
            raise InventoryValidationError(f"Case {cid} has empty or invalid variants")

        seen_keys: set[str] = set()
        union_req: set[str] = set()
        case_anchors: set[str] = set()
        seen_backends: set[str] = set()

        for v_idx, var in enumerate(variants):
            if not isinstance(var, Mapping):
                raise InventoryValidationError(f"{cid}.variants[{v_idx}] must be an object")
            key = var.get("key")
            if not isinstance(key, str) or not key.strip():
                raise InventoryValidationError(f"{cid}.variants[{v_idx}] has empty key")
            if key in seen_keys:
                raise InventoryValidationError(f"Duplicate variant key in {cid}: {key!r}")
            seen_keys.add(key)

            backend = var.get("backend")
            if backend not in ("native", "selector"):
                raise InventoryValidationError(f"{cid}:{key} invalid backend: {backend!r}")
            seen_backends.add(backend)
            backend_variant_counts[backend] += 1

            requires = var.get("requires")
            if not isinstance(requires, list) or not requires:
                raise InventoryValidationError(f"{cid}:{key} must have non-empty requires list")
            if len(requires) != len(set(requires)) or not set(requires).issubset({"P", "F", "U"}):
                raise InventoryValidationError(f"{cid}:{key} invalid requires: {requires!r}")
            union_req.update(requires)
            for lane in requires:
                lane_variant_counts[lane] += 1
            if "F" in requires:
                f_variants.add((cid, key))
            if "U" in requires:
                u_variants_by_case.setdefault(cid, []).append(key)

            assertions = var.get("assertions")
            if not isinstance(assertions, list) or not assertions:
                raise InventoryValidationError(f"{cid}:{key} must have non-empty assertions list")
            if len(assertions) != len(set(assertions)):
                raise InventoryValidationError(f"{cid}:{key} has duplicate assertion anchors")
            for anchor in assertions:
                if not isinstance(anchor, str) or not ANCHOR_RE.match(anchor):
                    raise InventoryValidationError(f"{cid}:{key} malformed assertion anchor: {anchor!r}")
            case_anchors.update(assertions)
            total_variants += 1

        mapping_req = case.get("mapping_requires")
        if mapping_req is not None:
            if set(mapping_req) != union_req:
                raise InventoryValidationError(
                    f"{cid} variant requires union {sorted(union_req)} != mapping_requires {mapping_req}"
                )
        if case.get("x2") and seen_backends != {"native", "selector"}:
            raise InventoryValidationError(f"{cid} marked x2 but backends={sorted(seen_backends)}")
        if "F" in union_req and "P" not in union_req:
            f_only_case_ids.add(cid)
        total_unique_anchors += len(case_anchors)

    expected_ids = census["ordered_ids"]
    missing_cases = [cid for cid in expected_ids if cid not in seen_case_set]
    extra_cases = [cid for cid in seen_case_ids if cid not in set(expected_ids)]
    if missing_cases:
        raise InventoryValidationError(f"Missing required source case(s) ({len(missing_cases)}): {missing_cases[:5]}")
    if extra_cases:
        raise InventoryValidationError(f"Unknown/extra case(s) in cases.json ({len(extra_cases)}): {extra_cases[:5]}")
    if seen_case_ids != expected_ids:
        raise InventoryValidationError("cases.json order does not match source AST order")

    # Verify non-negotiable expansion cardinalities
    case_map = {c["id"]: c for c in cases}
    required_cardinalities = {
        "HeadlessExecTests.test_post_loop_outcome_sink_receipt_matrix": 96,
        "HeadlessExecTests.test_faulted_final_io_preserves_latch_and_filesystem_ownership": 24,
        "HeadlessExecTests.test_real_shared_pipe_priority_dispatch_and_full_cutoff_on_both_pollers": 6,
        "HeadlessExecTests.test_unlaunched_outcomes_share_bounded_priority_reporter": 12,
        "HeadlessExecTests.test_unlaunched_clean_home_failure_or_stall_is_in_both_reporters": 4,
    }
    for cid, expected_len in required_cardinalities.items():
        actual_len = len(case_map[cid]["variants"])
        if actual_len != expected_len:
            raise InventoryValidationError(f"{cid} must expand to {expected_len} variants, got {actual_len}")

    # Verify 1-to-1 binding of every F variant to fixtures.FAULT_SCRIPTS
    script_keys = set(fixtures.FAULT_SCRIPTS.keys())
    unbound_f = sorted(f_variants - script_keys)
    orphan_f = sorted(script_keys - f_variants)
    if unbound_f:
        raise InventoryValidationError(f"Unbound F variant(s) missing in fixtures.py ({len(unbound_f)}): {unbound_f[:5]}")
    if orphan_f:
        raise InventoryValidationError(f"Orphan fault script(s) in fixtures.py ({len(orphan_f)}): {orphan_f[:5]}")

    # Verify 1-to-1 binding of every U case and subcase to fixtures.RUST_UNIT_JOINS
    u_case_set = set(u_variants_by_case.keys())
    unit_join_set = set(fixtures.RUST_UNIT_JOINS.keys())
    if u_case_set != unit_join_set:
        raise InventoryValidationError(
            f"U join mismatch: missing={sorted(u_case_set - unit_join_set)}, extra={sorted(unit_join_set - u_case_set)}"
        )
    for cid, expected_keys in u_variants_by_case.items():
        spec = fixtures.RUST_UNIT_JOINS[cid]
        if list(spec.expected_subcases) != expected_keys:
            raise InventoryValidationError(
                f"U subcase mismatch for {cid}: fixtures={list(spec.expected_subcases)} vs cases.json={expected_keys}"
            )

    # Verify separate release_controls cover all F-only cases
    controls = cases_data.get("release_controls", [])
    if not isinstance(controls, list) or not controls:
        raise InventoryValidationError("cases.json must track release_controls separately")
    linked_from_controls: set[str] = set()
    control_ids: set[str] = set()
    for ctrl in controls:
        ctrl_id = ctrl.get("id")
        if not isinstance(ctrl_id, str) or ctrl_id in seen_case_set or ctrl_id in control_ids:
            raise InventoryValidationError(f"Invalid or colliding release_control id: {ctrl_id!r}")
        control_ids.add(ctrl_id)
        for linked in ctrl.get("linked_case_ids", []):
            linked_from_controls.add(linked)
    missing_ctrl_links = sorted(f_only_case_ids - linked_from_controls)
    if missing_ctrl_links:
        raise InventoryValidationError(
            f"F-only case(s) without release_control link ({len(missing_ctrl_links)}): {missing_ctrl_links[:5]}"
        )

    # Verify extra_suites are separate and disjoint from source IDs
    extras = cases_data.get("extra_suites", {})
    if not isinstance(extras, Mapping) or "w1_wrapper" not in extras or "cli_aliases_and_subcommands" not in extras:
        raise InventoryValidationError("cases.json extra_suites must contain w1_wrapper and cli_aliases_and_subcommands")
    extra_ids: set[str] = set()
    for suite_name, rows in extras.items():
        if not isinstance(rows, list) or not rows:
            raise InventoryValidationError(f"extra_suites.{suite_name} must be non-empty")
        for row in rows:
            eid = row.get("id")
            if not isinstance(eid, str) or eid in seen_case_set or eid in extra_ids:
                raise InventoryValidationError(f"Invalid or colliding extra_suites id: {eid!r}")
            extra_ids.add(eid)

    return {
        "schema_digest": compute_schema_digest(cases_data),
        "ordered_case_ids": seen_case_ids,
        "source_subtotals": census["class_counts"],
        "self_assert_sites": census["self_assert_counts"],
        "total_variants": total_variants,
        "lane_variant_counts": lane_variant_counts,
        "backend_variant_counts": backend_variant_counts,
        "total_unique_anchors": total_unique_anchors,
        "fault_script_count": len(script_keys),
        "unit_join_count": len(unit_join_set),
        "release_control_count": len(controls),
        "extra_suite_counts": {k: len(v) for k, v in extras.items()},
    }


# ---------------------------------------------------------------------------
# Controlled normalization (variable identities only)
# ---------------------------------------------------------------------------


def is_valid_utc_iso8601(value: Any) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        candidate = value[:-1] + "+00:00" if value.endswith("Z") else value
        dt = datetime.datetime.fromisoformat(candidate)
    except ValueError:
        return False
    return dt.tzinfo is not None and dt.utcoffset() == datetime.timedelta(0)


def normalize_observation(obs: Any, scratch_root: Path | None = None) -> Any:
    """Normalize only variable paths/timestamps without stripping errors, fields, or byte counts."""
    root_str = str(scratch_root.resolve()) if scratch_root is not None else None
    if isinstance(obs, str):
        if root_str and root_str in obs:
            return obs.replace(root_str, "<SCRATCH_ROOT>")
        return obs
    if isinstance(obs, list):
        return [normalize_observation(v, scratch_root) for v in obs]
    if isinstance(obs, dict):
        return {k: normalize_observation(v, scratch_root) for k, v in obs.items()}
    return obs


# ---------------------------------------------------------------------------
# Reusable core behavioral oracles
# ---------------------------------------------------------------------------


def check_receipt_v1(
    receipt_path: Path,
    *,
    outcome: str,
    exit_code: int,
    expected_mode: int | None = 0o600,
    expect_pid_none: bool = False,
    expected_pid: int | None = None,
    expected_pgid: int | None = None,
    expected_forensics_status: Sequence[str] | None = None,
    expected_forensics_reason: str | None = None,
    expected_cleanup: str | None = None,
    expect_no_evidence_paths: bool = False,
    expect_tree_path: bool = False,
    expect_stderr_dropped_gt0: bool = False,
    expected_stdout_dropped: int | None = None,
    expected_stderr_dropped: int | None = None,
    expected_stdout_unresolved: int | None = None,
    expected_stderr_unresolved: int | None = None,
) -> tuple[list[str], dict[str, Any] | None]:
    failures: list[str] = []
    if not receipt_path.is_file():
        return [f"Missing receipt file: {receipt_path}"], None
    if expected_mode is not None:
        actual_mode = stat.S_IMODE(receipt_path.stat().st_mode)
        if actual_mode != expected_mode:
            failures.append(f"Receipt mode {oct(actual_mode)} != {oct(expected_mode)}")
    try:
        data = json.loads(receipt_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"Invalid JSON in receipt {receipt_path}: {exc}"], None
    if not isinstance(data, dict):
        return ["Receipt root is not a JSON object"], None

    if set(data.keys()) != RECEIPT_V1_TOP_KEYS:
        failures.append(f"Receipt v1 top-level keys mismatch: got {sorted(data.keys())}")
    if data.get("schema_version") != 1:
        failures.append(f"schema_version={data.get('schema_version')!r} != 1")
    if not is_valid_utc_iso8601(data.get("timestamp_utc")):
        failures.append(f"Invalid timestamp_utc: {data.get('timestamp_utc')!r}")
    if data.get("outcome") != outcome:
        failures.append(f"receipt outcome={data.get('outcome')!r} != {outcome!r}")
    if data.get("exit_code") != exit_code:
        failures.append(f"receipt exit_code={data.get('exit_code')!r} != {exit_code!r}")

    if expect_pid_none:
        if data.get("pid") is not None or data.get("pgid") is not None:
            failures.append(f"Expected null pid/pgid, got pid={data.get('pid')!r}, pgid={data.get('pgid')!r}")
    else:
        if expected_pid is not None and data.get("pid") != expected_pid:
            failures.append(f"receipt pid={data.get('pid')!r} != {expected_pid!r}")
        if expected_pgid is not None and data.get("pgid") != expected_pgid:
            failures.append(f"receipt pgid={data.get('pgid')!r} != {expected_pgid!r}")

    diag = data.get("diagnostics")
    if not isinstance(diag, dict):
        failures.append("receipt diagnostics is not an object")
        return failures, data
    if "forwarder_blocked" in diag:
        failures.append("Forbidden key 'forwarder_blocked' present in receipt diagnostics")
    extra_diag = set(diag.keys()) - RECEIPT_V1_DIAG_REQUIRED_KEYS - RECEIPT_V1_DIAG_OPTIONAL_KEYS
    missing_diag = RECEIPT_V1_DIAG_REQUIRED_KEYS - set(diag.keys())
    if missing_diag or extra_diag:
        failures.append(f"diagnostics keys mismatch: missing={sorted(missing_diag)}, extra={sorted(extra_diag)}")

    forensics = diag.get("forensics")
    if not isinstance(forensics, dict):
        failures.append(f"diagnostics.forensics not an object: {forensics!r}")
    else:
        if expected_forensics_status is not None and forensics.get("status") not in expected_forensics_status:
            failures.append(
                f"forensics.status={forensics.get('status')!r} not in {tuple(expected_forensics_status)!r}"
            )
        if expected_forensics_reason is not None and forensics.get("reason") != expected_forensics_reason:
            failures.append(f"forensics.reason={forensics.get('reason')!r} != {expected_forensics_reason!r}")
        if expected_cleanup is not None and forensics.get("cleanup") != expected_cleanup:
            failures.append(f"forensics.cleanup={forensics.get('cleanup')!r} != {expected_cleanup!r}")
        if expect_no_evidence_paths and ({"tree_path", "stack_path"} & set(forensics.keys())):
            failures.append(f"Unexpected evidence paths in forensics: {forensics}")
        if expect_tree_path:
            tp = forensics.get("tree_path")
            if not isinstance(tp, str) or not Path(tp).is_file():
                failures.append(f"Expected existing tree_path in forensics, got {tp!r}")

    if expect_stderr_dropped_gt0 and not (isinstance(diag.get("stderr_dropped_bytes"), int) and diag["stderr_dropped_bytes"] > 0):
        failures.append(f"Expected stderr_dropped_bytes > 0, got {diag.get('stderr_dropped_bytes')!r}")
    if expected_stdout_dropped is not None and diag.get("stdout_dropped_bytes") != expected_stdout_dropped:
        failures.append(f"stdout_dropped_bytes={diag.get('stdout_dropped_bytes')!r} != {expected_stdout_dropped!r}")
    if expected_stderr_dropped is not None and diag.get("stderr_dropped_bytes") != expected_stderr_dropped:
        failures.append(f"stderr_dropped_bytes={diag.get('stderr_dropped_bytes')!r} != {expected_stderr_dropped!r}")
    if expected_stdout_unresolved is not None and diag.get("stdout_unresolved_bytes") != expected_stdout_unresolved:
        failures.append(f"stdout_unresolved_bytes={diag.get('stdout_unresolved_bytes')!r} != {expected_stdout_unresolved!r}")
    if expected_stderr_unresolved is not None and diag.get("stderr_unresolved_bytes") != expected_stderr_unresolved:
        failures.append(f"stderr_unresolved_bytes={diag.get('stderr_unresolved_bytes')!r} != {expected_stderr_unresolved!r}")

    return failures, data


def check_reap_summary(
    stdout: str,
    returncode: int,
    *,
    expected_rc: int,
    expected_reaped_len: int | None = None,
    expected_active_len: int | None = None,
    expected_recycled_len: int | None = None,
    expected_unresolved_len: int | None = None,
    expected_unresolved_reason: str | None = None,
) -> tuple[list[str], dict[str, Any] | None]:
    failures: list[str] = []
    if returncode != expected_rc:
        failures.append(f"reap rc={returncode} != {expected_rc}")
    try:
        summary = json.loads(stdout)
    except Exception as exc:
        return failures + [f"reap stdout not valid JSON: {exc}; stdout={stdout!r}"], None
    if not isinstance(summary, dict) or set(summary.keys()) != REAP_SUMMARY_KEYS:
        failures.append(f"reap summary keys mismatch: {sorted(summary.keys()) if isinstance(summary, dict) else type(summary)}")
        return failures, None
    if summary.get("schema_version") != 1:
        failures.append(f"reap schema_version={summary.get('schema_version')!r} != 1")
    if expected_reaped_len is not None and len(summary["reaped"]) != expected_reaped_len:
        failures.append(f"len(reaped)={len(summary['reaped'])} != {expected_reaped_len}: {summary}")
    if expected_active_len is not None and len(summary["active"]) != expected_active_len:
        failures.append(f"len(active)={len(summary['active'])} != {expected_active_len}: {summary}")
    if expected_recycled_len is not None and len(summary["skipped_recycled"]) != expected_recycled_len:
        failures.append(f"len(skipped_recycled)={len(summary['skipped_recycled'])} != {expected_recycled_len}: {summary}")
    if expected_unresolved_len is not None and len(summary["unresolved"]) != expected_unresolved_len:
        failures.append(f"len(unresolved)={len(summary['unresolved'])} != {expected_unresolved_len}: {summary}")
    if expected_unresolved_reason is not None:
        reasons = [row.get("reason") for row in summary["unresolved"] if isinstance(row, dict)]
        if expected_unresolved_reason not in reasons:
            failures.append(f"Expected unresolved reason {expected_unresolved_reason!r}, got {reasons!r}")
    return failures, summary


def check_fault_script_events(
    script: fixtures.FaultScript,
    events: Sequence[fixtures.FixtureEvent],
) -> list[str]:
    failures: list[str] = []
    by_point: dict[str, list[fixtures.FixtureEvent]] = {}
    for ev in events:
        by_point.setdefault(ev.point, []).append(ev)

    for forbidden in script.forbidden_points:
        if forbidden in by_point:
            failures.append(f"Forbidden negative-spy point observed: {forbidden!r}")

    for fp in script.points:
        if fp.point in script.forbidden_points:
            continue
        if fp.point == "done" and not script.expects_done:
            continue
        matched = by_point.get(fp.point)
        if not matched:
            failures.append(f"Required fixture point not observed: {fp.point!r}")
            continue
        last_ev = matched[-1]
        for obs_key in fp.expected_observations:
            if obs_key not in last_ev.values:
                failures.append(
                    f"Fixture point {fp.point!r} missing expected observation key {obs_key!r}; got {sorted(last_ev.values.keys())}"
                )
    return failures


# ---------------------------------------------------------------------------
# HeadlessHookTests exact behavioral oracle (all 8 cases, 41 variants)
# ---------------------------------------------------------------------------

EXPECTED_BUFFERED_RTK_CARGO = "headless-run --idle-timeout 900 --wall-timeout 900 -- rtk cargo test -p foo"


def evaluate_hook_variant(
    case_id: str,
    variant_key: str,
    *,
    rc: int,
    stdout: str,
    stderr: str,
    rtk_calls: list[dict[str, Any]],
    assertions: Sequence[str],
) -> OracleResult:
    failures: list[str] = []
    checked = list(assertions)
    if stderr:
        failures.append(f"Unexpected hook stderr: {stderr!r}")

    def expect_rewrite_changed(expected_line: str) -> None:
        if rc != 0:
            failures.append(f"Expected rc=0, got {rc}")
        if stdout != expected_line + "\n":
            failures.append(f"Expected stdout {expected_line + chr(10)!r}, got {stdout!r}")

    def expect_rewrite_passthrough() -> None:
        if rc != 1:
            failures.append(f"Expected rc=1 on passthrough, got {rc}")
        if stdout != "":
            failures.append(f"Expected empty stdout on passthrough, got {stdout!r}")

    def expect_antigravity_rewrite(expected_cmd: str) -> None:
        if rc != 0:
            failures.append(f"Expected rc=0, got {rc}")
        try:
            payload = json.loads(stdout)
        except Exception as exc:
            failures.append(f"Invalid antigravity JSON: {exc}; stdout={stdout!r}")
            return
        if payload.get("decision") != "allow":
            failures.append(f"decision={payload.get('decision')!r} != 'allow'")
        if payload.get("overwrite") != {"CommandLine": expected_cmd}:
            failures.append(f"overwrite={payload.get('overwrite')!r} != {{'CommandLine': {expected_cmd!r}}}")

    def expect_antigravity_passthrough() -> None:
        if rc != 0:
            failures.append(f"Expected rc=0, got {rc}")
        try:
            payload = json.loads(stdout)
        except Exception as exc:
            failures.append(f"Invalid antigravity JSON: {exc}; stdout={stdout!r}")
            return
        if payload != {"decision": "allow"}:
            failures.append(f"Expected {{'decision': 'allow'}}, got {payload!r}")

    def expect_codex_rewrite(expected_cmd: str) -> None:
        if rc != 0:
            failures.append(f"Expected rc=0, got {rc}")
        try:
            payload = json.loads(stdout)
        except Exception as exc:
            failures.append(f"Invalid codex JSON: {exc}; stdout={stdout!r}")
            return
        expected_hso = {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow",
            "permissionDecisionReason": "Wrapped batch command in headless-run",
            "updatedInput": {"command": expected_cmd},
        }
        if payload.get("hookSpecificOutput") != expected_hso:
            failures.append(f"hookSpecificOutput={payload.get('hookSpecificOutput')!r} != {expected_hso!r}")

    def expect_empty_rc0() -> None:
        if rc != 0:
            failures.append(f"Expected rc=0, got {rc}")
        if stdout != "":
            failures.append(f"Expected empty stdout, got {stdout!r}")

    if case_id == "HeadlessHookTests.test_composes_with_rtk_idempotently_and_bumps_idle_for_buffered_rtk":
        expect_rewrite_changed(EXPECTED_BUFFERED_RTK_CARGO)
        if variant_key == "raw_cargo_test_rtk_composed":
            if [c["argv"] for c in rtk_calls] != [["rewrite", "cargo test -p foo"]]:
                failures.append(f"Unexpected rtk spy calls: {rtk_calls!r}")
        elif variant_key == "already_rtk_cargo_test_idempotent":
            if rtk_calls:
                failures.append(f"rtk must not be invoked again for already-rtk command: {rtk_calls!r}")
    elif case_id == "HeadlessHookTests.test_preserves_cd_and_env_prefix_outside_headless_run":
        expect_rewrite_changed(
            "cd /work/repo && CARGO_NET_OFFLINE=true headless-run --idle-timeout 900 --wall-timeout 900 -- rtk cargo test -- --nocapture"
        )
        if [c["argv"] for c in rtk_calls] != [["rewrite", "cargo test -- --nocapture"]]:
            failures.append(f"Unexpected rtk spy calls: {rtk_calls!r}")
    elif case_id == "HeadlessHookTests.test_streaming_commands_and_rtk_bypass_keep_default_idle_timeout":
        expected_map = {
            "python3_unittest": "headless-run -- python3 -m unittest discover -s tests -v",
            "pytest": "headless-run -- pytest tests/",
            "npm_test": "headless-run -- npm test",
            "rtk_bypass": "headless-run -- rtk bypass cargo test -p foo",
            "rtk_proxy": "headless-run -- rtk proxy cargo test -p foo",
        }
        expect_rewrite_changed(expected_map[variant_key])
        if variant_key in ("rtk_bypass", "rtk_proxy") and rtk_calls:
            failures.append(f"rtk bypass/proxy must not invoke rtk rewrite: {rtk_calls!r}")
    elif case_id == "HeadlessHookTests.test_passthrough_for_wrapped_disabled_fast_help_and_compound_commands":
        expect_rewrite_passthrough()
        if rtk_calls:
            failures.append(f"Passthrough command must not invoke rtk rewrite: {rtk_calls!r}")
    elif case_id == "HeadlessHookTests.test_fails_open_when_headless_run_or_rtk_missing":
        if variant_key == "headless_run_missing":
            expect_rewrite_passthrough()
            if rtk_calls:
                failures.append(f"Must not invoke rtk when headless-run is missing: {rtk_calls!r}")
        elif variant_key == "rtk_missing_not_invoked":
            expect_rewrite_changed("headless-run -- cargo test -p foo")
            if rtk_calls:
                failures.append(f"Negative spy violated: rtk invoked when absent: {rtk_calls!r}")
        elif variant_key == "rtk_returns_none":
            expect_rewrite_changed("headless-run -- cargo test -p foo")
    elif case_id == "HeadlessHookTests.test_antigravity_adapter_contract":
        if variant_key == "antigravity_rewrite":
            expect_antigravity_rewrite(EXPECTED_BUFFERED_RTK_CARGO)
        else:
            expect_antigravity_passthrough()
    elif case_id == "HeadlessHookTests.test_codex_adapter_and_rewrite_cli_contract":
        if variant_key == "codex_rewrite":
            expect_codex_rewrite(EXPECTED_BUFFERED_RTK_CARGO)
        elif variant_key == "codex_passthrough":
            expect_empty_rc0()
        elif variant_key == "cli_rewrite_changed":
            expect_rewrite_changed(EXPECTED_BUFFERED_RTK_CARGO)
        elif variant_key == "cli_rewrite_passthrough":
            expect_rewrite_passthrough()
    elif case_id == "HeadlessHookTests.test_auto_mode_detects_antigravity_codex_and_droid_payloads":
        if variant_key == "auto_antigravity_rewrite":
            expect_antigravity_rewrite(EXPECTED_BUFFERED_RTK_CARGO)
        elif variant_key == "auto_antigravity_passthrough":
            expect_antigravity_passthrough()
        elif variant_key in ("auto_codex_rewrite", "auto_droid_rewrite", "auto_cli_droid_rewrite"):
            expect_codex_rewrite(EXPECTED_BUFFERED_RTK_CARGO)
        else:
            expect_empty_rc0()
    else:
        failures.append(f"Unhandled hook case: {case_id}:{variant_key}")

    return OracleResult(
        passed=not failures,
        checked=checked,
        failures=failures,
        observed={"returncode": rc, "stdout": stdout, "stderr": stderr, "rtk_calls": rtk_calls},
    )


# ---------------------------------------------------------------------------
# PTY, Matrix, Shared-Pipe, Final-IO, Revocation, W1, and CLI extra oracles
# ---------------------------------------------------------------------------


def evaluate_pty_detached(
    direct_code: int,
    direct_out: str,
    wrapped_code: int,
    wrapped_out: str,
    wrapped_elapsed: float,
    assertions: Sequence[str],
) -> OracleResult:
    failures: list[str] = []
    direct_json = None
    wrapped_json = None
    if direct_code != 0:
        failures.append(f"Anti-vacuity direct PTY probe failed: rc={direct_code}, out={direct_out!r}")
    else:
        try:
            direct_json = json.loads(direct_out.replace("\r", "").strip().splitlines()[-1])
        except Exception as exc:
            failures.append(f"Direct PTY output not JSON: {exc}; out={direct_out!r}")
        else:
            if direct_json.get("isatty") != [True, True, True]:
                failures.append(f"Direct PTY witness isatty={direct_json.get('isatty')!r} != [True, True, True]")
            if direct_json.get("dev_tty_errno") is not None:
                failures.append(f"Direct PTY witness dev_tty_errno={direct_json.get('dev_tty_errno')!r} != None")

    if wrapped_code != 0:
        failures.append(f"Wrapped PTY probe failed: rc={wrapped_code}, out={wrapped_out!r}")
    if not (wrapped_elapsed < 3.0):
        failures.append(f"Wrapped PTY probe elapsed={wrapped_elapsed:.3f}s >= 3.0s")
    try:
        wrapped_json = json.loads(wrapped_out.replace("\r", "").strip().splitlines()[-1])
    except Exception as exc:
        failures.append(f"Wrapped PTY output not JSON: {exc}; out={wrapped_out!r}")
    else:
        if wrapped_json.get("isatty") != [False, False, False]:
            failures.append(f"Wrapped isatty={wrapped_json.get('isatty')!r} != [False, False, False]")
        if wrapped_json.get("dev_tty_errno") != errno.ENXIO:
            failures.append(f"Wrapped dev_tty_errno={wrapped_json.get('dev_tty_errno')!r} != ENXIO ({errno.ENXIO})")

    return OracleResult(
        passed=not failures,
        checked=list(assertions),
        failures=failures,
        observed={
            "direct": {"rc": direct_code, "json": direct_json},
            "wrapped": {"rc": wrapped_code, "elapsed_s": round(wrapped_elapsed, 4), "json": wrapped_json},
        },
    )


def evaluate_teardown_matrix_cell(
    *,
    code: int,
    outcome: str,
    want_receipt: bool,
    sink: str,
    actual_rc: int | None,
    stderr: str,
    elapsed_s: float,
    receipt_path: Path,
    assertions: Sequence[str],
    orphan_status_unobservable: bool = False,
) -> OracleResult:
    failures: list[str] = []
    if elapsed_s >= 1.5:
        failures.append(f"Cell elapsed {elapsed_s:.3f}s >= 1.5s")
    if not orphan_status_unobservable:
        if actual_rc != code:
            failures.append(f"rc={actual_rc} != expected {code}; stderr={stderr!r}")
    if sink == "open":
        if outcome == "completed":
            if stderr != "":
                failures.append(f"Expected empty stderr for completed open cell, got {stderr!r}")
        else:
            for token in (f"outcome={outcome}", f"exit_code={code}", "forensics=disabled"):
                if token not in stderr:
                    failures.append(f"Missing {token!r} in open stderr: {stderr!r}")
    receipt_data = None
    if want_receipt:
        r_fail, receipt_data = check_receipt_v1(
            receipt_path,
            outcome=outcome,
            exit_code=code,
            expected_mode=0o600,
            expect_stderr_dropped_gt0=(sink != "open" and outcome != "completed"),
        )
        failures.extend(r_fail)
    else:
        if receipt_path.exists():
            failures.append(f"Unexpected receipt created when --receipt omitted: {receipt_path}")
    return OracleResult(
        passed=not failures,
        checked=list(assertions),
        failures=failures,
        observed={
            "returncode": actual_rc,
            "orphan_status_unobservable": orphan_status_unobservable,
            "elapsed_s": round(elapsed_s, 4),
            "stderr_len": len(stderr),
            "receipt": receipt_data,
        },
    )


def evaluate_shared_pipe_cell(
    *,
    mode: str,
    rc: int,
    elapsed_s: float,
    flags_initial: int,
    flags_before_fill: int,
    flags_after_fill: int,
    flags_during_note: int,
    flags_after_exit: int,
    filled_len: int,
    received: bytes,
    warning: bytes,
    dispatched_tag: bytes | None,
    returned_seen: bool,
    receipt_path: Path,
    assertions: Sequence[str],
) -> OracleResult:
    failures: list[str] = []
    if rc != 125:
        failures.append(f"Expected rc=125, got {rc}")
    if elapsed_s >= 1.15:
        failures.append(f"Elapsed {elapsed_s:.3f}s >= 1.15s")
    if flags_before_fill != flags_initial:
        failures.append(f"Alias F_GETFL mutated before fill: {flags_before_fill} != {flags_initial}")
    if (flags_after_fill & os.O_NONBLOCK) != (flags_initial & os.O_NONBLOCK):
        failures.append("Alias O_NONBLOCK changed during rival fill")
    if flags_during_note != flags_after_fill or flags_after_exit != flags_after_fill:
        failures.append(
            f"Alias F_GETFL mutated by wrapper: baseline={flags_after_fill}, "
            f"during={flags_during_note}, after={flags_after_exit}"
        )
    if received[:filled_len] != b"F" * filled_len:
        failures.append("Rival fill prefix bytes corrupted or incomplete")
    payload = received[filled_len:]

    if mode == "priority_first":
        if payload != warning:
            failures.append(f"priority_first payload mismatch: got {payload!r}, expected {warning!r}")
        if dispatched_tag is not None:
            failures.append(f"priority_first unexpectedly dispatched ordinary bytes: {dispatched_tag!r}")
        exp_out_drop, exp_err_drop, exp_out_unres, exp_err_unres = 1536, 1536, 0, 0
    else:
        if dispatched_tag not in (b"O", b"E"):
            failures.append(f"Invalid dispatched tag: {dispatched_tag!r}")
        if mode == "dispatch_first":
            expected_payload = (dispatched_tag or b"") * 512 + warning
            if payload != expected_payload:
                failures.append(f"dispatch_first payload mismatch (len={len(payload)} vs {len(expected_payload)})")
        else:
            if payload != b"":
                failures.append(f"full_through_cutoff expected empty payload, got {len(payload)} bytes")
            if returned_seen:
                failures.append("full_through_cutoff ordinary write unexpectedly returned")
        exp_out_drop = 1536 - (512 if dispatched_tag == b"O" else 0)
        exp_err_drop = 1536 - (512 if dispatched_tag == b"E" else 0) + (len(warning) if mode == "full_through_cutoff" else 0)
        exp_out_unres = 512 if mode == "full_through_cutoff" and dispatched_tag == b"O" else 0
        exp_err_unres = 512 if mode == "full_through_cutoff" and dispatched_tag == b"E" else 0

    r_fail, r_data = check_receipt_v1(
        receipt_path,
        outcome="wall_timeout",
        exit_code=125,
        expected_stdout_dropped=exp_out_drop,
        expected_stderr_dropped=exp_err_drop,
        expected_stdout_unresolved=exp_out_unres,
        expected_stderr_unresolved=exp_err_unres,
    )
    failures.extend(r_fail)
    return OracleResult(
        passed=not failures,
        checked=list(assertions),
        failures=failures,
        observed={
            "mode": mode,
            "rc": rc,
            "elapsed_s": round(elapsed_s, 4),
            "filled_len": filled_len,
            "payload_len": len(payload),
            "warning_len": len(warning),
            "dispatched_tag": dispatched_tag.decode("ascii", "replace") if dispatched_tag else None,
            "returned_seen": returned_seen,
            "receipt": r_data,
        },
    )


def evaluate_final_io_cell(
    *,
    fault: str,
    signalled: bool,
    rc: int,
    stderr: str,
    barrier_reached: bool,
    base_dir: Path,
    receipt_path: Path,
    lease_unlocked: bool | None,
    assertions: Sequence[str],
) -> OracleResult:
    failures: list[str] = []
    if rc != 23:
        failures.append(f"Expected rc=23, got {rc}; stderr={stderr!r}")
    if not barrier_reached:
        failures.append("Final I/O fault barrier was not reached")
    leftovers = list(base_dir.glob(".receipt.json.tmp.*"))
    if leftovers:
        failures.append(f"Leftover receipt temp files: {[p.name for p in leftovers]}")
    if not receipt_path.is_file():
        failures.append("Receipt file missing")
    else:
        mode = stat.S_IMODE(receipt_path.stat().st_mode)
        if mode != 0o400:
            failures.append(f"Receipt mode {oct(mode)} != 0o400")
        data = json.loads(receipt_path.read_text(encoding="utf-8"))
        if fault in ("fsync", "replace"):
            if data != {"previous": True}:
                failures.append(f"Expected previous receipt preserved, got {data!r}")
            if "receipt unavailable" not in stderr:
                failures.append(f"Missing 'receipt unavailable' in stderr: {stderr!r}")
        else:
            expected_cleanup = "cleanup_pending" if signalled else "owner_cleanup_needed"
            if (data.get("outcome"), data.get("exit_code")) != ("completed", 23):
                failures.append(f"Unexpected receipt outcome/exit_code: {data.get('outcome')}/{data.get('exit_code')}")
            if data.get("diagnostics", {}).get("forensics", {}).get("cleanup") != expected_cleanup:
                failures.append(f"Unexpected forensics cleanup: {data.get('diagnostics', {}).get('forensics')}")
            if f"cleanup={expected_cleanup}" not in stderr:
                failures.append(f"Missing 'cleanup={expected_cleanup}' in stderr: {stderr!r}")
            if fault == "lease" and not lease_unlocked:
                failures.append("Retained lease file was still locked or missing")
    return OracleResult(
        passed=not failures,
        checked=list(assertions),
        failures=failures,
        observed={"fault": fault, "signalled": signalled, "rc": rc, "barrier_reached": barrier_reached},
    )


def evaluate_receipt_revocation(
    *,
    rc: int,
    stderr: str,
    revoked_is_fifo: bool,
    rename_errno: int | None,
    receipt_path: Path,
    base_dir: Path,
    assertions: Sequence[str],
) -> OracleResult:
    failures: list[str] = []
    if rc != 23:
        failures.append(f"Expected rc=23, got {rc}; stderr={stderr!r}")
    if "receipt unavailable" not in stderr:
        failures.append(f"Missing 'receipt unavailable' in stderr: {stderr!r}")
    if not revoked_is_fifo:
        failures.append("renameat dir_fd was NOT revoked to a FIFO (dup2 revocation missing)")
    if rename_errno not in (errno.ENOTDIR, errno.ENOTSUP):
        failures.append(f"Expected ENOTDIR ({errno.ENOTDIR}) or ENOTSUP ({errno.ENOTSUP}), got {rename_errno!r}")
    if not receipt_path.is_file() or json.loads(receipt_path.read_text(encoding="utf-8")) != {"old": True}:
        failures.append("Existing receipt content was overwritten or lost")
    if not list(base_dir.glob(".receipt.json.tmp.*")):
        failures.append("Expected stalled temp receipt to remain when unlink is held")
    return OracleResult(
        passed=not failures,
        checked=list(assertions),
        failures=failures,
        observed={"rc": rc, "revoked_is_fifo": revoked_is_fifo, "rename_errno": rename_errno},
    )


def join_cargo_unit_results(
    cargo_events: Sequence[Mapping[str, Any]],
    cases_data: Mapping[str, Any],
) -> dict[str, Any]:
    """Join cargo test JSON events onto all 30 mandatory U cases by exact module::test ID."""
    del cases_data
    expected_specs = [
        (cid, f"{spec.rust_module}::{spec.rust_test_name}")
        for cid, spec in fixtures.RUST_UNIT_JOINS.items()
    ]
    allowed_symbols = frozenset(expected_symbol for _, expected_symbol in expected_specs)
    occurrences: dict[str, list[str]] = {}
    malformed_events: list[dict[str, Any]] = []
    nonterminal_count = 0

    if not isinstance(cargo_events, Sequence) or isinstance(cargo_events, (str, bytes, bytearray)):
        malformed_events.append({
            "index": None,
            "reason": "cargo_events_not_sequence",
            "type": type(cargo_events).__name__,
        })
        iter_events: Sequence[Any] = ()
    else:
        iter_events = cargo_events

    for idx, ev in enumerate(iter_events):
        if not isinstance(ev, Mapping):
            malformed_events.append({
                "index": idx,
                "reason": "event_not_mapping",
                "type": type(ev).__name__,
            })
            continue

        ev_type = ev.get("type")
        if ev_type == "suite":
            suite_ev = ev.get("event")
            if suite_ev in ("started", "ok"):
                nonterminal_count += 1
            else:
                malformed_events.append({
                    "index": idx,
                    "reason": "invalid_or_failed_suite_event",
                    "event": suite_ev,
                })
            continue

        if (
            ev_type is None
            and isinstance(ev.get("reason"), str)
            and "name" not in ev
            and "event" not in ev
            and "status" not in ev
        ):
            cargo_reason = ev["reason"]
            if cargo_reason in (
                "compiler-artifact",
                "compiler-message",
                "build-script-executed",
            ) or (cargo_reason == "build-finished" and ev.get("success") is not False):
                nonterminal_count += 1
            else:
                malformed_events.append({
                    "index": idx,
                    "reason": "invalid_or_failed_cargo_message",
                    "cargo_reason": cargo_reason,
                })
            continue

        if ev_type not in (None, "test"):
            malformed_events.append({
                "index": idx,
                "reason": "unsupported_event_type",
                "event_type": ev_type,
            })
            continue

        name = ev.get("name")
        if not isinstance(name, str) or not name or name != name.strip():
            malformed_events.append({
                "index": idx,
                "reason": "invalid_test_name",
                "name": name,
            })
            continue

        has_event = "event" in ev
        has_status = "status" in ev
        if not has_event and not has_status:
            malformed_events.append({
                "index": idx,
                "reason": "missing_test_event_status",
                "name": name,
            })
            continue
        if has_event and has_status and ev["event"] != ev["status"]:
            malformed_events.append({
                "index": idx,
                "reason": "conflicting_event_and_status",
                "name": name,
                "event": ev["event"],
                "status": ev["status"],
            })
            continue

        raw_status = ev["event"] if has_event else ev["status"]
        if raw_status == "started":
            nonterminal_count += 1
            continue
        if raw_status in ("ok", "failed", "ignored"):
            occurrences.setdefault(name, []).append(raw_status)
            if name not in allowed_symbols:
                malformed_events.append({
                    "index": idx,
                    "reason": "unexpected_terminal_test_event",
                    "name": name,
                    "status": raw_status,
                })
            continue

        malformed_events.append({
            "index": idx,
            "reason": "invalid_test_status",
            "name": name,
            "status": raw_status,
        })

    results: list[dict[str, Any]] = []
    passed = failed = blocked = 0
    for cid, expected_symbol in expected_specs:
        exact_statuses = list(occurrences.get(expected_symbol, ()))
        masquerading = sorted(
            k for k in occurrences
            if k != expected_symbol and k.endswith("::" + expected_symbol)
        )

        if masquerading:
            failed += 1
            results.append({
                "id": cid,
                "expected_symbol": expected_symbol,
                "occurrences": exact_statuses,
                "masquerading_symbols": masquerading,
                "verdict": "fail",
                "reason": "suffix_masquerading_symbol",
            })
            continue

        if not exact_statuses:
            blocked += 1
            results.append({
                "id": cid,
                "expected_symbol": expected_symbol,
                "occurrences": [],
                "verdict": "blocked",
                "reason": "missing_terminal_event",
            })
            continue

        if len(exact_statuses) > 1:
            failed += 1
            results.append({
                "id": cid,
                "symbol": expected_symbol,
                "expected_symbol": expected_symbol,
                "occurrences": exact_statuses,
                "verdict": "fail",
                "reason": "duplicate_terminal_events",
            })
            continue

        st = exact_statuses[0]
        if st == "ok":
            passed += 1
            verdict = "pass"
        elif st == "ignored":
            blocked += 1
            verdict = "blocked"
        else:
            failed += 1
            verdict = "fail"
        results.append({
            "id": cid,
            "symbol": expected_symbol,
            "status": st,
            "occurrences": exact_statuses,
            "verdict": verdict,
        })

    total = len(fixtures.RUST_UNIT_JOINS)
    malformed_count = len(malformed_events)
    valid = (malformed_count == 0 and failed == 0 and blocked == 0 and passed == total)
    if valid:
        join_status = "pass"
    elif malformed_count > 0:
        join_status = "invalid"
    elif failed > 0:
        join_status = "fail"
    else:
        join_status = "blocked"

    return {
        "status": join_status,
        "valid": valid,
        "total": total,
        "passed": passed,
        "failed": failed,
        "blocked": blocked,
        "nonterminal_count": nonterminal_count,
        "malformed_count": malformed_count,
        "malformed_events": malformed_events,
        "results": results,
    }
