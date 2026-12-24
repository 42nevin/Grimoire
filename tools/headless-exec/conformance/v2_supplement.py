#!/usr/bin/env python3
"""Separately versioned Route A v2 compulsory neutral supplement runner.

Standard-library only. Zero candidate-specific logic.
Preserves compatibility with the frozen base harness (18 cases V01-V18, 9 bench
windows B1-B5) while providing:
  - `manifest`: validate or materialize a v2 product manifest (`fd` / `--receipt-fd`
    / `stream_commit`, `shared_pipe_arbiter=true`, explicit aliases, separate fault image).
  - `verify`: run the 5 compulsory v2 verification additions (`V11b`, `V15b`,
    `V16_unconditional`, `V19`, `V20`) with decisive real-OS oracles and strict
    `<= 512 B` `\n`-framed receipt parsing.
  - `bench-b4-timed`: run the 3-window quiescent serial `B4_timed` protocol
    comparing matched no-explicit-timeout control vs explicit `180/900` on
    `/usr/bin/true` with private lease and dedicated drained/validated `--receipt-fd`.
"""

from __future__ import annotations

import argparse
import errno
import fcntl
import hashlib
import json
import math
import os
import platform
import select
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

SUPPLEMENT_SCHEMA_VERSION = 2
SUPPLEMENT_VERSION = "route-a-v2.1"

EXPECTED_SUPPLEMENT_VERIFY_IDS: tuple[str, ...] = (
    "V11b",
    "V15b",
    "V16_unconditional",
    "V19",
    "V20",
)

EXPECTED_B4_TIMED_WINDOW_SERIES: tuple[str, ...] = (
    "B4_timed_control_first",
    "B4_timed_control_warm",
    "B4_timed_180_900_first",
    "B4_timed_180_900_warm",
)

RECEIPT_MAX_BYTES = 512
V19_TOTAL_BYTES = 33_554_432
V19_CHUNK_SIZE = 65_536
V19_SENTINEL = b"V19_END_SENTINEL_33554432\n"

REQUIRED_CAUSAL_RUST_UNIT_CONTROLS: Mapping[str, tuple[str, ...]] = {
    "V14_staging_fsync": (
        "probe::tests::staging_fsync_failure_blocks_publication",
    ),
    "B4_timed_zero_probe_starts": (
        "probe::tests::b4_timed_zero_probe_starts_control",
    ),
    "leased_prep_fuse": (
        "lease::tests::delayed_pgid_readiness_past_100ms_succeeds_within_prep_budget",
        "lease::tests::prep_deadline_expiry_returns_distinct_prep_timeout_error",
        "supervisor::tests::leased_delayed_setup_within_prep_budget_succeeds",
        "supervisor::tests::leased_delayed_setup_past_prep_budget_expires_126_without_exec",
    ),
    "settlement_bulk_deadline_before_drain": (
        "sink::tests::arm_bulk_deadline_before_pipe_drain_blocks_late_unblock_second_chunk",
        "supervisor::tests::settlement_arms_bulk_deadline_before_pipe_drain",
    ),
    "V15b_readiness_stolen": (
        "receipt::tests::test_receipt_fd_concurrent_pipe_fill_after_pollout",
    ),
    "V15b_max_width_counters": (
        "receipt::tests::v15b_max_width_counters_fit_512b_and_identical_on_both_transports",
    ),
    "V19_stalled_s_isreg_backpressure": (
        "sink::tests::regular_file_backpressure_waker_and_error_wake_to_discard",
        "sink::tests::stalled_regular_file_backpressure_timeout_cutoff_and_truthful_freeze",
        "supervisor::tests::credit_aware_read_seam_pauses_only_full_lane",
        "supervisor::tests::stalled_regular_file_timeout_terms_before_release_and_freezes_truthfully",
    ),
    "V20_pre_g_caller_died": (
        "supervisor::tests::lease_abort_preserves_latched_caller_died_without_relabeling_or_exec",
    ),
    "V20_watched_event_ties": (
        "supervisor::tests::control_plane_precedence_and_due_before_read_credit",
    ),
    "V20_stale_identity_change": (
        "lease::tests::oracle_c3c_reap_stale_stops_on_empty_and_aborts_on_pid_reuse",
        "lease::tests::mid_grace_leader_loss_and_zombie_refuse_sigkill",
    ),
    "V20_no_delivery_after_echild_reap": (
        "supervisor::tests::register_failure_fails_closed_with_anchored_reap_and_grandchild_cleanup",
        "supervisor::tests::child_anchor_echild_prevents_signal_delivery_after_external_reap",
    ),
    "V20_s_relative_exit_bound": (
        "supervisor::tests::settlement_budget_enforces_s_relative_cutoff_and_exit_bound",
    ),
    "V20_thread_guard_refusal": (
        "os::tests::oracle_c7_unit_multithread_reject_and_linux_proc_parsers",
    ),
    "V20_rtk_25ms_eof_cutoff": (
        "hook::tests::rtk_held_eof_by_descendant_cuts_off_at_25ms_kills_pgid_and_fails_open",
    ),
}

PY = sys.executable
TRUE_BIN = shutil.which("true") or "/usr/bin/true"


# ---------------------------------------------------------------------------
# Strict JSON parsing, math, and SHA-256 helpers
# ---------------------------------------------------------------------------


class StrictJsonError(ValueError):
    """Raised on duplicate JSON object keys or non-finite numeric literals."""


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise StrictJsonError(f"duplicate JSON key: {key!r}")
        obj[key] = value
    return obj


def _reject_nonfinite(token: str) -> Any:
    raise StrictJsonError(f"non-finite JSON constant: {token!r}")


def _assert_no_nonfinite(value: Any, path: str = "$") -> None:
    """Recursively reject NaN/Inf floats (including exponent overflow like 1e999)."""
    if isinstance(value, float):
        if not math.isfinite(value):
            raise StrictJsonError(f"non-finite float at {path}: {value!r}")
        return
    if isinstance(value, dict):
        for k, v in value.items():
            _assert_no_nonfinite(v, f"{path}.{k}")
        return
    if isinstance(value, list):
        for idx, item in enumerate(value):
            _assert_no_nonfinite(item, f"{path}[{idx}]")


def strict_loads(raw_text: str) -> Any:
    parsed = json.loads(
        raw_text,
        object_pairs_hook=_reject_duplicate_keys,
        parse_constant=_reject_nonfinite,
    )
    _assert_no_nonfinite(parsed)
    return parsed


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def is_exact_int(val: Any) -> bool:
    return type(val) is int


def is_exact_nonneg_int(val: Any) -> bool:
    return type(val) is int and val >= 0


def is_finite_nonneg(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val) and val >= 0


def nearest_rank(values: Sequence[float], q: float) -> float:
    ordered = sorted(float(v) for v in values)
    idx = max(0, min(len(ordered) - 1, math.ceil(q * len(ordered)) - 1))
    return ordered[idx]


def atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".unfinished")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# Pure-core contract validators (strict receipt frame, manifest, V11b, V19)
# ---------------------------------------------------------------------------


def parse_v2_receipt_frame(raw: bytes) -> tuple[dict[str, Any] | None, list[str]]:
    """Validate one `--receipt-fd` frame: strict UTF-8, single JSON object + LF <= 512 B."""
    errors: list[str] = []
    if not raw:
        return None, ["empty receipt frame"]
    if len(raw) > RECEIPT_MAX_BYTES:
        errors.append(f"receipt frame length {len(raw)} exceeds {RECEIPT_MAX_BYTES} B limit")
    if not raw.endswith(b"\n"):
        errors.append("receipt frame missing trailing LF")
    lf_count = raw.count(b"\n")
    if lf_count != 1:
        errors.append(f"receipt frame must contain exactly one LF, got {lf_count}")

    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        return None, errors + [f"receipt frame invalid UTF-8: {exc}"]

    line = text[:-1] if text.endswith("\n") else text
    try:
        data = strict_loads(line)
    except (json.JSONDecodeError, StrictJsonError) as exc:
        return None, errors + [f"receipt frame invalid JSON: {exc}"]

    if not isinstance(data, dict):
        return None, errors + ["receipt frame root must be a JSON object"]

    if not is_exact_int(data.get("schema_version")) or data.get("schema_version") != 1:
        errors.append(f"schema_version must be exact int 1, got {data.get('schema_version')!r}")
    outcome = data.get("outcome")
    if not isinstance(outcome, str) or not outcome.strip():
        errors.append(f"outcome must be a non-empty string, got {outcome!r}")
    if not is_exact_int(data.get("exit_code")):
        errors.append(f"exit_code must be an exact int, got {data.get('exit_code')!r}")

    for counter_key in (
        "elapsed_ms",
        "stdout_bytes",
        "stderr_bytes",
        "stdout_dropped_bytes",
        "stderr_dropped_bytes",
        "stdout_unresolved_bytes",
        "stderr_unresolved_bytes",
    ):
        if counter_key in data and not is_exact_nonneg_int(data[counter_key]):
            errors.append(f"{counter_key} must be a non-negative int, got {data[counter_key]!r}")

    if "oa" in data:
        oa = data["oa"]
        if (
            not isinstance(oa, list)
            or len(oa) != 2
            or not all(
                isinstance(lane, list)
                and len(lane) >= 2
                and all(is_exact_nonneg_int(v) for v in lane)
                for lane in oa
            )
        ):
            errors.append(f"compact oa counters malformed: {oa!r}")

    if "eof" in data:
        eof_val = data["eof"]
        if (
            not isinstance(eof_val, list)
            or len(eof_val) != 2
            or not all(isinstance(flag, bool) for flag in eof_val)
        ):
            errors.append(f"eof must be a 2-element list of bools, got {eof_val!r}")

    return data, errors


def extract_stdout_loss_bytes(receipt: Mapping[str, Any]) -> int | None:
    """Extract total accounted stdout dropped/lost/in-flight bytes; fail closed (None) if absent."""
    found = False
    total = 0
    if is_exact_nonneg_int(receipt.get("stdout_dropped_bytes")):
        found = True
        total = max(total, int(receipt["stdout_dropped_bytes"]))
    oa = receipt.get("oa")
    if isinstance(oa, list) and len(oa) >= 1 and isinstance(oa[0], list) and len(oa[0]) >= 2:
        if all(is_exact_nonneg_int(v) for v in oa[0]):
            found = True
            total = max(total, sum(int(v) for v in oa[0]))
    out_acct = receipt.get("output_accounting")
    if isinstance(out_acct, Mapping):
        s_lane = out_acct.get("stdout")
        if isinstance(s_lane, Mapping):
            vals = [
                int(s_lane[k])
                for k in ("evicted_bytes", "discarded_bytes", "undrained_bytes", "in_flight_bytes")
                if is_exact_nonneg_int(s_lane.get(k))
            ]
            if vals:
                found = True
                total = max(total, sum(vals))
    return total if found else None


def extract_eof_flags(receipt: Mapping[str, Any]) -> tuple[bool, bool] | None:
    """Extract [stdout_eof, stderr_eof] from a v2 receipt frame; fail closed (None) if absent."""
    eof_val = receipt.get("eof")
    if (
        isinstance(eof_val, list)
        and len(eof_val) == 2
        and isinstance(eof_val[0], bool)
        and isinstance(eof_val[1], bool)
    ):
        return (eof_val[0], eof_val[1])
    return None


def _capture_host_boot_id() -> str:
    linux_boot = Path("/proc/sys/kernel/random/boot_id")
    if linux_boot.is_file():
        val = linux_boot.read_text(encoding="utf-8").strip()
        if val:
            return f"linux:{val}"
    if sys.platform == "darwin":
        sysctl = shutil.which("sysctl") or "/usr/sbin/sysctl"
        cp = subprocess.run([sysctl, "-n", "kern.bootsessionuuid"], capture_output=True, text=True, timeout=2.0)
        if cp.returncode == 0 and cp.stdout.strip():
            return f"darwin:{cp.stdout.strip()}"
    return "unknown-boot"


def evaluate_zero_probe_starts(
    *,
    mtime_before_ns: int,
    mtime_after_ns: int,
    leftover_entries: Sequence[str],
    readonly_canary_rc: int,
    readonly_canary_stderr: bytes,
) -> tuple[bool, dict[str, Any]]:
    """Verify zero probe starts on /usr/bin/true (catches start+discard via dir mtime & read-only canary)."""
    mtime_unchanged = mtime_after_ns == mtime_before_ns
    no_leftovers = len(leftover_entries) == 0
    canary_clean = readonly_canary_rc == 0 and readonly_canary_stderr == b""
    ok = mtime_unchanged and no_leftovers and canary_clean
    return ok, {
        "ok": ok,
        "dir_mtime_unchanged": mtime_unchanged,
        "mtime_before_ns": mtime_before_ns,
        "mtime_after_ns": mtime_after_ns,
        "leftover_count": len(leftover_entries),
        "readonly_canary_rc": readonly_canary_rc,
        "readonly_canary_stderr_bytes": len(readonly_canary_stderr),
    }


def validate_product_manifest(
    cand: Mapping[str, Any],
    *,
    check_files: bool = True,
) -> list[str]:
    """Validate Route A v2 product manifest (compatible with frozen harness.py + v2 supplement)."""
    errors: list[str] = []
    if not isinstance(cand, Mapping):
        return ["manifest root must be a JSON object"]

    required_keys = (
        "exec_bin",
        "run_bin",
        "hook_bin",
        "fault_bin",
        "receipt_mode",
        "receipt_fd_flag",
        "shared_pipe_arbiter",
        "qa10_contract",
    )
    for key in required_keys:
        if key not in cand:
            errors.append(f"manifest missing required key: {key}")

    if cand.get("receipt_mode") != "fd":
        errors.append(f"receipt_mode must be 'fd', got {cand.get('receipt_mode')!r}")
    if cand.get("receipt_fd_flag") != "--receipt-fd":
        errors.append(f"receipt_fd_flag must be '--receipt-fd', got {cand.get('receipt_fd_flag')!r}")
    if cand.get("shared_pipe_arbiter") is not True:
        errors.append(f"shared_pipe_arbiter must be boolean true, got {cand.get('shared_pipe_arbiter')!r}")
    if cand.get("qa10_contract") != "stream_commit":
        errors.append(f"qa10_contract must be 'stream_commit', got {cand.get('qa10_contract')!r}")

    for bin_key in ("exec_bin", "run_bin", "hook_bin", "fault_bin"):
        val = cand.get(bin_key)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"{bin_key} must be a non-empty path string")

    if check_files and not errors:
        exec_p = Path(str(cand["exec_bin"]))
        run_p = Path(str(cand["run_bin"]))
        hook_p = Path(str(cand["hook_bin"]))
        fault_p = Path(str(cand["fault_bin"]))
        for label, p in (
            ("exec_bin", exec_p),
            ("run_bin", run_p),
            ("hook_bin", hook_p),
            ("fault_bin", fault_p),
        ):
            if not p.exists():
                errors.append(f"{label} does not exist: {p}")
            elif not os.access(p, os.X_OK):
                errors.append(f"{label} is not executable: {p}")

        if exec_p.exists() and exec_p.is_symlink():
            errors.append(f"exec_bin must be a regular executable file, not a symlink: {exec_p}")
        if fault_p.exists() and fault_p.is_symlink():
            errors.append(f"fault_bin must be a regular executable file, not a symlink: {fault_p}")

        exec_stat = exec_p.stat() if exec_p.is_file() else None
        for label, alias_p in (("run_bin", run_p), ("hook_bin", hook_p)):
            if not alias_p.is_symlink():
                errors.append(f"{label} must be a literal relative symlink -> headless-exec: {alias_p}")
                continue
            raw_target = os.readlink(alias_p)
            if os.path.isabs(raw_target) or raw_target != "headless-exec":
                errors.append(f"{label} symlink target must be literal 'headless-exec', got {raw_target!r}")
            elif exec_stat is not None and alias_p.exists():
                alias_stat = alias_p.stat()
                if (alias_stat.st_dev, alias_stat.st_ino) != (exec_stat.st_dev, exec_stat.st_ino):
                    errors.append(f"{label} symlink does not resolve to exec_bin inode")

        if exec_p.is_file() and fault_p.is_file():
            exec_sha = sha256_file(exec_p)
            fault_sha = sha256_file(fault_p)
            if exec_sha == fault_sha:
                errors.append("exec_bin and fault_bin have identical SHA-256; fault image must be a separate build")
        if cand.get("cargo_lock") and not Path(str(cand["cargo_lock"])).is_file():
            errors.append(f"cargo_lock missing: {cand['cargo_lock']}")
        if cand.get("src_dir") and not Path(str(cand["src_dir"])).is_dir():
            errors.append(f"src_dir missing: {cand['src_dir']}")

    return errors


