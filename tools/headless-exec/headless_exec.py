#!/usr/bin/env python3
"""Headless OS-level execution boundary for non-interactive batch commands.

Eliminates controlling-TTY leaks (/dev/tty -> ENXIO), interactive shell-shim
leaks, output-backpressure watchdog stalls, and silent PGID orphans.
"""

from __future__ import annotations

import argparse
import calendar
import collections
import ctypes
import errno
import fcntl
import json
import os
import select
import selectors
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

SCHEMA_VERSION = 1

EXIT_IDLE_TIMEOUT = 124
EXIT_WALL_TIMEOUT = 125
EXIT_PARENT_DIED = 129

MAX_FORWARDER_QUEUE_BYTES = 512 * 1024
MAX_LEASE_READ_BYTES = 16 * 1024 * 1024
CLEAN_DEFAULT_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"

_PROC_PIDLISTFDS = 1
_SIZEOF_PROC_FDINFO = 8  # struct proc_fdinfo { int32_t proc_fd; uint32_t proc_fdtype; }
_MAX_PROC_FD_BUFFER = 64 * 1024 * 1024
_UINT32_MAX = 0xFFFFFFFF
_LIBC_HANDLE: ctypes.CDLL | None = None
_LIBC_LOADED = False

NON_INTERACTIVE_BASELINE: dict[str, str] = {
    "CI": "1",
    "NONINTERACTIVE": "1",
    "TERM": "dumb",
    "GIT_TERMINAL_PROMPT": "0",
    "PAGER": "cat",
    "GIT_PAGER": "cat",
    "MANPAGER": "cat",
    "LESS": "-FRX",
    "DEBIAN_FRONTEND": "noninteractive",
    "HOMEBREW_NO_AUTO_UPDATE": "1",
    "SSH_ASKPASS_REQUIRE": "never",
}

CLEAN_DEFAULT_ALLOWLIST: frozenset[str] = frozenset(
    {"TMPDIR", "LANG", "LC_ALL", "TZ", "USER", "LOGNAME"}
)


class TailBuffer:
    """Bounded per-stream line tail ring buffer with O(max_lines) newline scanning."""

    def __init__(self, max_lines: int, max_line_bytes: int = 16384) -> None:
        self.max_lines = max_lines
        self.max_line_bytes = max_line_bytes
        self._lines: collections.deque[str] = collections.deque(maxlen=max_lines if max_lines > 0 else 0)
        self._partial: dict[str, bytearray] = {"stdout": bytearray(), "stderr": bytearray()}

    def _append_bytes(self, raw: bytes) -> None:
        if self.max_lines <= 0:
            return
        if len(raw) > self.max_line_bytes:
            raw = raw[: self.max_line_bytes] + b"...[truncated]"
        self._lines.append(raw.rstrip(b"\r").decode("utf-8", "replace"))

    def feed(self, stream_name: str, chunk: bytes) -> None:
        if self.max_lines <= 0 or not chunk:
            return
        buf = self._partial[stream_name]
        if b"\n" not in chunk:
            if len(buf) < self.max_line_bytes:
                buf.extend(chunk[: self.max_line_bytes - len(buf)])
            return

        parts = chunk.rsplit(b"\n", self.max_lines + 1)
        if len(parts) > self.max_lines + 1:
            buf.clear()
            completed = parts[1:-1]
        else:
            completed = [bytes(buf) + parts[0], *parts[1:-1]]
            buf.clear()
        for line_bytes in completed:
            self._append_bytes(line_bytes)
        tail_part = parts[-1]
        if tail_part:
            buf.extend(tail_part[: self.max_line_bytes])

    def snapshot(self) -> list[str]:
        out = list(self._lines)
        for stream_name in ("stdout", "stderr"):
            buf = self._partial[stream_name]
            if buf and self.max_lines > 0:
                out.append(bytes(buf).rstrip(b"\r").decode("utf-8", "replace"))
        return out[-self.max_lines :] if self.max_lines > 0 else []


class AsyncForwarder:
    """Bounded non-blocking stream forwarder so a paused reader never freezes the watchdog."""

    def __init__(self, target_fd: int, max_bytes: int = MAX_FORWARDER_QUEUE_BYTES) -> None:
        self._target_fd = target_fd
        self._max_bytes = max_bytes
        self._cond = threading.Condition()
        self._queue: collections.deque[bytes] = collections.deque()
        self._queued_bytes = 0
        self._dropped_bytes = 0
        self._closed = False
        self._broken = False
        self._thread = threading.Thread(target=self._writer_loop, daemon=True)
        self._thread.start()

    def enqueue(self, chunk: bytes) -> None:
        if not chunk:
            return
        with self._cond:
            if self._closed or self._broken or (self._queued_bytes + len(chunk) > self._max_bytes):
                self._dropped_bytes += len(chunk)
                return
            self._queue.append(chunk)
            self._queued_bytes += len(chunk)
            self._cond.notify()

    def has_pressure(self) -> bool:
        with self._cond:
            return self._dropped_bytes > 0 or self._queued_bytes > 0 or self._broken

    def _writer_loop(self) -> None:
        while True:
            with self._cond:
                while not self._queue and not self._closed and not self._broken:
                    self._cond.wait()
                if self._broken:
                    return
                if not self._queue and self._closed:
                    return
                chunk = self._queue.popleft()
                self._queued_bytes -= len(chunk)

            try:
                view = memoryview(chunk)
                sent = 0
                while sent < len(view):
                    sent += os.write(self._target_fd, view[sent:])
            except OSError:
                with self._cond:
                    self._broken = True
                    while self._queue:
                        rem = self._queue.popleft()
                        self._dropped_bytes += len(rem)
                    self._queued_bytes = 0
                    self._cond.notify_all()
                return

    def close(self, drain_timeout: float) -> tuple[int, bool]:
        with self._cond:
            self._closed = True
            self._cond.notify_all()
        if drain_timeout > 0:
            self._thread.join(timeout=drain_timeout)
        else:
            self._thread.join(timeout=0.0)
        still_alive = self._thread.is_alive()
        with self._cond:
            if still_alive and self._queue:
                while self._queue:
                    rem = self._queue.popleft()
                    self._dropped_bytes += len(rem)
                self._queued_bytes = 0
            return self._dropped_bytes, still_alive


