#!/usr/bin/env python3
"""Self-checks and red negative oracle controls for Route A v2 conformance tooling.

Standard-library only. Runs strictly in isolated TemporaryDirectory scratch under
$TMPDIR without compiling Rust or running official benchmarks.
"""

from __future__ import annotations

import copy
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

CONFORMANCE_DIR = Path(__file__).resolve().parent
HEADLESS_DIR = CONFORMANCE_DIR.parent
if str(CONFORMANCE_DIR) not in sys.path:
    sys.path.insert(0, str(CONFORMANCE_DIR))

import fixtures
import oracles
import v2_audit
import v2_supplement as supp


def _make_valid_candidate_obj() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "manifest_profile": "route-a-v2",
        "exec_bin": "/opt/test/headless-exec",
        "run_bin": "/opt/test/headless-run",
        "hook_bin": "/opt/test/headless-hook",
        "fault_bin": "/opt/test/headless-exec-fault",
        "receipt_mode": "fd",
        "receipt_fd_flag": "--receipt-fd",
        "shared_pipe_arbiter": True,
        "qa10_contract": "stream_commit",
    }


def _make_valid_base_verify() -> dict[str, Any]:
    results = []
    for cid in v2_audit.EXPECTED_BASE_VERIFY_IDS:
        detail: dict[str, Any] = {"ok": True}
        if cid == "V07_caller_death_fate_sharing":
            detail = {"ready": True, "both_dead": True, "detect_and_reap_ms": 42.0, "receipt_exit_code": 129}
        elif cid == "V13_concurrent_spawn_stress_and_fd_leak":
            detail = {"passed_runs": 50, "failed_runs": 0, "elapsed_ms": 950.0, "leftover_leases": []}
        elif cid == "V14_forensics_capture_and_discard":
            detail = {
                "timeout_rc": 125,
                "timeout_ms": 1300.0,
                "captured_dirs": ["headless-forensics-1"],
                "mode_0700": True,
                "has_evidence": True,
                "bounds_ok": True,
                "completed_rc": 0,
                "completed_leftover": [],
            }
        elif cid == "V15_receipt_happy_path_and_negatives":
            detail = {
                "receipt_mode": "fd",
                "fd": {"ok": True, "rc": 0, "valid": True, "bytes": 180, "epipe_rc": 0, "epipe_ms": 12.0},
            }
        elif cid == "V16_qa10_vfs_stall_cancellation_physics":
            detail = {
                "qa10_contract": "stream_commit",
                "receipt_mode": "fd",
                "release_discrimination": {"ok": True, "rc": 0, "elapsed_ms": 15.0},
                "fd_full_pipe_stall": {"filled_bytes": 65536, "rc": 0, "caller_exit_ms": 50.0, "stderr": "warn"},
            }
        results.append({"id": cid, "status": "PASS", "passed": True, "advisory": False, "detail": detail})
    return {
        "schema_version": 1,
        "kind": "verify",
        "timestamp_utc": "2026-01-01T00:00:00Z",
        "host": {"platform": "test", "machine": "arm64", "python": "3.11"},
        "candidate": _make_valid_candidate_obj(),
        "executed_test_count": len(results),
        "passed_count": len(results),
        "failed_count": 0,
        "failed_ids": [],
        "results": results,
    }


def _make_paired_window(name: str, n: int, base_ms: float = 5.0) -> dict[str, Any]:
    samples = []
    totals = []
    for i in range(n):
        s_ms = 1.0 + i * 0.01
        w_ms = base_ms + i * 0.02
        tot = s_ms + w_ms
        totals.append(tot)
        samples.append({
            "index": i,
            "total": tot,
            "sub_stages": [s_ms, w_ms],
            "ru_maxrss_bytes": 2_000_000,
            "rc": 0,
        })
    p95 = supp.nearest_rank(totals, 0.95)
    return {
        "name": name,
        "expected_samples": n,
        "quantile": 0.95,
        "reported_quantile": p95,
        "summary": {
            "p50_ms": round(supp.nearest_rank(totals, 0.50), 4),
            "p95_ms": round(p95, 4),
            "max_ms": round(max(totals), 4),
            "max_ru_maxrss_bytes": 2_000_000,
        },
        "samples": samples,
    }


def _make_valid_base_bench() -> dict[str, Any]:
    wins = []
    for name in v2_audit.EXPECTED_BASE_BENCH_WINDOWS:
        n = 1 if name.endswith("_first") else (5 if name.startswith("B5_") else 30)
        wins.append(_make_paired_window(name, n))
    return {
        "schema_version": 1,
        "kind": "bench",
        "timestamp_utc": "2026-01-01T00:00:00Z",
        "host": {
            "platform": "test",
            "machine": "arm64",
            "ncpu": 8,
            "loadavg_before": [1.5, 1.4, 1.3],
            "loadavg_after": [1.6, 1.4, 1.3],
            "quiescence": "CLEAN",
        },
        "artifacts": {
            "exec_bin_bytes": 123456,
            "exec_bin_sha256": "a" * 64,
            "hook_bin_bytes": 123456,
            "hook_bin_sha256": "a" * 64,
            "lockfile_crate_count": 22,
            "rust_src_loc": 9500,
        },
        "windows": wins,
    }


