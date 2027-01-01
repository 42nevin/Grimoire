#!/usr/bin/env python3
"""Deterministic dual-worktree pre-change vs post-change reproduction verifier.

Materializes isolated temporary detached `git worktree` checkouts (`git -c
core.hooksPath=/dev/null`) for a pinned `base_ref` and a `patched_ref` (or
`--patch-file`), running `argv`-array checks under a sanitized environment
(`LC_ALL=C`, `TZ=UTC`, `PYTHONHASHSEED=0`) without mutating the primary checkout.

Key anti-false-repro safeguards:
  1. Strict `argv` arrays: shell command strings (`sh -c`, `bash -lc`, `env -S`)
     and code-injection / credential environment passthroughs are rejected.
  2. Side-blind execution: `repro` and `variant` checks run in opaque random
     worktree paths with anonymous stdout/stderr descriptors and zero revision
     hints (`{side}` / `REPRO_SIDE` withheld).
  3. Whole-line `REPRO_REACHED` stdout sentinel: `repro` and `variant` checks must
     emit `REPRO_REACHED` on its own line on `stdout` right before evaluating the
     target assertion (never matched on `stderr`, preventing syntax/import/build
     crashes from masquerading as valid reproductions).
  4. Kernel-backed `flock` worktree owner leases clean up temporary worktrees
     atomically and reclaim stale crashed validator worktrees safely.

Platform requirement: POSIX only (macOS/Linux; requires `fcntl.flock`,
`start_new_session`, and `os.killpg`). Fails closed on non-POSIX hosts.
Private `{plan_dir}` snapshots copy top-level regular files <=8 MiB (excluding
symlinks and `*.plan.json`).

Subcommands:
  - `quick`         — Run a streamlined dual-worktree repro + control check in one call.
  - `scaffold`      — Pin commits/patch SHA-256 and write a JSON verification plan.
  - `validate-plan` — Verify JSON plan schema, check kinds, and Git pins.
  - `run`           — Execute a JSON plan across isolated worktrees and write evidence.
"""

from __future__ import annotations

import argparse
try:
    import fcntl
except ImportError:  # Non-POSIX hosts fail closed in _require_posix().
    fcntl = None  # type: ignore[assignment]
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

SCHEMA_VERSION = "1.0"
RESULT_SCHEMA_VERSION = "1.0"
REACHED_MARKER = "REPRO_REACHED"
WORKTREE_LOCK_PREFIX = "dual-worktree-repro:"

ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
HEX_RE = re.compile(r"^[0-9a-f]{40,64}$")

CHECK_KINDS = ("control", "repro", "variant", "behavior", "regression", "suite")
MARKER_KINDS = frozenset({"repro", "variant"})

SIDES_BY_KIND: dict[str, tuple[str, ...]] = {
    "control": ("base", "patched"),
    "repro": ("base", "patched"),
    "variant": ("base", "patched"),
    "behavior": ("base", "patched"),
    "regression": ("base", "patched"),
    "suite": ("patched",),
}

EXPECTED_EXIT_BY_KIND: dict[str, dict[str, str]] = {
    "control": {"base": "zero", "patched": "zero"},
    "repro": {"base": "nonzero", "patched": "zero"},
    "variant": {"base": "nonzero", "patched": "zero"},
    "behavior": {"base": "zero", "patched": "zero"},
    "regression": {"base": "zero", "patched": "zero"},
    "suite": {"base": "zero", "patched": "zero"},
}

FIXED_ENV = {
    "LANG": "C",
    "LC_ALL": "C",
    "TZ": "UTC",
    "NO_COLOR": "1",
    "TERM": "dumb",
    "PYTHONHASHSEED": "0",
}

BASE_ENV_KEYS = frozenset(
    {
        "HOME",
        "LOGNAME",
        "PATH",
        "SHELL",
        "SYSTEMROOT",
        "TEMP",
        "TMP",
        "TMPDIR",
        "USER",
        "XDG_CACHE_HOME",
    }
)

FORBIDDEN_ENV = frozenset(
    {
        "BASH_ENV",
        "DYLD_INSERT_LIBRARIES",
        "DYLD_LIBRARY_PATH",
        "ENV",
        "GIT_SSH_COMMAND",
        "LD_AUDIT",
        "LD_PRELOAD",
        "NODE_OPTIONS",
        "PERL5OPT",
        "PYTHONSTARTUP",
        "RUBYOPT",
    }
)

CREDENTIAL_ENV_RE = re.compile(
    r"(SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIAL|PRIVATE_KEY|API_KEY|ACCESS_KEY|SESSION|"
    r"COOKIE|SIGNING_KEY|(?:^|_)AUTH(?:_|$)|(?:^|_)KEY(?:_|$)|(?:^|_)PAT(?:_|$)|(?:^|_)PASS(?:_|$))"
)

SHELL_NAMES = frozenset(
    {"ash", "bash", "cmd", "cmd.exe", "csh", "dash", "fish", "ksh", "powershell", "pwsh", "script", "sh", "tcsh", "zsh"}
)
SHELL_CMD_FLAG_RE = re.compile(r"^-[a-z]*c[a-z]*$")
SHELL_CMD_FLAGS = frozenset({"-command", "/c"})
ENV_SPLIT_FLAGS = frozenset({"-s", "--split-string"})
GIT_PREFIX = ("git", "-c", f"core.hooksPath={os.devnull}")