class _ForkedChild:
    """Minimal Popen-compatible handle around a pre-exec-gated os.fork() child."""

    def __init__(self, pid: int, stdout: object, stderr: object) -> None:
        self.pid = pid
        self.stdout = stdout
        self.stderr = stderr
        self.returncode: int | None = None

    def poll(self) -> int | None:
        if self.returncode is not None:
            return self.returncode
        try:
            wpid, status = os.waitpid(self.pid, os.WNOHANG)
        except ChildProcessError:
            return self.returncode
        if wpid == self.pid:
            self.returncode = self._decode_status(status)
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        if self.returncode is not None:
            return self.returncode
        if timeout is None:
            _, status = os.waitpid(self.pid, 0)
            self.returncode = self._decode_status(status)
            return self.returncode
        deadline = time.monotonic() + timeout
        while True:
            rc = self.poll()
            if rc is not None:
                return rc
            if time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(cmd=f"pid={self.pid}", timeout=timeout)
            time.sleep(0.01)

    def kill(self) -> None:
        if self.returncode is None:
            os.kill(self.pid, signal.SIGKILL)

    @staticmethod
    def _decode_status(status: int) -> int:
        if os.WIFEXITED(status):
            return os.WEXITSTATUS(status)
        if os.WIFSIGNALED(status):
            return -os.WTERMSIG(status)
        return 1


@dataclass
class RunResult:
    outcome: str
    exit_code: int
    child_pid: int | None
    pgid: int | None
    elapsed_s: float
    idle_s: float
    pgid_ps: list[str]
    tail_lines: list[str]
    stdout_dropped_bytes: int = 0
    stderr_dropped_bytes: int = 0
    forwarder_blocked: bool = False
    error: str | None = None


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="headless_exec.py",
        description="Execute a batch command detached from any controlling TTY with dual-clock timeouts and PGID reaping.",
    )
    parser.add_argument("--idle-timeout", type=float, default=120.0, help="Max seconds without stdout/stderr progress (> 0).")
    parser.add_argument("--wall-timeout", type=float, default=600.0, help="Max total runtime in seconds (> 0).")
    parser.add_argument("--kill-grace", type=float, default=3.0, help="Seconds between SIGTERM and SIGKILL on -PGID (>= 0).")
    parser.add_argument("--tail-lines", type=int, default=40, help="Tail output lines recorded in receipt (>= 0).")
    parser.add_argument("--receipt", type=str, default=None, help="Optional JSON receipt output path.")
    parser.add_argument(
        "--env-mode",
        choices=("baseline", "clean"),
        default="baseline",
        help="baseline injects non-interactive overrides; clean isolates PATH/HOME/startup files + allowlist.",
    )
    parser.add_argument("--clean-path", type=str, default=None, help="Explicit PATH for --env-mode clean.")
    parser.add_argument("--allow-env", action="append", default=[], help="Extra env var to preserve in clean mode (repeatable).")
    parser.add_argument("--set-env", action="append", default=[], help="Explicit KEY=VALUE override applied last (repeatable).")
    parser.add_argument("--no-parent-watch", action="store_true", help="Disable caller-death fate-sharing watcher.")
    parser.add_argument("--lease-dir", type=str, default=None, help="Directory for flock-held active job leases.")
    parser.add_argument(
        "--reap-stale-leases",
        action="store_true",
        help="Reap orphaned process groups from unlocked lease files in --lease-dir and exit.",
    )
    parser.add_argument("command", nargs=argparse.REMAINDER, help="Command to run (optionally after '--').")

    ns = parser.parse_args(argv)
    if ns.command and ns.command[0] == "--":
        ns.command = ns.command[1:]
    if ns.clean_path is not None and ns.env_mode != "clean":
        parser.error("--clean-path requires --env-mode clean.")
    if ns.reap_stale_leases:
        if not ns.lease_dir:
            parser.error("--reap-stale-leases requires --lease-dir.")
        if ns.command:
            parser.error("--reap-stale-leases does not take a command.")
    elif not ns.command:
        parser.error("A command is required (pass `-- <command> [args...]`).")
    if ns.idle_timeout <= 0 or ns.wall_timeout <= 0:
        parser.error("--idle-timeout and --wall-timeout must be > 0.")
    if ns.kill_grace < 0 or ns.tail_lines < 0:
        parser.error("--kill-grace and --tail-lines must be >= 0.")
    return ns


def build_env(
    base_env: dict[str, str],
    env_mode: str,
    allow_env: Iterable[str],
    set_env: Iterable[str],
    *,
    clean_path: str | None = None,
    isolated_home: Path | None = None,
) -> dict[str, str]:
    if env_mode == "clean":
        allow_set = set(allow_env)
        allowed = CLEAN_DEFAULT_ALLOWLIST | allow_set
        env = {k: v for k, v in base_env.items() if k in allowed}
        if clean_path is not None or "PATH" not in allow_set:
            env["PATH"] = clean_path if clean_path is not None else CLEAN_DEFAULT_PATH
        if isolated_home is not None:
            if "HOME" not in allow_set:
                env["HOME"] = str(isolated_home)
            if "ZDOTDIR" not in allow_set:
                env["ZDOTDIR"] = str(isolated_home)
            if "XDG_CONFIG_HOME" not in allow_set:
                env["XDG_CONFIG_HOME"] = str(isolated_home / ".config")
        env["GIT_CONFIG_GLOBAL"] = "/dev/null"
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        env["BASH_ENV"] = ""
        env["ENV"] = ""
    else:
        env = dict(base_env)

    env.update(NON_INTERACTIVE_BASELINE)
    for item in set_env:
        if "=" not in item:
            raise ValueError(f"Invalid --set-env entry {item!r}: expected KEY=VALUE")
        key, val = item.split("=", 1)
        if not key:
            raise ValueError(f"Invalid --set-env entry {item!r}: empty key")
        env[key] = val
    return env


def _utc_c_env() -> dict[str, str]:
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    env["TZ"] = "UTC"
    return env


def _parse_lstart_epoch(lstart: str) -> float | None:
    try:
        return float(calendar.timegm(time.strptime(" ".join(lstart.split()), "%a %b %d %H:%M:%S %Y")))
    except ValueError:
        return None


def capture_boot_id() -> str | None:
    linux_boot = Path("/proc/sys/kernel/random/boot_id")
    if linux_boot.is_file():
        try:
            val = linux_boot.read_text(encoding="utf-8").strip()
            return f"linux:{val}" if val else None
        except OSError:
            return None
    if sys.platform != "darwin":
        return None
    sysctl_bin = shutil.which("sysctl") or ("/usr/sbin/sysctl" if os.path.isfile("/usr/sbin/sysctl") else "sysctl")
    try:
        proc = subprocess.run(
            [sysctl_bin, "-n", "kern.bootsessionuuid"],
            capture_output=True,
            text=True,
            timeout=2.0,
            env=_utc_c_env(),
        )
    except Exception:
        return None
    if proc.returncode != 0:
        return None
    val = proc.stdout.strip()
    if not val or len(val.split()) != 1:
        return None
    return f"darwin:{val}"


