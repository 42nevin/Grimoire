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
MAX_EVIDENCE_JSON_BYTES = 512 * 1024
COMPLETED_DISPOSAL_CAP_S = 0.65
UNSHARED_WRITE_CHUNK_BYTES = 65536
CLEAN_DEFAULT_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"

_PROC_ALL_PIDS = 1
_PROC_PGRP_ONLY = 2
_PROC_PIDLISTFDS = 1
_PROC_PIDTBSDINFO = 3
_SIZEOF_PROC_FDINFO = 8  # struct proc_fdinfo { int32_t proc_fd; uint32_t proc_fdtype; }
_MAX_PROC_FD_BUFFER = 64 * 1024 * 1024
_UINT32_MAX = 0xFFFFFFFF
_DARWIN_PROC_BSDINFO = struct.Struct("=12I16s32s5Ii2Q")
_DARWIN_STATE_CODES = {1: "I", 2: "R", 3: "S", 4: "T", 5: "Z"}
_UTC_WDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_UTC_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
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


@dataclass
class _WriteTicket:
    generation: int
    lane: int
    chunk: bytes
    ack: tuple[int, bool] | None = None


class AsyncForwarder:
    """One dispatch arbiter per output sink; a kernel write never owns its lock."""

    def __init__(
        self,
        target_fd: int,
        max_bytes: int = MAX_FORWARDER_QUEUE_BYTES,
        sink_info: os.stat_result | None = None,
        *,
        shared: bool = False,
    ) -> None:
        self._target_fd = target_fd
        self._max_bytes = max_bytes
        self._shared = shared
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
        assert ticket.ack is not None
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

    def _select_chunk_limit(self, target: int, borrowed_socket: socket.socket | None, owned: int | None) -> int:
        pipe_atomic = min(512, select.PIPE_BUF)
        if self._shared:
            return pipe_atomic
        if borrowed_socket is not None or owned is not None:
            return UNSHARED_WRITE_CHUNK_BYTES
        if self._sink_info is not None and stat.S_ISREG(self._sink_info.st_mode):
            return UNSHARED_WRITE_CHUNK_BYTES
        try:
            if fcntl.fcntl(target, fcntl.F_GETFL) & os.O_NONBLOCK:
                return UNSHARED_WRITE_CHUNK_BYTES
        except OSError:
            pass
        return pipe_atomic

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
                    pass
                if owned is not None:
                    target = owned
            limit = self._select_chunk_limit(target, borrowed_socket, owned)
            self._write_chunks(target, borrowed_socket, limit)
        except OSError:
            with self._cond:
                self._broken = True
                self._discard_locked()
        finally:
            if owned is not None:
                os.close(owned)
            if borrowed_socket is not None:
                borrowed_socket.detach()

    def _write_chunks(self, target: int, borrowed_socket: socket.socket | None, limit: int) -> None:
        poller = select.poll()
        poller.register(target, select.POLLOUT)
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
                ticket = self._inflight = _WriteTicket(self._generation, lane, chunk)
            retry = broken = False
            try:
                count = (
                    os.write(target, chunk)
                    if borrowed_socket is None
                    else borrowed_socket.send(chunk, socket.MSG_DONTWAIT)
                )
                retry = count == 0
            except (BlockingIOError, InterruptedError):
                count, retry = 0, True
            except OSError:
                count, broken = 0, True

            ticket.ack = (count, broken)
            self._complete_write(ticket)
            if retry:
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
    shared = (
        out_info is not None
        and err_info is not None
        and stat.S_ISFIFO(out_info.st_mode)
        and (out_info.st_dev, out_info.st_ino) == (err_info.st_dev, err_info.st_ino)
    )
    err = AsyncForwarder(err_fd, sink_info=err_info, shared=shared)
    out = err if shared else AsyncForwarder(out_fd, sink_info=out_info, shared=False)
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
        kqueue_proc = getattr(select, "KQ_FILTER_PROC", None)
        if hasattr(select, "kqueue") and kqueue_proc is not None:
            with contextlib.closing(select.kqueue()) as queue:
                event = select.kevent(
                    self.pid,
                    filter=kqueue_proc,
                    flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                    fflags=select.KQ_NOTE_EXIT,
                )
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
    parser.add_argument("--forensics", choices=("auto", "off"), help="On-timeout evidence capture (HEADLESS_FORENSICS; default auto).")
    parser.add_argument("--forensic-budget", type=float, metavar="SECONDS",
                        help="On-timeout evidence budget, 0–5 s (HEADLESS_FORENSIC_BUDGET; default 2).")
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
    if ns.forensic_dir is None and ns.receipt:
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