class ReproPlanError(RuntimeError):
    """Fail-closed validation or execution error."""


def _require_posix() -> None:
    if os.name != "posix" or fcntl is None or not hasattr(os, "killpg"):
        raise ReproPlanError(
            "dual_worktree_repro.py requires a POSIX host (fcntl.flock and os.killpg unavailable)"
        )


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def stable_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k in BASE_ENV_KEYS}
    if extra:
        env.update(extra)
    env.update(FIXED_ENV)
    return env


def run_git(repo: Path, *args: str) -> bytes:
    cmd = [*GIT_PREFIX, *args]
    proc = subprocess.run(cmd, cwd=repo, env=stable_env(), capture_output=True, check=False)
    if proc.returncode != 0:
        detail = proc.stderr.decode(errors="replace").strip()
        raise ReproPlanError(f"git {' '.join(args[:3])} failed: {detail}")
    return proc.stdout


def resolve_repo_root(raw_repo: str, anchor: Path) -> Path:
    cand = Path(raw_repo).expanduser()
    if not cand.is_absolute():
        cand = anchor / cand
    cand = cand.resolve()
    top = Path(run_git(cand, "rev-parse", "--show-toplevel").decode().strip()).resolve()
    return top


def resolve_commit(repo: Path, ref: str) -> str:
    if not ref.strip() or ref.startswith("-"):
        raise ReproPlanError(f"unsafe or empty git ref: {ref!r}")
    return run_git(repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}").decode().strip()


def compute_ref_patch(repo: Path, base_sha: str, patched_sha: str) -> tuple[bytes, list[str]]:
    diff = run_git(repo, "diff", "--binary", "--full-index", base_sha, patched_sha, "--")
    names = run_git(repo, "diff", "--name-only", "-z", base_sha, patched_sha, "--")
    changed = sorted(x.decode(errors="surrogateescape") for x in names.split(b"\0") if x)
    return diff, changed


def compute_file_patch(repo: Path, patch_file: Path) -> tuple[bytes, list[str]]:
    if not patch_file.is_file():
        raise ReproPlanError(f"patch file not found: {patch_file}")
    raw = patch_file.read_bytes()
    numstat = run_git(repo, "apply", "--numstat", "-z", "--", str(patch_file))
    changed: list[str] = []
    for rec in numstat.split(b"\0"):
        if not rec:
            continue
        parts = rec.split(b"\t", 2)
        if len(parts) != 3:
            raise ReproPlanError("unable to parse changed files from patch")
        changed.append(parts[2].decode(errors="surrogateescape"))
    return raw, sorted(set(changed))


def reject_shell_string(argv: Sequence[str], label: str) -> None:
    for idx, arg in enumerate(argv):
        bname = Path(arg).name.lower()
        if bname == "env":
            for nxt in argv[idx + 1 :]:
                low = nxt.lower()
                if low in ENV_SPLIT_FLAGS or low.startswith("--split-string="):
                    raise ReproPlanError(f"{label}: env --split-string is forbidden; pass an executable script or direct argv")
        if bname in SHELL_NAMES:
            for nxt in argv[idx + 1 :]:
                low = nxt.lower()
                if low in SHELL_CMD_FLAGS or SHELL_CMD_FLAG_RE.fullmatch(low):
                    raise ReproPlanError(f"{label}: shell command strings (-c) are forbidden; invoke a script file or binary directly")


def resolve_forwarded_env(names: Sequence[str]) -> dict[str, str]:
    forwarded: dict[str, str] = {}
    for name in names:
        if not ENV_RE.fullmatch(name):
            raise ReproPlanError(f"invalid --allow-env variable name: {name!r}")
        up = name.upper()
        if up in FIXED_ENV or up.startswith("REPRO_"):
            raise ReproPlanError(f"--allow-env refuses reserved variable {name}")
        if up in FORBIDDEN_ENV:
            raise ReproPlanError(f"--allow-env refuses {name} (alters dynamic loader/runtime isolation)")
        if CREDENTIAL_ENV_RE.search(up):
            raise ReproPlanError(f"--allow-env refuses credential-like variable {name}")
        if name not in os.environ:
            raise ReproPlanError(f"--allow-env variable {name} is unset in current environment")
        forwarded[name] = os.environ[name]
    return forwarded