def snapshot_ps_table() -> list[tuple[int, int, int, str]] | None:
    """Return [(pid, pgid, uid, normalized_utc_lstart)] across the host, or None if ps fails."""
    try:
        proc = subprocess.run(
            ["ps", "-axo", "pid=,pgid=,uid=,lstart="],
            capture_output=True,
            text=True,
            timeout=2.0,
            env=_utc_c_env(),
        )
    except Exception:
        return None
    if proc.returncode != 0:
        return None
    rows: list[tuple[int, int, int, str]] = []
    for raw in proc.stdout.splitlines():
        parts = raw.split(None, 3)
        if len(parts) == 4:
            try:
                rows.append((int(parts[0]), int(parts[1]), int(parts[2]), " ".join(parts[3].split())))
            except ValueError:
                continue
    return rows


def capture_pid_lstart(pid: int) -> str | None:
    if pid <= 1:
        return None
    try:
        proc = subprocess.run(
            ["ps", "-o", "lstart=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=2.0,
            env=_utc_c_env(),
        )
    except Exception:
        return None
    if proc.returncode != 0:
        return None
    val = " ".join(proc.stdout.split())
    return val or None


def pgid_alive(pgid: int) -> bool:
    if pgid <= 1:
        return False
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return bool(capture_pgid_ps(pgid))


def capture_pgid_ps(pgid: int) -> list[str]:
    if pgid <= 1:
        return []
    try:
        proc = subprocess.run(
            ["ps", "-axo", "pid=,ppid=,pgid=,stat=,etime=,command="],
            capture_output=True,
            text=True,
            timeout=2.0,
            env=_utc_c_env(),
        )
    except Exception:
        return []
    if proc.returncode != 0:
        return []
    rows: list[str] = []
    for raw in proc.stdout.splitlines():
        parts = raw.split(None, 5)
        if len(parts) >= 4:
            try:
                if int(parts[2]) == pgid:
                    rows.append(raw.strip())
            except ValueError:
                continue
    return rows


def killpg_with_grace(pgid: int, kill_grace: float, child: object | None = None) -> None:
    if pgid <= 1:
        return
    try:
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass
    deadline = time.monotonic() + kill_grace
    while time.monotonic() < deadline:
        if child is not None:
            child.poll()  # type: ignore[attr-defined]
        if not pgid_alive(pgid):
            break
        time.sleep(0.02)

    if pgid_alive(pgid):
        try:
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        wait_deadline = time.monotonic() + 1.0
        while time.monotonic() < wait_deadline and pgid_alive(pgid):
            if child is not None:
                child.poll()  # type: ignore[attr-defined]
            time.sleep(0.01)

    if child is not None and child.poll() is None:  # type: ignore[attr-defined]
        try:
            child.kill()  # type: ignore[attr-defined]
        except ProcessLookupError:
            pass
        try:
            child.wait(timeout=1.0)  # type: ignore[attr-defined]
        except subprocess.TimeoutExpired:
            pass


def normalize_child_exit(returncode: int) -> int:
    return 128 + abs(returncode) if returncode < 0 else returncode


def write_atomic_json(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    try:
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise


def _publish_locked_lease(lease_dir: Path, payload: dict[str, object]) -> tuple[Path, int]:
    """Atomically write, fsync, flock, and publish a complete lease file once."""
    lease_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{os.getpid()}-{uuid.uuid4().hex[:12]}"
    tmp_path = lease_dir / f".{stem}.tmp"
    lease_path = lease_dir / f"{stem}.lease.json"
    fd = os.open(tmp_path, os.O_CREAT | os.O_RDWR | os.O_EXCL, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        data = (json.dumps(payload, indent=2) + "\n").encode("utf-8")
        view = memoryview(data)
        sent = 0
        while sent < len(view):
            sent += os.write(fd, view[sent:])
        os.fsync(fd)
        os.replace(tmp_path, lease_path)
        dir_fd = os.open(lease_dir, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
        return lease_path, fd
    except BaseException:
        os.close(fd)
        for p in (tmp_path, lease_path):
            try:
                p.unlink()
            except OSError:
                pass
        raise


def _release_lease(lease_path: Path | None, lease_fd: int | None) -> None:
    if lease_path is not None:
        try:
            lease_path.unlink()
        except OSError:
            pass
    if lease_fd is not None and lease_fd >= 0:
        try:
            os.close(lease_fd)
        except OSError:
            pass


def _read_all_fd(fd: int, max_bytes: int = MAX_LEASE_READ_BYTES) -> bytes | None:
    os.lseek(fd, 0, os.SEEK_SET)
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = os.read(fd, 65536)
        if not chunk:
            return b"".join(chunks)
        total += len(chunk)
        if total > max_bytes:
            return None
        chunks.append(chunk)


def _group_identity_verified(
    rec_pgid: int,
    rec_lstart_utc: str,
    ps_rows: list[tuple[int, int, int, str]],
) -> tuple[str, list[tuple[int, int, int, str]]]:
    """Verify whether group belongs positively to the recorded lease before signalling.

    Returns ("absent" | "recycled" | "verified" | "unverified", group_rows).
    """
    group_rows = [r for r in ps_rows if r[1] == rec_pgid]
    if not group_rows:
        return "absent", group_rows

    leader_row = next((r for r in ps_rows if r[0] == rec_pgid), None)
    if leader_row is None:
        return "unverified", group_rows
    if leader_row[3] != rec_lstart_utc:
        return "recycled", group_rows
    return "verified", group_rows


def reap_stale_leases(lease_dir: Path, kill_grace: float) -> tuple[dict[str, object], int]:
    reaped: list[dict[str, object]] = []
    active: list[dict[str, object]] = []
    skipped_recycled: list[dict[str, object]] = []
    unresolved: list[dict[str, object]] = []

    if lease_dir.is_dir():
        current_boot_id: str | None = None
        boot_checked = False
        for path in sorted(lease_dir.glob("*.lease.json")):
            try:
                fd = os.open(path, os.O_RDWR)
            except FileNotFoundError:
                continue
            try:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    active.append({"lease": path.name})
                    continue

                raw_bytes = _read_all_fd(fd)
                if raw_bytes is None or not raw_bytes.strip():
                    unresolved.append({"lease": path.name, "reason": "corrupt_or_unreadable"})
                    continue
                try:
                    data = json.loads(raw_bytes.decode("utf-8", "strict"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    unresolved.append({"lease": path.name, "reason": "corrupt_or_unreadable"})
                    continue

                if not isinstance(data, dict):
                    unresolved.append({"lease": path.name, "reason": "invalid_schema"})
                    continue

                rec_boot_id = data.get("boot_id")
                rec_pgid = data.get("pgid")
                rec_lstart_utc = data.get("child_lstart_utc")
                rec_epoch = (
                    _parse_lstart_epoch(rec_lstart_utc)
                    if isinstance(rec_lstart_utc, str) and rec_lstart_utc.strip()
                    else None
                )
                if (
                    not isinstance(rec_boot_id, str)
                    or not rec_boot_id.strip()
                    or not isinstance(rec_pgid, int)
                    or rec_pgid <= 1
                    or rec_epoch is None
                    or not isinstance(rec_lstart_utc, str)
                ):
                    unresolved.append({"lease": path.name, "pgid": rec_pgid, "reason": "missing_or_invalid_identity"})
                    continue

                if not boot_checked:
                    current_boot_id = capture_boot_id()
                    boot_checked = True
                if current_boot_id is None:
                    unresolved.append({"lease": path.name, "pgid": rec_pgid, "reason": "boot_id_unavailable"})
                    continue
                if rec_boot_id != current_boot_id:
                    skipped_recycled.append({"lease": path.name, "pgid": rec_pgid, "reason": "different_boot"})
                    try:
                        path.unlink()
                    except OSError:
                        pass
                    continue

                ps_rows = snapshot_ps_table()
                if ps_rows is None:
                    unresolved.append({"lease": path.name, "pgid": rec_pgid, "reason": "ps_census_unavailable"})
                    continue

                verdict, _ = _group_identity_verified(rec_pgid, " ".join(rec_lstart_utc.split()), ps_rows)
                if verdict == "recycled":
                    skipped_recycled.append({"lease": path.name, "pgid": rec_pgid})
                    try:
                        path.unlink()
                    except OSError:
                        pass
                    continue
                if verdict == "unverified":
                    unresolved.append({"lease": path.name, "pgid": rec_pgid, "reason": "unverified_group_identity"})
                    continue
                if verdict == "absent":
                    reaped.append({"lease": path.name, "pgid": rec_pgid, "reaped_live": False})
                    try:
                        path.unlink()
                    except OSError:
                        pass
                    continue

                killpg_with_grace(rec_pgid, kill_grace)
                post_rows = snapshot_ps_table()
                if post_rows is None or any(r[1] == rec_pgid for r in post_rows):
                    unresolved.append({"lease": path.name, "pgid": rec_pgid, "reason": "reap_unverified_or_alive"})
                    continue

                reaped.append({"lease": path.name, "pgid": rec_pgid, "reaped_live": True})
                try:
                    path.unlink()
                except OSError:
                    pass
            finally:
                try:
                    os.close(fd)
                except OSError:
                    pass

    summary: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        "reaped": reaped,
        "active": active,
        "skipped_recycled": skipped_recycled,
        "unresolved": unresolved,
    }
    return summary, (1 if unresolved else 0)


def _safe_stderr_note(message: str) -> None:
    try:
        os.write(sys.stderr.fileno(), (message + "\n").encode("utf-8", "replace"))
    except OSError:
        pass


def _close_fds(fds: Iterable[int | None]) -> None:
    for fd in fds:
        if fd is not None and fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass


def _close_stream(stream_obj: object) -> None:
    try:
        stream_obj.close()  # type: ignore[attr-defined]
    except OSError:
        pass


def _drain_fd_nonblocking(
    fd: int,
    stream_name: str,
    forwarder: AsyncForwarder,
    tail: TailBuffer,
    *,
    wall_deadline: float | None = None,
    max_reads: int = 4,
) -> tuple[bool, bool]:
    """Bounded read from non-blocking fd so busy floods never starve the wall clock."""
    got_data = False
    for _ in range(max_reads):
        if wall_deadline is not None and time.monotonic() >= wall_deadline:
            break
        try:
            chunk = os.read(fd, 65536)
        except BlockingIOError:
            return got_data, False
        except OSError:
            return got_data, True
        if not chunk:
            return got_data, True
        got_data = True
        tail.feed(stream_name, chunk)
        forwarder.enqueue(chunk)
    return got_data, False


def _abort_pgid(
    child: object,
    pgid: int,
    kill_grace: float,
    outcome: str,
    exit_code: int,
    idle_s: float,
) -> tuple[str, int, float, list[str]]:
    ps_rows = capture_pgid_ps(pgid)
    killpg_with_grace(pgid, kill_grace, child)
    return outcome, exit_code, idle_s, ps_rows


def _drain_after_child_exit_kqueue(
    kq: select.kqueue,
    open_pipes: dict[int, tuple[str, AsyncForwarder, object]],
    tail: TailBuffer,
    wall_deadline: float,
    grace_s: float = 0.15,
) -> None:
    deadline = min(wall_deadline, time.monotonic() + grace_s)
    for fd, (sname, forwarder, stream_obj) in list(open_pipes.items()):
        _, eof = _drain_fd_nonblocking(fd, sname, forwarder, tail, wall_deadline=deadline)
        if eof:
            try:
                kq.control([select.kevent(fd, filter=select.KQ_FILTER_READ, flags=select.KQ_EV_DELETE)], 0, 0)
            except OSError:
                pass
            _close_stream(stream_obj)
            open_pipes.pop(fd, None)

    while open_pipes:
        rem = deadline - time.monotonic()
        if rem <= 0:
            break
        events = kq.control(None, len(open_pipes) + 2, rem)
        if not events:
            break
        for ev in events:
            if time.monotonic() >= deadline:
                break
            if ev.filter == select.KQ_FILTER_READ and ev.ident in open_pipes:
                fd = int(ev.ident)
                sname, forwarder, stream_obj = open_pipes[fd]
                _, eof = _drain_fd_nonblocking(fd, sname, forwarder, tail, wall_deadline=deadline)
                if eof or (ev.flags & select.KQ_EV_EOF):
                    try:
                        kq.control([select.kevent(fd, filter=select.KQ_FILTER_READ, flags=select.KQ_EV_DELETE)], 0, 0)
                    except OSError:
                        pass
                    _close_stream(stream_obj)
                    open_pipes.pop(fd, None)


def _run_kqueue_loop(
    child: _ForkedChild,
    pgid: int,
    orig_ppid: int,
    sig_r: int,
    stdout_fd: int,
    stderr_fd: int,
    out_fwd: AsyncForwarder,
    err_fwd: AsyncForwarder,
    ns: argparse.Namespace,
    tail: TailBuffer,
    start: float,
) -> tuple[str, int, float, list[str]]:
    assert child.stdout is not None and child.stderr is not None
    kq = select.kqueue()
    open_pipes: dict[int, tuple[str, AsyncForwarder, object]] = {
        stdout_fd: ("stdout", out_fwd, child.stdout),
        stderr_fd: ("stderr", err_fwd, child.stderr),
    }
    try:
        kq.control(
            [
                select.kevent(sig_r, filter=select.KQ_FILTER_READ, flags=select.KQ_EV_ADD),
                select.kevent(stdout_fd, filter=select.KQ_FILTER_READ, flags=select.KQ_EV_ADD),
                select.kevent(stderr_fd, filter=select.KQ_FILTER_READ, flags=select.KQ_EV_ADD),
            ],
            0,
            0,
        )

        child_exited = False
        try:
            kq.control(
                [select.kevent(child.pid, filter=select.KQ_FILTER_PROC, flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT, fflags=select.KQ_NOTE_EXIT)],
                0,
                0,
            )
        except ProcessLookupError:
            child_exited = True

        parent_dead = False
        if not ns.no_parent_watch and orig_ppid > 1:
            try:
                kq.control(
                    [select.kevent(orig_ppid, filter=select.KQ_FILTER_PROC, flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT, fflags=select.KQ_NOTE_EXIT)],
                    0,
                    0,
                )
            except ProcessLookupError:
                parent_dead = True
            if os.getppid() != orig_ppid:
                parent_dead = True

        last_activity = start
        wall_deadline = start + ns.wall_timeout

        while True:
            if parent_dead:
                return _abort_pgid(child, pgid, ns.kill_grace, "parent_died", EXIT_PARENT_DIED, time.monotonic() - last_activity)

            now = time.monotonic()
            wall_rem = wall_deadline - now
            if wall_rem <= 0:
                return _abort_pgid(child, pgid, ns.kill_grace, "wall_timeout", EXIT_WALL_TIMEOUT, now - last_activity)

            if child_exited or child.poll() is not None:
                _drain_after_child_exit_kqueue(kq, open_pipes, tail, wall_deadline)
                if time.monotonic() >= wall_deadline:
                    return _abort_pgid(child, pgid, ns.kill_grace, "wall_timeout", EXIT_WALL_TIMEOUT, time.monotonic() - last_activity)
                for fd, (_, _, stream_obj) in list(open_pipes.items()):
                    _close_stream(stream_obj)
                    open_pipes.pop(fd, None)
                rc = child.wait()
                if pgid_alive(pgid):
                    killpg_with_grace(pgid, ns.kill_grace, child)
                return "completed", normalize_child_exit(rc), time.monotonic() - last_activity, []

            idle_rem = (last_activity + ns.idle_timeout) - now
            if idle_rem <= 0:
                return _abort_pgid(child, pgid, ns.kill_grace, "idle_timeout", EXIT_IDLE_TIMEOUT, now - last_activity)

            events = kq.control(None, 8, max(0.0, min(wall_rem, idle_rem)))
            for ev in events:
                if ev.ident == sig_r and ev.filter == select.KQ_FILTER_READ:
                    sig_bytes = os.read(sig_r, 64)
                    sig_num = sig_bytes[0] if sig_bytes else signal.SIGTERM
                    return _abort_pgid(child, pgid, ns.kill_grace, "signal_terminated", 128 + sig_num, time.monotonic() - last_activity)

                if ev.ident == orig_ppid and ev.filter == select.KQ_FILTER_PROC:
                    parent_dead = True

                if ev.ident == child.pid and ev.filter == select.KQ_FILTER_PROC:
                    child_exited = True

                if time.monotonic() >= wall_deadline:
                    break

                if ev.filter == select.KQ_FILTER_READ and ev.ident in open_pipes:
                    fd = int(ev.ident)
                    sname, forwarder, stream_obj = open_pipes[fd]
                    got, eof = _drain_fd_nonblocking(fd, sname, forwarder, tail, wall_deadline=wall_deadline)
                    if got:
                        last_activity = time.monotonic()
                    if eof or (ev.flags & select.KQ_EV_EOF):
                        try:
                            kq.control([select.kevent(fd, filter=select.KQ_FILTER_READ, flags=select.KQ_EV_DELETE)], 0, 0)
                        except OSError:
                            pass
                        _close_stream(stream_obj)
                        open_pipes.pop(fd, None)
    finally:
        for _, _, stream_obj in list(open_pipes.values()):
            _close_stream(stream_obj)
        kq.close()


def _run_selector_loop(
    child: _ForkedChild,
    pgid: int,
    orig_ppid: int,
    sig_r: int,
    stdout_fd: int,
    stderr_fd: int,
    out_fwd: AsyncForwarder,
    err_fwd: AsyncForwarder,
    ns: argparse.Namespace,
    tail: TailBuffer,
    start: float,
) -> tuple[str, int, float, list[str]]:
    assert child.stdout is not None and child.stderr is not None
    sel = selectors.DefaultSelector()
    open_pipes: dict[int, tuple[str, AsyncForwarder, object]] = {
        stdout_fd: ("stdout", out_fwd, child.stdout),
        stderr_fd: ("stderr", err_fwd, child.stderr),
    }
    try:
        sel.register(sig_r, selectors.EVENT_READ, data="signal")
        sel.register(stdout_fd, selectors.EVENT_READ, data="stdout")
        sel.register(stderr_fd, selectors.EVENT_READ, data="stderr")

        last_activity = start
        wall_deadline = start + ns.wall_timeout

        while True:
            if not ns.no_parent_watch and orig_ppid > 1 and os.getppid() != orig_ppid:
                return _abort_pgid(child, pgid, ns.kill_grace, "parent_died", EXIT_PARENT_DIED, time.monotonic() - last_activity)

            now = time.monotonic()
            wall_rem = wall_deadline - now
            if wall_rem <= 0:
                return _abort_pgid(child, pgid, ns.kill_grace, "wall_timeout", EXIT_WALL_TIMEOUT, now - last_activity)

            if child.poll() is not None:
                for fd, (sname, forwarder, stream_obj) in list(open_pipes.items()):
                    _drain_fd_nonblocking(fd, sname, forwarder, tail, wall_deadline=wall_deadline)
                    sel.unregister(fd)
                    _close_stream(stream_obj)
                    open_pipes.pop(fd, None)
                if time.monotonic() >= wall_deadline:
                    return _abort_pgid(child, pgid, ns.kill_grace, "wall_timeout", EXIT_WALL_TIMEOUT, time.monotonic() - last_activity)
                rc = child.wait()
                if pgid_alive(pgid):
                    killpg_with_grace(pgid, ns.kill_grace, child)
                return "completed", normalize_child_exit(rc), time.monotonic() - last_activity, []

            idle_rem = (last_activity + ns.idle_timeout) - now
            if idle_rem <= 0:
                return _abort_pgid(child, pgid, ns.kill_grace, "idle_timeout", EXIT_IDLE_TIMEOUT, now - last_activity)

            for key, _ in sel.select(max(0.0, min(0.1, wall_rem, idle_rem))):
                if key.data == "signal":
                    sig_bytes = os.read(sig_r, 64)
                    sig_num = sig_bytes[0] if sig_bytes else signal.SIGTERM
                    return _abort_pgid(child, pgid, ns.kill_grace, "signal_terminated", 128 + sig_num, time.monotonic() - last_activity)

                if time.monotonic() >= wall_deadline:
                    break

                fd = key.fd
                if fd in open_pipes:
                    sname, forwarder, stream_obj = open_pipes[fd]
                    got, eof = _drain_fd_nonblocking(fd, sname, forwarder, tail, wall_deadline=wall_deadline)
                    if got:
                        last_activity = time.monotonic()
                    if eof:
                        sel.unregister(fd)
                        _close_stream(stream_obj)
                        open_pipes.pop(fd, None)
    finally:
        for _, _, stream_obj in list(open_pipes.values()):
            _close_stream(stream_obj)
        sel.close()


def _should_install_linux_pdeathsig(watch_parent: bool, lease_dir: Path | None) -> bool:
    """Only arm PR_SET_PDEATHSIG when --lease-dir is absent so Linux orphan leaders stay verifiable."""
    return sys.platform.startswith("linux") and watch_parent and lease_dir is None


def _set_linux_pdeathsig() -> None:
    if not sys.platform.startswith("linux"):
        return
    try:
        libc = ctypes.CDLL("libc.so.6")
        pr_set_pdeathsig = 1
        libc.prctl(pr_set_pdeathsig, signal.SIGKILL, 0, 0, 0)
    except Exception:
        pass


def _get_libc() -> ctypes.CDLL | None:
    global _LIBC_HANDLE, _LIBC_LOADED
    if not _LIBC_LOADED:
        try:
            _LIBC_HANDLE = ctypes.CDLL(None, use_errno=True)
        except OSError:
            _LIBC_HANDLE = None
        _LIBC_LOADED = True
    return _LIBC_HANDLE


def _close_extra_fds_darwin_proc_pidinfo(keep: set[int]) -> bool:
    libc = _get_libc()
    proc_pidinfo = getattr(libc, "proc_pidinfo", None) if libc is not None else None
    if proc_pidinfo is None:
        return False
    try:
        proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int]
        proc_pidinfo.restype = ctypes.c_int
    except (AttributeError, TypeError):
        pass
    pid = os.getpid()
    try:
        bufsize = proc_pidinfo(pid, _PROC_PIDLISTFDS, 0, None, 0)
    except OSError:
        return False
    if bufsize <= 0:
        return False

    alloc = max(bufsize + _SIZEOF_PROC_FDINFO * 32, _SIZEOF_PROC_FDINFO * 64)
    while alloc <= _MAX_PROC_FD_BUFFER:
        buf = ctypes.create_string_buffer(alloc)
        try:
            ret = proc_pidinfo(pid, _PROC_PIDLISTFDS, 0, buf, alloc)
        except OSError:
            return False
        if ret <= 0 or ret % _SIZEOF_PROC_FDINFO != 0:
            return False
        if ret < alloc:
            count = ret // _SIZEOF_PROC_FDINFO
            fds = [struct.unpack_from("=iI", buf.raw, i * _SIZEOF_PROC_FDINFO)[0] for i in range(count)]
            if not fds:
                return False
            for fd in fds:
                if fd >= 3 and fd not in keep:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
            return True
        alloc *= 2
    return False


def _close_extra_fds_kernel_range(keep: set[int]) -> bool:
    libc = _get_libc()
    if libc is None:
        return False
    close_range_fn = getattr(libc, "close_range", None)
    if close_range_fn is not None:
        try:
            close_range_fn.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_uint]
            close_range_fn.restype = ctypes.c_int
        except (AttributeError, TypeError):
            pass
        lo = 3
        for keep_fd in sorted(fd for fd in keep if fd >= 3):
            if keep_fd > lo:
                if close_range_fn(lo, keep_fd - 1, 0) != 0:
                    return False
            lo = keep_fd + 1
        if close_range_fn(lo, _UINT32_MAX, 0) != 0:
            return False
        return True

    closefrom_fn = getattr(libc, "closefrom", None)
    if closefrom_fn is not None:
        try:
            closefrom_fn.argtypes = [ctypes.c_int]
            closefrom_fn.restype = ctypes.c_int if sys.platform.startswith("openbsd") else None
        except (AttributeError, TypeError):
            pass
        lo = 3
        for keep_fd in sorted(fd for fd in keep if fd >= 3):
            if keep_fd > lo:
                os.closerange(lo, keep_fd)
            lo = keep_fd + 1
        if sys.platform.startswith("openbsd"):
            while True:
                ctypes.set_errno(0)
                rc = closefrom_fn(lo)
                if rc == 0:
                    return True
                if ctypes.get_errno() == errno.EINTR:
                    continue
                return False
        closefrom_fn(lo)
        return True

    return False


def _close_extra_fds(keep: set[int]) -> None:
    for fd_dir in ("/proc/self/fd", "/dev/fd"):
        if os.path.isdir(fd_dir):
            try:
                entries = [int(name) for name in os.listdir(fd_dir) if name.isdigit()]
            except OSError:
                entries = []
            if entries and 0 in entries:
                for fd in entries:
                    if fd >= 3 and fd not in keep:
                        try:
                            os.close(fd)
                        except OSError:
                            pass
                return

    if sys.platform == "darwin" and _close_extra_fds_darwin_proc_pidinfo(keep):
        return

    if _close_extra_fds_kernel_range(keep):
        return

    raise OSError(
        errno.EMFILE,
        "Cannot guarantee FD isolation: descriptor enumeration and kernel close-to-end primitives are unavailable",
    )


def _parse_exec_err_bytes(err_chunks: list[bytes]) -> tuple[int, str]:
    raw_err = b"".join(err_chunks).decode("utf-8", "replace")
    errno_str, _, msg = raw_err.partition(":")
    try:
        err_no = int(errno_str)
    except ValueError:
        err_no = 0
    code = 126 if err_no in (errno.EACCES, errno.EPERM, errno.ENOEXEC, errno.EISDIR) else 127
    return code, (msg or raw_err)


def _read_exec_err_nonblocking(exec_err_r: int, deadline: float) -> tuple[int, str] | None:
    err_chunks: list[bytes] = []
    while True:
        rem = deadline - time.monotonic()
        if rem <= 0:
            break
        rlist, _, _ = select.select([exec_err_r], [], [], min(0.1, rem))
        if not rlist:
            break
        try:
            chunk = os.read(exec_err_r, 4096)
        except InterruptedError:
            continue
        except OSError:
            break
        if not chunk:
            break
        err_chunks.append(chunk)
    return _parse_exec_err_bytes(err_chunks) if err_chunks else None


def _spawn_gated_child(
    cmd: list[str],
    env: dict[str, str],
    watch_parent: bool,
    lease_dir: Path | None,
    wall_deadline: float,
) -> tuple[_ForkedChild | None, Path | None, int | None, tuple[str, int, str] | None]:
    """Fork detached child behind a gate pipe with close_fds isolation and wall-deadline check."""
    stdout_r, stdout_w = os.pipe()
    stderr_r, stderr_w = os.pipe()
    ready_r, ready_w = os.pipe()
    gate_r, gate_w = os.pipe()
    exec_err_r, exec_err_w = os.pipe()

    os.set_inheritable(exec_err_w, False)
    os.set_inheritable(gate_r, True)
    os.set_inheritable(ready_w, True)

    _get_libc()
    pid = os.fork()
    if pid == 0:
        try:
            os.setsid()
            if _should_install_linux_pdeathsig(watch_parent, lease_dir):
                _set_linux_pdeathsig()

            devnull_fd = os.open(os.devnull, os.O_RDONLY)
            os.dup2(devnull_fd, 0)
            os.dup2(stdout_w, 1)
            os.dup2(stderr_w, 2)
            _close_extra_fds({ready_w, gate_r, exec_err_w})

            os.write(ready_w, b"R")
            os.close(ready_w)

            token = os.read(gate_r, 1)
            os.close(gate_r)
            if token != b"G":
                os._exit(EXIT_PARENT_DIED)

            os.execve(cmd[0], cmd, env)
        except OSError as exc:
            err_no = exc.errno or 0
            try:
                os.write(exec_err_w, f"{err_no}:{exc.strerror or str(exc)}".encode("utf-8", "replace"))
            except OSError:
                pass
            code = 126 if err_no in (errno.EACCES, errno.EPERM, errno.ENOEXEC, errno.EISDIR) else 127
            os._exit(code)
        except BaseException:
            os._exit(127)

    _close_fds([stdout_w, stderr_w, ready_w, gate_r, exec_err_w])
    lease_path: Path | None = None
    lease_fd: int | None = None

    def _abort_spawn(outcome: str, code: int, message: str) -> tuple[None, None, None, tuple[str, int, str]]:
        _close_fds([ready_r, gate_w, exec_err_r, stdout_r, stderr_r])
        _release_lease(lease_path, lease_fd)
        killpg_with_grace(pid, 0.1)
        try:
            os.waitpid(pid, 0)
        except ChildProcessError:
            pass
        return None, None, None, (outcome, code, message)

    try:
        ready_wait = min(5.0, max(0.0, wall_deadline - time.monotonic()))
        rlist, _, _ = select.select([ready_r], [], [], ready_wait)
        ready_byte = os.read(ready_r, 1) if rlist else b""
        _close_fds([ready_r])
        if time.monotonic() >= wall_deadline:
            return _abort_spawn("wall_timeout", EXIT_WALL_TIMEOUT, "Wall deadline elapsed before workload launch")
        if ready_byte != b"R":
            err_info = _read_exec_err_nonblocking(exec_err_r, wall_deadline)
            if err_info is not None:
                return _abort_spawn("spawn_error", err_info[0], err_info[1])
            return _abort_spawn("spawn_error", 127, "Child failed pre-exec readiness handshake")

        if lease_dir is not None:
            boot_id = capture_boot_id()
            lstart = capture_pid_lstart(pid)
            if time.monotonic() >= wall_deadline:
                return _abort_spawn("wall_timeout", EXIT_WALL_TIMEOUT, "Wall deadline elapsed during lease identity capture")
            if not boot_id or not lstart:
                return _abort_spawn("spawn_error", 127, "Failed to capture boot-bound UTC child identity before execution")
            lease_payload: dict[str, object] = {
                "schema_version": SCHEMA_VERSION,
                "boot_id": boot_id,
                "wrapper_pid": os.getpid(),
                "child_pid": pid,
                "pgid": pid,
                "child_lstart_utc": lstart,
                "command": cmd,
                "started_at_utc": datetime.now(timezone.utc).isoformat(),
            }
            lease_path, lease_fd = _publish_locked_lease(lease_dir, lease_payload)

        if time.monotonic() >= wall_deadline:
            return _abort_spawn("wall_timeout", EXIT_WALL_TIMEOUT, "Wall deadline elapsed before gate release")

        os.write(gate_w, b"G")
        _close_fds([gate_w])

        err_chunks: list[bytes] = []
        while True:
            try:
                chunk = os.read(exec_err_r, 4096)
            except InterruptedError:
                continue
            if not chunk:
                break
            err_chunks.append(chunk)
        _close_fds([exec_err_r])

        if err_chunks:
            code, err_msg = _parse_exec_err_bytes(err_chunks)
            return _abort_spawn("spawn_error", code, err_msg)

        os.set_blocking(stdout_r, False)
        os.set_blocking(stderr_r, False)
        stdout_stream = os.fdopen(stdout_r, "rb", buffering=0)
        stderr_stream = os.fdopen(stderr_r, "rb", buffering=0)
        return _ForkedChild(pid, stdout_stream, stderr_stream), lease_path, lease_fd, None
    except BaseException as exc:
        return _abort_spawn("spawn_error", 127, str(exc))


def run_headless(ns: argparse.Namespace) -> RunResult:
    isolated_home: Path | None = None
    if ns.env_mode == "clean":
        isolated_home = Path(tempfile.mkdtemp(prefix="headless_exec_home_"))
        os.chmod(isolated_home, 0o700)

    lease_path: Path | None = None
    lease_fd: int | None = None
    sig_r: int | None = None
    sig_w: int | None = None
    old_handlers: dict[int, object] = {}
    old_wakeup_fd: int | None = None
    child: _ForkedChild | None = None
    out_fwd: AsyncForwarder | None = None
    err_fwd: AsyncForwarder | None = None
    start = time.monotonic()

    try:
        env = build_env(
            dict(os.environ),
            ns.env_mode,
            ns.allow_env,
            ns.set_env,
            clean_path=ns.clean_path,
            isolated_home=isolated_home,
        )
        cmd = list(ns.command)
        if os.sep not in cmd[0] and (not os.altsep or os.altsep not in cmd[0]):
            resolved = shutil.which(cmd[0], path=env.get("PATH", ""))
            if resolved is None:
                return RunResult(
                    "spawn_error",
                    127,
                    None,
                    None,
                    round(time.monotonic() - start, 4),
                    0.0,
                    [],
                    [],
                    error=f"Executable not found in resolved PATH: {cmd[0]}",
                )
            cmd[0] = resolved

        orig_ppid = os.getppid()
        lease_dir_p = Path(ns.lease_dir) if ns.lease_dir else None
        wall_deadline = start + ns.wall_timeout
        child, lease_path, lease_fd, spawn_err = _spawn_gated_child(
            cmd,
            env,
            not ns.no_parent_watch,
            lease_dir_p,
            wall_deadline,
        )
        if spawn_err is not None or child is None:
            abort_outcome, code, err_msg = spawn_err or ("spawn_error", 127, "Failed to start child")
            return RunResult(
                abort_outcome,
                code,
                None,
                None,
                round(time.monotonic() - start, 4),
                0.0,
                [],
                [],
                error=err_msg,
            )

        pgid = child.pid
        tail = TailBuffer(ns.tail_lines)
        sig_r, sig_w = os.pipe()
        os.set_blocking(sig_r, False)
        os.set_blocking(sig_w, False)
        old_wakeup_fd = signal.set_wakeup_fd(sig_w, warn_on_full_buffer=False)
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            old_handlers[sig] = signal.signal(sig, lambda _s, _f: None)

        assert child.stdout is not None and child.stderr is not None
        stdout_fd = child.stdout.fileno()  # type: ignore[attr-defined]
        stderr_fd = child.stderr.fileno()  # type: ignore[attr-defined]

        out_fwd = AsyncForwarder(sys.stdout.fileno())
        err_fwd = AsyncForwarder(sys.stderr.fileno())

        use_kqueue = hasattr(select, "kqueue") and hasattr(select, "KQ_FILTER_PROC")
        loop_fn = _run_kqueue_loop if use_kqueue else _run_selector_loop
        outcome, exit_code, idle_s, ps_rows = loop_fn(
            child, pgid, orig_ppid, sig_r, stdout_fd, stderr_fd, out_fwd, err_fwd, ns, tail, start
        )
        elapsed_s = round(time.monotonic() - start, 4)
        idle_clamped = round(max(0.0, idle_s), 4)

        if outcome != "completed":
            note_lines = [
                f"[headless-exec] outcome={outcome} pid={child.pid} pgid={pgid} "
                f"elapsed_s={elapsed_s} idle_s={idle_clamped} exit_code={exit_code}"
            ]
            for line in ps_rows[:10]:
                note_lines.append(f"[headless-exec] ps: {line}")
            err_fwd.enqueue(("\n".join(note_lines) + "\n").encode("utf-8", "replace"))

        wall_rem = max(0.0, (start + ns.wall_timeout) - time.monotonic())
        if outcome == "completed":
            out_drain = min(0.5, wall_rem)
            err_drain = min(0.5, wall_rem)
        else:
            out_drain = 0.0
            err_drain = 0.0 if err_fwd.has_pressure() else 0.05

        out_dropped, out_blocked = out_fwd.close(out_drain)
        err_dropped, err_blocked = err_fwd.close(err_drain)
        out_fwd = None
        err_fwd = None

        return RunResult(
            outcome=outcome,
            exit_code=exit_code,
            child_pid=child.pid,
            pgid=pgid,
            elapsed_s=elapsed_s,
            idle_s=idle_clamped,
            pgid_ps=ps_rows,
            tail_lines=tail.snapshot(),
            stdout_dropped_bytes=out_dropped,
            stderr_dropped_bytes=err_dropped,
            forwarder_blocked=out_blocked or err_blocked,
        )
    finally:
        if out_fwd is not None:
            out_fwd.close(0.0)
        if err_fwd is not None:
            err_fwd.close(0.0)
        if child is not None and child.poll() is None:
            killpg_with_grace(child.pid, ns.kill_grace, child)
        _release_lease(lease_path, lease_fd)
        if old_wakeup_fd is not None:
            signal.set_wakeup_fd(old_wakeup_fd)
        for sig, handler in old_handlers.items():
            signal.signal(sig, handler)
        _close_fds([sig_r, sig_w])
        if isolated_home is not None:
            shutil.rmtree(isolated_home, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    try:
        ns = parse_args(argv)
    except ValueError as exc:
        _safe_stderr_note(f"[headless-exec] argument error: {exc}")
        return 2

    if ns.reap_stale_leases:
        summary, rc = reap_stale_leases(Path(ns.lease_dir), ns.kill_grace)
        sys.stdout.write(json.dumps(summary, indent=2) + "\n")
        sys.stdout.flush()
        return rc

    try:
        result = run_headless(ns)
    except ValueError as exc:
        _safe_stderr_note(f"[headless-exec] argument error: {exc}")
        return 2

    if result.outcome == "spawn_error":
        _safe_stderr_note(
            f"[headless-exec] outcome={result.outcome} exit_code={result.exit_code}"
            + (f" error={result.error}" if result.error else "")
        )

    if ns.receipt:
        payload: dict[str, object] = {
            "schema_version": SCHEMA_VERSION,
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "command": ns.command,
            "env_mode": ns.env_mode,
            "outcome": result.outcome,
            "exit_code": result.exit_code,
            "pid": result.child_pid,
            "pgid": result.pgid,
            "elapsed_s": result.elapsed_s,
            "idle_s": result.idle_s,
            "diagnostics": {
                "pgid_ps": result.pgid_ps,
                "stdout_dropped_bytes": result.stdout_dropped_bytes,
                "stderr_dropped_bytes": result.stderr_dropped_bytes,
                **({"error": result.error} if result.error else {}),
            },
            "tail_lines": result.tail_lines,
        }
        write_atomic_json(Path(ns.receipt), payload)

    if result.forwarder_blocked:
        os._exit(result.exit_code)
    return result.exit_code


if __name__ == "__main__":
    sys.exit(main())
