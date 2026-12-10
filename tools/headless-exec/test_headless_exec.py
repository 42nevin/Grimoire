#!/usr/bin/env python3
"""Red-to-green OS-level regression suite for tools/headless-exec/headless_exec.py.

Proves non-vacuously that batch executions under headless_exec cannot leak a
controlling TTY (/dev/tty -> ENXIO), hang silently past idle/wall ceilings, or
orphan descendant process trees on SIGKILL of the parent supervisor.
"""

from __future__ import annotations

import errno
import contextlib
import fcntl
import io
import json
import os
import pty
import resource
import select
import signal
import subprocess
import sys
import tempfile
import termios
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import headless_exec as he

TOOL_DIR = Path(__file__).resolve().parent
HEADLESS_EXEC = TOOL_DIR / "headless_exec.py"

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


def atomic_pid_writer_snippet(pid_file: Path, *, spawn_grandchild: bool, sig_ign_grandchild: bool, tail_action: str) -> str:
    """Build a short inline Python program that spawns a grandchild and writes PIDs atomically."""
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


class HeadlessExecTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir_obj = tempfile.TemporaryDirectory(prefix="headless_exec_test_")
        self.addCleanup(self._tmpdir_obj.cleanup)
        self.tmpdir = Path(self._tmpdir_obj.name)

    def test_forensics_prefers_cli_to_even_invalid_parent_environment(self) -> None:
        with mock.patch.dict(os.environ, {
            "HEADLESS_FORENSICS": "invalid",
            "HEADLESS_FORENSIC_BUDGET": "NaN",
            "HEADLESS_FORENSIC_DIR": "",
        }):
            ns = he.parse_args([
                "--forensics", "auto", "--forensic-budget", "1.5",
                "--forensic-dir", str(self.tmpdir), "--env-mode", "clean", "--", "/bin/true",
            ])
        self.assertEqual((ns.forensics, ns.forensic_budget), ("auto", 1.5))
        self.assertTrue(ns.forensic_dir.samefile(self.tmpdir))

    def test_parent_forensic_settings_are_resolved_before_clean_env(self) -> None:
        overrides = {
            "HEADLESS_FORENSICS": "off",
            "HEADLESS_FORENSIC_BUDGET": "4",
            "HEADLESS_FORENSIC_DIR": str(self.tmpdir),
        }
        with mock.patch.dict(os.environ, overrides):
            ns = he.parse_args(["--env-mode", "clean", "--", "/bin/true"])
            child_env = he.build_env(dict(os.environ), "clean", [], [], isolated_home=self.tmpdir)
        self.assertEqual((ns.forensics, ns.forensic_budget), ("off", 4))
        self.assertTrue(ns.forensic_dir.samefile(self.tmpdir))
        self.assertTrue(overrides.keys().isdisjoint(child_env))

    def test_invalid_effective_configuration_never_spawns_workload(self) -> None:
        for flag, value in [
            ("--idle-timeout", "nan"), ("--wall-timeout", "inf"), ("--kill-grace", "nan"),
            ("--forensic-budget", "inf"), ("--forensic-budget", "5.01"), ("--forensic-dir", ""),
            ("--forensics", "invalid"),
        ]:
            with self.subTest(flag=flag, value=value), contextlib.redirect_stderr(io.StringIO()):
                with mock.patch.object(he, "_spawn_gated_child") as spawn, self.assertRaises(SystemExit) as exc:
                    he.main([flag, value, "--", "/bin/true"])
                self.assertEqual(exc.exception.code, 2)
                spawn.assert_not_called()
        with mock.patch.dict(os.environ, {"HEADLESS_FORENSIC_BUDGET": "invalid"}):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
                he.main(["--", "/bin/true"])
            self.assertEqual(exc.exception.code, 2)

    def test_zero_budget_runs_the_workload_without_starting_a_probe(self) -> None:
        ns = he.parse_args(["--forensic-budget", "0", "--forensic-dir", str(self.tmpdir), "--", "/bin/echo", "ok"])
        with mock.patch.object(he, "_ForensicProbe") as launch:
            result = he.run_headless(ns)
        launch.assert_not_called()
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.tail_lines, ["ok"])
        self.assertEqual(result.forensics["status"], "disabled")

    def _register_cleanup_pids(self, *pids: int | None) -> None:
        def _cleanup() -> None:
            for pid in pids:
                if pid and pid > 1:
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass

        self.addCleanup(_cleanup)

    def _wait_pid_file(self, pid_file: Path, timeout: float = 5.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if pid_file.is_file():
                try:
                    data = json.loads(pid_file.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and data.get("child_pid"):
                        self._register_cleanup_pids(
                            data.get("grandchild_pid"),
                            data.get("child_pid"),
                            data.get("headless_pid"),
                        )
                        return data
                except (OSError, json.JSONDecodeError):
                    pass
            time.sleep(0.02)
        self.fail(f"Timed out waiting for PID file {pid_file}")

    def _assert_pid_dead(self, pid: int, label: str, timeout: float = 3.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            except PermissionError:
                self.fail(f"{label} pid={pid} still exists (PermissionError)")
            time.sleep(0.03)
        self.fail(f"{label} pid={pid} remained alive after {timeout}s")

    def _run_under_pty(self, argv: list[str], timeout: float = 10.0) -> tuple[int, str, float]:
        """Run argv attached to a genuine controlling PTY (setsid + TIOCSCTTY)."""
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
                os.execvp(argv[0], argv)
            except BaseException:
                os._exit(127)
        os.close(slave_fd)
        self._register_cleanup_pids(pid)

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
                        return os.waitstatus_to_exitcode(status), b"".join(chunks).decode("utf-8", "replace"), elapsed

            # Master hit EOF/EIO; wait causally for child exit up to deadline.
            while time.monotonic() < deadline:
                wpid, status = os.waitpid(pid, os.WNOHANG)
                if wpid == pid:
                    elapsed = time.monotonic() - start
                    return os.waitstatus_to_exitcode(status), b"".join(chunks).decode("utf-8", "replace"), elapsed
                time.sleep(0.01)

            os.kill(pid, signal.SIGKILL)
            _, status = os.waitpid(pid, 0)
            self.fail(f"PTY command timed out after {timeout}s: {argv}")
        finally:
            try:
                os.close(master_fd)
            except OSError:
                pass

    def _run_headless(self, extra_args: list[str], child_cmd: list[str], env: dict[str, str] | None = None, timeout: float = 10.0) -> tuple[subprocess.CompletedProcess[str], float]:
        self.assertTrue(HEADLESS_EXEC.is_file(), f"Missing {HEADLESS_EXEC}")
        cmd = [sys.executable, str(HEADLESS_EXEC), *extra_args, "--", *child_cmd]
        start = time.monotonic()
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=timeout)
        return proc, time.monotonic() - start

    def test_pty_parent_cannot_leak_controlling_tty_or_dev_tty(self) -> None:
        # Anti-vacuity witness: direct PTY execution HAS a controlling TTY and opens /dev/tty.
        direct_code, direct_out, _ = self._run_under_pty([sys.executable, "-c", TTY_PROBE_CODE])
        self.assertEqual(direct_code, 0, direct_out)
        direct_json = json.loads(direct_out.replace("\r", "").strip().splitlines()[-1])
        self.assertEqual(direct_json["isatty"], [True, True, True])
        self.assertIsNone(direct_json["dev_tty_errno"])

        # Under headless_exec inside the exact same controlling PTY, TTY is detached.
        self.assertTrue(HEADLESS_EXEC.is_file(), f"Missing {HEADLESS_EXEC}")
        code, out, elapsed = self._run_under_pty(
            [sys.executable, str(HEADLESS_EXEC), "--idle-timeout", "5", "--wall-timeout", "10", "--", sys.executable, "-c", TTY_PROBE_CODE]
        )
        self.assertEqual(code, 0, out)
        self.assertLess(elapsed, 3.0)
        wrapped_json = json.loads(out.replace("\r", "").strip().splitlines()[-1])
        self.assertEqual(wrapped_json["isatty"], [False, False, False])
        self.assertEqual(wrapped_json["dev_tty_errno"], errno.ENXIO)

    def test_interactive_tty_blocker_fails_fast_instead_of_hanging(self) -> None:
        self.assertTrue(HEADLESS_EXEC.is_file(), f"Missing {HEADLESS_EXEC}")
        blocker_code = (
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
        code, out, elapsed = self._run_under_pty(
            [sys.executable, str(HEADLESS_EXEC), "--idle-timeout", "5", "--wall-timeout", "10", "--", sys.executable, "-c", blocker_code]
        )
        self.assertEqual(code, 1, out)
        self.assertLess(elapsed, 3.0)
        self.assertIn("0 passed, 3 failed", out)

    def test_idle_timeout_reaps_entire_pgid_including_sigterm_ignoring_grandchild_and_writes_receipt(self) -> None:
        pid_file = self.tmpdir / "idle_pids.json"
        receipt_file = self.tmpdir / "idle_receipt.json"
        child_code = atomic_pid_writer_snippet(
            pid_file,
            spawn_grandchild=True,
            sig_ign_grandchild=True,
            tail_action="print('0 passed, 3 failed', flush=True)\ntime.sleep(60)",
        )
        proc, elapsed = self._run_headless(
            ["--idle-timeout", "0.5", "--wall-timeout", "10", "--kill-grace", "0.25", "--receipt", str(receipt_file)],
            [sys.executable, "-c", child_code],
        )
        pids = self._wait_pid_file(pid_file)
        self.assertEqual(proc.returncode, 124, proc.stderr)
        self.assertLess(elapsed, 3.0)
        self._assert_pid_dead(pids["child_pid"], "child")
        self._assert_pid_dead(pids["grandchild_pid"], "sigterm-ignoring grandchild")

        receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
        self.assertEqual(receipt["schema_version"], 1)
        self.assertEqual(receipt["outcome"], "idle_timeout")
        self.assertEqual(receipt["exit_code"], 124)
        self.assertTrue(any("0 passed, 3 failed" in line for line in receipt["tail_lines"]), receipt)
        self.assertTrue(receipt["diagnostics"]["pgid_ps"], receipt)
        with self.assertRaises(ProcessLookupError):
            os.killpg(receipt["pgid"], 0)
        evidence = receipt["diagnostics"]["forensics"]
        self.assertIn(evidence["status"], ("captured", "partial"))
        self.assertIn("reason", evidence)
        tree = Path(evidence["tree_path"])
        self.assertIn("tree_path=", proc.stderr)
        self.assertEqual(tree.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(tree.stat().st_mode & 0o777, 0o600)
        self.assertIn(pids["grandchild_pid"], {member["pid"] for member in json.loads(tree.read_text())["members"]})

    def test_stderr_progress_resets_idle_timeout_while_wall_timeout_enforces_ceiling(self) -> None:
        receipt_file = self.tmpdir / "wall_receipt.json"
        child_code = (
            "import sys, time\n"
            "for _ in range(200):\n"
            "    sys.stderr.write('tick\\n')\n"
            "    sys.stderr.flush()\n"
            "    time.sleep(0.12)\n"
        )
        proc, elapsed = self._run_headless(
            ["--idle-timeout", "0.5", "--wall-timeout", "1.1", "--kill-grace", "0.2", "--receipt", str(receipt_file)],
            [sys.executable, "-c", child_code],
        )
        self.assertEqual(proc.returncode, 125, proc.stderr)
        self.assertGreaterEqual(elapsed, 0.95)
        self.assertLess(elapsed, 3.5)
        receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
        self.assertEqual(receipt["outcome"], "wall_timeout")
        self.assertEqual(receipt["exit_code"], 125)

    def test_success_discards_evidence_after_workload_observes_the_tree(self) -> None:
        code = (
            "from pathlib import Path\n"
            "import sys, time\n"
            "base = Path(sys.argv[1])\n"
            "while not list(base.glob('headless-forensics-*/tree.json')):\n"
            "    time.sleep(0.005)\n"
            "print('observed speculative tree', flush=True)\n"
        )
        proc, _ = self._run_headless(
            ["--idle-timeout", "2", "--forensic-budget", "1", "--forensic-dir", str(self.tmpdir)],
            [sys.executable, "-c", code, str(self.tmpdir)],
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("observed speculative tree", proc.stdout)
        self.assertEqual(list(self.tmpdir.glob("headless-forensics-*")), [])

    def test_timeout_reports_a_locator_without_a_receipt(self) -> None:
        proc, _ = self._run_headless(
            ["--idle-timeout", "0.8", "--forensic-dir", str(self.tmpdir)],
            [sys.executable, "-c", "import time; time.sleep(10)"],
        )
        self.assertEqual(proc.returncode, 124, proc.stderr)
        trees = list(self.tmpdir.glob("headless-forensics-*/tree.json"))
        self.assertEqual(len(trees), 1, proc.stderr)
        tree, = trees
        self.assertIn(f"tree_path={json.dumps(str(tree.resolve()))}", proc.stderr)

    def test_missing_system_temp_preserves_timeout_with_forensics_auto_and_off(self) -> None:
        driver = (
            f"import sys; sys.path.insert(0, {str(TOOL_DIR)!r}); import headless_exec as he\n"
            "from unittest.mock import patch\n"
            "with patch.object(he.tempfile, 'gettempdir', side_effect=FileNotFoundError(2, 'no temp')) as lookup:\n"
            "    rc = he.main()\n"
            "    if sys.argv[2] == 'off': lookup.assert_not_called()\n"
            "sys.exit(rc)\n"
        )
        for mode, status in (("auto", "unavailable reason=evidence_directory_unavailable"),
                             ("off", "disabled reason=forensics_off_or_zero_budget")):
            with self.subTest(mode=mode):
                proc = subprocess.run([
                    sys.executable, "-B", "-c", driver, "--forensics", mode, "--idle-timeout", "0.2",
                    "--kill-grace", "0.05", "--", "/bin/sleep", "5",
                ], capture_output=True, text=True, timeout=3)
                self.assertEqual(proc.returncode, 124, proc.stderr)
                self.assertIn(f"forensics={status}", proc.stderr)

    def _speculative_disposal_command(
        self, base: Path, *, force_selector: bool, stall: bool, receipt: bool,
    ) -> list[str]:
        driver = (
            f"import os, sys, threading, time; sys.path.insert(0, {str(TOOL_DIR)!r}); import headless_exec as he\n"
            f"if {force_selector!r} and hasattr(he.select, 'KQ_FILTER_PROC'): del he.select.KQ_FILTER_PROC\n"
            "original = he.os.unlink\n"
            "def unlink(path, *, dir_fd=None):\n"
            "    if path == 'tree.json' and dir_fd is not None:\n"
            f"        open({str(base / 'unlink-entered')!r}, 'w').close()\n"
            + ("        threading.Event().wait()\n" if stall else "        time.sleep(0.35)\n")
            + "        original(path, dir_fd=dir_fd)\n"
            "        os.write(1, b'disposed speculative evidence\\n')\n"
            "    else:\n"
            "        original(path, dir_fd=dir_fd)\n"
            "he.os.unlink = unlink\n"
            "sys.exit(he.main())\n"
        )
        workload = (
            "from pathlib import Path\n"
            "import sys, time\n"
            "base = Path(sys.argv[1])\n"
            "while not list(base.glob('headless-forensics-*/tree.json')): time.sleep(0.005)\n"
            "(base / 'observed-tree').touch()\n"
        )
        return [
            sys.executable, "-B", "-c", driver, "--wall-timeout", "2", "--idle-timeout", "1.5",
            "--kill-grace", "0.05", "--forensic-dir", str(base),
            *(["--receipt", str(base / "receipt.json")] if receipt else []),
            "--", sys.executable, "-c", workload, str(base),
        ]

    def test_cli_success_waits_for_delayed_speculative_disposal(self) -> None:
        for force_selector in (False, True):
            with self.subTest(selector=force_selector), tempfile.TemporaryDirectory(dir=self.tmpdir) as directory:
                base = Path(directory)
                proc = subprocess.run(
                    self._speculative_disposal_command(base, force_selector=force_selector, stall=False, receipt=True),
                    capture_output=True, text=True, timeout=4,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertTrue((base / "observed-tree").is_file())
                self.assertEqual(list(base.glob("headless-forensics-*")), [])
                self.assertIn("disposed speculative evidence", proc.stdout)
                self.assertEqual(json.loads((base / "receipt.json").read_text())["outcome"], "completed")

    def test_cli_stalled_speculative_unlink_preserves_completed_receipt(self) -> None:
        for force_selector in (False, True):
            with self.subTest(selector=force_selector), tempfile.TemporaryDirectory(dir=self.tmpdir) as directory:
                base = Path(directory)
                start = time.monotonic()
                proc = subprocess.run(
                    self._speculative_disposal_command(base, force_selector=force_selector, stall=True, receipt=True),
                    capture_output=True, text=True, timeout=3,
                )
                self.assertLess(time.monotonic() - start, 1.85)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertTrue((base / "unlink-entered").is_file())
                self.assertTrue((base / "observed-tree").is_file())
                self.assertIn("cleanup=cleanup_pending", proc.stderr)
                data = json.loads((base / "receipt.json").read_text())
                self.assertEqual((data["outcome"], data["exit_code"]), ("completed", 0))
                evidence = data["diagnostics"]["forensics"]
                self.assertEqual(evidence["cleanup"], "cleanup_pending")
                self.assertTrue({"tree_path", "stack_path"}.isdisjoint(evidence))
                self.assertTrue(list(base.glob("headless-forensics-*/tree.json")), "unlink fault not exercised")

    def test_cli_signal_interrupts_stalled_speculative_unlink_without_receipt(self) -> None:
        for force_selector in (False, True):
            for sig in (signal.SIGTERM, signal.SIGINT):
                with self.subTest(selector=force_selector, signal=sig), tempfile.TemporaryDirectory(dir=self.tmpdir) as directory:
                    base = Path(directory)
                    cmd = self._speculative_disposal_command(base, force_selector=force_selector, stall=True, receipt=False)
                    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
                        try:
                            entered = base / "unlink-entered"
                            deadline = time.monotonic() + 1.5
                            while not entered.is_file() and time.monotonic() < deadline:
                                time.sleep(0.005)
                            self.assertTrue(entered.is_file(), "workload did not reach speculative tree unlink")
                            proc.send_signal(sig)
                            _, stderr = proc.communicate(timeout=0.4)
                        finally:
                            if proc.poll() is None:
                                proc.kill()
                                proc.communicate(timeout=1)
                    self.assertEqual(proc.returncode, 0, stderr)
                    self.assertTrue((base / "observed-tree").is_file())
                    self.assertIn("cleanup=cleanup_pending", stderr)
                    self.assertNotIn("tree_path=", stderr)
                    self.assertNotIn("stack_path=", stderr)

    def test_invalidated_probe_reports_cleanup_failure_after_activity(self) -> None:
        for selector in (False, True):
            with self.subTest(selector=selector), tempfile.TemporaryDirectory(dir=self.tmpdir) as tmp:
                base = Path(tmp)
                cmd = self._speculative_disposal_command(base, force_selector=selector, stall=False, receipt=True)
                cmd[3] = cmd[3].replace("time.sleep(0.35)", "raise OSError(5, 'unlink failed')")
                cmd[-2] += "print('fresh activity', flush=True)\ntime.sleep(0.20)\n"
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=3)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn("fresh activity", proc.stdout)
                self.assertIn("cleanup=owner_cleanup_needed", proc.stderr)
                evidence = json.loads((base / "receipt.json").read_text())["diagnostics"]["forensics"]
                self.assertEqual(evidence["cleanup"], "owner_cleanup_needed")
                self.assertTrue({"tree_path", "stack_path"}.isdisjoint(evidence))

    def test_signals_and_reader_recovery_when_both_streams_are_full(self) -> None:
        for selector in (False, True):
            for sig in (None, signal.SIGTERM, signal.SIGINT):
                with self.subTest(selector=selector, signal=sig), tempfile.TemporaryDirectory(dir=self.tmpdir) as tmp:
                    self._check_dual_sink_drain(Path(tmp), selector, sig)

    def _check_dual_sink_drain(self, base, selector, sig):
        marker, receipt = base / "drain", base / "receipt.json"
        driver = self._loop_driver(selector) + (
            "old_wait = he._TeardownClock.wait\n"
            "def wait(clock, *args, **kwargs):\n"
            f"    open({str(marker)!r}, 'a').close()\n"
            "    return old_wait(clock, *args, **kwargs)\n"
            "he._TeardownClock.wait = wait\n"
            "he.main(hard_exit=True)\n"
        )
        with contextlib.ExitStack() as stack:
            sinks = [os.pipe(), os.pipe()]
            for reader, writer in sinks:
                stack.callback(os.close, reader)
                stack.callback(os.close, writer)
                os.set_blocking(reader, False)
                os.set_blocking(writer, False)
                for chunk in (b"x" * 4096, b"x"):
                    while True:
                        try:
                            os.write(writer, chunk)
                        except BlockingIOError:
                            break
                os.set_blocking(writer, True)
            start = time.monotonic()
            with subprocess.Popen([
                sys.executable, "-B", "-c", driver, "--wall-timeout", "0.5", "--forensics", "off",
                "--receipt", str(receipt), "--", "/bin/sh", "-c", "printf output; printf error >&2; exit 23",
            ], stdout=sinks[0][1], stderr=sinks[1][1]) as proc:
                try:
                    while not marker.exists() and time.monotonic() - start < 0.75:
                        time.sleep(0.001)
                    self.assertTrue(marker.exists(), "ordinary drain did not begin")
                    if sig is not None:
                        proc.send_signal(sig)
                        self.assertEqual(proc.wait(timeout=0.45), 23)
                    else:
                        chunks = [self._read_available(reader) for reader, _ in sinks]
                        self.assertEqual(proc.wait(timeout=0.7), 23)
                        self.assertIn(b"output", chunks[0] + self._read_available(sinks[0][0]))
                        self.assertIn(b"error", chunks[1] + self._read_available(sinks[1][0]))
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=1)
            self.assertLess(time.monotonic() - start, 0.75)
        data = json.loads(receipt.read_text())
        self.assertEqual(data["exit_code"], 23)
        diagnostics = data["diagnostics"]
        self.assertEqual(diagnostics["stdout_dropped_bytes"], 0 if sig is None else len(b"output"))
        self.assertEqual(diagnostics["stderr_dropped_bytes"], 0 if sig is None else len(b"error"))

    @staticmethod
    def _read_available(fd):
        result = bytearray()
        while True:
            try:
                chunk = os.read(fd, 65536)
            except BlockingIOError:
                break
            if not chunk:
                break
            result.extend(chunk)
        return bytes(result)

    def test_real_shared_pipe_priority_dispatch_and_full_cutoff_on_both_pollers(self) -> None:
        for selector in (False, True):
            for mode in ("priority-first", "dispatch-first", "full-through-cutoff"):
                with self.subTest(selector=selector, mode=mode), tempfile.TemporaryDirectory(dir=self.tmpdir) as tmp:
                    self._check_shared_pipe_boundary(Path(tmp), selector, mode)

    def _check_shared_pipe_boundary(self, base, selector, mode):
        ready, release = base / "ready", base / "ready-release"
        dispatched, returned = base / "dispatched", base / "returned"
        note, receipt = base / "note", base / "receipt.json"
        driver = self._loop_driver(selector) + (
            "import errno, os, time\n"
            "from pathlib import Path\n"
            "old_poll, old_write, old_open = he.select.poll, os.write, os.open\n"
            "old_priority = he.AsyncForwarder.priority\n"
            "class GatePoll:\n"
            "    def __init__(self): self.poller, self.first = old_poll(), True\n"
            "    def register(self, *args): return self.poller.register(*args)\n"
            "    def poll(self, timeout):\n"
            "        events = self.poller.poll(timeout)\n"
            "        if events and self.first:\n"
            "            self.first = False\n"
            f"            Path({str(ready)!r}).touch()\n"
            "            end = time.monotonic() + 1.5\n"
            f"            while not Path({str(release)!r}).exists() and time.monotonic() < end: time.sleep(.001)\n"
            "        return events\n"
            "def write(fd, data):\n"
            "    ordinary = fd in (1, 2) and data[:1] in (b'O', b'E')\n"
            f"    if ordinary: Path({str(dispatched)!r}).write_bytes(data[:1])\n"
            "    n = old_write(fd, data)\n"
            f"    if ordinary: Path({str(returned)!r}).touch()\n"
            "    return n\n"
            "def priority(writer, data, *args):\n"
            "    old_priority(writer, data, *args)\n"
            f"    if b'outcome=wall_timeout' in data: Path({str(note)!r}).write_bytes(data)\n"
            "def blocking_fixture(path, *args, **kwargs):\n"
            "    if str(path) in ('/proc/self/fd/1', '/proc/self/fd/2'): raise FileNotFoundError(errno.ENOENT, 'fixture uses the shared blocking fallback')\n"
            "    return old_open(path, *args, **kwargs)\n"
            "he.select.poll, os.write, os.open = GatePoll, write, blocking_fixture\n"
            "he.AsyncForwarder.priority = priority\n"
            "he.main(hard_exit=True)\n"
        )
        command = [
            sys.executable, "-B", "-c", driver, "--wall-timeout", "0.55", "--kill-grace", "0.02",
            "--forensics", "off", "--receipt", str(receipt), "--", sys.executable, "-c",
            "import os,time; os.write(1,b'O'*1536); os.write(2,b'E'*1536); time.sleep(10)",
        ]
        with contextlib.ExitStack() as stack:
            reader, writer = os.pipe()
            alias = os.dup(writer)
            for fd in (reader, writer, alias):
                stack.callback(os.close, fd)
            os.set_blocking(reader, False)
            flags = fcntl.fcntl(alias, fcntl.F_GETFL)
            with subprocess.Popen(command, stdout=writer, stderr=writer) as proc:
                start = time.monotonic()
                try:
                    self._await_barrier(ready, start + 0.45)
                    self.assertEqual(fcntl.fcntl(alias, fcntl.F_GETFL), flags)
                    filled = self._fill_fixture_pipe(alias)
                    # Darwin can set a kernel bookkeeping bit on the first
                    # write. The rival just wrote; use its new status baseline.
                    filled_flags = fcntl.fcntl(alias, fcntl.F_GETFL)
                    self.assertEqual(filled_flags & os.O_NONBLOCK, flags & os.O_NONBLOCK)
                    if mode != "priority-first":
                        release.touch()
                        self._await_barrier(dispatched, start + 0.46)
                        self.assertFalse(returned.exists(), "ordinary write did not block on the real pipe")
                    self._await_barrier(note, start + 1)
                    self.assertEqual(fcntl.fcntl(alias, fcntl.F_GETFL), filled_flags)
                    if mode == "priority-first":
                        self.assertFalse(dispatched.exists(), "ordinary bytes dispatched before releasing POLLOUT")
                        release.touch()
                    if mode == "full-through-cutoff":
                        self.assertEqual(proc.wait(timeout=0.4), 125)
                        received = self._read_available(reader)
                    else:
                        # Recover the reader during the same priority reserve.
                        received = bytearray(self._read_available(reader))
                        limit = start + 1.1
                        while proc.poll() is None and time.monotonic() < limit:
                            time.sleep(0.001)
                            received.extend(self._read_available(reader))
                        self.assertEqual(proc.wait(timeout=0.05), 125)
                        received.extend(self._read_available(reader))
                    self.assertLess(time.monotonic() - start, 1.15)
                    self.assertEqual(fcntl.fcntl(alias, fcntl.F_GETFL), filled_flags)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=1)
        warning = note.read_bytes()
        self.assertEqual(received[:filled], b"F"*filled)
        payload = received[filled:]
        data = json.loads(receipt.read_text())
        self.assertEqual((data["outcome"], data["exit_code"]), ("wall_timeout", 125))
        diagnostics = data["diagnostics"]
        if mode == "priority-first":
            self.assertEqual(payload, warning)
            self.assertFalse(dispatched.exists())
            self.assertEqual((diagnostics["stdout_dropped_bytes"], diagnostics["stderr_dropped_bytes"]), (1536, 1536))
        else:
            tag = dispatched.read_bytes()
            self.assertIn(tag, (b"O", b"E"))
            if mode == "dispatch-first":
                self.assertEqual(payload, tag*512 + warning)
            else:
                self.assertEqual(payload, b"")
                self.assertFalse(returned.exists())
            self.assertEqual(diagnostics["stdout_dropped_bytes"], 1536 - (512 if tag == b"O" else 0))
            self.assertEqual(diagnostics["stderr_dropped_bytes"],
                             1536 - (512 if tag == b"E" else 0) + (len(warning) if mode == "full-through-cutoff" else 0))
        self.assertEqual(diagnostics["stdout_unresolved_bytes"],
                         512 if mode == "full-through-cutoff" and tag == b"O" else 0)
        self.assertEqual(diagnostics["stderr_unresolved_bytes"],
                         512 if mode == "full-through-cutoff" and tag == b"E" else 0)

    def _await_barrier(self, path, deadline):
        while not path.is_file() and time.monotonic() < deadline:
            time.sleep(0.001)
        self.assertTrue(path.is_file(), f"barrier not reached: {path.name}")

    @staticmethod
    def _fill_fixture_pipe(fd):
        # Competing writer fills the pipe while the wrapper's poll is paused.
        # The fixture restores its own OFD before releasing wrapper dispatch.
        status = fcntl.fcntl(fd, fcntl.F_GETFL)
        count = 0
        try:
            os.set_blocking(fd, False)
            for block in (b"F"*4096, b"F"):
                while True:
                    try:
                        count += os.write(fd, block)
                    except BlockingIOError:
                        break
            return count
        finally:
            fcntl.fcntl(fd, fcntl.F_SETFL, status)

    def _matrix_stderr(self, sink: str, stack: contextlib.ExitStack):
        if sink == "open":
            return subprocess.PIPE
        reader, writer = os.pipe()
        stack.callback(os.close, writer)
        if sink == "epipe":
            os.close(reader)
        else:
            stack.callback(os.close, reader)
            os.set_blocking(writer, False)
            for chunk in (b"x" * 4096, b"x"):
                while True:
                    try:
                        os.write(writer, chunk)
                    except BlockingIOError:
                        break
            os.set_blocking(writer, True)
        return writer

    def _loop_driver(self, selector: bool) -> str:
        return (
            f"import sys; sys.path.insert(0, {str(TOOL_DIR)!r}); import headless_exec as he\n"
            f"if {selector!r} and hasattr(he.select, 'KQ_FILTER_PROC'): del he.select.KQ_FILTER_PROC\n"
        )

    def test_post_loop_outcome_sink_receipt_matrix(self) -> None:
        self.assertEqual(self._run_teardown_matrix(), 96)

    def _run_teardown_matrix(self) -> int:
        cases = [
            (0, "completed", "pass"), (23, "completed", "sys.exit(23)"),
            (143, "completed", "os.kill(os.getpid(), signal.SIGTERM)"),
            (124, "idle_timeout", "time.sleep(2)"), (125, "wall_timeout", "time.sleep(2)"),
            (129, "parent_died", "time.sleep(2)"),
            (143, "signal_terminated", "time.sleep(.03); os.kill(os.getppid(), signal.SIGTERM); time.sleep(2)"),
            (130, "signal_terminated", "time.sleep(.03); os.kill(os.getppid(), signal.SIGINT); time.sleep(2)"),
        ]
        completed = 0
        for selector in (False, True):
            for index, (code, outcome, workload) in enumerate(cases):
                for receipt in (False, True):
                    for sink in ("open", "full", "epipe"):
                        with self.subTest(selector=selector, case=index, receipt=receipt, sink=sink):
                            self._check_teardown_cell(selector, index, code, outcome, workload, receipt, sink)
                            completed += 1
        return completed

    def _check_teardown_cell(self, selector, index, code, outcome, workload, receipt, sink):
        path = self.tmpdir / f"matrix-{selector}-{index}-{receipt}-{sink}.json"
        driver = self._loop_driver(selector)
        if outcome == "parent_died":
            driver += (
                "import os\n"
                "real_parent = os.getppid()\n"
                "seen = iter([real_parent])\n"
                "he.os.getppid = lambda: next(seen, 1)\n"
            )
        driver += "he.main(hard_exit=True)"
        args = ["--wall-timeout", "0.15" if outcome == "wall_timeout" else "0.65",
                "--idle-timeout", "0.12" if outcome == "idle_timeout" else "1",
                "--kill-grace", "0.02", "--forensics", "off"]
        if receipt:
            args.extend(["--receipt", str(path)])
        start = time.monotonic()
        with contextlib.ExitStack() as stack:
            proc = subprocess.run([
                sys.executable, "-B", "-c", driver, *args, "--", sys.executable, "-c",
                "import os, signal, sys, time; " + workload,
            ], stderr=self._matrix_stderr(sink, stack), stdout=subprocess.PIPE, text=True, timeout=1.7)
        self.assertLess(time.monotonic() - start, 1.5)
        self.assertEqual(proc.returncode, code, proc.stderr)
        if sink == "open":
            if outcome == "completed":
                self.assertEqual(proc.stderr, "")
            else:
                self.assertIn(f"outcome={outcome}", proc.stderr)
                self.assertIn(f"exit_code={code}", proc.stderr)
                self.assertIn("forensics=disabled", proc.stderr)
        if receipt:
            data = json.loads(path.read_text())
            self.assertEqual((data["outcome"], data["exit_code"]), (outcome, code))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            if sink != "open" and outcome != "completed":
                self.assertGreater(data["diagnostics"]["stderr_dropped_bytes"], 0)
        else:
            self.assertFalse(path.exists())

    def test_unlaunched_outcomes_share_bounded_priority_reporter(self) -> None:
        denied = self.tmpdir / "not-executable"
        denied.write_text("#!/bin/sh\nexit 0\n")
        cases = [
            (125, "/bin/true", "0.000001"),
            (126, str(denied), "0.6"),
            (127, str(self.tmpdir / "does-not-exist"), "0.6"),
        ]
        for selector in (False, True):
            for code, cmd, wall in cases:
                for sink in ("open", "full"):
                    with self.subTest(selector=selector, exit_code=code, sink=sink), contextlib.ExitStack() as stack:
                        proc = subprocess.run([
                            sys.executable, "-B", "-c", self._loop_driver(selector) + "he.main(hard_exit=True)",
                            "--wall-timeout", wall, "--", cmd,
                        ], stdout=subprocess.PIPE, stderr=self._matrix_stderr(sink, stack), text=True, timeout=1)
                        self.assertEqual(proc.returncode, code, proc.stderr)
                        if sink == "open":
                            self.assertIn(f"exit_code={code}", proc.stderr)
                            self.assertIn("reason=workload_not_started", proc.stderr)

    def test_faulted_final_io_preserves_latch_and_filesystem_ownership(self) -> None:
        for selector in (False, True):
            for fault in ("fsync", "replace", "lease", "home"):
                for sig in (None, signal.SIGTERM, signal.SIGINT):
                    with self.subTest(selector=selector, fault=fault, signal=sig):
                        self._check_final_io_fault(selector, fault, sig)

    def _check_final_io_fault(self, selector, fault, sig):
        with tempfile.TemporaryDirectory(dir=self.tmpdir) as tmp:
            base = Path(tmp).resolve()
            receipt, barrier = base / "receipt.json", base / "entered"
            receipt.write_text('{"previous":true}\n')
            receipt.chmod(0o400)
            driver = self._loop_driver(selector) + (
                "import errno, os, threading\n"
                f"fault, marker, receipt = {fault!r}, {str(barrier)!r}, {str(receipt)!r}\n"
                f"hold = {sig is not None!r}\n"
                "old_fsync, old_replace, old_unlink, old_rmtree = os.fsync, os.replace, os.unlink, he.shutil.rmtree\n"
                "def fail(path):\n"
                "    with open(marker, 'w') as stream: stream.write(str(path))\n"
                "    if hold: threading.Event().wait()\n"
                "    raise OSError(errno.EIO, 'injected final I/O failure')\n"
                "def sync(fd):\n"
                "    if fault == 'fsync': fail(receipt)\n"
                "    return old_fsync(fd)\n"
                "def replace(src, dst, **kwargs):\n"
                "    if fault == 'replace' and str(dst) in (receipt, os.path.basename(receipt)): fail(dst)\n"
                "    return old_replace(src, dst, **kwargs)\n"
                "def unlink(path, *args, **kwargs):\n"
                "    if fault == 'lease' and str(path).endswith('.lease.json'): fail(path)\n"
                "    return old_unlink(path, *args, **kwargs)\n"
                "def rmtree(path, *args, **kwargs):\n"
                "    if fault == 'home' and os.path.basename(path).startswith('headless_exec_home_'): fail(path)\n"
                "    return old_rmtree(path, *args, **kwargs)\n"
                "os.fsync, os.replace, os.unlink, he.shutil.rmtree = sync, replace, unlink, rmtree\n"
                "he.main(hard_exit=True)\n"
            )
            args = ["--wall-timeout", "0.65", "--kill-grace", "0.05", "--forensics", "off", "--receipt", str(receipt)]
            if fault == "lease":
                args += ["--lease-dir", str(base / "leases")]
            if fault == "home":
                args += ["--env-mode", "clean"]
            env = {**os.environ, "TMPDIR": str(base)}
            with subprocess.Popen([
                sys.executable, "-B", "-c", driver, *args, "--", "/bin/sh", "-c", "exit 23",
            ], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env) as proc:
                try:
                    if sig is not None:
                        deadline = time.monotonic() + 1.0
                        while not barrier.is_file() and time.monotonic() < deadline:
                            time.sleep(0.001)
                        self.assertTrue(barrier.is_file(), "fault barrier was not reached")
                        proc.send_signal(sig)
                    _, stderr = proc.communicate(timeout=0.95)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.communicate(timeout=1)
            self.assertEqual(proc.returncode, 23, stderr)
            self.assertTrue(barrier.is_file())
            self.assertFalse(list(base.glob(".receipt.json.tmp.*")))
            self.assertEqual(receipt.stat().st_mode & 0o777, 0o400)
            data = json.loads(receipt.read_text())
            if fault in ("fsync", "replace"):
                self.assertEqual(data, {"previous": True})
                self.assertIn("receipt unavailable", stderr)
            else:
                self.assertEqual((data["outcome"], data["exit_code"]), ("completed", 23))
                expected = "owner_cleanup_needed" if sig is None else "cleanup_pending"
                self.assertEqual(data["diagnostics"]["forensics"]["cleanup"], expected)
                self.assertIn(f"cleanup={expected}", stderr)
                if fault == "lease":
                    lease, = (base / "leases").glob("*.lease.json")
                    with lease.open() as lock:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_cancel_after_last_receipt_check_revokes_actual_rename_on_both_pollers(self) -> None:
        for selector in (False, True):
            with self.subTest(selector=selector), tempfile.TemporaryDirectory(dir=self.tmpdir) as tmp:
                base = Path(tmp)
                ready, verdict, receipt = base / "ready", base / "rename-result", base / "receipt.json"
                receipt.write_text('{"old":true}')
                driver = self._loop_driver(selector) + (
                    "import errno, os, stat, threading\n"
                    "from pathlib import Path\n"
                    "current, cancelled = threading.local(), threading.Event()\n"
                    "old_check, old_commit, old_cancel = he._BackgroundCall.check, he._ReceiptOwner._commit, he._ReceiptOwner.cancel\n"
                    "old_replace, old_unlink = os.replace, os.unlink\n"
                    "def check(job):\n"
                    "    old_check(job)\n"
                    "    if getattr(current, 'committing', False):\n"
                    f"        Path({str(ready)!r}).touch()\n"
                    "        cancelled.wait(2)\n"
                    "def commit(owner, job):\n"
                    "    current.committing = True\n"
                    "    try: return old_commit(owner, job)\n"
                    "    finally: current.committing = False\n"
                    "def cancel(owner):\n"
                    "    result = old_cancel(owner)\n"
                    "    cancelled.set()\n"
                    "    return result\n"
                    "def unlink(path, **kwargs):\n"
                    "    if '.receipt.json.tmp.' in str(path): threading.Event().wait()\n"
                    "    return old_unlink(path, **kwargs)\n"
                    "def replace(src, dst, **kwargs):\n"
                    "    try: old_replace(src, dst, **kwargs)\n"
                    "    except OSError as exc:\n"
                    "        revoked = stat.S_ISFIFO(os.fstat(kwargs['src_dir_fd']).st_mode)\n"
                    f"        Path({str(verdict)!r}).write_text(str((revoked, exc.errno)))\n"
                    "        raise\n"
                    f"    Path({str(verdict)!r}).write_text('replaced')\n"
                    "he._BackgroundCall.check, he._ReceiptOwner._commit, he._ReceiptOwner.cancel = check, commit, cancel\n"
                    "os.replace, os.unlink = replace, unlink\n"
                    "he.main(hard_exit=True)\n"
                )
                with subprocess.Popen([
                    sys.executable, "-B", "-c", driver, "--wall-timeout", "0.75",
                    "--forensics", "off", "--receipt", str(receipt), "--", "/bin/sh", "-c", "exit 23",
                ], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
                    try:
                        until = time.monotonic() + 0.8
                        while not ready.exists() and time.monotonic() < until:
                            time.sleep(0.001)
                        self.assertTrue(ready.is_file(), "worker did not reach its final successful check")
                        self.assertFalse(verdict.exists(), "rename entered before cancellation")
                        proc.send_signal(signal.SIGTERM)
                        _, stderr = proc.communicate(timeout=0.7)
                    finally:
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait(timeout=1)
                self.assertEqual(proc.returncode, 23, stderr)
                self.assertIn("receipt unavailable", stderr)
                self.assertIn(verdict.read_text(), (str((True, errno.ENOTDIR)), str((True, errno.ENOTSUP))))
                self.assertEqual(json.loads(receipt.read_text()), {"old": True})
                self.assertTrue(list(base.glob(".receipt.json.tmp.*")), "unlink was not held")

    def test_unlaunched_clean_home_failure_or_stall_is_in_both_reporters(self) -> None:
        for selector in (False, True):
            for held in (False, True):
                with self.subTest(selector=selector, held=held), tempfile.TemporaryDirectory(dir=self.tmpdir) as tmp:
                    base = Path(tmp)
                    marker, receipt = base / "cleanup-entered", base / "receipt.json"
                    driver = self._loop_driver(selector) + (
                        "import errno, os, threading\n"
                        "from pathlib import Path\n"
                        "original = he.shutil.rmtree\n"
                        "def remove(path, *args, **kwargs):\n"
                        "    if Path(path).name.startswith('headless_exec_home_'):\n"
                        f"        Path({str(marker)!r}).write_text(str(path))\n"
                        + ("        threading.Event().wait()\n" if held else "        raise OSError(errno.EIO, 'rmtree failed')\n")
                        + "    return original(path, *args, **kwargs)\n"
                        "he.shutil.rmtree = remove\n"
                        "he.main(hard_exit=True)\n"
                    )
                    proc = subprocess.run([
                        sys.executable, "-B", "-c", driver, "--wall-timeout", "0.55", "--env-mode", "clean",
                        "--forensics", "off", "--receipt", str(receipt), "--", "headless-test-no-such-executable",
                    ], capture_output=True, text=True, timeout=1.25, env={**os.environ, "TMPDIR": str(base)})
                    self.assertEqual(proc.returncode, 127, proc.stderr)
                    self.assertTrue(Path(marker.read_text()).is_dir(), "HOME removal fault not exercised")
                    expected = "cleanup_pending" if held else "owner_cleanup_needed"
                    self.assertIn(f"cleanup={expected}", proc.stderr)
                    self.assertIn("Executable not found", proc.stderr)
                    data = json.loads(receipt.read_text())
                    self.assertEqual((data["outcome"], data["exit_code"], data["pid"]), ("spawn_error", 127, None))
                    evidence = data["diagnostics"]["forensics"]
                    self.assertEqual((evidence["reason"], evidence["cleanup"]), ("workload_not_started", expected))

    def test_wall_clipped_cleanup_still_gets_priority_window(self) -> None:
        for selector in (False, True):
            for receipt in (False, True):
                with self.subTest(selector=selector, receipt=receipt), tempfile.TemporaryDirectory(dir=self.tmpdir) as tmp:
                    base = Path(tmp)
                    cmd = self._speculative_disposal_command(base, force_selector=selector, stall=True, receipt=receipt)
                    cmd[cmd.index("--wall-timeout") + 1] = "1.25"
                    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=2)
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertTrue((base / "unlink-entered").is_file())
                    self.assertIn("cleanup=cleanup_pending", proc.stderr)
                    self.assertNotIn("tree_path=", proc.stderr)
                    if receipt:
                        self.assertEqual(json.loads((base / "receipt.json").read_text())["exit_code"], 0)

    def test_invalid_receipt_directory_does_not_replace_child_exit(self) -> None:
        for selector in (False, True):
            for receipt in (".", "/"):
                for sink in ("open", "full"):
                    with self.subTest(selector=selector, receipt=receipt, sink=sink), contextlib.ExitStack() as stack:
                        proc = subprocess.run([
                            sys.executable, "-B", "-c", self._loop_driver(selector) + "he.main(hard_exit=True)",
                            "--receipt", receipt, "--forensics", "off", "--", "/bin/sh", "-c", "exit 23",
                        ], cwd=self.tmpdir, stdout=subprocess.PIPE, stderr=self._matrix_stderr(sink, stack),
                            text=True, timeout=1)
                        self.assertEqual(proc.returncode, 23, proc.stderr)
                        if sink == "open":
                            self.assertIn("receipt unavailable", proc.stderr)

    def test_stalled_lease_setup_is_pending_and_never_releases_the_workload_gate(self) -> None:
        for selector in (False, True):
            with self.subTest(selector=selector), tempfile.TemporaryDirectory(dir=self.tmpdir) as tmp:
                base = Path(tmp)
                marker, receipt, entered = base / "workload", base / "receipt.json", base / "fsync"
                driver = self._loop_driver(selector) + (
                    "import os, stat, threading\n"
                    "original = os.fsync\n"
                    "def hold(fd):\n"
                    "    if stat.S_ISDIR(os.fstat(fd).st_mode):\n"
                    f"        open({str(entered)!r}, 'w').close()\n"
                    "        threading.Event().wait()\n"
                    "    return original(fd)\n"
                    "os.fsync = hold\n"
                    "he.main(hard_exit=True)\n"
                )
                proc = subprocess.run([
                    sys.executable, "-B", "-c", driver, "--wall-timeout", "0.55", "--kill-grace", "0.05",
                    "--forensics", "off", "--lease-dir", str(base / "leases"), "--receipt", str(receipt),
                    "--", "/usr/bin/touch", str(marker),
                ], capture_output=True, text=True, timeout=1.5)
                self.assertEqual(proc.returncode, 125, proc.stderr)
                self.assertTrue(entered.is_file(), "lease publication barrier was not reached")
                self.assertFalse(marker.exists())
                self.assertIn("cleanup=cleanup_pending", proc.stderr)
                data = json.loads(receipt.read_text())
                self.assertIsNone(data["pid"])
                evidence = data["diagnostics"]["forensics"]
                self.assertEqual((evidence["reason"], evidence["cleanup"]), ("workload_not_started", "cleanup_pending"))
                lease, = (base / "leases").glob("*.lease.json")
                with lease.open() as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_released_gate_with_held_exec_confirmation_is_not_unlaunched(self) -> None:
        for selector in (False, True):
            with self.subTest(selector=selector), tempfile.TemporaryDirectory(dir=self.tmpdir) as tmp:
                base = Path(tmp)
                marker, receipt = base / "workload", base / "receipt.json"
                driver = self._loop_driver(selector) + (
                    "import time, os\n"
                    "from pathlib import Path\n"
                    "original = he._wait_launch_pipe\n"
                    "calls = 0\n"
                    "def delay(fd, signal_fd, deadline):\n"
                    "    global calls\n"
                    "    calls += 1\n"
                    "    if calls > 1: time.sleep(max(0, deadline-time.monotonic()))\n"
                    "    return original(fd, signal_fd, deadline)\n"
                    "he._wait_launch_pipe = delay\n"
                    "he.main(hard_exit=True)\n"
                )
                workload = (
                    "import os, pathlib, sys, time\n"
                    "pathlib.Path(sys.argv[1]).write_text(str(os.getpid()))\n"
                    "time.sleep(10)\n"
                )
                proc = subprocess.run([
                    sys.executable, "-B", "-c", driver, "--wall-timeout", "0.45", "--kill-grace", "0.05",
                    "--forensics", "off", "--lease-dir", str(base / "leases"), "--receipt", str(receipt),
                    "--", sys.executable, "-c", workload, str(marker),
                ], capture_output=True, text=True, timeout=1.5)
                self.assertEqual(proc.returncode, 125, proc.stderr)
                pid = int(marker.read_text())
                data = json.loads(receipt.read_text())
                self.assertEqual((data["pid"], data["pgid"]), (pid, pid))
                self.assertEqual(data["diagnostics"]["forensics"]["reason"], "exec_confirmation_unavailable")
                self.assertIn(f"pid={pid}", proc.stderr)
                self._assert_pid_dead(pid, "workload after unconfirmed exec")
                self.assertEqual(list((base / "leases").glob("*.lease.json")), [])

    def test_selector_wall_timeout_keeps_evidence_after_stderr_progress(self) -> None:
        pid_file, receipt = self.tmpdir / "pids.json", self.tmpdir / "receipt.json"
        code = atomic_pid_writer_snippet(
            pid_file, spawn_grandchild=True, sig_ign_grandchild=True,
            tail_action=(
                "while True:\n"
                "    print('tick', file=__import__('sys').stderr, flush=True)\n"
                "    time.sleep(0.05)\n"
            ),
        )
        driver = (
            f"import sys; sys.path.insert(0, {str(TOOL_DIR)!r}); import headless_exec as he\n"
            "if hasattr(he.select, 'KQ_FILTER_PROC'): del he.select.KQ_FILTER_PROC\n"
            "raise SystemExit(he.main())"
        )
        start = time.monotonic()
        proc = subprocess.run([
            sys.executable, "-c", driver, "--idle-timeout", "0.45", "--wall-timeout", "1.1", "--kill-grace", "0.15",
            "--receipt", str(receipt), "--", sys.executable, "-c", code,
        ], capture_output=True, text=True, timeout=4)
        elapsed = time.monotonic() - start
        pids = self._wait_pid_file(pid_file)
        self.assertEqual(proc.returncode, 125, proc.stderr)
        self.assertLess(elapsed, 3)
        self.assertIn("tick", proc.stderr)
        data = json.loads(receipt.read_text())
        evidence = data["diagnostics"]["forensics"]
        self.assertIn(evidence["status"], ("partial", "captured"), evidence)
        self.assertTrue(Path(evidence["tree_path"]).is_file())
        self.assertIn(f"tree_path={json.dumps(evidence['tree_path'])}", proc.stderr)
        self._assert_pid_dead(pids["grandchild_pid"], "TERM-ignoring grandchild")
        with self.assertRaises(ProcessLookupError):
            os.killpg(data["pgid"], 0)

    def test_receipt_io_failure_preserves_timeout_and_stderr_locator(self) -> None:
        receipt_directory = self.tmpdir / "unwritable-receipt.json"
        receipt_directory.mkdir()
        proc, _ = self._run_headless(
            ["--idle-timeout", "0.8", "--receipt", str(receipt_directory)],
            [sys.executable, "-c", "import time; time.sleep(60)"],
        )
        self.assertEqual(proc.returncode, 124, proc.stderr)
        self.assertIn("timeout receipt could not be written", proc.stderr)
        tree, = self.tmpdir.glob("headless-forensics-*/tree.json")
        self.assertIn(f"tree_path={json.dumps(str(tree.resolve()))}", proc.stderr)

    def test_wall_locator_survives_stderr_backpressure_then_reader_recovery(self) -> None:
        for want_receipt in (False, True):
            with self.subTest(receipt=want_receipt), tempfile.TemporaryDirectory(dir=self.tmpdir) as directory:
                base = Path(directory)
                receipt, terminated = base / "receipt.json", base / "term"
                code = (
                    "import os, signal, sys\n"
                    "def term(*_):\n"
                    "    open(sys.argv[1], 'w').close()\n"
                    "    sys.exit(0)\n"
                    "signal.signal(signal.SIGTERM, term)\n"
                    "while True: os.write(2, b'x' * 4096)\n"
                )
                args = ["--receipt", str(receipt)] if want_receipt else ["--forensic-dir", str(base)]
                start = time.monotonic()
                with subprocess.Popen([
                    sys.executable, str(HEADLESS_EXEC), "--idle-timeout", "2", "--wall-timeout", "0.8",
                    "--kill-grace", "0.15", *args, "--", sys.executable, "-c", code, str(terminated),
                ], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True) as proc:
                    while not terminated.exists() and time.monotonic() - start < 2:
                        time.sleep(0.002)
                    _, stderr = proc.communicate(timeout=2)
                self.assertTrue(terminated.exists(), "wrapper did not send TERM during stderr backpressure")
                self.assertLess(time.monotonic() - start, 3)
                self.assertEqual(proc.returncode, 125)
                trees = list(base.glob("headless-forensics-*/tree.json"))
                self.assertEqual(len(trees), 1, stderr[-2000:])
                tree = str(trees[0].resolve())
                self.assertIn(f"tree_path={json.dumps(tree)}", stderr)
                if want_receipt:
                    evidence = json.loads(receipt.read_text())["diagnostics"]["forensics"]
                    self.assertEqual(evidence["tree_path"], tree)

    def test_caller_sigkill_triggers_wrapper_pgid_cleanup(self) -> None:
        self.assertTrue(HEADLESS_EXEC.is_file(), f"Missing {HEADLESS_EXEC}")
        pid_file = self.tmpdir / "parent_kill_pids.json"
        receipt_file = self.tmpdir / "parent_kill_receipt.json"
        child_code = atomic_pid_writer_snippet(
            pid_file,
            spawn_grandchild=True,
            sig_ign_grandchild=True,
            tail_action="time.sleep(60)",
        )
        supervisor_code = (
            "import subprocess, sys\n"
            f"p = subprocess.Popen({[sys.executable, str(HEADLESS_EXEC), '--idle-timeout', '30', '--wall-timeout', '60', '--kill-grace', '0.2', '--receipt', str(receipt_file), '--', sys.executable, '-c', child_code]!r})\n"
            "p.wait()\n"
        )
        supervisor = subprocess.Popen([sys.executable, "-c", supervisor_code], start_new_session=True)
        self._register_cleanup_pids(supervisor.pid)

        pids = self._wait_pid_file(pid_file)
        os.kill(supervisor.pid, signal.SIGKILL)
        supervisor.wait(timeout=3.0)

        self._assert_pid_dead(pids["headless_pid"], "headless_exec")
        self._assert_pid_dead(pids["child_pid"], "child")
        self._assert_pid_dead(pids["grandchild_pid"], "grandchild")

        deadline = time.monotonic() + 2.0
        while not receipt_file.is_file() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(receipt_file.is_file(), "Receipt was not written on parent SIGKILL")
        receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
        self.assertEqual(receipt["outcome"], "parent_died")
        self.assertEqual(receipt["exit_code"], 129)

    def test_completed_child_drains_final_output_and_reaps_stray_pipe_holding_grandchild(self) -> None:
        pid_file = self.tmpdir / "stray_pids.json"
        child_code = atomic_pid_writer_snippet(
            pid_file,
            spawn_grandchild=True,
            sig_ign_grandchild=False,
            tail_action="print('FINAL_LINE_OK', flush=True)",
        )
        proc, elapsed = self._run_headless(
            ["--idle-timeout", "10", "--wall-timeout", "20", "--kill-grace", "0.2"],
            [sys.executable, "-c", child_code],
        )
        pids = self._wait_pid_file(pid_file)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertLess(elapsed, 2.5)
        self.assertIn("FINAL_LINE_OK", proc.stdout)
        self._assert_pid_dead(pids["grandchild_pid"], "stray pipe-holding grandchild")

    def test_env_modes_clean_allowlist_and_baseline_non_interactive(self) -> None:
        ambient_home = self.tmpdir / "ambient_home"
        ambient_home.mkdir()
        ambient = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(ambient_home),
            "AMBIENT_SECRET": "leak",
            "CUSTOM_SHIM_TUI": "auto",
            "PAGER": "less",
            "GIT_TERMINAL_PROMPT": "1",
            "TERM": "xterm-256color",
            "KEEP_VAR": "kept",
        }
        probe = "import json, os; print(json.dumps(dict(os.environ)))"

        clean_proc, _ = self._run_headless(
            ["--env-mode", "clean", "--allow-env", "KEEP_VAR"],
            [sys.executable, "-c", probe],
            env=ambient,
        )
        self.assertEqual(clean_proc.returncode, 0, clean_proc.stderr)
        clean_env = json.loads(clean_proc.stdout.strip())
        self.assertEqual(clean_env.get("KEEP_VAR"), "kept")
        self.assertNotIn("AMBIENT_SECRET", clean_env)
        self.assertNotIn("CUSTOM_SHIM_TUI", clean_env)
        self.assertEqual(clean_env.get("PATH"), "/usr/bin:/bin:/usr/sbin:/sbin")
        self.assertNotEqual(clean_env.get("HOME"), str(ambient_home))
        self.assertEqual(clean_env.get("ZDOTDIR"), clean_env.get("HOME"))
        self.assertEqual(clean_env.get("GIT_CONFIG_GLOBAL"), "/dev/null")
        self.assertEqual(clean_env.get("GIT_CONFIG_NOSYSTEM"), "1")
        self.assertEqual(clean_env.get("BASH_ENV"), "")
        self.assertEqual(clean_env.get("ENV"), "")
        for key, expected in {
            "CI": "1",
            "NONINTERACTIVE": "1",
            "TERM": "dumb",
            "GIT_TERMINAL_PROMPT": "0",
            "PAGER": "cat",
            "GIT_PAGER": "cat",
            "MANPAGER": "cat",
            "SSH_ASKPASS_REQUIRE": "never",
        }.items():
            self.assertEqual(clean_env.get(key), expected)

        base_proc, _ = self._run_headless(
            ["--env-mode", "baseline", "--set-env", "EXPLICIT_VAR=42"],
            [sys.executable, "-c", probe],
            env=ambient,
        )
        self.assertEqual(base_proc.returncode, 0, base_proc.stderr)
        base_env = json.loads(base_proc.stdout.strip())
        self.assertEqual(base_env.get("KEEP_VAR"), "kept")
        self.assertEqual(base_env.get("EXPLICIT_VAR"), "42")
        self.assertEqual(base_env.get("TERM"), "dumb")
        self.assertEqual(base_env.get("GIT_TERMINAL_PROMPT"), "0")
        self.assertEqual(base_env.get("PAGER"), "cat")
        self.assertEqual(base_env.get("CI"), "1")
        self.assertEqual(base_env.get("NONINTERACTIVE"), "1")

    def test_sigterm_wakes_immediately_and_reaps_pgid(self) -> None:
        self.assertTrue(HEADLESS_EXEC.is_file(), f"Missing {HEADLESS_EXEC}")
        pid_file = self.tmpdir / "sigterm_pids.json"
        receipt_file = self.tmpdir / "sigterm_receipt.json"
        child_code = atomic_pid_writer_snippet(
            pid_file,
            spawn_grandchild=True,
            sig_ign_grandchild=True,
            tail_action="time.sleep(60)",
        )
        with subprocess.Popen(
            [
                sys.executable,
                str(HEADLESS_EXEC),
                "--idle-timeout",
                "30",
                "--wall-timeout",
                "60",
                "--kill-grace",
                "0.2",
                "--receipt",
                str(receipt_file),
                "--",
                sys.executable,
                "-c",
                child_code,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        ) as proc:
            self._register_cleanup_pids(proc.pid)

            pids = self._wait_pid_file(pid_file)
            t0 = time.monotonic()
            proc.send_signal(signal.SIGTERM)
            proc.wait(timeout=3.0)
            elapsed = time.monotonic() - t0

        self.assertEqual(proc.returncode, 143)
        self.assertLess(elapsed, 2.0)
        self._assert_pid_dead(pids["child_pid"], "child")
        self._assert_pid_dead(pids["grandchild_pid"], "grandchild")
        receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
        self.assertEqual(receipt["outcome"], "signal_terminated")

    def _assert_paused_reader_unblocked(self, fd_num: int, dropped_key: str) -> None:
        receipt_file = self.tmpdir / f"paused_fd{fd_num}_receipt.json"
        writer_code = f"import os\nwhile True:\n    os.write({fd_num}, b'x' * 65536)\n"
        proc = subprocess.Popen(
            [
                sys.executable,
                str(HEADLESS_EXEC),
                "--idle-timeout",
                "0.2",
                "--wall-timeout",
                "0.4",
                "--kill-grace",
                "0.1",
                "--receipt",
                str(receipt_file),
                "--",
                sys.executable,
                "-c",
                writer_code,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self._register_cleanup_pids(proc.pid)
        try:
            try:
                rc = proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2.0)
                self.fail(f"Wrapper blocked past 1.5s while caller paused reading fd={fd_num}")

            self.assertEqual(rc, 125)
            self.assertTrue(receipt_file.is_file(), "Receipt was not written before caller resumed reading")
            receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
            self.assertEqual(receipt["outcome"], "wall_timeout")
            self.assertGreater(receipt["diagnostics"][dropped_key], 0, receipt)
        finally:
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()

    def test_paused_stdout_reader_does_not_block_wall_timeout_or_receipt(self) -> None:
        self._assert_paused_reader_unblocked(1, "stdout_dropped_bytes")

    def test_paused_stderr_reader_does_not_block_wall_timeout_or_receipt(self) -> None:
        self._assert_paused_reader_unblocked(2, "stderr_dropped_bytes")

    def test_clean_mode_blocks_caller_path_shim_and_allows_explicit_clean_path(self) -> None:
        shim_dir = self.tmpdir / "shim_bin"
        shim_dir.mkdir()
        shim = shim_dir / "qa-profile-probe"
        shim.write_text("#!/bin/sh\nprintf 'interactive PATH entry selected'\n", encoding="utf-8")
        shim.chmod(0o700)

        env_with_shim = dict(os.environ, PATH=f"{shim_dir}:{os.environ.get('PATH', '/usr/bin:/bin')}")
        blocked_proc, _ = self._run_headless(
            ["--env-mode", "clean"],
            ["qa-profile-probe"],
            env=env_with_shim,
        )
        self.assertEqual(blocked_proc.returncode, 127, blocked_proc.stdout + blocked_proc.stderr)
        self.assertNotIn("interactive PATH entry selected", blocked_proc.stdout)

        pinned_proc, _ = self._run_headless(
            ["--env-mode", "clean", "--clean-path", f"{shim_dir}:/usr/bin:/bin"],
            ["qa-profile-probe"],
            env=os.environ.copy(),
        )
        self.assertEqual(pinned_proc.returncode, 0, pinned_proc.stderr)
        self.assertEqual(pinned_proc.stdout, "interactive PATH entry selected")

    def test_clean_mode_isolates_home_and_zshenv_startup_files(self) -> None:
        zsh_path = Path("/bin/zsh")
        if not zsh_path.is_file():
            self.skipTest("/bin/zsh not installed")
        fake_home = self.tmpdir / "fake_home"
        fake_home.mkdir()
        (fake_home / ".zshenv").write_text("export QA_STARTUP_MARKER=interactive-profile\n", encoding="utf-8")
        (fake_home / ".gitconfig").write_text("[user]\n\tname = HostLeak\n", encoding="utf-8")

        env = dict(os.environ, HOME=str(fake_home), ZDOTDIR=str(fake_home))
        proc, _ = self._run_headless(
            ["--env-mode", "clean"],
            [str(zsh_path), "-c", 'print -r -- "${QA_STARTUP_MARKER:-no-profile}"'],
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "no-profile")

    def test_wrapper_sigkill_orphan_recovered_via_stale_lease_reap(self) -> None:
        lease_dir = self.tmpdir / "leases"
        victim_pids_file = self.tmpdir / "victim_pids.json"
        live_pids_file = self.tmpdir / "live_pids.json"

        victim_code = atomic_pid_writer_snippet(
            victim_pids_file,
            spawn_grandchild=True,
            sig_ign_grandchild=True,
            tail_action="time.sleep(60)",
        )
        live_code = atomic_pid_writer_snippet(
            live_pids_file,
            spawn_grandchild=False,
            sig_ign_grandchild=False,
            tail_action="time.sleep(60)",
        )

        victim_wrapper = subprocess.Popen(
            [
                sys.executable,
                str(HEADLESS_EXEC),
                "--lease-dir",
                str(lease_dir),
                "--idle-timeout",
                "30",
                "--wall-timeout",
                "60",
                "--kill-grace",
                "0.2",
                "--",
                sys.executable,
                "-c",
                victim_code,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._register_cleanup_pids(victim_wrapper.pid)
        self.addCleanup(lambda: victim_wrapper.poll() is None and (victim_wrapper.kill(), victim_wrapper.wait()))

        live_wrapper = subprocess.Popen(
            [
                sys.executable,
                str(HEADLESS_EXEC),
                "--lease-dir",
                str(lease_dir),
                "--idle-timeout",
                "30",
                "--wall-timeout",
                "60",
                "--kill-grace",
                "0.2",
                "--",
                sys.executable,
                "-c",
                live_code,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._register_cleanup_pids(live_wrapper.pid)
        self.addCleanup(lambda: live_wrapper.poll() is None and (live_wrapper.kill(), live_wrapper.wait()))

        victim_pids = self._wait_pid_file(victim_pids_file)
        live_pids = self._wait_pid_file(live_pids_file)

        # Wait causally until both flock-backed lease files contain their pgid records.
        lease_deadline = time.monotonic() + 3.0
        while time.monotonic() < lease_deadline:
            ready = 0
            if lease_dir.is_dir():
                for lf in lease_dir.glob("*.lease.json"):
                    try:
                        rec = json.loads(lf.read_text(encoding="utf-8"))
                        if rec.get("pgid") in (victim_pids["child_pid"], live_pids["child_pid"]):
                            ready += 1
                    except (OSError, json.JSONDecodeError):
                        pass
            if ready >= 2:
                break
            time.sleep(0.02)
        else:
            self.fail("Timed out waiting for active lease files to be populated")

        # Kill the wrapper itself (SIGKILL), NOT its caller.
        os.kill(victim_wrapper.pid, signal.SIGKILL)
        victim_wrapper.wait(timeout=3.0)

        reap_proc = subprocess.run(
            [
                sys.executable,
                str(HEADLESS_EXEC),
                "--reap-stale-leases",
                "--lease-dir",
                str(lease_dir),
                "--kill-grace",
                "0.2",
            ],
            capture_output=True,
            text=True,
            timeout=5.0,
        )
        self.assertEqual(reap_proc.returncode, 0, reap_proc.stderr)
        summary = json.loads(reap_proc.stdout)
        self.assertEqual(len(summary["reaped"]), 1, summary)
        self.assertEqual(len(summary["active"]), 1, summary)

        self._assert_pid_dead(victim_pids["child_pid"], "orphan child after wrapper SIGKILL")
        self._assert_pid_dead(victim_pids["grandchild_pid"], "orphan sigterm-ignoring grandchild after wrapper SIGKILL")

        # Live job must remain untouched while stale orphan was reaped.
        os.kill(live_pids["child_pid"], 0)
        live_wrapper.send_signal(signal.SIGTERM)
        live_wrapper.wait(timeout=3.0)
        self._assert_pid_dead(live_pids["child_pid"], "live control child after SIGTERM")

    def test_busy_newline_flood_cannot_bypass_wall_timeout(self) -> None:
        flood_receipt = self.tmpdir / "newline_flood_receipt.json"
        flood_code = "import os\nwhile True:\n    os.write(1, b'\\n' * 65536)\n"
        try:
            proc, elapsed = self._run_headless(
                ["--idle-timeout", "5", "--wall-timeout", "0.15", "--kill-grace", "0.1", "--receipt", str(flood_receipt)],
                [sys.executable, "-c", flood_code],
                timeout=2.5,
            )
        except subprocess.TimeoutExpired:
            self.fail("Busy newline flood hung past 2.5s instead of honoring 0.15s wall timeout")
        self.assertEqual(proc.returncode, 125, proc.stderr)
        self.assertLess(elapsed, 1.2)
        rec = json.loads(flood_receipt.read_text(encoding="utf-8"))
        self.assertEqual(rec["outcome"], "wall_timeout")

        burst_receipt = self.tmpdir / "newline_4mb_burst_receipt.json"
        burst_code = "import os; os.write(1, b'\\n' * (4 << 20))"
        burst_proc, burst_elapsed = self._run_headless(
            ["--idle-timeout", "5", "--wall-timeout", "0.15", "--kill-grace", "0", "--receipt", str(burst_receipt)],
            [sys.executable, "-c", burst_code],
            timeout=3.0,
        )
        burst_rec = json.loads(burst_receipt.read_text(encoding="utf-8"))
        if burst_proc.returncode == 0:
            self.assertLessEqual(burst_rec["elapsed_s"], 0.17, f"4 MiB burst returned 0 past wall limit: {burst_rec}")
            self.assertLess(burst_elapsed, 1.0)
        else:
            self.assertEqual(burst_proc.returncode, 125, burst_proc.stderr)
            self.assertEqual(burst_rec["outcome"], "wall_timeout")
            self.assertLess(burst_elapsed, 1.0)

    def test_reap_stale_leases_handles_large_70kb_lease_without_truncation(self) -> None:
        if str(TOOL_DIR) not in sys.path:
            sys.path.insert(0, str(TOOL_DIR))
        import headless_exec as he  # type: ignore[import-not-found]

        lease_dir = self.tmpdir / "large_lease_dir"
        lease_dir.mkdir()
        lease_path = lease_dir / "large.lease.json"
        lease_data = {
            "schema_version": 1,
            "boot_id": "boottime:test.1",
            "pgid": 8675309,
            "child_lstart_utc": "Wed Dec 9 21:00:00 2026",
            "command": ["echo", "x" * 72000],
        }
        lease_path.write_text(json.dumps(lease_data), encoding="utf-8")
        self.assertGreater(lease_path.stat().st_size, 70000)

        out_proc = subprocess.run(
            [sys.executable, "-c", (
                "import json, sys; sys.path.insert(0, %r); import headless_exec as he; "
                "from unittest import mock; "
                "mock.patch.object(he, 'capture_boot_id', return_value='boottime:test.1').start(); "
                "mock.patch.object(he, 'snapshot_ps_table', return_value=[(1, 1, 0, 'Wed Dec 9 00:00:00 2026')]).start(); "
                "sys.exit(he.main(['--reap-stale-leases', '--lease-dir', %r]))"
            ) % (str(TOOL_DIR), str(lease_dir))],
            capture_output=True,
            text=True,
        )
        self.assertEqual(out_proc.returncode, 0, out_proc.stdout + out_proc.stderr)
        summary = json.loads(out_proc.stdout)
        self.assertEqual(len(summary["reaped"]), 1, summary)
        self.assertFalse(summary["reaped"][0].get("corrupt_or_empty"), summary)
        self.assertEqual(summary.get("unresolved"), [], summary)
        self.assertFalse(lease_path.exists())

    def test_reap_stale_leases_retains_lease_and_exits_nonzero_when_ps_census_fails(self) -> None:
        lease_dir = self.tmpdir / "census_fail_dir"
        lease_dir.mkdir()
        lease_path = lease_dir / "census.lease.json"
        lease_path.write_text(
            json.dumps({"schema_version": 1, "boot_id": "boottime:test.1", "pgid": 8675309, "child_lstart_utc": "Wed Dec 9 21:00:00 2026"}),
            encoding="utf-8",
        )
        proc = subprocess.run(
            [sys.executable, "-c", (
                "import sys; sys.path.insert(0, %r); import headless_exec as he; from unittest import mock; "
                "mock.patch.object(he, 'capture_boot_id', return_value='boottime:test.1').start(); "
                "mock.patch.object(he, 'snapshot_ps_table', return_value=None).start(); "
                "mock.patch.object(he, 'killpg_with_grace', side_effect=AssertionError('must not signal')).start(); "
                "sys.exit(he.main(['--reap-stale-leases', '--lease-dir', %r]))"
            ) % (str(TOOL_DIR), str(lease_dir))],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertTrue(lease_path.exists(), "Lease must be retained when ps census fails")
        summary = json.loads(proc.stdout)
        self.assertEqual(len(summary["unresolved"]), 1, summary)

    def test_reap_stale_leases_retains_lease_without_verified_identity_and_never_signals(self) -> None:
        lease_dir = self.tmpdir / "missing_id_dir"
        lease_dir.mkdir()
        lease_path = lease_dir / "missing_id.lease.json"
        lease_path.write_text(
            json.dumps({"schema_version": 1, "boot_id": "boottime:test.1", "pgid": 8675309, "child_lstart_utc": None}),
            encoding="utf-8",
        )
        proc = subprocess.run(
            [sys.executable, "-c", (
                "import os, sys; sys.path.insert(0, %r); import headless_exec as he; from unittest import mock; "
                "mock.patch.object(he, 'capture_boot_id', return_value='boottime:test.1').start(); "
                "mock.patch.object(he, 'snapshot_ps_table', return_value=[(8675309, 8675309, os.getuid(), 'Wed Dec 9 21:00:00 2026')]).start(); "
                "mock.patch.object(he, 'killpg_with_grace', side_effect=AssertionError('must not signal without identity')).start(); "
                "sys.exit(he.main(['--reap-stale-leases', '--lease-dir', %r]))"
            ) % (str(TOOL_DIR), str(lease_dir))],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertTrue(lease_path.exists(), "Lease must be retained when child_lstart_utc identity is missing")
        summary = json.loads(proc.stdout)
        self.assertEqual(len(summary["unresolved"]), 1, summary)

    def test_reap_stale_leases_retains_lease_when_group_survives_kill(self) -> None:
        lease_dir = self.tmpdir / "surviving_group_dir"
        lease_dir.mkdir()
        lease_path = lease_dir / "survive.lease.json"
        lease_path.write_text(
            json.dumps({"schema_version": 1, "boot_id": "boottime:test.1", "pgid": 8675309, "child_lstart_utc": "Wed Dec 9 21:00:00 2026"}),
            encoding="utf-8",
        )
        proc = subprocess.run(
            [sys.executable, "-c", (
                "import os, sys; sys.path.insert(0, %r); import headless_exec as he; from unittest import mock; "
                "mock.patch.object(he, 'capture_boot_id', return_value='boottime:test.1').start(); "
                "mock.patch.object(he, 'snapshot_ps_table', return_value=[(8675309, 8675309, os.getuid(), 'Wed Dec 9 21:00:00 2026')]).start(); "
                "mock.patch.object(he, 'killpg_with_grace', return_value=None).start(); "
                "sys.exit(he.main(['--reap-stale-leases', '--lease-dir', %r]))"
            ) % (str(TOOL_DIR), str(lease_dir))],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertTrue(lease_path.exists(), "Lease must be retained when group survives kill")
        summary = json.loads(proc.stdout)
        self.assertEqual(len(summary["unresolved"]), 1, summary)

    def test_wrapper_sigkill_at_preexec_gate_prevents_workload_and_leaves_no_orphan_or_lease(self) -> None:
        lease_dir = self.tmpdir / "gate_leases"
        at_gate_marker = self.tmpdir / "at_gate.json"
        workload_marker = self.tmpdir / "workload_ran.txt"

        driver = (
            "import json, os, sys, time; sys.path.insert(0, %r); import headless_exec as he\n"
            "def gated_lstart(pid):\n"
            "    tmp = %r + '.tmp'\n"
            "    with open(tmp, 'w') as fh:\n"
            "        json.dump({'child_pid': pid}, fh)\n"
            "    os.replace(tmp, %r)\n"
            "    time.sleep(10)\n"
            "    return 'Wed Dec 9 21:00:00 2026'\n"
            "he.capture_pid_lstart = gated_lstart\n"
            "sys.exit(he.main(['--lease-dir', %r, '--idle-timeout', '30', '--wall-timeout', '60', '--', sys.executable, '-c', %r]))\n"
        ) % (
            str(TOOL_DIR),
            str(at_gate_marker),
            str(at_gate_marker),
            str(lease_dir),
            f"import pathlib, time; pathlib.Path({str(workload_marker)!r}).write_text('RAN'); time.sleep(60)",
        )
        wrapper = subprocess.Popen([sys.executable, "-c", driver], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._register_cleanup_pids(wrapper.pid)
        self.addCleanup(lambda: wrapper.poll() is None and (wrapper.kill(), wrapper.wait()))

        gate_data = self._wait_pid_file(at_gate_marker)
        os.kill(wrapper.pid, signal.SIGKILL)
        wrapper.wait(timeout=3.0)

        self._assert_pid_dead(gate_data["child_pid"], "gated pre-exec child")
        self.assertFalse(workload_marker.exists(), "Workload ran before durable lease publication")
        active_leases = list(lease_dir.glob("*.lease.json")) if lease_dir.is_dir() else []
        self.assertEqual(active_leases, [], f"Unexpected published lease files: {active_leases}")

    def test_reap_stale_leases_retains_leaderless_group_without_positive_proof(self) -> None:
        lease_dir = self.tmpdir / "leaderless_dir"
        lease_dir.mkdir()
        lease_path = lease_dir / "leaderless.lease.json"
        lease_path.write_text(
            json.dumps({
                "schema_version": 1,
                "boot_id": "boottime:test.1",
                "pgid": 20,
                "child_lstart_utc": "Mon Dec 7 08:00:00 2026",
            }),
            encoding="utf-8",
        )
        proc = subprocess.run(
            [sys.executable, "-c", (
                "import os, sys; sys.path.insert(0, %r); import headless_exec as he; from unittest import mock; "
                "mock.patch.object(he, 'capture_boot_id', return_value='boottime:test.1').start(); "
                "mock.patch.object(he, 'snapshot_ps_table', return_value=[(31, 20, os.getuid(), 'Wed Dec 9 18:00:00 2026')]).start(); "
                "mock.patch.object(he, 'killpg_with_grace', side_effect=AssertionError('must not signal leaderless unverified group')).start(); "
                "sys.exit(he.main(['--reap-stale-leases', '--lease-dir', %r]))"
            ) % (str(TOOL_DIR), str(lease_dir))],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertTrue(lease_path.exists(), "Leaderless group without positive proof must retain lease")
        summary = json.loads(proc.stdout)
        self.assertEqual(len(summary["unresolved"]), 1, summary)

    def test_tz_change_preserves_boot_bound_utc_identity_and_reaps_orphan(self) -> None:
        lease_dir = self.tmpdir / "tz_leases"
        pids_file = self.tmpdir / "tz_pids.json"
        victim_code = atomic_pid_writer_snippet(
            pids_file,
            spawn_grandchild=True,
            sig_ign_grandchild=True,
            tail_action="time.sleep(60)",
        )
        wrapper = subprocess.Popen(
            [
                sys.executable,
                str(HEADLESS_EXEC),
                "--lease-dir",
                str(lease_dir),
                "--idle-timeout",
                "30",
                "--wall-timeout",
                "60",
                "--kill-grace",
                "0.2",
                "--",
                sys.executable,
                "-c",
                victim_code,
            ],
            env=dict(os.environ, TZ="UTC"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._register_cleanup_pids(wrapper.pid)
        self.addCleanup(lambda: wrapper.poll() is None and (wrapper.kill(), wrapper.wait()))

        pids = self._wait_pid_file(pids_file)
        os.kill(wrapper.pid, signal.SIGKILL)
        wrapper.wait(timeout=3.0)

        reap_proc = subprocess.run(
            [
                sys.executable,
                str(HEADLESS_EXEC),
                "--reap-stale-leases",
                "--lease-dir",
                str(lease_dir),
                "--kill-grace",
                "0.2",
            ],
            env=dict(os.environ, TZ="America/New_York"),
            capture_output=True,
            text=True,
            timeout=5.0,
        )
        self.assertEqual(reap_proc.returncode, 0, reap_proc.stdout + reap_proc.stderr)
        summary = json.loads(reap_proc.stdout)
        self.assertEqual(len(summary["reaped"]), 1, summary)
        self.assertEqual(summary["skipped_recycled"], [], summary)
        self._assert_pid_dead(pids["child_pid"], "orphan child across TZ change")
        self._assert_pid_dead(pids["grandchild_pid"], "orphan grandchild across TZ change")

        # Also verify a lease from a prior boot_id is classified recycled and never signals current PIDs.
        prior_boot_lease = lease_dir / "prior_boot.lease.json"
        prior_boot_lease.write_text(
            json.dumps({
                "schema_version": 1,
                "boot_id": "boottime:1.0",
                "pgid": os.getpid(),
                "child_lstart_utc": "Mon Dec 7 00:00:00 2026",
            }),
            encoding="utf-8",
        )
        reap_boot = subprocess.run(
            [sys.executable, str(HEADLESS_EXEC), "--reap-stale-leases", "--lease-dir", str(lease_dir)],
            capture_output=True,
            text=True,
            timeout=5.0,
        )
        self.assertEqual(reap_boot.returncode, 0, reap_boot.stdout + reap_boot.stderr)
        boot_summary = json.loads(reap_boot.stdout)
        self.assertEqual(len(boot_summary["skipped_recycled"]), 1, boot_summary)
        self.assertFalse(prior_boot_lease.exists())

    def test_preexec_deadline_expiry_aborts_before_workload_starts(self) -> None:
        lease_dir = self.tmpdir / "deadline_gate_leases"
        marker = self.tmpdir / "deadline_marker.txt"
        driver = (
            "import json, sys, time; sys.path.insert(0, %r); import headless_exec as he\n"
            "orig = he.capture_pid_lstart\n"
            "def delayed(pid):\n"
            "    time.sleep(0.15)\n"
            "    return orig(pid)\n"
            "he.capture_pid_lstart = delayed\n"
            "res = he.run_headless(he.parse_args(['--lease-dir', %r, '--wall-timeout', '0.05', '--kill-grace', '0', '--', '/usr/bin/touch', %r]))\n"
            "print(json.dumps({'outcome': res.outcome, 'exit_code': res.exit_code}))\n"
        ) % (str(TOOL_DIR), str(lease_dir), str(marker))
        proc = subprocess.run([sys.executable, "-c", driver], capture_output=True, text=True, timeout=5.0)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        res = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(res["outcome"], "wall_timeout", res)
        self.assertEqual(res["exit_code"], 125, res)
        self.assertFalse(marker.exists(), "Workload started after pre-exec wall deadline elapsed")
        active_leases = list(lease_dir.glob("*.lease.json")) if lease_dir.is_dir() else []
        self.assertEqual(active_leases, [], active_leases)

    def test_directory_fsync_eio_fails_closed_without_publishing_or_starting_workload(self) -> None:
        lease_dir = self.tmpdir / "fsync_eio_leases"
        marker = self.tmpdir / "fsync_eio_marker.txt"
        driver = (
            "import errno, json, os, stat, sys; sys.path.insert(0, %r); import headless_exec as he\n"
            "orig_fsync = os.fsync\n"
            "def failing_dir_fsync(fd):\n"
            "    if stat.S_ISDIR(os.fstat(fd).st_mode):\n"
            "        raise OSError(errno.EIO, 'injected directory-sync failure')\n"
            "    return orig_fsync(fd)\n"
            "os.fsync = failing_dir_fsync\n"
            "res = he.run_headless(he.parse_args(['--lease-dir', %r, '--', '/usr/bin/touch', %r]))\n"
            "print(json.dumps({'outcome': res.outcome, 'exit_code': res.exit_code, 'error': res.error}))\n"
        ) % (str(TOOL_DIR), str(lease_dir), str(marker))
        proc = subprocess.run([sys.executable, "-c", driver], capture_output=True, text=True, timeout=5.0)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        res = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(res["outcome"], "spawn_error", res)
        self.assertEqual(res["exit_code"], 127, res)
        self.assertFalse(marker.exists(), "Workload executed despite directory fsync failure")
        active_leases = list(lease_dir.glob("*.lease.json")) if lease_dir.is_dir() else []
        self.assertEqual(active_leases, [], active_leases)

    def test_caller_inheritable_fd_is_closed_before_workload_exec(self) -> None:
        sent_r, sent_w = os.pipe()
        self.addCleanup(lambda: _safe_close(sent_r))
        self.addCleanup(lambda: _safe_close(sent_w))
        os.set_inheritable(sent_r, True)

        probe_code = (
            "import errno, json, os\n"
            "err = None\n"
            "try:\n"
            f"    os.fstat({sent_r})\n"
            "except OSError as exc:\n"
            "    err = exc.errno\n"
            "print(json.dumps({'fd_errno': err}))\n"
        )
        proc = subprocess.run(
            [sys.executable, str(HEADLESS_EXEC), "--", sys.executable, "-c", probe_code],
            pass_fds=(sent_r,),
            capture_output=True,
            text=True,
            timeout=5.0,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout.strip())
        self.assertEqual(data["fd_errno"], errno.EBADF, data)

    def test_macos_clock_step_preserves_boot_session_uuid_and_reaps_same_boot_orphan(self) -> None:
        if sys.platform != "darwin":
            self.skipTest("macOS kern.bootsessionuuid clock-step test")

        lease_dir = self.tmpdir / "clock_step_leases"
        pids_file = self.tmpdir / "clock_step_pids.json"
        victim_code = atomic_pid_writer_snippet(
            pids_file,
            spawn_grandchild=True,
            sig_ign_grandchild=True,
            tail_action="time.sleep(60)",
        )
        start_driver = (
            "import subprocess, sys; sys.path.insert(0, %r); import headless_exec as he\n"
            "orig_run = subprocess.run\n"
            "def wrapped_run(cmd, *args, **kwargs):\n"
            "    if isinstance(cmd, (list, tuple)) and 'kern.boottime' in cmd:\n"
            "        return subprocess.CompletedProcess(cmd, 0, stdout='{ sec = 1700000000, usec = 123456 }\\n', stderr='')\n"
            "    return orig_run(cmd, *args, **kwargs)\n"
            "he.subprocess.run = wrapped_run\n"
            "sys.exit(he.main(['--lease-dir', %r, '--idle-timeout', '30', '--wall-timeout', '60', '--kill-grace', '0.2', '--', sys.executable, '-c', %r]))\n"
        ) % (str(TOOL_DIR), str(lease_dir), victim_code)

        victim_wrapper = subprocess.Popen(
            [sys.executable, "-c", start_driver],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._register_cleanup_pids(victim_wrapper.pid)
        self.addCleanup(lambda: victim_wrapper.poll() is None and (victim_wrapper.kill(), victim_wrapper.wait()))

        pids = self._wait_pid_file(pids_file)
        self._register_cleanup_pids(pids["child_pid"], pids["grandchild_pid"])

        lease_files: list[Path] = []
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            lease_files = list(lease_dir.glob("*.lease.json")) if lease_dir.is_dir() else []
            if lease_files:
                break
            time.sleep(0.02)
        self.assertEqual(len(lease_files), 1, lease_files)
        lease_rec = json.loads(lease_files[0].read_text(encoding="utf-8"))
        self.assertTrue(
            str(lease_rec.get("boot_id", "")).startswith("darwin:"),
            f"Expected macOS boot_id prefixed with darwin:, got {lease_rec.get('boot_id')!r}",
        )

        os.kill(victim_wrapper.pid, signal.SIGKILL)
        victim_wrapper.wait(timeout=3.0)

        reap_driver = (
            "import subprocess, sys; sys.path.insert(0, %r); import headless_exec as he\n"
            "orig_run = subprocess.run\n"
            "def stepped_run(cmd, *args, **kwargs):\n"
            "    if isinstance(cmd, (list, tuple)) and 'kern.boottime' in cmd:\n"
            "        return subprocess.CompletedProcess(cmd, 0, stdout='{ sec = 1700003600, usec = 123456 }\\n', stderr='')\n"
            "    return orig_run(cmd, *args, **kwargs)\n"
            "he.subprocess.run = stepped_run\n"
            "sys.exit(he.main(['--reap-stale-leases', '--lease-dir', %r, '--kill-grace', '0.2']))\n"
        ) % (str(TOOL_DIR), str(lease_dir))

        reap_proc = subprocess.run(
            [sys.executable, "-c", reap_driver],
            capture_output=True,
            text=True,
            timeout=5.0,
        )
        self.assertEqual(reap_proc.returncode, 0, reap_proc.stdout + reap_proc.stderr)
        summary = json.loads(reap_proc.stdout)
        self.assertEqual(len(summary["reaped"]), 1, summary)
        self.assertTrue(summary["reaped"][0].get("reaped_live"), summary)
        self.assertEqual(summary["skipped_recycled"], [], summary)
        self.assertEqual(summary["unresolved"], [], summary)
        self.assertFalse(lease_files[0].exists())
        self._assert_pid_dead(pids["child_pid"], "same-boot orphan child after simulated clock step")
        self._assert_pid_dead(pids["grandchild_pid"], "same-boot orphan grandchild after simulated clock step")

        # Fail closed when kern.bootsessionuuid is unavailable (must NOT fall back to kern.boottime).
        fail_dir = self.tmpdir / "boot_uuid_fail_leases"
        fail_dir.mkdir()
        fail_lease = fail_dir / "pending.lease.json"
        fail_lease.write_text(
            json.dumps({
                "schema_version": 1,
                "boot_id": "darwin:00000000-0000-0000-0000-000000000001",
                "pgid": 8675309,
                "child_lstart_utc": "Wed Dec 9 21:00:00 2026",
            }),
            encoding="utf-8",
        )
        fail_driver = (
            "import json, pathlib, subprocess, sys; sys.path.insert(0, %r); import headless_exec as he\n"
            "orig_run = subprocess.run\n"
            "def no_uuid_run(cmd, *args, **kwargs):\n"
            "    if isinstance(cmd, (list, tuple)) and 'kern.bootsessionuuid' in cmd:\n"
            "        return subprocess.CompletedProcess(cmd, 1, stdout='', stderr='sysctl failed')\n"
            "    if isinstance(cmd, (list, tuple)) and 'kern.boottime' in cmd:\n"
            "        return subprocess.CompletedProcess(cmd, 0, stdout='{ sec = 1700003600, usec = 123456 }\\n', stderr='')\n"
            "    return orig_run(cmd, *args, **kwargs)\n"
            "he.subprocess.run = no_uuid_run\n"
            "boot_id = he.capture_boot_id()\n"
            "summary, rc = he.reap_stale_leases(pathlib.Path(%r), 0.1)\n"
            "print(json.dumps({'boot_id': boot_id, 'rc': rc, 'summary': summary}))\n"
        ) % (str(TOOL_DIR), str(fail_dir))
        fail_proc = subprocess.run([sys.executable, "-c", fail_driver], capture_output=True, text=True, timeout=5.0)
        self.assertEqual(fail_proc.returncode, 0, fail_proc.stderr)
        fail_res = json.loads(fail_proc.stdout.strip())
        self.assertIsNone(fail_res["boot_id"])
        self.assertEqual(fail_res["rc"], 1)
        self.assertTrue(fail_lease.exists())
        self.assertEqual(fail_res["summary"]["unresolved"][0]["reason"], "boot_id_unavailable")

    def test_fd_isolation_fallback_closes_sentinel_above_lowered_limit_or_fails_closed(self) -> None:
        if str(TOOL_DIR) not in sys.path:
            sys.path.insert(0, str(TOOL_DIR))
        import headless_exec as he  # type: ignore[import-not-found]

        # A: Live OS sentinel opened BEFORE lowering RLIMIT_NOFILE to (128, 128), with fd dirs unavailable.
        soft_limit, _ = resource.getrlimit(resource.RLIMIT_NOFILE)
        sentinels = [200] + ([70000] if soft_limit > 70000 else [])
        probe_code = (
            "import errno, json, os\n"
            f"sentinels = {sentinels!r}\n"
            "errnos = {}\n"
            "for fd in sentinels:\n"
            "    try:\n"
            "        os.fstat(fd)\n"
            "        errnos[str(fd)] = None\n"
            "    except OSError as exc:\n"
            "        errnos[str(fd)] = exc.errno\n"
            "print(json.dumps(errnos))\n"
        )
        lowered_driver = (
            "import json, os, resource, sys; sys.path.insert(0, %r); import headless_exec as he\n"
            "r, w = os.pipe()\n"
            "for fd in %r:\n"
            "    os.dup2(r, fd, inheritable=True)\n"
            "resource.setrlimit(resource.RLIMIT_NOFILE, (128, 128))\n"
            "orig_isdir = os.path.isdir\n"
            "os.path.isdir = lambda p: False if p in ('/dev/fd', '/proc/self/fd') else orig_isdir(p)\n"
            "res = he.run_headless(he.parse_args(['--', sys.executable, '-c', %r]))\n"
            "print(json.dumps({'outcome': res.outcome, 'exit_code': res.exit_code, 'error': res.error}))\n"
        ) % (str(TOOL_DIR), sentinels, probe_code)
        lowered_proc = subprocess.run([sys.executable, "-c", lowered_driver], capture_output=True, text=True, timeout=5.0)
        self.assertEqual(lowered_proc.returncode, 0, lowered_proc.stderr)
        out_lines = [ln for ln in lowered_proc.stdout.splitlines() if ln.strip()]
        probe_res = json.loads(out_lines[0])
        run_res = json.loads(out_lines[-1])
        self.assertEqual(run_res["outcome"], "completed", run_res)
        self.assertEqual(run_res["exit_code"], 0, run_res)
        for fd in sentinels:
            self.assertEqual(probe_res[str(fd)], errno.EBADF, f"Sentinel fd={fd} survived lowered RLIMIT_NOFILE: {probe_res}")

        # B: Kernel close_range close-to-end semantics (~0U) and ENOSYS fail-closed behavior.
        recorded_ranges: list[tuple[int, int, int]] = []

        class _FakeCloseRangeLibc:
            def close_range(self, first: int, last: int, flags: int) -> int:
                recorded_ranges.append((first, last, flags))
                return 0

        with (
            mock.patch.object(he.os.path, "isdir", return_value=False),
            mock.patch.object(he.sys, "platform", "linux"),
            mock.patch.object(he, "_get_libc", return_value=_FakeCloseRangeLibc()),
        ):
            he._close_extra_fds({4, 7, 11})
        self.assertEqual(
            recorded_ranges,
            [(3, 3, 0), (5, 6, 0), (8, 10, 0), (12, 0xFFFFFFFF, 0)],
        )

        class _FakeFailingLibc:
            def close_range(self, first: int, last: int, flags: int) -> int:
                return -1

        with (
            mock.patch.object(he.os.path, "isdir", return_value=False),
            mock.patch.object(he.sys, "platform", "linux"),
            mock.patch.object(he, "_get_libc", return_value=_FakeFailingLibc()),
        ):
            with self.assertRaises(OSError):
                he._close_extra_fds({4, 7, 11})

        # C: When enumeration & kernel close-to-end are unavailable under lowered (128, 131072), refuse launch before exec.
        lease_dir = self.tmpdir / "unverified_fd_leases"
        marker = self.tmpdir / "unverified_fd_marker.txt"
        fail_closed_driver = (
            "import json, os, resource, sys; sys.path.insert(0, %r); import headless_exec as he\n"
            "r, w = os.pipe()\n"
            "os.dup2(r, 200, inheritable=True)\n"
            "resource.setrlimit(resource.RLIMIT_NOFILE, (128, min(131072, resource.getrlimit(resource.RLIMIT_NOFILE)[1])))\n"
            "orig_isdir = os.path.isdir\n"
            "os.path.isdir = lambda p: False if p in ('/dev/fd', '/proc/self/fd') else orig_isdir(p)\n"
            "he._close_extra_fds_darwin_proc_pidinfo = lambda _keep: False\n"
            "he._close_extra_fds_kernel_range = lambda _keep: False\n"
            "res = he.run_headless(he.parse_args(['--lease-dir', %r, '--', '/usr/bin/touch', %r]))\n"
            "print(json.dumps({'outcome': res.outcome, 'exit_code': res.exit_code, 'error': res.error}))\n"
        ) % (str(TOOL_DIR), str(lease_dir), str(marker))
        fc_proc = subprocess.run([sys.executable, "-c", fail_closed_driver], capture_output=True, text=True, timeout=5.0)
        self.assertEqual(fc_proc.returncode, 0, fc_proc.stderr)
        fc_res = json.loads(fc_proc.stdout.strip().splitlines()[-1])
        self.assertEqual(fc_res["outcome"], "spawn_error", fc_res)
        self.assertEqual(fc_res["exit_code"], 127, fc_res)
        self.assertIn("FD isolation", fc_res.get("error") or "", fc_res)
        self.assertFalse(marker.exists(), "Workload ran when full FD coverage was unavailable")
        active_leases = list(lease_dir.glob("*.lease.json")) if lease_dir.is_dir() else []
        self.assertEqual(active_leases, [], active_leases)

    def test_linux_pdeathsig_disabled_when_lease_dir_configured(self) -> None:
        if str(TOOL_DIR) not in sys.path:
            sys.path.insert(0, str(TOOL_DIR))
        import headless_exec as he  # type: ignore[import-not-found]

        self.assertTrue(hasattr(he, "_should_install_linux_pdeathsig"))
        with mock.patch.object(he.sys, "platform", "linux"):
            self.assertFalse(he._should_install_linux_pdeathsig(True, Path("/tmp/leases")))
            self.assertTrue(he._should_install_linux_pdeathsig(True, None))
            self.assertFalse(he._should_install_linux_pdeathsig(False, None))
            self.assertFalse(he._should_install_linux_pdeathsig(False, Path("/tmp/leases")))

        lease_dir = self.tmpdir / "linux_sim_leases"
        m_lease = self.tmpdir / "pdeathsig_with_lease.txt"
        m_no_lease = self.tmpdir / "pdeathsig_no_lease.txt"
        m_no_watch = self.tmpdir / "pdeathsig_no_watch.txt"
        driver = (
            "import json, pathlib, sys; sys.path.insert(0, %r); import headless_exec as he\n"
            "from unittest.mock import patch\n"
            "should_install = he._should_install_linux_pdeathsig\n"
            "def simulate_linux_predicate(watch_parent, lease_dir):\n"
            "    with patch.object(he.sys, 'platform', 'linux'):\n"
            "        return should_install(watch_parent, lease_dir)\n"
            "he._should_install_linux_pdeathsig = simulate_linux_predicate\n"
            "he.capture_boot_id = lambda: 'linux:test-boot-uuid'\n"
            "results = []\n"
            "for args, mpath in [\n"
            "    (['--lease-dir', %r, '--', sys.executable, '-c', 'pass'], %r),\n"
            "    (['--', sys.executable, '-c', 'pass'], %r),\n"
            "    (['--no-parent-watch', '--', sys.executable, '-c', 'pass'], %r),\n"
            "]:\n"
            "    he._set_linux_pdeathsig = (lambda p: (lambda: pathlib.Path(p).write_text('CALLED')))(mpath)\n"
            "    res = he.run_headless(he.parse_args(args))\n"
            "    results.append({'outcome': res.outcome, 'exit_code': res.exit_code, 'called': pathlib.Path(mpath).exists()})\n"
            "print(json.dumps(results))\n"
        ) % (str(TOOL_DIR), str(lease_dir), str(m_lease), str(m_no_lease), str(m_no_watch))
        proc = subprocess.run([sys.executable, "-c", driver], capture_output=True, text=True, timeout=5.0)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        r_lease, r_no_lease, r_no_watch = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(r_lease, {"outcome": "completed", "exit_code": 0, "called": False})
        self.assertEqual(r_no_lease, {"outcome": "completed", "exit_code": 0, "called": True})
        self.assertEqual(r_no_watch, {"outcome": "completed", "exit_code": 0, "called": False})


class ForensicProbeTests(unittest.TestCase):
    PREPARE_TREE = (
        "out = os.open('tree.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd)\n"
        "os.write(out, b'{\"members\":[]}')\n"
        "st = os.fstat(out)\n"
        "os.close(out)\n"
        "print(json.dumps({'prepared':['tree.json',st.st_dev,st.st_ino,st.st_size]}), flush=True)\n"
    )

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="headless_probe_test_")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.pgid = 200
        self.leader = (self.pgid, os.geteuid(), 1)
        self.identities = {200: self.leader}

    def row(self, pid: int, ppid: int, cpu: float = 0, state: str = "S") -> dict:
        return {
            "pid": pid, "ppid": ppid, "pgid": self.pgid, "uid": self.leader[1],
            "start_utc": "2026-01-01T00:00:00+00:00", "state": state,
            "cpu_pct": cpu, "elapsed": "00:01", "basename": "test-child",
        }

    def collect(self, name: str = "run") -> dict:
        protocol = he._ProbeProtocol()
        path = self.base / name
        path.mkdir(mode=0o700)
        with he._directory_fd(path) as fd, mock.patch.object(he, "_members_before_census", return_value=self.identities):
            he._collect_forensics(
                self.pgid, self.leader, fd, 12,
                lambda **update: protocol.feed((json.dumps(update) + "\n").encode()),
            )
            files = he._reconcile_evidence(path, fd, protocol.prepared)
        return {**protocol.details, **files}

    def script_launcher(self, body: str, children: list, *, gate: bool = True):
        popen = subprocess.Popen

        def launch(argv, **kwargs):
            code = "import json, os, signal, subprocess, sys, time\nfd = int(sys.argv[1])\n"
            if gate:
                code += "if os.read(0, 1) != b'G': sys.exit(0)\n"
            proc = popen([sys.executable, "-I", "-c", code + body, argv[-2]], **kwargs)
            children.append(proc)
            return proc
        return launch

    def start_probe(self, name: str = "worker", budget: float = 1) -> he._ForensicProbe:
        now = time.monotonic()
        return he._ForensicProbe(self.pgid, self.leader, self.base / name, now, now + budget)

    def finish_probe(self, probe: he._ForensicProbe, keep: bool = True) -> dict:
        probe.stop(keep)
        probe.thread.join(timeout=1)
        self.assertFalse(probe.thread.is_alive())
        return probe.result()[0]

    def mark_receive_finished(self, stack: contextlib.ExitStack) -> threading.Event:
        finished = threading.Event()
        real = he._ForensicProbe._receive

        def received(probe, *args):
            try:
                return real(probe, *args)
            finally:
                finished.set()

        stack.enter_context(mock.patch.object(he._ForensicProbe, "_receive", received))
        return finished

    def test_normal_eof_reaps_without_signalling_zombie_and_retains_valid_tree(self) -> None:
        children: list = []
        launch = self.script_launcher(self.PREPARE_TREE + "print('{\"reason\":\"sample_unavailable\"}')\n", children)
        with contextlib.ExitStack() as stack:
            finished = self.mark_receive_finished(stack)
            stack.enter_context(mock.patch.object(he.subprocess, "Popen", side_effect=launch))
            kill = stack.enter_context(mock.patch.object(he.os, "killpg", side_effect=PermissionError(errno.EPERM, "zombie")))
            probe = self.start_probe()
            self.assertTrue(finished.wait(2))
            evidence = self.finish_probe(probe)
        kill.assert_not_called()
        proc, = children
        self.assertEqual(proc.returncode, 0)
        self.assertIsNone(proc.stdin)
        self.assertTrue(proc.stdout.closed)
        self.assertEqual(evidence["status"], "partial")
        self.assertEqual(evidence["reason"], "sample_unavailable")
        self.assertEqual(json.loads(Path(evidence["tree_path"]).read_text()), {"members": []})

    def test_worker_exit_and_invalid_tail_keep_only_acknowledged_evidence(self) -> None:
        cases = [
            ("nonzero", "sys.exit(2)", "probe_worker_exit:2", False),
            ("truncated", self.PREPARE_TREE + "os.write(1, b'{'); sys.exit(7)", "probe_protocol_truncated", True),
            ("invalid", self.PREPARE_TREE + "os.write(1, b'[]\\n')", "probe_protocol_error", True),
        ]
        for name, body, reason, tree in cases:
            with self.subTest(name=name), contextlib.ExitStack() as stack:
                finished = self.mark_receive_finished(stack)
                children: list = []
                stack.enter_context(mock.patch.object(he.subprocess, "Popen", side_effect=self.script_launcher(body, children)))
                probe = self.start_probe(name)
                self.assertTrue(finished.wait(2))
                evidence = self.finish_probe(probe)
                self.assertEqual(evidence["reason"], reason)
                self.assertEqual("tree_path" in evidence, tree)
                self.assertNotIn("stack_path", evidence)
                proc, = children
                self.assertIsNotNone(proc.returncode)
                self.assertIsNone(proc.stdin)
                self.assertTrue(proc.stdout.closed)

    def test_split_status_frame_is_not_accepted_until_complete(self) -> None:
        protocol = he._ProbeProtocol()
        protocol.feed(b'{"prepared":["tree.json",')
        self.assertEqual(protocol.prepared, {})
        protocol.feed(b'1,2,3]}\n')
        self.assertEqual(protocol.prepared, {"tree.json": (1, 2, 3)})
        self.assertEqual(protocol.pending, b"")

    def test_eof_from_live_helper_closes_lifeline_even_if_group_signal_fails(self) -> None:
        for failure in (PermissionError(errno.EPERM, "denied"), ProcessLookupError(errno.ESRCH, "gone")):
            with self.subTest(failure=failure), contextlib.ExitStack() as stack:
                finished = self.mark_receive_finished(stack)
                children: list = []
                body = "os.close(1)\nos.read(0, 1)\n"
                stack.enter_context(mock.patch.object(he.subprocess, "Popen", side_effect=self.script_launcher(body, children)))
                kill = stack.enter_context(mock.patch.object(he.os, "killpg", side_effect=failure))
                probe = self.start_probe(type(failure).__name__)
                self.assertTrue(finished.wait(2))
                evidence = self.finish_probe(probe)
                proc, = children
                kill.assert_called_once_with(proc.pid, signal.SIGKILL)
                self.assertEqual(proc.returncode, 0)
                self.assertIsNone(proc.stdin)
                self.assertTrue(proc.stdout.closed)
                self.assertEqual(evidence["reason"], "probe_protocol_incomplete")

    def test_helper_lifeline_cancels_blocked_sampler_and_descendant_on_live_denial(self) -> None:
        marker = self.base / "nested-pids.json"
        sampler = (
            "import json, os, subprocess, sys\n"
            "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            f"with open({str(marker)!r}, 'w') as f: json.dump([os.getpid(),p.pid],f)\n"
            "p.wait()\n"
        )
        body = (
            f"sys.path.insert(0,{str(TOOL_DIR)!r})\n"
            "import headless_exec as he\n"
            f"def stalled(*args): subprocess.run([sys.executable,'-c',{sampler!r}],check=True)\n"
            "he._collect_forensics = stalled\n"
            "sys.exit(he._forensic_worker_main(['200','200',str(os.geteuid()),'1',str(fd),str(time.monotonic()+5)]))\n"
        )
        children: list = []
        launch = self.script_launcher(body, children, gate=False)
        with mock.patch.object(he.subprocess, "Popen", side_effect=launch), \
                mock.patch.object(he.os, "killpg", side_effect=PermissionError(errno.EPERM, "live denial")) as kill:
            probe = self.start_probe(budget=3)
            try:
                deadline = time.monotonic() + 2
                while (not marker.exists() or not marker.stat().st_size) and time.monotonic() < deadline:
                    time.sleep(0.005)
                self.assertTrue(marker.exists(), "sampler never spawned a child")
                descendants = json.loads(marker.read_text())
                self.assertEqual(len(descendants), 2)
                for pid in descendants:
                    self.assertEqual(os.getpgid(pid), children[0].pid)
            finally:
                evidence = self.finish_probe(probe)
        proc, = children
        kill.assert_called_once_with(proc.pid, signal.SIGKILL)
        self.assertEqual(proc.returncode, -signal.SIGKILL)
        self.assertEqual(evidence["cleanup"], "probe_group_signal_denied")
        self.assertNotIn("tree_path", evidence)
        deadline = time.monotonic() + 1
        for pid in descendants:
            while he._process_identity(pid) is not None and time.monotonic() < deadline:
                if sys.platform.startswith("linux"):
                    stat_file = Path(f"/proc/{pid}/stat")
                    if not stat_file.exists() or stat_file.read_bytes().rsplit(b")", 1)[1].split()[0] == b"Z":
                        break  # the host init, not this wrapper, owns the orphan's final reap
                time.sleep(0.005)
            else:
                self.assertIsNone(he._process_identity(pid), f"sampler group member still live: {pid}")

    def test_helper_gets_only_its_own_directory_not_workload_or_lease_fds(self) -> None:
        fd = fcntl.fcntl(sys.stdout.fileno(), fcntl.F_DUPFD, 200)
        self.addCleanup(os.close, fd)
        os.set_inheritable(fd, True)
        body = (
            f"try: os.fstat({fd})\n"
            "except OSError: print('{\"reason\":\"fds_isolated\"}')\n"
            "else: sys.exit(90)\n"
        )
        children: list = []
        with contextlib.ExitStack() as stack:
            finished = self.mark_receive_finished(stack)
            stack.enter_context(mock.patch.object(he.subprocess, "Popen", side_effect=self.script_launcher(body, children)))
            probe = self.start_probe()
            self.assertTrue(finished.wait(2))
            evidence = self.finish_probe(probe)
        self.assertEqual(evidence["reason"], "fds_isolated")
        self.assertEqual(children[0].returncode, 0)
        self.assertIsNone(children[0].stdin)
        self.assertTrue(children[0].stdout.closed)

    def test_selector_setup_failure_reaps_ungated_helper_and_closes_fds(self) -> None:
        children: list = []
        launch = self.script_launcher("raise AssertionError('collection should not start')", children)
        with contextlib.ExitStack() as stack:
            finished = self.mark_receive_finished(stack)
            stack.enter_context(mock.patch.object(he.subprocess, "Popen", side_effect=launch))
            stack.enter_context(mock.patch.object(he.selectors, "DefaultSelector", side_effect=OSError(errno.EMFILE, "selector")))
            probe = self.start_probe()
            self.assertTrue(finished.wait(2))
            evidence = self.finish_probe(probe)
        proc, = children
        self.assertIn(proc.returncode, (0, -signal.SIGKILL))
        self.assertIsNone(proc.stdin)
        self.assertTrue(proc.stdout.closed)
        self.assertEqual(evidence["reason"], "probe_pipe_or_selector_failed")
        self.assertEqual(list(self.base.iterdir()), [])

    def test_launcher_failure_is_optional_on_the_watchdog(self) -> None:
        ns = he.parse_args(["--idle-timeout", "2", "--", "/bin/true"])
        monitor = he._Forensics(ns, mock.Mock(pid=self.pgid, identity=self.leader))
        with mock.patch.object(he, "_ForensicProbe", side_effect=RuntimeError("cannot create thread")):
            monitor.next_wake(1, 2, 8, ns)
        evidence, rows = monitor.result("idle_timeout")
        self.assertEqual(evidence["reason"], "probe_launcher_unavailable")
        self.assertEqual(rows, [])

    def test_completed_disposal_wait_is_clipped_to_remaining_wall_time(self) -> None:
        clock = he._TeardownClock("completed", True, 10.0, 10.01, 7)
        with mock.patch.object(he.time, "monotonic", side_effect=[10.0, 10.005, 10.01]), \
                mock.patch.object(he, "_signal_byte", return_value=None), \
                mock.patch.object(he.time, "sleep") as sleep:
            clock.wait(lambda: False, lambda: clock.stop)
        self.assertEqual(len(sleep.call_args_list), 2)
        self.assertAlmostEqual(sum(call.args[0] for call in sleep.call_args_list), 0.01)
        self.assertAlmostEqual(clock.deadline, 10.11)

    def test_popen_failure_discards_reserved_directory(self) -> None:
        with contextlib.ExitStack() as stack:
            finished = self.mark_receive_finished(stack)
            stack.enter_context(mock.patch.object(he.subprocess, "Popen", side_effect=OSError(errno.EAGAIN, "spawn")))
            probe = self.start_probe()
            self.assertTrue(finished.wait(2))
            evidence = self.finish_probe(probe)
        self.assertEqual(evidence["reason"], "probe_launch_or_io_failed")
        self.assertEqual(list(self.base.iterdir()), [])

    def test_ready_pipe_is_not_read_past_probe_deadline(self) -> None:
        proc = mock.Mock(pid=200)
        proc.stdout.fileno.return_value = 92
        fake_sel = mock.MagicMock()
        fake_sel.__enter__.return_value.select.return_value = True
        probe = he._ForensicProbe.__new__(he._ForensicProbe)
        probe.finished, probe._lock, probe.abandoned = threading.Event(), threading.Lock(), False
        probe.control_warning = None
        clock = iter([0, 0, 0, 0.2, 1.0])
        with mock.patch.object(he.time, "monotonic", side_effect=lambda: next(clock)), \
                mock.patch.object(he.subprocess, "Popen", return_value=proc), \
                mock.patch.object(he.selectors, "DefaultSelector", return_value=fake_sel), \
                mock.patch.object(he.os, "set_blocking"), mock.patch.object(he.os, "write"), \
                mock.patch.object(he.os, "read", side_effect=BlockingIOError()) as read, \
                mock.patch.object(he, "_reap_probe", return_value=(-signal.SIGKILL, None)) as reap:
            reason, _ = probe._receive(self.pgid, self.leader, 5, 1.0, he._ProbeProtocol())
        self.assertEqual(reason, "probe_budget_elapsed")
        reap.assert_called_once_with(proc, cancel=True, disconnect=probe._disconnect)
        read.assert_called_once_with(92, 65536)  # only bounded post-cancel recovery

    def test_linux_stack_reads_at_most_one_byte_past_limit_and_does_not_elevate(self) -> None:
        stack = mock.mock_open(read_data=b"x" * (256 * 1024 + 1))
        with mock.patch.object(he.sys, "platform", "linux"), mock.patch("builtins.open", stack), \
                mock.patch.object(he.subprocess, "Popen") as launch:
            data, truncated = he._sample_stack(200, time.monotonic() + 1)
        self.assertTrue(truncated)
        self.assertEqual(len(data), 256 * 1024)
        stack.assert_called_once_with("/proc/200/stack", "rb")
        stack.return_value.read.assert_called_once_with(256 * 1024 + 1)
        launch.assert_not_called()

    def test_late_spawn_after_result_cannot_open_collection_gate(self) -> None:
        children: list = []
        entered, release = threading.Event(), threading.Event()
        launch = self.script_launcher("sys.exit(91)\n", children)

        def delayed(argv, **kwargs):
            entered.set()
            release.wait(2)
            return launch(argv, **kwargs)

        with mock.patch.object(he.subprocess, "Popen", side_effect=delayed):
            probe = self.start_probe()
            self.assertTrue(entered.wait(2))
            probe.stop(False)
            try:
                result, _ = probe.result()
                self.assertEqual(result["reason"], "probe_settlement_pending")
                self.assertIn("elapsed_ms", result)
            finally:
                release.set()
            probe.thread.join(timeout=2)
        self.assertFalse(probe.thread.is_alive())
        proc, = children
        self.assertIn(proc.returncode, (0, -signal.SIGKILL))
        self.assertEqual(list(self.base.iterdir()), [])

    def test_cancel_during_gate_write_revokes_permission_to_collect(self) -> None:
        marker = self.base / "collection-started"
        children: list = []
        entered, release = threading.Event(), threading.Event()
        launch = self.script_launcher(f"open({str(marker)!r}, 'w').close()\n", children)
        original = os.write

        def paused_write(fd, data):
            if data != b"G":
                return original(fd, data)
            entered.set()
            if not release.wait(2):
                raise AssertionError("test did not release the gate")
            written = original(fd, data)
            # If the stale write succeeds, keep the supervisor paused so the
            # child can demonstrate entry before the supervisor can kill it.
            deadline = time.monotonic() + 0.5
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(0.002)
            return written

        with mock.patch.object(he.subprocess, "Popen", side_effect=launch), \
                mock.patch.object(he.os, "write", side_effect=paused_write):
            probe = self.start_probe(budget=3)
            try:
                self.assertTrue(entered.wait(1))
                probe.stop(False)
            finally:
                release.set()
            probe.thread.join(timeout=2)
        self.assertFalse(probe.thread.is_alive())
        self.assertFalse(marker.exists(), "worker entered collection after cancellation")
        self.assertEqual(list(self.base.iterdir()), [])

    @unittest.skipUnless(sys.platform == "darwin", "Darwin sample backend")
    def test_truncated_sample_cleans_its_child_before_probe_settlement(self) -> None:
        marker = self.base / "child-pid"
        sampler = (
            "import os, subprocess, sys, time\n"
            "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], "
            "stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
            f"with open({str(marker)!r}, 'w') as f: f.write(str(p.pid))\n"
            "os.write(1, b'Call graph:\\n' + b'    frame\\n' * 28000)\n"
            "time.sleep(60)\n"
        )
        body = (
            f"sys.path.insert(0, {str(TOOL_DIR)!r})\n"
            "import headless_exec as he\n"
            "original = subprocess.Popen\n"
            "def start_sample(argv, **kwargs):\n"
            f"    return original([sys.executable,'-c',{sampler!r}], **kwargs)\n"
            "he.subprocess.Popen = start_sample\n"
            "identity = (200, os.geteuid(), 1)\n"
            "he._process_identity = lambda pid: identity\n"
            "he._members_before_census = lambda *args: {200: identity}\n"
            f"he._forensic_census = lambda *args: [{self.row(200, 1)!r}]\n"
            "sys.exit(he._forensic_worker_main(['200','200',str(os.geteuid()),'1',str(fd),str(time.monotonic()+3)]))\n"
        )
        children: list = []
        with contextlib.ExitStack() as stack:
            finished = self.mark_receive_finished(stack)
            launch = self.script_launcher(body, children, gate=False)
            stack.enter_context(mock.patch.object(he.subprocess, "Popen", side_effect=launch))
            probe = self.start_probe(budget=2)
            self.assertTrue(finished.wait(3))
            evidence = self.finish_probe(probe)
        proc, = children
        pid = int(marker.read_text())
        try:
            self.assertEqual(evidence["reason"], "stack_truncated")
            self.assertEqual(evidence["status"], "partial")
            self.assertLessEqual(Path(evidence["stack_path"]).stat().st_size, 256 * 1024)
            deadline = time.monotonic() + 0.25
            while he.pgid_alive(proc.pid) and time.monotonic() < deadline:
                time.sleep(0.002)
            self.assertFalse(he.pgid_alive(proc.pid), f"sampler child {pid} still in helper group")
        finally:
            try:
                if os.getpgid(pid) == proc.pid:
                    os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def test_cancel_between_mkdir_and_open_removes_owned_run_directory(self) -> None:
        original = he.os.mkdir
        entered, release = threading.Event(), threading.Event()

        def pause(path, *args, **kwargs):
            original(path, *args, **kwargs)
            if path == "worker":
                entered.set()
                release.wait(2)

        with mock.patch.object(he.os, "mkdir", side_effect=pause), \
                mock.patch.object(he.subprocess, "Popen") as launch:
            probe = self.start_probe()
            try:
                self.assertTrue(entered.wait(2))
                probe.stop(False)
                evidence, _ = probe.result()
                self.assertNotIn("tree_path", evidence)
            finally:
                release.set()
            probe.thread.join(timeout=2)
        launch.assert_not_called()
        self.assertFalse(probe.thread.is_alive())
        self.assertEqual(list(self.base.iterdir()), [])

    def test_stalled_disposal_cannot_offer_or_keep_late_evidence(self) -> None:
        original = he._dispose_forensic_files
        cleanup_started, release = threading.Event(), threading.Event()

        def dispose(base, path, fd, retained):
            if retained:
                cleanup_started.set()
                release.wait(2)
            return original(base, path, fd, retained)

        children: list = []
        script = self.PREPARE_TREE + "print('{\"reason\":\"sample_unavailable\"}')\n"
        with contextlib.ExitStack() as stack:
            finished = self.mark_receive_finished(stack)
            stack.enter_context(mock.patch.object(he.subprocess, "Popen", side_effect=self.script_launcher(script, children)))
            stack.enter_context(mock.patch.object(he, "_dispose_forensic_files", side_effect=dispose))
            probe = self.start_probe()
            self.assertTrue(finished.wait(2))
            probe.stop(True)
            try:
                self.assertTrue(cleanup_started.wait(2))
                probe.thread.join(timeout=0.05)
                evidence, _ = probe.result()
                self.assertEqual(evidence["reason"], "probe_settlement_pending")
                self.assertNotIn("tree_path", evidence)
            finally:
                release.set()
            probe.thread.join(timeout=2)
        self.assertFalse(probe.thread.is_alive())
        self.assertEqual(list(self.base.iterdir()), [])

    def test_link_recovery_checks_identity_size_and_directory_at_advertisement(self) -> None:
        path = self.base / "run"
        path.mkdir(mode=0o700)
        protocol = he._ProbeProtocol()
        original = os.unlink

        def fail_unlink(name, **kwargs):
            if name == ".tree.json":
                raise OSError(errno.ENOSPC, "after link")
            original(name, **kwargs)

        with he._directory_fd(path) as fd:
            with mock.patch.object(he.os, "unlink", side_effect=fail_unlink), self.assertRaises(OSError):
                he._publish_evidence(fd, "tree.json", b"{}", time.monotonic() + 1,
                                     lambda **frame: protocol.feed((json.dumps(frame) + "\n").encode()))
            self.assertEqual(he._reconcile_evidence(path, fd, protocol.prepared), {"tree_path": str(path / "tree.json")})
            (path / "tree.json").unlink()
            self.assertEqual(he._reconcile_evidence(path, fd, protocol.prepared), {})
            (path / "tree.json").symlink_to(path / ".tree.json")
            self.assertEqual(he._reconcile_evidence(path, fd, protocol.prepared), {})
            path.rename(self.base / "old")
            path.mkdir(mode=0o700)
            with self.assertRaises(OSError):
                he._reconcile_evidence(path, fd, protocol.prepared)

    def test_idle_probe_invalidates_on_activity_and_respects_one_launch_per_budget(self) -> None:
        ns = he.parse_args(["--idle-timeout", "2", "--wall-timeout", "8", "--forensic-budget", "2", "--", "/bin/true"])
        monitor = he._Forensics(ns, mock.Mock(pid=self.pgid, identity=self.leader))
        with mock.patch.object(he, "_ForensicProbe") as launch:
            launch.return_value.thread.is_alive.return_value = False
            launch.return_value.result.return_value = ({}, [])
            self.assertEqual(monitor.next_wake(0, 2, 8, ns), 1)
            monitor.next_wake(1, 2, 8, ns)
            self.assertEqual(launch.call_args.args[-2:], (1, 2))
            monitor.activity()
            launch.return_value.stop.assert_called_once_with(False)
            self.assertEqual(monitor.next_wake(1.5, 3.5, 8, ns), 1.5)
            self.assertEqual(launch.call_count, 1)
            monitor.next_wake(3, 3.5, 8, ns)
            self.assertEqual(launch.call_args.args[-2:], (3, 3.5))
            self.assertEqual(launch.call_count, 2)

    def test_output_does_not_invalidate_a_wall_probe(self) -> None:
        ns = he.parse_args(["--idle-timeout", "4", "--wall-timeout", "2", "--forensic-budget", "2", "--", "/bin/true"])
        monitor = he._Forensics(ns, mock.Mock(pid=self.pgid, identity=self.leader))
        with mock.patch.object(he, "_ForensicProbe") as launch:
            self.assertEqual(monitor.next_wake(0, 4, 2, ns), 1)
            monitor.next_wake(1, 4, 2, ns)
            monitor.activity()
            launch.return_value.stop.assert_not_called()
            monitor.stop("wall_timeout")
        launch.return_value.stop.assert_called_once_with(True)

    def test_workload_term_precedes_probe_cancel_and_kill_is_after_grace(self) -> None:
        clock = [0.0]
        events = []
        child = mock.Mock()
        child.poll.return_value = 0
        monitor = mock.Mock()
        monitor.stop.side_effect = lambda outcome: events.append((outcome, clock[0]))

        def killpg(pgid, sig):
            self.assertEqual(pgid, self.pgid)
            if sig != 0:
                events.append((sig, clock[0]))
            elif events[-1][0] == signal.SIGKILL:
                raise ProcessLookupError()

        def sleep(seconds):
            clock[0] += seconds

        with mock.patch.object(he.time, "monotonic", side_effect=lambda: clock[0]), \
                mock.patch.object(he.time, "sleep", side_effect=sleep), \
                mock.patch.object(he.os, "killpg", side_effect=killpg):
            outcome = he._abort_pgid(child, self.pgid, 0.125, "idle_timeout", 124, 3, monitor)
        self.assertEqual(outcome, ("idle_timeout", 124, 3))
        self.assertEqual([event for event, _ in events], [signal.SIGTERM, "idle_timeout", signal.SIGKILL])
        self.assertGreaterEqual(events[2][1], 0.125)
        self.assertLess(events[2][1], 0.145)

    def test_recycled_leader_is_rejected_before_census(self) -> None:
        with mock.patch.object(he, "_process_identity", return_value=(*self.leader[:2], 2)), \
                mock.patch.object(he, "_forensic_census") as census:
            result = self.collect()
        census.assert_not_called()
        self.assertEqual(result, {"reason": "leader_identity_unverified"})
        self.assertEqual(list((self.base / "run").iterdir()), [])

    def test_recycled_target_is_rejected_before_sampling(self) -> None:
        members = [self.row(200, 100), self.row(201, 200, 10)]
        self.identities[201] = (*self.leader[:2], 2)
        with mock.patch.object(he.time, "monotonic", return_value=10), \
                mock.patch.object(he, "_forensic_census", return_value=members), \
                mock.patch.object(he, "_process_identity", side_effect=[
                    self.leader, self.leader, self.leader, (*self.leader[:2], 3),
                ]), mock.patch.object(he, "_sample_stack") as sample:
            result = self.collect()
        sample.assert_not_called()
        self.assertEqual(result["reason"], "sample_target_unavailable")
        self.assertNotIn("stack_path", result)
        self.assertEqual({p.name for p in (self.base / "run").iterdir()}, {"tree.json"})

    def test_census_cannot_introduce_a_target_without_a_preexisting_birth_token(self) -> None:
        members = [self.row(200, 100), self.row(201, 200, 99)]
        with mock.patch.object(he.time, "monotonic", return_value=10), \
                mock.patch.object(he, "_forensic_census", return_value=members), \
                mock.patch.object(he, "_process_identity", return_value=self.leader), \
                mock.patch.object(he, "_sample_stack") as sample:
            result = self.collect()
        sample.assert_not_called()
        self.assertEqual(result["reason"], "sample_target_unavailable")
        self.assertIn("tree_path", result)
        self.assertNotIn("stack_path", result)

    def test_recycled_target_during_sample_discards_stack_without_erasing_the_tree(self) -> None:
        members = [self.row(200, 100), self.row(201, 200, 99)]
        self.identities[201] = (*self.leader[:2], 2)
        with mock.patch.object(he.time, "monotonic", return_value=10), \
                mock.patch.object(he, "_forensic_census", return_value=members), \
                mock.patch.object(he, "_process_identity", side_effect=[
                    self.leader, self.leader, self.leader, self.identities[201], (*self.leader[:2], 3),
                ]), mock.patch.object(he, "_sample_stack", return_value=(b"frame", False)) as sample:
            result = self.collect()
        sample.assert_called_once_with(201, 12)
        self.assertEqual(result["reason"], "sample_empty_or_target_changed")
        self.assertIn("tree_path", result)
        self.assertNotIn("stack_path", result)

    def test_recovered_stderr_gets_locator_before_workload_backlog_even_after_drops(self) -> None:
        started, recover = threading.Event(), threading.Event()
        delivered = []

        def write(fd, buffer):
            data = bytes(buffer)
            if data == b"busy":
                started.set()
                recover.wait(1)
            delivered.append(data)
            return len(buffer)

        with mock.patch.object(he.os, "write", side_effect=write):
            forwarder = he.AsyncForwarder(2, max_bytes=10)
            forwarder.enqueue(b"busy")
            self.assertTrue(started.wait(1))
            forwarder.enqueue(b"backlog")
            forwarder.enqueue(b"too much log")

            forwarder.priority(b"tree_path=/private/run/tree.json\n")
            recover.set()
            dropped, blocked = forwarder.close(0.05)
        self.assertFalse(blocked)
        self.assertEqual(dropped, len(b"backlogtoo much log"))
        self.assertEqual(delivered, [b"busy", b"tree_path=/private/run/tree.json\n"])

    def test_priority_preempts_partial_eagain_and_accounts_for_epipe(self) -> None:
        saw_retry = threading.Event()
        seen = []

        def write(_, data):
            if data == b"ordinary":
                seen.append(data[:2])
                return 2
            if data == b"dinary":
                saw_retry.set()
                raise BlockingIOError(errno.EAGAIN, "retry")
            if data == b"priority":
                seen.append(data[:3])
                return 3
            self.assertEqual(data, b"ority")
            raise BrokenPipeError(errno.EPIPE, "sink gone")

        with mock.patch.object(he.os, "write", side_effect=write):
            writer = he.AsyncForwarder(2)
            writer.enqueue(b"ordinary")
            self.assertTrue(saw_retry.wait(1))
            writer.priority(b"priority")
            dropped, blocked = writer.close(0.2)
        self.assertFalse(blocked)
        self.assertEqual(seen, [b"or", b"pri"])
        self.assertEqual(dropped, len(b"dinaryority"))

    def test_failed_initial_fstat_removes_only_the_reserved_empty_directory(self) -> None:
        original = os.fstat
        entered = threading.Event()

        def fail(fd):
            info = original(fd)
            if (info.st_mode & 0o170000) == 0o040000 and not entered.is_set():
                entered.set()
                raise OSError(errno.EIO, "initial directory fstat")
            return info

        with mock.patch.object(he.os, "fstat", side_effect=fail):
            probe = self.start_probe()
            self.assertTrue(entered.wait(1))
            evidence = self.finish_probe(probe)
        self.assertEqual(evidence["reason"], "evidence_directory_unavailable")
        self.assertEqual(list(self.base.iterdir()), [])

    def test_denied_group_verification_releases_flock_but_retains_lease(self) -> None:
        ns = he.parse_args(["--forensics", "off", "--", "/bin/true"])
        path = self.base / "retained.lease.json"
        path.write_text('{"identity":"owned but unresolved"}')
        lease_fd = os.open(path, os.O_RDONLY)
        fcntl.flock(lease_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        sig_r, sig_w = os.pipe()
        os.set_blocking(sig_r, False)
        self.addCleanup(os.close, sig_r)
        self.addCleanup(os.close, sig_w)
        result = he.RunResult("wall_timeout", 125, self.pgid, self.pgid, 0.5, 0.1, [], [],
                              forensics={"status": "disabled", "reason": "forensics_off_or_zero_budget"})
        t = time.monotonic()
        with mock.patch.object(he.os, "killpg", side_effect=PermissionError(errno.EPERM, "unverified live group")) as verify:
            out, err = he.AsyncForwarder(1), he.AsyncForwarder(2)
            he._finalize(ns, result, he._TeardownClock(result.outcome, True, t, t, sig_r),
                         out, err, None, None, path, lease_fd, self.pgid)
        verify.assert_called_once_with(self.pgid, 0)
        self.assertEqual(result.exit_code, 125)
        self.assertEqual(result.forensics["cleanup"], "owner_cleanup_needed")
        self.assertEqual(json.loads(path.read_text()), {"identity": "owned but unresolved"})
        with self.assertRaises(OSError):
            os.fstat(lease_fd)
        with path.open() as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_receipt_and_retired_epipe_suffix_share_one_ledger_without_changing_caller_flags(self) -> None:
        read, write = os.pipe()
        os.close(read)
        retained = os.dup(write)
        self.addCleanup(os.close, write)
        self.addCleanup(os.close, retained)
        sig_r, sig_w = os.pipe()
        os.set_blocking(sig_r, False)
        self.addCleanup(os.close, sig_r)
        self.addCleanup(os.close, sig_w)
        receipt = self.base / "receipt.json"
        ns = he.parse_args(["--receipt", str(receipt), "--", "/bin/true"])
        result = he.RunResult("wall_timeout", 125, 200, 200, 1, 1, [], [],
                              forensics={"status": "unavailable", "reason": "test_epipe"})
        attempted, release = threading.Event(), threading.Event()
        writer = he.AsyncForwarder(write)
        original = writer._complete_write

        def park(ticket):
            if ticket.ack == (0, True):
                attempted.set()
                release.wait(2)
            original(ticket)

        out = he.AsyncForwarder(1)
        self.assertTrue(os.get_blocking(retained), "writer changed the caller's shared descriptor")
        t = time.monotonic()
        with mock.patch.object(writer, "_complete_write", side_effect=park):
            try:
                he._finalize(ns, result, he._TeardownClock(result.outcome, True, t, t, sig_r),
                             out, writer, None, None, None, None, None)
                self.assertTrue(attempted.is_set(), "real EPIPE boundary not reached")
                dropped = json.loads(receipt.read_text())["diagnostics"]["stderr_dropped_bytes"]
                self.assertEqual(dropped, len(he._priority_note(result)))
                self.assertEqual(result.stderr_dropped_bytes, dropped)
                self.assertTrue(os.get_blocking(retained))
            finally:
                release.set()
                writer._thread.join(timeout=1)
        self.assertEqual(writer.seal()[0], dropped, "late EPIPE changed a sealed ledger")

    def test_cancel_before_receipt_admission_never_invokes_replace(self) -> None:
        path = self.base / "receipt.json"
        path.write_text('{"old":true}')
        entered, release, janitor_release = threading.Event(), threading.Event(), threading.Event()
        original_commit, original_unlink = he._ReceiptOwner._commit, os.unlink

        def before_admission(owner, job):
            entered.set()
            release.wait(2)
            return original_commit(owner, job)

        def hold_janitor(*args, **kwargs):
            janitor_release.wait(2)
            return original_unlink(*args, **kwargs)

        with mock.patch.object(he._ReceiptOwner, "_commit", before_admission), \
                mock.patch.object(he.os, "unlink", side_effect=hold_janitor), \
                mock.patch.object(he.os, "replace", wraps=os.replace) as replace:
            owner = he._ReceiptOwner(path, {"new": True})
            self.assertTrue(entered.wait(1))
            cleanup = owner.cancel()
            try:
                release.set()
                self.assertEqual(json.loads(path.read_text()), {"old": True})
                replace.assert_not_called()
            finally:
                janitor_release.set()
            self.assertTrue(owner.job.done.wait(1))
            self.assertTrue(cleanup.done.wait(1))
        self.assertEqual(json.loads(path.read_text()), {"old": True})
        replace.assert_not_called()
        self.assertFalse(owner.temp.exists())

    def test_cancel_during_admitted_receipt_replace_is_bounded_and_atomic(self) -> None:
        path = self.base / "receipt.json"
        path.write_text('{"old":true}')
        path.chmod(0o400)
        entered, release = threading.Event(), threading.Event()
        original = os.replace

        def during(src, dst, **kwargs):
            entered.set()
            release.wait(2)
            return original(src, dst, **kwargs)

        with mock.patch.object(he.os, "replace", side_effect=during):
            owner = he._ReceiptOwner(path, {"new": True})
            self.assertTrue(entered.wait(1))
            start = time.monotonic()
            try:
                cleanup = owner.cancel()
                self.assertLess(time.monotonic() - start, 0.1)
                self.assertEqual(json.loads(path.read_text()), {"old": True})
            finally:
                release.set()
            self.assertTrue(owner.job.done.wait(1))
            self.assertTrue(cleanup.done.wait(1))
        self.assertIn(json.loads(path.read_text()), ({"old": True}, {"new": True}))
        self.assertEqual(path.stat().st_mode & 0o777, 0o400)
        self.assertFalse(owner.temp.exists())

    def test_linux_member_turnover_keeps_group_pinned_through_kill(self) -> None:
        child = he._ForkedChild(self.pgid, None, None)
        now = [0.0]
        events = []
        successor_alive = True

        def signal_group(pgid, sig):
            nonlocal successor_alive
            self.assertEqual(pgid, self.pgid)
            if not sig:
                if not successor_alive:
                    raise ProcessLookupError()
                return
            events.append((sig, now[0], child.returncode))
            if sig == signal.SIGKILL:
                successor_alive = False

        def reap():
            child.returncode = 0
            events.append(("reap", now[0], 0))
            return 0

        def census_now(work):
            task = mock.Mock(value=work(None))
            task.done.is_set.return_value = True
            return task

        with mock.patch.object(he.sys, "platform", "linux"), \
                mock.patch.object(he.os, "listdir", return_value=[str(self.pgid), "201"]), \
                mock.patch("builtins.open", side_effect=FileNotFoundError(errno.ENOENT, "member vanished")) as stat_open, \
                mock.patch.object(he, "_BackgroundCall", side_effect=census_now), \
                mock.patch.object(he.time, "monotonic", side_effect=lambda: now[0]), \
                mock.patch.object(he.time, "sleep", side_effect=lambda delay: now.__setitem__(0, now[0] + delay)), \
                mock.patch.object(child, "exited", return_value=True), \
                mock.patch.object(child, "poll", side_effect=reap), \
                mock.patch.object(he.os, "killpg", side_effect=signal_group):
            # Member 201 disappeared after the listing; its live successor
            # joined the still-pinned group and was not in that listing.
            he.killpg_with_grace(self.pgid, 0.125, child)
        stat_open.assert_called_once_with("/proc/201/stat", "rb")
        self.assertEqual(events, [(signal.SIGTERM, 0.0, None), (signal.SIGKILL, 0.125, None), ("reap", 0.125, 0)])
        self.assertFalse(successor_alive)

    def test_group_leader_is_not_reaped_until_after_last_group_signal(self) -> None:
        child = he._ForkedChild(self.pgid, None, None)
        owner = ["original"]
        sent = []
        def group_signal(pgid, sig):
            self.assertEqual(pgid, self.pgid)
            if sig:
                sent.append((owner[0], sig))
        def reap():
            owner[0] = "replacement"
            child.returncode = 0
            return 0
        no_strays = mock.Mock(value=False)
        no_strays.done.is_set.return_value = True
        with mock.patch.object(child, "exited", return_value=True), \
                mock.patch.object(child, "poll", side_effect=reap), \
                mock.patch.object(he.os, "killpg", side_effect=group_signal), \
                mock.patch.object(he, "_BackgroundCall", return_value=no_strays):
            he.killpg_with_grace(self.pgid, 0.05, child)
            self.assertFalse(he._lease_can_unlink(self.pgid))
        self.assertEqual(sent, [("original", signal.SIGTERM)])
        self.assertEqual(owner[0], "replacement")

    def test_census_persists_only_safe_fields_and_excludes_other_groups_and_uids(self) -> None:
        start = "Thu Jan  1 00:00:00 2026"
        uid = self.leader[1]
        text = "\n".join([
            f"200 1 200 {uid} {start} S 1.0 00:12 /private/path/runner",
            f"201 1 200 {uid + 1} {start} S 5.0 00:12 foreign-user",
            f"202 1 300 {uid} {start} S 5.0 00:12 foreign-group",
        ])
        with mock.patch.object(he.time, "monotonic", return_value=10), \
                mock.patch.object(he.subprocess, "run", return_value=mock.Mock(stdout=text)) as ps:
            census = he._forensic_census(200, uid, 11)
        self.assertNotIn("command=", ps.call_args.args[0][-1])
        self.assertEqual(census, [{
            "pid": 200, "ppid": 1, "pgid": 200, "uid": uid, "start_utc": "2026-01-01T00:00:00+00:00",
            "state": "S", "cpu_pct": 1.0, "elapsed": "00:12", "basename": "runner",
        }])

    def test_evidence_caps_and_target_order_are_applied_before_publication(self) -> None:
        members = [self.row(200, 100)] + [self.row(pid, 200, 10) for pid in range(201, 500)]
        members += [self.row(501, 201, 10), self.row(500, 201, 10), self.row(502, 201, 99, "Z")]
        self.identities[500] = self.leader
        with mock.patch.object(he.time, "monotonic", return_value=10), \
                mock.patch.object(he, "_forensic_census", return_value=members), \
                mock.patch.object(he, "_process_identity", return_value=self.leader), \
                mock.patch.object(he, "_sample_stack", return_value=(b"a" * (256 * 1024 + 1), False)) as sample:
            result = self.collect()
        sample.assert_called_once_with(500, 12)
        tree = json.loads(Path(result["tree_path"]).read_text())
        self.assertEqual(len(tree["members"]), 256)
        self.assertTrue(tree["truncated"])
        self.assertEqual(tree["members"][0]["pid"], 200)
        self.assertEqual(Path(result["stack_path"]).stat().st_size, 256 * 1024)
        self.assertEqual(Path(result["stack_path"]).stat().st_mode & 0o777, 0o600)
        self.assertEqual(result["reason"], "stack_truncated")

    def test_sampler_failure_leaves_only_the_tree_and_an_explicit_reason(self) -> None:
        for failure, reason in [
            (PermissionError(), "sample_unavailable"),
            (FileNotFoundError(), "sample_unavailable"),
            (subprocess.TimeoutExpired("sample", 1), "probe_budget_elapsed"),
        ]:
            with self.subTest(failure=type(failure).__name__), \
                    mock.patch.object(he.time, "monotonic", return_value=10), \
                    mock.patch.object(he, "_forensic_census", return_value=[self.row(200, 1)]), \
                    mock.patch.object(he, "_process_identity", return_value=self.leader), \
                    mock.patch.object(he, "_sample_stack", side_effect=failure):
                result = self.collect(type(failure).__name__)
                self.assertEqual(result["reason"], reason)
                self.assertTrue(Path(result["tree_path"]).is_file())
                self.assertNotIn("stack_path", result)

    def test_failed_fsync_does_not_publish_a_false_tree_path_or_sample(self) -> None:
        with mock.patch.object(he.time, "monotonic", return_value=10), \
                mock.patch.object(he, "_forensic_census", return_value=[self.row(200, 1)]), \
                mock.patch.object(he, "_process_identity", return_value=self.leader), \
                mock.patch.object(he.os, "fsync", side_effect=OSError(errno.ENOSPC, "disk full")), \
                mock.patch.object(he, "_sample_stack") as sample:
            result = self.collect()
        self.assertEqual(result["reason"], "census_or_evidence_io_failed")
        sample.assert_not_called()
        self.assertNotIn("tree_path", result)
        self.assertFalse((self.base / "run" / "tree.json").exists())
        with he._directory_fd(self.base) as base, he._directory_fd(self.base / "run") as fd:
            he._dispose_forensic_files(base, self.base / "run", fd, set())
        self.assertEqual(list(self.base.iterdir()), [])

    def test_evidence_path_does_not_follow_a_symlink_to_another_directory(self) -> None:
        external = self.base / "external"
        external.mkdir()
        (self.base / "redirect").symlink_to(external)
        now = time.monotonic()
        probe = he._ForensicProbe(self.pgid, self.leader, self.base / "redirect/run", now, now + 1)
        probe.thread.join(timeout=1)
        self.assertFalse(probe.thread.is_alive())
        result, _ = probe.result()
        self.assertEqual(result["reason"], "evidence_directory_unavailable")
        self.assertEqual(list(external.iterdir()), [])


def _safe_close(fd: int) -> None:
    try:
        os.close(fd)
    except OSError:
        pass


if __name__ == "__main__":
    unittest.main()