def load_product_manifest(path: Path, *, check_files: bool = True) -> dict[str, Any]:
    data = strict_loads(path.read_text(encoding="utf-8"))
    errors = validate_product_manifest(data, check_files=check_files)
    if errors:
        raise ValueError("invalid product manifest: " + "; ".join(errors))
    return data


def generate_v19_chunk(chunk_index: int, total_chunks: int, chunk_size: int = V19_CHUNK_SIZE) -> bytes:
    """Deterministic patterned chunk; final chunk ends with V19_SENTINEL."""
    header = f"V19:{chunk_index:04d}:".encode("ascii")
    fill_byte = bytes([65 + (chunk_index % 26)])  # 'A'..'Z'
    if chunk_index == total_chunks - 1:
        body_len = chunk_size - len(header) - len(V19_SENTINEL)
        return header + (fill_byte * body_len) + V19_SENTINEL
    body_len = chunk_size - len(header)
    return header + (fill_byte * body_len)


def compute_v19_expected_digest(
    total_bytes: int = V19_TOTAL_BYTES,
    chunk_size: int = V19_CHUNK_SIZE,
) -> tuple[int, str]:
    assert total_bytes % chunk_size == 0
    total_chunks = total_bytes // chunk_size
    h = hashlib.sha256()
    written = 0
    for idx in range(total_chunks):
        chunk = generate_v19_chunk(idx, total_chunks, chunk_size)
        h.update(chunk)
        written += len(chunk)
    return written, h.hexdigest()


def evaluate_v11b_stream(
    received: bytes,
    filled_len: int,
    *,
    prefix_byte: bytes = b"P",
    bulk_byte: bytes = b"B",
    max_window_bytes: int = 1024,
    max_leading_bulk_bytes: int = 512,
) -> tuple[bool, dict[str, Any]]:
    """Decisive pure-core oracle for V11b shared blocking pipe alert delivery.

    Requires BOTH:
      1. An actual complete newline-terminated timeout alert within the first 1,024 B
         after `filled_len` prefix, preceded by <= 512 B of expected bulk bytes.
      2. An incomplete-delivery / dropped-output warning in the post-prefix stream.
    """
    prefix_intact = len(received) >= filled_len and received[:filled_len] == (prefix_byte * filled_len)
    after_prefix = received[filled_len:] if prefix_intact else b""
    window = after_prefix[:max_window_bytes]

    # Count leading contiguous bulk bytes before any alert can begin.
    leading_bulk_run = 0
    while leading_bulk_run < len(window) and window[leading_bulk_run] == bulk_byte[0]:
        leading_bulk_run += 1

    def _is_timeout_alert_line(line: bytes) -> bool:
        low = line.lower()
        return any(
            tok in low
            for tok in (b"wall_timeout", b"wall timeout", b"timed out", b"exit_code=125", b"timeout")
        )

    # Locate the first complete newline-terminated TIMEOUT alert starting at/after leading_bulk_run.
    alert_start = -1
    alert_end = -1
    alert_line = b""
    cursor = leading_bulk_run
    while cursor < len(window):
        nl = window.find(b"\n", cursor)
        if nl == -1:
            break
        line = window[cursor : nl + 1]
        if _is_timeout_alert_line(line):
            alert_start = cursor
            alert_end = nl + 1
            alert_line = line
            break
        cursor = nl + 1

    if alert_start == -1:
        lower_win = window.lower()
        for marker in (b"wall_timeout", b"wall timeout", b"timed out", b"exit_code=125", b"timeout"):
            pos = lower_win.find(marker, leading_bulk_run)
            if pos != -1:
                # Walk back to start of non-bulk alert prefix (e.g. "[headless-exec] ")
                start_pos = pos
                while start_pos > leading_bulk_run and window[start_pos - 1] not in (ord("\n"), bulk_byte[0]):
                    start_pos -= 1
                nl = window.find(b"\n", pos)
                if nl != -1:
                    alert_start = start_pos
                    alert_end = nl + 1
                    alert_line = window[start_pos : nl + 1]
                    break

    alert_complete_in_1024 = (
        alert_start >= 0
        and alert_end <= max_window_bytes
        and alert_line.endswith(b"\n")
        and _is_timeout_alert_line(alert_line)
    )
    leading_bytes = window[:alert_start] if alert_start >= 0 else window
    leading_bulk_len = len(leading_bytes)
    leading_is_bounded = alert_complete_in_1024 and leading_bulk_len <= max_leading_bulk_bytes
    leading_only_expected_bulk = all(b == bulk_byte[0] for b in leading_bytes) if leading_bytes else True

    after_low = after_prefix.lower()
    has_incomplete_warning = any(
        tok in after_low
        for tok in (b"incomplete", b"dropped", b"discarded", b"evicted", b"undrained", b"lost")
    )

    passed = (
        prefix_intact
        and alert_complete_in_1024
        and leading_is_bounded
        and leading_only_expected_bulk
        and has_incomplete_warning
    )
    return passed, {
        "filled_len": filled_len,
        "received_len": len(received),
        "prefix_intact": prefix_intact,
        "after_prefix_len": len(after_prefix),
        "alert_complete_within_1024b": alert_complete_in_1024,
        "incomplete_delivery_warning_seen": has_incomplete_warning,
        "alert_start_offset": alert_start,
        "alert_end_offset": alert_end,
        "leading_bulk_bytes": leading_bulk_len,
        "leading_bulk_within_512b": leading_is_bounded,
        "leading_only_expected_bulk": leading_only_expected_bulk,
        "alert_line_preview": alert_line.decode("utf-8", "replace")[:200],
    }


def evaluate_live_stderr_timeout_and_loss(stderr_bytes: bytes) -> tuple[bool, bool]:
    """Check whether live stderr contains both a timeout notice and an incomplete/loss warning."""
    low = stderr_bytes.decode("utf-8", "replace").lower()
    has_timeout = any(tok in low for tok in ("wall_timeout", "wall timeout", "timeout", "exit_code=125"))
    has_loss = any(
        tok in low
        for tok in ("dropped", "incomplete", "discarded", "evicted", "lost", "truncated", "undrained", "output")
    ) and any(tok in low for tok in ("warn", "dropped", "incomplete", "discarded", "evicted", "lost", "undrained"))
    return has_timeout, has_loss


# ---------------------------------------------------------------------------
# OS process and pipe helpers
# ---------------------------------------------------------------------------


def base_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"),
        "LC_ALL": "C",
        "TZ": "UTC",
    }
    if extra:
        env.update(extra)
    return env