def validate_check_entry(raw: Any, index: int) -> dict[str, Any]:
    label = f"checks[{index}]"
    if not isinstance(raw, dict):
        raise ReproPlanError(f"{label} must be a JSON object")
    raw_id = raw.get("id")
    if not isinstance(raw_id, str) or not ID_RE.fullmatch(raw_id.strip()):
        raise ReproPlanError(f"{label}.id must be a string matching {ID_RE.pattern}")
    cid = raw_id.strip()
    raw_kind = raw.get("kind")
    if not isinstance(raw_kind, str) or raw_kind.strip() not in CHECK_KINDS:
        raise ReproPlanError(f"{label}.kind must be one of {', '.join(CHECK_KINDS)}")
    kind = raw_kind.strip()
    argv = raw.get("argv")
    if not isinstance(argv, list) or not argv or any(not isinstance(a, str) or not a for a in argv):
        raise ReproPlanError(f"{label}.argv must be a non-empty string list")
    reject_shell_string(argv, f"{label}.argv")
    raw_cwd = raw.get("cwd", ".")
    if not isinstance(raw_cwd, str) or not raw_cwd.strip():
        raise ReproPlanError(f"{label}.cwd must be a non-empty string")
    cwd = raw_cwd
    pure_cwd = PurePosixPath(cwd)
    if pure_cwd.is_absolute() or ".." in pure_cwd.parts:
        raise ReproPlanError(f"{label}.cwd must remain inside the worktree")
    raw_timeout = raw.get("timeout_seconds", 300)
    if isinstance(raw_timeout, bool) or not isinstance(raw_timeout, int):
        raise ReproPlanError(f"{label}.timeout_seconds must be an integer in 1..3600")
    timeout = raw_timeout
    if timeout < 1 or timeout > 3600:
        raise ReproPlanError(f"{label}.timeout_seconds must be in 1..3600")
    env = raw.get("env")
    if env is None:
        env = {}
    if not isinstance(env, dict) or any(
        not isinstance(k, str) or not ENV_RE.fullmatch(k) or not isinstance(v, str) for k, v in env.items()
    ):
        raise ReproPlanError(f"{label}.env must be a valid string map")
    raw_rationale = raw.get("rationale")
    if raw_rationale is not None and not isinstance(raw_rationale, str):
        raise ReproPlanError(f"{label}.rationale must be a string when provided")
    if kind in MARKER_KINDS:
        for val in [*argv, *env.values()]:
            if "{side}" in val or "REPRO_SIDE" in val:
                raise ReproPlanError(f"{label} ({kind}) must stay side-blind and cannot reference {{side}} or REPRO_SIDE")
    compare_stream = raw.get("compare_stream")
    if compare_stream is not None and not isinstance(compare_stream, str):
        raise ReproPlanError(f"{label}.compare_stream must be a string (stdout, stderr, or combined)")
    if kind == "behavior" and compare_stream not in {"stdout", "stderr", "combined"}:
        raise ReproPlanError(f"{label}.compare_stream must be stdout, stderr, or combined for behavior checks")
    out: dict[str, Any] = {
        "id": cid,
        "kind": kind,
        "rationale": raw_rationale or cid,
        "argv": list(argv),
        "cwd": cwd,
        "env": dict(env),
        "timeout_seconds": timeout,
    }
    if compare_stream:
        out["compare_stream"] = compare_stream
    return out