def _format_utc_lstart(tv_sec: int) -> str:
    tm = time.gmtime(tv_sec)
    return (
        f"{_UTC_WDAYS[tm.tm_wday]} {_UTC_MONTHS[tm.tm_mon - 1]} {tm.tm_mday} "
        f"{tm.tm_hour:02d}:{tm.tm_min:02d}:{tm.tm_sec:02d} {tm.tm_year}"
    )


def _parse_lstart_epoch(lstart: str) -> float | None:
    try:
        return float(calendar.timegm(time.strptime(" ".join(lstart.split()), "%a %b %d %H:%M:%S %Y")))
    except ValueError:
        return None


def _darwin_bsdinfo(pid: int) -> tuple | None:
    if pid <= 1 or sys.platform != "darwin":
        return None
    query = getattr(_get_libc(), "proc_pidinfo", None)
    if query is None:
        return None
    buf = ctypes.create_string_buffer(_DARWIN_PROC_BSDINFO.size)
    if query(pid, _PROC_PIDTBSDINFO, ctypes.c_uint64(0), buf, _DARWIN_PROC_BSDINFO.size) != _DARWIN_PROC_BSDINFO.size:
        return None
    fields = _DARWIN_PROC_BSDINFO.unpack(buf.raw)
    if fields[3] != pid or not fields[20]:
        return None
    return fields