def pid_alive(pid: int) -> bool:
    if pid <= 1:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def pgid_alive(pgid: int) -> bool:
    if pgid <= 1:
        return False
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def wait_until(pred, timeout_s: float, step_s: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(step_s)
    return bool(pred())


def safe_kill_pid(pid: int) -> None:
    if pid <= 1:
        return
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass


def safe_kill_pgid(pgid: int) -> None:
    if pgid <= 1:
        return
    try:
        os.killpg(pgid, signal.SIGKILL)
    except OSError:
        pass


_POSIX_FD_STATUS_MASK: int = (
    getattr(os, "O_ACCMODE", 3)
    | os.O_NONBLOCK
    | os.O_APPEND
    | getattr(os, "O_SYNC", 0)
    | getattr(os, "O_DSYNC", 0)
    | getattr(os, "O_ASYNC", 0)
    | getattr(os, "O_NDELAY", 0)
)


def fd_status_flags(fd: int) -> int:
    """Return portable POSIX F_GETFL status flags, masking kernel-internal bits (e.g. Darwin FWASWRITTEN 0x10000)."""
    return fcntl.fcntl(fd, fcntl.F_GETFL) & _POSIX_FD_STATUS_MASK


def fd_is_nonblock(fd: int) -> bool:
    return bool(fd_status_flags(fd) & os.O_NONBLOCK)


def fill_pipe_nonblocking(
    fd: int,
    *,
    fill_byte: bytes = b"F",
    chunk_size: int = 4096,
    max_bytes: int = 4 * 1024 * 1024,
    restore_blocking: bool = True,
) -> int:
    """Fill a pipe write end using O_NONBLOCK with a bounded byte cap; never hangs."""
    if len(fill_byte) != 1 or chunk_size <= 0 or max_bytes <= 0:
        raise ValueError("invalid fill_pipe_nonblocking parameters")
    chunk = fill_byte * chunk_size
    total = 0
    max_iters = max(1, (max_bytes // chunk_size) + 64)
    os.set_blocking(fd, False)
    try:
        for _ in range(max_iters):
            if total >= max_bytes:
                break
            rem = min(chunk_size, max_bytes - total)
            try:
                n = os.write(fd, chunk if rem == chunk_size else chunk[:rem])
            except BlockingIOError:
                break
            if n <= 0:
                break
            total += n
    finally:
        if restore_blocking:
            os.set_blocking(fd, True)
    return total


def fill_socket_nonblocking(
    sock: socket.socket,
    *,
    fill_byte: bytes = b"S",
    chunk_size: int = 1024,
    max_bytes: int = 4 * 1024 * 1024,
    restore_blocking: bool = True,
) -> int:
    """Fill a stream socket using non-blocking FD mode (portable on Darwin/Linux; avoids MSG_DONTWAIT)."""
    if len(fill_byte) != 1 or chunk_size <= 0 or max_bytes <= 0:
        raise ValueError("invalid fill_socket_nonblocking parameters")
    chunk = fill_byte * chunk_size
    fd = sock.fileno()
    total = 0
    max_iters = max(1, (max_bytes // chunk_size) + 64)
    os.set_blocking(fd, False)
    try:
        for _ in range(max_iters):
            if total >= max_bytes:
                break
            rem = min(chunk_size, max_bytes - total)
            try:
                n = sock.send(chunk if rem == chunk_size else chunk[:rem])
            except BlockingIOError:
                break
            if n <= 0:
                break
            total += n
    finally:
        if restore_blocking:
            os.set_blocking(fd, True)
    return total


def drain_socket_nonblocking(
    sock: socket.socket,
    *,
    chunk_size: int = 4096,
    max_bytes: int = 4 * 1024 * 1024,
    restore_blocking: bool = True,
) -> bytes:
    """Drain all currently buffered bytes from a socket using non-blocking FD mode."""
    if chunk_size <= 0 or max_bytes <= 0:
        raise ValueError("invalid drain_socket_nonblocking parameters")
    fd = sock.fileno()
    out = bytearray()
    max_iters = max(1, (max_bytes // chunk_size) + 64)
    os.set_blocking(fd, False)
    try:
        for _ in range(max_iters):
            if len(out) >= max_bytes:
                break
            try:
                ch = sock.recv(min(chunk_size, max_bytes - len(out)))
            except BlockingIOError:
                break
            if not ch:
                break
            out.extend(ch)
    finally:
        if restore_blocking:
            os.set_blocking(fd, True)
    return bytes(out)


def drain_fd_all(fd: int, *, timeout_s: float = 3.0) -> bytes:
    """Drain an open pipe/socket FD to EOF within a bounded wall deadline."""
    chunks: list[bytes] = []
    os.set_blocking(fd, False)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
        except BlockingIOError:
            time.sleep(0.005)
        except OSError:
            break
    return b"".join(chunks)


def run_with_receipt_pipe(
    argv: Sequence[str],
    *,
    env: Mapping[str, str],
    receipt_fd_flag: str = "--receipt-fd",
    timeout_s: float = 15.0,
    stdout: Any = subprocess.PIPE,
    stderr: Any = subprocess.PIPE,
    extra_pass_fds: tuple[int, ...] = (),
) -> tuple[int, bytes, bytes, bytes, float]:
    """Run exec binary with a dedicated private os.pipe() for --receipt-fd."""
    r_fd, w_fd = os.pipe()
    os.set_inheritable(w_fd, True)
    # Insert --receipt-fd <w_fd> right before '--' if present.
    cmd = list(argv)
    if "--" in cmd:
        sep = cmd.index("--")
        cmd = cmd[:sep] + [receipt_fd_flag, str(w_fd)] + cmd[sep:]
    else:
        cmd.extend([receipt_fd_flag, str(w_fd)])

    t0 = time.perf_counter()
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=stdout,
        stderr=stderr,
        env=dict(env),
        pass_fds=(w_fd, *extra_pass_fds),
    )
    os.close(w_fd)

    rcpt_chunks: list[bytes] = []

    def _reader() -> None:
        try:
            while True:
                data = os.read(r_fd, 4096)
                if not data:
                    break
                rcpt_chunks.append(data)
        except OSError:
            pass
        finally:
            try:
                os.close(r_fd)
            except OSError:
                pass

    t_reader = threading.Thread(target=_reader, daemon=True)
    t_reader.start()
    try:
        out_b, err_b = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        proc.kill()
        out_b, err_b = proc.communicate(timeout=2.0)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        t_reader.join(timeout=1.0)
        return -999, out_b or b"", err_b or b"", b"".join(rcpt_chunks), elapsed_ms
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    t_reader.join(timeout=2.0)
    return proc.returncode, out_b or b"", err_b or b"", b"".join(rcpt_chunks), elapsed_ms


def run_simple(
    cmd: Sequence[str],
    *,
    env: Mapping[str, str],
    timeout_s: float = 15.0,
    stdin_data: bytes | None = None,
    pass_fds: tuple[int, ...] = (),
) -> tuple[int, bytes, bytes, float]:
    t0 = time.perf_counter()
    proc = subprocess.Popen(
        list(cmd),
        stdin=subprocess.PIPE if stdin_data is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=dict(env),
        pass_fds=pass_fds,
    )
    try:
        out, err = proc.communicate(input=stdin_data, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate(timeout=2.0)
        return -999, out or b"", err or b"", (time.perf_counter() - t0) * 1000.0
    return proc.returncode, out or b"", err or b"", (time.perf_counter() - t0) * 1000.0


def case_result(case_id: str, passed: bool, detail: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": case_id,
        "status": "PASS" if passed else "FAIL",
        "passed": bool(passed),
        "detail": detail,
    }


# ---------------------------------------------------------------------------
# Compulsory Verification Supplement Cases (V11b, V15b, V16_unconditional, V19, V20)
# ---------------------------------------------------------------------------


def _run_v11b(exec_bin: str, receipt_fd_flag: str, root: Path) -> dict[str, Any]:
    """V11b: Resuming shared blocking pipe alert within 1,024 B + never-read V11 control."""
    # Leg 1: Prefill shared pipe -> queue bulk -> resume continuous 4 KiB reads at child TERM
    r_sh, w_sh = os.pipe()
    os.set_blocking(w_sh, True)
    alias_fd = os.dup(w_sh)
    flags_initial = fd_status_flags(alias_fd)

    # Measure pipe capacity with known repeating prefix 'P'
    filled_len = fill_pipe_nonblocking(w_sh, fill_byte=b"P", chunk_size=4096, restore_blocking=True)
    flags_before = fd_status_flags(alias_fd)

    term_marker = root / "v11b_term.marker"
    child_code = (
        "import os, signal, sys, time\n"
        f"m = {str(term_marker)!r}\n"
        "def on_term(_sig, _frm):\n"
        "    with open(m, 'w') as fh:\n"
        "        fh.write(f'{time.monotonic():.6f}')\n"
        "    time.sleep(0.05)\n"
        "    os._exit(0)\n"
        "signal.signal(signal.SIGTERM, on_term)\n"
        "chunk = b'B' * 65536\n"
        "for _ in range(12):\n"
        "    try:\n"
        "        sys.stdout.buffer.write(chunk)\n"
        "        sys.stdout.buffer.flush()\n"
        "    except BrokenPipeError:\n"
        "        break\n"
        "time.sleep(10)\n"
    )

    r_rcpt, w_rcpt = os.pipe()
    os.set_inheritable(w_rcpt, True)
    t0 = time.perf_counter()
    proc = subprocess.Popen(
        [
            exec_bin,
            "--idle-timeout", "3.0",
            "--wall-timeout", "0.45",
            "--kill-grace", "0.25",
            receipt_fd_flag, str(w_rcpt),
            "--", PY, "-B", "-c", child_code,
        ],
        stdin=subprocess.DEVNULL,
        stdout=w_sh,
        stderr=w_sh,
        env=base_env(),
        pass_fds=(w_rcpt,),
    )
    os.close(w_rcpt)
    os.close(w_sh)

    time.sleep(0.15)
    flags_during = fd_status_flags(alias_fd)
    # Wait for child's actual SIGTERM handler marker (never count process exit alone as a TERM witness).
    wait_until(lambda: term_marker.exists() or proc.poll() is not None, 2.5, 0.005)
    term_witnessed = term_marker.exists()

    # Resume continuous bounded 4 KiB reads immediately at child TERM; close alias_fd once wrapper exits
    # so read-to-EOF can never hang on our own writer dup.
    received_chunks: list[bytes] = []
    os.set_blocking(r_sh, False)
    alias_closed = False
    flags_after = flags_during
    rc: int | None = None
    read_deadline = time.monotonic() + 3.0
    while time.monotonic() < read_deadline:
        if not alias_closed and proc.poll() is not None:
            rc = proc.returncode
            flags_after = fd_status_flags(alias_fd)
            os.close(alias_fd)
            alias_closed = True
        ready_r, _, _ = select.select([r_sh], [], [], 0.05)
        if not ready_r:
            if alias_closed:
                break
            continue
        try:
            chunk = os.read(r_sh, 4096)
        except BlockingIOError:
            continue
        if not chunk:
            break
        received_chunks.append(chunk)

    if rc is None:
        try:
            rc = proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            rc = proc.wait()
    if not alias_closed:
        flags_after = fd_status_flags(alias_fd)
        os.close(alias_fd)
        alias_closed = True
    # Drain any final buffered bytes up to true EOF within a bounded window.
    eof_deadline = time.monotonic() + 1.0
    while time.monotonic() < eof_deadline:
        ready_r, _, _ = select.select([r_sh], [], [], 0.02)
        if not ready_r:
            break
        try:
            chunk = os.read(r_sh, 4096)
        except BlockingIOError:
            continue
        if not chunk:
            break
        received_chunks.append(chunk)
    os.close(r_sh)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    rcpt_raw = drain_fd_all(r_rcpt, timeout_s=1.0)
    os.close(r_rcpt)
    rcpt_obj, rcpt_errs = parse_v2_receipt_frame(rcpt_raw)

    received = b"".join(received_chunks)
    stream_ok, stream_detail = evaluate_v11b_stream(received, filled_len, prefix_byte=b"P", bulk_byte=b"B")
    flags_intact = (
        not (flags_initial & os.O_NONBLOCK)
        and flags_before == flags_initial
        and flags_during == flags_initial
        and flags_after == flags_initial
    )
    leg_resume_ok = (
        rc == 125
        and elapsed_ms < 2000.0
        and term_witnessed
        and flags_intact
        and stream_ok
        and rcpt_obj is not None
        and not rcpt_errs
        and rcpt_obj.get("exit_code") == 125
    )

    # Leg 2: Never-read V11 control (shared blocking pipe stays completely unread until wrapper exits)
    r_nr, w_nr = os.pipe()
    os.set_blocking(w_nr, True)
    nr_alias = os.dup(w_nr)
    nr_flags_before = fd_status_flags(nr_alias)
    t_nr = time.perf_counter()
    p_nr = subprocess.Popen(
        [
            exec_bin,
            "--idle-timeout", "3.0",
            "--wall-timeout", "0.40",
            "--kill-grace", "0.20",
            "--", PY, "-B", "-c",
            "import sys, time\n"
            "c = b'Z' * 65536\n"
            "for _ in range(64):\n"
            "    try:\n"
            "        sys.stdout.buffer.write(c); sys.stdout.buffer.flush()\n"
            "    except BrokenPipeError:\n"
            "        break\n"
            "time.sleep(5)\n",
        ],
        stdin=subprocess.DEVNULL,
        stdout=w_nr,
        stderr=w_nr,
        env=base_env(),
    )
    os.close(w_nr)
    time.sleep(0.12)
    nr_flags_during = fd_status_flags(nr_alias)
    try:
        rc_nr = p_nr.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
        p_nr.kill()
        rc_nr = p_nr.wait()
    nr_ms = (time.perf_counter() - t_nr) * 1000.0
    nr_flags_after = fd_status_flags(nr_alias)
    os.close(nr_alias)
    os.close(r_nr)
    nr_flags_intact = (
        not (nr_flags_before & os.O_NONBLOCK)
        and nr_flags_during == nr_flags_before
        and nr_flags_after == nr_flags_before
    )
    leg_never_read_ok = rc_nr == 125 and nr_ms < 1800.0 and nr_flags_intact

    return case_result(
        "V11b",
        leg_resume_ok and leg_never_read_ok,
        {
            "resuming_shared_pipe": {
                "ok": leg_resume_ok,
                "rc": rc,
                "elapsed_ms": round(elapsed_ms, 2),
                "term_witnessed": term_witnessed,
                "flags_intact": flags_intact,
                "stream": stream_detail,
                "receipt_ok": rcpt_obj is not None and not rcpt_errs,
                "receipt_errors": rcpt_errs,
            },
            "never_read_v11_control": {
                "ok": leg_never_read_ok,
                "rc": rc_nr,
                "elapsed_ms": round(nr_ms, 2),
                "flags_intact": nr_flags_intact,
            },
        },
    )


def _run_v15b(exec_bin: str, receipt_fd_flag: str, root: Path) -> dict[str, Any]:
    """V15b: --receipt-fd FIFO/socket success, backpressure/edge cases, and full rejection matrix."""
    checks: dict[str, Any] = {}

    # 1. Writable pipe (S_IFIFO) success
    r_p, w_p = os.pipe()
    os.set_blocking(w_p, True)
    p_flags_before = fd_status_flags(w_p)
    os.set_inheritable(w_p, True)
    rc_p, _, err_p, ms_p = run_simple(
        [exec_bin, receipt_fd_flag, str(w_p), "--idle-timeout", "5", "--wall-timeout", "5", "--", TRUE_BIN],
        env=base_env(),
        pass_fds=(w_p,),
    )
    p_flags_after = fd_status_flags(w_p)
    os.close(w_p)
    raw_p = drain_fd_all(r_p, timeout_s=1.0)
    os.close(r_p)
    obj_p, errs_p = parse_v2_receipt_frame(raw_p)
    ok_pipe = (
        rc_p == 0
        and p_flags_before == p_flags_after
        and obj_p is not None
        and not errs_p
        and obj_p.get("outcome") == "completed"
        and obj_p.get("exit_code") == 0
    )
    checks["writable_pipe"] = {
        "ok": ok_pipe,
        "rc": rc_p,
        "bytes": len(raw_p),
        "flags_intact": p_flags_before == p_flags_after,
        "errors": errs_p,
    }

    # 2. Writable connected Unix socket (S_ISSOCK) success
    s_read, s_write = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    s_fd = s_write.fileno()
    os.set_blocking(s_fd, True)
    s_flags_before = fd_status_flags(s_fd)
    os.set_inheritable(s_fd, True)
    rc_s, _, err_s, ms_s = run_simple(
        [exec_bin, receipt_fd_flag, str(s_fd), "--idle-timeout", "5", "--wall-timeout", "5", "--", TRUE_BIN],
        env=base_env(),
        pass_fds=(s_fd,),
    )
    s_flags_after = fd_status_flags(s_fd)
    s_write.close()
    raw_s = drain_fd_all(s_read.fileno(), timeout_s=1.0)
    s_read.close()
    obj_s, errs_s = parse_v2_receipt_frame(raw_s)
    ok_sock = (
        rc_s == 0
        and s_flags_before == s_flags_after
        and obj_s is not None
        and not errs_s
        and obj_s.get("outcome") == "completed"
        and obj_s.get("exit_code") == 0
    )
    checks["writable_socket"] = {
        "ok": ok_sock,
        "rc": rc_s,
        "bytes": len(raw_s),
        "flags_intact": s_flags_before == s_flags_after,
        "errors": errs_s,
    }

    # 3. Full unread pipe (backpressure) + EPIPE (closed reader pipe & socket)
    r_full, w_full = os.pipe()
    fill_pipe_nonblocking(w_full, fill_byte=b"F", chunk_size=4096, restore_blocking=True)
    full_flags_before = fd_status_flags(w_full)
    os.set_inheritable(w_full, True)
    rc_full, _, err_full, ms_full = run_simple(
        [exec_bin, receipt_fd_flag, str(w_full), "--idle-timeout", "5", "--wall-timeout", "5", "--", TRUE_BIN],
        env=base_env(),
        pass_fds=(w_full,),
        timeout_s=4.0,
    )
    full_flags_after = fd_status_flags(w_full)
    os.close(w_full)
    os.close(r_full)
    ok_full = rc_full == 0 and ms_full < 1000.0 and full_flags_before == full_flags_after and bool(err_full.strip())

    r_ep, w_ep = os.pipe()
    os.close(r_ep)
    os.set_inheritable(w_ep, True)
    rc_ep, _, err_ep, ms_ep = run_simple(
        [exec_bin, receipt_fd_flag, str(w_ep), "--idle-timeout", "5", "--wall-timeout", "5", "--", TRUE_BIN],
        env=base_env(),
        pass_fds=(w_ep,),
        timeout_s=4.0,
    )
    os.close(w_ep)
    ok_epipe = rc_ep == 0 and ms_ep < 1000.0 and bool(err_ep.strip())
    checks["full_and_epipe"] = {
        "ok": ok_full and ok_epipe,
        "full_rc": rc_full,
        "full_ms": round(ms_full, 2),
        "full_flags_intact": full_flags_before == full_flags_after,
        "epipe_rc": rc_ep,
        "epipe_ms": round(ms_ep, 2),
    }

    # 4. Readiness stolen: rival writer steals readiness on a connected socketpair WITHOUT mutating
    # the shared OFD's O_NONBLOCK flag (paired with deterministic Rust unit control).
    # Prefill uses non-blocking mode and restores blocking before exec_bin starts; the rival thread
    # drains the separate read OFD non-blockingly and bounds sends with SO_SNDTIMEO (does not set
    # O_NONBLOCK on st_fd) + select readiness check, avoiding Darwin AF_UNIX MSG_DONTWAIT hangs.
    sr_st, sw_st = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sw_st.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
        sr_st.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        sw_st.setsockopt(socket.SOL_SOCKET, socket.SO_SNDLOWAT, 1)
    except OSError:
        pass
    st_fd = sw_st.fileno()
    fill_socket_nonblocking(sw_st, fill_byte=b"S", chunk_size=1024, restore_blocking=True)
    try:
        sw_st.setsockopt(socket.SOL_SOCKET, socket.SO_SNDTIMEO, struct.pack("ll", 0, 20000))
    except OSError:
        pass
    os.set_blocking(sr_st.fileno(), False)
    st_flags_before = fd_status_flags(st_fd)
    stop_rival = threading.Event()
    rival_steals = [0]

    def _steal_readiness() -> None:
        while not stop_rival.is_set():
            try:
                sr_st.recv(64)
            except OSError:
                pass
            try:
                _, wready, _ = select.select([], [sw_st], [], 0.0)
                if wready:
                    n = sw_st.send(b"S" * 128)
                    if n > 0:
                        rival_steals[0] += 1
            except OSError:
                pass
            time.sleep(0.001)

    rival_t = threading.Thread(target=_steal_readiness, daemon=True)
    rival_t.start()
    os.set_inheritable(st_fd, True)
    rc_st, _, err_st, ms_st = run_simple(
        [exec_bin, receipt_fd_flag, str(st_fd), "--idle-timeout", "5", "--wall-timeout", "5", "--", PY, "-B", "-c", "import time; time.sleep(0.05)"],
        env=base_env(),
        pass_fds=(st_fd,),
        timeout_s=4.0,
    )
    stop_rival.set()
    rival_t.join(timeout=1.0)
    st_flags_after = fd_status_flags(st_fd)
    sw_st.close()
    sr_st.close()
    st_flags_intact = (not (st_flags_before & os.O_NONBLOCK)) and (st_flags_before == st_flags_after)
    ok_stolen = rc_st == 0 and ms_st < 1500.0 and st_flags_intact and rival_steals[0] > 0
    checks["readiness_stolen"] = {
        "ok": ok_stolen,
        "rc": rc_st,
        "elapsed_ms": round(ms_st, 2),
        "flags_intact": st_flags_intact,
        "rival_steals": rival_steals[0],
        "causal_rust_controls": list(REQUIRED_CAUSAL_RUST_UNIT_CONTROLS["V15b_readiness_stolen"]),
    }

    # 5. Constrained short socket without LF + verify no shutdown() breaking caller-held dup
    sr_c, sw_c = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sw_c.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
        sr_c.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        sw_c.setsockopt(socket.SOL_SOCKET, socket.SO_SNDLOWAT, 1)
    except OSError:
        pass
    sw_fd = sw_c.fileno()
    prefill_len = fill_socket_nonblocking(sw_c, fill_byte=b"Q", chunk_size=1024, restore_blocking=True)
    sw_flags_before = fd_status_flags(sw_fd)
    # Drain strictly 64 bytes (< minimal v2 JSON frame, >= SO_SNDLOWAT=1) so receipt emission performs
    # a genuine short non-LF partial write rather than writing 0 bytes.
    drained_room = len(sr_c.recv(64))
    prefill_remaining = prefill_len - drained_room
    os.set_inheritable(sw_fd, True)
    rc_short, _, err_short, ms_short = run_simple(
        [exec_bin, receipt_fd_flag, str(sw_fd), "--idle-timeout", "5", "--wall-timeout", "5", "--", TRUE_BIN],
        env=base_env(),
        pass_fds=(sw_fd,),
        timeout_s=4.0,
    )
    sw_flags_after = fd_status_flags(sw_fd)
    # Drain everything currently in socket so caller's held sw_c can write a post-exit sentinel
    got_before_sentinel = drain_socket_nonblocking(sr_c, chunk_size=4096, restore_blocking=True)
    after_prefill = bytes(got_before_sentinel[prefill_remaining:])
    short_frame_obj, short_frame_errs = parse_v2_receipt_frame(after_prefill)
    # Caller's held socket end must NOT have been shutdown(SHUT_WR) by the wrapper!
    sentinel_ok = False
    try:
        os.write(sw_fd, b"CALLER_ALIVE\n")
        sr_c.settimeout(1.0)
        tail = sr_c.recv(64)
        sentinel_ok = b"CALLER_ALIVE\n" in tail
    except OSError:
        sentinel_ok = False
    sw_c.close()
    sr_c.close()
    # Require an actual short non-LF transfer (>0 bytes, <512 B, no LF, rejected by frame parser, stderr warned).
    short_transfer_proven = (
        0 < len(after_prefill) < RECEIPT_MAX_BYTES
        and b"\n" not in after_prefill
        and (short_frame_obj is None or bool(short_frame_errs))
        and bool(err_short.strip())
    )
    ok_short_sock = (
        rc_short == 0
        and ms_short < 1500.0
        and sw_flags_before == sw_flags_after
        and short_transfer_proven
        and sentinel_ok
    )
    checks["constrained_short_socket"] = {
        "ok": ok_short_sock,
        "rc": rc_short,
        "elapsed_ms": round(ms_short, 2),
        "after_prefill_bytes": len(after_prefill),
        "short_transfer_proven": short_transfer_proven,
        "caller_holder_not_shutdown": sentinel_ok,
        "flags_intact": sw_flags_before == sw_flags_after,
    }

    # 6. Max-width counters (timeout + heavy dropped burst still fits strictly <= 512 B)
    r_out, w_out = os.pipe()
    os.set_blocking(w_out, True)
    rc_mw, _, err_mw, raw_mw, ms_mw = run_with_receipt_pipe(
        [
            exec_bin,
            "--idle-timeout", "3.0",
            "--wall-timeout", "0.35",
            "--kill-grace", "0.15",
            "--forensics", "off",
            "--", PY, "-B", "-c",
            "import sys, time\n"
            "c = b'M' * 65536\n"
            "for _ in range(128):\n"
            "    try:\n"
            "        sys.stdout.buffer.write(c); sys.stdout.buffer.flush()\n"
            "    except BrokenPipeError:\n"
            "        break\n"
            "time.sleep(5)\n",
        ],
        env=base_env(),
        receipt_fd_flag=receipt_fd_flag,
        stdout=w_out,
        stderr=subprocess.PIPE,
        timeout_s=5.0,
    )
    os.close(w_out)
    os.close(r_out)
    obj_mw, errs_mw = parse_v2_receipt_frame(raw_mw)
    mw_loss = extract_stdout_loss_bytes(obj_mw) if obj_mw is not None else None
    ok_max_width = (
        rc_mw == 125
        and obj_mw is not None
        and not errs_mw
        and len(raw_mw) <= RECEIPT_MAX_BYTES
        and obj_mw.get("outcome") == "wall_timeout"
        and obj_mw.get("exit_code") == 125
        and mw_loss is not None
        and mw_loss > 0
    )
    checks["max_width_counters"] = {
        "ok": ok_max_width,
        "rc": rc_mw,
        "frame_bytes": len(raw_mw),
        "stdout_loss_bytes": mw_loss,
        "errors": errs_mw,
        "causal_rust_controls": list(REQUIRED_CAUSAL_RUST_UNIT_CONTROLS["V15b_max_width_counters"]),
    }

    # 7. Live unsupported FD rejection matrix (zero receipt bytes, zero content/offset/flag changes, rc == 0)
    rej_live: dict[str, Any] = {}

    # 7a. Regular file (offset and contents unchanged)
    reg_file = root / "v15b_regular.txt"
    reg_initial = b"INITIAL_CONTENT_1234567890"
    reg_file.write_bytes(reg_initial)
    reg_fd = os.open(reg_file, os.O_RDWR)
    os.lseek(reg_fd, 7, os.SEEK_SET)
    reg_flags_before = fd_status_flags(reg_fd)
    os.set_inheritable(reg_fd, True)
    rc_reg, _, err_reg, _ = run_simple(
        [exec_bin, receipt_fd_flag, str(reg_fd), "--idle-timeout", "5", "--wall-timeout", "5", "--", TRUE_BIN],
        env=base_env(),
        pass_fds=(reg_fd,),
    )
    reg_offset_after = os.lseek(reg_fd, 0, os.SEEK_CUR)
    reg_flags_after = fd_status_flags(reg_fd)
    os.close(reg_fd)
    reg_after = reg_file.read_bytes()
    rej_live["regular_file"] = {
        "ok": rc_reg == 0 and reg_after == reg_initial and reg_offset_after == 7 and reg_flags_before == reg_flags_after and bool(err_reg.strip()),
        "rc": rc_reg,
        "contents_unchanged": reg_after == reg_initial,
        "offset_after": reg_offset_after,
        "flags_intact": reg_flags_before == reg_flags_after,
    }

    # 7b. Character device (/dev/null)
    dev_fd = os.open("/dev/null", os.O_RDWR)
    dev_flags_before = fd_status_flags(dev_fd)
    os.set_inheritable(dev_fd, True)
    rc_dev, _, err_dev, _ = run_simple(
        [exec_bin, receipt_fd_flag, str(dev_fd), "--idle-timeout", "5", "--wall-timeout", "5", "--", TRUE_BIN],
        env=base_env(),
        pass_fds=(dev_fd,),
    )
    dev_flags_after = fd_status_flags(dev_fd)
    os.close(dev_fd)
    rej_live["device_devnull"] = {
        "ok": rc_dev == 0 and dev_flags_before == dev_flags_after and bool(err_dev.strip()),
        "rc": rc_dev,
        "flags_intact": dev_flags_before == dev_flags_after,
    }

    # 7c. Directory
    dir_p = root / "v15b_dir"
    dir_p.mkdir(mode=0o700)
    dir_fd = os.open(dir_p, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    dir_flags_before = fd_status_flags(dir_fd)
    os.set_inheritable(dir_fd, True)
    rc_dir, _, err_dir, _ = run_simple(
        [exec_bin, receipt_fd_flag, str(dir_fd), "--idle-timeout", "5", "--wall-timeout", "5", "--", TRUE_BIN],
        env=base_env(),
        pass_fds=(dir_fd,),
    )
    dir_flags_after = fd_status_flags(dir_fd)
    os.close(dir_fd)
    rej_live["directory"] = {
        "ok": rc_dir == 0 and dir_flags_before == dir_flags_after and bool(err_dir.strip()),
        "rc": rc_dir,
        "flags_intact": dir_flags_before == dir_flags_after,
    }

    # 7d. Read end of pipe
    r_ro, w_ro = os.pipe()
    ro_flags_before = fd_status_flags(r_ro)
    os.set_inheritable(r_ro, True)
    rc_ro, _, err_ro, _ = run_simple(
        [exec_bin, receipt_fd_flag, str(r_ro), "--idle-timeout", "5", "--wall-timeout", "5", "--", TRUE_BIN],
        env=base_env(),
        pass_fds=(r_ro,),
    )
    ro_flags_after = fd_status_flags(r_ro)
    os.close(r_ro)
    os.close(w_ro)
    rej_live["pipe_read_end"] = {
        "ok": rc_ro == 0 and ro_flags_before == ro_flags_after and bool(err_ro.strip()),
        "rc": rc_ro,
        "flags_intact": ro_flags_before == ro_flags_after,
    }

    # 7e. dup(0), dup(1), dup(2) stdio aliases
    for stdio_label, stdio_idx in (("dup_0", 0), ("dup_1", 1), ("dup_2", 2)):
        r_io, w_io = os.pipe()
        if stdio_idx == 0:
            # stdin alias: pass r_io as stdin and dup(r_io) as receipt_fd
            alias = os.dup(r_io)
            alias_flags_before = fd_status_flags(alias)
            os.set_inheritable(alias, True)
            p_al = subprocess.Popen(
                [exec_bin, receipt_fd_flag, str(alias), "--idle-timeout", "5", "--wall-timeout", "5", "--", TRUE_BIN],
                stdin=r_io,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=base_env(),
                pass_fds=(alias,),
            )
            out_al, err_al = p_al.communicate(timeout=4.0)
            rc_al = p_al.returncode
            alias_flags_after = fd_status_flags(alias)
            os.close(alias)
            os.close(r_io)
            os.close(w_io)
            no_receipt_leak = b'"schema_version"' not in out_al and b'"schema_version"' not in err_al
        else:
            # stdout or stderr alias: pass w_io as stdout/stderr and dup(w_io) as receipt_fd
            alias = os.dup(w_io)
            alias_flags_before = fd_status_flags(alias)
            os.set_inheritable(alias, True)
            p_al = subprocess.Popen(
                [exec_bin, receipt_fd_flag, str(alias), "--idle-timeout", "5", "--wall-timeout", "5", "--", TRUE_BIN],
                stdin=subprocess.DEVNULL,
                stdout=w_io if stdio_idx == 1 else subprocess.PIPE,
                stderr=w_io if stdio_idx == 2 else subprocess.PIPE,
                env=base_env(),
                pass_fds=(alias,),
            )
            os.close(w_io)
            out_al, err_al = p_al.communicate(timeout=4.0)
            rc_al = p_al.returncode
            alias_flags_after = fd_status_flags(alias)
            os.close(alias)
            pipe_captured = drain_fd_all(r_io, timeout_s=1.0)
            os.close(r_io)
            if stdio_idx == 1:
                out_al = pipe_captured
            else:
                err_al = pipe_captured
            no_receipt_leak = b'"schema_version"' not in out_al and b'"schema_version"' not in err_al
        rej_live[stdio_label] = {
            "ok": rc_al == 0 and no_receipt_leak and alias_flags_before == alias_flags_after and bool((err_al or b"").strip()),
            "rc": rc_al,
            "no_receipt_leak": no_receipt_leak,
            "flags_intact": alias_flags_before == alias_flags_after,
        }

    checks["unsupported_live_fds"] = rej_live

    # 8. CLI usage rejection matrix -> rc == 2 and zero workload execution
    marker = root / "v15b_must_not_run.marker"
    mk_cmd = [PY, "-B", "-c", f"open({str(marker)!r}, 'w').write('ran')"]
    unopened_fd = 59
    for candidate_fd in range(40, 120):
        try:
            fcntl.fcntl(candidate_fd, fcntl.F_GETFD)
        except OSError as exc:
            if exc.errno == errno.EBADF:
                unopened_fd = candidate_fd
                break
    cli_cases = [
        ("fd_0", [receipt_fd_flag, "0"]),
        ("fd_1", [receipt_fd_flag, "1"]),
        ("fd_2", [receipt_fd_flag, "2"]),
        ("fd_negative", [receipt_fd_flag, "-1"]),
        ("fd_alpha", [receipt_fd_flag, "abc"]),
        ("fd_overflow", [receipt_fd_flag, "99999999999999999999"]),
        ("fd_unopened", [receipt_fd_flag, str(unopened_fd)]),
        ("legacy_path_flag", ["--receipt", str(root / "legacy_path.json")]),
        ("legacy_path_equals", [f"--receipt={root / 'legacy_path2.json'}"]),
    ]
    cli_rej: dict[str, Any] = {}
    for label, flags in cli_cases:
        if marker.exists():
            marker.unlink()
        rc_u, _, _, _ = run_simple([exec_bin, *flags, "--", *mk_cmd], env=base_env(), timeout_s=4.0)
        cli_rej[label] = {"ok": rc_u == 2 and not marker.exists(), "rc": rc_u, "workload_ran": marker.exists()}
    checks["cli_usage_rc2"] = cli_rej

    all_ok = (
        checks["writable_pipe"]["ok"]
        and checks["writable_socket"]["ok"]
        and checks["full_and_epipe"]["ok"]
        and checks["readiness_stolen"]["ok"]
        and checks["constrained_short_socket"]["ok"]
        and checks["max_width_counters"]["ok"]
        and all(v["ok"] for v in rej_live.values())
        and all(v["ok"] for v in cli_rej.values())
    )
    return case_result("V15b", all_ok, checks)


def _run_v16_unconditional(
    exec_bin: str,
    fault_bin: str,
    receipt_fd_flag: str,
    root: Path,
) -> dict[str, Any]:
    """V16_unconditional: release discrimination + full-pipe + fault lease_stall_probe (cancelled & uncancelled)."""
    detail: dict[str, Any] = {}

    # 1. Release binary ignores HEADLESS_TEST_LEASE_STALL_MS & HEADLESS_TEST_RECEIPT_STALL_MS
    rel_lease = root / "v16_rel_leases"
    rel_lease.mkdir(mode=0o700)
    rc_rel, _, _, raw_rel, ms_rel = run_with_receipt_pipe(
        [exec_bin, "--lease-dir", str(rel_lease), "--idle-timeout", "5", "--wall-timeout", "5", "--", TRUE_BIN],
        env=base_env({"HEADLESS_TEST_LEASE_STALL_MS": "1500", "HEADLESS_TEST_RECEIPT_STALL_MS": "1500"}),
        receipt_fd_flag=receipt_fd_flag,
        timeout_s=4.0,
    )
    obj_rel, errs_rel = parse_v2_receipt_frame(raw_rel)
    ok_rel = (
        rc_rel == 0
        and ms_rel < 800.0
        and obj_rel is not None
        and not errs_rel
        and os.listdir(rel_lease) == []
    )
    detail["release_ignores_injection"] = {
        "ok": ok_rel,
        "rc": rc_rel,
        "elapsed_ms": round(ms_rel, 2),
        "leftover_leases": os.listdir(rel_lease),
    }

    # 2. Release full-pipe case
    r_full, w_full = os.pipe()
    fill_pipe_nonblocking(w_full, fill_byte=b"X", chunk_size=4096, restore_blocking=True)
    os.set_inheritable(w_full, True)
    rc_fp, _, err_fp, ms_fp = run_simple(
        [exec_bin, receipt_fd_flag, str(w_full), "--idle-timeout", "5", "--wall-timeout", "5", "--", TRUE_BIN],
        env=base_env(),
        pass_fds=(w_full,),
        timeout_s=4.0,
    )
    os.close(w_full)
    os.close(r_full)
    ok_fp = rc_fp == 0 and ms_fp < 1000.0
    detail["release_full_pipe"] = {"ok": ok_fp, "rc": rc_fp, "elapsed_ms": round(ms_fp, 2)}

    # 3. Unconditional fault lease_stall_probe (cancelled at 100 ms -> 143 before delay ends, zero marker, zero residue)
    f_lease = root / "v16_fault_leases"
    f_lease.mkdir(mode=0o700)
    marker = root / "v16_cancelled.marker"
    t_launch = time.perf_counter()
    p_st = subprocess.Popen(
        [
            fault_bin,
            "--lease-dir", str(f_lease),
            "--idle-timeout", "5",
            "--wall-timeout", "5",
            "--", PY, "-B", "-c", f"open({str(marker)!r}, 'a').write('ran\\n')",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=base_env({"HEADLESS_TEST_LEASE_STALL_MS": "1500"}),
    )

    def _witness_locked_stage() -> bool:
        for fn in os.listdir(f_lease):
            fp = f_lease / fn
            try:
                with fp.open("rb") as fh:
                    try:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                    except BlockingIOError:
                        return True
            except OSError:
                continue
        return False

    locked_witnessed = wait_until(_witness_locked_stage, 0.8, 0.005)
    # Ensure at least ~100 ms into stall before TERM
    since_launch = time.perf_counter() - t_launch
    if since_launch < 0.10:
        time.sleep(0.10 - since_launch)
    t_term = time.perf_counter()
    try:
        p_st.send_signal(signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        _, err_st = p_st.communicate(timeout=3.0)
        rc_st = p_st.returncode
    except subprocess.TimeoutExpired:
        p_st.kill()
        _, err_st = p_st.communicate()
        rc_st = -999
    after_term_ms = (time.perf_counter() - t_term) * 1000.0
    total_until_exit_ms = (time.perf_counter() - t_launch) * 1000.0
    # Wait past the 1,500 ms fault delay expiry to prove no late workload execution
    remaining_past_expiry = 1.75 - (time.perf_counter() - t_launch)
    if remaining_past_expiry > 0:
        time.sleep(remaining_past_expiry)
    marker_after_expiry = marker.exists()
    leftover_cancelled = sorted(os.listdir(f_lease))
    ok_cancelled = (
        locked_witnessed
        and rc_st == 143
        and total_until_exit_ms < 1200.0
        and after_term_ms < 900.0
        and not marker_after_expiry
        and leftover_cancelled == []
    )
    detail["lease_stall_probe_cancelled"] = {
        "ok": ok_cancelled,
        "locked_stage_witnessed": locked_witnessed,
        "rc": rc_st,
        "after_term_ms": round(after_term_ms, 2),
        "total_until_exit_ms": round(total_until_exit_ms, 2),
        "marker_exists_after_expiry": marker_after_expiry,
        "leftover_files": leftover_cancelled,
    }

    # 4. Uncancelled fault lease_stall_probe must genuinely delay >= 1400 ms then run exactly once
    u_lease = root / "v16_uncancelled_leases"
    u_lease.mkdir(mode=0o700)
    u_marker = root / "v16_uncancelled.marker"
    rc_u, _, _, ms_u = run_simple(
        [
            fault_bin,
            "--lease-dir", str(u_lease),
            "--idle-timeout", "5",
            "--wall-timeout", "5",
            "--", PY, "-B", "-c", f"open({str(u_marker)!r}, 'a').write('RAN\\n')",
        ],
        env=base_env({"HEADLESS_TEST_LEASE_STALL_MS": "1500"}),
        timeout_s=6.0,
    )
    u_lines = u_marker.read_text(encoding="utf-8").splitlines() if u_marker.exists() else []
    u_leftover = sorted(os.listdir(u_lease))
    ok_uncancelled = rc_u == 0 and ms_u >= 1400.0 and u_lines == ["RAN"] and u_leftover == []
    detail["lease_stall_probe_uncancelled"] = {
        "ok": ok_uncancelled,
        "rc": rc_u,
        "elapsed_ms": round(ms_u, 2),
        "run_count": len(u_lines),
        "leftover_files": u_leftover,
    }

    return case_result("V16_unconditional", ok_rel and ok_fp and ok_cancelled and ok_uncancelled, detail)


def _run_v19(exec_bin: str, receipt_fd_flag: str, root: Path) -> dict[str, Any]:
    """V19: 33,554,432 B patterned S_ISREG lossless (separate + dup-merged) + failed/stalled write + V10 live stderr."""
    expected_len, expected_sha = compute_v19_expected_digest()
    total_chunks = V19_TOTAL_BYTES // V19_CHUNK_SIZE

    writer_script = root / "v19_writer.py"
    writer_script.write_text(
        "import sys, time\n"
        f"TOTAL_CHUNKS = {total_chunks}\n"
        f"CHUNK_SIZE = {V19_CHUNK_SIZE}\n"
        f"SENTINEL = {V19_SENTINEL!r}\n"
        "pace_every = 32\n"
        "for idx in range(TOTAL_CHUNKS):\n"
        "    hdr = f'V19:{idx:04d}:'.encode('ascii')\n"
        "    fill = bytes([65 + (idx % 26)])\n"
        "    if idx == TOTAL_CHUNKS - 1:\n"
        "        chunk = hdr + fill * (CHUNK_SIZE - len(hdr) - len(SENTINEL)) + SENTINEL\n"
        "    else:\n"
        "        chunk = hdr + fill * (CHUNK_SIZE - len(hdr))\n"
        "    sys.stdout.buffer.write(chunk)\n"
        "    if idx % pace_every == 0:\n"
        "        sys.stdout.buffer.flush()\n"
        "        time.sleep(0.05)\n"
        "sys.stdout.buffer.flush()\n",
        encoding="utf-8",
    )

    # Leg 1: Separate S_ISREG lossless over > 0.5 s idle interval (16 sleeps * 50 ms = ~800 ms)
    sep_out = root / "v19_separate.bin"
    with sep_out.open("wb") as out_fh:
        rc_sep, _, err_sep, raw_sep, ms_sep = run_with_receipt_pipe(
            [
                exec_bin,
                "--idle-timeout", "0.5",
                "--wall-timeout", "20.0",
                "--forensics", "off",
                "--", PY, "-B", str(writer_script),
            ],
            env=base_env(),
            receipt_fd_flag=receipt_fd_flag,
            stdout=out_fh,
            stderr=subprocess.PIPE,
            timeout_s=25.0,
        )
    sep_size = sep_out.stat().st_size if sep_out.is_file() else -1
    sep_sha = sha256_file(sep_out) if sep_out.is_file() else ""
    sep_tail = sep_out.read_bytes()[-len(V19_SENTINEL):] if sep_size >= len(V19_SENTINEL) else b""
    obj_sep, errs_sep = parse_v2_receipt_frame(raw_sep)
    sep_loss = extract_stdout_loss_bytes(obj_sep) if obj_sep is not None else None
    sep_eof = extract_eof_flags(obj_sep) if obj_sep is not None else None
    ok_sep = (
        rc_sep == 0
        and ms_sep >= 500.0
        and sep_size == expected_len
        and sep_sha == expected_sha
        and sep_tail == V19_SENTINEL
        and obj_sep is not None
        and not errs_sep
        and obj_sep.get("outcome") == "completed"
        and obj_sep.get("exit_code") == 0
        and sep_loss == 0
        and sep_eof == (True, True)
    )

    # Leg 2: Dup-merged S_ISREG lossless (stdout and stderr share the same regular file FD)
    dup_out = root / "v19_dup_merged.bin"
    with dup_out.open("wb") as dup_fh:
        rc_dup, _, _, raw_dup, ms_dup = run_with_receipt_pipe(
            [
                exec_bin,
                "--idle-timeout", "0.5",
                "--wall-timeout", "20.0",
                "--forensics", "off",
                "--", PY, "-B", str(writer_script),
            ],
            env=base_env(),
            receipt_fd_flag=receipt_fd_flag,
            stdout=dup_fh,
            stderr=dup_fh,
            timeout_s=25.0,
        )
    dup_size = dup_out.stat().st_size if dup_out.is_file() else -1
    dup_sha = sha256_file(dup_out) if dup_out.is_file() else ""
    obj_dup, errs_dup = parse_v2_receipt_frame(raw_dup)
    dup_loss = extract_stdout_loss_bytes(obj_dup) if obj_dup is not None else None
    dup_eof = extract_eof_flags(obj_dup) if obj_dup is not None else None
    # Also verify stderr delivery on dup-merged S_ISREG deterministically
    dup_err_file = root / "v19_dup_stderr.bin"
    with dup_err_file.open("wb") as defh:
        rc_de, _, _, raw_de, _ = run_with_receipt_pipe(
            [exec_bin, "--idle-timeout", "5", "--wall-timeout", "5", "--", PY, "-B", "-c", "import sys; sys.stderr.write('V19_DUP_ERR_OK\\n')"],
            env=base_env(),
            receipt_fd_flag=receipt_fd_flag,
            stdout=defh,
            stderr=defh,
        )
    obj_de, errs_de = parse_v2_receipt_frame(raw_de)
    de_eof = extract_eof_flags(obj_de) if obj_de is not None else None
    ok_dup = (
        rc_dup == 0
        and ms_dup >= 500.0
        and dup_size == expected_len
        and dup_sha == expected_sha
        and obj_dup is not None
        and not errs_dup
        and obj_dup.get("outcome") == "completed"
        and obj_dup.get("exit_code") == 0
        and dup_loss == 0
        and dup_eof == (True, True)
        and rc_de == 0
        and not errs_de
        and de_eof == (True, True)
        and dup_err_file.read_bytes() == b"V19_DUP_ERR_OK\n"
    )

    # Leg 3: Forced failed S_ISREG write (O_RDONLY regular file on stdout -> EBADF -> wake-to-discard) + wall timeout
    ro_file = root / "v19_ro_sink.bin"
    ro_file.write_bytes(b"RO_KEEP")
    ro_fd = os.open(ro_file, os.O_RDONLY)
    term_ro_marker = root / "v19_ro_term.marker"
    fail_writer = (
        "import os, signal, sys, time\n"
        f"m = {str(term_ro_marker)!r}\n"
        "def on_term(_s, _f):\n"
        "    open(m, 'w').write(f'{time.monotonic():.6f}')\n"
        "    os._exit(0)\n"
        "signal.signal(signal.SIGTERM, on_term)\n"
        "c = b'F' * 65536\n"
        "for _ in range(64):\n"
        "    try:\n"
        "        sys.stdout.buffer.write(c); sys.stdout.buffer.flush()\n"
        "    except BrokenPipeError:\n"
        "        break\n"
        "time.sleep(5)\n"
    )
    rc_fail, _, err_fail, raw_fail, ms_fail = run_with_receipt_pipe(
        [
            exec_bin,
            "--idle-timeout", "3.0",
            "--wall-timeout", "0.45",
            "--kill-grace", "0.20",
            "--forensics", "off",
            "--", PY, "-B", "-c", fail_writer,
        ],
        env=base_env(),
        receipt_fd_flag=receipt_fd_flag,
        stdout=ro_fd,
        stderr=subprocess.PIPE,
        timeout_s=5.0,
    )
    os.close(ro_fd)
    obj_fail, errs_fail = parse_v2_receipt_frame(raw_fail)
    fail_loss = extract_stdout_loss_bytes(obj_fail) if obj_fail is not None else None
    fail_has_to, fail_has_loss = evaluate_live_stderr_timeout_and_loss(err_fail)
    ok_fail = (
        rc_fail == 125
        and ms_fail < 1800.0
        and term_ro_marker.exists()
        and ro_file.read_bytes() == b"RO_KEEP"
        and fail_has_to
        and fail_has_loss
        and obj_fail is not None
        and not errs_fail
        and obj_fail.get("outcome") == "wall_timeout"
        and fail_loss is not None
        and fail_loss > 0
    )

    # Leg 4: V10 live stderr must see timeout + loss warning despite full blocking stdout pipe
    # (Kernel-stalled S_ISREG write backpressure is bound to deterministic causal Rust controls.)
    r_v10, w_v10 = os.pipe()
    os.set_blocking(w_v10, True)
    v10_flags_before = fd_status_flags(w_v10)
    term_v10_marker = root / "v19_v10_term.marker"
    v10_writer = (
        "import os, signal, sys, time\n"
        f"m = {str(term_v10_marker)!r}\n"
        "def on_term(_s, _f):\n"
        "    open(m, 'w').write(f'{time.monotonic():.6f}')\n"
        "    os._exit(0)\n"
        "signal.signal(signal.SIGTERM, on_term)\n"
        "c = b'X' * 65536\n"
        "for _ in range(128):\n"
        "    try:\n"
        "        sys.stdout.buffer.write(c); sys.stdout.buffer.flush()\n"
        "    except BrokenPipeError:\n"
        "        break\n"
        "time.sleep(5)\n"
    )
    rc_v10, _, err_v10, raw_v10, ms_v10 = run_with_receipt_pipe(
        [
            exec_bin,
            "--idle-timeout", "3.0",
            "--wall-timeout", "0.45",
            "--kill-grace", "0.20",
            "--forensics", "off",
            "--", PY, "-B", "-c", v10_writer,
        ],
        env=base_env(),
        receipt_fd_flag=receipt_fd_flag,
        stdout=w_v10,
        stderr=subprocess.PIPE,
        timeout_s=5.0,
    )
    v10_flags_after = fd_status_flags(w_v10)
    os.close(w_v10)
    os.close(r_v10)
    obj_v10, errs_v10 = parse_v2_receipt_frame(raw_v10)
    v10_loss = extract_stdout_loss_bytes(obj_v10) if obj_v10 is not None else None
    v10_has_to, v10_has_loss = evaluate_live_stderr_timeout_and_loss(err_v10)
    ok_v10 = (
        rc_v10 == 125
        and ms_v10 < 1800.0
        and term_v10_marker.exists()
        and v10_flags_before == v10_flags_after
        and v10_has_to
        and v10_has_loss
        and obj_v10 is not None
        and not errs_v10
        and obj_v10.get("outcome") == "wall_timeout"
        and v10_loss is not None
        and v10_loss > 0
    )

    return case_result(
        "V19",
        ok_sep and ok_dup and ok_fail and ok_v10,
        {
            "separate_s_isreg": {
                "ok": ok_sep,
                "rc": rc_sep,
                "elapsed_ms": round(ms_sep, 2),
                "bytes": sep_size,
                "expected_bytes": expected_len,
                "sha256_match": sep_sha == expected_sha,
                "eof_confirmed": sep_eof == (True, True),
                "stdout_loss": sep_loss,
            },
            "dup_merged_s_isreg": {
                "ok": ok_dup,
                "rc": rc_dup,
                "elapsed_ms": round(ms_dup, 2),
                "bytes": dup_size,
                "sha256_match": dup_sha == expected_sha,
                "eof_confirmed": dup_eof == (True, True),
                "stdout_loss": dup_loss,
            },
            "failed_write_s_isreg": {
                "ok": ok_fail,
                "rc": rc_fail,
                "elapsed_ms": round(ms_fail, 2),
                "term_observed": term_ro_marker.exists(),
                "live_stderr_timeout": fail_has_to,
                "live_stderr_loss": fail_has_loss,
                "stdout_loss": fail_loss,
                "stalled_s_isreg_causal_rust_controls": list(
                    REQUIRED_CAUSAL_RUST_UNIT_CONTROLS["V19_stalled_s_isreg_backpressure"]
                ),
            },
            "v10_stalled_stdout_live_stderr": {
                "ok": ok_v10,
                "rc": rc_v10,
                "elapsed_ms": round(ms_v10, 2),
                "term_observed": term_v10_marker.exists(),
                "flags_intact": v10_flags_before == v10_flags_after,
                "live_stderr_timeout": v10_has_to,
                "live_stderr_loss": v10_has_loss,
                "stdout_loss": v10_loss,
            },
        },
    )


def _run_v20(
    exec_bin: str,
    fault_bin: str,
    hook_bin: str,
    run_bin: str,
    receipt_fd_flag: str,
    root: Path,
) -> dict[str, Any]:
    """V20: TERM-resistant grandchild + receipt + probe, pre-G caller death / EXPECTED_PPID, 25 ms rtk EOF, and production-path controls."""
    checks: dict[str, Any] = {}

    # 1. TERM-resistant grandchild + receipt + active probe -> group cleanup and S-relative exit
    fdir_20 = root / "v20_forensics"
    fdir_20.mkdir(mode=0o700)
    gc_info = root / "v20_gc.info"
    gc_code = (
        "import os, signal, subprocess, sys, time\n"
        "gc = subprocess.Popen([sys.executable, '-B', '-c', "
        "'import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)'])\n"
        f"open({str(gc_info)!r}, 'w').write(f'{{os.getpid()}} {{os.getpgrp()}} {{gc.pid}}')\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "time.sleep(30)\n"
    )
    # External 2 ms poll observes group absence before wrapper exit when scheduling permits.
    # This measures external observed cleanup/exit latency only (fast cleanup <2 ms may complete
    # between polls); the deterministic internal S+100 ms exit-request bound is proved by
    # supervisor::tests::settlement_budget_enforces_s_relative_cutoff_and_exit_bound.
    ext_group_dead_ts: list[float | None] = [None]
    stop_mon = threading.Event()

    def _watch_group_death() -> None:
        pg = gc_p = -1
        while not stop_mon.is_set():
            if pg < 0 and gc_info.exists():
                try:
                    parts = [int(x) for x in gc_info.read_text(encoding="utf-8").split()]
                    if len(parts) == 3:
                        pg, gc_p = parts[1], parts[2]
                except Exception:
                    pass
            elif pg > 1:
                if (not pid_alive(gc_p)) and (not pgid_alive(pg)):
                    ext_group_dead_ts[0] = time.perf_counter()
                    return
            time.sleep(0.002)

    mon_t = threading.Thread(target=_watch_group_death, daemon=True)
    mon_t.start()
    rc_gc, _, err_gc, raw_gc, ms_gc = run_with_receipt_pipe(
        [
            exec_bin,
            "--idle-timeout", "5.0",
            "--wall-timeout", "0.60",
            "--kill-grace", "0.25",
            "--forensics", "auto",
            "--forensic-budget", "0.25",
            "--forensic-dir", str(fdir_20),
            "--", PY, "-B", "-c", gc_code,
        ],
        env=base_env(),
        receipt_fd_flag=receipt_fd_flag,
        timeout_s=8.0,
    )
    t_wrapper_exit = time.perf_counter()
    stop_mon.set()
    mon_t.join(timeout=0.5)

    gc_dead = False
    pg_dead = False
    if gc_info.exists():
        _, pg20, gc20 = [int(x) for x in gc_info.read_text(encoding="utf-8").split()]
        gc_dead = wait_until(lambda: not pid_alive(gc20), 0.5)
        pg_dead = wait_until(lambda: not pgid_alive(pg20), 0.5)
        if not gc_dead:
            safe_kill_pid(gc20)
        if not pg_dead:
            safe_kill_pgid(pg20)
    ext_poll_caught = ext_group_dead_ts[0] is not None
    ext_post_group_exit_ms = (
        round(max(0.0, (t_wrapper_exit - ext_group_dead_ts[0]) * 1000.0), 2)
        if ext_group_dead_ts[0] is not None
        else 0.0
    )
    f_dirs = sorted(p for p in fdir_20.iterdir() if p.name.startswith("headless-forensics-"))
    probe_ok = bool(f_dirs) and stat.S_IMODE(f_dirs[0].stat().st_mode) == 0o700 and (
        (f_dirs[0] / "tree.json").is_file() or (f_dirs[0] / "stack.txt").is_file()
    )
    obj_gc, errs_gc = parse_v2_receipt_frame(raw_gc)
    ok_gc = (
        rc_gc == 125
        and gc_dead
        and pg_dead
        and probe_ok
        and obj_gc is not None
        and not errs_gc
        and obj_gc.get("outcome") == "wall_timeout"
        and obj_gc.get("exit_code") == 125
        and 600.0 <= ms_gc <= 2500.0
        and ext_post_group_exit_ms <= 500.0
    )
    checks["term_resistant_grandchild_receipt_probe"] = {
        "ok": ok_gc,
        "rc": rc_gc,
        "external_observed_total_ms": round(ms_gc, 2),
        "external_observed_post_group_exit_ms": ext_post_group_exit_ms,
        "external_poll_caught_before_exit": ext_poll_caught,
        "timing_scope": "external_observed_cleanup_exit_not_internal_100ms_request_bound",
        "gc_dead": gc_dead,
        "pg_dead": pg_dead,
        "probe_ok": probe_ok,
        "receipt_ok": obj_gc is not None and not errs_gc,
        "causal_rust_controls": list(REQUIRED_CAUSAL_RUST_UNIT_CONTROLS["V20_s_relative_exit_bound"]),
    }

    # 2. Pre-G caller death + HEADLESS_EXPECTED_PPID (mismatch -> 129, invalid -> 2, valid -> stripped) + fast-completion recheck
    ppid_marker = root / "v20_ppid.marker"
    rc_mm, _, _, _ = run_simple(
        [exec_bin, "--idle-timeout", "5", "--wall-timeout", "5", "--", PY, "-B", "-c", f"open({str(ppid_marker)!r}, 'w').write('bad')"],
        env=base_env({"HEADLESS_EXPECTED_PPID": "1"}),
    )
    rc_inv0, _, _, _ = run_simple(
        [exec_bin, "--idle-timeout", "5", "--wall-timeout", "5", "--", TRUE_BIN],
        env=base_env({"HEADLESS_EXPECTED_PPID": "0"}),
    )
    rc_inva, _, _, _ = run_simple(
        [exec_bin, "--idle-timeout", "5", "--wall-timeout", "5", "--", TRUE_BIN],
        env=base_env({"HEADLESS_EXPECTED_PPID": "not_a_pid"}),
    )
    rc_val, out_val, _, _ = run_simple(
        [exec_bin, "--idle-timeout", "5", "--wall-timeout", "5", "--", PY, "-B", "-c", "import os; print('LEAKED' if 'HEADLESS_EXPECTED_PPID' in os.environ else 'STRIPPED')"],
        env=base_env({"HEADLESS_EXPECTED_PPID": str(os.getpid())}),
    )

    # Pre-G caller death using fault_bin stalled at lease stage before G.
    # Require positive locked-staging witness BEFORE intermediate parent exits, wrapper death before
    # stall expiry, zero workload, zero lease residue, AND positive 129/caller_died receipt proof
    # on the dedicated drained pipe (or independently observed wrapper rc=129).
    preg_lease = root / "v20_preg_leases"
    preg_lease.mkdir(mode=0o700)
    preg_marker = root / "v20_preg.marker"
    preg_wrap_pid_file = root / "v20_preg_wrap.pid"
    preg_stage_witness_file = root / "v20_preg_stage_locked.witness"
    preg_stderr_file = root / "v20_preg_stderr.log"
    r_pg, w_pg = os.pipe()
    os.set_inheritable(w_pg, True)
    preg_child_code = f"open({str(preg_marker)!r}, 'w').write('ran')"
    preg_cmd = [
        fault_bin,
        "--lease-dir", str(preg_lease),
        receipt_fd_flag, str(w_pg),
        "--idle-timeout", "5",
        "--wall-timeout", "5",
        "--", PY, "-B", "-c", preg_child_code,
    ]
    inter_code = (
        "import fcntl, os, subprocess, time\n"
        f"w = {w_pg}\n"
        "os.set_inheritable(w, True)\n"
        f"cmd = {preg_cmd!r}\n"
        "env = dict(os.environ); env['HEADLESS_TEST_LEASE_STALL_MS'] = '1500'\n"
        f"err_fh = open({str(preg_stderr_file)!r}, 'wb')\n"
        "p = subprocess.Popen(cmd, env=env, pass_fds=(w,), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err_fh)\n"
        "err_fh.close()\n"
        "os.close(w)\n"
        f"open({str(preg_wrap_pid_file)!r}, 'w').write(str(p.pid))\n"
        f"ldir = {str(preg_lease)!r}\n"
        "locked_seen = False\n"
        "deadline = time.monotonic() + 1.0\n"
        "while time.monotonic() < deadline and not locked_seen:\n"
        "    for fn in os.listdir(ldir):\n"
        "        fp = os.path.join(ldir, fn)\n"
        "        try:\n"
        "            with open(fp, 'rb') as fh:\n"
        "                try:\n"
        "                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
        "                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)\n"
        "                except BlockingIOError:\n"
        "                    locked_seen = True\n"
        "                    break\n"
        "        except OSError:\n"
        "            pass\n"
        "    if not locked_seen:\n"
        "        time.sleep(0.005)\n"
        "if locked_seen:\n"
        f"    with open({str(preg_stage_witness_file)!r}, 'w') as wf:\n"
        "        wf.write('LOCKED'); wf.flush(); os.fsync(wf.fileno())\n"
        "os._exit(0)\n"
    )
    t_pg = time.perf_counter()
    p_inter = subprocess.Popen([PY, "-B", "-c", inter_code], env=base_env(), pass_fds=(w_pg,))
    os.close(w_pg)
    p_inter.wait(timeout=3.0)
    raw_pg = drain_fd_all(r_pg, timeout_s=2.0)
    os.close(r_pg)
    preg_stage_locked_witnessed = (
        preg_stage_witness_file.exists()
        and preg_stage_witness_file.read_text(encoding="utf-8").strip() == "LOCKED"
    )
    preg_wrap_pid = int(preg_wrap_pid_file.read_text(encoding="utf-8").strip()) if preg_wrap_pid_file.exists() else -1
    preg_wrap_dead = wait_until(lambda: not pid_alive(preg_wrap_pid), 1.5, 0.005) if preg_wrap_pid > 1 else False
    pg_ms = (time.perf_counter() - t_pg) * 1000.0
    obj_pg, errs_pg = parse_v2_receipt_frame(raw_pg)
    preg_receipt_129 = (
        obj_pg is not None
        and not errs_pg
        and obj_pg.get("exit_code") == 129
        and obj_pg.get("outcome") == "caller_died"
    )
    preg_wrapper_rc: int | None = None
    preg_positive_129_proof = preg_receipt_129 or (preg_wrapper_rc == 129)
    # Wait past 1,500 ms to confirm zero workload started
    rem_pg = 1.7 - (time.perf_counter() - t_pg)
    if rem_pg > 0:
        time.sleep(rem_pg)
    ok_preg = (
        preg_wrap_pid > 1
        and preg_stage_locked_witnessed
        and preg_wrap_dead
        and preg_positive_129_proof
        and pg_ms < 1300.0
        and not preg_marker.exists()
        and os.listdir(preg_lease) == []
    )

    # Recheck before fast completion: parent dies right before a fast child finishes
    r_fc, w_fc = os.pipe()
    os.set_inheritable(w_fc, True)
    fc_code = (
        "import os, subprocess, time\n"
        f"w = {w_fc}\n"
        "os.set_inheritable(w, True)\n"
        f"cmd = {[exec_bin, receipt_fd_flag, str(w_fc), '--idle-timeout', '5', '--wall-timeout', '5', '--kill-grace', '0.1', '--', PY, '-B', '-c', 'import time; time.sleep(0.12)']!r}\n"
        "subprocess.Popen(cmd, env=dict(os.environ), pass_fds=(w,), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        "os.close(w)\n"
        "time.sleep(0.03)\n"
        "os._exit(0)\n"
    )
    p_fc = subprocess.Popen([PY, "-B", "-c", fc_code], env=base_env(), pass_fds=(w_fc,))
    os.close(w_fc)
    p_fc.wait(timeout=3.0)
    raw_fc = drain_fd_all(r_fc, timeout_s=2.0)
    os.close(r_fc)
    obj_fc, errs_fc = parse_v2_receipt_frame(raw_fc)
    ok_fc = obj_fc is not None and not errs_fc and obj_fc.get("exit_code") == 129

    ok_ppid = (
        rc_mm == 129
        and not ppid_marker.exists()
        and rc_inv0 == 2
        and rc_inva == 2
        and rc_val == 0
        and out_val.strip() == b"STRIPPED"
        and ok_preg
        and ok_fc
    )
    checks["pre_g_caller_death_and_expected_ppid"] = {
        "ok": ok_ppid,
        "mismatch_rc": rc_mm,
        "invalid_0_rc": rc_inv0,
        "invalid_alpha_rc": rc_inva,
        "valid_stripped": rc_val == 0 and out_val.strip() == b"STRIPPED",
        "pre_g_death_ok": ok_preg,
        "pre_g_stage_locked_witnessed": preg_stage_locked_witnessed,
        "pre_g_wrap_dead": preg_wrap_dead,
        "pre_g_receipt_129": preg_receipt_129,
        "pre_g_wrapper_rc": preg_wrapper_rc,
        "pre_g_positive_129_proof": preg_positive_129_proof,
        "pre_g_ms": round(pg_ms, 2),
        "fast_completion_recheck_129": ok_fc,
        "causal_rust_controls": list(REQUIRED_CAUSAL_RUST_UNIT_CONTROLS["V20_pre_g_caller_died"]),
    }

    # 3. rtk 0/3 complete vs plausible prefix held by 2 s descendant (25 ms EOF cutoff, fail open <100 ms without prefix)
    fake_bin = root / "v20_fake_bin"
    fake_bin.mkdir(mode=0o755)
    (fake_bin / "headless-run").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (fake_bin / "headless-run").chmod(0o755)
    desc_pid_file = root / "v20_rtk_desc.pid"
    (fake_bin / "rtk").write_text(
        f"#!{PY}\nimport os, subprocess, sys\n"
        "if len(sys.argv) >= 3 and sys.argv[1] == 'rewrite':\n"
        "    cmd = sys.argv[2]\n"
        "    if 'exit3' in cmd:\n"
        "        sys.stdout.write('rtk ' + cmd + '\\n'); sys.stdout.flush(); sys.exit(3)\n"
        "    if 'held_eof' in cmd:\n"
        "        p = subprocess.Popen([sys.executable, '-B', '-c', 'import time; time.sleep(2.0)'], stdout=sys.stdout, stderr=subprocess.DEVNULL)\n"
        f"        with open({str(desc_pid_file)!r}, 'w') as fh:\n"
        "            fh.write(str(p.pid)); fh.flush(); os.fsync(fh.fileno())\n"
        "        sys.stdout.write('rtk ' + cmd + '\\n'); sys.stdout.flush(); os._exit(0)\n"
        "    sys.stdout.write('rtk ' + cmd + '\\n'); sys.stdout.flush(); sys.exit(0)\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    (fake_bin / "rtk").chmod(0o755)
    hk_env = base_env({"PATH": f"{fake_bin}:/usr/bin:/bin"})
    rc_h0, out_h0, _, _ = run_simple([hook_bin, "rewrite", "--cmd=cargo test -p ok0"], env=hk_env)
    rc_h3, out_h3, _, _ = run_simple([hook_bin, "rewrite", "--cmd=cargo test -p exit3"], env=hk_env)
    rc_hh, out_hh, _, ms_hh = run_simple([hook_bin, "rewrite", "--cmd=cargo test -p held_eof"], env=hk_env)
    # Fail closed: descendant MUST have been spawned (pid file present) AND actually terminated.
    desc_started = desc_pid_file.exists()
    desc_dead = False
    if desc_started:
        dpid = int(desc_pid_file.read_text(encoding="utf-8").strip())
        desc_dead = wait_until(lambda: not pid_alive(dpid), 0.3)
        if not desc_dead:
            safe_kill_pid(dpid)
    out_hh_s = out_hh.decode("utf-8", "replace").strip()
    ok_rtk = (
        rc_h0 == 0
        and out_h0.decode("utf-8", "replace").strip() == "headless-run --idle-timeout 900 --wall-timeout 900 -- rtk cargo test -p ok0"
        and rc_h3 == 0
        and out_h3.decode("utf-8", "replace").strip() == "headless-run --idle-timeout 900 --wall-timeout 900 -- rtk cargo test -p exit3"
        and rc_hh == 0
        and ms_hh < 100.0
        and "rtk" not in out_hh_s
        and out_hh_s == "headless-run -- cargo test -p held_eof"
        and desc_started
        and desc_dead
    )
    checks["rtk_25ms_eof_cutoff"] = {
        "ok": ok_rtk,
        "rc_0": rc_h0,
        "rc_3": rc_h3,
        "held_eof_rc": rc_hh,
        "held_eof_ms": round(ms_hh, 2),
        "held_eof_out": out_hh_s,
        "descendant_started": desc_started,
        "descendant_dead": desc_dead,
        "causal_rust_controls": list(REQUIRED_CAUSAL_RUST_UNIT_CONTROLS["V20_rtk_25ms_eof_cutoff"]),
    }

    # 4. Deterministic production-path controls (black-box + explicit causal Rust unit bindings)
    prod: dict[str, Any] = {}

    # 4a. Watched-event ties (deadline decided before late read credit)
    tie_code = "import time, sys\ntime.sleep(0.28)\nprint('late-burst', flush=True)\ntime.sleep(5)\n"
    rc_tie, _, _, _ = run_simple(
        [exec_bin, "--idle-timeout", "0.25", "--wall-timeout", "3.0", "--kill-grace", "0.15", "--", PY, "-B", "-c", tie_code],
        env=base_env(),
    )
    prod["watched_event_ties"] = {
        "ok": rc_tie == 124,
        "rc": rc_tie,
        "causal_rust_controls": list(REQUIRED_CAUSAL_RUST_UNIT_CONTROLS["V20_watched_event_ties"]),
    }

    # 4b. Stale identity change: valid schema (uid, child_pid, current host boot_id, leader_birth_us=1)
    # targeting live unrelated decoy PID. Per lease.rs, stale identity MUST leave decoy untouched with
    # zero signal sent, retain the lease as unresolved with reason 'birth_mismatch', skipped_recycled=[], rc=1.
    decoy_sig_marker = root / "v20_decoy_signaled.marker"
    decoy_ready_marker = root / "v20_decoy_ready.marker"
    decoy_code = (
        "import signal, time\n"
        f"m = {str(decoy_sig_marker)!r}\n"
        "def on_sig(s, _f):\n"
        "    open(m, 'w').write(str(s))\n"
        "for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):\n"
        "    signal.signal(sig, on_sig)\n"
        f"open({str(decoy_ready_marker)!r}, 'w').write('ready')\n"
        "time.sleep(30)\n"
    )
    decoy = subprocess.Popen([PY, "-B", "-c", decoy_code], start_new_session=True)
    try:
        wait_until(lambda: decoy_ready_marker.exists(), 2.0, 0.005)
        host_boot_id = _capture_host_boot_id()
        boot_id_valid = bool(host_boot_id and host_boot_id != "unknown-boot")
        id_dir = root / "v20_id_leases"
        id_dir.mkdir(mode=0o700)
        fake_lease = id_dir / f"{decoy.pid}-mismatched.lease.json"
        fake_lease.write_text(
            json.dumps({
                "schema_version": 1,
                "pid": decoy.pid,
                "child_pid": decoy.pid,
                "pgid": decoy.pid,
                "uid": os.getuid(),
                "boot_id": host_boot_id,
                "leader_birth_us": 1,
                "child_lstart_utc": "Thu Jan  1 00:00:01 1970",
            }),
            encoding="utf-8",
        )
        fake_lease.chmod(0o600)
        rc_id, out_id, _, _ = run_simple([exec_bin, "--reap-stale-leases", "--lease-dir", str(id_dir)], env=base_env())
        decoy_survived = decoy.poll() is None and pid_alive(decoy.pid)
        zero_signal_to_decoy = decoy_survived and (not decoy_sig_marker.exists())
        lease_retained = fake_lease.is_file()
        reap_summary: dict[str, Any] | None = None
        try:
            reap_summary = strict_loads(out_id.decode("utf-8", "strict"))
        except Exception:
            reap_summary = None
        unresolved_list = reap_summary.get("unresolved") if isinstance(reap_summary, dict) else None
        unresolved_reason = (
            unresolved_list[0].get("reason")
            if isinstance(unresolved_list, list) and len(unresolved_list) == 1 and isinstance(unresolved_list[0], dict)
            else None
        )
        birth_mismatch_exercised = (
            isinstance(reap_summary, dict)
            and reap_summary.get("reaped") == []
            and reap_summary.get("skipped_recycled") == []
            and unresolved_reason == "birth_mismatch"
        )
        prod["stale_identity_change"] = {
            "ok": boot_id_valid and zero_signal_to_decoy and lease_retained and rc_id == 1 and birth_mismatch_exercised,
            "rc": rc_id,
            "boot_id_valid": boot_id_valid,
            "decoy_survived": decoy_survived,
            "zero_signal_to_decoy": zero_signal_to_decoy,
            "lease_retained": lease_retained,
            "unresolved_reason": unresolved_reason,
            "birth_mismatch_exercised": birth_mismatch_exercised,
            "causal_rust_controls": list(REQUIRED_CAUSAL_RUST_UNIT_CONTROLS["V20_stale_identity_change"]),
        }
    finally:
        decoy.kill()
        decoy.wait(timeout=2.0)

    # 4c. No delivery after ECHILD/reap: fast exit preservation + deterministic causal Rust anchor control
    rc_fast, _, _, raw_fast, _ = run_with_receipt_pipe(
        [exec_bin, "--idle-timeout", "5", "--wall-timeout", "5", "--", PY, "-B", "-c", "import sys; sys.exit(7)"],
        env=base_env(),
        receipt_fd_flag=receipt_fd_flag,
    )
    obj_fast, errs_fast = parse_v2_receipt_frame(raw_fast)
    prod["no_delivery_after_echild_reap"] = {
        "ok": rc_fast == 7 and obj_fast is not None and not errs_fast and obj_fast.get("exit_code") == 7,
        "rc": rc_fast,
        "causal_rust_controls": list(REQUIRED_CAUSAL_RUST_UNIT_CONTROLS["V20_no_delivery_after_echild_reap"]),
    }

    # 4d. Inherited ignored SIGCHLD restored to waitable: set SIGCHLD=SIG_IGN ONLY in preexec_fn
    # of the spawned exec_bin so the waiting Python parent retains default waitable SIGCHLD!
    p_ign = subprocess.Popen(
        [exec_bin, "--idle-timeout", "5", "--wall-timeout", "5", "--", PY, "-B", "-c", "import sys; sys.exit(42)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=base_env(),
        preexec_fn=lambda: signal.signal(signal.SIGCHLD, signal.SIG_IGN),
    )
    try:
        p_ign.communicate(timeout=5.0)
        rc_ign = p_ign.returncode
    except subprocess.TimeoutExpired:
        p_ign.kill()
        p_ign.communicate()
        rc_ign = -999
    prod["inherited_ignored_chld"] = {"ok": rc_ign == 42, "rc": rc_ign}

    # 4e. Sparse high FDs closed in both unleased and leased paths
    sparse_probe = (
        "import fcntl, sys\n"
        "leaked = []\n"
        "for fd in range(3, 128):\n"
        "    try:\n"
        "        fcntl.fcntl(fd, fcntl.F_GETFD)\n"
        "        leaked.append(fd)\n"
        "    except OSError:\n"
        "        pass\n"
        "sys.exit(0 if not leaked else 33)\n"
    )
    r_sp, w_sp = os.pipe()
    high_fd = 67
    try:
        os.dup2(r_sp, high_fd)
        os.set_inheritable(high_fd, True)
        sp_lease = root / "v20_sparse_leases"
        sp_lease.mkdir(mode=0o700)
        rc_sp_u, _, _, _ = run_simple(
            [exec_bin, "--idle-timeout", "5", "--wall-timeout", "5", "--", PY, "-B", "-c", sparse_probe],
            env=base_env(),
            pass_fds=(high_fd,),
        )
        rc_sp_l, _, _, _ = run_simple(
            [exec_bin, "--lease-dir", str(sp_lease), "--idle-timeout", "5", "--wall-timeout", "5", "--", PY, "-B", "-c", sparse_probe],
            env=base_env(),
            pass_fds=(high_fd,),
        )
    finally:
        for fd_c in (high_fd, r_sp, w_sp):
            try:
                os.close(fd_c)
            except OSError:
                pass
    prod["sparse_high_fds"] = {"ok": rc_sp_u == 0 and rc_sp_l == 0, "unleased_rc": rc_sp_u, "leased_rc": rc_sp_l}

    # 4f. Guard refusals (CLI usage 2 + release/fault --fixture-fd rejection + 1B thread-guard causal binding)
    rc_cp, _, _, _ = run_simple([exec_bin, "--clean-path", "/usr/bin", "--", TRUE_BIN], env=base_env())
    rc_z, _, _, _ = run_simple([exec_bin, "--idle-timeout", "0", "--", TRUE_BIN], env=base_env())
    rc_fix_rel, _, _, _ = run_simple([exec_bin, "--fixture-fd", "3", "--", TRUE_BIN], env=base_env())
    rc_fix_flt, _, _, _ = run_simple([fault_bin, "--fixture-fd", "3", "--", TRUE_BIN], env=base_env())
    prod["guard_refusal"] = {
        "ok": rc_cp == 2 and rc_z == 2 and rc_fix_rel == 2 and rc_fix_flt == 2,
        "clean_path_rc": rc_cp,
        "zero_timeout_rc": rc_z,
        "fixture_fd_release_rc": rc_fix_rel,
        "fixture_fd_fault_rc": rc_fix_flt,
        "thread_guard_causal_rust_controls": list(REQUIRED_CAUSAL_RUST_UNIT_CONTROLS["V20_thread_guard_refusal"]),
    }

    # 4g. Startup quarantine/ vs explicit --reap on real crashed leaderless lease
    q_dir = root / "v20_quarantine_leases"
    q_dir.mkdir(mode=0o700)
    q_go = root / "v20_q.go"
    q_info = root / "v20_q.info"
    q_code = (
        "import os, subprocess, sys, time\n"
        "gc = subprocess.Popen([sys.executable, '-B', '-c', 'import time; time.sleep(30)'])\n"
        f"open({str(q_info)!r}, 'w').write(f'{{os.getpid()}} {{os.getpgrp()}} {{gc.pid}}')\n"
        f"while not os.path.exists({str(q_go)!r}):\n"
        "    time.sleep(0.01)\n"
    )
    pq = subprocess.Popen(
        [exec_bin, "--lease-dir", str(q_dir), "--idle-timeout", "20", "--wall-timeout", "20", "--", PY, "-B", "-c", q_code],
        env=base_env(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    q_ready = wait_until(lambda: q_info.exists() and len(os.listdir(q_dir)) >= 1, 3.0)
    pq.kill()
    pq.wait(timeout=3.0)
    q_leader, _, q_gc = (-1, -1, -1)
    if q_info.exists():
        q_leader, _, q_gc = [int(x) for x in q_info.read_text(encoding="utf-8").split()]
    q_go.write_text("go", encoding="utf-8")
    q_leader_gone = wait_until(lambda: not pid_alive(q_leader), 2.0) if q_leader > 1 else False
    q_env = base_env({"HEADLESS_LEASE_DIR": str(q_dir), "HEADLESS_EXEC_BIN": exec_bin})
    # First startup reap via headless-run moves verified leaderless lease into 0700 quarantine/
    rc_q1, _, _, _ = run_simple([run_bin, "--idle-timeout", "5", "--", TRUE_BIN], env=q_env)
    q_subdir = q_dir / "quarantine"
    q_moved = q_subdir.is_dir() and stat.S_IMODE(q_subdir.stat().st_mode) == 0o700 and len(os.listdir(q_subdir)) >= 1
    # Second startup skips quarantined records cleanly
    rc_q2, _, _, _ = run_simple([run_bin, "--idle-timeout", "5", "--", TRUE_BIN], env=q_env)
    # Explicit --reap counts quarantined as unresolved -> rc == 1 without signaling survivor
    rc_qr, _, _, _ = run_simple([run_bin, "--reap"], env=q_env)
    q_gc_survived = pid_alive(q_gc) if q_gc > 1 else False
    if q_gc > 1:
        safe_kill_pid(q_gc)
    prod["startup_quarantine_vs_explicit_reap"] = {
        "ok": q_ready and q_leader_gone and rc_q1 == 0 and q_moved and rc_q2 == 0 and rc_qr == 1 and q_gc_survived,
        "moved_to_0700_quarantine": q_moved,
        "startup1_rc": rc_q1,
        "startup2_rc": rc_q2,
        "explicit_reap_rc": rc_qr,
        "survivor_untouched": q_gc_survived,
    }

    checks["production_path_controls"] = prod
    all_ok = (
        checks["term_resistant_grandchild_receipt_probe"]["ok"]
        and checks["pre_g_caller_death_and_expected_ppid"]["ok"]
        and checks["rtk_25ms_eof_cutoff"]["ok"]
        and all(v["ok"] for v in prod.values())
    )
    return case_result("V20", all_ok, checks)


def run_verify_supplement(cand: Mapping[str, Any]) -> dict[str, Any]:
    exec_bin = str(cand["exec_bin"])
    fault_bin = str(cand["fault_bin"])
    hook_bin = str(cand["hook_bin"])
    run_bin = str(cand["run_bin"])
    receipt_fd_flag = str(cand["receipt_fd_flag"])

    with tempfile.TemporaryDirectory(prefix="hx_v2_supp_verify_") as root_str:
        root = Path(root_str)
        results = [
            _run_v11b(exec_bin, receipt_fd_flag, root),
            _run_v15b(exec_bin, receipt_fd_flag, root),
            _run_v16_unconditional(exec_bin, fault_bin, receipt_fd_flag, root),
            _run_v19(exec_bin, receipt_fd_flag, root),
            _run_v20(exec_bin, fault_bin, hook_bin, run_bin, receipt_fd_flag, root),
        ]

    passed_count = sum(1 for r in results if r["passed"])
    failed_ids = [r["id"] for r in results if not r["passed"]]
    return {
        "schema_version": SUPPLEMENT_SCHEMA_VERSION,
        "supplement_version": SUPPLEMENT_VERSION,
        "kind": "verify_supplement",
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "host": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "candidate": dict(cand),
        "executed_test_count": len(results),
        "passed_count": passed_count,
        "failed_count": len(failed_ids),
        "failed_ids": failed_ids,
        "results": results,
    }


# ---------------------------------------------------------------------------
# Compulsory B4_timed 3-Window Quiescent Serial Protocol
# ---------------------------------------------------------------------------


def _run_b4_timed_sample(
    exec_bin: str,
    receipt_fd_flag: str,
    lease_dir: Path,
    forensic_dir: Path,
    *,
    explicit_180_900: bool,
    env: Mapping[str, str],
) -> dict[str, Any]:
    r_fd, w_fd = os.pipe()
    os.set_inheritable(w_fd, True)
    devnull = os.open(os.devnull, os.O_RDWR)
    argv = [
        exec_bin,
        "--lease-dir", str(lease_dir),
        "--forensic-dir", str(forensic_dir),
        receipt_fd_flag, str(w_fd),
    ]
    if explicit_180_900:
        argv.extend(["--idle-timeout", "180", "--wall-timeout", "900"])
    argv.extend(["--", TRUE_BIN])

    try:
        t0 = time.perf_counter_ns()
        proc = subprocess.Popen(
            argv,
            env=dict(env),
            stdin=devnull,
            stdout=devnull,
            stderr=devnull,
            pass_fds=(w_fd,),
        )
        t1 = time.perf_counter_ns()
        os.close(w_fd)
        raw_chunks: list[bytes] = []
        while True:
            ch = os.read(r_fd, 4096)
            if not ch:
                break
            raw_chunks.append(ch)
        _, status, ru = os.wait4(proc.pid, 0)
        t2 = time.perf_counter_ns()
    finally:
        os.close(r_fd)
        os.close(devnull)

    rc = os.waitstatus_to_exitcode(status)
    raw = b"".join(raw_chunks)
    rcpt_obj, rcpt_errs = parse_v2_receipt_frame(raw)
    if rc != 0 or rcpt_obj is None or rcpt_errs or rcpt_obj.get("outcome") != "completed" or rcpt_obj.get("exit_code") != 0:
        raise RuntimeError(
            f"B4_timed sample failed: rc={rc}, receipt_bytes={len(raw)}, receipt_errs={rcpt_errs}, receipt={rcpt_obj!r}"
        )

    spawn_ms = (t1 - t0) / 1_000_000.0
    wait_ms = (t2 - t1) / 1_000_000.0
    total_ms = spawn_ms + wait_ms
    rss_bytes = int(ru.ru_maxrss) if sys.platform == "darwin" else int(ru.ru_maxrss) * 1024
    return {
        "total": total_ms,
        "sub_stages": [spawn_ms, wait_ms],
        "ru_maxrss_bytes": rss_bytes,
        "outer_wait4_ru_maxrss_bytes": rss_bytes,
        "rss_source": "outer_wait4",
        "rc": rc,
        "receipt_bytes": len(raw),
    }


def _summarize_b4_series(name: str, samples: list[dict[str, Any]]) -> dict[str, Any]:
    totals = [float(s["total"]) for s in samples]
    rss_vals = [int(s["ru_maxrss_bytes"]) for s in samples]
    p50 = nearest_rank(totals, 0.50)
    p95 = nearest_rank(totals, 0.95)
    p_max = max(totals)
    return {
        "name": name,
        "expected_samples": len(samples),
        "quantile": 0.95,
        "reported_quantile": p95,
        "summary": {
            "p50_ms": round(p50, 4),
            "p95_ms": round(p95, 4),
            "max_ms": round(p_max, 4),
            "max_outer_wait4_ru_maxrss_bytes": max(rss_vals),
            "median_outer_wait4_ru_maxrss_bytes": int(nearest_rank([float(x) for x in rss_vals], 0.50)),
        },
        "samples": samples,
    }


def run_b4_timed_window(
    cand: Mapping[str, Any],
    *,
    window_index: int,
    warm_samples: int = 30,
) -> dict[str, Any]:
    """Execute one independent serial B4_timed window in a fresh empty private directory."""
    exec_bin = str(cand["exec_bin"])
    receipt_fd_flag = str(cand["receipt_fd_flag"])
    ncpu = os.cpu_count() or 1
    load_before = list(os.getloadavg())
    env = base_env()

    with tempfile.TemporaryDirectory(prefix=f"hx_b4_timed_w{window_index}_") as run_dir_str:
        run_dir = Path(run_dir_str)
        ctrl_lease = run_dir / "lease_control"
        ctrl_lease.mkdir(mode=0o700)
        ctrl_fdir = run_dir / "forensics_control"
        ctrl_fdir.mkdir(mode=0o700)

        exp_lease = run_dir / "lease_explicit"
        exp_lease.mkdir(mode=0o700)
        exp_fdir = run_dir / "forensics_explicit"
        exp_fdir.mkdir(mode=0o700)

        # Pause 10 ms after mkdir so any start+discard (mkdir+rmdir) inside forensic dirs advances st_mtime_ns.
        time.sleep(0.01)
        ctrl_mtime_before = ctrl_fdir.stat().st_mtime_ns
        exp_mtime_before = exp_fdir.stat().st_mtime_ns

        # Arm 1: Matched no-explicit-timeout control (1 cold + warm_samples warm)
        ctrl_first = [_run_b4_timed_sample(exec_bin, receipt_fd_flag, ctrl_lease, ctrl_fdir, explicit_180_900=False, env=env)]
        ctrl_first[0]["index"] = 0
        ctrl_warm: list[dict[str, Any]] = []
        for idx in range(warm_samples):
            row = _run_b4_timed_sample(exec_bin, receipt_fd_flag, ctrl_lease, ctrl_fdir, explicit_180_900=False, env=env)
            row["index"] = idx
            ctrl_warm.append(row)
        ctrl_mtime_after = ctrl_fdir.stat().st_mtime_ns
        ctrl_probe_entries = sorted(p.name for p in ctrl_fdir.iterdir())
        ctrl_leftover_leases = sorted(os.listdir(ctrl_lease))

        # Arm 2: Explicit --idle-timeout 180 --wall-timeout 900 (1 cold + warm_samples warm)
        exp_first = [_run_b4_timed_sample(exec_bin, receipt_fd_flag, exp_lease, exp_fdir, explicit_180_900=True, env=env)]
        exp_first[0]["index"] = 0
        exp_warm: list[dict[str, Any]] = []
        for idx in range(warm_samples):
            row = _run_b4_timed_sample(exec_bin, receipt_fd_flag, exp_lease, exp_fdir, explicit_180_900=True, env=env)
            row["index"] = idx
            exp_warm.append(row)
        exp_mtime_after = exp_fdir.stat().st_mtime_ns
        exp_probe_entries = sorted(p.name for p in exp_fdir.iterdir())
        exp_leftover_leases = sorted(os.listdir(exp_lease))

        # Read-only 0500 forensic-dir canary on /usr/bin/true (separate from timed samples):
        # if hx-probe ever attempted speculative staging, mkdir would fail EACCES and emit stderr.
        ro_fdir = run_dir / "forensics_ro_canary"
        ro_fdir.mkdir(mode=0o500)
        try:
            rc_ro_ctrl, _, err_ro_ctrl, _ = run_simple(
                [exec_bin, "--lease-dir", str(ctrl_lease), "--forensic-dir", str(ro_fdir), "--", TRUE_BIN],
                env=env,
            )
            rc_ro_exp, _, err_ro_exp, _ = run_simple(
                [exec_bin, "--lease-dir", str(exp_lease), "--forensic-dir", str(ro_fdir), "--idle-timeout", "180", "--wall-timeout", "900", "--", TRUE_BIN],
                env=env,
            )
        finally:
            ro_fdir.chmod(0o700)

        ctrl_zero_ok, ctrl_zero_detail = evaluate_zero_probe_starts(
            mtime_before_ns=ctrl_mtime_before,
            mtime_after_ns=ctrl_mtime_after,
            leftover_entries=ctrl_probe_entries,
            readonly_canary_rc=rc_ro_ctrl,
            readonly_canary_stderr=err_ro_ctrl,
        )
        exp_zero_ok, exp_zero_detail = evaluate_zero_probe_starts(
            mtime_before_ns=exp_mtime_before,
            mtime_after_ns=exp_mtime_after,
            leftover_entries=exp_probe_entries,
            readonly_canary_rc=rc_ro_exp,
            readonly_canary_stderr=err_ro_exp,
        )

        # Positive probe-start control on short-deadline sleeper (separate from timed true samples)
        pos_fdir = run_dir / "forensics_sleeper_pos"
        pos_fdir.mkdir(mode=0o700)
        time.sleep(0.01)
        pos_mtime_before = pos_fdir.stat().st_mtime_ns
        rc_pos, _, _, raw_pos, ms_pos = run_with_receipt_pipe(
            [
                exec_bin,
                "--idle-timeout", "5.0",
                "--wall-timeout", "0.60",
                "--kill-grace", "0.25",
                "--forensics", "auto",
                "--forensic-budget", "0.25",
                "--forensic-dir", str(pos_fdir),
                "--", PY, "-B", "-c", "import time; time.sleep(5)",
            ],
            env=env,
            receipt_fd_flag=receipt_fd_flag,
            timeout_s=8.0,
        )
        pos_mtime_after = pos_fdir.stat().st_mtime_ns
        pos_dirs = sorted(p.name for p in pos_fdir.iterdir() if p.name.startswith("headless-forensics-"))
        pos_obj, pos_errs = parse_v2_receipt_frame(raw_pos)
        positive_probe_started = (
            rc_pos == 125
            and pos_mtime_after != pos_mtime_before
            and len(pos_dirs) >= 1
            and pos_obj is not None
            and not pos_errs
            and pos_obj.get("exit_code") == 125
        )

    load_after = list(os.getloadavg())
    quiescent = (load_before[0] <= ncpu * 1.5) and (load_after[0] <= ncpu * 1.5)

    # Paired index-by-index differences (explicit_warm[i] - control_warm[i]); never marginal quantile subtraction.
    paired_deltas = [
        round(float(exp_warm[i]["total"]) - float(ctrl_warm[i]["total"]), 6)
        for i in range(warm_samples)
    ]

    windows = [
        _summarize_b4_series("B4_timed_control_first", ctrl_first),
        _summarize_b4_series("B4_timed_control_warm", ctrl_warm),
        _summarize_b4_series("B4_timed_180_900_first", exp_first),
        _summarize_b4_series("B4_timed_180_900_warm", exp_warm),
    ]
    return {
        "schema_version": SUPPLEMENT_SCHEMA_VERSION,
        "supplement_version": SUPPLEMENT_VERSION,
        "kind": "bench_b4_timed_window",
        "window_index": window_index,
        "run_dir_basename": Path(run_dir_str).name,
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "host": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "ncpu": ncpu,
            "loadavg_before": [round(x, 3) for x in load_before],
            "loadavg_after": [round(x, 3) for x in load_after],
            "quiescence": "CLEAN" if quiescent else "DIRTY",
        },
        "artifacts": {
            "exec_bin_bytes": Path(exec_bin).stat().st_size,
            "exec_bin_sha256": sha256_file(Path(exec_bin)),
        },
        "probe_controls": {
            "control_zero_probe_starts_verified": ctrl_zero_ok,
            "control_zero_probe_detail": ctrl_zero_detail,
            "explicit_zero_probe_starts_verified": exp_zero_ok,
            "explicit_zero_probe_detail": exp_zero_detail,
            "control_probe_starts_on_true": 0 if ctrl_zero_ok else max(1, len(ctrl_probe_entries)),
            "explicit_probe_starts_on_true": 0 if exp_zero_ok else max(1, len(exp_probe_entries)),
            "control_leftover_leases": ctrl_leftover_leases,
            "explicit_leftover_leases": exp_leftover_leases,
            "positive_sleeper_probe_started": positive_probe_started,
            "positive_sleeper_rc": rc_pos,
            "positive_sleeper_elapsed_ms": round(ms_pos, 2),
            "positive_sleeper_dirs": pos_dirs,
        },
        "paired_warm_delta_ms": {
            "method": "paired_sample_index_difference_not_marginal_quantile_subtraction",
            "p50_ms": round(nearest_rank(paired_deltas, 0.50), 4),
            "p95_ms": round(nearest_rank(paired_deltas, 0.95), 4),
            "min_ms": round(min(paired_deltas), 4),
            "max_ms": round(max(paired_deltas), 4),
            "raw_deltas": paired_deltas,
        },
        "rss_separation_note": "ru_maxrss_bytes reflects outer os.wait4; keep separate from wrapper RUSAGE_SELF.",
        "windows": windows,
    }


def run_b4_timed_protocol(
    cand: Mapping[str, Any],
    *,
    out_dir: Path,
    window_count: int = 3,
    warm_samples: int = 30,
) -> dict[str, Any]:
    if window_count < 1:
        raise ValueError("window_count must be >= 1")
    if out_dir.exists() and any(out_dir.iterdir()):
        raise ValueError(f"B4_timed requires a fresh empty output directory: {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)

    window_files: list[str] = []
    quiescence_states: list[str] = []
    for idx in range(1, window_count + 1):
        payload = run_b4_timed_window(cand, window_index=idx, warm_samples=warm_samples)
        fname = f"b4_timed_window_{idx}.json"
        atomic_write_json(out_dir / fname, payload)
        window_files.append(fname)
        quiescence_states.append(payload["host"]["quiescence"])

    summary = {
        "schema_version": SUPPLEMENT_SCHEMA_VERSION,
        "supplement_version": SUPPLEMENT_VERSION,
        "kind": "bench_b4_timed_summary",
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "window_count": window_count,
        "warm_samples": warm_samples,
        "window_files": window_files,
        "quiescence_states": quiescence_states,
        "all_windows_clean": all(q == "CLEAN" for q in quiescence_states),
        "single_window_sub_0_5ms_claim_permitted": False,
    }
    atomic_write_json(out_dir / "b4_timed_summary.json", summary)
    return summary


# ---------------------------------------------------------------------------
# CLI entrypoint
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    pm = sub.add_parser("manifest", help="Build or validate a Route A v2 product manifest.")
    pm.add_argument("--check", default=None, help="Validate an existing manifest JSON path.")
    pm.add_argument("--no-file-checks", action="store_true", help="Validate manifest schema only without checking paths.")
    pm.add_argument("--out", default=None, help="Write materialized product manifest JSON to path.")
    pm.add_argument("--exec-bin", default=None)
    pm.add_argument("--run-bin", default=None)
    pm.add_argument("--hook-bin", default=None)
    pm.add_argument("--fault-bin", default=None)
    pm.add_argument("--cargo-lock", default=None)
    pm.add_argument("--src-dir", default=None)

    pv = sub.add_parser("verify", help="Run the 5 compulsory v2 verification supplement cases.")
    pv.add_argument("--candidate", required=True, help="Path to validated v2 product manifest JSON.")
    pv.add_argument("--out", required=True, help="Output path for verify_supplement.json.")

    pb = sub.add_parser("bench-b4-timed", help="Run the 3-window quiescent serial B4_timed protocol.")
    pb.add_argument("--candidate", required=True, help="Path to validated v2 product manifest JSON.")
    pb.add_argument("--out-dir", required=True, help="Fresh empty output directory for window JSONs.")
    pb.add_argument("--windows", type=int, default=3, help="Number of independent serial windows (default: 3).")
    pb.add_argument("--warm-samples", type=int, default=30, help="Warm samples per arm per window (default: 30).")
    return ap


def main(argv: list[str] | None = None) -> int:
    ns = build_parser().parse_args(argv)
    if ns.cmd == "manifest":
        if ns.check:
            try:
                data = load_product_manifest(Path(ns.check), check_files=not ns.no_file_checks)
            except (OSError, ValueError, json.JSONDecodeError, StrictJsonError) as exc:
                sys.stderr.write(f"ERROR: {exc}\n")
                return 1
            sys.stdout.write(json.dumps({"ok": True, "receipt_mode": data["receipt_mode"], "qa10_contract": data["qa10_contract"]}) + "\n")
            return 0
        if not (ns.out and ns.exec_bin and ns.run_bin and ns.hook_bin and ns.fault_bin):
            sys.stderr.write("ERROR: manifest creation requires --out, --exec-bin, --run-bin, --hook-bin, and --fault-bin\n")
            return 2
        manifest: dict[str, Any] = {
            "schema_version": 1,
            "manifest_profile": "route-a-v2",
            "exec_bin": str(Path(ns.exec_bin).resolve()),
            "run_bin": str(Path(ns.run_bin).absolute()),
            "hook_bin": str(Path(ns.hook_bin).absolute()),
            "fault_bin": str(Path(ns.fault_bin).resolve()),
            "receipt_mode": "fd",
            "receipt_fd_flag": "--receipt-fd",
            "shared_pipe_arbiter": True,
            "qa10_contract": "stream_commit",
        }
        if ns.cargo_lock:
            manifest["cargo_lock"] = str(Path(ns.cargo_lock).resolve())
        if ns.src_dir:
            manifest["src_dir"] = str(Path(ns.src_dir).resolve())
        errs = validate_product_manifest(manifest, check_files=not ns.no_file_checks)
        if errs:
            sys.stderr.write("ERROR: " + "; ".join(errs) + "\n")
            return 1
        atomic_write_json(Path(ns.out), manifest)
        sys.stdout.write(json.dumps({"ok": True, "out": str(Path(ns.out).resolve())}) + "\n")
        return 0

    try:
        cand = load_product_manifest(Path(ns.candidate), check_files=True)
    except (OSError, ValueError, json.JSONDecodeError, StrictJsonError) as exc:
        sys.stderr.write(f"ERROR: {exc}\n")
        return 2

    if ns.cmd == "verify":
        payload = run_verify_supplement(cand)
        atomic_write_json(Path(ns.out), payload)
        ok = payload["failed_count"] == 0 and payload["passed_count"] == len(EXPECTED_SUPPLEMENT_VERIFY_IDS)
        sys.stdout.write(
            json.dumps({
                "ok": ok,
                "schema_version": payload["schema_version"],
                "passed": payload["passed_count"],
                "total": payload["executed_test_count"],
                "failed_ids": payload["failed_ids"],
            }) + "\n"
        )
        return 0 if ok else 1

    if ns.cmd == "bench-b4-timed":
        try:
            summary = run_b4_timed_protocol(
                cand,
                out_dir=Path(ns.out_dir),
                window_count=ns.windows,
                warm_samples=ns.warm_samples,
            )
        except ValueError as exc:
            sys.stderr.write(f"ERROR: {exc}\n")
            return 2
        sys.stdout.write(json.dumps(summary, indent=2) + "\n")
        return 0 if summary["all_windows_clean"] else 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