def validate_plan_dict(plan: Any, *, require_repro_and_control: bool = True) -> dict[str, Any]:
    if not isinstance(plan, dict):
        raise ReproPlanError("plan root must be a JSON object")
    if plan.get("schema_version") != SCHEMA_VERSION:
        raise ReproPlanError(f"schema_version must be {SCHEMA_VERSION!r}")
    case_id = str(plan.get("case_id") or "").strip()
    if not ID_RE.fullmatch(case_id):
        raise ReproPlanError(f"case_id must match {ID_RE.pattern}")
    repo_val = plan.get("repository")
    if not isinstance(repo_val, str) or not repo_val.strip():
        raise ReproPlanError("repository must be a non-empty string")
    base_ref = plan.get("base_ref")
    if not isinstance(base_ref, str) or not base_ref.strip():
        raise ReproPlanError("base_ref must be a non-empty string")
    base_commit = plan.get("expected_base_commit")
    if not isinstance(base_commit, str) or not HEX_RE.fullmatch(base_commit):
        raise ReproPlanError("expected_base_commit must be a 40..64 lowercase hex commit SHA")
    has_ref = "patched_ref" in plan
    has_file = "patch_file" in plan
    if has_ref == has_file:
        raise ReproPlanError("specify either patched_ref/expected_patched_commit or patch_file")
    if has_ref:
        patched_ref = plan.get("patched_ref")
        if not isinstance(patched_ref, str) or not patched_ref.strip():
            raise ReproPlanError("patched_ref must be a non-empty string")
        patched_commit = plan.get("expected_patched_commit")
        if not isinstance(patched_commit, str) or not HEX_RE.fullmatch(patched_commit):
            raise ReproPlanError("expected_patched_commit must be a 40..64 lowercase hex commit SHA when patched_ref is set")
    else:
        patch_file = plan.get("patch_file")
        if not isinstance(patch_file, str) or not patch_file.strip():
            raise ReproPlanError("patch_file must be a non-empty string")
    patch_sha = plan.get("expected_patch_sha256")
    if not isinstance(patch_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", patch_sha):
        raise ReproPlanError("expected_patch_sha256 must be a 64-character lowercase hex SHA-256")
    changed_files = plan.get("changed_files")
    if (
        not isinstance(changed_files, list)
        or not changed_files
        or any(not isinstance(f, str) or not f for f in changed_files)
    ):
        raise ReproPlanError("changed_files must be a non-empty list of non-empty strings")
    raw_checks = plan.get("checks")
    if not isinstance(raw_checks, list) or not raw_checks:
        raise ReproPlanError("checks must be a non-empty list")
    checks = [validate_check_entry(c, i) for i, c in enumerate(raw_checks)]
    ids = [c["id"] for c in checks]
    if len(ids) != len(set(ids)):
        raise ReproPlanError("duplicate check IDs in plan")
    if require_repro_and_control:
        kinds = {c["kind"] for c in checks}
        if "repro" not in kinds or "control" not in kinds:
            raise ReproPlanError("plan must include at least 'control' and 'repro' checks")
    norm = dict(plan)
    norm["checks"] = sorted(checks, key=lambda c: c["id"])
    return norm


# --------------------------------------------------------- Worktree Isolation


def git_common_dir(repo: Path) -> Path:
    raw = Path(run_git(repo, "rev-parse", "--git-common-dir").decode().strip())
    return (raw if raw.is_absolute() else (repo / raw)).resolve()


@contextmanager
def worktree_metadata_lock(repo: Path):
    lock_path = git_common_dir(repo) / "dual-worktree-repro.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@dataclass
class WorktreeLease:
    token: str
    path: Path
    handle: Any


def acquire_worktree_lease(repo: Path) -> WorktreeLease:
    lease_dir = git_common_dir(repo) / "dual-worktree-repro-owners"
    lease_dir.mkdir(parents=True, exist_ok=True)
    token = os.urandom(16).hex()
    path = lease_dir / token
    handle = path.open("x+b")
    handle.write(b"\0")
    handle.flush()
    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
    return WorktreeLease(token=token, path=path, handle=handle)


def release_worktree_lease(lease: WorktreeLease) -> None:
    with suppress(OSError):
        fcntl.flock(lease.handle.fileno(), fcntl.LOCK_UN)
    lease.handle.close()
    with suppress(OSError):
        lease.path.unlink()
    with suppress(OSError):
        lease.path.parent.rmdir()


def _lease_is_active(repo: Path, token: str) -> bool:
    if not re.fullmatch(r"[0-9a-f]{32}", token):
        return True
    p = git_common_dir(repo) / "dual-worktree-repro-owners" / token
    try:
        h = p.open("r+b")
    except FileNotFoundError:
        return False
    except OSError:
        return True
    try:
        fcntl.flock(h.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (BlockingIOError, OSError):
        h.close()
        return True
    with suppress(OSError):
        fcntl.flock(h.fileno(), fcntl.LOCK_UN)
    h.close()
    with suppress(OSError):
        p.unlink()
    return False


def reclaim_stale_worktrees(repo: Path) -> None:
    out = run_git(repo, "worktree", "list", "--porcelain", "-z")
    records: list[dict[str, str]] = []
    cur: dict[str, str] = {}
    for raw in out.split(b"\0"):
        if not raw:
            if cur:
                records.append(cur)
                cur = {}
            continue
        k, _, v = raw.decode(errors="surrogateescape").partition(" ")
        if k == "worktree" and cur:
            records.append(cur)
            cur = {}
        cur[k] = v
    if cur:
        records.append(cur)

    for rec in records:
        reason = rec.get("locked", "")
        if reason.startswith(WORKTREE_LOCK_PREFIX):
            tok = reason.removeprefix(WORKTREE_LOCK_PREFIX)
            if not _lease_is_active(repo, tok):
                with suppress(ReproPlanError):
                    run_git(repo, "worktree", "unlock", rec["worktree"])
    run_git(repo, "worktree", "prune")


# --------------------------------------------------------- Execution & Verdict


def _stdout_has_whole_line_marker(stdout_path: Path) -> bool:
    """Require `REPRO_REACHED` on its own stdout line (never stderr)."""
    tok = REACHED_MARKER.encode("utf-8")
    return any(ln.strip() == tok for ln in stdout_path.read_bytes().splitlines())


def _expand_tokens(val: str, *, checkout: Path, scratch: Path, plan_dir: Path, side: str | None) -> str:
    res = (
        val.replace("{checkout}", str(checkout))
        .replace("{scratch}", str(scratch))
        .replace("{plan_dir}", str(plan_dir))
    )
    return res if side is None else res.replace("{side}", side)


def _execute_one_side(
    check: dict[str, Any],
    *,
    side: str,
    checkout: Path,
    plan_dir_snapshot: Path,
    evidence_dir: Path,
    forwarded_env: Mapping[str, str],
    seq_no: int,
) -> dict[str, Any]:
    cwd = (checkout / check["cwd"]).resolve()
    if not cwd.is_relative_to(checkout.resolve()) or not cwd.is_dir():
        raise ReproPlanError(f"check {check['id']} cwd invalid on {side}: {check['cwd']}")

    stem = f"{seq_no:03d}-{check['id']}-{side}"
    run_scratch = Path(tempfile.mkdtemp(prefix="repro-scratch-"))
    priv_plan_root = Path(tempfile.mkdtemp(prefix="repro-plan-"))
    priv_plan_dir = priv_plan_root / "plan"
    shutil.copytree(plan_dir_snapshot, priv_plan_dir)

    needs_marker = check["kind"] in MARKER_KINDS
    visible_side = None if needs_marker else side

    try:
        argv = [
            _expand_tokens(a, checkout=checkout, scratch=run_scratch, plan_dir=priv_plan_dir, side=visible_side)
            for a in check["argv"]
        ]
        c_env = dict(forwarded_env)
        for k, v in check["env"].items():
            c_env[k] = _expand_tokens(v, checkout=checkout, scratch=run_scratch, plan_dir=priv_plan_dir, side=visible_side)
        c_env.update(
            {
                "REPRO_CHECKOUT": str(checkout),
                "REPRO_SCRATCH": str(run_scratch),
                "REPRO_PLAN_DIR": str(priv_plan_dir),
                "REPRO_REACHED_MARKER": REACHED_MARKER,
                "TMPDIR": str(run_scratch),
                "TMP": str(run_scratch),
                "TEMP": str(run_scratch),
            }
        )
        if visible_side is not None:
            c_env["REPRO_SIDE"] = visible_side

        stdout_p = evidence_dir / f"{stem}.stdout"
        stderr_p = evidence_dir / f"{stem}.stderr"
        status = "completed"
        exit_code: int | None = None
        err_msg: str | None = None

        with (
            tempfile.TemporaryFile(dir=run_scratch) as out_buf,
            tempfile.TemporaryFile(dir=run_scratch) as err_buf,
        ):
            try:
                proc = subprocess.Popen(
                    argv,
                    cwd=cwd,
                    env=stable_env(c_env),
                    stdin=subprocess.DEVNULL,
                    stdout=out_buf,
                    stderr=err_buf,
                    start_new_session=True,
                )
                try:
                    exit_code = proc.wait(timeout=check["timeout_seconds"])
                except subprocess.TimeoutExpired:
                    status = "timeout"
                    err_msg = f"exceeded {check['timeout_seconds']}s"
                    with suppress(ProcessLookupError):
                        os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
                    exit_code = proc.returncode
            except OSError as exc:
                status = "execution_error"
                err_msg = f"{type(exc).__name__}: {exc}"

            out_buf.seek(0)
            err_buf.seek(0)
            with stdout_p.open("wb") as fo:
                shutil.copyfileobj(out_buf, fo)
            with stderr_p.open("wb") as fe:
                shutil.copyfileobj(err_buf, fe)

        expected = EXPECTED_EXIT_BY_KIND[check["kind"]][side]
        matched = status == "completed" and exit_code is not None and (
            (exit_code == 0) if expected == "zero" else (exit_code != 0)
        )
        return {
            "side": side,
            "status": status,
            "exit_code": exit_code,
            "expected": expected,
            "matched": matched,
            "marker": _stdout_has_whole_line_marker(stdout_p) if needs_marker else None,
            "stdout": stdout_p.name,
            "stderr": stderr_p.name,
            "error": err_msg,
        }
    finally:
        shutil.rmtree(run_scratch, ignore_errors=True)
        shutil.rmtree(priv_plan_root, ignore_errors=True)


def execute_plan_dict(
    plan: dict[str, Any],
    *,
    plan_anchor_dir: Path,
    output_dir: Path,
    allow_env: Sequence[str],
) -> tuple[int, dict[str, Any]]:
    _require_posix()
    repo = resolve_repo_root(plan["repository"], plan_anchor_dir)
    base_sha = resolve_commit(repo, plan["base_ref"])
    if base_sha != plan["expected_base_commit"]:
        raise ReproPlanError(f"base_ref moved: expected {plan['expected_base_commit']}, got {base_sha}")

    if "patched_ref" in plan:
        patched_sha: str | None = resolve_commit(repo, plan["patched_ref"])
        if patched_sha != plan["expected_patched_commit"]:
            raise ReproPlanError(f"patched_ref moved: expected {plan['expected_patched_commit']}, got {patched_sha}")
        patch_bytes, changed = compute_ref_patch(repo, base_sha, patched_sha)
    else:
        patched_sha = None
        pf = Path(plan["patch_file"]).expanduser()
        if not pf.is_absolute():
            pf = (plan_anchor_dir / pf).resolve()
        patch_bytes, changed = compute_file_patch(repo, pf)

    if sha256_bytes(patch_bytes) != plan["expected_patch_sha256"]:
        raise ReproPlanError("patch SHA-256 drifted from expected_patch_sha256")
    if changed != plan["changed_files"]:
        raise ReproPlanError("changed_files inventory drifted from plan")

    if output_dir.exists() and (not output_dir.is_dir() or any(output_dir.iterdir())):
        raise ReproPlanError(f"output directory must be empty or non-existent: {output_dir}")
    forwarded = resolve_forwarded_env(allow_env)

    # Stage all evidence in a sibling temp dir on the same filesystem so setup/check failures
    # never leak staging dirs and final publication into `output_dir` is an atomic rename.
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    staged_out: Path | None = None
    snap_root: Path | None = None
    wt_roots: list[Path] = []
    lease: WorktreeLease | None = None
    created: list[Path] = []
    cleanup_errors: list[str] = []
    check_records: list[dict[str, Any]] = []

    try:
        staged_out = Path(tempfile.mkdtemp(prefix=".repro-out-", dir=str(output_dir.parent)))
        snap_root = Path(tempfile.mkdtemp(prefix="repro-snap-"))
        wt_roots.append(Path(tempfile.mkdtemp(prefix="repro-wt-")))
        wt_roots.append(Path(tempfile.mkdtemp(prefix="repro-wt-")))
        (staged_out / "patch.diff").write_bytes(patch_bytes)

        snap_dir = snap_root / "plan"
        snap_dir.mkdir(parents=True)
        for item in sorted(plan_anchor_dir.iterdir()) if plan_anchor_dir.is_dir() else []:
            if (
                item.resolve() == output_dir.resolve()
                or item.resolve() == staged_out.resolve()
                or item.is_symlink()
                or item.name.endswith(".plan.json")
            ):
                continue
            if item.is_file() and item.stat().st_size <= 8 * 1024 * 1024:
                shutil.copy2(item, snap_dir / item.name)

        if os.urandom(1)[0] & 1:
            wt_roots.reverse()
        base_wt = wt_roots[0] / "private" / "w"
        patched_wt = wt_roots[1] / "private" / "w"
        base_wt.parent.mkdir(parents=True)
        patched_wt.parent.mkdir(parents=True)

        lease = acquire_worktree_lease(repo)
        try:
            with worktree_metadata_lock(repo):
                reclaim_stale_worktrees(repo)
                for wt_path, sha in ((base_wt, base_sha), (patched_wt, patched_sha or base_sha)):
                    run_git(repo, "worktree", "add", "--detach", str(wt_path), sha)
                    # Track immediately after `worktree add` so a `worktree lock` failure cannot orphan registration.
                    created.append(wt_path)
                    run_git(repo, "worktree", "lock", "--reason", f"{WORKTREE_LOCK_PREFIX}{lease.token}", str(wt_path))

            if patched_sha is None:
                pf = Path(plan["patch_file"]).expanduser()
                if not pf.is_absolute():
                    pf = (plan_anchor_dir / pf).resolve()
                run_git(patched_wt, "apply", "--binary", "--whitespace=nowarn", "--", str(pf))

            seq = 0
            for chk in plan["checks"]:
                sides = list(SIDES_BY_KIND[chk["kind"]])
                exec_order = list(sides)
                if chk["kind"] in MARKER_KINDS and os.urandom(1)[0] & 1:
                    exec_order.reverse()
                runs: dict[str, dict[str, Any]] = {}
                for s in exec_order:
                    seq += 1
                    wt = base_wt if s == "base" else patched_wt
                    runs[s] = _execute_one_side(
                        chk,
                        side=s,
                        checkout=wt,
                        plan_dir_snapshot=snap_dir,
                        evidence_dir=staged_out,
                        forwarded_env=forwarded,
                        seq_no=seq,
                    )
                rec: dict[str, Any] = {
                    "id": chk["id"],
                    "kind": chk["kind"],
                    "rationale": chk["rationale"],
                    "runs": {s: runs[s] for s in sides},
                }
                if chk["kind"] == "behavior" and all(r["status"] == "completed" for r in runs.values()):
                    stream = chk["compare_stream"]

                    def read_stream(side_name: str) -> bytes:
                        r = runs[side_name]
                        if stream == "stdout":
                            return (staged_out / r["stdout"]).read_bytes()
                        if stream == "stderr":
                            return (staged_out / r["stderr"]).read_bytes()
                        return (staged_out / r["stdout"]).read_bytes() + (staged_out / r["stderr"]).read_bytes()

                    b_bytes, p_bytes = read_stream("base"), read_stream("patched")
                    rec["comparison"] = {
                        "stream": stream,
                        "matched": b_bytes == p_bytes,
                        "base_sha256": sha256_bytes(b_bytes),
                        "patched_sha256": sha256_bytes(p_bytes),
                    }
                check_records.append(rec)
        finally:
            with suppress(ReproPlanError):
                with worktree_metadata_lock(repo):
                    for wt in reversed(created):
                        with suppress(ReproPlanError):
                            run_git(repo, "worktree", "unlock", str(wt))
                        proc = subprocess.run(
                            [*GIT_PREFIX, "worktree", "remove", "--force", str(wt)],
                            cwd=repo,
                            env=stable_env(),
                            capture_output=True,
                            check=False,
                        )
                        if proc.returncode != 0:
                            cleanup_errors.append(proc.stderr.decode(errors="replace").strip() or f"exit {proc.returncode}")
                    with suppress(ReproPlanError):
                        run_git(repo, "worktree", "prune")
            if lease is not None:
                release_worktree_lease(lease)

        findings: list[dict[str, str]] = []
        gaps: list[dict[str, str]] = []
        controls_ok = True

        for rec in check_records:
            kind = rec["kind"]
            runs = rec["runs"]
            rec_gaps: list[str] = []
            for s, r in runs.items():
                if r["status"] != "completed":
                    rec_gaps.append(f"{s}: {r['status']} ({r.get('error') or 'failed'})")
                elif kind in MARKER_KINDS and r.get("marker") is not True:
                    rec_gaps.append(f"{s}: missing whole-line {REACHED_MARKER} on stdout (assertion not reached)")
            if not rec_gaps and "base" in runs and not runs["base"]["matched"]:
                if kind in MARKER_KINDS:
                    rec_gaps.append("base did not fail target assertion (reproduction missing)")
                else:
                    rec_gaps.append("base check failed before change")
            if not rec_gaps and kind == "control" and not runs["patched"]["matched"]:
                rec_gaps.append("patched control check failed")

            if rec_gaps:
                if kind == "control":
                    controls_ok = False
                for g in rec_gaps:
                    gaps.append({"check_id": rec["id"], "reason": g})
                continue

            beh_changed = kind == "behavior" and not rec.get("comparison", {}).get("matched", False)
            if not runs["patched"]["matched"] or beh_changed:
                findings.append(
                    {
                        "check_id": rec["id"],
                        "kind": kind,
                        "message": f"{kind} check failed post-change expectation",
                    }
                )

        if not controls_ok:
            for f in findings:
                gaps.append({"check_id": f["check_id"], "reason": "control check failure invalidates interpretation"})
            findings = []
        for cerr in cleanup_errors:
            gaps.append({"check_id": "cleanup", "reason": cerr})

        status = "incomplete" if gaps else ("failed" if findings else "passed")
        exit_code = 10 if gaps else (1 if findings else 0)
        result = {
            "schema_version": RESULT_SCHEMA_VERSION,
            "case_id": plan["case_id"],
            "status": status,
            "base_commit": base_sha,
            "patched_commit": patched_sha,
            "patch_sha256": plan["expected_patch_sha256"],
            "changed_files": changed,
            "checks": check_records,
            "findings": findings,
            "gaps": gaps,
        }
        (staged_out / "result.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")

        # Publish atomically as a single directory rename so partial files can never block a retry.
        existed_empty = False
        if output_dir.exists():
            if not output_dir.is_dir() or any(output_dir.iterdir()):
                raise ReproPlanError(f"output directory became non-empty before publish: {output_dir}")
            output_dir.rmdir()
            existed_empty = True
        try:
            os.replace(staged_out, output_dir)
        except OSError:
            if existed_empty and not output_dir.exists():
                with suppress(OSError):
                    output_dir.mkdir(exist_ok=True)
            raise
        return exit_code, result
    finally:
        if snap_root is not None:
            shutil.rmtree(snap_root, ignore_errors=True)
        for r in wt_roots:
            shutil.rmtree(r, ignore_errors=True)
        if staged_out is not None and staged_out.exists():
            shutil.rmtree(staged_out, ignore_errors=True)


# --------------------------------------------------------- CLI Commands


def _parse_cmd_arg(raw: str, label: str) -> list[str]:
    stripped = raw.strip()
    if stripped.startswith("["):
        try:
            arr = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise ReproPlanError(f"invalid JSON argv for {label}: {exc}") from exc
        if not isinstance(arr, list) or not arr or any(not isinstance(x, str) or not x for x in arr):
            raise ReproPlanError(f"{label} JSON argv must be a non-empty string array")
        return arr
    tokens = shlex.split(stripped)
    if not tokens:
        raise ReproPlanError(f"{label} command cannot be empty")
    return tokens


def cmd_scaffold(args: argparse.Namespace) -> int:
    out_p = Path(args.output).expanduser().resolve()
    if out_p.exists():
        raise ReproPlanError(f"refusing to overwrite existing plan: {out_p}")
    repo = resolve_repo_root(args.repo, Path.cwd())
    base_sha = resolve_commit(repo, args.base_ref)
    plan: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "case_id": args.case_id,
        "repository": os.path.relpath(repo, out_p.parent),
        "base_ref": args.base_ref,
        "expected_base_commit": base_sha,
        "checks": [],
    }
    if args.patched_ref:
        patched_sha = resolve_commit(repo, args.patched_ref)
        patch_bytes, changed = compute_ref_patch(repo, base_sha, patched_sha)
        plan["patched_ref"] = args.patched_ref
        plan["expected_patched_commit"] = patched_sha
    else:
        pf = Path(args.patch_file).expanduser().resolve()
        patch_bytes, changed = compute_file_patch(repo, pf)
        plan["patch_file"] = os.path.relpath(pf, out_p.parent)
    if not patch_bytes or not changed:
        raise ReproPlanError("diff between base and patched target is empty")
    plan["expected_patch_sha256"] = sha256_bytes(patch_bytes)
    plan["changed_files"] = changed
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(plan, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"plan": str(out_p), "base_commit": base_sha, "changed_files": changed}, indent=2))
    return 0