def _darwin_listpids(kind: int, typeinfo: int) -> list[int] | None:
    if sys.platform != "darwin":
        return None
    query = getattr(_get_libc(), "proc_listpids", None)
    if query is None:
        return None
    needed = query(kind, typeinfo, None, 0)
    if needed < 0:
        return None
    count = max(4096, (needed // ctypes.sizeof(ctypes.c_int)) * 2)
    while count <= 262144:
        ids = (ctypes.c_int * count)()
        ctypes.set_errno(0)
        used = query(kind, typeinfo, ids, ctypes.sizeof(ids))
        if used < 0 or (used == 0 and ctypes.get_errno()):
            return None
        if used < ctypes.sizeof(ids):
            return [pid for pid in ids[: max(0, used) // ctypes.sizeof(ctypes.c_int)] if pid > 0]
        count *= 2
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
    """Return [(pid, pgid, uid, normalized_utc_lstart)] across the host, or None if unavailable."""
    if sys.platform == "darwin":
        pids = _darwin_listpids(_PROC_ALL_PIDS, 0)
        if pids is not None:
            rows: list[tuple[int, int, int, str]] = []
            for pid in pids:
                fields = _darwin_bsdinfo(pid)
                if fields is not None:
                    rows.append((fields[3], fields[15], fields[5], _format_utc_lstart(fields[20])))
            return rows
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
    rows = []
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
    if sys.platform == "darwin":
        fields = _darwin_bsdinfo(pid)
        if fields is not None:
            return _format_utc_lstart(fields[20])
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
        return True


def _group_has_other_members(pgid: int) -> bool:
    if sys.platform == "darwin":
        members = _darwin_listpids(_PROC_PGRP_ONLY, pgid)
        if members is None:
            return True
        return any(pid not in (0, pgid) for pid in members)
    if sys.platform.startswith("linux"):
        for entry in os.listdir("/proc"):
            if not entry.isdigit() or int(entry) == pgid:
                continue
            try:
                with open(f"/proc/{entry}/stat", "rb") as stream:
                    fields = stream.read(8192).rsplit(b")", 1)[1].split()
                if int(fields[2]) == pgid:
                    return True
            except FileNotFoundError:
                return True
        return False
    return True


def killpg_with_grace(
    pgid: int,
    kill_grace: float,
    child: object | None = None,
    *,
    after_term: Callable[[], None] | None = None,
) -> None:
    if pgid <= 1:
        return
    owned_child = isinstance(child, _ForkedChild)
    if owned_child and child.returncode is not None:
        return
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
        fields = _darwin_bsdinfo(pid)
        if fields is not None:
            return fields[15], fields[5], fields[20] * 1_000_000 + fields[21]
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
    """Only select a lifetime observed on both sides of the census."""
    if sys.platform == "darwin":
        pids = _darwin_listpids(_PROC_PGRP_ONLY, pgid)
        if not pids:
            return {}
        candidates: Iterable[int] = pids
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


def _darwin_forensic_census_fallback(
    pgid: int, uid: int, deadline: float, candidates: Iterable[int],
) -> list[dict]:
    pids = list(candidates) or (_darwin_listpids(_PROC_PGRP_ONLY, pgid) or [])
    now_wall = time.time()
    members = []
    for pid in pids:
        _remaining(deadline)
        fields = _darwin_bsdinfo(pid)
        if fields is None or fields[15] != pgid or fields[5] != uid:
            continue
        epoch = float(fields[20])
        elapsed_sec = max(0, int(now_wall - epoch))
        raw_name = (fields[13].split(b"\x00", 1)[0] or fields[12].split(b"\x00", 1)[0]).decode("utf-8", "replace")
        members.append({
            "pid": fields[3],
            "ppid": fields[4],
            "pgid": fields[15],
            "uid": fields[5],
            "start_utc": datetime.fromtimestamp(epoch, timezone.utc).isoformat(),
            "state": _DARWIN_STATE_CODES.get(fields[1], "S"),
            "cpu_pct": 0.0,
            "elapsed": f"{elapsed_sec // 60:02d}:{elapsed_sec % 60:02d}",
            "basename": os.path.basename(raw_name.strip())[:256] or "unknown",
        })
    return members


def _forensic_census(pgid: int, uid: int, deadline: float, candidates: Iterable[int] = ()) -> list[dict]:
    name_field = "ucomm" if sys.platform == "darwin" else "comm"
    candidate_list = list(candidates)
    ids = ",".join(map(str, candidate_list))
    try:
        proc = subprocess.run(
            ["/bin/ps", *(["-p", ids] if ids else ["-ax"]), "-o",
             f"pid=,ppid=,pgid=,uid=,lstart=,stat=,pcpu=,etime=,{name_field}="],
            capture_output=True, text=True, errors="replace", check=True,
            timeout=_remaining(deadline), env={"LC_ALL": "C", "TZ": "UTC"},
        )
    except PermissionError:
        if sys.platform == "darwin":
            return _darwin_forensic_census_fallback(pgid, uid, deadline, candidate_list)
        raise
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
    """Open a directory handle without following final or ancestor symlinks."""
    target = Path(os.path.abspath(path))
    for candidate in (target, *target.parents):
        if candidate.is_symlink():
            raise OSError(errno.ELOOP, "symlink in directory path", str(candidate))
    fd = os.open(target, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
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
    report(prepared=[name, info.st_dev, info.st_ino, info.st_size])
    _remaining(deadline)
    os.link(temp, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
    os.unlink(temp, dir_fd=fd)


def _sample_stack(pid: int, deadline: float, *, sig_r: int | None = None) -> tuple[bytes, bool]:
    if sys.platform.startswith("linux"):
        with open(f"/proc/{pid}/stack", "rb") as stack:
            data = stack.read(STACK_BYTE_LIMIT + 1)
        _remaining(deadline)
        return data[:STACK_BYTE_LIMIT], len(data) > STACK_BYTE_LIMIT
    if sys.platform != "darwin":
        raise FileNotFoundError("no platform sampler")

    duration = min(0.35, _remaining(deadline) / 2)
    proc = subprocess.Popen(
        ["/usr/bin/sample", str(pid), f"{duration:.4f}", "10", "-file", "/dev/stdout"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, close_fds=True,
    )
    output = bytearray()
    try:
        with selectors.DefaultSelector() as sel:
            assert proc.stdout is not None
            sel.register(proc.stdout, selectors.EVENT_READ)
            if sig_r is not None:
                sel.register(sig_r, selectors.EVENT_READ)
            while len(output) <= STACK_BYTE_LIMIT:
                events = sel.select(_remaining(deadline))
                if not events:
                    raise TimeoutError("sample exceeded probe budget")
                if sig_r is not None and any(key.fd == sig_r for key, _ in events):
                    raise TimeoutError("sample interrupted by signal")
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
        try:
            proc.wait(timeout=max(0.01, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            pass
    graph = output[:STACK_BYTE_LIMIT].partition(b"Call graph:\n")[2].split(b"\n\n", 1)[0]
    if truncated and graph and b"\n" in graph:
        graph = graph.rsplit(b"\n", 1)[0]
    return bytes(graph), truncated


def _collect_forensics(
    pgid: int,
    leader: tuple[int, int, int],
    fd: int,
    deadline: float,
    report: Callable[..., None],
    *,
    sig_r: int | None = None,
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
            stack, truncated = (
                _sample_stack(target["pid"], deadline)
                if sig_r is None
                else _sample_stack(target["pid"], deadline, sig_r=sig_r)
            )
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


class _EvidenceRecorder:
    """In-process collector for forensic census rows, metadata, and file identities."""

    def __init__(self) -> None:
        self.prepared: dict[str, tuple[int, int, int]] = {}
        self.details: dict[str, object] = {}
        self.rows: list[str] = []

    def report(self, **update: object) -> None:
        if "prepared" in update:
            prepared = update["prepared"]
            if (isinstance(prepared, list) and len(prepared) == 4
                    and isinstance(prepared[0], str) and prepared[0] in _EVIDENCE_FILES
                    and all(type(n) is int and n >= 0 for n in prepared[1:])):
                self.prepared[prepared[0]] = (prepared[1], prepared[2], prepared[3])
        if "pgid_ps" in update:
            rows = update["pgid_ps"]
            if isinstance(rows, list):
                self.rows = [str(row) for row in rows[:CENSUS_MEMBER_LIMIT]]
        for name, kind in (("reason", str), ("method", str), ("observed_pid", int), ("observed_start_utc", str)):
            if name in update and type(update[name]) is kind:
                self.details[name] = update[name]


def _evidence_stat(fd: int, name: str) -> tuple[int, int, int] | None:
    try:
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return None
    cap = STACK_BYTE_LIMIT if name == "stack.txt" else MAX_EVIDENCE_JSON_BYTES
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


def _non_timeout_forensics(ns: argparse.Namespace) -> dict[str, object]:
    if ns.forensics != "auto" or ns.forensic_budget <= 0:
        return {"status": "disabled", "reason": "forensics_off_or_zero_budget", "elapsed_ms": 0}
    return {"status": "unavailable", "reason": "not_a_workload_timeout", "elapsed_ms": 0}


def _capture_timeout_forensics(
    ns: argparse.Namespace,
    outcome: str,
    pgid: int,
    leader: tuple[int, int, int] | None,
    *,
    sig_r: int | None = None,
    run_dir: Path | None = None,
) -> tuple[dict[str, object], list[str]]:
    """Capture PGID tree and stack synchronously on timeout right before SIGTERM."""
    if ns.forensics != "auto" or ns.forensic_budget <= 0:
        return {"status": "disabled", "reason": "forensics_off_or_zero_budget", "elapsed_ms": 0}, []
    if outcome not in ("idle_timeout", "wall_timeout"):
        return {"status": "unavailable", "reason": "not_a_workload_timeout", "elapsed_ms": 0}, []
    if leader is None:
        return {"status": "unavailable", "reason": "leader_identity_unverified", "elapsed_ms": 0}, []

    started = time.monotonic()
    timeout_window = ns.wall_timeout if outcome == "wall_timeout" else ns.idle_timeout
    effective_budget = min(ns.forensic_budget, max(0.05, timeout_window / 2.0))
    deadline = started + effective_budget
    recorder = _EvidenceRecorder()
    reason: str | None = None
    cleanup: str | None = None
    files: dict[str, str] = {}

    try:
        if run_dir is None:
            base_dir = ns.forensic_dir if ns.forensic_dir is not None else _forensic_base(tempfile.gettempdir())
            run_dir = base_dir / f"headless-forensics-{uuid.uuid4().hex}"
        with _directory_fd(run_dir.parent) as base:
            _remaining(deadline)
            os.mkdir(run_dir.name, 0o700, dir_fd=base)
            try:
                reserved = os.stat(run_dir.name, dir_fd=base, follow_symlinks=False)
                fd = os.open(run_dir.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=base)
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
                    current = os.stat(run_dir.name, dir_fd=base, follow_symlinks=False)
                    if (reserved.st_uid != os.geteuid()
                            or (current.st_dev, current.st_ino) != (reserved.st_dev, reserved.st_ino)):
                        raise OSError("evidence directory identity changed")
                    os.rmdir(run_dir.name, dir_fd=base)
                except OSError:
                    cleanup = "owner_cleanup_needed"
                raise

            try:
                _collect_forensics(pgid, leader, fd, deadline, recorder.report, sig_r=sig_r)
                try:
                    files = _reconcile_evidence(run_dir, fd, recorder.prepared)
                except OSError:
                    files = {}
                    reason = "evidence_identity_or_io_failed"
                retained = {Path(value).name for value in files.values()}
                try:
                    _dispose_forensic_files(base, run_dir, fd, retained)
                except OSError:
                    cleanup = "owner_cleanup_needed"
                if retained:
                    try:
                        files = _reconcile_evidence(run_dir, fd, recorder.prepared)
                    except OSError:
                        files = {}
                        reason = "evidence_identity_or_io_failed"
                        try:
                            _dispose_forensic_files(base, run_dir, fd, set())
                        except OSError:
                            cleanup = "owner_cleanup_needed"
            finally:
                os.close(fd)
    except TimeoutError:
        reason = "probe_budget_elapsed"
    except OSError:
        reason = "evidence_directory_unavailable"

    elapsed_ms = int(max(0.0, time.monotonic() - started) * 1000)
    final_reason = reason or str(recorder.details.get("reason", "probe_budget_elapsed"))
    if final_reason == "complete" and len(files) != 2:
        final_reason = "evidence_missing_or_changed"
    status = (
        "captured"
        if len(files) == 2 and final_reason == "complete"
        else ("partial" if files else ("timed_out" if final_reason == "probe_budget_elapsed" else "unavailable"))
    )
    evidence: dict[str, object] = {
        **recorder.details,
        **files,
        "status": status,
        "reason": final_reason,
        "elapsed_ms": elapsed_ms,
    }
    if cleanup:
        evidence["cleanup"] = cleanup
    return evidence, recorder.rows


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


def _write_receipt_atomic(
    job: _BackgroundCall, path: Path, temp: Path, owned: threading.Event, payload: dict[str, object],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        existing = path.lstat()
    except FileNotFoundError:
        mode = 0o600
    else:
        if not stat.S_ISREG(existing.st_mode):
            raise OSError("receipt destination is not a regular file")
        mode = stat.S_IMODE(existing.st_mode) & 0o600
    job.check()
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    owned.set()
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
            fh.write("\n")
            fh.flush()
            job.check()
            os.fsync(fh.fileno())
        job.check()
        os.replace(temp, path)
    finally:
        if owned.is_set():
            try:
                os.unlink(temp)
            except FileNotFoundError:
                pass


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
    ns: argparse.Namespace,
    result: RunResult,
    clock: _TeardownClock,
    stdout: AsyncForwarder,
    stderr: AsyncForwarder,
    isolated_home: Path | None,
    lease_path: Path | None,
    lease_fd: int | None,
    owned_pgid: int | None,
) -> None:
    if result.forensics is None:
        result.forensics = _non_timeout_forensics(ns)
    jobs: list[_BackgroundCall] = []
    if isolated_home is not None:
        jobs.append(_BackgroundCall(lambda _: shutil.rmtree(isolated_home)))
    if lease_path is not None and lease_fd is not None and _lease_can_unlink(owned_pgid):
        jobs.append(_BackgroundCall(lambda _: _unlink_owned_lease(lease_path, lease_fd)))
    elif lease_path is not None:
        result.forensics = {**result.forensics, "cleanup": "owner_cleanup_needed"}

    def disposal_done() -> bool:
        return all(job.done.is_set() for job in jobs)

    if result.outcome == "completed":
        clock.wait(lambda: stdout.idle() and stderr.idle(), lambda: min(clock.stop, clock.ordinary_end))
    stdout.priority(b"")
    stderr.priority(b"")
    clock.wait(disposal_done, lambda: clock.stop)
    previous_cleanup = result.forensics.get("cleanup")

    def reflect_job_cleanup() -> None:
        assert result.forensics is not None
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
        receipt_path = Path(ns.receipt)
        receipt_job: _BackgroundCall | None = None
        temp_path: Path | None = None
        temp_owned = threading.Event()
        if receipt_path.name and receipt_path.name not in (".", ".."):
            temp_path = receipt_path.with_name(f".{receipt_path.name}.tmp.{uuid.uuid4().hex}")
            payload = _receipt_payload(ns, result)
            receipt_job = _BackgroundCall(
                lambda job: _write_receipt_atomic(job, receipt_path, temp_path, temp_owned, payload)
            )
            clock.wait(receipt_job.done.is_set, lambda: clock.deadline - 0.010, interrupt=True)

        if receipt_job is None or not receipt_job.done.is_set() or receipt_job.error is not None:
            cleanup_job: _BackgroundCall | None = None
            if receipt_job is not None:
                receipt_job.cancel()
                if temp_path is not None and temp_owned.is_set():
                    cleanup_job = _BackgroundCall(lambda _: temp_path.unlink(missing_ok=True))
            warning = (b"[headless-exec] timeout receipt could not be written (receipt unavailable)\n"
                       if result.outcome in ("idle_timeout", "wall_timeout")
                       else b"[headless-exec] receipt could not be written (receipt unavailable)\n")
            if cleanup_job is not None and (not cleanup_job.done.is_set() or cleanup_job.error is not None):
                warning += b"[headless-exec] receipt temporary-file cleanup may be pending\n"
            stderr.priority(warning)
            clock.wait(
                lambda: stderr.idle() and (cleanup_job is None or cleanup_job.done.is_set()),
                lambda: clock.deadline,
            )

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
    forwarder: _OutputLane,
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


class _EventPoller:
    """Thin kqueue / DefaultSelector adapter so one event loop handles all OSes."""

    def __init__(self, *, use_kqueue: bool, sig_r: int, stdout_fd: int, stderr_fd: int,
                 child_pid: int, orig_ppid: int, watch_parent: bool) -> None:
        self.use_kqueue = use_kqueue
        self.sig_r = sig_r
        self.child_pid = child_pid
        self.orig_ppid = orig_ppid
        self.child_exited = False
        self.parent_dead = False
        self._kq: select.kqueue | None = None
        self._sel: selectors.BaseSelector | None = None

        if use_kqueue:
            kq = select.kqueue()
            self._kq = kq
            kq.control(
                [
                    select.kevent(sig_r, filter=select.KQ_FILTER_READ, flags=select.KQ_EV_ADD),
                    select.kevent(stdout_fd, filter=select.KQ_FILTER_READ, flags=select.KQ_EV_ADD),
                    select.kevent(stderr_fd, filter=select.KQ_FILTER_READ, flags=select.KQ_EV_ADD),
                ],
                0,
                0,
            )
            try:
                kq.control(
                    [select.kevent(child_pid, filter=select.KQ_FILTER_PROC,
                                   flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT, fflags=select.KQ_NOTE_EXIT)],
                    0,
                    0,
                )
            except ProcessLookupError:
                self.child_exited = True
            if watch_parent and orig_ppid > 1:
                try:
                    kq.control(
                        [select.kevent(orig_ppid, filter=select.KQ_FILTER_PROC,
                                       flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT, fflags=select.KQ_NOTE_EXIT)],
                        0,
                        0,
                    )
                except ProcessLookupError:
                    self.parent_dead = True
                if os.getppid() != orig_ppid:
                    self.parent_dead = True
        else:
            sel = selectors.DefaultSelector()
            self._sel = sel
            sel.register(sig_r, selectors.EVENT_READ)
            sel.register(stdout_fd, selectors.EVENT_READ)
            sel.register(stderr_fd, selectors.EVENT_READ)

    def unregister_pipe(self, fd: int) -> None:
        if self._kq is not None:
            try:
                self._kq.control([select.kevent(fd, filter=select.KQ_FILTER_READ, flags=select.KQ_EV_DELETE)], 0, 0)
            except OSError:
                pass
        elif self._sel is not None:
            try:
                self._sel.unregister(fd)
            except (KeyError, OSError):
                pass

    def poll(self, timeout: float) -> list[tuple[str, int, bool]]:
        """Return [('signal' | 'pipe', fd, eof_hint)] and latch proc-exit events."""
        wait = max(0.0, timeout if self.use_kqueue else min(0.05, timeout))
        ready: list[tuple[str, int, bool]] = []
        if self._kq is not None:
            for ev in self._kq.control(None, 8, wait):
                if ev.filter == select.KQ_FILTER_PROC:
                    if ev.ident == self.orig_ppid:
                        self.parent_dead = True
                    elif ev.ident == self.child_pid:
                        self.child_exited = True
                elif ev.filter == select.KQ_FILTER_READ:
                    fd = int(ev.ident)
                    kind = "signal" if fd == self.sig_r else "pipe"
                    ready.append((kind, fd, bool(ev.flags & select.KQ_EV_EOF)))
        elif self._sel is not None:
            for key, _ in self._sel.select(wait):
                kind = "signal" if key.fd == self.sig_r else "pipe"
                ready.append((kind, key.fd, False))
        return ready

    def close(self) -> None:
        if self._kq is not None:
            self._kq.close()
        if self._sel is not None:
            self._sel.close()


def _abort_workload(
    ns: argparse.Namespace,
    child: _ForkedChild,
    pgid: int,
    outcome: str,
    exit_code: int,
    idle_s: float,
    *,
    sig_r: int | None = None,
) -> tuple[str, int, float, dict[str, object], list[str]]:
    if outcome in ("idle_timeout", "wall_timeout"):
        forensics, rows = _capture_timeout_forensics(ns, outcome, pgid, child.identity, sig_r=sig_r)
    else:
        forensics, rows = _non_timeout_forensics(ns), []
    killpg_with_grace(pgid, ns.kill_grace, child)
    return outcome, exit_code, idle_s, forensics, rows


def _run_event_loop(
    child: _ForkedChild,
    pgid: int,
    orig_ppid: int,
    sig_r: int,
    stdout_fd: int,
    stderr_fd: int,
    out_fwd: _OutputLane,
    err_fwd: _OutputLane,
    ns: argparse.Namespace,
    tail: TailBuffer,
    start: float,
    *,
    use_kqueue: bool,
) -> tuple[str, int, float, dict[str, object], list[str]]:
    assert child.stdout is not None and child.stderr is not None
    watch_parent = not ns.no_parent_watch
    poller = _EventPoller(
        use_kqueue=use_kqueue,
        sig_r=sig_r,
        stdout_fd=stdout_fd,
        stderr_fd=stderr_fd,
        child_pid=child.pid,
        orig_ppid=orig_ppid,
        watch_parent=watch_parent,
    )
    open_pipes: dict[int, tuple[str, _OutputLane, object]] = {
        stdout_fd: ("stdout", out_fwd, child.stdout),
        stderr_fd: ("stderr", err_fwd, child.stderr),
    }

    def close_pipe(fd: int) -> None:
        entry = open_pipes.pop(fd, None)
        if entry is not None:
            poller.unregister_pipe(fd)
            _close_stream(entry[2])

    try:
        last_activity = start
        wall_deadline = start + ns.wall_timeout

        while True:
            if poller.parent_dead or (watch_parent and orig_ppid > 1 and os.getppid() != orig_ppid):
                return _abort_workload(
                    ns, child, pgid, "parent_died", EXIT_PARENT_DIED, time.monotonic() - last_activity, sig_r=sig_r,
                )

            now = time.monotonic()
            if now >= wall_deadline:
                return _abort_workload(
                    ns, child, pgid, "wall_timeout", EXIT_WALL_TIMEOUT, now - last_activity, sig_r=sig_r,
                )

            if poller.child_exited or child.exited():
                drain_deadline = min(wall_deadline, time.monotonic() + (0.15 if use_kqueue else 0.0))
                for fd, (sname, forwarder, _) in list(open_pipes.items()):
                    _, eof = _drain_fd_nonblocking(fd, sname, forwarder, tail, wall_deadline=wall_deadline)
                    if eof or not use_kqueue:
                        close_pipe(fd)
                while open_pipes and (rem := drain_deadline - time.monotonic()) > 0:
                    events = poller.poll(rem)
                    if not events:
                        break
                    for kind, fd, eof_hint in events:
                        if time.monotonic() >= drain_deadline:
                            break
                        if kind == "pipe" and fd in open_pipes:
                            sname, forwarder, _ = open_pipes[fd]
                            _, eof = _drain_fd_nonblocking(fd, sname, forwarder, tail, wall_deadline=drain_deadline)
                            if eof or eof_hint:
                                close_pipe(fd)
                if time.monotonic() >= wall_deadline:
                    return _abort_workload(
                        ns, child, pgid, "wall_timeout", EXIT_WALL_TIMEOUT,
                        time.monotonic() - last_activity, sig_r=sig_r,
                    )
                for fd in list(open_pipes):
                    close_pipe(fd)
                if pgid_alive(pgid):
                    killpg_with_grace(pgid, ns.kill_grace, child)
                rc = child.wait(timeout=1.0)
                return (
                    "completed",
                    normalize_child_exit(rc),
                    time.monotonic() - last_activity,
                    _non_timeout_forensics(ns),
                    [],
                )

            idle_deadline = last_activity + ns.idle_timeout
            if now >= idle_deadline:
                return _abort_workload(
                    ns, child, pgid, "idle_timeout", EXIT_IDLE_TIMEOUT, now - last_activity, sig_r=sig_r,
                )

            wait = max(0.0, min(wall_deadline, idle_deadline) - time.monotonic())
            for kind, fd, eof_hint in poller.poll(wait):
                if kind == "signal":
                    sig_bytes = os.read(sig_r, 64)
                    sig_num = sig_bytes[0] if sig_bytes else signal.SIGTERM
                    return _abort_workload(
                        ns, child, pgid, "signal_terminated", 128 + sig_num,
                        time.monotonic() - last_activity, sig_r=sig_r,
                    )

                if time.monotonic() >= min(wall_deadline, last_activity + ns.idle_timeout):
                    break

                if fd in open_pipes:
                    sname, forwarder, _ = open_pipes[fd]
                    got, eof = _drain_fd_nonblocking(
                        fd, sname, forwarder, tail, wall_deadline=min(wall_deadline, last_activity + ns.idle_timeout),
                    )
                    if got:
                        last_activity = time.monotonic()
                    if eof or eof_hint:
                        close_pipe(fd)
    finally:
        for _, _, stream_obj in list(open_pipes.values()):
            _close_stream(stream_obj)
        poller.close()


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

    def prepare_identity(job: _BackgroundCall):
        boot_id = lstart = None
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


@dataclass
class _LaunchPreparation:
    home: Path | None
    cmd: list[str] | None = None
    env: dict[str, str] | None = None
    error: Exception | None = None


def _prepare_launch(ns: argparse.Namespace) -> _LaunchPreparation:
    home = None
    try:
        if ns.env_mode == "clean":
            home = Path(tempfile.mkdtemp(prefix="headless_exec_home_"))
        env = build_env(
            dict(os.environ), ns.env_mode, ns.allow_env, ns.set_env,
            clean_path=ns.clean_path, isolated_home=home,
        )
        cmd = list(ns.command)
        if os.sep not in cmd[0] and (not os.altsep or os.altsep not in cmd[0]):
            resolved = shutil.which(cmd[0], path=env.get("PATH", ""))
            if resolved is None:
                raise FileNotFoundError(f"Executable not found in resolved PATH: {cmd[0]}")
            cmd[0] = resolved
        return _LaunchPreparation(home, cmd, env)
    except Exception as exc:
        return _LaunchPreparation(home, error=exc)


def run_headless(ns: argparse.Namespace, *, hard_exit: bool = False) -> RunResult:
    start = time.monotonic()
    wall_deadline = start + ns.wall_timeout
    orig_ppid = os.getppid()
    use_kqueue = hasattr(select, "kqueue") and hasattr(select, "KQ_FILTER_PROC")
    if not use_kqueue and getattr(subprocess, "_CAN_USE_KQUEUE", False):
        subprocess._CAN_USE_KQUEUE = False
    sig_r, sig_w = os.pipe()
    os.set_blocking(sig_r, False)
    os.set_blocking(sig_w, False)
    old_wakeup_fd = signal.set_wakeup_fd(sig_w, warn_on_full_buffer=False)
    old_handlers = {sig: signal.signal(sig, lambda _s, _f: None)
                    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)}
    lease_path = lease_fd = home = None
    child = stdout = stderr = None
    settled = False
    try:
        failure: tuple[str, int, str] | None = None
        if (sig := _signal_byte(sig_r)) is not None:
            failure = ("signal_terminated", 128 + sig, "Interrupted before workload launch")
        elif time.monotonic() >= wall_deadline:
            failure = ("wall_timeout", EXIT_WALL_TIMEOUT, "Wall deadline elapsed before workload launch")
        else:
            launch = _prepare_launch(ns)
            home = launch.home
            if launch.error is not None:
                outcome, code = ("argument_error", 2) if isinstance(launch.error, ValueError) else ("spawn_error", 127)
                failure = (outcome, code, str(launch.error))
            else:
                assert launch.cmd is not None and launch.env is not None
                child, lease_path, lease_fd, failure = _spawn_gated_child(
                    launch.cmd, launch.env, not ns.no_parent_watch, Path(ns.lease_dir) if ns.lease_dir else None,
                    wall_deadline, sig_r=sig_r,
                    forensic_identity=ns.forensics == "auto" and ns.forensic_budget > 0,
                )

        if failure is not None:
            outcome, code, error = failure
            released = child is not None and child.launch_state in ("released", "exec_confirmed")
            reason = "exec_confirmation_unavailable" if released else "workload_not_started"
            evidence: dict[str, object] = {"status": "unavailable", "reason": reason, "elapsed_ms": 0}
            if child is not None and child.setup_pending:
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
            use_kqueue = hasattr(select, "kqueue") and hasattr(select, "KQ_FILTER_PROC")
            outcome, code, idle, evidence, pgid_ps = _run_event_loop(
                child, child.pid, orig_ppid, sig_r, child.stdout.fileno(), child.stderr.fileno(),
                stdout, stderr, ns, tail, start, use_kqueue=use_kqueue,
            )
            t = time.monotonic()
            settled = True
            result = RunResult(
                outcome, code, child.pid, child.pid, 0.0, round(max(0.0, idle), 4),
                pgid_ps, tail.snapshot(), forensics=evidence,
            )

        result.elapsed_s = round(t - start, 4)
        clock = _TeardownClock(result.outcome, result.child_pid is not None, t, wall_deadline, sig_r)
        _finalize(
            ns, result, clock, stdout, stderr, home, lease_path, lease_fd,
            child.pid if child is not None else None,
        )
        stdout = stderr = lease_fd = None
        if hard_exit:
            os._exit(result.exit_code)
        return result
    finally:
        if not settled and child is not None:
            killpg_with_grace(child.pid, ns.kill_grace, child)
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
    sys.exit(main(hard_exit=True))
