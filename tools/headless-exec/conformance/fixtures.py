#!/usr/bin/env python3
"""Pinned fault fixtures, --fixture-fd protocol, and isolated CLI staging helpers.

Standard-library only. Owns external fault scripts, marker/observation names,
syscall stimuli, per-key parameters, W1/hook PATH shims, and Rust U method join
metadata. Never imports the tested product implementation.
"""

from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import os
import pty
import select
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import termios
import time
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

BASELINE_REV = "24c06e4135f7634e0abac927d6c194161daa3df1"
INTEGRATION_REV = "50bf20e42e0f32b537e865b032f5c58ff9d92a03"
FIXTURE_PROTOCOL_VERSION = 1

W1_WRAPPER_SHA256 = "d5d6a668adfd482129fac27db4e6717bf9cba1aa12fce02cb350513820a188bb"

REFERENCE_SHA256: Mapping[str, Mapping[str, str]] = MappingProxyType({
    "headless_exec.py": MappingProxyType({
        "baseline": "ed61ba49e43ed42840b454b5125c3c3078d3afe40c2e597d3d15db9c59b33469",
        "integration": "ed61ba49e43ed42840b454b5125c3c3078d3afe40c2e597d3d15db9c59b33469",
    }),
    "headless_hook.py": MappingProxyType({
        "baseline": "b1fc59d1d174d93470221d4831a8c688ddc333b197d23c048435f94c267d1550",
        "integration": "b1fc59d1d174d93470221d4831a8c688ddc333b197d23c048435f94c267d1550",
    }),
    "test_headless_exec.py": MappingProxyType({
        "baseline": "63b68b586fe07faea1af3912b81c71ac6b3585326b11746f6e8c6e0d9106f0da",
        "integration": "7c0babebefaf38f0dc08b62e6b56d2dee502d4e1b7919385f82740d68b14a4d2",
    }),
    "test_headless_hook.py": MappingProxyType({
        "baseline": "3189837d7d4895122f8f77d48bd42d775d64c9a59cea91a37eec9f9b486f90ae",
        "integration": "3189837d7d4895122f8f77d48bd42d775d64c9a59cea91a37eec9f9b486f90ae",
    }),
})

W1_USAGE_TEXT = (
    "Usage:\n"
    "  headless-run <command> [args...]\n"
    "  headless-run [headless-exec flags...] -- <command> [args...]\n"
    "  headless-run --reap\n"
    "\n"
    "Runs <command> through headless-exec with automatic startup reaping of stale\n"
    "crash/restart orphan leases, zero controlling TTY (/dev/tty -> ENXIO),\n"
    "non-interactive environment defaults, and dual-clock -PGID timeouts.\n"
    "\n"
    "Environment overrides:\n"
    "  HEADLESS_IDLE_TIMEOUT  (default: 180)\n"
    "  HEADLESS_WALL_TIMEOUT  (default: 900)\n"
    "  HEADLESS_ENV_MODE      (default: baseline; set 'clean' for strict PATH/HOME isolation)\n"
    "  HEADLESS_LEASE_DIR     (default: ~/.local/state/headless-exec/leases)\n"
)

W1_ERR_MISSING_SEP = (
    "[headless-run] error: flags before the command require '--' separator "
    "(e.g. headless-run --idle-timeout 60 -- cargo test)\n"
)
W1_ERR_MISSING_CMD = "[headless-run] error: missing command to execute\n"
W1_WARN_UNRESOLVED_FMT = (
    "[headless-run] warning: unresolved stale lease(s) in %s (run `headless-run --reap` to inspect)\n"
)

SAFE_DEFAULT_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"

TTY_PROBE_CODE = (
    "import errno, json, os, sys\n"
    "dev_tty_errno = None\n"
    "try:\n"
    "    fd = os.open('/dev/tty', os.O_RDWR)\n"
    "    os.close(fd)\n"
    "except OSError as exc:\n"
    "    dev_tty_errno = exc.errno\n"
    "print(json.dumps({\n"
    "    'isatty': [sys.stdin.isatty(), sys.stdout.isatty(), sys.stderr.isatty()],\n"
    "    'dev_tty_errno': dev_tty_errno,\n"
    "}))\n"
)

INTERACTIVE_TTY_BLOCKER_CODE = (
    "import os, sys, time\n"
    "print('0 passed, 3 failed', flush=True)\n"
    "try:\n"
    "    fd = os.open('/dev/tty', os.O_RDWR)\n"
    "    os.read(fd, 1)\n"
    "    time.sleep(30)\n"
    "except OSError:\n"
    "    if sys.stdin.read(1) == '':\n"
    "        sys.exit(1)\n"
    "sys.exit(0)\n"
)


def atomic_pid_writer_snippet(
    pid_file: Path,
    *,
    spawn_grandchild: bool,
    sig_ign_grandchild: bool,
    tail_action: str,
) -> str:
    """Inline Python workload that optionally spawns a grandchild and writes PIDs atomically."""
    gc_code = (
        "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"
        if sig_ign_grandchild
        else "import time; time.sleep(60)"
    )
    spawn_block = (
        f"gp = subprocess.Popen([sys.executable, '-c', {gc_code!r}])\n"
        if spawn_grandchild
        else "gp = None\n"
    )
    return (
        "import json, os, subprocess, sys, time\n"
        f"pid_file = {str(pid_file)!r}\n"
        f"{spawn_block}"
        "payload = {'headless_pid': os.getppid(), 'child_pid': os.getpid(), 'grandchild_pid': gp.pid if gp else None}\n"
        "tmp = pid_file + '.tmp'\n"
        "with open(tmp, 'w', encoding='utf-8') as fh:\n"
        "    json.dump(payload, fh)\n"
        "    fh.flush()\n"
        "    os.fsync(fh.fileno())\n"
        "os.replace(tmp, pid_file)\n"
        f"{tail_action}\n"
    )


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def verify_reference_dir(reference_dir: Path) -> dict[str, Any]:
    """Verify exact SHA-256 digests of the reference Python baseline/integration files."""
    if not reference_dir.is_dir():
        raise ValueError(f"Reference directory does not exist: {reference_dir}")
    hashes: dict[str, str] = {}
    selector_isolation_fix = False
    for filename, allowed in REFERENCE_SHA256.items():
        target = reference_dir / filename
        if not target.is_file():
            raise ValueError(f"Missing required reference file: {filename}")
        actual = sha256_file(target)
        hashes[filename] = actual
        if actual == allowed["baseline"]:
            continue
        if actual == allowed["integration"]:
            if filename == "test_headless_exec.py":
                selector_isolation_fix = True
            continue
        raise ValueError(
            f"Reference file digest drift for {filename}: got {actual}, "
            f"expected baseline {allowed['baseline']} or integration {allowed['integration']}"
        )
    return {
        "reference_dir": str(reference_dir.resolve()),
        "hashes": hashes,
        "selector_isolation_fix": selector_isolation_fix,
        "test_suite_revision": INTEGRATION_REV if selector_isolation_fix else BASELINE_REV,
    }


def verify_wrapper_file(wrapper_path: Path) -> str:
    """Verify the private scratch W1 wrapper matches the pinned SHA-256."""
    if not wrapper_path.is_file():
        raise ValueError(f"Wrapper file does not exist: {wrapper_path}")
    actual = sha256_file(wrapper_path)
    if actual != W1_WRAPPER_SHA256:
        raise ValueError(
            f"Wrapper SHA-256 mismatch: got {actual}, expected {W1_WRAPPER_SHA256}"
        )
    return actual


# ---------------------------------------------------------------------------
# Pinned --fixture-fd LF-delimited UTF-8 JSON framing protocol
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FaultPoint:
    point: str
    stimulus: str
    params: tuple[tuple[str, Any], ...] = ()
    hold: bool = False
    expected_observations: tuple[str, ...] = ()

    def params_dict(self) -> dict[str, Any]:
        return dict(self.params)


@dataclass(frozen=True)
class FaultScript:
    case_id: str
    variant_key: str
    backend: str
    family: str
    points: tuple[FaultPoint, ...]
    driver_actions: tuple[str, ...] = ()
    forbidden_points: tuple[str, ...] = ()
    expects_done: bool = True

    def to_metadata(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "variant_key": self.variant_key,
            "backend": self.backend,
            "family": self.family,
            "points": [
                {
                    "point": p.point,
                    "stimulus": p.stimulus,
                    "params": dict(p.params),
                    "hold": p.hold,
                    "expected_observations": list(p.expected_observations),
                }
                for p in self.points
            ],
            "driver_actions": list(self.driver_actions),
            "forbidden_points": list(self.forbidden_points),
            "expects_done": self.expects_done,
        }


@dataclass(frozen=True)
class FixtureEvent:
    id: str
    key: str
    seq: int
    point: str
    values: dict[str, Any]


class FixtureProtocolError(RuntimeError):
    """Raised when --fixture-fd framing, ordering, or identity is violated."""