def _make_valid_supp_verify() -> dict[str, Any]:
    results = [
        {
            "id": "V11b",
            "status": "PASS",
            "passed": True,
            "detail": {
                "resuming_shared_pipe": {
                    "ok": True,
                    "rc": 125,
                    "elapsed_ms": 510.0,
                    "term_witnessed": True,
                    "flags_intact": True,
                    "stream": {
                        "alert_complete_within_1024b": True,
                        "incomplete_delivery_warning_seen": True,
                        "leading_bulk_bytes": 512,
                    },
                    "receipt_ok": True,
                    "receipt_errors": [],
                },
                "never_read_v11_control": {"ok": True, "rc": 125, "elapsed_ms": 480.0, "flags_intact": True},
            },
        },
        {
            "id": "V15b",
            "status": "PASS",
            "passed": True,
            "detail": {
                "writable_pipe": {"ok": True, "rc": 0, "bytes": 190},
                "writable_socket": {"ok": True, "rc": 0, "bytes": 190},
                "full_and_epipe": {"ok": True},
                "readiness_stolen": {"ok": True, "flags_intact": True, "rival_steals": 12},
                "constrained_short_socket": {
                    "ok": True,
                    "after_prefill_bytes": 64,
                    "short_transfer_proven": True,
                    "caller_holder_not_shutdown": True,
                },
                "max_width_counters": {"ok": True, "frame_bytes": 240},
                "unsupported_live_fds": {
                    k: {"ok": True}
                    for k in ("regular_file", "device_devnull", "directory", "pipe_read_end", "dup_0", "dup_1", "dup_2")
                },
                "cli_usage_rc2": {
                    k: {"ok": True}
                    for k in ("fd_0", "fd_1", "fd_2", "fd_negative", "fd_alpha", "fd_overflow", "fd_unopened", "legacy_path_flag", "legacy_path_equals")
                },
            },
        },
        {
            "id": "V16_unconditional",
            "status": "PASS",
            "passed": True,
            "detail": {
                "release_ignores_injection": {"ok": True, "rc": 0, "elapsed_ms": 14.0},
                "release_full_pipe": {"ok": True, "rc": 0, "elapsed_ms": 30.0},
                "lease_stall_probe_cancelled": {
                    "ok": True,
                    "locked_stage_witnessed": True,
                    "rc": 143,
                    "after_term_ms": 25.0,
                    "total_until_exit_ms": 140.0,
                    "marker_exists_after_expiry": False,
                    "leftover_files": [],
                },
                "lease_stall_probe_uncancelled": {"ok": True, "rc": 0, "elapsed_ms": 1520.0, "run_count": 1, "leftover_files": []},
            },
        },
        {
            "id": "V19",
            "status": "PASS",
            "passed": True,
            "detail": {
                "separate_s_isreg": {"ok": True, "bytes": supp.V19_TOTAL_BYTES, "sha256_match": True, "eof_confirmed": True, "stdout_loss": 0},
                "dup_merged_s_isreg": {"ok": True, "bytes": supp.V19_TOTAL_BYTES, "sha256_match": True, "eof_confirmed": True, "stdout_loss": 0},
                "failed_write_s_isreg": {"ok": True, "live_stderr_timeout": True, "live_stderr_loss": True, "stdout_loss": 65536},
                "v10_stalled_stdout_live_stderr": {"ok": True, "live_stderr_timeout": True, "live_stderr_loss": True, "stdout_loss": 131072},
            },
        },
        {
            "id": "V20",
            "status": "PASS",
            "passed": True,
            "detail": {
                "term_resistant_grandchild_receipt_probe": {
                    "ok": True,
                    "rc": 125,
                    "external_observed_total_ms": 910.0,
                    "external_observed_post_group_exit_ms": 42.0,
                    "external_poll_caught_before_exit": True,
                    "timing_scope": "external_observed_cleanup_exit_not_internal_100ms_request_bound",
                    "gc_dead": True,
                    "pg_dead": True,
                    "probe_ok": True,
                    "receipt_ok": True,
                },
                "pre_g_caller_death_and_expected_ppid": {
                    "ok": True,
                    "mismatch_rc": 129,
                    "invalid_0_rc": 2,
                    "invalid_alpha_rc": 2,
                    "valid_stripped": True,
                    "pre_g_death_ok": True,
                    "pre_g_stage_locked_witnessed": True,
                    "pre_g_wrap_dead": True,
                    "pre_g_receipt_129": True,
                    "pre_g_wrapper_rc": None,
                    "pre_g_positive_129_proof": True,
                    "pre_g_ms": 180.5,
                    "fast_completion_recheck_129": True,
                },
                "rtk_25ms_eof_cutoff": {
                    "ok": True,
                    "rc_0": 0,
                    "rc_3": 0,
                    "held_eof_rc": 0,
                    "held_eof_ms": 32.5,
                    "descendant_started": True,
                    "descendant_dead": True,
                },
                "production_path_controls": {
                    "watched_event_ties": {"ok": True, "rc": 124},
                    "stale_identity_change": {
                        "ok": True,
                        "rc": 1,
                        "boot_id_valid": True,
                        "decoy_survived": True,
                        "zero_signal_to_decoy": True,
                        "lease_retained": True,
                        "unresolved_reason": "birth_mismatch",
                        "birth_mismatch_exercised": True,
                    },
                    "no_delivery_after_echild_reap": {"ok": True, "rc": 7},
                    "inherited_ignored_chld": {"ok": True, "rc": 42},
                    "sparse_high_fds": {"ok": True, "unleased_rc": 0, "leased_rc": 0},
                    "guard_refusal": {
                        "ok": True,
                        "clean_path_rc": 2,
                        "zero_timeout_rc": 2,
                        "fixture_fd_release_rc": 2,
                        "fixture_fd_fault_rc": 2,
                    },
                    "startup_quarantine_vs_explicit_reap": {
                        "ok": True,
                        "moved_to_0700_quarantine": True,
                        "startup1_rc": 0,
                        "startup2_rc": 0,
                        "explicit_reap_rc": 1,
                        "survivor_untouched": True,
                    },
                },
            },
        },
    ]
    return {
        "schema_version": supp.SUPPLEMENT_SCHEMA_VERSION,
        "supplement_version": supp.SUPPLEMENT_VERSION,
        "kind": "verify_supplement",
        "timestamp_utc": "2026-01-01T00:00:00Z",
        "host": {"platform": "test", "machine": "arm64", "python": "3.11"},
        "candidate": _make_valid_candidate_obj(),
        "executed_test_count": len(results),
        "passed_count": len(results),
        "failed_count": 0,
        "failed_ids": [],
        "results": results,
    }


def _make_valid_b4_timed_window(idx: int) -> dict[str, Any]:
    w_cf = _make_paired_window("B4_timed_control_first", 1, base_ms=6.0)
    w_cw = _make_paired_window("B4_timed_control_warm", 30, base_ms=5.0)
    w_ef = _make_paired_window("B4_timed_180_900_first", 1, base_ms=6.1)
    w_ew = _make_paired_window("B4_timed_180_900_warm", 30, base_ms=5.05)
    deltas = [round(w_ew["samples"][i]["total"] - w_cw["samples"][i]["total"], 6) for i in range(30)]
    return {
        "schema_version": supp.SUPPLEMENT_SCHEMA_VERSION,
        "supplement_version": supp.SUPPLEMENT_VERSION,
        "kind": "bench_b4_timed_window",
        "window_index": idx,
        "run_dir_basename": f"hx_b4_timed_w{idx}_unique",
        "timestamp_utc": "2026-01-01T00:00:00Z",
        "host": {
            "platform": "test",
            "machine": "arm64",
            "ncpu": 8,
            "loadavg_before": [1.0, 1.0, 1.0],
            "loadavg_after": [1.1, 1.0, 1.0],
            "quiescence": "CLEAN",
        },
        "artifacts": {"exec_bin_bytes": 100000, "exec_bin_sha256": "b" * 64},
        "probe_controls": {
            "control_zero_probe_starts_verified": True,
            "explicit_zero_probe_starts_verified": True,
            "control_probe_starts_on_true": 0,
            "explicit_probe_starts_on_true": 0,
            "control_leftover_leases": [],
            "explicit_leftover_leases": [],
            "positive_sleeper_probe_started": True,
            "positive_sleeper_rc": 125,
            "positive_sleeper_elapsed_ms": 640.0,
            "positive_sleeper_dirs": ["headless-forensics-pos"],
        },
        "paired_warm_delta_ms": {
            "method": "paired_sample_index_difference_not_marginal_quantile_subtraction",
            "p50_ms": round(supp.nearest_rank(deltas, 0.50), 4),
            "p95_ms": round(supp.nearest_rank(deltas, 0.95), 4),
            "min_ms": round(min(deltas), 4),
            "max_ms": round(max(deltas), 4),
            "raw_deltas": deltas,
        },
        "windows": [w_cf, w_cw, w_ef, w_ew],
    }


