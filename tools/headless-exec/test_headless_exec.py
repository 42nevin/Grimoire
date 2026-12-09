#!/usr/bin/env python3
"""Red-to-green OS-level regression suite for tools/headless-exec/headless_exec.py.

Proves non-vacuously that batch executions under headless_exec cannot leak a
controlling TTY (/dev/tty -> ENXIO), hang silently past idle/wall ceilings, or
orphan descendant process trees on SIGKILL of the parent supervisor.
"""

from __future__ import annotations

import errno
import fcntl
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
import time
import unittest
from pathlib import Path
from unittest import mock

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
            "he.sys.platform = 'linux'\n"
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


def _safe_close(fd: int) -> None:
    try:
        os.close(fd)
    except OSError:
        pass


if __name__ == "__main__":
    unittest.main()