class FixtureSession:
    """Nonblocking observer side of the --fixture-fd LF-delimited JSON socketpair.

    Protocol contract (V1):
    - Transport: inherited local socketpair(AF_UNIX, SOCK_STREAM), LF-delimited UTF-8 JSON.
    - Driver -> SUT handshake: {"id", "key", "backend", "root"}\\n
      (no expected outputs or oracle strings are ever sent to the SUT).
    - SUT -> Driver observations: {"id", "key", "seq", "point", "values"}\\n
      with strictly increasing integer seq starting at 1.
    - Driver -> SUT barrier release: {"seq", "action": "release"}\\n
    """

    def __init__(self, case_id: str, variant_key: str, backend: str, root: Path) -> None:
        self.case_id = case_id
        self.variant_key = variant_key
        self.backend = backend
        self.root = root.resolve()
        self._parent_sock, self._child_sock = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        os.set_inheritable(self._child_sock.fileno(), True)
        os.set_blocking(self._parent_sock.fileno(), False)
        self._recv_buf = bytearray()
        self._last_seq = 0
        self.events: list[FixtureEvent] = []
        self._eof = False
        self._child_closed = False

    @property
    def child_fd(self) -> int:
        return self._child_sock.fileno()

    def close_child_side(self) -> None:
        if not self._child_closed:
            self._child_closed = True
            self._child_sock.close()

    def send_handshake(self) -> None:
        payload = {
            "id": self.case_id,
            "key": self.variant_key,
            "backend": self.backend,
            "root": str(self.root),
        }
        self._send_line(payload)

    def send_release(self, seq: int) -> None:
        self._send_line({"seq": seq, "action": "release"})

    def _send_line(self, payload: dict[str, Any]) -> None:
        raw = (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")
        view = memoryview(raw)
        sent = 0
        deadline = time.monotonic() + 2.0
        while sent < len(view):
            try:
                n = self._parent_sock.send(view[sent:])
            except BlockingIOError:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise FixtureProtocolError("Timed out writing --fixture-fd command")
                select.select([], [self._parent_sock], [], min(0.02, remaining))
                continue
            if n <= 0:
                raise FixtureProtocolError("Short write on --fixture-fd socketpair")
            sent += n

    def _parse_buffered_lines(self) -> list[FixtureEvent]:
        parsed: list[FixtureEvent] = []
        while True:
            nl = self._recv_buf.find(b"\n")
            if nl < 0:
                break
            line = bytes(self._recv_buf[:nl])
            del self._recv_buf[: nl + 1]
            if not line.strip():
                raise FixtureProtocolError("Empty LF frame on --fixture-fd")
            try:
                obj = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise FixtureProtocolError(f"Malformed JSON frame on --fixture-fd: {exc}") from exc
            if not isinstance(obj, dict):
                raise FixtureProtocolError("Fixture frame must be a JSON object")
            required = {"id", "key", "seq", "point", "values"}
            if set(obj.keys()) != required:
                raise FixtureProtocolError(f"Unexpected fixture frame keys: {sorted(obj.keys())}")
            if obj["id"] != self.case_id or obj["key"] != self.variant_key:
                raise FixtureProtocolError(
                    f"Mismatched fixture identity: got ({obj['id']}, {obj['key']}), "
                    f"expected ({self.case_id}, {self.variant_key})"
                )
            seq = obj["seq"]
            if not isinstance(seq, int) or isinstance(seq, bool) or seq != self._last_seq + 1:
                raise FixtureProtocolError(
                    f"Non-monotonic fixture seq: got {seq!r}, expected {self._last_seq + 1}"
                )
            point = obj["point"]
            values = obj["values"]
            if not isinstance(point, str) or not point:
                raise FixtureProtocolError(f"Invalid fixture point name: {point!r}")
            if not isinstance(values, dict):
                raise FixtureProtocolError(f"Fixture values must be a JSON object: {values!r}")
            self._last_seq = seq
            ev = FixtureEvent(id=obj["id"], key=obj["key"], seq=seq, point=point, values=values)
            self.events.append(ev)
            parsed.append(ev)
        return parsed

    def poll_events(self, timeout_s: float = 0.02) -> list[FixtureEvent]:
        if self._eof:
            return []
        ready, _, _ = select.select([self._parent_sock], [], [], max(0.0, timeout_s))
        if not ready:
            return []
        while True:
            try:
                chunk = self._parent_sock.recv(65536)
            except BlockingIOError:
                break
            except ConnectionResetError:
                self._eof = True
                break
            if not chunk:
                self._eof = True
                break
            self._recv_buf.extend(chunk)
        return self._parse_buffered_lines()

    def wait_for_point(self, point_name: str, deadline: float) -> FixtureEvent:
        for ev in self.events:
            if ev.point == point_name:
                return ev
        while time.monotonic() < deadline:
            remaining = max(0.0, deadline - time.monotonic())
            for ev in self.poll_events(min(0.02, remaining)):
                if ev.point == point_name:
                    return ev
            if self._eof:
                break
        raise FixtureProtocolError(
            f"Timed out waiting for fixture point {point_name!r}; "
            f"observed={[e.point for e in self.events]}"
        )

    def drain_until_eof(self, deadline: float) -> list[FixtureEvent]:
        while not self._eof and time.monotonic() < deadline:
            remaining = max(0.0, deadline - time.monotonic())
            self.poll_events(min(0.02, remaining))
        if self._recv_buf:
            raise FixtureProtocolError(
                f"Truncated trailing fixture frame without LF: {bytes(self._recv_buf)!r}"
            )
        return list(self.events)

    def close(self) -> None:
        self.close_child_side()
        try:
            self._parent_sock.close()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Pinned finite fault scripts for every F variant in cases.json
# ---------------------------------------------------------------------------


def _build_fault_scripts() -> Mapping[tuple[str, str], FaultScript]:
    scripts: dict[tuple[str, str], FaultScript] = {}

    def add(script: FaultScript) -> None:
        key = (script.case_id, script.variant_key)
        if key in scripts:
            raise ValueError(f"Duplicate fault script key: {key}")
        scripts[key] = script

    # 11. test_missing_system_temp_preserves_timeout_with_forensics_auto_and_off
    for mode in ("auto", "off"):
        add(FaultScript(
            case_id="HeadlessExecTests.test_missing_system_temp_preserves_timeout_with_forensics_auto_and_off",
            variant_key=f"mode_{mode}",
            backend="native",
            family="tmp-lookup",
            points=(
                FaultPoint(
                    point="tempfile.gettempdir",
                    stimulus="fail_gettempdir",
                    params=(("errno", errno.ENOENT), ("message", "no temp"), ("mode", mode)),
                    hold=False,
                    expected_observations=("called",),
                ),
                FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code", "outcome")),
            ),
            forbidden_points=("tempfile.gettempdir",) if mode == "off" else (),
        ))

    # 12. test_cli_success_waits_for_delayed_speculative_disposal
    for b in ("native", "selector"):
        add(FaultScript(
            case_id="HeadlessExecTests.test_cli_success_waits_for_delayed_speculative_disposal",
            variant_key=b,
            backend=b,
            family="dispose",
            points=(
                FaultPoint(
                    point="unlink-entered",
                    stimulus="delay_unlink_tree_json",
                    params=(("delay_ms", 350), ("emit_stdout", "disposed speculative evidence\n"), ("force_selector", b == "selector")),
                    hold=False,
                    expected_observations=("path",),
                ),
                FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code", "outcome")),
            ),
        ))

    # 13. test_cli_stalled_speculative_unlink_preserves_completed_receipt
    for b in ("native", "selector"):
        add(FaultScript(
            case_id="HeadlessExecTests.test_cli_stalled_speculative_unlink_preserves_completed_receipt",
            variant_key=b,
            backend=b,
            family="dispose",
            points=(
                FaultPoint(
                    point="unlink-entered",
                    stimulus="stall_unlink_tree_json",
                    params=(("force_selector", b == "selector"),),
                    hold=True,
                    expected_observations=("path",),
                ),
                FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code", "outcome")),
            ),
            driver_actions=("retain_hold_through_teardown_cutoff",),
        ))

    # 14. test_cli_signal_interrupts_stalled_speculative_unlink_without_receipt
    for b in ("native", "selector"):
        for sig_name, sig_num in (("sigterm", int(signal.SIGTERM)), ("sigint", int(signal.SIGINT))):
            add(FaultScript(
                case_id="HeadlessExecTests.test_cli_signal_interrupts_stalled_speculative_unlink_without_receipt",
                variant_key=f"{b}_{sig_name}",
                backend=b,
                family="dispose",
                points=(
                    FaultPoint(
                        point="unlink-entered",
                        stimulus="stall_unlink_tree_json",
                        params=(("force_selector", b == "selector"), ("signal", sig_num)),
                        hold=True,
                        expected_observations=("path",),
                    ),
                    FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code", "outcome")),
                ),
                driver_actions=(f"wait:unlink-entered", f"send_signal:{sig_name}", "retain_hold"),
            ))

    # 15. test_invalidated_probe_reports_cleanup_failure_after_activity
    for b in ("native", "selector"):
        add(FaultScript(
            case_id="HeadlessExecTests.test_invalidated_probe_reports_cleanup_failure_after_activity",
            variant_key=b,
            backend=b,
            family="dispose",
            points=(
                FaultPoint(
                    point="unlink-entered",
                    stimulus="fail_unlink_tree_json",
                    params=(("errno", errno.EIO), ("message", "unlink failed"), ("force_selector", b == "selector")),
                    hold=False,
                    expected_observations=("path",),
                ),
                FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code", "outcome")),
            ),
        ))

    # 16. test_signals_and_reader_recovery_when_both_streams_are_full
    for b in ("native", "selector"):
        for sig_k, sig_num in (("recover", None), ("sigterm", int(signal.SIGTERM)), ("sigint", int(signal.SIGINT))):
            add(FaultScript(
                case_id="HeadlessExecTests.test_signals_and_reader_recovery_when_both_streams_are_full",
                variant_key=f"{b}_{sig_k}",
                backend=b,
                family="drain",
                points=(
                    FaultPoint(
                        point="drain",
                        stimulus="observe_teardown_clock_wait",
                        params=(("force_selector", b == "selector"), ("signal", sig_num)),
                        hold=False,
                        expected_observations=("phase",),
                    ),
                    FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code", "outcome")),
                ),
                driver_actions=(
                    "prefill_both_pipes",
                    "wait:drain",
                    "recover_both_readers" if sig_k == "recover" else f"send_signal:{sig_k}",
                ),
            ))

    # 17. test_real_shared_pipe_priority_dispatch_and_full_cutoff_on_both_pollers (6 cells)
    for b in ("native", "selector"):
        for mode in ("priority_first", "dispatch_first", "full_through_cutoff"):
            actions = ["wait:ready", "check_alias_fl", "rival_fill_pipe", "check_alias_fl_nonblock"]
            if mode == "priority_first":
                actions.extend(["wait:note", "assert_not_dispatched", "release:ready", "recover_reader"])
            elif mode == "dispatch_first":
                actions.extend(["release:ready", "wait:dispatched", "assert_not_returned", "wait:note", "recover_reader"])
            else:
                actions.extend(["release:ready", "wait:dispatched", "assert_not_returned", "wait:note", "wait_exit_then_drain"])
            add(FaultScript(
                case_id="HeadlessExecTests.test_real_shared_pipe_priority_dispatch_and_full_cutoff_on_both_pollers",
                variant_key=f"{b}_{mode}",
                backend=b,
                family="pipe-ticket",
                points=(
                    FaultPoint(
                        point="ready",
                        stimulus="gate_first_pollout_and_force_shared_blocking_fallback",
                        params=(("force_selector", b == "selector"), ("deny_proc_self_fd_reopen", True), ("mode", mode)),
                        hold=True,
                        expected_observations=("fd",),
                    ),
                    FaultPoint(
                        point="dispatched",
                        stimulus="observe_ordinary_write_entry",
                        params=(("tags", ("O", "E")),),
                        hold=False,
                        expected_observations=("tag",),
                    ),
                    FaultPoint(
                        point="returned",
                        stimulus="observe_ordinary_write_return",
                        hold=False,
                        expected_observations=("bytes",),
                    ),
                    FaultPoint(
                        point="note",
                        stimulus="observe_priority_warning",
                        params=(("match_substr", "outcome=wall_timeout"),),
                        hold=False,
                        expected_observations=("warning_bytes_len", "warning_text"),
                    ),
                    FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code", "outcome")),
                ),
                driver_actions=tuple(actions),
                forbidden_points=("dispatched",) if mode == "priority_first" else (("returned",) if mode == "full_through_cutoff" else ()),
            ))

    # 18. test_post_loop_outcome_sink_receipt_matrix (48 selector F + 6 native parent_died F = 54 F scripts)
    matrix_cases = [
        (0, 0, "completed"),
        (1, 23, "completed"),
        (2, 143, "completed"),
        (3, 124, "idle_timeout"),
        (4, 125, "wall_timeout"),
        (5, 129, "parent_died"),
        (6, 143, "signal_terminated"),
        (7, 130, "signal_terminated"),
    ]
    for b in ("native", "selector"):
        for idx, code, outcome in matrix_cases:
            if b == "native" and outcome != "parent_died":
                continue
            for want_receipt in (False, True):
                for sink in ("open", "full", "epipe"):
                    r_lbl = "receipt" if want_receipt else "noreceipt"
                    vk = f"{b}_c{idx}_{outcome}_rc{code}_{r_lbl}_{sink}"
                    pts: list[FaultPoint] = []
                    if b == "selector":
                        pts.append(FaultPoint(
                            point="backend_select",
                            stimulus="force_selector_loop",
                            params=(("force_selector", True),),
                            expected_observations=("backend",),
                        ))
                    if outcome == "parent_died":
                        pts.append(FaultPoint(
                            point="os.getppid",
                            stimulus="synthetic_ppid_reparent",
                            params=(("initial_real_ppid_reads", 1), ("after_ppid", 1)),
                            expected_observations=("reparented_ppid",),
                        ))
                    pts.append(FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code", "outcome")))
                    add(FaultScript(
                        case_id="HeadlessExecTests.test_post_loop_outcome_sink_receipt_matrix",
                        variant_key=vk,
                        backend=b,
                        family="matrix",
                        points=tuple(pts),
                        driver_actions=(f"prepare_stderr:{sink}",),
                    ))

    # 19. test_unlaunched_outcomes_share_bounded_priority_reporter (6 selector F scripts)
    for code in (125, 126, 127):
        for sink in ("open", "full"):
            add(FaultScript(
                case_id="HeadlessExecTests.test_unlaunched_outcomes_share_bounded_priority_reporter",
                variant_key=f"selector_rc{code}_{sink}",
                backend="selector",
                family="prelaunch",
                points=(
                    FaultPoint(
                        point="backend_select",
                        stimulus="force_selector_loop",
                        params=(("force_selector", True), ("expected_code", code)),
                        expected_observations=("backend",),
                    ),
                    FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code", "outcome")),
                ),
                driver_actions=(f"prepare_stderr:{sink}",),
            ))

    # 20. test_faulted_final_io_preserves_latch_and_filesystem_ownership (24 cells)
    for b in ("native", "selector"):
        for fault in ("fsync", "replace", "lease", "home"):
            for sig_k, sig_num in (("eio", None), ("sigterm", int(signal.SIGTERM)), ("sigint", int(signal.SIGINT))):
                hold = sig_num is not None
                add(FaultScript(
                    case_id="HeadlessExecTests.test_faulted_final_io_preserves_latch_and_filesystem_ownership",
                    variant_key=f"{b}_{fault}_{sig_k}",
                    backend=b,
                    family="final-io",
                    points=(
                        FaultPoint(
                            point="entered",
                            stimulus=f"final_io_{fault}",
                            params=(
                                ("force_selector", b == "selector"),
                                ("fault", fault),
                                ("errno", errno.EIO),
                                ("hold", hold),
                                ("signal", sig_num),
                            ),
                            hold=hold,
                            expected_observations=("path",),
                        ),
                        FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code", "outcome")),
                    ),
                    driver_actions=("wait:entered", f"send_signal:{sig_k}", "retain_hold") if hold else (),
                ))

    # 21. test_cancel_after_last_receipt_check_revokes_actual_rename_on_both_pollers (2 cells)
    for b in ("native", "selector"):
        add(FaultScript(
            case_id="HeadlessExecTests.test_cancel_after_last_receipt_check_revokes_actual_rename_on_both_pollers",
            variant_key=b,
            backend=b,
            family="revoke",
            points=(
                FaultPoint(
                    point="ready",
                    stimulus="hold_after_last_receipt_check_and_hold_temp_unlink",
                    params=(("force_selector", b == "selector"), ("hold_temp_unlink", True)),
                    hold=True,
                    expected_observations=("stage",),
                ),
                FaultPoint(
                    point="rename-result",
                    stimulus="observe_revoked_renameat_errno",
                    params=(("allowed_errnos", (errno.ENOTDIR, errno.ENOTSUP)),),
                    hold=False,
                    expected_observations=("revoked_is_fifo", "errno"),
                ),
                FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code", "outcome")),
            ),
            driver_actions=("wait:ready", "assert_no_rename_yet", "send_signal:sigterm", "wait:rename-result"),
        ))

    # 22. test_unlaunched_clean_home_failure_or_stall_is_in_both_reporters (4 cells)
    for b in ("native", "selector"):
        for mode in ("eio", "held"):
            hold = mode == "held"
            add(FaultScript(
                case_id="HeadlessExecTests.test_unlaunched_clean_home_failure_or_stall_is_in_both_reporters",
                variant_key=f"{b}_{mode}",
                backend=b,
                family="home-cleanup",
                points=(
                    FaultPoint(
                        point="cleanup-entered",
                        stimulus="clean_home_rmtree_fault",
                        params=(("force_selector", b == "selector"), ("hold", hold), ("errno", errno.EIO)),
                        hold=hold,
                        expected_observations=("home_path",),
                    ),
                    FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code", "outcome")),
                ),
                driver_actions=("retain_hold_through_teardown_cutoff",) if hold else (),
            ))

    # 23. test_wall_clipped_cleanup_still_gets_priority_window (4 cells)
    for b in ("native", "selector"):
        for r_k in ("noreceipt", "receipt"):
            add(FaultScript(
                case_id="HeadlessExecTests.test_wall_clipped_cleanup_still_gets_priority_window",
                variant_key=f"{b}_{r_k}",
                backend=b,
                family="clip",
                points=(
                    FaultPoint(
                        point="unlink-entered",
                        stimulus="stall_unlink_tree_json",
                        params=(("force_selector", b == "selector"), ("wall_timeout_s", 1.25), ("receipt", r_k == "receipt")),
                        hold=True,
                        expected_observations=("path",),
                    ),
                    FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code", "outcome")),
                ),
                driver_actions=("retain_hold_through_teardown_cutoff",),
            ))

    # 24. test_invalid_receipt_directory_does_not_replace_child_exit (4 selector F scripts)
    for r_k in ("dot", "root"):
        for sink in ("open", "full"):
            add(FaultScript(
                case_id="HeadlessExecTests.test_invalid_receipt_directory_does_not_replace_child_exit",
                variant_key=f"selector_{r_k}_{sink}",
                backend="selector",
                family="bad-receipt",
                points=(
                    FaultPoint(
                        point="backend_select",
                        stimulus="force_selector_loop",
                        params=(("force_selector", True), ("receipt_arg", "." if r_k == "dot" else "/")),
                        expected_observations=("backend",),
                    ),
                    FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code", "outcome")),
                ),
                driver_actions=(f"prepare_stderr:{sink}",),
            ))

    # 25. test_stalled_lease_setup_is_pending_and_never_releases_the_workload_gate
    for b in ("native", "selector"):
        add(FaultScript(
            case_id="HeadlessExecTests.test_stalled_lease_setup_is_pending_and_never_releases_the_workload_gate",
            variant_key=b,
            backend=b,
            family="lease-sync",
            points=(
                FaultPoint(
                    point="fsync",
                    stimulus="stall_dir_fsync",
                    params=(("force_selector", b == "selector"),),
                    hold=True,
                    expected_observations=("is_dir",),
                ),
                FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code", "outcome")),
            ),
            driver_actions=("retain_hold_through_wall_timeout",),
        ))

    # 26. test_released_gate_with_held_exec_confirmation_is_not_unlaunched
    for b in ("native", "selector"):
        add(FaultScript(
            case_id="HeadlessExecTests.test_released_gate_with_held_exec_confirmation_is_not_unlaunched",
            variant_key=b,
            backend=b,
            family="exec-confirm",
            points=(
                FaultPoint(
                    point="_wait_launch_pipe",
                    stimulus="delay_second_launch_pipe_wait_to_deadline",
                    params=(("force_selector", b == "selector"), ("delay_call_index", 2)),
                    hold=False,
                    expected_observations=("call_index",),
                ),
                FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code", "outcome")),
            ),
        ))

    # 27. test_selector_wall_timeout_keeps_evidence_after_stderr_progress (selector F)
    add(FaultScript(
        case_id="HeadlessExecTests.test_selector_wall_timeout_keeps_evidence_after_stderr_progress",
        variant_key="selector_wall_evidence",
        backend="selector",
        family="selector",
        points=(
            FaultPoint(
                point="backend_select",
                stimulus="force_selector_loop",
                params=(("force_selector", True),),
                expected_observations=("backend",),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code", "outcome")),
        ),
    ))

    # 40. test_reap_stale_leases_handles_large_70kb_lease_without_truncation (F)
    add(FaultScript(
        case_id="HeadlessExecTests.test_reap_stale_leases_handles_large_70kb_lease_without_truncation",
        variant_key="large_70kb_synthetic_boot_census",
        backend="native",
        family="large",
        points=(
            FaultPoint(
                point="capture_boot_id",
                stimulus="synthetic_boot_id",
                params=(("boot_id", "boottime:test.1"),),
                expected_observations=("boot_id",),
            ),
            FaultPoint(
                point="snapshot_ps_table",
                stimulus="synthetic_ps_table",
                params=(("rows", ((1, 1, 0, "Wed Dec 9 00:00:00 2026"),)),),
                expected_observations=("row_count",),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code",)),
        ),
    ))

    # 41. test_reap_stale_leases_retains_lease_and_exits_nonzero_when_ps_census_fails
    add(FaultScript(
        case_id="HeadlessExecTests.test_reap_stale_leases_retains_lease_and_exits_nonzero_when_ps_census_fails",
        variant_key="reap_stale_leases_retains_lease_and_exits_nonzero_when_ps_census_fails",
        backend="native",
        family="ps-fail",
        points=(
            FaultPoint(
                point="capture_boot_id",
                stimulus="synthetic_boot_id",
                params=(("boot_id", "boottime:test.1"),),
                expected_observations=("boot_id",),
            ),
            FaultPoint(
                point="snapshot_ps_table",
                stimulus="fail_ps_table",
                params=(("result", None),),
                expected_observations=("unavailable",),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code",)),
        ),
        forbidden_points=("killpg_with_grace",),
    ))

    # 42. test_reap_stale_leases_retains_lease_without_verified_identity_and_never_signals (F)
    add(FaultScript(
        case_id="HeadlessExecTests.test_reap_stale_leases_retains_lease_without_verified_identity_and_never_signals",
        variant_key="missing_lstart_negative_signal_spy",
        backend="native",
        family="bad-identity",
        points=(
            FaultPoint(
                point="capture_boot_id",
                stimulus="synthetic_boot_id",
                params=(("boot_id", "boottime:test.1"),),
                expected_observations=("boot_id",),
            ),
            FaultPoint(
                point="snapshot_ps_table",
                stimulus="synthetic_ps_table",
                params=(("rows", ((8675309, 8675309, "SELF_UID", "Wed Dec 9 21:00:00 2026"),)),),
                expected_observations=("row_count",),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code",)),
        ),
        forbidden_points=("killpg_with_grace",),
    ))

    # 43. test_reap_stale_leases_retains_lease_when_group_survives_kill
    add(FaultScript(
        case_id="HeadlessExecTests.test_reap_stale_leases_retains_lease_when_group_survives_kill",
        variant_key="reap_stale_leases_retains_lease_when_group_survives_kill",
        backend="native",
        family="survivor",
        points=(
            FaultPoint(
                point="capture_boot_id",
                stimulus="synthetic_boot_id",
                params=(("boot_id", "boottime:test.1"),),
                expected_observations=("boot_id",),
            ),
            FaultPoint(
                point="snapshot_ps_table",
                stimulus="synthetic_ps_table",
                params=(("rows", ((8675309, 8675309, "SELF_UID", "Wed Dec 9 21:00:00 2026"),)),),
                expected_observations=("row_count",),
            ),
            FaultPoint(
                point="killpg_with_grace",
                stimulus="noop_killpg_surviving_group",
                params=(("pgid", 8675309),),
                expected_observations=("pgid",),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code",)),
        ),
    ))

    # 44. test_wrapper_sigkill_at_preexec_gate_prevents_workload_and_leaves_no_orphan_or_lease
    add(FaultScript(
        case_id="HeadlessExecTests.test_wrapper_sigkill_at_preexec_gate_prevents_workload_and_leaves_no_orphan_or_lease",
        variant_key="wrapper_sigkill_at_preexec_gate_prevents_workload_and_leaves_no_orphan_or_lease",
        backend="native",
        family="gate-loss",
        points=(
            FaultPoint(
                point="capture_pid_lstart",
                stimulus="hold_at_preexec_lstart",
                params=(("fallback_lstart", "Wed Dec 9 21:00:00 2026"),),
                hold=True,
                expected_observations=("child_pid",),
            ),
        ),
        driver_actions=("wait:capture_pid_lstart", "sigkill_sut", "assert_child_dead_and_no_workload_or_lease"),
        expects_done=False,
    ))

    # 45. test_reap_stale_leases_retains_leaderless_group_without_positive_proof
    add(FaultScript(
        case_id="HeadlessExecTests.test_reap_stale_leases_retains_leaderless_group_without_positive_proof",
        variant_key="reap_stale_leases_retains_leaderless_group_without_positive_proof",
        backend="native",
        family="leaderless",
        points=(
            FaultPoint(
                point="capture_boot_id",
                stimulus="synthetic_boot_id",
                params=(("boot_id", "boottime:test.1"),),
                expected_observations=("boot_id",),
            ),
            FaultPoint(
                point="snapshot_ps_table",
                stimulus="synthetic_ps_table",
                params=(("rows", ((31, 20, "SELF_UID", "Wed Dec 9 18:00:00 2026"),)),),
                expected_observations=("row_count",),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code",)),
        ),
        forbidden_points=("killpg_with_grace",),
    ))

    # 47. test_preexec_deadline_expiry_aborts_before_workload_starts
    add(FaultScript(
        case_id="HeadlessExecTests.test_preexec_deadline_expiry_aborts_before_workload_starts",
        variant_key="preexec_deadline_expiry_aborts_before_workload_starts",
        backend="native",
        family="gate-deadline",
        points=(
            FaultPoint(
                point="capture_pid_lstart",
                stimulus="delay_preexec_lstart",
                params=(("delay_ms", 150), ("wall_timeout_s", 0.05)),
                expected_observations=("child_pid",),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code", "outcome")),
        ),
    ))

    # 48. test_directory_fsync_eio_fails_closed_without_publishing_or_starting_workload
    add(FaultScript(
        case_id="HeadlessExecTests.test_directory_fsync_eio_fails_closed_without_publishing_or_starting_workload",
        variant_key="directory_fsync_eio_fails_closed_without_publishing_or_starting_workload",
        backend="native",
        family="lease-eio",
        points=(
            FaultPoint(
                point="os.fsync",
                stimulus="fail_dir_fsync_eio",
                params=(("errno", errno.EIO), ("message", "injected directory-sync failure")),
                expected_observations=("is_dir",),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code", "outcome")),
        ),
    ))

    # 50. test_macos_clock_step_preserves_boot_session_uuid_and_reaps_same_boot_orphan (2 variants)
    add(FaultScript(
        case_id="HeadlessExecTests.test_macos_clock_step_preserves_boot_session_uuid_and_reaps_same_boot_orphan",
        variant_key="clock_step_reaps_same_boot_orphan",
        backend="native",
        family="boot",
        points=(
            FaultPoint(
                point="sysctl.kern.boottime",
                stimulus="darwin_step_boottime",
                params=(("start_boottime", "{ sec = 1700000000, usec = 123456 }"), ("reap_boottime", "{ sec = 1700003600, usec = 123456 }")),
                expected_observations=("boot_id_prefix",),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code",)),
        ),
        driver_actions=("sigkill_victim_wrapper", "reap_with_stepped_boottime"),
    ))
    add(FaultScript(
        case_id="HeadlessExecTests.test_macos_clock_step_preserves_boot_session_uuid_and_reaps_same_boot_orphan",
        variant_key="missing_boot_uuid_fails_closed",
        backend="native",
        family="boot",
        points=(
            FaultPoint(
                point="sysctl.kern.bootsessionuuid",
                stimulus="darwin_fail_boot_uuid_with_boottime_present",
                params=(("boottime", "{ sec = 1700003600, usec = 123456 }"), ("uuid_rc", 1)),
                expected_observations=("boot_id",),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code",)),
        ),
    ))

    # 51. test_fd_isolation_fallback_closes_sentinel_above_lowered_limit_or_fails_closed (3 variants)
    add(FaultScript(
        case_id="HeadlessExecTests.test_fd_isolation_fallback_closes_sentinel_above_lowered_limit_or_fails_closed",
        variant_key="lowered_rlimit_closes_sentinels",
        backend="native",
        family="fd-close",
        points=(
            FaultPoint(
                point="fd_dirs_unavailable",
                stimulus="hide_fd_dirs_with_lowered_rlimit",
                params=(("rlimit_nofile", 128), ("hidden_paths", ("/dev/fd", "/proc/self/fd"))),
                expected_observations=("strategy",),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code", "outcome")),
        ),
    ))
    add(FaultScript(
        case_id="HeadlessExecTests.test_fd_isolation_fallback_closes_sentinel_above_lowered_limit_or_fails_closed",
        variant_key="linux_close_range_and_enosys",
        backend="native",
        family="fd-close",
        points=(
            FaultPoint(
                point="_close_extra_fds",
                stimulus="linux_close_range_gaps_and_enosys",
                params=(("keep_fds", (4, 7, 11)), ("expected_ranges", ((3, 3, 0), (5, 6, 0), (8, 10, 0), (12, 0xFFFFFFFF, 0)))),
                expected_observations=("recorded_ranges", "enosys_failed_closed"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code",)),
        ),
    ))
    add(FaultScript(
        case_id="HeadlessExecTests.test_fd_isolation_fallback_closes_sentinel_above_lowered_limit_or_fails_closed",
        variant_key="unverifiable_fd_coverage_refuses_launch",
        backend="native",
        family="fd-close",
        points=(
            FaultPoint(
                point="_close_extra_fds",
                stimulus="fail_all_fd_enumeration_and_close_range",
                params=(("rlimit_nofile_soft", 128), ("rlimit_nofile_hard", 131072), ("sentinel_fd", 200)),
                expected_observations=("refused_before_exec",),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code", "outcome")),
        ),
    ))

    # 52. test_linux_pdeathsig_disabled_when_lease_dir_configured (3 variants)
    for vk, watch_parent, has_lease, expect_called in (
        ("pdeathsig_with_lease_disabled", True, True, False),
        ("pdeathsig_without_lease_enabled", True, False, True),
        ("pdeathsig_no_parent_watch_disabled", False, False, False),
    ):
        add(FaultScript(
            case_id="HeadlessExecTests.test_linux_pdeathsig_disabled_when_lease_dir_configured",
            variant_key=vk,
            backend="native",
            family="pdeath",
            points=(
                FaultPoint(
                    point="_set_linux_pdeathsig",
                    stimulus="simulate_linux_pdeathsig",
                    params=(("watch_parent", watch_parent), ("has_lease_dir", has_lease), ("boot_id", "linux:test-boot-uuid")),
                    expected_observations=("called",),
                ),
                FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code", "outcome")),
            ),
            forbidden_points=() if expect_called else ("_set_linux_pdeathsig_invoked",),
        ))

    # -----------------------------------------------------------------------
    # ForensicProbeTests (38 F/FU methods; symlink is P-only)
    # -----------------------------------------------------------------------

    # 53. test_normal_eof_reaps_without_signalling_zombie_and_retains_valid_tree
    add(FaultScript(
        case_id="ForensicProbeTests.test_normal_eof_reaps_without_signalling_zombie_and_retains_valid_tree",
        variant_key="normal_eof_reaps_without_signalling_zombie_and_retains_valid_tree",
        backend="native",
        family="eof",
        points=(
            FaultPoint(
                point="probe_helper",
                stimulus="probe_helper_prepare_tree_and_reason",
                params=(("reason", "sample_unavailable"), ("killpg_errno", errno.EPERM)),
                expected_observations=("helper_rc", "stdin_closed", "stdout_closed", "killpg_called"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("forensics",)),
        ),
        forbidden_points=("os.killpg",),
    ))

    # 54. test_worker_exit_and_invalid_tail_keep_only_acknowledged_evidence (3 variants)
    for name, helper_mode, reason, expect_tree in (
        ("nonzero", "exit_2", "probe_worker_exit:2", False),
        ("truncated", "prepare_tree_then_truncated_brace_exit_7", "probe_protocol_truncated", True),
        ("invalid", "prepare_tree_then_json_array_nl", "probe_protocol_error", True),
    ):
        add(FaultScript(
            case_id="ForensicProbeTests.test_worker_exit_and_invalid_tail_keep_only_acknowledged_evidence",
            variant_key=name,
            backend="native",
            family="frames",
            points=(
                FaultPoint(
                    point="probe_helper",
                    stimulus="probe_helper_exit_or_bad_tail",
                    params=(("helper_mode", helper_mode), ("expected_reason", reason), ("expect_tree", expect_tree)),
                    expected_observations=("helper_rc", "stdin_closed", "stdout_closed"),
                ),
                FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("forensics",)),
            ),
        ))

    # 55. test_split_status_frame_is_not_accepted_until_complete
    add(FaultScript(
        case_id="ForensicProbeTests.test_split_status_frame_is_not_accepted_until_complete",
        variant_key="split_status_frame_is_not_accepted_until_complete",
        backend="native",
        family="split",
        points=(
            FaultPoint(
                point="_ProbeProtocol.feed",
                stimulus="probe_helper_split_prepared_frame",
                params=(("part1", '{"prepared":["tree.json",'), ("part2", '1,2,3]}\n')),
                expected_observations=("prepared_after_part1", "prepared_after_part2", "pending_len"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("forensics",)),
        ),
    ))

    # 56. test_eof_from_live_helper_closes_lifeline_even_if_group_signal_fails (2 variants)
    for vk, err_num in (("eperm_denied", errno.EPERM), ("esrch_gone", errno.ESRCH)):
        add(FaultScript(
            case_id="ForensicProbeTests.test_eof_from_live_helper_closes_lifeline_even_if_group_signal_fails",
            variant_key=vk,
            backend="native",
            family="live-eof",
            points=(
                FaultPoint(
                    point="os.killpg",
                    stimulus="probe_live_eof_with_killpg_error",
                    params=(("killpg_errno", err_num),),
                    expected_observations=("killpg_calls", "helper_rc", "stdin_closed", "stdout_closed"),
                ),
                FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("forensics",)),
            ),
        ))

    # 57. test_helper_lifeline_cancels_blocked_sampler_and_descendant_on_live_denial
    add(FaultScript(
        case_id="ForensicProbeTests.test_helper_lifeline_cancels_blocked_sampler_and_descendant_on_live_denial",
        variant_key="helper_lifeline_cancels_blocked_sampler_and_descendant_on_live_denial",
        backend="native",
        family="lifeline",
        points=(
            FaultPoint(
                point="nested-pids.json",
                stimulus="probe_stalled_sampler_with_descendant_and_killpg_eperm",
                params=(("killpg_errno", errno.EPERM), ("budget_s", 3.0)),
                hold=True,
                expected_observations=("helper_pid", "descendants"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("forensics", "helper_rc", "killpg_calls")),
        ),
        driver_actions=("wait:nested-pids.json", "verify_descendant_pgid", "release:nested-pids.json", "verify_descendants_dead"),
    ))

    # 58. test_helper_gets_only_its_own_directory_not_workload_or_lease_fds
    add(FaultScript(
        case_id="ForensicProbeTests.test_helper_gets_only_its_own_directory_not_workload_or_lease_fds",
        variant_key="helper_gets_only_its_own_directory_not_workload_or_lease_fds",
        backend="native",
        family="helper-fd",
        points=(
            FaultPoint(
                point="probe_helper",
                stimulus="probe_helper_fstat_sentinel_fd",
                params=(("min_sentinel_fd", 200),),
                expected_observations=("sentinel_errno", "helper_rc", "stdin_closed", "stdout_closed"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("forensics",)),
        ),
    ))

    # 59. test_selector_setup_failure_reaps_ungated_helper_and_closes_fds
    add(FaultScript(
        case_id="ForensicProbeTests.test_selector_setup_failure_reaps_ungated_helper_and_closes_fds",
        variant_key="selector_setup_failure_reaps_ungated_helper_and_closes_fds",
        backend="native",
        family="setup",
        points=(
            FaultPoint(
                point="selectors.DefaultSelector",
                stimulus="fail_probe_selector_setup_emfile",
                params=(("errno", errno.EMFILE),),
                expected_observations=("helper_rc", "stdin_closed", "stdout_closed"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("forensics",)),
        ),
        forbidden_points=("collection_started",),
    ))

    # 60. test_launcher_failure_is_optional_on_the_watchdog
    add(FaultScript(
        case_id="ForensicProbeTests.test_launcher_failure_is_optional_on_the_watchdog",
        variant_key="launcher_failure_is_optional_on_the_watchdog",
        backend="native",
        family="launcher",
        points=(
            FaultPoint(
                point="_ForensicProbe",
                stimulus="fail_probe_launcher_runtime_error",
                params=(("error", "cannot create thread"),),
                expected_observations=("launcher_failed",),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("forensics", "pgid_ps")),
        ),
    ))

    # 61. test_completed_disposal_wait_is_clipped_to_remaining_wall_time
    add(FaultScript(
        case_id="ForensicProbeTests.test_completed_disposal_wait_is_clipped_to_remaining_wall_time",
        variant_key="completed_disposal_wait_is_clipped_to_remaining_wall_time",
        backend="native",
        family="clock",
        points=(
            FaultPoint(
                point="_TeardownClock.wait",
                stimulus="synthetic_clock_completed_wall_clip",
                params=(("t_settle", 10.0), ("wall_deadline", 10.01), ("ticks", (10.0, 10.005, 10.01))),
                expected_observations=("sleep_count", "sleep_total_s", "deadline"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code",)),
        ),
    ))

    # 62. test_popen_failure_discards_reserved_directory
    add(FaultScript(
        case_id="ForensicProbeTests.test_popen_failure_discards_reserved_directory",
        variant_key="popen_failure_discards_reserved_directory",
        backend="native",
        family="spawn",
        points=(
            FaultPoint(
                point="subprocess.Popen",
                stimulus="fail_probe_helper_spawn_eagain",
                params=(("errno", errno.EAGAIN),),
                expected_observations=("spawn_failed",),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("forensics",)),
        ),
    ))

    # 63. test_ready_pipe_is_not_read_past_probe_deadline
    add(FaultScript(
        case_id="ForensicProbeTests.test_ready_pipe_is_not_read_past_probe_deadline",
        variant_key="ready_pipe_is_not_read_past_probe_deadline",
        backend="native",
        family="late-read",
        points=(
            FaultPoint(
                point="os.read",
                stimulus="synthetic_clock_probe_ready_pipe_deadline",
                params=(("ticks", (0.0, 0.0, 0.0, 0.2, 1.0)), ("probe_deadline", 1.0), ("read_size", 65536)),
                expected_observations=("read_calls", "reap_cancel_called", "reason"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("forensics",)),
        ),
    ))

    # 64. test_linux_stack_reads_at_most_one_byte_past_limit_and_does_not_elevate
    add(FaultScript(
        case_id="ForensicProbeTests.test_linux_stack_reads_at_most_one_byte_past_limit_and_does_not_elevate",
        variant_key="linux_stack_reads_at_most_one_byte_past_limit_and_does_not_elevate",
        backend="native",
        family="stack-limit",
        points=(
            FaultPoint(
                point="_sample_stack",
                stimulus="synthetic_linux_proc_stack_256k_plus_1",
                params=(("platform", "linux"), ("target_pid", 200), ("limit_bytes", 256 * 1024)),
                expected_observations=("stack_path_opened", "max_read_arg", "output_len", "truncated"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("forensics",)),
        ),
        forbidden_points=("subprocess.Popen",),
    ))

    # 65. test_late_spawn_after_result_cannot_open_collection_gate
    add(FaultScript(
        case_id="ForensicProbeTests.test_late_spawn_after_result_cannot_open_collection_gate",
        variant_key="late_spawn_after_result_cannot_open_collection_gate",
        backend="native",
        family="late-start",
        points=(
            FaultPoint(
                point="subprocess.Popen",
                stimulus="hold_probe_spawn_until_after_stop",
                params=(("helper_exit_if_gated", 91),),
                hold=True,
                expected_observations=("entered",),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("forensics", "helper_rc")),
        ),
        driver_actions=("wait:subprocess.Popen", "observe_settlement_pending", "release:subprocess.Popen"),
    ))

    # 66. test_cancel_during_gate_write_revokes_permission_to_collect
    add(FaultScript(
        case_id="ForensicProbeTests.test_cancel_during_gate_write_revokes_permission_to_collect",
        variant_key="cancel_during_gate_write_revokes_permission_to_collect",
        backend="native",
        family="shutdown",
        points=(
            FaultPoint(
                point="os.write",
                stimulus="hold_probe_gate_write_G",
                params=(("gate_byte", "G"), ("marker_name", "collection-started")),
                hold=True,
                expected_observations=("gate_entered",),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("forensics",)),
        ),
        driver_actions=("wait:os.write", "cancel_probe", "release:os.write"),
        forbidden_points=("collection-started",),
    ))

    # 67. test_truncated_sample_cleans_its_child_before_probe_settlement (Darwin)
    add(FaultScript(
        case_id="ForensicProbeTests.test_truncated_sample_cleans_its_child_before_probe_settlement",
        variant_key="truncated_sample_cleans_its_child_before_probe_settlement",
        backend="native",
        family="truncation",
        points=(
            FaultPoint(
                point="child-pid",
                stimulus="darwin_truncated_sample_with_sleeper_child",
                params=(("frames", 28000), ("limit_bytes", 256 * 1024)),
                expected_observations=("sampler_child_pid", "helper_pgid"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("forensics", "helper_pgid_alive")),
        ),
    ))

    # 68. test_cancel_between_mkdir_and_open_removes_owned_run_directory
    add(FaultScript(
        case_id="ForensicProbeTests.test_cancel_between_mkdir_and_open_removes_owned_run_directory",
        variant_key="cancel_between_mkdir_and_open_removes_owned_run_directory",
        backend="native",
        family="mkdir",
        points=(
            FaultPoint(
                point="os.mkdir",
                stimulus="hold_between_probe_mkdir_and_open",
                params=(("dir_name", "worker"),),
                hold=True,
                expected_observations=("dir_created",),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("forensics",)),
        ),
        driver_actions=("wait:os.mkdir", "cancel_probe", "release:os.mkdir"),
        forbidden_points=("subprocess.Popen",),
    ))

    # 69. test_stalled_disposal_cannot_offer_or_keep_late_evidence
    add(FaultScript(
        case_id="ForensicProbeTests.test_stalled_disposal_cannot_offer_or_keep_late_evidence",
        variant_key="stalled_disposal_cannot_offer_or_keep_late_evidence",
        backend="native",
        family="late-dispose",
        points=(
            FaultPoint(
                point="_dispose_forensic_files",
                stimulus="hold_dispose_with_retained_tree",
                params=(("reason", "sample_unavailable"),),
                hold=True,
                expected_observations=("cleanup_started",),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("forensics",)),
        ),
        driver_actions=("wait:_dispose_forensic_files", "observe_settlement_pending", "release:_dispose_forensic_files"),
    ))

    # 70. test_link_recovery_checks_identity_size_and_directory_at_advertisement
    add(FaultScript(
        case_id="ForensicProbeTests.test_link_recovery_checks_identity_size_and_directory_at_advertisement",
        variant_key="link_recovery_checks_identity_size_and_directory_at_advertisement",
        backend="native",
        family="link-id",
        points=(
            FaultPoint(
                point="_publish_evidence",
                stimulus="fail_temp_unlink_after_link_enospc_and_verify_reconcile_matrix",
                params=(("errno", errno.ENOSPC), ("target", "tree.json"), ("temp", ".tree.json")),
                expected_observations=("recovered_tree", "after_unlink", "after_symlink", "replaced_dir_error"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code",)),
        ),
    ))

    # 71. test_idle_probe_invalidates_on_activity_and_respects_one_launch_per_budget
    add(FaultScript(
        case_id="ForensicProbeTests.test_idle_probe_invalidates_on_activity_and_respects_one_launch_per_budget",
        variant_key="idle_probe_invalidates_on_activity_and_respects_one_launch_per_budget",
        backend="native",
        family="idle-epoch",
        points=(
            FaultPoint(
                point="_Forensics.next_wake",
                stimulus="synthetic_idle_probe_epoch_sequence",
                params=(("idle_s", 2.0), ("wall_s", 8.0), ("budget_s", 2.0)),
                expected_observations=("wake_0", "launch_1_window", "stop_keep_arg", "wake_after_activity", "launch_2_window", "launch_count"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code",)),
        ),
    ))

    # 72. test_output_does_not_invalidate_a_wall_probe
    add(FaultScript(
        case_id="ForensicProbeTests.test_output_does_not_invalidate_a_wall_probe",
        variant_key="output_does_not_invalidate_a_wall_probe",
        backend="native",
        family="wall-epoch",
        points=(
            FaultPoint(
                point="_Forensics.next_wake",
                stimulus="synthetic_wall_probe_activity_sequence",
                params=(("idle_s", 4.0), ("wall_s", 2.0), ("budget_s", 2.0)),
                expected_observations=("wake_0", "stop_called_on_activity", "stop_keep_on_wall_timeout"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code",)),
        ),
    ))

    # 73. test_workload_term_precedes_probe_cancel_and_kill_is_after_grace
    add(FaultScript(
        case_id="ForensicProbeTests.test_workload_term_precedes_probe_cancel_and_kill_is_after_grace",
        variant_key="workload_term_precedes_probe_cancel_and_kill_is_after_grace",
        backend="native",
        family="grace",
        points=(
            FaultPoint(
                point="_abort_pgid",
                stimulus="synthetic_clock_term_probe_cancel_kill_grace",
                params=(("pgid", 200), ("kill_grace_s", 0.125), ("outcome", "idle_timeout"), ("exit_code", 124)),
                expected_observations=("event_order", "kill_time_s", "outcome", "exit_code"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code",)),
        ),
    ))

    # 74. test_recycled_leader_is_rejected_before_census
    add(FaultScript(
        case_id="ForensicProbeTests.test_recycled_leader_is_rejected_before_census",
        variant_key="recycled_leader_is_rejected_before_census",
        backend="native",
        family="leader-id",
        points=(
            FaultPoint(
                point="_process_identity",
                stimulus="synthetic_recycled_leader_birth",
                params=(("expected_birth", 1), ("observed_birth", 2)),
                expected_observations=("reason",),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("forensics",)),
        ),
        forbidden_points=("_forensic_census",),
    ))

    # 75. test_recycled_target_is_rejected_before_sampling
    add(FaultScript(
        case_id="ForensicProbeTests.test_recycled_target_is_rejected_before_sampling",
        variant_key="recycled_target_is_rejected_before_sampling",
        backend="native",
        family="target-id",
        points=(
            FaultPoint(
                point="_process_identity",
                stimulus="synthetic_recycled_target_before_sample",
                params=(("target_pid", 201), ("expected_birth", 2), ("observed_birth", 3)),
                expected_observations=("reason",),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("forensics",)),
        ),
        forbidden_points=("_sample_stack",),
    ))

    # 76. test_census_cannot_introduce_a_target_without_a_preexisting_birth_token
    add(FaultScript(
        case_id="ForensicProbeTests.test_census_cannot_introduce_a_target_without_a_preexisting_birth_token",
        variant_key="census_cannot_introduce_a_target_without_a_preexisting_birth_token",
        backend="native",
        family="no-birth",
        points=(
            FaultPoint(
                point="_forensic_census",
                stimulus="synthetic_census_target_missing_birth_token",
                params=(("leader_pid", 200), ("new_pid", 201), ("new_cpu", 99.0)),
                expected_observations=("reason",),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("forensics",)),
        ),
        forbidden_points=("_sample_stack",),
    ))

    # 77. test_recycled_target_during_sample_discards_stack_without_erasing_the_tree
    add(FaultScript(
        case_id="ForensicProbeTests.test_recycled_target_during_sample_discards_stack_without_erasing_the_tree",
        variant_key="recycled_target_during_sample_discards_stack_without_erasing_the_tree",
        backend="native",
        family="turnover",
        points=(
            FaultPoint(
                point="_sample_stack",
                stimulus="synthetic_target_turnover_during_sample",
                params=(("target_pid", 201), ("pre_birth", 2), ("post_birth", 3)),
                expected_observations=("sampled_pid", "reason"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("forensics",)),
        ),
    ))

    # 78. test_recovered_stderr_gets_locator_before_workload_backlog_even_after_drops
    add(FaultScript(
        case_id="ForensicProbeTests.test_recovered_stderr_gets_locator_before_workload_backlog_even_after_drops",
        variant_key="recovered_stderr_gets_locator_before_workload_backlog_even_after_drops",
        backend="native",
        family="priority",
        points=(
            FaultPoint(
                point="os.write",
                stimulus="forwarder_busy_write_drops_backlog_delivers_priority",
                params=(("max_bytes", 10), ("busy_chunk", "busy"), ("backlog", ("backlog", "too much log")), ("priority", "tree_path=/private/run/tree.json\n")),
                hold=True,
                expected_observations=("delivered", "dropped_bytes", "blocked"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code",)),
        ),
        driver_actions=("wait:os.write", "release:os.write"),
    ))

    # 79. test_priority_preempts_partial_eagain_and_accounts_for_epipe
    add(FaultScript(
        case_id="ForensicProbeTests.test_priority_preempts_partial_eagain_and_accounts_for_epipe",
        variant_key="priority_preempts_partial_eagain_and_accounts_for_epipe",
        backend="native",
        family="short-write",
        points=(
            FaultPoint(
                point="os.write",
                stimulus="forwarder_partial_eagain_preempted_by_priority_epipe",
                params=(("ordinary", "ordinary"), ("ordinary_partial", 2), ("priority", "priority"), ("priority_partial", 3)),
                expected_observations=("seen_writes", "dropped_bytes", "blocked"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code",)),
        ),
    ))

    # 80. test_failed_initial_fstat_removes_only_the_reserved_empty_directory
    add(FaultScript(
        case_id="ForensicProbeTests.test_failed_initial_fstat_removes_only_the_reserved_empty_directory",
        variant_key="failed_initial_fstat_removes_only_the_reserved_empty_directory",
        backend="native",
        family="fstat",
        points=(
            FaultPoint(
                point="os.fstat",
                stimulus="fail_initial_probe_dir_fstat_eio",
                params=(("errno", errno.EIO),),
                expected_observations=("fstat_failed",),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("forensics",)),
        ),
    ))

    # 81. test_denied_group_verification_releases_flock_but_retains_lease
    add(FaultScript(
        case_id="ForensicProbeTests.test_denied_group_verification_releases_flock_but_retains_lease",
        variant_key="denied_group_verification_releases_flock_but_retains_lease",
        backend="native",
        family="lease-unlock",
        points=(
            FaultPoint(
                point="os.killpg",
                stimulus="deny_group_verify_eperm_on_finalize",
                params=(("pgid", 200), ("errno", errno.EPERM)),
                expected_observations=("verify_calls", "lease_fd_closed"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code", "forensics")),
        ),
    ))

    # 82. test_receipt_and_retired_epipe_suffix_share_one_ledger_without_changing_caller_flags
    add(FaultScript(
        case_id="ForensicProbeTests.test_receipt_and_retired_epipe_suffix_share_one_ledger_without_changing_caller_flags",
        variant_key="receipt_and_retired_epipe_suffix_share_one_ledger_without_changing_caller_flags",
        backend="native",
        family="epipe-seal",
        points=(
            FaultPoint(
                point="_complete_write",
                stimulus="park_epipe_completion_until_after_seal",
                params=(("park_ticket", (0, True)),),
                hold=True,
                expected_observations=("epipe_attempted", "retained_blocking_before", "retained_blocking_after", "sealed_dropped_bytes", "post_release_sealed_bytes"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code",)),
        ),
        driver_actions=("wait:_complete_write", "release:_complete_write"),
    ))

    # 83. test_cancel_before_receipt_admission_never_invokes_replace
    add(FaultScript(
        case_id="ForensicProbeTests.test_cancel_before_receipt_admission_never_invokes_replace",
        variant_key="cancel_before_receipt_admission_never_invokes_replace",
        backend="native",
        family="before-grant",
        points=(
            FaultPoint(
                point="_ReceiptOwner._commit",
                stimulus="hold_before_receipt_admission_and_janitor",
                hold=True,
                expected_observations=("admitted", "temp_exists_after"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code",)),
        ),
        driver_actions=("wait:_ReceiptOwner._commit", "cancel_receipt", "release:_ReceiptOwner._commit"),
        forbidden_points=("os.replace",),
    ))

    # 84. test_cancel_during_admitted_receipt_replace_is_bounded_and_atomic
    add(FaultScript(
        case_id="ForensicProbeTests.test_cancel_during_admitted_receipt_replace_is_bounded_and_atomic",
        variant_key="cancel_during_admitted_receipt_replace_is_bounded_and_atomic",
        backend="native",
        family="after-grant",
        points=(
            FaultPoint(
                point="os.replace",
                stimulus="hold_during_admitted_receipt_replace",
                params=(("initial_mode", 0o400),),
                hold=True,
                expected_observations=("cancel_elapsed_s", "temp_exists_after"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code",)),
        ),
        driver_actions=("wait:os.replace", "cancel_receipt", "release:os.replace"),
    ))

    # 85. test_linux_member_turnover_keeps_group_pinned_through_kill
    add(FaultScript(
        case_id="ForensicProbeTests.test_linux_member_turnover_keeps_group_pinned_through_kill",
        variant_key="linux_member_turnover_keeps_group_pinned_through_kill",
        backend="native",
        family="proc-race",
        points=(
            FaultPoint(
                point="killpg_with_grace",
                stimulus="synthetic_linux_member_vanished_turnover",
                params=(("pgid", 200), ("vanished_pid", 201), ("kill_grace_s", 0.125)),
                expected_observations=("stat_opened", "events", "successor_alive"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code",)),
        ),
    ))

    # 86. test_group_leader_is_not_reaped_until_after_last_group_signal
    add(FaultScript(
        case_id="ForensicProbeTests.test_group_leader_is_not_reaped_until_after_last_group_signal",
        variant_key="group_leader_is_not_reaped_until_after_last_group_signal",
        backend="native",
        family="pin",
        points=(
            FaultPoint(
                point="killpg_with_grace",
                stimulus="synthetic_leader_pin_through_last_signal",
                params=(("pgid", 200), ("kill_grace_s", 0.05)),
                expected_observations=("sent_signals", "final_owner", "lease_can_unlink"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code",)),
        ),
    ))

    # 87. test_census_persists_only_safe_fields_and_excludes_other_groups_and_uids
    add(FaultScript(
        case_id="ForensicProbeTests.test_census_persists_only_safe_fields_and_excludes_other_groups_and_uids",
        variant_key="census_persists_only_safe_fields_and_excludes_other_groups_and_uids",
        backend="native",
        family="census",
        points=(
            FaultPoint(
                point="_forensic_census",
                stimulus="synthetic_ps_output_with_foreign_uid_and_pgid",
                params=(("pgid", 200), ("foreign_uid_offset", 1), ("foreign_pgid", 300)),
                expected_observations=("ps_args", "members"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("exit_code",)),
        ),
    ))

    # 88. test_evidence_caps_and_target_order_are_applied_before_publication
    add(FaultScript(
        case_id="ForensicProbeTests.test_evidence_caps_and_target_order_are_applied_before_publication",
        variant_key="evidence_caps_and_target_order_are_applied_before_publication",
        backend="native",
        family="rank",
        points=(
            FaultPoint(
                point="_sample_stack",
                stimulus="synthetic_303_members_and_256k_plus_1_stack",
                params=(("member_count", 303), ("member_cap", 256), ("stack_cap", 256 * 1024), ("expected_target_pid", 500)),
                expected_observations=("sampled_pid", "reason"),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("forensics",)),
        ),
    ))

    # 89. test_sampler_failure_leaves_only_the_tree_and_an_explicit_reason (3 variants)
    for vk, exc_kind, expected_reason in (
        ("permission_error", "PermissionError", "sample_unavailable"),
        ("file_not_found_error", "FileNotFoundError", "sample_unavailable"),
        ("timeout_expired", "TimeoutExpired", "probe_budget_elapsed"),
    ):
        add(FaultScript(
            case_id="ForensicProbeTests.test_sampler_failure_leaves_only_the_tree_and_an_explicit_reason",
            variant_key=vk,
            backend="native",
            family="no-sample",
            points=(
                FaultPoint(
                    point="_sample_stack",
                    stimulus="fail_sampler_with_error",
                    params=(("error_kind", exc_kind), ("expected_reason", expected_reason)),
                    expected_observations=("reason",),
                ),
                FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("forensics",)),
            ),
        ))

    # 90. test_failed_fsync_does_not_publish_a_false_tree_path_or_sample
    add(FaultScript(
        case_id="ForensicProbeTests.test_failed_fsync_does_not_publish_a_false_tree_path_or_sample",
        variant_key="failed_fsync_does_not_publish_a_false_tree_path_or_sample",
        backend="native",
        family="no-fsync",
        points=(
            FaultPoint(
                point="os.fsync",
                stimulus="fail_evidence_fsync_enospc",
                params=(("errno", errno.ENOSPC), ("message", "disk full")),
                expected_observations=("reason",),
            ),
            FaultPoint(point="done", stimulus="observe_terminal", expected_observations=("forensics",)),
        ),
        forbidden_points=("_sample_stack",),
    ))

    return MappingProxyType(scripts)


FAULT_SCRIPTS: Mapping[tuple[str, str], FaultScript] = _build_fault_scripts()


# ---------------------------------------------------------------------------
# Pinned Rust U (cargo test) method joins for all 30 U-tagged source cases
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class UnitJoinSpec:
    case_id: str
    rust_module: str
    rust_test_name: str
    expected_subcases: tuple[str, ...]


def _build_unit_joins() -> Mapping[str, UnitJoinSpec]:
    specs = [
        ("HeadlessExecTests.test_forensics_prefers_cli_to_even_invalid_parent_environment", ("forensics_prefers_cli_to_even_invalid_parent_environment",)),
        ("HeadlessExecTests.test_parent_forensic_settings_are_resolved_before_clean_env", ("parent_forensic_settings_are_resolved_before_clean_env",)),
        ("HeadlessExecTests.test_invalid_effective_configuration_never_spawns_workload", (
            "flag_idle_timeout_nan", "flag_wall_timeout_inf", "flag_kill_grace_nan",
            "flag_forensic_budget_inf", "flag_forensic_budget_5_01", "flag_forensic_dir_empty",
            "flag_forensics_invalid", "env_forensic_budget_invalid",
        )),
        ("HeadlessExecTests.test_zero_budget_runs_the_workload_without_starting_a_probe", ("zero_budget_runs_the_workload_without_starting_a_probe",)),
        ("HeadlessExecTests.test_fd_isolation_fallback_closes_sentinel_above_lowered_limit_or_fails_closed", ("linux_close_range_and_enosys",)),
        ("HeadlessExecTests.test_linux_pdeathsig_disabled_when_lease_dir_configured", (
            "pdeathsig_with_lease_disabled", "pdeathsig_without_lease_enabled", "pdeathsig_no_parent_watch_disabled",
        )),
        ("ForensicProbeTests.test_split_status_frame_is_not_accepted_until_complete", ("split_status_frame_is_not_accepted_until_complete",)),
        ("ForensicProbeTests.test_completed_disposal_wait_is_clipped_to_remaining_wall_time", ("completed_disposal_wait_is_clipped_to_remaining_wall_time",)),
        ("ForensicProbeTests.test_ready_pipe_is_not_read_past_probe_deadline", ("ready_pipe_is_not_read_past_probe_deadline",)),
        ("ForensicProbeTests.test_linux_stack_reads_at_most_one_byte_past_limit_and_does_not_elevate", ("linux_stack_reads_at_most_one_byte_past_limit_and_does_not_elevate",)),
        ("ForensicProbeTests.test_link_recovery_checks_identity_size_and_directory_at_advertisement", ("link_recovery_checks_identity_size_and_directory_at_advertisement",)),
        ("ForensicProbeTests.test_idle_probe_invalidates_on_activity_and_respects_one_launch_per_budget", ("idle_probe_invalidates_on_activity_and_respects_one_launch_per_budget",)),
        ("ForensicProbeTests.test_output_does_not_invalidate_a_wall_probe", ("output_does_not_invalidate_a_wall_probe",)),
        ("ForensicProbeTests.test_workload_term_precedes_probe_cancel_and_kill_is_after_grace", ("workload_term_precedes_probe_cancel_and_kill_is_after_grace",)),
        ("ForensicProbeTests.test_recycled_leader_is_rejected_before_census", ("recycled_leader_is_rejected_before_census",)),
        ("ForensicProbeTests.test_recycled_target_is_rejected_before_sampling", ("recycled_target_is_rejected_before_sampling",)),
        ("ForensicProbeTests.test_census_cannot_introduce_a_target_without_a_preexisting_birth_token", ("census_cannot_introduce_a_target_without_a_preexisting_birth_token",)),
        ("ForensicProbeTests.test_recycled_target_during_sample_discards_stack_without_erasing_the_tree", ("recycled_target_during_sample_discards_stack_without_erasing_the_tree",)),
        ("ForensicProbeTests.test_recovered_stderr_gets_locator_before_workload_backlog_even_after_drops", ("recovered_stderr_gets_locator_before_workload_backlog_even_after_drops",)),
        ("ForensicProbeTests.test_priority_preempts_partial_eagain_and_accounts_for_epipe", ("priority_preempts_partial_eagain_and_accounts_for_epipe",)),
        ("ForensicProbeTests.test_denied_group_verification_releases_flock_but_retains_lease", ("denied_group_verification_releases_flock_but_retains_lease",)),
        ("ForensicProbeTests.test_receipt_and_retired_epipe_suffix_share_one_ledger_without_changing_caller_flags", ("receipt_and_retired_epipe_suffix_share_one_ledger_without_changing_caller_flags",)),
        ("ForensicProbeTests.test_cancel_before_receipt_admission_never_invokes_replace", ("cancel_before_receipt_admission_never_invokes_replace",)),
        ("ForensicProbeTests.test_cancel_during_admitted_receipt_replace_is_bounded_and_atomic", ("cancel_during_admitted_receipt_replace_is_bounded_and_atomic",)),
        ("ForensicProbeTests.test_linux_member_turnover_keeps_group_pinned_through_kill", ("linux_member_turnover_keeps_group_pinned_through_kill",)),
        ("ForensicProbeTests.test_group_leader_is_not_reaped_until_after_last_group_signal", ("group_leader_is_not_reaped_until_after_last_group_signal",)),
        ("ForensicProbeTests.test_census_persists_only_safe_fields_and_excludes_other_groups_and_uids", ("census_persists_only_safe_fields_and_excludes_other_groups_and_uids",)),
        ("ForensicProbeTests.test_evidence_caps_and_target_order_are_applied_before_publication", ("evidence_caps_and_target_order_are_applied_before_publication",)),
        ("ForensicProbeTests.test_sampler_failure_leaves_only_the_tree_and_an_explicit_reason", (
            "permission_error", "file_not_found_error", "timeout_expired",
        )),
        ("ForensicProbeTests.test_failed_fsync_does_not_publish_a_false_tree_path_or_sample", ("failed_fsync_does_not_publish_a_false_tree_path_or_sample",)),
    ]
    out: dict[str, UnitJoinSpec] = {}
    for cid, subcases in specs:
        cls_name, method_name = cid.split(".", 1)
        out[cid] = UnitJoinSpec(
            case_id=cid,
            rust_module=cls_name,
            rust_test_name=method_name,
            expected_subcases=subcases,
        )
    return MappingProxyType(out)


RUST_UNIT_JOINS: Mapping[str, UnitJoinSpec] = _build_unit_joins()


# ---------------------------------------------------------------------------
# Resource ownership, isolated staging, PTY/pipe/shim helpers
# ---------------------------------------------------------------------------


class ResourceGuard:
    """Tracks only owned PIDs, PGIDs, open FDs, and temp dirs; cleans up on all paths."""

    def __init__(self) -> None:
        self._pids: list[int] = []
        self._pgids: list[int] = []
        self._fds: list[int] = []
        self._procs: list[subprocess.Popen[Any]] = []
        self._tmpdirs: list[tempfile.TemporaryDirectory[str]] = []

    def track_pid(self, pid: int | None) -> None:
        if pid is not None and pid > 1 and pid not in self._pids:
            self._pids.append(pid)

    def track_pgid(self, pgid: int | None) -> None:
        if pgid is not None and pgid > 1 and pgid not in self._pgids:
            self._pgids.append(pgid)

    def track_fd(self, fd: int) -> int:
        self._fds.append(fd)
        return fd

    def track_proc(self, proc: subprocess.Popen[Any]) -> subprocess.Popen[Any]:
        self._procs.append(proc)
        self.track_pid(proc.pid)
        return proc

    def mkdtemp(self, prefix: str = "hconf_") -> Path:
        td = tempfile.TemporaryDirectory(prefix=prefix)
        self._tmpdirs.append(td)
        return Path(td.name).resolve()

    def cleanup(self) -> list[str]:
        errors: list[str] = []
        for proc in reversed(self._procs):
            try:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=1.5)
            except Exception as exc:
                errors.append(f"proc {proc.pid}: {exc}")
        for pgid in reversed(self._pgids):
            try:
                os.killpg(pgid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except Exception as exc:
                errors.append(f"pgid {pgid}: {exc}")
        for pid in reversed(self._pids):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except Exception as exc:
                errors.append(f"pid {pid}: {exc}")
        for fd in reversed(self._fds):
            try:
                os.close(fd)
            except OSError:
                pass
        for td in reversed(self._tmpdirs):
            try:
                td.cleanup()
            except Exception as exc:
                errors.append(f"tmpdir: {exc}")
        self._procs.clear()
        self._pgids.clear()
        self._pids.clear()
        self._fds.clear()
        self._tmpdirs.clear()
        return errors

    def __enter__(self) -> "ResourceGuard":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.cleanup()


def build_isolated_env(
    scratch_root: Path,
    *,
    path_prefix: Path | None = None,
    extra: Mapping[str, str] | None = None,
    unset_keys: tuple[str, ...] = (),
) -> dict[str, str]:
    """Build a positive-allowlist isolated env that never falls back to host HOME or ~/.local/bin."""
    home_dir = scratch_root / "home"
    tmp_dir = scratch_root / "tmp"
    home_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    path_val = SAFE_DEFAULT_PATH
    if path_prefix is not None:
        path_val = f"{path_prefix}:{path_val}"
    env: dict[str, str] = {
        "HOME": str(home_dir),
        "TMPDIR": str(tmp_dir),
        "PATH": path_val,
        "LC_ALL": "C",
        "LANG": "C",
        "TZ": "UTC",
    }
    if extra:
        env.update(extra)
    for k in unset_keys:
        env.pop(k, None)
    return env


def stage_wrapper_copy(wrapper_path: Path, dest_dir: Path, name: str = "headless-run") -> Path:
    """Copy the verified W1 wrapper into a private scratch bin directory."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / name
    shutil.copyfile(wrapper_path, dest)
    dest.chmod(0o755)
    return dest


def stage_rust_aliases(bin_dir: Path, target_bin: Path) -> dict[str, Path]:
    """Stage headless-exec and relative headless-run / headless-hook symlinks under isolated HOME/.local/bin."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    exec_path = bin_dir / "headless-exec"
    if exec_path.exists() or exec_path.is_symlink():
        exec_path.unlink()
    shutil.copyfile(target_bin, exec_path)
    exec_path.chmod(0o755)
    run_alias = bin_dir / "headless-run"
    hook_alias = bin_dir / "headless-hook"
    for alias in (run_alias, hook_alias):
        if alias.exists() or alias.is_symlink():
            alias.unlink()
        alias.symlink_to("headless-exec")
    return {"headless-exec": exec_path, "headless-run": run_alias, "headless-hook": hook_alias}


def stage_python_launcher(bin_dir: Path, script_path: Path, name: str) -> Path:
    """Create a tiny executable launcher in private scratch invoking python3 -B <script>."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    launcher = bin_dir / name
    launcher.write_text(
        f"#!/bin/sh\nexec {shutil.quote(sys.executable) if hasattr(shutil, 'quote') else _sh_quote(sys.executable)} "
        f"-B {_sh_quote(str(script_path))} \"$@\"\n",
        encoding="utf-8",
    )
    launcher.chmod(0o755)
    return launcher


def _sh_quote(value: str) -> str:
    return "'" + value.replace("'", "'\"'\"'") + "'"


def stage_hook_shims(
    bin_dir: Path,
    *,
    include_headless_run: bool = True,
    include_rtk: bool = True,
    rtk_output: str | None = None,
    rtk_exit_code: int = 0,
    rtk_sleep_s: float = 0.0,
    spy_log: Path | None = None,
) -> Path:
    """Create executable PATH shims for headless-run and an argv-logging rtk spy."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    if include_headless_run:
        hr = bin_dir / "headless-run"
        hr.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        hr.chmod(0o755)
    if include_rtk:
        log_path = str(spy_log) if spy_log is not None else ""
        rtk = bin_dir / "rtk"
        rtk.write_text(
            f"#!{sys.executable}\n"
            "import json, os, sys, time\n"
            f"log_path = {log_path!r}\n"
            "if log_path:\n"
            "    with open(log_path, 'a', encoding='utf-8') as fh:\n"
            "        fh.write(json.dumps({'argv': sys.argv[1:], 'cwd': os.getcwd()}) + '\\n')\n"
            f"sleep_s = {rtk_sleep_s!r}\n"
            "if sleep_s > 0:\n"
            "    time.sleep(sleep_s)\n"
            f"out = {rtk_output!r}\n"
            "if out is not None:\n"
            "    sys.stdout.write(out)\n"
            "    if out and not out.endswith('\\n'):\n"
            "        sys.stdout.write('\\n')\n"
            "    sys.stdout.flush()\n"
            f"sys.exit({rtk_exit_code!r})\n",
            encoding="utf-8",
        )
        rtk.chmod(0o755)
    return bin_dir


def read_spy_log(spy_log: Path) -> list[dict[str, Any]]:
    if not spy_log.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in spy_log.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def stage_w1_spy_bin(
    bin_dir: Path,
    *,
    spy_log: Path,
    exit_codes: list[int] | None = None,
    stdout_per_call: list[str] | None = None,
    stderr_per_call: list[str] | None = None,
    name: str = "spy-headless-exec",
) -> Path:
    """Create an executable spy BIN recording NUL-safe argv boundaries, call count/order, cwd, and stdio."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    spy = bin_dir / name
    codes = exit_codes if exit_codes is not None else [0]
    outs = stdout_per_call if stdout_per_call is not None else []
    errs = stderr_per_call if stderr_per_call is not None else []
    spy.write_text(
        f"#!{sys.executable}\n"
        "import json, os, stat, sys\n"
        f"log_path = {str(spy_log)!r}\n"
        f"codes = {codes!r}\n"
        f"outs = {outs!r}\n"
        f"errs = {errs!r}\n"
        "idx = 0\n"
        "if os.path.isfile(log_path):\n"
        "    with open(log_path, 'r', encoding='utf-8') as fh:\n"
        "        idx = sum(1 for ln in fh if ln.strip())\n"
        "def fd_kind(fd):\n"
        "    try:\n"
        "        st = os.fstat(fd)\n"
        "        if stat.S_ISCHR(st.st_mode): return 'chr'\n"
        "        if stat.S_ISFIFO(st.st_mode): return 'fifo'\n"
        "        if stat.S_ISREG(st.st_mode): return 'reg'\n"
        "        return 'other'\n"
        "    except OSError:\n"
        "        return 'closed'\n"
        "rec = {\n"
        "    'call_index': idx,\n"
        "    'argv0': sys.argv[0],\n"
        "    'argv': sys.argv[1:],\n"
        "    'cwd': os.getcwd(),\n"
        "    'pid': os.getpid(),\n"
        "    'ppid': os.getppid(),\n"
        "    'stdio': [fd_kind(0), fd_kind(1), fd_kind(2)],\n"
        "    'stdout_devnull': os.path.samefile('/dev/null', '/dev/fd/1') if os.path.exists('/dev/fd/1') else None,\n"
        "}\n"
        "with open(log_path, 'a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps(rec) + '\\n')\n"
        "if idx < len(outs) and outs[idx]:\n"
        "    sys.stdout.write(outs[idx])\n"
        "    sys.stdout.flush()\n"
        "if idx < len(errs) and errs[idx]:\n"
        "    sys.stderr.write(errs[idx])\n"
        "    sys.stderr.flush()\n"
        "rc = codes[idx] if idx < len(codes) else codes[-1]\n"
        "sys.exit(rc)\n",
        encoding="utf-8",
    )
    spy.chmod(0o755)
    return spy


def run_under_pty(
    argv: list[str],
    *,
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
    timeout: float = 10.0,
    guard: ResourceGuard | None = None,
) -> tuple[int, str, float, int]:
    """Run argv attached to a genuine controlling PTY (setsid + TIOCSCTTY).

    Returns (exit_code, decoded_output, elapsed_s, child_pid).
    """
    master_fd, slave_fd = pty.openpty()
    start = time.monotonic()
    pid = os.fork()
    if pid == 0:
        try:
            os.close(master_fd)
            os.setsid()
            fcntl.ioctl(slave_fd, termios.TIOCSCTTY, 0)
            os.dup2(slave_fd, 0)
            os.dup2(slave_fd, 1)
            os.dup2(slave_fd, 2)
            if slave_fd > 2:
                os.close(slave_fd)
            if cwd is not None:
                os.chdir(cwd)
            if env is not None:
                os.execvpe(argv[0], argv, dict(env))
            else:
                os.execvp(argv[0], argv)
        except BaseException:
            os._exit(127)
    os.close(slave_fd)
    if guard is not None:
        guard.track_pid(pid)

    chunks: list[bytes] = []
    os.set_blocking(master_fd, False)
    deadline = start + timeout
    try:
        while time.monotonic() < deadline:
            rlist, _, _ = select.select([master_fd], [], [], 0.05)
            if rlist:
                try:
                    data = os.read(master_fd, 65536)
                except OSError as exc:
                    if exc.errno == errno.EIO:
                        break
                    raise
                if not data:
                    break
                chunks.append(data)
            else:
                wpid, status = os.waitpid(pid, os.WNOHANG)
                if wpid == pid:
                    while True:
                        try:
                            extra = os.read(master_fd, 65536)
                        except OSError:
                            break
                        if not extra:
                            break
                        chunks.append(extra)
                    elapsed = time.monotonic() - start
                    return os.waitstatus_to_exitcode(status), b"".join(chunks).decode("utf-8", "replace"), elapsed, pid

        while time.monotonic() < deadline:
            wpid, status = os.waitpid(pid, os.WNOHANG)
            if wpid == pid:
                elapsed = time.monotonic() - start
                return os.waitstatus_to_exitcode(status), b"".join(chunks).decode("utf-8", "replace"), elapsed, pid
            time.sleep(0.01)

        os.kill(pid, signal.SIGKILL)
        _, status = os.waitpid(pid, 0)
        raise TimeoutError(f"PTY command timed out after {timeout}s: {argv}")
    finally:
        try:
            os.close(master_fd)
        except OSError:
            pass


def fill_pipe_nonblocking(fd: int, fill_byte: bytes = b"F") -> int:
    """Fill a pipe writer fd until EAGAIN, restoring original OFD flags."""
    status = fcntl.fcntl(fd, fcntl.F_GETFL)
    count = 0
    try:
        os.set_blocking(fd, False)
        for block in (fill_byte * 4096, fill_byte):
            while True:
                try:
                    count += os.write(fd, block)
                except BlockingIOError:
                    break
        return count
    finally:
        fcntl.fcntl(fd, fcntl.F_SETFL, status)


def create_stderr_sink(sink: str, guard: ResourceGuard) -> int:
    """Create open (subprocess.PIPE), full (blocking full pipe), or epipe stderr sink."""
    if sink == "open":
        return subprocess.PIPE
    reader, writer = os.pipe()
    guard.track_fd(writer)
    if sink == "epipe":
        os.close(reader)
    elif sink == "full":
        guard.track_fd(reader)
        fill_pipe_nonblocking(writer, b"x")
        os.set_blocking(writer, True)
    else:
        os.close(reader)
        raise ValueError(f"Unknown stderr sink mode: {sink}")
    return writer


def read_available(fd: int) -> bytes:
    out = bytearray()
    while True:
        try:
            chunk = os.read(fd, 65536)
        except BlockingIOError:
            break
        if not chunk:
            break
        out.extend(chunk)
    return bytes(out)


def wait_pid_file(pid_file: Path, guard: ResourceGuard, timeout: float = 5.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pid_file.is_file():
            try:
                data = json.loads(pid_file.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("child_pid"):
                    guard.track_pid(data.get("grandchild_pid"))
                    guard.track_pid(data.get("child_pid"))
                    guard.track_pid(data.get("headless_pid"))
                    return data
            except (OSError, json.JSONDecodeError):
                pass
        time.sleep(0.02)
    raise TimeoutError(f"Timed out waiting for PID file {pid_file}")


def wait_pid_dead(pid: int, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        time.sleep(0.02)
    return False