class V2ConformanceSelfTests(unittest.TestCase):
    def test_inventory_map_green_and_red_controls(self) -> None:
        map_path = CONFORMANCE_DIR / "v2_inventory_map.json"
        cases_path = CONFORMANCE_DIR / "cases.json"
        res = v2_audit.audit_inventory_map(map_path, cases_path, reference_dir=HEADLESS_DIR)
        self.assertTrue(res["ok"], f"Live inventory map failed: {res['errors']}")
        self.assertEqual(res["total_entries"], 126)

        # CLI check exits 0
        cp = subprocess.run(
            [sys.executable, "-B", str(CONFORMANCE_DIR / "v2_audit.py"), "inventory", "--reference", str(HEADLESS_DIR)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)

        orig = json.loads(map_path.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory(prefix="hx_inv_red_") as tmp:
            tdir = Path(tmp)
            # RED 1: Missing case (125/126)
            missing = copy.deepcopy(orig)
            missing["entries"].pop()
            mp = tdir / "missing.json"
            mp.write_text(json.dumps(missing), encoding="utf-8")
            r_miss = v2_audit.audit_inventory_map(mp, cases_path)
            self.assertFalse(r_miss["ok"])
            self.assertTrue(any("missing" in e.lower() for e in r_miss["errors"]))

            # RED 2: Duplicate case
            dup = copy.deepcopy(orig)
            dup["entries"].append(copy.deepcopy(dup["entries"][0]))
            dp = tdir / "dup.json"
            dp.write_text(json.dumps(dup), encoding="utf-8")
            r_dup = v2_audit.audit_inventory_map(dp, cases_path)
            self.assertFalse(r_dup["ok"])
            self.assertTrue(any("duplicate" in e.lower() for e in r_dup["errors"]))

            # RED 3: Wrong cases.json SHA-256 digest
            bad_dig = copy.deepcopy(orig)
            bad_dig["source_cases_sha256"] = "0" * 64
            bdp = tdir / "bad_digest.json"
            bdp.write_text(json.dumps(bad_dig), encoding="utf-8")
            r_bd = v2_audit.audit_inventory_map(bdp, cases_path)
            self.assertFalse(r_bd["ok"])
            self.assertTrue(any("sha256" in e.lower() for e in r_bd["errors"]))

            # RED 4: Silent skip (replaced_v2 with empty v2_targets)
            silent = copy.deepcopy(orig)
            for e in silent["entries"]:
                if e["disposition"] == "replaced_v2":
                    e["v2_targets"] = []
                    break
            sp = tdir / "silent.json"
            sp.write_text(json.dumps(silent), encoding="utf-8")
            r_sil = v2_audit.audit_inventory_map(sp, cases_path)
            self.assertFalse(r_sil["ok"])

    def test_product_manifest_template_and_negative_controls(self) -> None:
        tpl_path = CONFORMANCE_DIR / "product_manifest.template.json"
        tpl = supp.strict_loads(tpl_path.read_text(encoding="utf-8"))
        self.assertEqual(supp.validate_product_manifest(tpl, check_files=False), [])

        with tempfile.TemporaryDirectory(prefix="hx_manifest_") as tmp:
            tdir = Path(tmp)
            exec_b = tdir / "headless-exec"
            fault_b = tdir / "headless-exec-fault"
            exec_b.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fault_b.write_text("#!/bin/sh\n# fault build\nexit 0\n", encoding="utf-8")
            exec_b.chmod(0o755)
            fault_b.chmod(0o755)
            run_b = tdir / "headless-run"
            hook_b = tdir / "headless-hook"
            os.symlink("headless-exec", run_b)
            os.symlink("headless-exec", hook_b)

            manifest_out = tdir / "product-manifest.json"
            cp = subprocess.run(
                [
                    sys.executable, "-B", str(CONFORMANCE_DIR / "v2_supplement.py"), "manifest",
                    "--out", str(manifest_out),
                    "--exec-bin", str(exec_b),
                    "--run-bin", str(run_b),
                    "--hook-bin", str(hook_b),
                    "--fault-bin", str(fault_b),
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
            mat = json.loads(manifest_out.read_text(encoding="utf-8"))
            # Aliases must retain their alias path (not dereferenced to headless-exec)
            self.assertTrue(mat["run_bin"].endswith("headless-run"))
            self.assertTrue(mat["hook_bin"].endswith("headless-hook"))

            # RED: identical exec_bin and fault_bin SHA-256 rejected
            same_fault = tdir / "same-fault"
            same_fault.write_bytes(exec_b.read_bytes())
            same_fault.chmod(0o755)
            bad_m = dict(mat, fault_bin=str(same_fault))
            errs_same = supp.validate_product_manifest(bad_m, check_files=True)
            self.assertTrue(any("identical SHA-256" in e for e in errs_same))

            # RED (#14): non-symlink copy, absolute symlink, or wrong-target symlink for aliases rejected
            copy_run = tdir / "copy-run"
            copy_run.write_bytes(exec_b.read_bytes())
            copy_run.chmod(0o755)
            self.assertTrue(any("relative symlink" in e for e in supp.validate_product_manifest(dict(mat, run_bin=str(copy_run)), check_files=True)))

            abs_hook = tdir / "abs-hook"
            os.symlink(str(exec_b.resolve()), abs_hook)
            self.assertTrue(any("literal 'headless-exec'" in e for e in supp.validate_product_manifest(dict(mat, hook_bin=str(abs_hook)), check_files=True)))

            wrong_target = tdir / "wrong-hook"
            os.symlink("headless-exec-fault", wrong_target)
            self.assertTrue(any("literal 'headless-exec'" in e for e in supp.validate_product_manifest(dict(mat, hook_bin=str(wrong_target)), check_files=True)))

            # RED: wrong receipt_mode or shared_pipe_arbiter=false rejected
            self.assertTrue(supp.validate_product_manifest(dict(mat, receipt_mode="file"), check_files=False))
            self.assertTrue(supp.validate_product_manifest(dict(mat, shared_pipe_arbiter=False), check_files=False))
            self.assertTrue(supp.validate_product_manifest(dict(mat, qa10_contract="bounded_exit_first"), check_files=False))

            # GREEN + RED (#14): Sealing release + relative symlink aliases together preserves all 3 distinct entries
            seal_out = tdir / "bin-seal.json"
            seal_manifest = v2_audit.create_seal_manifest(
                tdir,
                ["headless-exec", "headless-run", "headless-hook"],
                out=seal_out,
            )
            self.assertEqual(len(seal_manifest["entries"]), 3)
            self.assertTrue(v2_audit.verify_seal_manifest(tdir, seal_out)["ok"])
            # Tamper alias symlink target -> RED
            run_b.unlink()
            os.symlink("headless-exec-fault", run_b)
            self.assertFalse(v2_audit.verify_seal_manifest(tdir, seal_out)["ok"])
            # Replace symlink with copied file -> RED
            run_b.unlink()
            run_b.write_bytes(exec_b.read_bytes())
            self.assertFalse(v2_audit.verify_seal_manifest(tdir, seal_out)["ok"])

    def test_receipt_frame_parser_boundaries_and_red_controls(self) -> None:
        good = b'{"schema_version":1,"outcome":"completed","exit_code":0,"stdout_dropped_bytes":0}\n'
        obj, errs = supp.parse_v2_receipt_frame(good)
        self.assertIsNotNone(obj)
        self.assertEqual(errs, [])

        # Exact 512 B boundary passes
        pad_len = 512 - len(b'{"schema_version":1,"outcome":"completed","exit_code":0,"p":""}\n')
        exact_512 = f'{{"schema_version":1,"outcome":"completed","exit_code":0,"p":"{"a"*pad_len}"}}\n'.encode("ascii")
        self.assertEqual(len(exact_512), 512)
        obj512, errs512 = supp.parse_v2_receipt_frame(exact_512)
        self.assertIsNotNone(obj512)
        self.assertEqual(errs512, [])

        # 1-line RED boundary mutant: 513 B fails
        over_513 = f'{{"schema_version":1,"outcome":"completed","exit_code":0,"p":"{"a"*(pad_len+1)}"}}\n'.encode("ascii")
        self.assertEqual(len(over_513), 513)
        _, errs513 = supp.parse_v2_receipt_frame(over_513)
        self.assertTrue(any("exceeds 512" in e for e in errs513))

        # RED controls: empty (missing receipt), missing LF, extra record, duplicate key, NaN, overflow 1e999, bool-as-int
        for label, payload in (
            ("missing_receipt", b""),
            ("missing_lf", b'{"schema_version":1,"outcome":"completed","exit_code":0}'),
            ("extra_record", good + good),
            ("duplicate_key", b'{"schema_version":1,"outcome":"completed","exit_code":0,"exit_code":1}\n'),
            ("nonfinite_nan", b'{"schema_version":1,"outcome":"completed","exit_code":0,"x":NaN}\n'),
            ("overflow_1e999", b'{"schema_version":1,"outcome":"completed","exit_code":0,"extra":1e999}\n'),
            ("nested_overflow_neg_1e999", b'{"schema_version":1,"outcome":"completed","exit_code":0,"nested":[{"x":-1e999}]}\n'),
            ("bool_exit_code", b'{"schema_version":1,"outcome":"completed","exit_code":false}\n'),
            ("bool_schema_ver", b'{"schema_version":true,"outcome":"completed","exit_code":0}\n'),
            ("wrong_schema_ver", b'{"schema_version":2,"outcome":"completed","exit_code":0}\n'),
        ):
            _, e = supp.parse_v2_receipt_frame(payload)
            self.assertTrue(bool(e), f"Expected RED failure for {label}")

        # RED (#11): nested exponent overflow rejected by strict_loads directly
        with self.assertRaises(supp.StrictJsonError):
            supp.strict_loads('{"outer": [{"extra": 1e999}]}')
        with self.assertRaises(supp.StrictJsonError):
            supp.strict_loads('{"outer": {"neg": -1e999}}')

        # RED (#13): absent accounting & absent eof MUST fail closed (None, never 0 or True)
        minimal_no_acct = {"schema_version": 1, "outcome": "completed", "exit_code": 0}
        self.assertIsNone(supp.extract_stdout_loss_bytes(minimal_no_acct))
        self.assertIsNone(supp.extract_eof_flags(minimal_no_acct))
        self.assertEqual(supp.extract_stdout_loss_bytes({"stdout_dropped_bytes": 0}), 0)
        self.assertEqual(supp.extract_eof_flags({"eof": [True, True]}), (True, True))

    def test_v11b_and_v19_pure_core_oracles_and_boundary_mutants(self) -> None:
        prefix = b"P" * 4096
        bulk_512 = b"B" * 512
        alert = b"[headless-exec] wall_timeout exit_code=125\n"
        inc_warn = b"[headless-exec] warning: incomplete output delivery (4096 bytes dropped)\n"
        ok, detail = supp.evaluate_v11b_stream(prefix + bulk_512 + alert + inc_warn + b"B" * 2000, 4096)
        self.assertTrue(ok, detail)

        # RED (#12): prefix PP + ONLY incomplete-delivery warning (no complete timeout alert) MUST FAIL
        ok_no_timeout, _ = supp.evaluate_v11b_stream(b"PP" + b"[headless-exec] warning: incomplete output delivery\n", 2)
        self.assertFalse(ok_no_timeout)

        # RED (#12): complete timeout alert WITHOUT incomplete-delivery warning MUST FAIL
        ok_no_warn, _ = supp.evaluate_v11b_stream(prefix + bulk_512 + alert, 4096)
        self.assertFalse(ok_no_warn)

        # RED boundary mutant 1: 513 B leading bulk exceeds 512 B chunk bound
        ok_513, _ = supp.evaluate_v11b_stream(prefix + b"B" * 513 + alert + inc_warn, 4096)
        self.assertFalse(ok_513)

        # RED boundary mutant 2: alert finishes at byte 1025 (1 byte past 1,024 B window)
        long_alert = b"[headless-exec] wall_timeout " + b"x" * (1025 - 512 - len(b"[headless-exec] wall_timeout \n")) + b"\n"
        self.assertEqual(len(bulk_512 + long_alert), 1025)
        ok_1025, _ = supp.evaluate_v11b_stream(prefix + bulk_512 + long_alert + inc_warn, 4096)
        self.assertFalse(ok_1025)

        # RED (#13): B4_timed start+discard probe-start canary catches mkdir+rmdir even with 0 leftover files
        with tempfile.TemporaryDirectory(prefix="hx_probe_canary_") as tmp:
            fdir = Path(tmp) / "fdir"
            fdir.mkdir(mode=0o700)
            time.sleep(0.01)
            m0 = fdir.stat().st_mtime_ns
            ok_zero, _ = supp.evaluate_zero_probe_starts(
                mtime_before_ns=m0,
                mtime_after_ns=fdir.stat().st_mtime_ns,
                leftover_entries=[],
                readonly_canary_rc=0,
                readonly_canary_stderr=b"",
            )
            self.assertTrue(ok_zero)
            # Simulate start+discard (creates staging dir then removes it) -> mtime_ns advances -> RED!
            sub = fdir / ".forensics-staging-1"
            sub.mkdir(mode=0o700)
            sub.rmdir()
            ok_after_discard, _ = supp.evaluate_zero_probe_starts(
                mtime_before_ns=m0,
                mtime_after_ns=fdir.stat().st_mtime_ns,
                leftover_entries=list(os.listdir(fdir)),
                readonly_canary_rc=0,
                readonly_canary_stderr=b"",
            )
            self.assertFalse(ok_after_discard)

        # V19 exact 33,554,432 B deterministic digest check
        total_b, digest = supp.compute_v19_expected_digest()
        self.assertEqual(total_b, 33_554_432)
        self.assertEqual(len(digest), 64)
        # Live stderr oracle requires both timeout AND loss warning
        self.assertEqual(supp.evaluate_live_stderr_timeout_and_loss(b"[headless-exec] wall_timeout; warning: 4096 bytes dropped\n"), (True, True))
        self.assertEqual(supp.evaluate_live_stderr_timeout_and_loss(b"[headless-exec] wall_timeout\n"), (True, False))
        self.assertEqual(supp.evaluate_live_stderr_timeout_and_loss(b"warning: 4096 bytes dropped\n"), (False, True))

    def test_full_v2_audit_green_and_red_negative_controls(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hx_audit_neg_") as tmp:
            tdir = Path(tmp)
            bv_p = tdir / "verify.json"
            bb_p = tdir / "bench.json"
            sv_p = tdir / "verify_supplement.json"
            w_paths = [tdir / f"b4_w{i}.json" for i in (1, 2, 3)]

            bv = _make_valid_base_verify()
            bb = _make_valid_base_bench()
            sv = _make_valid_supp_verify()
            bv_p.write_text(json.dumps(bv, indent=2), encoding="utf-8")
            bb_p.write_text(json.dumps(bb, indent=2), encoding="utf-8")
            sv_p.write_text(json.dumps(sv, indent=2), encoding="utf-8")
            for idx, wp in enumerate(w_paths, start=1):
                wp.write_text(json.dumps(_make_valid_b4_timed_window(idx), indent=2), encoding="utf-8")

            all_syms = sorted({s for syms in supp.REQUIRED_CAUSAL_RUST_UNIT_CONTROLS.values() for s in syms})
            cu_ok = tdir / "cargo_unit_ok.jsonl"
            cu_ok.write_text(
                "\n".join(json.dumps({"type": "test", "event": "ok", "name": s}) for s in all_syms) + "\n",
                encoding="utf-8",
            )

            seal_p = tdir / "seal.json"
            v2_audit.create_seal_manifest(
                tdir,
                [
                    "verify.json",
                    "bench.json",
                    "verify_supplement.json",
                    "b4_w1.json",
                    "b4_w2.json",
                    "b4_w3.json",
                    "cargo_unit_ok.jsonl",
                ],
                out=seal_p,
            )

            def _run_audit_cli(*extra_args: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    [sys.executable, "-B", str(CONFORMANCE_DIR / "v2_audit.py"), "audit", *extra_args],
                    capture_output=True, text=True, check=False,
                )

            combined_base_args = (
                "--map", str(CONFORMANCE_DIR / "v2_inventory_map.json"),
                "--cases", str(CONFORMANCE_DIR / "cases.json"),
                "--base-verify", str(bv_p),
                "--base-bench", str(bb_p),
                "--supp-verify", str(sv_p),
                "--b4-timed-window", str(w_paths[0]),
                "--b4-timed-window", str(w_paths[1]),
                "--b4-timed-window", str(w_paths[2]),
                "--seal-root", str(tdir),
                "--seal-manifest", str(seal_p),
            )

            # GREEN baseline: full combined qualification supplies executed Rust causal controls
            cp_ok = _run_audit_cli(*combined_base_args, "--cargo-unit-json", str(cu_ok))
            self.assertEqual(cp_ok.returncode, 0, cp_ok.stdout + cp_ok.stderr)
            self.assertTrue(json.loads(cp_ok.stdout)["ok"])

            # RED (#14): Full combined qualification WITHOUT --cargo-unit-json MUST FAIL CLOSED
            cp_no_cu = _run_audit_cli(*combined_base_args)
            self.assertNotEqual(cp_no_cu.returncode, 0)
            parsed_no_cu = json.loads(cp_no_cu.stdout)
            self.assertFalse(parsed_no_cu["ok"])
            self.assertFalse(parsed_no_cu["sections"]["cargo_unit_controls"]["ok"])

            # RED (#14): Combined qualification with missing, failed, or wrong-named causal control MUST FAIL
            cu_miss = tdir / "cargo_unit_miss.jsonl"
            cu_miss.write_text(
                "\n".join(json.dumps({"type": "test", "event": "ok", "name": s}) for s in all_syms[:-1]) + "\n",
                encoding="utf-8",
            )
            self.assertNotEqual(_run_audit_cli(*combined_base_args, "--cargo-unit-json", str(cu_miss)).returncode, 0)

            cu_fail = tdir / "cargo_unit_fail.jsonl"
            cu_fail.write_text(
                "\n".join(
                    json.dumps({"type": "test", "event": "failed" if idx == 0 else "ok", "name": s})
                    for idx, s in enumerate(all_syms)
                ) + "\n",
                encoding="utf-8",
            )
            self.assertNotEqual(_run_audit_cli(*combined_base_args, "--cargo-unit-json", str(cu_fail)).returncode, 0)

            cu_wrong_name = tdir / "cargo_unit_wrong_name.jsonl"
            cu_wrong_name.write_text(
                "\n".join(
                    json.dumps({
                        "type": "test",
                        "event": "ok",
                        "name": (
                            "probe::tests::oracle_c6_probe_cancel_races_and_timeout_redaction_modes"
                            if s == "probe::tests::staging_fsync_failure_blocks_publication"
                            else s
                        ),
                    })
                    for s in all_syms
                ) + "\n",
                encoding="utf-8",
            )
            self.assertNotEqual(_run_audit_cli(*combined_base_args, "--cargo-unit-json", str(cu_wrong_name)).returncode, 0)

            # RED 1: Missing test in base verify (17/18)
            bv_miss = copy.deepcopy(bv)
            bv_miss["results"].pop()
            p1 = tdir / "bv_miss.json"
            p1.write_text(json.dumps(bv_miss), encoding="utf-8")
            self.assertNotEqual(_run_audit_cli("--base-verify", str(p1)).returncode, 0)

            # RED 2: Duplicate test in base verify
            bv_dup = copy.deepcopy(bv)
            bv_dup["results"].append(copy.deepcopy(bv_dup["results"][0]))
            p2 = tdir / "bv_dup.json"
            p2.write_text(json.dumps(bv_dup), encoding="utf-8")
            self.assertNotEqual(_run_audit_cli("--base-verify", str(p2)).returncode, 0)

            # RED 3: Failed base case (simulates frozen harness.py returning exit 0 on failure)
            bv_fail = copy.deepcopy(bv)
            bv_fail["results"][3]["passed"] = False
            bv_fail["results"][3]["status"] = "FAIL"
            bv_fail["passed_count"] = 17
            bv_fail["failed_count"] = 1
            bv_fail["failed_ids"] = [bv_fail["results"][3]["id"]]
            p3 = tdir / "bv_fail.json"
            p3.write_text(json.dumps(bv_fail), encoding="utf-8")
            self.assertNotEqual(_run_audit_cli("--base-verify", str(p3)).returncode, 0)

            # RED 4: Vacuous V07 missing receipt proof (receipt_exit_code=None)
            bv_v07 = copy.deepcopy(bv)
            bv_v07["results"][6]["detail"]["receipt_exit_code"] = None
            p4 = tdir / "bv_v07_vacuous.json"
            p4.write_text(json.dumps(bv_v07), encoding="utf-8")
            self.assertNotEqual(_run_audit_cli("--base-verify", str(p4)).returncode, 0)

            # RED 5: Missing receipt in base V15 (fd.bytes=0 / valid=False)
            bv_v15 = copy.deepcopy(bv)
            bv_v15["results"][14]["detail"]["fd"]["valid"] = False
            bv_v15["results"][14]["detail"]["fd"]["bytes"] = 0
            p5 = tdir / "bv_v15_missing_rcpt.json"
            p5.write_text(json.dumps(bv_v15), encoding="utf-8")
            self.assertNotEqual(_run_audit_cli("--base-verify", str(p5)).returncode, 0)

            # RED 6: Duplicate JSON key in verify.json
            p6 = tdir / "bv_dup_key.json"
            p6.write_text('{"schema_version":1,"schema_version":1,"kind":"verify","results":[]}', encoding="utf-8")
            self.assertNotEqual(_run_audit_cli("--base-verify", str(p6)).returncode, 0)

            # RED 7: Missing test & missing receipt in supplement verify
            sv_miss = copy.deepcopy(sv)
            sv_miss["results"].pop()
            p7 = tdir / "sv_miss.json"
            p7.write_text(json.dumps(sv_miss), encoding="utf-8")
            self.assertNotEqual(_run_audit_cli("--supp-verify", str(p7)).returncode, 0)

            sv_norcpt = copy.deepcopy(sv)
            sv_norcpt["results"][0]["detail"]["resuming_shared_pipe"]["receipt_ok"] = False
            p8 = tdir / "sv_norcpt.json"
            p8.write_text(json.dumps(sv_norcpt), encoding="utf-8")
            self.assertNotEqual(_run_audit_cli("--supp-verify", str(p8)).returncode, 0)

            # RED 8: Base bench paired conservation drift > 1e-6 & DIRTY quiescence
            bb_drift = copy.deepcopy(bb)
            bb_drift["windows"][0]["samples"][0]["total"] += 0.01
            p9 = tdir / "bb_drift.json"
            p9.write_text(json.dumps(bb_drift), encoding="utf-8")
            self.assertNotEqual(_run_audit_cli("--base-bench", str(p9)).returncode, 0)

            # RED 9: B4_timed only 2 windows, or probe_starts_on_true > 0, or DIRTY window
            self.assertNotEqual(
                _run_audit_cli("--b4-timed-window", str(w_paths[0]), "--b4-timed-window", str(w_paths[1])).returncode,
                0,
            )
            bad_b4 = _make_valid_b4_timed_window(3)
            bad_b4["probe_controls"]["control_probe_starts_on_true"] = 1
            p10 = tdir / "b4_bad_probe.json"
            p10.write_text(json.dumps(bad_b4), encoding="utf-8")
            self.assertNotEqual(
                _run_audit_cli(
                    "--b4-timed-window", str(w_paths[0]),
                    "--b4-timed-window", str(w_paths[1]),
                    "--b4-timed-window", str(p10),
                ).returncode,
                0,
            )

            # RED 10: Wrong digest in SHA-256 seal manifest (tampered sealed file)
            bv_p.write_text(bv_p.read_text(encoding="utf-8") + " ", encoding="utf-8")
            cp_seal_red = _run_audit_cli("--seal-root", str(tdir), "--seal-manifest", str(seal_p))
            self.assertNotEqual(cp_seal_red.returncode, 0)
            self.assertIn("sha256", cp_seal_red.stdout.lower())

            # RED 11 (#14): JSON null in base verify, base bench, supp verify, seal, and 3x null B4_timed windows
            null_p = tdir / "null.json"
            null_p.write_text("null\n", encoding="utf-8")
            for flag in ("--base-verify", "--base-bench", "--supp-verify"):
                cp_null = _run_audit_cli(flag, str(null_p))
                self.assertNotEqual(cp_null.returncode, 0, f"Expected RED for {flag} null")
                parsed_null = json.loads(cp_null.stdout)
                self.assertFalse(parsed_null["ok"])

            cp_3null = _run_audit_cli(
                "--b4-timed-window", str(null_p),
                "--b4-timed-window", str(null_p),
                "--b4-timed-window", str(null_p),
            )
            self.assertNotEqual(cp_3null.returncode, 0)
            self.assertFalse(json.loads(cp_3null.stdout)["ok"])

            cp_seal_null = _run_audit_cli("--seal-root", str(tdir), "--seal-manifest", str(null_p))
            self.assertNotEqual(cp_seal_null.returncode, 0)
            self.assertFalse(json.loads(cp_seal_null.stdout)["ok"])

            # RED 12 (#14): Forged base bench with 1 sample on 30-sample series, index 7, or 1 substage
            bb_short = copy.deepcopy(bb)
            bb_short["windows"][1]["samples"] = [bb_short["windows"][1]["samples"][0]]
            bb_short["windows"][1]["expected_samples"] = 1
            bb_short["windows"][1]["reported_quantile"] = bb_short["windows"][1]["samples"][0]["total"]
            p_short = tdir / "bb_short.json"
            p_short.write_text(json.dumps(bb_short), encoding="utf-8")
            self.assertNotEqual(_run_audit_cli("--base-bench", str(p_short)).returncode, 0)

            bb_idx7 = copy.deepcopy(bb)
            bb_idx7["windows"][0]["samples"][0]["index"] = 7
            p_idx7 = tdir / "bb_idx7.json"
            p_idx7.write_text(json.dumps(bb_idx7), encoding="utf-8")
            self.assertNotEqual(_run_audit_cli("--base-bench", str(p_idx7)).returncode, 0)

            bb_1stage = copy.deepcopy(bb)
            bb_1stage["windows"][0]["samples"][0]["sub_stages"] = [bb_1stage["windows"][0]["samples"][0]["total"]]
            p_1stage = tdir / "bb_1stage.json"
            p_1stage.write_text(json.dumps(bb_1stage), encoding="utf-8")
            self.assertNotEqual(_run_audit_cli("--base-bench", str(p_1stage)).returncode, 0)

            # RED 13 (#11): Exponent overflow 1e999 inside base verify JSON rejected by CLI audit
            p_inf = tdir / "bv_1e999.json"
            p_inf.write_text('{"schema_version":1,"kind":"verify","extra":1e999,"results":[]}\n', encoding="utf-8")
            self.assertNotEqual(_run_audit_cli("--base-verify", str(p_inf)).returncode, 0)

            # RED 14 (#12 & #13): Strict supplement sub-oracle negatives
            # (a) V11b without TERM witness or without incomplete-delivery warning
            sv_noterm = copy.deepcopy(sv)
            sv_noterm["results"][0]["detail"]["resuming_shared_pipe"]["term_witnessed"] = False
            p_nt = tdir / "sv_noterm.json"
            p_nt.write_text(json.dumps(sv_noterm), encoding="utf-8")
            self.assertNotEqual(_run_audit_cli("--supp-verify", str(p_nt)).returncode, 0)

            sv_noinc = copy.deepcopy(sv)
            sv_noinc["results"][0]["detail"]["resuming_shared_pipe"]["stream"]["incomplete_delivery_warning_seen"] = False
            p_ni = tdir / "sv_noinc.json"
            p_ni.write_text(json.dumps(sv_noinc), encoding="utf-8")
            self.assertNotEqual(_run_audit_cli("--supp-verify", str(p_ni)).returncode, 0)

            # (b) V15b short socket with 0 bytes transferred
            sv_short0 = copy.deepcopy(sv)
            sv_short0["results"][1]["detail"]["constrained_short_socket"]["after_prefill_bytes"] = 0
            p_s0 = tdir / "sv_short0.json"
            p_s0.write_text(json.dumps(sv_short0), encoding="utf-8")
            self.assertNotEqual(_run_audit_cli("--supp-verify", str(p_s0)).returncode, 0)

            # (c) V19 missing EOF confirmation
            sv_noeof = copy.deepcopy(sv)
            sv_noeof["results"][3]["detail"]["separate_s_isreg"]["eof_confirmed"] = False
            p_ne = tdir / "sv_noeof.json"
            p_ne.write_text(json.dumps(sv_noeof), encoding="utf-8")
            self.assertNotEqual(_run_audit_cli("--supp-verify", str(p_ne)).returncode, 0)

            # (d) V20: external timing violation, absent pre-G 129/locked-staging proof, unstarted rtk descendant,
            # stale-identity decoy_survived=False / rc=0 / wrong unresolved_reason
            sv_ext = copy.deepcopy(sv)
            sv_ext["results"][4]["detail"]["term_resistant_grandchild_receipt_probe"]["external_observed_post_group_exit_ms"] = 900.0
            p_ext = tdir / "sv_ext.json"
            p_ext.write_text(json.dumps(sv_ext), encoding="utf-8")
            self.assertNotEqual(_run_audit_cli("--supp-verify", str(p_ext)).returncode, 0)

            # RED (#5): absent pre-G 129 proof (even when mismatch_rc==129 from another leg!) -> MUST FAIL
            sv_nopreg129 = copy.deepcopy(sv)
            sv_nopreg129["results"][4]["detail"]["pre_g_caller_death_and_expected_ppid"]["pre_g_receipt_129"] = False
            sv_nopreg129["results"][4]["detail"]["pre_g_caller_death_and_expected_ppid"]["pre_g_wrapper_rc"] = None
            p_np129 = tdir / "sv_nopreg129.json"
            p_np129.write_text(json.dumps(sv_nopreg129), encoding="utf-8")
            self.assertNotEqual(_run_audit_cli("--supp-verify", str(p_np129)).returncode, 0)

            # RED (#5): absent pre-G locked-staging witness -> MUST FAIL
            sv_nolock = copy.deepcopy(sv)
            sv_nolock["results"][4]["detail"]["pre_g_caller_death_and_expected_ppid"]["pre_g_stage_locked_witnessed"] = False
            p_nl = tdir / "sv_nolock.json"
            p_nl.write_text(json.dumps(sv_nolock), encoding="utf-8")
            self.assertNotEqual(_run_audit_cli("--supp-verify", str(p_nl)).returncode, 0)

            sv_nodesc = copy.deepcopy(sv)
            sv_nodesc["results"][4]["detail"]["rtk_25ms_eof_cutoff"]["descendant_started"] = False
            p_nd = tdir / "sv_nodesc.json"
            p_nd.write_text(json.dumps(sv_nodesc), encoding="utf-8")
            self.assertNotEqual(_run_audit_cli("--supp-verify", str(p_nd)).returncode, 0)

            # RED (#13): V20 stale_identity_change rejects decoy_survived=False, rc=0, rc=True (bool), or wrong reason
            for bad_label, patch in (
                ("decoy_dead", {"decoy_survived": False}),
                ("rc_zero", {"rc": 0}),
                ("rc_bool_true", {"rc": True}),
                ("wrong_reason", {"unresolved_reason": "missing_or_invalid_identity"}),
                ("signaled_decoy", {"zero_signal_to_decoy": False}),
                ("bad_boot", {"boot_id_valid": False}),
            ):
                sv_si = copy.deepcopy(sv)
                sv_si["results"][4]["detail"]["production_path_controls"]["stale_identity_change"].update(patch)
                p_si = tdir / f"sv_si_{bad_label}.json"
                p_si.write_text(json.dumps(sv_si), encoding="utf-8")
                self.assertNotEqual(
                    _run_audit_cli("--supp-verify", str(p_si)).returncode,
                    0,
                    f"Expected RED for stale_identity_change {bad_label}",
                )

            # Exercise v2_audit.main directly against full combined qualification inputs
            # (valid base verify/bench + 3 B4 windows + 23 green controls), mutating ONLY
            # results[4].detail (V20) for contradictory statuses/bounds, missing fields, and boundary controls.
            def _run_v20_combined_mutation(label: str, mutator) -> tuple[int, dict[str, Any]]:
                sv_mut = copy.deepcopy(sv)
                mutator(sv_mut["results"][4]["detail"])
                mut_path = tdir / f"sv_v20_{label}.json"
                mut_path.write_text(json.dumps(sv_mut), encoding="utf-8")
                mut_seal = tdir / f"seal_v20_{label}.json"
                bv_clean = tdir / "verify_clean_v20.json"
                bv_clean.write_text(json.dumps(bv, indent=2), encoding="utf-8")
                v2_audit.create_seal_manifest(
                    tdir,
                    [
                        "verify_clean_v20.json",
                        "bench.json",
                        mut_path.name,
                        "b4_w1.json",
                        "b4_w2.json",
                        "b4_w3.json",
                        "cargo_unit_ok.jsonl",
                    ],
                    out=mut_seal,
                )
                import io
                from contextlib import redirect_stdout

                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc_mut = v2_audit.main([
                        "audit",
                        "--map", str(CONFORMANCE_DIR / "v2_inventory_map.json"),
                        "--cases", str(CONFORMANCE_DIR / "cases.json"),
                        "--base-verify", str(bv_clean),
                        "--base-bench", str(bb_p),
                        "--supp-verify", str(mut_path),
                        "--b4-timed-window", str(w_paths[0]),
                        "--b4-timed-window", str(w_paths[1]),
                        "--b4-timed-window", str(w_paths[2]),
                        "--seal-root", str(tdir),
                        "--seal-manifest", str(mut_seal),
                        "--cargo-unit-json", str(cu_ok),
                    ])
                return rc_mut, json.loads(buf.getvalue())

            def _assert_v20_combined_mutation_red(label: str, mutator) -> None:
                rc_mut, parsed = _run_v20_combined_mutation(label, mutator)
                self.assertNotEqual(rc_mut, 0, f"Expected non-zero rc for V20 mutation {label}")
                self.assertFalse(parsed["ok"], f"Expected ok=False for V20 mutation {label}")
                self.assertTrue(bool(parsed["errors"]), f"Expected non-empty errors for V20 mutation {label}")

            def _assert_v20_combined_mutation_green(label: str, mutator) -> None:
                rc_mut, parsed = _run_v20_combined_mutation(label, mutator)
                self.assertEqual(rc_mut, 0, f"Expected rc=0 for valid V20 boundary {label}: {parsed}")
                self.assertTrue(parsed["ok"], f"Expected ok=True for valid V20 boundary {label}: {parsed}")
                self.assertEqual(parsed["errors"], [], f"Expected empty errors for valid V20 boundary {label}")

            _assert_v20_combined_mutation_red(
                "gc_rc_0",
                lambda d: d["term_resistant_grandchild_receipt_probe"].update({"rc": 0}),
            )
            _assert_v20_combined_mutation_red(
                "gc_rc_missing",
                lambda d: d["term_resistant_grandchild_receipt_probe"].pop("rc", None),
            )
            _assert_v20_combined_mutation_red(
                "gc_total_599ms",
                lambda d: d["term_resistant_grandchild_receipt_probe"].update({"external_observed_total_ms": 599}),
            )
            _assert_v20_combined_mutation_red(
                "preg_wrap_alive_and_1700ms",
                lambda d: d["pre_g_caller_death_and_expected_ppid"].update({"pre_g_wrap_dead": False, "pre_g_ms": 1700}),
            )
            _assert_v20_combined_mutation_red(
                "preg_ms_1400_only",
                lambda d: d["pre_g_caller_death_and_expected_ppid"].update({"pre_g_ms": 1400.0}),
            )
            _assert_v20_combined_mutation_red(
                "preg_ms_1300_01_only",
                lambda d: d["pre_g_caller_death_and_expected_ppid"].update({"pre_g_ms": 1300.01}),
            )
            _assert_v20_combined_mutation_green(
                "preg_ms_1299_only",
                lambda d: d["pre_g_caller_death_and_expected_ppid"].update({"pre_g_ms": 1299.0}),
            )
            _assert_v20_combined_mutation_green(
                "preg_ms_1300_0_rounded_only",
                lambda d: d["pre_g_caller_death_and_expected_ppid"].update({"pre_g_ms": 1300.0}),
            )
            _assert_v20_combined_mutation_red(
                "preg_ms_missing",
                lambda d: d["pre_g_caller_death_and_expected_ppid"].pop("pre_g_ms", None),
            )
            _assert_v20_combined_mutation_red(
                "stale_identity_rc_bool_true",
                lambda d: d["production_path_controls"]["stale_identity_change"].update({"rc": True}),
            )
            _assert_v20_combined_mutation_red(
                "rtk_rc0_bool_false",
                lambda d: d["rtk_25ms_eof_cutoff"].update({"rc_0": False}),
            )

            # Standalone causal Rust unit controls check
            self.assertEqual(_run_audit_cli("--cargo-unit-json", str(cu_ok)).returncode, 0)
            self.assertNotEqual(_run_audit_cli("--cargo-unit-json", str(cu_miss)).returncode, 0)
            self.assertNotEqual(_run_audit_cli("--cargo-unit-json", str(cu_fail)).returncode, 0)
            self.assertNotEqual(_run_audit_cli("--cargo-unit-json", str(cu_wrong_name)).returncode, 0)

    def test_preserved_cargo_unit_join_duplicate_and_masquerade_guards(self) -> None:
        cases_data = json.loads((CONFORMANCE_DIR / "cases.json").read_text(encoding="utf-8"))
        # Build clean complete pass stream for all 30 U joins
        clean_events = [
            {"type": "test", "event": "ok", "name": f"{spec.rust_module}::{spec.rust_test_name}"}
            for spec in fixtures.RUST_UNIT_JOINS.values()
        ]
        ok_res = oracles.join_cargo_unit_results(clean_events, cases_data)
        self.assertTrue(ok_res["valid"])

        # RED: duplicate terminal event rejected
        dup_res = oracles.join_cargo_unit_results(clean_events + [clean_events[0]], cases_data)
        self.assertFalse(dup_res["valid"])

        # RED: missing terminal event rejected
        miss_res = oracles.join_cargo_unit_results(clean_events[:-1], cases_data)
        self.assertFalse(miss_res["valid"])

    def test_nonblocking_socketpair_and_pipe_fill_helpers_never_hang(self) -> None:
        import fcntl
        import socket
        import time

        # Regression: Darwin AF_UNIX SOCK_STREAM ignores MSG_DONTWAIT on blocking sockets,
        # so prefill/drain helpers must use non-blocking FD mode with a bounded cap and restore
        # blocking state cleanly afterward.
        sr, sw = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            try:
                sw.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
                sr.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
                sw.setsockopt(socket.SOL_SOCKET, socket.SO_SNDLOWAT, 1)
            except OSError:
                pass
            t0 = time.monotonic()
            filled = supp.fill_socket_nonblocking(
                sw, fill_byte=b"S", chunk_size=1024, max_bytes=256 * 1024, restore_blocking=True
            )
            elapsed_fill = time.monotonic() - t0
            self.assertGreater(filled, 0)
            self.assertLessEqual(filled, 256 * 1024)
            self.assertLess(elapsed_fill, 1.0)
            self.assertFalse(bool(fcntl.fcntl(sw.fileno(), fcntl.F_GETFL) & os.O_NONBLOCK))

            # Bounded cap is honored even if socket buffer is larger than max_bytes
            t1 = time.monotonic()
            drained = supp.drain_socket_nonblocking(sr, chunk_size=4096, restore_blocking=True)
            elapsed_drain = time.monotonic() - t1
            self.assertEqual(len(drained), filled)
            self.assertEqual(drained, b"S" * filled)
            self.assertLess(elapsed_drain, 1.0)
            self.assertFalse(bool(fcntl.fcntl(sr.fileno(), fcntl.F_GETFL) & os.O_NONBLOCK))

            capped = supp.fill_socket_nonblocking(
                sw, fill_byte=b"Q", chunk_size=512, max_bytes=1024, restore_blocking=True
            )
            self.assertEqual(capped, 1024)
            self.assertEqual(supp.drain_socket_nonblocking(sr, chunk_size=4096), b"Q" * 1024)
        finally:
            sw.close()
            sr.close()

        # Pipe fill helper also terminates quickly and restores blocking mode
        r_fd, w_fd = os.pipe()
        try:
            # Regression: Darwin F_GETFL sets kernel-internal FWASWRITTEN (0x10000) on first write;
            # fd_status_flags must stay invariant across ordinary writes while still catching O_NONBLOCK mutations.
            fl_before_write = supp.fd_status_flags(w_fd)
            t2 = time.monotonic()
            p_filled = supp.fill_pipe_nonblocking(
                w_fd, fill_byte=b"P", chunk_size=4096, max_bytes=512 * 1024, restore_blocking=True
            )
            self.assertGreater(p_filled, 0)
            self.assertLess(time.monotonic() - t2, 1.0)
            self.assertEqual(supp.fd_status_flags(w_fd), fl_before_write)
            self.assertFalse(supp.fd_is_nonblock(w_fd))
            os.set_blocking(w_fd, False)
            self.assertNotEqual(supp.fd_status_flags(w_fd), fl_before_write)
            self.assertTrue(supp.fd_is_nonblock(w_fd))
            os.set_blocking(w_fd, True)
            self.assertEqual(supp.fd_status_flags(w_fd), fl_before_write)
        finally:
            os.close(w_fd)
            os.close(r_fd)

        # Static guard: v2_supplement.py must not invoke socket.MSG_DONTWAIT anywhere
        src = (CONFORMANCE_DIR / "v2_supplement.py").read_text(encoding="utf-8")
        self.assertNotIn("socket.MSG_DONTWAIT", src)


if __name__ == "__main__":
    unittest.main()
