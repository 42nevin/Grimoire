#!/usr/bin/env python3
"""Headless OS-level execution boundary for non-interactive batch commands.

Eliminates controlling-TTY leaks (/dev/tty -> ENXIO), interactive shell-shim
leaks, output-backpressure watchdog stalls, and silent PGID orphans.
"""

from __future__ import annotations

import argparse
import calendar
import collections
import contextlib
import ctypes
import errno
import fcntl
import json
import math
import os
import select
import selectors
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
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

SCHEMA_VERSION = 1

EXIT_IDLE_TIMEOUT = 124
EXIT_WALL_TIMEOUT = 125
EXIT_PARENT_DIED = 129

MAX_FORWARDER_QUEUE_BYTES = 512 * 1024
MAX_LEASE_READ_BYTES = 16 * 1024 * 1024
CENSUS_MEMBER_LIMIT = 256
STACK_BYTE_LIMIT = 256 * 1024
COMPLETED_DISPOSAL_CAP_S = 0.65
MAX_PROBE_MESSAGE_BYTES = 512 * 1024
CLEAN_DEFAULT_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"

_PROC_PIDLISTFDS = 1
_SIZEOF_PROC_FDINFO = 8  # struct proc_fdinfo { int32_t proc_fd; uint32_t proc_fdtype; }
_MAX_PROC_FD_BUFFER = 64 * 1024 * 1024
_UINT32_MAX = 0xFFFFFFFF
_LIBC_HANDLE: ctypes.CDLL | None = None
_LIBC_LOADED = False
_KQUEUE_PROC = getattr(select, "KQ_FILTER_PROC", None)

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


@dataclass
class _WriteTicket:
    generation: int
    lane: int
    chunk: bytes
    ack: tuple[int, bool] | None = None


class AsyncForwarder:
    """One dispatch arbiter per pipe sink; a kernel write never owns its lock."""

    def __init__(self, target_fd: int, max_bytes: int = MAX_FORWARDER_QUEUE_BYTES,
                 sink_info: os.stat_result | None = None) -> None:
        self._target_fd = target_fd
        self._max_bytes = max_bytes
        self._cond = threading.Condition()
        self._queue: collections.deque[tuple[int, bytes]] = collections.deque()
        self._queued_bytes = [0, 0]
        self._dropped_bytes = [0, 0]
        self._unresolved_bytes = [0, 0]
        self._inflight: _WriteTicket | None = None
        self._generation = 0
        self._closed = False
        self._broken = False
        self._priority_set = False
        try:
            sink_info = sink_info or os.fstat(target_fd)
        except OSError:
            self._broken = True
        self._sink_info = sink_info
        self._thread = threading.Thread(target=self._writer_loop, daemon=True)
        try:
            self._thread.start()
        except (OSError, RuntimeError):
            self._broken = True

    def enqueue(self, chunk: bytes, lane: int = 0) -> None:
        if not chunk:
            return
        with self._cond:
            if (self._closed or self._broken or self._priority_set
                    or (self._queued_bytes[lane] + len(chunk) > self._max_bytes)):
                self._dropped_bytes[lane] += len(chunk)
                return
            self._queue.append((lane, chunk))
            self._queued_bytes[lane] += len(chunk)
            self._cond.notify()

    def _discard_locked(self) -> None:
        self._generation += 1
        for lane in (0, 1):
            self._dropped_bytes[lane] += self._queued_bytes[lane]
            self._queued_bytes[lane] = 0
        self._queue.clear()

    def priority(self, chunk: bytes, lane: int = 0) -> None:
        with self._cond:
            self._priority_set = True
            self._discard_locked()
            if self._closed or self._broken:
                self._dropped_bytes[lane] += len(chunk)
            elif chunk:
                self._queue.append((lane, chunk))
                self._queued_bytes[lane] = len(chunk)
            self._cond.notify()

    def idle(self) -> bool:
        with self._cond:
            return not self._queue and self._inflight is None

    def seal(self, lane: int = 0) -> tuple[int, bool]:
        """One immutable accounting decision for bytes with no write acknowledgement."""
        with self._cond:
            self._discard_locked()
            ticket = self._inflight
            if ticket is not None:
                if ticket.ack is None:
                    self._unresolved_bytes[ticket.lane] += len(ticket.chunk)
                else:
                    self._dropped_bytes[ticket.lane] += len(ticket.chunk) - ticket.ack[0]
                self._inflight = None
            return self._dropped_bytes[lane], any(self._unresolved_bytes)

    def unresolved(self, lane: int = 0) -> int:
        with self._cond:
            return self._unresolved_bytes[lane]

    def _complete_write(self, ticket: _WriteTicket) -> None:
        count, broken = ticket.ack
        with self._cond:
            if self._inflight is ticket:
                self._inflight = None
                suffix = ticket.chunk[count:]
                if broken or ticket.generation != self._generation or self._closed:
                    self._dropped_bytes[ticket.lane] += len(suffix)
                elif suffix:
                    self._queue.appendleft((ticket.lane, suffix))
                    self._queued_bytes[ticket.lane] += len(suffix)
            if broken:
                self._broken = True
                self._discard_locked()

    def _writer_loop(self) -> None:
        target = self._target_fd
        owned = None
        borrowed_socket = None
        try:
            if (self._sink_info is not None and stat.S_ISSOCK(self._sink_info.st_mode)
                    and socket.getdefaulttimeout() is None and hasattr(socket, "MSG_DONTWAIT")):
                borrowed_socket = socket.socket(fileno=target)
            elif (sys.platform.startswith("linux") and self._sink_info is not None
                  and stat.S_ISFIFO(self._sink_info.st_mode)
                  and fcntl.fcntl(target, fcntl.F_GETFL) & os.O_ACCMODE == os.O_WRONLY):
                # Unlike Darwin's /dev/fd, Linux procfs opens a fresh OFD.
                try:
                    owned = os.open(f"/proc/self/fd/{target}", os.O_WRONLY | os.O_NONBLOCK | os.O_CLOEXEC)
                except OSError:
                    pass  # Missing procfs/no reader: preserve the original sink.
                if owned is not None:
                    target = owned
            self._write_chunks(target, borrowed_socket)
        except OSError:
            with self._cond:
                self._broken = True
                self._discard_locked()
        finally:
            if owned is not None:
                os.close(owned)
            if borrowed_socket is not None:
                borrowed_socket.detach()

    def _write_chunks(self, target: int, borrowed_socket: socket.socket | None) -> None:
        poller = select.poll()
        poller.register(target, select.POLLOUT)
        limit = min(512, select.PIPE_BUF)
        while True:
            with self._cond:
                while not self._queue and not self._closed and not self._broken:
                    self._cond.wait()
                if self._closed or self._broken:
                    return
            # POLLOUT is only a hint. Reacquire the arbiter before dispatch;
            # a waiting priority note beats everything still in userspace.
            if not poller.poll(5):
                continue
            with self._cond:
                if self._closed or self._broken or not self._queue:
                    continue
                lane, pending = self._queue.popleft()
                chunk, rest = pending[:limit], pending[limit:]
                if rest:
                    self._queue.appendleft((lane, rest))
                self._queued_bytes[lane] -= len(chunk)
                # This is the irrevocable dispatch; the lock never spans I/O.
                ticket = self._inflight = _WriteTicket(self._generation, lane, chunk)
            retry = broken = False
            try:
                count = os.write(target, chunk) if borrowed_socket is None else borrowed_socket.send(chunk, socket.MSG_DONTWAIT)
                retry = count == 0
            except (BlockingIOError, InterruptedError):
                count, retry = 0, True
            except OSError:
                count, broken = 0, True

            ticket.ack = (count, broken)
            self._complete_write(ticket)
            if retry:
                # A retry crosses the same arbiter; priority can discard it.
                poller.poll(5)

    def close(self, drain_timeout: float = 0.0, *, priority: bytes = b"", lane: int = 0) -> tuple[int, bool]:
        if priority:
            self.priority(priority, lane)
        deadline = time.monotonic() + drain_timeout
        while not self.idle() and (remaining := deadline - time.monotonic()) > 0:
            time.sleep(min(0.005, remaining))
        with self._cond:
            self._closed = True
            self._cond.notify()
        return self.seal(lane)


class _OutputLane:
    def __init__(self, writer: AsyncForwarder, lane: int):
        self.writer, self.lane = writer, lane

    def enqueue(self, chunk: bytes) -> None:
        self.writer.enqueue(chunk, self.lane)

    def priority(self, chunk: bytes) -> None:
        self.writer.priority(chunk, self.lane)

    def idle(self) -> bool:
        return self.writer.idle()

    def seal(self) -> tuple[int, bool]:
        return self.writer.seal(self.lane)

    def unresolved(self) -> int:
        return self.writer.unresolved(self.lane)

    def close(self) -> tuple[int, bool]:
        return self.writer.close(lane=self.lane)