def cmd_validate_plan(args: argparse.Namespace) -> int:
    p = Path(args.plan).expanduser().resolve()
    plan = validate_plan_dict(json.loads(p.read_text(encoding="utf-8")))
    print(json.dumps({"valid": True, "case_id": plan["case_id"], "checks": len(plan["checks"])}, indent=2))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    p = Path(args.plan).expanduser().resolve()
    plan = validate_plan_dict(json.loads(p.read_text(encoding="utf-8")))
    code, res = execute_plan_dict(
        plan,
        plan_anchor_dir=p.parent,
        output_dir=Path(args.output).expanduser().resolve(),
        allow_env=args.allow_env,
    )
    print(json.dumps({"status": res["status"], "findings": res["findings"], "gaps": res["gaps"]}, indent=2))
    return code


def cmd_quick(args: argparse.Namespace) -> int:
    repo = resolve_repo_root(args.repo, Path.cwd())
    base_sha = resolve_commit(repo, args.base_ref)
    repro_argv = _parse_cmd_arg(args.repro_cmd, "--repro-cmd")
    control_argv = _parse_cmd_arg(args.control_cmd, "--control-cmd") if args.control_cmd else [sys.executable, "-c", "print('control-ok')"]

    checks: list[dict[str, Any]] = [
        {"id": "01-control", "kind": "control", "rationale": "harness sanity control", "argv": control_argv},
        {"id": "02-repro", "kind": "repro", "rationale": "RED on base (after REPRO_REACHED), GREEN on patched", "argv": repro_argv},
    ]
    if args.regression_cmd:
        checks.append(
            {
                "id": "03-regression",
                "kind": "regression",
                "rationale": "GREEN on both base and patched",
                "argv": _parse_cmd_arg(args.regression_cmd, "--regression-cmd"),
            }
        )

    plan: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "case_id": args.case_id,
        "repository": str(repo),
        "base_ref": args.base_ref,
        "expected_base_commit": base_sha,
        "checks": checks,
    }
    if args.patched_ref:
        patched_sha = resolve_commit(repo, args.patched_ref)
        patch_bytes, changed = compute_ref_patch(repo, base_sha, patched_sha)
        plan["patched_ref"] = args.patched_ref
        plan["expected_patched_commit"] = patched_sha
    else:
        pf = Path(args.patch_file).expanduser().resolve()
        patch_bytes, changed = compute_file_patch(repo, pf)
        plan["patch_file"] = str(pf)
    if not patch_bytes or not changed:
        raise ReproPlanError("diff between base and patched target is empty")
    plan["expected_patch_sha256"] = sha256_bytes(patch_bytes)
    plan["changed_files"] = changed

    validated = validate_plan_dict(plan)
    out_dir = Path(args.output).expanduser().resolve()
    code, res = execute_plan_dict(
        validated,
        plan_anchor_dir=Path.cwd(),
        output_dir=out_dir,
        allow_env=args.allow_env,
    )
    print(json.dumps({"status": res["status"], "result": str(out_dir / "result.json"), "findings": res["findings"], "gaps": res["gaps"]}, indent=2))
    return code


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Side-blind dual-worktree pre-change vs post-change reproduction verifier."
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    pq = sub.add_parser("quick", help="Run a one-shot dual-worktree repro (RED->GREEN with REPRO_REACHED)")
    pq.add_argument("--repo", default=".", help="Git repository root")
    pq.add_argument("--base-ref", required=True, help="Pre-change git ref")
    grp_q = pq.add_mutually_exclusive_group(required=True)
    grp_q.add_argument("--patched-ref", help="Post-change git ref")
    grp_q.add_argument("--patch-file", help="Post-change unified diff file")
    pq.add_argument("--repro-cmd", required=True, help="JSON argv array or direct command (must print REPRO_REACHED on stdout)")
    pq.add_argument("--control-cmd", help="Optional control JSON argv array or command")
    pq.add_argument("--regression-cmd", help="Optional regression JSON argv array or command")
    pq.add_argument("--case-id", default="spike-repro")
    pq.add_argument("--output", required=True, help="Empty evidence output directory")
    pq.add_argument("--allow-env", action="append", default=[])

    ps = sub.add_parser("scaffold", help="Pin commits/patch SHA-256 and write a JSON plan skeleton")
    ps.add_argument("--repo", required=True)
    ps.add_argument("--base-ref", required=True)
    grp_s = ps.add_mutually_exclusive_group(required=True)
    grp_s.add_argument("--patched-ref")
    grp_s.add_argument("--patch-file")
    ps.add_argument("--case-id", default="repro-validation")
    ps.add_argument("--output", required=True)

    pv = sub.add_parser("validate-plan", help="Validate a JSON plan file")
    pv.add_argument("--plan", required=True)

    pr = sub.add_parser("run", help="Execute a JSON plan across isolated detached worktrees")
    pr.add_argument("--plan", required=True)
    pr.add_argument("--output", required=True)
    pr.add_argument("--allow-env", action="append", default=[])

    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        dispatch = {
            "quick": cmd_quick,
            "scaffold": cmd_scaffold,
            "validate-plan": cmd_validate_plan,
            "run": cmd_run,
        }
        return dispatch[args.cmd](args)
    except (ReproPlanError, json.JSONDecodeError, OSError) as exc:
        print(f"dual-worktree-repro: error: {exc}", file=sys.stderr)
        return 64


if __name__ == "__main__":
    sys.exit(main())