def _new_forwarders(out_fd: int, err_fd: int) -> tuple[_OutputLane, _OutputLane]:
    try:
        out_info, err_info = os.fstat(out_fd), os.fstat(err_fd)
    except OSError:
        out_info = err_info = None
    err = AsyncForwarder(err_fd, sink_info=err_info)
    shared = (out_info is not None and stat.S_ISFIFO(out_info.st_mode)
              and (out_info.st_dev, out_info.st_ino) == (err_info.st_dev, err_info.st_ino))
    out = err if shared else AsyncForwarder(out_fd, sink_info=out_info)
    return _OutputLane(out, 0), _OutputLane(err, 1)


def _close_forwarders(stdout, stderr) -> tuple[tuple[int, bool], tuple[int, bool]]:
    if isinstance(stdout, _OutputLane) and isinstance(stderr, _OutputLane) and stdout.writer is stderr.writer:
        stderr.writer.close()
        return stdout.seal(), stderr.seal()
    return (stdout.close() if stdout is not None else (0, False),
            stderr.close() if stderr is not None else (0, False))


class _ForkedChild:
    """Minimal Popen-compatible handle around a pre-exec-gated os.fork() child."""

    def __init__(self, pid: int, stdout: object, stderr: object,
                 identity: tuple[int, int, int] | None = None) -> None:
        self.pid = pid
        self.stdout = stdout
        self.stderr = stderr
        self.returncode: int | None = None
        self.identity = identity
        self.launch_state = "gated"
        self.setup_pending = False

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

    def exited(self) -> bool:
        """Observe exit without releasing the PID/PGID ownership witness."""
        if self.returncode is not None:
            return True
        if hasattr(os, "waitid"):
            info = os.waitid(os.P_PID, self.pid, os.WEXITED | os.WNOWAIT | os.WNOHANG)
            return info is not None and info.si_pid == self.pid
        if _KQUEUE_PROC is not None:
            with contextlib.closing(select.kqueue()) as queue:
                event = select.kevent(self.pid, filter=_KQUEUE_PROC,
                                       flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                                       fflags=select.KQ_NOTE_EXIT)
                try:
                    return bool(queue.control([event], 1, 0))
                except ProcessLookupError:
                    return True
        return False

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
    stdout_unresolved_bytes: int = 0
    stderr_unresolved_bytes: int = 0
    forwarder_blocked: bool = False
    error: str | None = None
    forensics: dict[str, object] | None = None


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
    parser.add_argument("--forensics", choices=("auto", "off"), help="Pre-deadline evidence (HEADLESS_FORENSICS; default auto).")
    parser.add_argument("--forensic-budget", type=float, metavar="SECONDS",
                        help="Evidence budget, 0–5 s (HEADLESS_FORENSIC_BUDGET; default 2).")
    parser.add_argument("--forensic-dir", metavar="DIR",
                        help="Existing evidence base directory (HEADLESS_FORENSIC_DIR; default receipt parent or temp).")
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
    if not all(math.isfinite(value) and value > 0 for value in (ns.idle_timeout, ns.wall_timeout)):
        parser.error("--idle-timeout and --wall-timeout must be finite and > 0.")
    if not math.isfinite(ns.kill_grace) or ns.kill_grace < 0 or ns.tail_lines < 0:
        parser.error("--kill-grace must be finite; --kill-grace and --tail-lines must be >= 0.")
    if ns.forensics is None:
        ns.forensics = os.environ.get("HEADLESS_FORENSICS", "auto")
    if ns.forensics not in ("auto", "off"):
        parser.error("HEADLESS_FORENSICS must be auto or off.")
    if ns.forensic_budget is None:
        try:
            ns.forensic_budget = float(os.environ.get("HEADLESS_FORENSIC_BUDGET", "2"))
        except ValueError:
            parser.error("HEADLESS_FORENSIC_BUDGET must be a number.")
    if not math.isfinite(ns.forensic_budget) or not 0 <= ns.forensic_budget <= 5:
        parser.error("The forensic budget must be finite and in 0..5 seconds.")
    if ns.forensic_dir is None:
        ns.forensic_dir = os.environ.get("HEADLESS_FORENSIC_DIR")
    if ns.forensic_dir is not None and (not ns.forensic_dir or "\0" in ns.forensic_dir):
        parser.error("The forensic directory must be a non-empty path.")
    if ns.forensic_dir is None:
        if ns.receipt:
            ns.forensic_dir = Path(ns.receipt).parent
    if ns.forensic_dir is not None:
        ns.forensic_dir = _forensic_base(ns.forensic_dir)
    return ns


def _forensic_base(path: Path | str) -> Path:
    base = Path(os.path.abspath(path))
    if sys.platform == "darwin" and base.parts[1:2] in (("tmp",), ("var",)):
        return Path("/private") / base.relative_to("/")
    return base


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
        return True  # The kernel found the group; no blocking census in the signal path.


def _group_has_other_members(pgid: int) -> bool:
    if sys.platform == "darwin":
        query = getattr(_get_libc(), "proc_listpids", None)
        if query is not None:
            ids = (ctypes.c_int * 4096)()
            ctypes.set_errno(0)
            used = query(2, pgid, ids, ctypes.sizeof(ids))
            if used < 0 or (used == 0 and ctypes.get_errno()) or used >= ctypes.sizeof(ids):
                return True
            members = ids[:max(0, used) // ctypes.sizeof(ctypes.c_int)]
            return any(pid not in (0, pgid) for pid in members)
    elif sys.platform.startswith("linux"):
        for entry in os.listdir("/proc"):
            if not entry.isdigit() or int(entry) == pgid:
                continue
            try:
                with open(f"/proc/{entry}/stat", "rb") as stream:
                    fields = stream.read(8192).rsplit(b")", 1)[1].split()
                if int(fields[2]) == pgid:
                    return True
            except FileNotFoundError:
                # This member exited after listdir; a successor may be absent
                # from that snapshot. Don't use it to release the PGID pin.
                return True
        return False
    return True  # No proof of an empty group.


def killpg_with_grace(
    pgid: int, kill_grace: float, child: object | None = None, *,
    after_term: Callable[[], None] | None = None,
) -> None:
    if pgid <= 1:
        return
    owned_child = isinstance(child, _ForkedChild)
    if owned_child and child.returncode is not None:
        return  # A reaped PID is no longer a group authority.
    try:
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass
    deadline = time.monotonic() + kill_grace
    if after_term is not None:
        after_term()
    census = None
    gone = False
    while time.monotonic() < deadline:
        if owned_child and child.exited():
            if census is None:
                census = _BackgroundCall(lambda _: _group_has_other_members(pgid))
            if census.done.is_set() and census.value is False:
                gone = True
                break
        elif not owned_child and child is not None:
            child.poll()  # type: ignore[attr-defined]
        if not pgid_alive(pgid):
            gone = True
            break
        time.sleep(min(0.02, max(0.0, deadline - time.monotonic())))

    # Never re-probe and signal after observing absence. For workload groups
    # the leader remains unreaped through the last group-directed signal.
    if not gone and pgid_alive(pgid):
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


def _process_identity(pid: int) -> tuple[int, int, int] | None:
    """Return (PGID, UID, kernel birth token); ps lstart alone has one-second resolution."""
    if pid <= 1:
        return None
    if sys.platform == "darwin":
        # Darwin sys/proc_info.h: PROC_PIDTBSDINFO and struct proc_bsdinfo.
        info = struct.Struct("=12I16s32s5Ii2Q")
        buf = ctypes.create_string_buffer(info.size)
        query = getattr(_get_libc(), "proc_pidinfo", None)
        if query is not None and query(pid, 3, ctypes.c_uint64(0), buf, info.size) == info.size:
            fields = info.unpack(buf.raw)
            if fields[3] == pid and fields[-2]:
                return fields[15], fields[5], fields[-2] * 1_000_000 + fields[-1]
    elif sys.platform.startswith("linux"):
        try:
            with _directory_fd(Path(f"/proc/{pid}")) as fd:
                pst = os.open("stat", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
                with os.fdopen(pst, "rb") as stream:
                    fields = stream.read(8192).rsplit(b")", 1)[1].split()
                return int(fields[2]), os.fstat(fd).st_uid, int(fields[19])
        except (OSError, IndexError, ValueError):
            return None
    return None


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("probe budget exhausted")
    return remaining


def _members_before_census(pgid: int, uid: int, deadline: float) -> dict[int, tuple[int, int, int]]:
    """Only select a lifetime observed on both sides of the ps census."""
    if sys.platform == "darwin":
        query = getattr(_get_libc(), "proc_listpids", None)
        if query is None:
            return {}
        ids = (ctypes.c_int * 4096)()
        used = query(2, pgid, ids, ctypes.sizeof(ids))  # PROC_PGRP_ONLY
        candidates = iter(ids[:max(0, used) // ctypes.sizeof(ctypes.c_int)])
    elif sys.platform.startswith("linux"):
        candidates = (int(name) for name in os.listdir("/proc") if name.isdigit())
    else:
        return {}
    members = {}
    for pid in candidates:
        _remaining(deadline)
        identity = _process_identity(pid)
        if identity is not None and identity[:2] == (pgid, uid):
            members[pid] = identity
    return members


def _forensic_census(pgid: int, uid: int, deadline: float, candidates: Iterable[int] = ()) -> list[dict]:
    name_field = "ucomm" if sys.platform == "darwin" else "comm"
    ids = ",".join(map(str, candidates))
    proc = subprocess.run(
        ["/bin/ps", *(["-p", ids] if ids else ["-ax"]), "-o",
         f"pid=,ppid=,pgid=,uid=,lstart=,stat=,pcpu=,etime=,{name_field}="],
        capture_output=True, text=True, errors="replace", check=True,
        timeout=_remaining(deadline), env={"LC_ALL": "C", "TZ": "UTC"},
    )
    members = []
    for raw in proc.stdout.splitlines():
        fields = raw.split(None, 12)
        if len(fields) != 13:
            continue
        try:
            pid, ppid, group, owner = map(int, fields[:4])
            cpu = float(fields[10])
            epoch = _parse_lstart_epoch(" ".join(fields[4:9]))
        except ValueError:
            continue
        if group == pgid and owner == uid and epoch is not None and math.isfinite(cpu):
            members.append({
                "pid": pid, "ppid": ppid, "pgid": group, "uid": owner,
                "start_utc": datetime.fromtimestamp(epoch, timezone.utc).isoformat(),
                "state": fields[9], "cpu_pct": cpu, "elapsed": fields[11],
                "basename": os.path.basename(fields[12].strip())[:256],
            })
    return members


def _rank_live_members(members: list[dict], pgid: int) -> list[dict]:
    parents = {row["pid"]: row["ppid"] for row in members}

    def rank(row: dict) -> tuple[float, int, int]:
        pid = row["pid"]
        ancestor, depth, seen = pid, 0, {pid}
        while ancestor != pgid and (parent := parents.get(ancestor)) is not None and parent not in seen:
            depth += 1
            seen.add(parent)
            ancestor = parent
        return -row["cpu_pct"], -depth, pid

    return sorted((row for row in members if not row["state"].startswith(("Z", "X"))), key=rank)


@contextlib.contextmanager
def _directory_fd(path: Path):
    """Walk by directory handles so neither final nor ancestor symlinks are followed."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open("/", flags)
    try:
        for part in path.parts[1:]:
            child_fd = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child_fd
        yield fd
    finally:
        os.close(fd)


def _publish_evidence(fd: int, name: str, data: bytes, deadline: float, report: Callable[..., None]) -> None:
    _remaining(deadline)
    temp = "." + name
    out = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    with os.fdopen(out, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
        info = os.fstat(stream.fileno())
    _remaining(deadline)
    # A complete frame before the link lets the supervisor recover a published
    # file even if cancellation interrupts the link/acknowledgement boundary.
    report(prepared=[name, info.st_dev, info.st_ino, info.st_size])
    _remaining(deadline)
    # Publish atomically but never replace an existing name, even in the private run directory.
    os.link(temp, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
    os.unlink(temp, dir_fd=fd)


def _sample_stack(pid: int, deadline: float) -> tuple[bytes, bool]:
    if sys.platform.startswith("linux"):
        with open(f"/proc/{pid}/stack", "rb") as stack:
            data = stack.read(STACK_BYTE_LIMIT + 1)
        _remaining(deadline)
        return data[:STACK_BYTE_LIMIT], len(data) > STACK_BYTE_LIMIT
    if sys.platform != "darwin":
        raise FileNotFoundError("no platform sampler")

    duration = min(0.5, _remaining(deadline) / 2)
    proc = subprocess.Popen(
        ["/usr/bin/sample", str(pid), f"{duration:.4f}", "10", "-file", "/dev/stdout"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, close_fds=True,
    )
    output = bytearray()
    try:
        with selectors.DefaultSelector() as sel:
            assert proc.stdout is not None
            sel.register(proc.stdout, selectors.EVENT_READ)
            while len(output) <= STACK_BYTE_LIMIT:
                if not sel.select(_remaining(deadline)):
                    raise TimeoutError("sample exceeded probe budget")
                chunk = os.read(proc.stdout.fileno(), min(65536, STACK_BYTE_LIMIT + 1 - len(output)))
                if not chunk:
                    break
                output.extend(chunk)
            truncated = len(output) > STACK_BYTE_LIMIT
            if not truncated and proc.wait(timeout=_remaining(deadline)):
                raise OSError("sample failed")
    finally:
        if proc.returncode is None:
            proc.kill()
        if proc.stdout is not None:
            proc.stdout.close()
        # The helper's own watchdog will kill this entire group if reap stalls.
        proc.wait(timeout=max(0.001, deadline - time.monotonic()))
    # Drop tool headers, paths and binary images. Keep only the call graph.
    graph = output[:STACK_BYTE_LIMIT].partition(b"Call graph:\n")[2].split(b"\n\n", 1)[0]
    if truncated and graph and b"\n" in graph:
        graph = graph.rsplit(b"\n", 1)[0]
    return bytes(graph), truncated


def _collect_forensics(
    pgid: int, leader: tuple[int, int, int], fd: int, deadline: float, report: Callable[..., None],
) -> None:
    try:
        if _process_identity(pgid) != leader or leader[:2] != (pgid, os.geteuid()):
            report(reason="leader_identity_unverified")
            return
        identities = _members_before_census(pgid, leader[1], deadline)
        members = _forensic_census(pgid, leader[1], deadline, identities if sys.platform == "darwin" else ())
        if _process_identity(pgid) != leader or not any(row["pid"] == pgid for row in members):
            report(reason="leader_identity_changed")
            return
        ranked = _rank_live_members(members, pgid)
        target = ranked[0] if ranked else None
        # Keep the verified leader and the highest-ranked members when trimming the census.
        priority = {row["pid"]: i for i, row in enumerate(ranked)}
        rows = sorted(members, key=lambda row: (row["pid"] != pgid, priority.get(row["pid"], len(ranked))))
        rows = rows[:CENSUS_MEMBER_LIMIT]
        report(pgid_ps=[
            "{pid} {ppid} {pgid} {state} {elapsed} {basename}".format(**row) for row in rows
        ])
        _publish_evidence(
            fd, "tree.json", json.dumps({"members": rows, "truncated": len(members) > len(rows)}).encode(),
            deadline, report,
        )
        identity = identities.get(target["pid"]) if target is not None else None
        if target is None or identity is None or identity[:2] != leader[:2]:
            report(reason="sample_target_unavailable")
            return
        method = "darwin_sample" if sys.platform == "darwin" else "linux_proc_stack_kernel_only"
        report(method=method, observed_pid=target["pid"], observed_start_utc=target["start_utc"])
        if _process_identity(pgid) != leader or _process_identity(target["pid"]) != identity:
            report(reason="sample_target_unavailable")
            return
        try:
            stack, truncated = _sample_stack(target["pid"], deadline)
        except (subprocess.TimeoutExpired, TimeoutError):
            raise
        except (OSError, subprocess.CalledProcessError):
            report(reason="sample_unavailable")
            return
        if (not stack.strip() or _process_identity(target["pid"]) != identity
                or _process_identity(pgid) != leader):
            report(reason="sample_empty_or_target_changed")
            return
        truncated = truncated or len(stack) > STACK_BYTE_LIMIT
        _publish_evidence(fd, "stack.txt", stack[:STACK_BYTE_LIMIT], deadline, report)
        report(reason="stack_truncated" if truncated else "complete")
    except (subprocess.TimeoutExpired, TimeoutError):
        report(reason="probe_budget_elapsed")
    except (OSError, subprocess.CalledProcessError):
        report(reason="census_or_evidence_io_failed")


_EVIDENCE_FILES = {"tree.json": "tree_path", "stack.txt": "stack_path"}


def _evidence_stat(fd: int, name: str) -> tuple[int, int, int] | None:
    try:
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return None
    cap = STACK_BYTE_LIMIT if name == "stack.txt" else MAX_PROBE_MESSAGE_BYTES
    if (stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
            and info.st_uid == os.geteuid() and 0 < info.st_size <= cap):
        return info.st_dev, info.st_ino, info.st_size
    return None


def _reconcile_evidence(path: Path, fd: int, prepared: dict[str, tuple[int, int, int]]) -> dict[str, str]:
    if not prepared:
        return {}
    with _directory_fd(path) as current:
        original, observed = os.fstat(fd), os.fstat(current)
        if ((original.st_dev, original.st_ino) != (observed.st_dev, observed.st_ino)
                or observed.st_uid != os.geteuid() or stat.S_IMODE(observed.st_mode) != 0o700):
            raise OSError("evidence directory identity changed")
        return {
            _EVIDENCE_FILES[name]: str(path / name)
            for name, expected in prepared.items() if _evidence_stat(current, name) == expected
        }


def _dispose_forensic_files(base: int, path: Path, fd: int, retained: set[str]) -> None:
    for name in _EVIDENCE_FILES:
        for entry in (("." + name,) if name in retained else ("." + name, name)):
            try:
                os.unlink(entry, dir_fd=fd)
            except FileNotFoundError:
                continue
    if not retained:
        original = os.fstat(fd)
        observed = os.stat(path.name, dir_fd=base, follow_symlinks=False)
        if (original.st_dev, original.st_ino) != (observed.st_dev, observed.st_ino):
            raise OSError("evidence directory identity changed")
        os.rmdir(path.name, dir_fd=base)


def _forensic_worker_main(args: list[str]) -> int:
    pgid, group, uid, birth = map(int, args[:4])
    fd, deadline = int(args[4]), float(args[5])
    # The launcher can return after a cancellation. No collection until the
    # owner commits the start gate, and never start after an expired deadline.
    if os.read(0, 1) != b"G" or time.monotonic() >= deadline:
        return 0
    if select.select([0], [], [], 0)[0]:
        return 0  # Cancellation can also arrive while the start byte is buffered.
    os.set_inheritable(fd, False)
    os.umask(0o077)

    def enforce_lifetime() -> None:
        # EOF means the executor cancelled or died. The helper is still the
        # group leader here, including when the launcher cannot signal it.
        select.select([0], [], [], max(0.0, deadline - time.monotonic()))
        os.killpg(os.getpgrp(), signal.SIGKILL)

    lifetime = threading.Thread(target=enforce_lifetime, daemon=True)
    lifetime.start()

    def report(**update: object) -> None:
        print(json.dumps(update), flush=True)

    _collect_forensics(pgid, (group, uid, birth), fd, deadline, report)
    # Keep the leader pinned and alive until the supervisor signals the whole
    # group, including any sampler descendants whose direct parent has exited.
    report(collection_done=True)
    lifetime.join()
    return 0


class _ProbeProtocol:
    """Bounded private pipe protocol. Only prepared file identities can become locators."""

    def __init__(self) -> None:
        self.pending = bytearray()
        self.total = 0
        self.prepared: dict[str, tuple[int, int, int]] = {}
        self.details: dict = {}
        self.rows: list[str] = []
        self.collection_done = False

    def feed(self, chunk: bytes) -> None:
        self.total += len(chunk)
        if self.total > MAX_PROBE_MESSAGE_BYTES:
            raise ValueError("oversized evidence status")
        self.pending.extend(chunk)
        while (end := self.pending.find(b"\n")) >= 0:
            update = json.loads(self.pending[:end])
            del self.pending[:end + 1]
            if not isinstance(update, dict) or not update:
                raise ValueError("expected evidence object")
            if "collection_done" in update:
                if update != {"collection_done": True} or "reason" not in self.details:
                    raise ValueError("invalid collection completion")
                self.collection_done = True
                continue
            if "prepared" in update:
                prepared = update["prepared"]
                if (not isinstance(prepared, list) or len(prepared) != 4
                        or not isinstance(prepared[0], str) or prepared[0] not in _EVIDENCE_FILES
                        or not all(type(n) is int and n >= 0 for n in prepared[1:])):
                    raise ValueError("invalid file identity")
                self.prepared[prepared[0]] = tuple(prepared[1:])
            if "pgid_ps" in update:
                rows = update["pgid_ps"]
                if (not isinstance(rows, list) or len(rows) > CENSUS_MEMBER_LIMIT
                        or not all(isinstance(row, str) for row in rows)):
                    raise ValueError("invalid census rows")
                self.rows = rows
            for name, kind in (("reason", str), ("method", str), ("observed_pid", int), ("observed_start_utc", str)):
                if name in update:
                    if type(update[name]) is not kind:
                        raise ValueError("invalid evidence metadata")
                    self.details[name] = update[name]


def _reap_probe(proc: subprocess.Popen, *, cancel: bool, disconnect: Callable[[], None]) -> tuple[int | None, str | None]:
    """Signal only before reaping the leader; normal EOF gets a bounded wait first."""
    if not cancel:
        try:
            return proc.wait(timeout=0.01), None
        except subprocess.TimeoutExpired:
            cancel = True
    warning = None
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass  # exited, now reap below
    except PermissionError:
        # Darwin can deny a group signal on a zombie; stdin closure also
        # triggers self-cancellation if the genuine leader is still running.
        warning = "probe_group_signal_denied"
    except OSError:
        warning = "probe_group_signal_failed"
    disconnect()
    try:
        code = proc.wait(timeout=0.02)
        return code, warning if code != 0 and warning else None
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
            return proc.wait(timeout=0.02), warning
        except (OSError, subprocess.TimeoutExpired):
            return None, warning or "probe_reap_pending"


class _ForensicProbe:
    """Own the helper and speculative files off the watchdog's signal path."""

    def __init__(self, pgid: int, identity: tuple[int, int, int], path: Path | None, now: float, deadline: float):
        self.finished = threading.Event()
        self._lock = threading.Lock()
        self.keep = False
        self.abandoned = False
        self.snapshot: tuple[dict, list[str]] | None = None
        self.started = now
        self.collected_ms: int | None = None
        self.control: socket.socket | None = None
        self.control_warning: str | None = None
        self.thread = threading.Thread(
            target=self._run, args=(pgid, identity, path, deadline), daemon=True,
        )
        self.thread.start()

    def stop(self, keep: bool) -> None:
        self.keep = keep
        self.finished.set()
        self._disconnect()

    def _disconnect(self) -> None:
        # Kernel shutdown revokes future writes even if the launcher has
        # already passed its Event check. No launcher lock or join is needed.
        control = self.control
        if control is not None:
            try:
                control.shutdown(socket.SHUT_WR)
            except OSError as exc:
                if exc.errno not in (errno.EBADF, errno.ENOTCONN, errno.EPIPE):
                    self.control_warning = "probe_control_shutdown_failed"

    def result(self) -> tuple[dict, list[str]]:
        with self._lock:
            if self.snapshot is not None:
                return self.snapshot
            if not self.thread.is_alive():
                return {"status": "unavailable", "reason": "probe_cancelled", "elapsed_ms": self.elapsed_ms()}, []
            self.abandoned = True
        return {
            "status": "timed_out",
            "reason": "probe_settlement_pending",
            "cleanup": "cleanup_pending",
            "elapsed_ms": self.elapsed_ms(),
        }, []

    def elapsed_ms(self) -> int:
        return int(max(0.0, time.monotonic() - self.started) * 1000)

    def _receive(self, pgid: int, identity: tuple[int, int, int], fd: int, deadline: float, protocol: _ProbeProtocol):
        with contextlib.ExitStack() as sockets:
            control, peer = socket.socketpair()
            sockets.enter_context(control)
            sockets.enter_context(peer)
            control.setblocking(False)
            self.control = control
            try:
                if self.finished.is_set():
                    return "probe_budget_elapsed", None
                proc = subprocess.Popen(
                    [sys.executable, "-I", "-S", __file__, "--_forensic-worker", str(pgid),
                     *map(str, identity), str(fd), str(deadline)],
                    start_new_session=True, close_fds=True, pass_fds=(fd,),
                    stdin=peer, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env={},
                )
                peer.close()
                return self._exchange(proc, control, deadline, protocol)
            finally:
                self.control = None

    def _exchange(self, proc: subprocess.Popen, control: socket.socket, deadline: float, protocol: _ProbeProtocol):
        assert proc.stdout is not None
        reason = None
        cleanup = None
        eof = False
        try:
            if self.finished.is_set() or time.monotonic() >= deadline:
                reason = "probe_budget_elapsed"
            else:
                os.set_blocking(proc.stdout.fileno(), False)
                with selectors.DefaultSelector() as sel:
                    sel.register(proc.stdout, selectors.EVENT_READ)
                    if not self.abandoned and not self.finished.is_set() and time.monotonic() < deadline:
                        try:
                            os.write(control.fileno(), b"G")
                        except BrokenPipeError:
                            pass  # Shutdown or early worker exit; classify by EOF and wait below.
                    while not self.finished.is_set() and time.monotonic() < deadline:
                        if not sel.select(min(0.01, max(0.0, deadline - time.monotonic()))):
                            continue
                        if self.finished.is_set() or time.monotonic() >= deadline:
                            break
                        chunk = os.read(proc.stdout.fileno(), 65536)
                        if not chunk:
                            eof = True
                            break
                        protocol.feed(chunk)
                        if protocol.collection_done:
                            break
                if not eof and not protocol.collection_done:
                    reason = "probe_budget_elapsed"
        except (ValueError, RecursionError):
            reason = "probe_protocol_error"
        except OSError:
            reason = "probe_pipe_or_selector_failed"
        finally:
            try:
                code, cleanup = _reap_probe(proc, cancel=not eof, disconnect=self._disconnect)
                if not eof and reason == "probe_budget_elapsed":
                    # No producer remains (or the pipe is nonblocking). Recover
                    # only complete frames within the fixed protocol byte cap.
                    os.set_blocking(proc.stdout.fileno(), False)
                    while protocol.total <= MAX_PROBE_MESSAGE_BYTES:
                        try:
                            chunk = os.read(proc.stdout.fileno(), 65536)
                        except BlockingIOError:
                            break
                        if not chunk:
                            break
                        protocol.feed(chunk)
            except (ValueError, RecursionError):
                reason = "probe_protocol_error"
            finally:
                proc.stdout.close()
        if (protocol.collection_done and code in (0, -signal.SIGKILL) and not protocol.pending
                and reason in (None, "probe_budget_elapsed")):
            reason = None
        elif eof:
            if protocol.pending:
                reason = "probe_protocol_truncated"
            elif code != 0:
                if code == -signal.SIGKILL and time.monotonic() >= deadline:
                    reason = "probe_budget_elapsed"
                else:
                    reason = f"probe_worker_exit:{code}" if code is not None else "probe_reap_pending"
            elif "reason" not in protocol.details:
                reason = "probe_protocol_incomplete"
        elif code == 0 and reason == "probe_budget_elapsed" and "reason" in protocol.details and not protocol.pending:
            reason = None  # The final frame was already queued before cancellation.
        return reason, cleanup or self.control_warning

    def _run(self, pgid: int, identity: tuple[int, int, int], path: Path | None, deadline: float) -> None:
        protocol = _ProbeProtocol()
        reason = None
        cleanup = None
        try:
            if self.finished.is_set():
                return
            if path is None:
                path = _forensic_base(tempfile.gettempdir()) / ("headless-forensics-" + uuid.uuid4().hex)
            with _directory_fd(path.parent) as base:
                _remaining(deadline)
                if self.finished.is_set():
                    return
                os.mkdir(path.name, 0o700, dir_fd=base)
                try:
                    reserved = os.stat(path.name, dir_fd=base, follow_symlinks=False)
                    fd = os.open(path.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=base)
                except OSError:
                    cleanup = "owner_cleanup_needed"
                    raise
                try:
                    info = os.fstat(fd)
                    if (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700
                            or (info.st_dev, info.st_ino) != (reserved.st_dev, reserved.st_ino)):
                        raise OSError("new evidence directory is not private")
                except OSError:
                    os.close(fd)
                    try:
                        current = os.stat(path.name, dir_fd=base, follow_symlinks=False)
                        if (reserved.st_uid != os.geteuid()
                                or (current.st_dev, current.st_ino) != (reserved.st_dev, reserved.st_ino)):
                            raise OSError("evidence directory identity changed")
                        os.rmdir(path.name, dir_fd=base)
                    except OSError:
                        cleanup = "owner_cleanup_needed"
                    raise
                try:
                    if not self.finished.is_set():
                        _remaining(deadline)
                        reason, cleanup = self._receive(pgid, identity, fd, deadline, protocol)
                except TimeoutError:
                    reason = "probe_budget_elapsed"
                except OSError:
                    reason = "probe_launch_or_io_failed"
                finally:
                    self.collected_ms = self.elapsed_ms()
                    self.finished.wait()
                    try:
                        files = _reconcile_evidence(path, fd, protocol.prepared) if self.keep else {}
                    except OSError:
                        files = {}
                        reason = "evidence_identity_or_io_failed"
                    retained = {Path(value).name for value in files.values()}
                    try:
                        _dispose_forensic_files(base, path, fd, retained)
                    except OSError:
                        cleanup = "owner_cleanup_needed"
                    finally:
                        if retained:
                            try:
                                files = _reconcile_evidence(path, fd, protocol.prepared)
                            except OSError:
                                reason = "evidence_identity_or_io_failed"
                                files = {}
                        discard = not files
                        with self._lock:
                            discard = discard or self.abandoned or not self.keep
                            if not self.abandoned:
                                self._snapshot(protocol, reason, cleanup, files if not discard else {})
                        try:
                            if discard and retained:
                                _dispose_forensic_files(base, path, fd, set())
                        except OSError:
                            with self._lock:
                                if self.snapshot is not None:
                                    self.snapshot[0]["cleanup"] = "owner_cleanup_needed"
                        finally:
                            os.close(fd)
        except (OSError, TimeoutError) as exc:
            with self._lock:
                if not self.abandoned:
                    self._snapshot(
                        protocol, "probe_budget_elapsed" if isinstance(exc, TimeoutError) else "evidence_directory_unavailable",
                        cleanup, {},
                    )

    def _snapshot(self, protocol: _ProbeProtocol, reason: str | None, cleanup: str | None, files: dict) -> None:
        outcome = reason or protocol.details.get("reason", "probe_cancelled")
        if outcome == "complete" and len(files) != 2:
            outcome = "evidence_missing_or_changed"
        status = "partial" if files else "timed_out" if outcome == "probe_budget_elapsed" else "unavailable"
        if len(files) == 2 and outcome == "complete":
            status = "captured"
        elapsed = self.collected_ms if self.collected_ms is not None else self.elapsed_ms()
        evidence = {**protocol.details, **files, "status": status, "reason": outcome, "elapsed_ms": elapsed}
        if cleanup:
            evidence["cleanup"] = cleanup
        self.snapshot = evidence, protocol.rows


class _Forensics:
    def __init__(self, ns: argparse.Namespace, child: _ForkedChild):
        self.budget = ns.forensic_budget if ns.forensics == "auto" else 0.0
        self.base = ns.forensic_dir
        self.child = child
        self.probe: _ForensicProbe | None = None
        self.kind: str | None = None
        self.next_launch = 0.0
        self.launch_failed: str | None = None
        self.discard_cleanup: str | None = None

    def activity(self) -> None:
        if self.probe is not None and self.kind == "idle_timeout":
            self.probe.stop(False)
            self.kind = None
        if self.launch_failed == "idle_timeout":
            self.launch_failed = None

    def next_wake(self, now: float, idle_deadline: float, wall_deadline: float, ns: argparse.Namespace) -> float:
        if not self.budget or self.child.identity is None:
            return math.inf
        if self.probe is not None:
            if self.kind is not None:
                return math.inf
            if self.probe.thread.is_alive():
                return 0.01
            evidence, _ = self.probe.result()
            if "cleanup" in evidence:
                self.discard_cleanup = "owner_cleanup_needed"
            self.probe = None
        wall_first = wall_deadline <= idle_deadline
        expiry = wall_deadline if wall_first else idle_deadline
        interval = ns.wall_timeout if wall_first else ns.idle_timeout
        launch = max(self.next_launch, expiry - min(self.budget, interval / 2))
        if launch <= now < expiry:
            self.next_launch = now + self.budget
            kind = "wall_timeout" if wall_first else "idle_timeout"
            try:
                self.probe = _ForensicProbe(
                    self.child.pid, self.child.identity,
                    self.base / ("headless-forensics-" + uuid.uuid4().hex) if self.base is not None else None,
                    now, min(expiry, now + self.budget),
                )
            except (OSError, RuntimeError):
                self.launch_failed = kind
                return max(0.0, self.next_launch - now)
            self.kind = kind
            return math.inf
        return max(0.0, launch - now)

    def stop(self, outcome: str) -> None:
        if self.probe is not None:
            self.probe.stop(self.kind == outcome)

    def settled(self) -> bool:
        return self.probe is None or not self.probe.thread.is_alive()

    def result(self, outcome: str) -> tuple[dict, list[str]]:
        cleanup = self.discard_cleanup
        if self.probe is not None:
            evidence, rows = self.probe.result()
            cleanup = cleanup or evidence.get("cleanup")
            if self.kind == outcome:
                return {**evidence, **({"cleanup": cleanup} if cleanup else {})}, rows
        if cleanup:
            return {"status": "unavailable", "reason": "discarded_probe", "elapsed_ms": 0, "cleanup": cleanup}, []
        if not self.budget:
            status, reason = "disabled", "forensics_off_or_zero_budget"
        elif outcome not in ("idle_timeout", "wall_timeout"):
            status, reason = "unavailable", "not_a_workload_timeout"
        elif self.child.identity is None:
            status, reason = "unavailable", "leader_identity_unverified"
        elif self.launch_failed == outcome:
            status, reason = "unavailable", "probe_launcher_unavailable"
        else:
            status, reason = "unavailable", "no_current_pre_deadline_probe"
        return {"status": status, "reason": reason, "elapsed_ms": 0}, []


class _BackgroundCall:
    """A cancellable owner for optional blocking operations."""

    def __init__(self, call: Callable, dispose: Callable | None = None):
        self.done = threading.Event()
        self.cancelled = threading.Event()
        self.lock = threading.Lock()
        self.value = None
        self.error: Exception | None = None
        self.dispose = dispose

        def run():
            try:
                value = call(self)
                with self.lock:
                    cancelled = self.cancelled.is_set()
                    if not cancelled:
                        self.value = value
                        self.done.set()
                if cancelled and self.dispose is not None:
                    self.dispose(value)
            except Exception as exc:
                self.error = exc
            finally:
                self.done.set()

        try:
            threading.Thread(target=run, daemon=True).start()
        except (OSError, RuntimeError) as exc:
            self.error = exc
            self.done.set()

    def cancel(self) -> None:
        with self.lock:
            self.cancelled.set()
            value, self.value = self.value, None
        if value is not None and self.dispose is not None:
            _BackgroundCall(lambda _: self.dispose(value))

    def check(self) -> None:
        if self.cancelled.is_set():
            raise TimeoutError("optional I/O cancelled")


class _ReceiptOwner:
    """Same-directory private publication with one cancellable commit owner."""

    def __init__(self, path: Path, payload: dict[str, object]):
        self.path = path
        if not path.name or path.name == "..":
            raise ValueError("receipt destination must name a regular file")
        self.temp = path.with_name(f".{path.name}.tmp.{uuid.uuid4().hex}")
        self.owned = threading.Event()
        self.commit_lock = threading.Lock()
        self.commit_fds: tuple[int, int] | None = None
        self.job = _BackgroundCall(lambda job: self._write(job, payload))

    def _remove_temp(self) -> None:
        if self.owned.is_set():
            try:
                os.unlink(self.temp)
            except FileNotFoundError:
                return

    def cancel(self) -> _BackgroundCall:
        with self.commit_lock:
            self.job.cancelled.set()
            if self.commit_fds is not None:
                directory, revoked = self.commit_fds
                # Revoke the directory capability in the kernel. Its number
                # stays reserved as a non-directory until the worker exits.
                os.dup2(revoked, directory, inheritable=False)
        return _BackgroundCall(lambda _: self._remove_temp())

    def _commit(self, job: _BackgroundCall) -> None:
        base = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
        directory = revoked = pipe_writer = None
        try:
            directory = os.dup(base)
            revoked, pipe_writer = os.pipe()
            with self.commit_lock:
                if job.cancelled.is_set():
                    raise TimeoutError("receipt publication cancelled")
                self.commit_fds = (directory, revoked)
            try:
                job.check()
                # If cancellation won before this syscall, renameat now sees
                # a pipe instead of a directory. No check/rename gap can
                # publish; a syscall that resolved the old FD may finish.
                os.replace(self.temp.name, self.path.name, src_dir_fd=directory, dst_dir_fd=directory)
            finally:
                with self.commit_lock:
                    self.commit_fds = None
        finally:
            # The base ref also ensures dup2 cannot do a final directory close.
            _close_fds([directory, revoked, pipe_writer, base])

    def _write(self, job: _BackgroundCall, payload: dict[str, object]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            existing = self.path.lstat()
        except FileNotFoundError:
            mode = 0o600
        else:
            if not stat.S_ISREG(existing.st_mode):
                raise OSError("receipt destination is not a regular file")
            mode = stat.S_IMODE(existing.st_mode) & 0o600
        job.check()
        fd = os.open(self.temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
        self.owned.set()
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2)
                fh.write("\n")
                fh.flush()
                job.check()
                os.fsync(fh.fileno())
            self._commit(job)
        finally:
            self._remove_temp()


def _signal_byte(fd: int) -> int | None:
    try:
        got = os.read(fd, 1)
    except BlockingIOError:
        return None
    return got[0] if got else None


class _TeardownClock:
    """One absolute cutoff for the optional phases after workload settlement."""

    def __init__(self, outcome: str, started: bool, t: float, wall_deadline: float, sig_r: int):
        optional = (min(COMPLETED_DISPOSAL_CAP_S, max(0.0, wall_deadline - t))
                    if outcome == "completed" else 0.05 if started else 0.0)
        self.stop = t + optional
        self.ordinary_end = t + (0.5 if outcome == "completed" else 0.0)
        self.sig_r = sig_r
        self.signals = 0

    @property
    def deadline(self) -> float:
        return self.stop + 0.100

    def observe(self) -> None:
        if _signal_byte(self.sig_r) is not None:
            self.signals += 1
            self.stop = min(self.stop, time.monotonic())

    def wait(self, ready: Callable[[], bool], until: Callable[[], float], *, interrupt: bool = False) -> None:
        signals = self.signals
        while True:
            self.observe()
            now = time.monotonic()
            if ready() or (interrupt and signals != self.signals) or (remaining := until() - now) <= 0:
                return
            time.sleep(min(0.005, remaining))


def _lease_can_unlink(pgid: int | None) -> bool:
    if pgid is None:
        return False
    try:
        return not pgid_alive(pgid)
    except OSError:
        return False


def _unlink_owned_lease(path: Path, fd: int) -> None:
    old = os.fstat(fd)
    try:
        current = path.lstat()
    except FileNotFoundError:
        return
    if (old.st_dev, old.st_ino) != (current.st_dev, current.st_ino):
        raise OSError("lease identity changed")
    os.unlink(path)


def _receipt_payload(ns: argparse.Namespace, result: RunResult) -> dict[str, object]:
    return {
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
            "forensics": result.forensics,
            "stdout_dropped_bytes": result.stdout_dropped_bytes,
            "stderr_dropped_bytes": result.stderr_dropped_bytes,
            "stdout_unresolved_bytes": result.stdout_unresolved_bytes,
            "stderr_unresolved_bytes": result.stderr_unresolved_bytes,
            **({"error": result.error} if result.error else {}),
        },
        "tail_lines": result.tail_lines,
    }


def _priority_note(result: RunResult) -> bytes:
    lines = []
    if result.outcome != "completed":
        lines.append(
            f"[headless-exec] outcome={result.outcome} pid={result.child_pid} pgid={result.pgid} "
            f"elapsed_s={result.elapsed_s} idle_s={result.idle_s} exit_code={result.exit_code}"
            + (f" error={result.error}" if result.error else "")
        )
        evidence = result.forensics or {}
        paths = " ".join(f"{key}={json.dumps(evidence[key])}" for key in ("tree_path", "stack_path") if key in evidence)
        lines.append(f"[headless-exec] forensics={evidence['status']} reason={evidence['reason']}"
                     + (" " + paths if paths else ""))
        lines.extend(f"[headless-exec] ps: {row}" for row in result.pgid_ps[:10])
    if result.forensics and "cleanup" in result.forensics:
        lines.append(f"[headless-exec] forensics cleanup={result.forensics['cleanup']}")
    return ("\n".join(lines) + "\n").encode("utf-8", "replace") if lines else b""


def _finalize(
    ns: argparse.Namespace, result: RunResult, clock: _TeardownClock, stdout: AsyncForwarder,
    stderr: AsyncForwarder, forensics: _Forensics | None, isolated_home: Path | None,
    lease_path: Path | None, lease_fd: int | None, owned_pgid: int | None,
) -> None:
    jobs = []
    if isolated_home is not None:
        jobs.append(_BackgroundCall(lambda _: shutil.rmtree(isolated_home)))
    if lease_path is not None and lease_fd is not None and _lease_can_unlink(owned_pgid):
        jobs.append(_BackgroundCall(lambda _: _unlink_owned_lease(lease_path, lease_fd)))
    elif lease_path is not None:
        result.forensics = {**(result.forensics or {}), "cleanup": "owner_cleanup_needed"}
    if forensics is not None:
        forensics.stop(result.outcome)

    def disposal_done() -> bool:
        return all(job.done.is_set() for job in jobs) and (forensics is None or forensics.settled())

    if result.outcome == "completed":
        clock.wait(lambda: stdout.idle() and stderr.idle(), lambda: min(clock.stop, clock.ordinary_end))
    stdout.priority(b"")
    stderr.priority(b"")
    clock.wait(disposal_done, lambda: clock.stop)
    if forensics is not None:
        evidence, result.pgid_ps = forensics.result(result.outcome)
        result.forensics = {**(result.forensics or {}), **evidence}
    previous_cleanup = result.forensics.get("cleanup")

    def reflect_job_cleanup() -> None:
        if any(job.error is not None for job in jobs):
            result.forensics["cleanup"] = "owner_cleanup_needed"
        elif any(not job.done.is_set() for job in jobs):
            result.forensics.setdefault("cleanup", "cleanup_pending")
        elif previous_cleanup is None:
            result.forensics.pop("cleanup", None)

    reflect_job_cleanup()
    _close_fds([lease_fd])
    note = _priority_note(result)
    if note:
        stderr.priority(note)
        clock.wait(stderr.idle, lambda: clock.stop + 0.05)
    if (result.child_pid is None and isolated_home is not None
            and result.forensics.get("cleanup") == "cleanup_pending"):
        # The latched failure and pending warning already had priority. If the
        # HOME worker reports a failure now, update both reporters without
        # extending the original priority window.
        clock.wait(disposal_done, lambda: clock.stop + 0.010)
        reflect_job_cleanup()
        if result.forensics.get("cleanup") == "owner_cleanup_needed":
            stderr.priority(b"[headless-exec] forensics cleanup=owner_cleanup_needed\n")
            clock.wait(stderr.idle, lambda: clock.stop + 0.05)
    result.stdout_dropped_bytes, _ = stdout.seal()
    result.stderr_dropped_bytes, _ = stderr.seal()
    result.stdout_unresolved_bytes = stdout.unresolved()
    result.stderr_unresolved_bytes = stderr.unresolved()

    if ns.receipt:
        try:
            owner = _ReceiptOwner(Path(ns.receipt), _receipt_payload(ns, result))
        except (OSError, ValueError):
            owner = None
        if owner is not None:
            clock.wait(owner.job.done.is_set, lambda: clock.deadline - 0.010, interrupt=True)
        if owner is None or not owner.job.done.is_set() or owner.job.error is not None:
            cleanup = owner.cancel() if owner is not None else None
            warning = (b"[headless-exec] timeout receipt could not be written (receipt unavailable)\n"
                       if result.outcome in ("idle_timeout", "wall_timeout")
                       else b"[headless-exec] receipt could not be written (receipt unavailable)\n")
            if cleanup is not None and (not cleanup.done.is_set() or cleanup.error is not None):
                warning += b"[headless-exec] receipt temporary-file cleanup may be pending\n"
            stderr.priority(warning)
            clock.wait(lambda: stderr.idle() and (cleanup is None or cleanup.done.is_set()), lambda: clock.deadline)

    (result.stdout_dropped_bytes, out_blocked), (result.stderr_dropped_bytes, err_blocked) = _close_forwarders(stdout, stderr)
    result.forwarder_blocked = err_blocked or out_blocked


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
    forensics: _Forensics,
) -> tuple[str, int, float]:
    killpg_with_grace(pgid, kill_grace, child, after_term=lambda: forensics.stop(outcome))
    return outcome, exit_code, idle_s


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
    forensics: _Forensics,
) -> tuple[str, int, float]:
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
            if parent_dead or (not ns.no_parent_watch and orig_ppid > 1 and os.getppid() != orig_ppid):
                return _abort_pgid(child, pgid, ns.kill_grace, "parent_died", EXIT_PARENT_DIED, time.monotonic() - last_activity, forensics)

            now = time.monotonic()
            wall_rem = wall_deadline - now
            if wall_rem <= 0:
                return _abort_pgid(child, pgid, ns.kill_grace, "wall_timeout", EXIT_WALL_TIMEOUT, now - last_activity, forensics)

            if child_exited or child.exited():
                _drain_after_child_exit_kqueue(kq, open_pipes, tail, wall_deadline)
                if time.monotonic() >= wall_deadline:
                    return _abort_pgid(child, pgid, ns.kill_grace, "wall_timeout", EXIT_WALL_TIMEOUT, time.monotonic() - last_activity, forensics)
                for fd, (_, _, stream_obj) in list(open_pipes.items()):
                    _close_stream(stream_obj)
                    open_pipes.pop(fd, None)
                if pgid_alive(pgid):
                    killpg_with_grace(pgid, ns.kill_grace, child)
                rc = child.wait(timeout=1.0)
                return "completed", normalize_child_exit(rc), time.monotonic() - last_activity

            idle_deadline = last_activity + ns.idle_timeout
            idle_rem = idle_deadline - now
            if idle_rem <= 0:
                return _abort_pgid(child, pgid, ns.kill_grace, "idle_timeout", EXIT_IDLE_TIMEOUT, now - last_activity, forensics)

            probe_rem = forensics.next_wake(now, idle_deadline, wall_deadline, ns)
            wait = max(0.0, min(wall_deadline, idle_deadline, now + probe_rem) - time.monotonic())
            events = kq.control(None, 8, wait)
            for ev in events:
                if ev.ident == sig_r and ev.filter == select.KQ_FILTER_READ:
                    sig_bytes = os.read(sig_r, 64)
                    sig_num = sig_bytes[0] if sig_bytes else signal.SIGTERM
                    return _abort_pgid(child, pgid, ns.kill_grace, "signal_terminated", 128 + sig_num, time.monotonic() - last_activity, forensics)

                if ev.ident == orig_ppid and ev.filter == select.KQ_FILTER_PROC:
                    parent_dead = True

                if ev.ident == child.pid and ev.filter == select.KQ_FILTER_PROC:
                    child_exited = True

                if time.monotonic() >= min(wall_deadline, last_activity + ns.idle_timeout):
                    break

                if ev.filter == select.KQ_FILTER_READ and ev.ident in open_pipes:
                    fd = int(ev.ident)
                    sname, forwarder, stream_obj = open_pipes[fd]
                    got, eof = _drain_fd_nonblocking(
                        fd, sname, forwarder, tail, wall_deadline=min(wall_deadline, last_activity + ns.idle_timeout),
                    )
                    if got:
                        last_activity = time.monotonic()
                        forensics.activity()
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
    forensics: _Forensics,
) -> tuple[str, int, float]:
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
                return _abort_pgid(child, pgid, ns.kill_grace, "parent_died", EXIT_PARENT_DIED, time.monotonic() - last_activity, forensics)

            now = time.monotonic()
            wall_rem = wall_deadline - now
            if wall_rem <= 0:
                return _abort_pgid(child, pgid, ns.kill_grace, "wall_timeout", EXIT_WALL_TIMEOUT, now - last_activity, forensics)

            if child.exited():
                for fd, (sname, forwarder, stream_obj) in list(open_pipes.items()):
                    _drain_fd_nonblocking(fd, sname, forwarder, tail, wall_deadline=wall_deadline)
                    sel.unregister(fd)
                    _close_stream(stream_obj)
                    open_pipes.pop(fd, None)
                if time.monotonic() >= wall_deadline:
                    return _abort_pgid(child, pgid, ns.kill_grace, "wall_timeout", EXIT_WALL_TIMEOUT, time.monotonic() - last_activity, forensics)
                if pgid_alive(pgid):
                    killpg_with_grace(pgid, ns.kill_grace, child)
                rc = child.wait(timeout=1.0)
                return "completed", normalize_child_exit(rc), time.monotonic() - last_activity

            idle_deadline = last_activity + ns.idle_timeout
            idle_rem = idle_deadline - now
            if idle_rem <= 0:
                return _abort_pgid(child, pgid, ns.kill_grace, "idle_timeout", EXIT_IDLE_TIMEOUT, now - last_activity, forensics)

            probe_rem = forensics.next_wake(now, idle_deadline, wall_deadline, ns)
            wait = max(0.0, min(now + 0.1, wall_deadline, idle_deadline, now + probe_rem) - time.monotonic())
            for key, _ in sel.select(wait):
                if key.data == "signal":
                    sig_bytes = os.read(sig_r, 64)
                    sig_num = sig_bytes[0] if sig_bytes else signal.SIGTERM
                    return _abort_pgid(child, pgid, ns.kill_grace, "signal_terminated", 128 + sig_num, time.monotonic() - last_activity, forensics)

                if time.monotonic() >= min(wall_deadline, last_activity + ns.idle_timeout):
                    break

                fd = key.fd
                if fd in open_pipes:
                    sname, forwarder, stream_obj = open_pipes[fd]
                    got, eof = _drain_fd_nonblocking(
                        fd, sname, forwarder, tail, wall_deadline=min(wall_deadline, last_activity + ns.idle_timeout),
                    )
                    if got:
                        last_activity = time.monotonic()
                        forensics.activity()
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


def _wait_launch_pipe(fd: int, sig_r: int, deadline: float) -> tuple[bytes, tuple[str, int, str] | None]:
    with selectors.DefaultSelector() as sel:
        sel.register(fd, selectors.EVENT_READ)
        sel.register(sig_r, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return b"", ("wall_timeout", EXIT_WALL_TIMEOUT, "Wall deadline elapsed before workload launch")
            events = sel.select(remaining)
            if (sig := _signal_byte(sig_r)) is not None:
                return b"", ("signal_terminated", 128 + sig, "Interrupted before workload launch")
            if any(key.fd == fd for key, _ in events):
                try:
                    return os.read(fd, 4096), None
                except BlockingIOError:
                    continue


def _spawn_gated_child(
    cmd: list[str], env: dict[str, str], watch_parent: bool, lease_dir: Path | None,
    wall_deadline: float, *, sig_r: int, forensic_identity: bool = False,
) -> tuple[_ForkedChild | None, Path | None, int | None, tuple[str, int, str] | None]:
    """Release exec only after the optional lease crosses its durable gate."""
    owned: set[int] = set()

    def pipe():
        pair = os.pipe()
        owned.update(pair)
        return pair

    def close(*fds):
        for fd in fds:
            if fd in owned:
                owned.remove(fd)
                os.close(fd)

    if time.monotonic() >= wall_deadline:
        return None, None, None, ("wall_timeout", EXIT_WALL_TIMEOUT, "Wall deadline elapsed before workload launch")
    try:
        stdout_r, stdout_w = pipe()
        stderr_r, stderr_w = pipe()
        ready_r, ready_w = pipe()
        gate_r, gate_w = pipe()
        exec_err_r, exec_err_w = pipe()
        _get_libc()
        pid = os.fork()
    except OSError as exc:
        _close_fds(owned)
        return None, None, None, ("spawn_error", 127, str(exc))

    if pid == 0:
        try:
            for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
                signal.signal(sig, signal.SIG_DFL)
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


    close(stdout_w, stderr_w, ready_w, gate_r, exec_err_w)
    child = _ForkedChild(pid, None, None)
    lease_path: Path | None = None
    lease_fd: int | None = None
    ready = False

    def abort(failure: tuple[str, int, str]):
        _close_fds(owned)
        owned.clear()
        if ready:
            killpg_with_grace(pid, 0.1, child)
        elif child.poll() is None:
            try:
                child.kill()
                child.wait(timeout=0.1)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                child.poll()
        return child, lease_path, lease_fd, failure

    def prepare_identity(job):
        if lease_dir is not None:
            boot_id = capture_boot_id()
            job.check()
            lstart = capture_pid_lstart(pid)
            job.check()
            if not boot_id or not lstart:
                raise OSError("Failed to capture boot-bound UTC child identity before execution")
        identity = _process_identity(pid) if forensic_identity else None
        job.check()
        if lease_dir is None:
            return None, None, identity
        path, fd = _publish_locked_lease(lease_dir, {
            "schema_version": SCHEMA_VERSION, "boot_id": boot_id, "wrapper_pid": os.getpid(),
            "child_pid": pid, "pgid": pid, "child_lstart_utc": lstart, "command": cmd,
            "started_at_utc": datetime.now(timezone.utc).isoformat(),
        })
        return path, fd, identity

    def release_late(value):
        path, fd, _ = value
        try:
            if path is not None and _lease_can_unlink(pid):
                _unlink_owned_lease(path, fd)
        finally:
            _close_fds([fd])

    try:
        ready_bytes, error = _wait_launch_pipe(ready_r, sig_r, min(wall_deadline, time.monotonic() + 5.0))
        close(ready_r)
        if error:
            return abort(error)
        if ready_bytes != b"R":
            raw, error = _wait_launch_pipe(exec_err_r, sig_r, wall_deadline)
            if error:
                return abort(error)
            code, msg = _parse_exec_err_bytes([raw]) if raw else (127, "Child failed pre-exec readiness handshake")
            return abort(("spawn_error", code, msg))
        ready = True

        if lease_dir is not None or forensic_identity:
            setup = _BackgroundCall(prepare_identity, release_late)
            if (error := _wait_prelaunch(setup, wall_deadline, sig_r)) is not None:
                child.setup_pending = lease_dir is not None
                return abort(error)
            if setup.error is not None:
                return abort(("spawn_error", 127, str(setup.error)))
            lease_path, lease_fd, child.identity = setup.value

        if time.monotonic() >= wall_deadline:
            return abort(("wall_timeout", EXIT_WALL_TIMEOUT, "Wall deadline elapsed before gate release"))
        if (sig := _signal_byte(sig_r)) is not None:
            return abort(("signal_terminated", 128 + sig, "Interrupted before workload launch"))
        os.write(gate_w, b"G")
        child.launch_state = "released"
        close(gate_w)
        chunks = []
        while True:
            raw, error = _wait_launch_pipe(exec_err_r, sig_r, wall_deadline)
            if error:
                outcome, code, _ = error
                text = "Wall deadline elapsed" if outcome == "wall_timeout" else "Interrupted"
                return abort((outcome, code, text + " while confirming exec"))
            if not raw:
                break
            chunks.append(raw)
        close(exec_err_r)
        if chunks:
            child.launch_state = "exec_failed"
            code, msg = _parse_exec_err_bytes(chunks)
            return abort(("spawn_error", code, msg))
        child.launch_state = "exec_confirmed"

        os.set_blocking(stdout_r, False)
        os.set_blocking(stderr_r, False)
        child.stdout = os.fdopen(stdout_r, "rb", buffering=0)
        owned.remove(stdout_r)
        child.stderr = os.fdopen(stderr_r, "rb", buffering=0)
        owned.remove(stderr_r)
        return child, lease_path, lease_fd, None
    except OSError as exc:
        return abort(("spawn_error", 127, str(exc)))


def _wait_prelaunch(job: _BackgroundCall, deadline: float, sig_r: int) -> tuple[str, int, str] | None:
    while True:
        if (sig := _signal_byte(sig_r)) is not None:
            job.cancel()
            return "signal_terminated", 128 + sig, "Interrupted before workload launch"
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            job.cancel()
            return "wall_timeout", EXIT_WALL_TIMEOUT, "Wall deadline elapsed before workload launch"
        if job.done.wait(min(0.005, remaining)):
            return None


@dataclass
class _LaunchPreparation:
    home: Path | None
    cmd: list[str] | None = None
    env: dict[str, str] | None = None
    error: Exception | None = None


def _prepare_launch(ns: argparse.Namespace, job: _BackgroundCall) -> _LaunchPreparation:
    home = None
    try:
        if ns.env_mode == "clean":
            home = Path(tempfile.mkdtemp(prefix="headless_exec_home_"))
        job.check()
        env = build_env(dict(os.environ), ns.env_mode, ns.allow_env, ns.set_env,
                        clean_path=ns.clean_path, isolated_home=home)
        cmd = list(ns.command)
        if os.sep not in cmd[0] and (not os.altsep or os.altsep not in cmd[0]):
            resolved = shutil.which(cmd[0], path=env.get("PATH", ""))
            if resolved is None:
                raise FileNotFoundError(f"Executable not found in resolved PATH: {cmd[0]}")
            cmd[0] = resolved
        return _LaunchPreparation(home, cmd, env)
    except Exception as exc:
        # Transfer any HOME to the finalizer along with the failure. Unlink
        # cannot overwrite the launch error or hide that the launch settled.
        return _LaunchPreparation(home, error=exc)


def _dispose_late_launch(launch: _LaunchPreparation) -> None:
    if launch.home is not None:
        shutil.rmtree(launch.home)


def run_headless(ns: argparse.Namespace, *, hard_exit: bool = False) -> RunResult:
    start = time.monotonic()
    wall_deadline = start + ns.wall_timeout
    orig_ppid = os.getppid()
    sig_r, sig_w = os.pipe()
    os.set_blocking(sig_r, False)
    os.set_blocking(sig_w, False)
    old_wakeup_fd = signal.set_wakeup_fd(sig_w, warn_on_full_buffer=False)
    old_handlers = {sig: signal.signal(sig, lambda _s, _f: None)
                    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)}
    lease_path = lease_fd = home = None
    child = forensics = stdout = stderr = None
    settled = False
    try:
        prepare = _BackgroundCall(lambda job: _prepare_launch(ns, job), _dispose_late_launch)
        failure = _wait_prelaunch(prepare, wall_deadline, sig_r)
        if failure is None:
            if prepare.error is not None:
                failure = ("spawn_error", 127, str(prepare.error))
            else:
                launch = prepare.value
                home = launch.home
                if launch.error is not None:
                    outcome, code = ("argument_error", 2) if isinstance(launch.error, ValueError) else ("spawn_error", 127)
                    failure = (outcome, code, str(launch.error))
                else:
                    child, lease_path, lease_fd, failure = _spawn_gated_child(
                        launch.cmd, launch.env, not ns.no_parent_watch, Path(ns.lease_dir) if ns.lease_dir else None,
                        wall_deadline, sig_r=sig_r,
                        forensic_identity=ns.forensics == "auto" and ns.forensic_budget > 0,
                    )

        if failure is not None:
            outcome, code, error = failure
            released = child is not None and child.launch_state in ("released", "exec_confirmed")
            reason = "exec_confirmation_unavailable" if released else "workload_not_started"
            evidence = {"status": "unavailable", "reason": reason, "elapsed_ms": 0}
            if not prepare.done.is_set() or (child is not None and child.setup_pending):
                evidence["cleanup"] = "cleanup_pending"
            pid = child.pid if released else None
            result = RunResult(outcome, code, pid, pid, 0.0, 0.0, [], [], error=error, forensics=evidence)
            t = time.monotonic()
            settled = True
            stdout, stderr = _new_forwarders(sys.stdout.fileno(), sys.stderr.fileno())
        else:
            assert child is not None and child.stdout is not None and child.stderr is not None
            stdout, stderr = _new_forwarders(sys.stdout.fileno(), sys.stderr.fileno())
            tail = TailBuffer(ns.tail_lines)
            forensics = _Forensics(ns, child)
            use_kqueue = hasattr(select, "kqueue") and hasattr(select, "KQ_FILTER_PROC")
            loop = _run_kqueue_loop if use_kqueue else _run_selector_loop
            outcome, code, idle = loop(
                child, child.pid, orig_ppid, sig_r, child.stdout.fileno(), child.stderr.fileno(),
                stdout, stderr, ns, tail, start, forensics,
            )
            t = time.monotonic()
            settled = True
            result = RunResult(outcome, code, child.pid, child.pid, 0.0, round(max(0.0, idle), 4), [], tail.snapshot())
        result.elapsed_s = round(t - start, 4)
        clock = _TeardownClock(result.outcome, result.child_pid is not None, t, wall_deadline, sig_r)
        _finalize(ns, result, clock, stdout, stderr, forensics, home, lease_path, lease_fd,
                  child.pid if child is not None else None)
        stdout = stderr = lease_fd = None
        if hard_exit:
            # Keep handlers installed through exit; do not flush Python streams.
            os._exit(result.exit_code)
        return result
    finally:
        if not settled and child is not None:
            killpg_with_grace(child.pid, ns.kill_grace, child)
        if not settled and forensics is not None:
            forensics.stop("aborted")
        _close_forwarders(stdout, stderr)
        _close_fds([lease_fd])
        signal.set_wakeup_fd(old_wakeup_fd)
        for sig, handler in old_handlers.items():
            signal.signal(sig, handler)
        _close_fds([sig_r, sig_w])


def main(argv: list[str] | None = None, *, hard_exit: bool = False) -> int:
    try:
        ns = parse_args(argv)
        if ns.reap_stale_leases:
            summary, rc = reap_stale_leases(Path(ns.lease_dir), ns.kill_grace)
            sys.stdout.write(json.dumps(summary, indent=2) + "\n")
            sys.stdout.flush()
            return rc
        return run_headless(ns, hard_exit=hard_exit).exit_code
    except ValueError as exc:
        _safe_stderr_note(f"[headless-exec] argument error: {exc}")
        return 2


if __name__ == "__main__":
    if sys.argv[1:2] == ["--_forensic-worker"]:
        sys.exit(_forensic_worker_main(sys.argv[2:]))
    sys.exit(main(hard_exit=True))
