#!/usr/bin/env python3
"""Fail-closed local development & deployment CLI for Grimoire (Option A).

Keeps a local Grimoire checkout (typically `main`) as the Single Source of Truth:
  - Runs offline benchmark hygiene & specialists audits before deploying.
    Exact counts require both the tiktoken package and local encoding data.
  - Verifies `meta_skill` (`ms`) indexes `<repo>/skills` directly and detects stale
    duplicate Grimoire copies in sibling `ms` global skill paths.
  - Syncs `<repo>/specialists/*.md` <-> `~/.intent/specialists/` (with drift checks,
    `--preserve-local-models`, and pull-back support).
  - Compares Pi extensions by default; audited installation and strict checks are opt-in.
  - Refreshes the local `ms` index via `ms index --force`.

Usage:
  python3 tools/deploy_local.py deploy [--dry-run] [--preserve-local-models] [--dedup-stale] [--prune] [--intent-bridge] [--sync-pi-extensions]
  python3 tools/deploy_local.py check [--preserve-local-models] [--intent-bridge] [--require-pi-extensions]
  python3 tools/deploy_local.py check --intent-bridge-only
  python3 tools/deploy_local.py pull-specialists [--dry-run]
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import importlib.util
import io
import json
import os
import platform
import re
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import tomllib
from collections.abc import Collection
from contextlib import contextmanager
from importlib.util import find_spec
from pathlib import Path
from typing import Any
from uuid import uuid4

if __package__:
    try:
        from tools import sync_upstream
    except ModuleNotFoundError:  # standalone copy: only --intent-bridge-only needs no upstream module
        sync_upstream = None
else:
    try:
        import sync_upstream
    except ModuleNotFoundError:
        sync_upstream = None


UPSTREAM_MODULE_ISSUE = "upstream lock: tools/sync_upstream.py is required next to deploy_local.py"
MODEL_ROUTING_KEYS = ("codingAgent", "model", "reasoningEffort", "modelOptions")
_BENCHMARK_MOD_CACHE: dict[tuple[str, int], Any] = {}


def discover_repo_root(explicit: str | None, *, allow_cwd: bool = True) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    here = Path(__file__).resolve()
    for p in [here.parent, *here.parents]:
        if (p / "skills").is_dir() and (p / "specialists").is_dir():
            return p
    if not allow_cwd:
        raise BridgeError("locate this script in a Grimoire checkout or pass --repo")
    return Path.cwd().resolve()


def default_ms_config_path() -> Path:
    mac_cfg = Path.home() / "Library" / "Application Support" / "ms" / "config.toml"
    if mac_cfg.is_file():
        return mac_cfg
    return Path.home() / ".config" / "ms" / "config.toml"


def parse_ms_global_paths(config_path: Path) -> list[Path]:
    """Extract `global = [...]` entries under `[skill_paths]` using stdlib tomllib."""
    if not config_path.is_file():
        return []
    try:
        data = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return []
    skill_paths = data.get("skill_paths")
    items = skill_paths.get("global") if isinstance(skill_paths, dict) else None
    if not isinstance(items, list):
        return []
    return [Path(x).expanduser().resolve() for x in items if isinstance(x, str)]


def list_repo_skill_names(repo: Path) -> list[str]:
    skills_dir = repo / "skills"
    if not skills_dir.is_dir():
        return []
    return sorted(
        p.name for p in skills_dir.iterdir() if p.is_dir() and (p / "SKILL.md").is_file()
    )


def find_stale_duplicates(repo: Path, ms_global_paths: list[Path]) -> list[Path]:
    repo_skills_dir = (repo / "skills").resolve()
    repo_names = set(list_repo_skill_names(repo))
    dupes: list[Path] = []
    for gp in ms_global_paths:
        if gp == repo_skills_dir or not gp.is_dir():
            continue
        for name in sorted(repo_names):
            cand = gp / name
            if cand.exists():
                dupes.append(cand)
    return dupes


def _load_benchmark_module(bench: Path) -> Any:
    resolved = bench.resolve()
    key = (str(resolved), resolved.stat().st_mtime_ns)
    cached = _BENCHMARK_MOD_CACHE.get(key)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location("_grimoire_skill_benchmark", resolved)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load benchmark module from {bench}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    _BENCHMARK_MOD_CACHE.clear()
    _BENCHMARK_MOD_CACHE[key] = mod
    return mod


def _can_audit_in_process(env: dict[str, str] | None) -> bool:
    return env is None and find_spec("tiktoken") is not None


def _run_benchmark_in_process(bench: Path, argv: list[str], shared_tokenizer: Any = None) -> tuple[int, str]:
    bm = _load_benchmark_module(bench)
    parser = bm.build_parser()
    parsed = parser.parse_args(argv)
    buf = io.StringIO()
    err_buf = io.StringIO()
    from contextlib import redirect_stderr, redirect_stdout
    from unittest.mock import patch as _patch

    ctx = _patch.object(bm, "Tokenizer", return_value=shared_tokenizer) if shared_tokenizer is not None else None
    try:
        with redirect_stdout(buf), redirect_stderr(err_buf):
            if ctx is not None:
                with ctx:
                    rc = parsed.func(parsed)
            else:
                rc = parsed.func(parsed)
    except Exception as exc:
        rc = 1
        err_buf.write(f"{exc}\n")
    combined = "\n".join(s.strip() for s in (buf.getvalue(), err_buf.getvalue()) if s.strip())
    return rc, combined


def run_specialist_audit(
    repo: Path,
    *,
    env: dict[str, str] | None = None,
    read_only: bool = False,
) -> str | None:
    bench = repo / "tools" / "skill-benchmark" / "benchmark.py"
    if not bench.is_file():
        return f"Missing benchmark CLI: {bench}"

    if _can_audit_in_process(env):
        rc, diagnostic = _run_benchmark_in_process(bench, ["audit-specialists", "--repo", str(repo)])
        if rc != 0:
            return f"audit-specialists failed (exit {rc}):\n{diagnostic}"
        return None

    hint = ""
    if find_spec("tiktoken") is not None:
        python = [sys.executable]
    elif read_only:
        return "Read-only audit requires an interpreter with tiktoken already installed."
    elif (uv := shutil.which("uv")) is not None:
        python = [uv, "run", "--offline", "--no-project", "--with", "tiktoken", "python"]
        hint = "\nIf the tiktoken package is not cached, prepare it via uv run --with tiktoken before deploying offline."
    else:
        return "audit-specialists requires exact tiktoken counts; install tiktoken or use uv run --with tiktoken."
    proc = subprocess.run(
        [*python, str(bench), "audit-specialists", "--repo", str(repo)],
        capture_output=True, text=True, env=env,
    )
    if proc.returncode != 0:
        diagnostic = "\n".join(s.strip() for s in (proc.stdout, proc.stderr) if s.strip())
        if "SPECIALISTS_HYGIENE_AUDIT:" in proc.stdout:
            hint = ""
        return f"audit-specialists failed (exit {proc.returncode}):\n{diagnostic}{hint}"
    return None


def run_repo_audits(
    repo: Path,
    *,
    env: dict[str, str] | None = None,
    read_only: bool = False,
) -> tuple[bool, list[str]]:
    bench = repo / "tools" / "skill-benchmark" / "benchmark.py"
    if not bench.is_file():
        return False, [f"Missing benchmark CLI: {bench}"]
    errors: list[str] = []

    suites_dir = repo / "tools" / "skill-benchmark" / "suites"
    suites = sorted(suites_dir.glob("*.json")) if suites_dir.is_dir() else []

    if _can_audit_in_process(env):
        try:
            bm = _load_benchmark_module(bench)
            shared_tok = bm.Tokenizer()
        except Exception as exc:
            return False, [f"audit initialization failed:\n{exc}"]
        for suite in suites:
            for subcmd in ("validate-suite", "audit"):
                rc, diagnostic = _run_benchmark_in_process(
                    bench, [subcmd, "--repo", str(repo), "--suite", str(suite)], shared_tokenizer=shared_tok
                )
                if rc != 0:
                    errors.append(f"{subcmd} failed for {suite.name}:\n{diagnostic}")
        rc, spec_diag = _run_benchmark_in_process(
            bench, ["audit-specialists", "--repo", str(repo)], shared_tokenizer=shared_tok
        )
        if rc != 0:
            errors.append(f"audit-specialists failed (exit {rc}):\n{spec_diag}")
        return not errors, errors

    for suite in suites:
        for subcmd in ("validate-suite", "audit"):
            proc = subprocess.run(
                [sys.executable, str(bench), subcmd, "--repo", str(repo), "--suite", str(suite)],
                capture_output=True,
                text=True,
                env=env,
            )
            if proc.returncode != 0:
                errors.append(f"{subcmd} failed for {suite.name}:\n{proc.stdout.strip() or proc.stderr.strip()}")

    specialist_error = run_specialist_audit(repo, env=env, read_only=read_only)
    if specialist_error:
        errors.append(specialist_error)

    return not errors, errors


def _split_frontmatter_lines(text: str) -> tuple[list[str], str] | None:
    normalized = text.replace("\r\n", "\n")
    if not normalized.startswith("---\n"):
        return None
    end_idx = normalized.find("\n---", 4)
    if end_idx == -1:
        return None
    after = normalized[end_idx + 4:]
    if after and not after.startswith("\n"):
        return None
    header_lines = normalized[4:end_idx].split("\n")
    return header_lines, after


def merge_preserved_specialist_models(repo_text: str, local_text: str) -> str:
    """Keep repo prompt/metadata authoritative while preserving local model-routing keys."""
    repo_parts = _split_frontmatter_lines(repo_text)
    local_parts = _split_frontmatter_lines(local_text)
    if repo_parts is None or local_parts is None:
        return repo_text

    repo_lines, repo_after = repo_parts
    local_lines, _ = local_parts

    key_pattern = re.compile(r"^([A-Za-z][A-Za-z0-9_]*)\s*:")

    def blocks(lines: list[str]):
        start = 0
        while start < len(lines):
            line = lines[start]
            match = key_pattern.match(line)
            key = match.group(1) if match else None
            end = start + 1
            if key in MODEL_ROUTING_KEYS:
                # A top-level YAML key can own a multiline value.
                while end < len(lines) and lines[end].startswith((" ", "\t", "- ")):
                    end += 1
            yield key, lines[start:end]
            start = end

    local_models = {key: block for key, block in blocks(local_lines) if key in MODEL_ROUTING_KEYS}
    if not local_models:
        return repo_text

    merged_lines: list[str] = []
    seen_keys: set[str] = set()
    insert_at = 0
    for key, block in blocks(repo_lines):
        if key in MODEL_ROUTING_KEYS:
            seen_keys.add(key)
            merged_lines.extend(local_models.get(key, block))
            insert_at = len(merged_lines)
        else:
            merged_lines.extend(block)

    extras = [line for key in MODEL_ROUTING_KEYS if key not in seen_keys for line in local_models.get(key, [])]
    if extras:
        if not seen_keys:
            insert_at = len(merged_lines)
        merged_lines[insert_at:insert_at] = extras

    return "---\n" + "\n".join(merged_lines) + "\n---" + repo_after


def expected_specialist_bytes(src_path: Path, dst_path: Path | None, *, preserve_local_models: bool) -> bytes:
    raw_src = src_path.read_bytes()
    if not preserve_local_models or dst_path is None or not dst_path.is_file():
        return raw_src
    try:
        src_text = raw_src.decode("utf-8")
        dst_text = dst_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return raw_src
    return merge_preserved_specialist_models(src_text, dst_text).encode("utf-8")


def compare_specialists(
    repo: Path,
    target_dir: Path,
    *,
    preserve_local_models: bool = False,
) -> dict[str, list[str]]:
    src_dir = repo / "specialists"
    src_files = {p.name: p for p in sorted(src_dir.glob("*.md"))}
    dst_files = {p.name: p for p in sorted(target_dir.glob("*.md"))} if target_dir.is_dir() else {}

    missing: list[str] = []
    modified: list[str] = []
    unchanged: list[str] = []
    extra: list[str] = sorted(set(dst_files) - set(src_files))

    for name, sp in src_files.items():
        dp = dst_files.get(name)
        if dp is None:
            missing.append(name)
        elif expected_specialist_bytes(sp, dp, preserve_local_models=preserve_local_models) != dp.read_bytes():
            modified.append(name)
        else:
            unchanged.append(name)

    return {
        "missing": missing,
        "modified": modified,
        "unchanged": unchanged,
        "extra": extra,
    }


def report_pi_extensions(repo: Path, configured_dir: str) -> list[str]:
    """Report the opt-in extension inventory; return drift in installed copies only."""
    pi_dir = Path(configured_dir).expanduser().resolve()
    sources = sorted((repo / "pi-extensions").glob("*.ts"))
    uninstalled, drift = [], []
    for source in sources:
        installed = pi_dir / source.name
        if not installed.is_file():
            uninstalled.append(source.name)
        elif source.read_bytes() != installed.read_bytes():
            drift.append(f"Pi extensions: DRIFTED vs {pi_dir}: {source.name}")

    print(f"Pi extensions:   {pi_dir} ({len(sources) - len(uninstalled)} installed file(s) compared)")
    for name in uninstalled:
        print(f"  Pi extensions: NOT INSTALLED (optional): {name}")
    return drift


def atomic_write_regular_file(directory: Path, name: str, data: bytes, mode: int = 0o644) -> None:
    target = directory / name
    if target.is_symlink() or (target.exists() and not stat.S_ISREG(target.lstat().st_mode)):
        raise ValueError(f"{name}: expected a regular file")
    with tempfile.NamedTemporaryFile(dir=directory, prefix=".pi-sync-", delete=False) as tmp:
        tmp_path = Path(tmp.name)
        try:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            os.chmod(tmp_path, mode)
            os.replace(tmp_path, target)
        finally:
            tmp_path.unlink(missing_ok=True)


@contextmanager
def pi_target_directory(path: Path, *, create: bool):
    """Walk by directory descriptors; no configured component may redirect writes."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(path.anchor, flags)
    try:
        for component in path.parts[1:]:
            try:
                child = os.open(component, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    yield None
                    return
                os.mkdir(component, dir_fd=fd)
                child = os.open(component, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def pi_target_bytes(fd: int | None, name: str) -> bytes | None:
    if fd is None:
        return None
    try:
        target = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except FileNotFoundError:
        return None
    with os.fdopen(target, "rb") as installed:
        if not stat.S_ISREG(os.fstat(installed.fileno()).st_mode):
            raise ValueError(f"{name}: expected a regular file")
        return installed.read()


def replace_pi_extension(fd: int, name: str, data: bytes) -> None:
    scratch = f".pi-sync-{uuid4().hex}"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    dest = os.open(scratch, flags, 0o644, dir_fd=fd)
    published = False
    try:
        with os.fdopen(dest, "wb") as f:
            f.write(data)
        os.replace(scratch, name, src_dir_fd=fd, dst_dir_fd=fd)
        published = True
    finally:
        if not published:
            os.unlink(scratch, dir_fd=fd)


def require_or_sync_pi_extensions(repo: Path, configured_dir: str, *, sync: bool = False,
                                  dry: bool = False) -> list[str]:
    path = Path(os.path.abspath(Path(configured_dir).expanduser()))
    sources = sorted((repo / "pi-extensions").glob("*.ts"))
    if not sources:
        return ["Pi extensions: no repo-owned .ts sources found"]
    if not all(hasattr(os, flag) for flag in ("O_NOFOLLOW", "O_DIRECTORY", "O_NONBLOCK")):
        return ["Pi extensions: safe no-follow directory access is unavailable"]
    try:
        source_bytes = {}
        for source in sources:
            with open_regular(source) as regular:
                source_bytes[source.name] = regular.read()
        with pi_target_directory(path, create=sync and not dry) as fd:
            changes = []
            for name, data in source_bytes.items():
                installed = pi_target_bytes(fd, name)
                if installed != data:
                    changes.append((name, data, installed is None))
            if not sync:
                return [f"Pi extensions: {'MISSING' if missing else 'DRIFTED'}: {path / name}"
                        for name, _, missing in changes]
            for name, data, missing in changes:
                action = "CREATE" if missing else "UPDATE"
                print(f"  [{action}{'/DRY' if dry else ''}] {path / name}")
                if not dry:
                    assert fd is not None
                    replace_pi_extension(fd, name, data)
            print(f"Pi extensions sync: {'planned' if dry else 'written'}={len(changes)}, "
                  f"unchanged={len(sources) - len(changes)}")
            return []
    except (OSError, ValueError, BridgeError) as error:
        return [f"Pi extensions: cannot safely access {path}: {error}"]


BRIDGE_NAME = "intent-bridge"
BRIDGE_RECEIPT = ".deploy-receipt.json"
BRIDGE_PROBE_TIMEOUT_S = 10
BRIDGE_PROBE_REAP_TIMEOUT_S = 1
BRIDGE_PROBE_GROUP_TIMEOUT_S = 1
BRIDGE_PROBE_MAX_FRAME = 1024 * 1024
BRIDGE_MCP_PROTOCOL = "2025-11-25"
BRIDGE_WORKER_TOOLS = frozenset({"read_handoff", "claim_handoff", "read_notes", "settle_handoff"})
BRIDGE_V2_TOOLS = BRIDGE_WORKER_TOOLS | {"read_note", "append_note"}
BRIDGE_MANIFESTS = ("package.json", "package-lock.json", "tsconfig.json")
DEFAULT_INTENTD = "/Applications/Intent.app/Contents/Resources/intentd/intentd"
IO_CHUNK_BYTES = 1024 * 1024


class BridgeError(Exception):
    """A safe diagnostic: fixed text and bounded, escaped package-relative labels only."""


def valid_inventory_path(name: str) -> bool:
    return ("\\" not in name and "\0" not in name and not re.match(r"^[A-Za-z]:", name)
            and all(part not in ("", ".", "..") for part in name.split("/")))


def bridge_label(name: str) -> str:
    if not valid_inventory_path(name):
        return "<invalid path>"
    escaped = json.dumps(name, ensure_ascii=True)[1:-1]
    return escaped if len(escaped) <= 160 else escaped[:77] + "..." + escaped[-80:]


def absolute_path(value: object) -> bool:
    return isinstance(value, str) and "\0" not in value and Path(value).is_absolute()


def executable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


@contextmanager
def open_regular(path: Path):
    # O_NOFOLLOW closes the lstat/open race at the final component.
    if not hasattr(os, "O_NOFOLLOW"):
        raise BridgeError("this platform does not support safe no-follow file access")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise BridgeError("expected a regular file")
        yield source


def reject_json_constant(_value: str):
    raise ValueError("non-JSON numeric constant")


def unique_json_object(pairs: list[tuple[str, object]]) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON property")
    return obj


def bridge_policy(home: Path) -> str:
    try:
        if "INTENT_BRIDGE_WORKSPACE_ALLOWLIST" in os.environ:
            raise ValueError
        with open_regular(home / ".config" / BRIDGE_NAME / "config.json") as source:
            if stat.S_IMODE(os.fstat(source.fileno()).st_mode) != 0o600:
                raise ValueError
            config = json.loads(source.read().decode("utf-8"), parse_constant=reject_json_constant,
                                object_pairs_hook=unique_json_object)
        keys = {"schemaVersion", "workspaceScope", "intentdBin", "intentdDataDir", "leaseDir"}
        if (not isinstance(config, dict) or config.keys() - keys
                or isinstance(config.get("schemaVersion"), bool) or config.get("schemaVersion") != 1
                or any(not absolute_path(config[key]) for key in
                       ("intentdBin", "intentdDataDir", "leaseDir") if key in config)):
            raise ValueError
        scope = config.get("workspaceScope")
        if not isinstance(scope, dict):
            raise ValueError
        if scope.get("mode") == "allowlist":
            ids = scope.get("workspaceIds")
            # Match JavaScript String.trim() in the bridge's strict schema.
            whitespace = " \t\v\f\r\n\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
            if scope.keys() != {"mode", "workspaceIds"} or not isinstance(ids, list) or any(
                not isinstance(item, str) or not item or "\0" in item or item.strip(whitespace) != item
                for item in ids
            ):
                raise ValueError
        elif scope != {"mode": "unrestricted"}:
            raise ValueError
    except (BridgeError, OSError, ValueError, RecursionError):
        raise BridgeError("invalid or missing v1 policy (expected a regular 0600 config.json)") from None
    print("INTENT_BRIDGE: policy verified")
    intentd = config.get("intentdBin", DEFAULT_INTENTD if sys.platform == "darwin" else None)
    if not intentd or not executable(Path(intentd)):
        raise BridgeError("policy requires an executable absolute intentdBin")
    return scope["mode"]


def file_digest(source, copy=None) -> str:
    digest = hashlib.sha256()
    for data in iter(lambda: source.read(IO_CHUNK_BYTES), b""):
        digest.update(data)
        if copy is not None:
            copy.write(data)
    return digest.hexdigest()


def hash_file(path: Path) -> str:
    with open_regular(path) as source:
        return file_digest(source)


def npm_install_files(root: Path) -> set[str]:
    """Capture npm's output once, immediately after a clean ci, never on preflight."""
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise BridgeError("expected a regular node_modules directory")

    def visit(folder: Path):
        for path in folder.iterdir():
            if stat.S_ISDIR(path.lstat().st_mode):
                yield from visit(path)
            else:
                yield path.relative_to(root).as_posix()

    return set(visit(root))


def file_inventory(root: Path, names: Collection[str]) -> dict[str, str]:
    """Read only declared paths. Receipt keys cannot redirect reads through parent links."""
    files = {}
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise BridgeError(f"expected a regular directory: {root.name}")
    checked = {root}
    for name in sorted(names):
        if not valid_inventory_path(name):
            raise BridgeError(f"invalid path in {root.name} inventory")
        folder = root
        for part in name.split("/")[:-1]:
            folder = folder / part
            if folder not in checked:
                if not stat.S_ISDIR(folder.lstat().st_mode):
                    label = bridge_label(folder.relative_to(root.parent).as_posix())
                    raise BridgeError(f"expected a regular directory: {label}")
                checked.add(folder)
        path = root / name
        mode = path.lstat().st_mode
        if stat.S_ISREG(mode):
            files[name] = f"{stat.S_IMODE(mode):o}:{hash_file(path)}"
        elif root.name == "node_modules" and stat.S_ISLNK(mode) and path.parent == root / ".bin":
            problem = f"invalid npm executable link: node_modules/{bridge_label(name)}"
            try:
                target = path.resolve(strict=True)
            except (OSError, RuntimeError) as error:
                raise BridgeError(problem) from error
            if (not target.is_relative_to(root) or target.relative_to(root).as_posix() not in names
                    or not executable(target)):
                raise BridgeError(problem)
            files[name] = "link:" + os.readlink(path)
        else:
            raise BridgeError(f"unexpected non-regular file: {root.name}/{bridge_label(name)}")
    return files


def bridge_inputs(package: Path, saved: dict | None = None) -> dict:
    manifests = {name: hash_file(package / name) for name in BRIDGE_MANIFESTS}
    npm_config = package / ".npmrc"
    if npm_config.exists() or npm_config.is_symlink():
        manifests[npm_config.name] = hash_file(npm_config)
    config = read_bridge_json(package, "tsconfig.json")
    if not isinstance(config, dict):
        raise BridgeError("invalid tsconfig.json")
    sources = config.get("files")
    if saved is not None and saved["schema"] == 1:
        # Pre-manifest builds already recorded their exact source paths.
        if sources is not None or config.get("include") != ["src/**/*.ts"]:
            raise BridgeError(f"obsolete dist/{BRIDGE_RECEIPT} for tsconfig.json")
        sources = ["src/" + name for name in saved["inputs"]["src"]]
    if (not isinstance(sources, list) or "src/index.ts" not in sources
            or any(not isinstance(name, str) or not name.startswith("src/") or not name.endswith(".ts")
                   for name in sources)):
        raise BridgeError("expected explicit bridge source files in tsconfig.json")
    names = [name.removeprefix("src/") for name in sources]
    return {"manifests": manifests, "src": file_inventory(package / "src", names)}


def bridge_scratch_root(*excluded: Path) -> Path:
    # tempfile's default-directory discovery can probe with a write before
    # returning a path. Select a safe parent before asking it to create anything.
    forbidden = tuple(path.resolve() for path in excluded)
    candidates = [os.environ.get(name) for name in ("TMPDIR", "TEMP", "TMP")]
    for value in (*candidates, "/tmp", "/var/tmp"):
        if absolute_path(value):
            root = Path(value).resolve()
            if (root.is_dir() and os.access(root, os.W_OK | os.X_OK)
                    and not any(root.is_relative_to(path) for path in forbidden)):
                return root
    raise BridgeError("no writable private scratch parent outside the checkout")


def bridge_read_environment(*, include_audit_cache: bool = True) -> dict[str, str]:
    # No inherited temp discovery, package-manager logging or preload environment.
    disabled = f"{os.devnull}/grimoire-read-only"
    env = {
        "PATH": os.environ.get("PATH", os.defpath),
        "HOME": disabled, "TMPDIR": disabled, "TEMP": disabled, "TMP": disabled,
        "XDG_CACHE_HOME": disabled, "XDG_CONFIG_HOME": disabled, "XDG_DATA_HOME": disabled,
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1", "PYTHONIOENCODING": "utf-8",
        "NODE_DISABLE_COMPILE_CACHE": "1",
        "NPM_CONFIG_CACHE": disabled, "NPM_CONFIG_USERCONFIG": os.devnull,
        "NPM_CONFIG_GLOBALCONFIG": f"{disabled}/npmrc",
        "NPM_CONFIG_LOGS_MAX": "0", "NPM_CONFIG_UPDATE_NOTIFIER": "false",
    }
    if include_audit_cache:
        # Audits validate warm encoding data by hash; the bridge itself never needs it.
        cache = os.environ.get("TIKTOKEN_CACHE_DIR", os.environ.get("DATA_GYM_CACHE_DIR", "/tmp/data-gym-cache"))
        env["TIKTOKEN_CACHE_DIR"] = str(Path(cache).resolve()) if cache else ""
    return env


def read_bridge_json(package: Path, name: str):
    try:
        with open_regular(package / name) as source:
            return json.loads(source.read().decode("utf-8"), parse_constant=reject_json_constant,
                              object_pairs_hook=unique_json_object)
    except (ValueError, RecursionError, BridgeError) as error:
        raise BridgeError(f"invalid file: {bridge_label(name)}") from error


def installed_dependencies(package: Path, names: Collection[str]) -> dict:
    lock = read_bridge_json(package, "package-lock.json")
    if (not isinstance(lock, dict) or lock.get("lockfileVersion") != 3
            or not isinstance(lock.get("packages"), dict)):
        raise BridgeError("unsupported npm lock format: package-lock.json")
    deps = file_inventory(package / "node_modules", names)
    for name, record in lock["packages"].items():
        if name == "":
            continue
        parts = name.split("/")
        if (parts[0] != "node_modules" or any(p in ("", ".", "..") for p in parts)
                or not isinstance(record, dict) or not isinstance(record.get("version"), str)):
            raise BridgeError("unsupported npm lock dependency in package-lock.json")
        path = name + "/package.json"
        if name[len("node_modules/"):] + "/package.json" not in deps:
            raise BridgeError(f"missing locked npm dependency: {bridge_label(path)}")
        manifest = read_bridge_json(package, path)
        if not isinstance(manifest, dict) or manifest.get("version") != record["version"]:
            raise BridgeError(f"incorrect locked npm dependency version: {bridge_label(path)}")
    return deps


def bridge_artifacts(package: Path, inputs: dict, dependencies: Collection[str]) -> dict:
    entry = package / "dist/index.js"
    if not stat.S_ISREG(entry.lstat().st_mode) or not executable(entry):
        raise BridgeError("dist/index.js must be a regular executable")
    outputs = [name.removesuffix(".ts") + ".js" for name in inputs["src"]]
    return {"dist": file_inventory(package / "dist", outputs),
            "dependencies": installed_dependencies(package, dependencies)}


def bridge_toolchain(package: Path, node: str, npm: str, read_env: dict[str, str]) -> dict:
    def version(command: list[str]) -> str:
        result = subprocess.run(command, cwd=package, env=read_env, capture_output=True, text=True,
                                check=True, timeout=10)
        return result.stdout.strip()

    node_version = version([node, "--version"]).removeprefix("v")
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][\w.+-]+)?", node_version) or int(node_version.split(".")[0]) < 20:
        raise BridgeError("Node 20 or later is required")
    npm_version = version([npm, "--version", "--logs-max=0", "--update-notifier=false"])
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][\w.+-]+)?", npm_version):
        raise BridgeError("npm version could not be verified")
    return {"node": node_version, "npm": npm_version,
            "platform": sys.platform, "machine": platform.machine()}


def bridge_file_error(package: Path, error: Exception) -> str:
    if isinstance(error, BridgeError):
        return str(error)
    if not isinstance(error, OSError):
        return "invalid build data"
    reason = "missing" if isinstance(error, FileNotFoundError) else "cannot read"
    if error.filename and Path(error.filename).is_relative_to(package):
        return f"{reason} {bridge_label(Path(error.filename).relative_to(package).as_posix())}"
    return f"{reason} build file"


def receipt_sections(receipt: dict) -> dict[str, dict]:
    return {"": receipt["inputs"]["manifests"], "src/": receipt["inputs"]["src"],
            "dist/": receipt["dist"], "node_modules/": receipt["dependencies"],
            "toolchain.": receipt["toolchain"]}


def dependency_paths_digest(names: Collection[str]) -> str:
    # Detect accidental truncation of the file list without rediscovering its neighbors.
    return hashlib.sha256(json.dumps(sorted(names), ensure_ascii=True).encode("ascii")).hexdigest()


def read_bridge_receipt(package: Path) -> dict:
    saved = read_bridge_json(package, f"dist/{BRIDGE_RECEIPT}")
    try:
        sections = receipt_sections(saved)
        if (type(saved["schema"]) is not int or saved["schema"] not in (1, 2)
                or not all(isinstance(files, dict) for files in sections.values())):
            raise TypeError
    except (KeyError, TypeError):
        raise BridgeError(f"invalid dist/{BRIDGE_RECEIPT}") from None
    names = saved["dependencies"]
    if any(not valid_inventory_path(name) for name in names):
        raise BridgeError(f"invalid path in dist/{BRIDGE_RECEIPT}")
    if saved["schema"] == 2 and saved.get("dependencyPathsSha256") != dependency_paths_digest(names):
        raise BridgeError(f"damaged dependency list in dist/{BRIDGE_RECEIPT}")
    return saved


def receipt_drift(saved: dict, current: dict) -> str:
    """Explain inequality, never use the diagnostic subset as the integrity gate."""
    details = []
    count = 0
    previous = receipt_sections(saved)
    for prefix, after in receipt_sections(current).items():
        before = previous[prefix]
        for name in sorted(before.keys() | after.keys()):
            if name not in before:
                change = "added"
            elif name not in after:
                change = "missing"
            elif before[name] != after[name]:
                change = "changed"
            else:
                continue
            count += 1
            if len(details) < 5:
                details.append(f"{change} {prefix}{bridge_label(name)}")
    if not details:
        return f"invalid dist/{BRIDGE_RECEIPT}"
    if count > len(details):
        details.append(f"{count - len(details)} more")
    return "; ".join(details)


def bridge_build_gate(package: Path, *, deploy: bool, dry: bool, read_env: dict[str, str]) -> tuple[str, str]:
    if package.resolve(strict=True) != package or not package.is_dir():
        raise BridgeError("expected a package directory inside this checkout")
    node, npm = shutil.which("node", path=read_env["PATH"]), shutil.which("npm", path=read_env["PATH"])
    if not node or not npm:
        raise BridgeError("Node 20 or later and npm are required on PATH")
    node, npm = str(Path(node).absolute()), str(Path(npm).absolute())
    launch = connector_command(node, package / "dist/index.js")
    if dry:
        bridge_inputs(package)
        print("INTENT_BRIDGE: plan only — reuse verified build or run npm ci --include=dev and npm run build")
        return node, launch

    receipt_path = package / "dist" / BRIDGE_RECEIPT
    toolchain = bridge_toolchain(package, node, npm, read_env)
    try:
        if not stat.S_ISDIR(receipt_path.parent.lstat().st_mode):
            raise BridgeError("expected a regular dist directory")
        saved = read_bridge_receipt(package)
        inputs = bridge_inputs(package, saved)
        current = {"schema": saved["schema"], "toolchain": toolchain, "inputs": inputs,
                   **bridge_artifacts(package, inputs, saved["dependencies"])}
        if saved["schema"] == 2:
            current["dependencyPathsSha256"] = saved["dependencyPathsSha256"]
        if saved == current:
            print("INTENT_BRIDGE: build verified (reused)")
            return node, launch
    except (BridgeError, OSError, ValueError, RecursionError) as error:
        if not deploy:
            detail = bridge_file_error(package, error)
            raise BridgeError(f"missing, damaged or stale build receipt, outputs or dependencies: {detail}") from error
        print("INTENT_BRIDGE: rebuilding because artifacts could not be verified")
    else:
        if not deploy:
            raise BridgeError(f"stale build receipt: {receipt_drift(saved, current)}")
        print("INTENT_BRIDGE: rebuilding because inputs or artifacts changed")

    inputs = bridge_inputs(package)
    dist = package / "dist"
    for location in (dist, package / "node_modules"):
        if location.is_symlink():
            raise BridgeError("build directories must not be symlinks")
    # Start with no old receipt or stray output. Publish only after both commands
    # and post-build verification succeed.
    mode = dist.lstat().st_mode if dist.exists() else None
    if mode is not None and stat.S_ISREG(mode):
        dist.unlink()
    elif mode is not None and stat.S_ISDIR(mode):
        shutil.rmtree(dist)
    elif mode is not None:
        raise BridgeError("dist must be a regular directory or stale regular file")
    scratch_root = bridge_scratch_root(package.parents[1])
    env = {key: value for key, value in os.environ.items() if key.upper() not in {
        "NODE_OPTIONS", "NODE_PATH", "NPM_CONFIG_NODE_OPTIONS",
    }}
    with tempfile.TemporaryDirectory(prefix="grimoire-bridge-npm-", dir=scratch_root) as cache:
        options = ["--prefix", str(package), "--cache", cache,
                   "--logs-max=0", "--update-notifier=false"]
        for command in (["ci", "--include=dev"], ["run", "build"]):
            try:
                subprocess.run([npm, *command, *options], cwd=package, env=env, check=True,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except subprocess.CalledProcessError as error:
                raise BridgeError(f"npm {' '.join(command)} failed (exit {error.returncode})") from None
            if command[0] == "ci":
                dependencies = npm_install_files(package / "node_modules")
    if bridge_inputs(package) != inputs:
        raise BridgeError("build inputs changed during npm execution")
    current = {"schema": 2, "toolchain": toolchain, "inputs": inputs,
               "dependencyPathsSha256": dependency_paths_digest(dependencies),
               **bridge_artifacts(package, inputs, dependencies)}
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=dist, delete=False) as receipt:
        temporary = Path(receipt.name)
        try:
            json.dump(current, receipt, sort_keys=True)
            receipt.flush()
            os.fsync(receipt.fileno())
            receipt.close()
            temporary.replace(receipt_path)
        finally:
            temporary.unlink(missing_ok=True)
    print("INTENT_BRIDGE: build verified (rebuilt)")
    return node, launch


def exchange_bridge_stdio(child: subprocess.Popen, reader: selectors.BaseSelector, deadline: float) -> None:
    reader.register(child.stdout, selectors.EVENT_READ)
    buffered = bytearray()

    def read_chunk() -> bytes:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not reader.select(remaining):
            raise BridgeError("stdio probe timed out")
        return os.read(child.stdout.fileno(), 65536)

    def send(method: str, params: dict, request_id: int | None = None):
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        if request_id is not None:
            message["id"] = request_id
        frame = (json.dumps(message) + "\n").encode("utf-8")
        if child.stdin.write(frame) != len(frame):
            raise BridgeError("incomplete stdio MCP request write")

    def result(request_id: int) -> dict:
        while b"\n" not in buffered:
            chunk = read_chunk()
            if not chunk:
                raise BridgeError("stdio bridge stopped before replying")
            buffered.extend(chunk)
            if len(buffered) > BRIDGE_PROBE_MAX_FRAME:
                raise BridgeError("stdio bridge returned an oversized frame")
        end = buffered.index(b"\n")
        message = json.loads(buffered[:end].decode("utf-8"),
                             object_pairs_hook=unique_json_object, parse_constant=reject_json_constant)
        del buffered[:end + 1]
        if (not isinstance(message, dict) or message.keys() != {"jsonrpc", "id", "result"}
                or message["jsonrpc"] != "2.0" or type(message["id"]) is not int
                or message["id"] != request_id or not isinstance(message["result"], dict)):
            raise BridgeError("invalid stdio JSON-RPC response")
        return message["result"]

    send("initialize", {"protocolVersion": BRIDGE_MCP_PROTOCOL, "capabilities": {},
                        "clientInfo": {"name": "grimoire-bridge-check", "version": "1"}}, 1)
    initialized = result(1)
    info, capabilities = initialized.get("serverInfo"), initialized.get("capabilities")
    if (initialized.get("protocolVersion") != BRIDGE_MCP_PROTOCOL or not isinstance(info, dict)
            or info.get("name") != BRIDGE_NAME or not isinstance(info.get("version"), str)
            or not info["version"] or not isinstance(capabilities, dict)
            or not isinstance(capabilities.get("tools"), dict)):
        raise BridgeError("invalid stdio MCP initialize response")
    send("notifications/initialized", {})
    send("tools/list", {}, 2)
    tools = result(2).get("tools")
    if not isinstance(tools, list):
        raise BridgeError("invalid stdio MCP tools list")
    names = set()
    for tool in tools:
        if not isinstance(tool, dict):
            raise BridgeError("invalid stdio MCP tool")
        name, schema = tool.get("name"), tool.get("inputSchema")
        if (not isinstance(name, str) or not name or name in names
                or not isinstance(schema, dict) or schema.get("type") != "object"):
            raise BridgeError("invalid stdio MCP tool")
        names.add(name)
    missing = sorted(BRIDGE_V2_TOOLS - names)
    if missing:
        raise BridgeError("missing required v2 tools: " + ", ".join(missing))

    try:
        child.stdin.close()
    except (OSError, ValueError) as error:
        raise BridgeError("stdio probe could not close child input") from error
    if buffered or read_chunk():
        raise BridgeError("unexpected stdio output after tools/list")


class DarwinWaitInfo(ctypes.Structure):
    # Darwin siginfo_t from <sys/signal.h>. Use native pointer/long alignment.
    _fields_ = [
        ("signo", ctypes.c_int), ("error", ctypes.c_int), ("code", ctypes.c_int),
        ("pid", ctypes.c_int), ("uid", ctypes.c_uint), ("status", ctypes.c_int),
        ("address", ctypes.c_void_p), ("value", ctypes.c_void_p), ("band", ctypes.c_long),
        ("reserved", ctypes.c_ulong * 7),
    ]


def darwin_bridge_launcher_exited(pid: int) -> bool:
    # Stock macOS Python may not expose waitid. Unlike a late NOTE_EXIT
    # subscription, WNOWAIT also observes an already-exited, unreaped child.
    waitid = ctypes.CDLL(None, use_errno=True).waitid
    waitid.argtypes = (ctypes.c_int, ctypes.c_uint, ctypes.POINTER(DarwinWaitInfo), ctypes.c_int)
    info = DarwinWaitInfo()
    flags = os.WEXITED | os.WNOWAIT | os.WNOHANG
    if waitid(os.P_PID, pid, ctypes.byref(info), flags) != 0:
        raise OSError(ctypes.get_errno(), "stdio launcher exit observation failed")
    return info.pid == pid and info.signo == signal.SIGCHLD

def darwin_bridge_group_pending(pgid: int) -> bool:
    list_group = ctypes.CDLL(None, use_errno=True).proc_listpgrppids
    list_group.argtypes = (ctypes.c_int, ctypes.c_void_p, ctypes.c_int)
    members = (ctypes.c_int * 128)()

    def has_helper() -> bool:
        count = list_group(pgid, members, ctypes.sizeof(members))
        if not 0 <= count < len(members):
            raise BridgeError("stdio process-group membership could not be read")
        # An enumerated helper is pending even if per-PID inspection already
        # returns ESRCH: its file descriptors may still be open.
        return any(pid != pgid for pid in members[:count])

    # The final complete scan must follow evidence that the launcher exited.
    return has_helper() or not darwin_bridge_launcher_exited(pgid) or has_helper()


def bridge_group_has_live_members(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except (ProcessLookupError, PermissionError):
        # Neither ESRCH nor EPERM proves a previously enumerated helper has
        # released resources; verify exit and membership with the kernel.
        pass

    system = platform.system()
    if system == "Darwin":
        return darwin_bridge_group_pending(pgid)
    if system == "Linux":
        if os.waitid(os.P_PID, pgid, os.WEXITED | os.WNOWAIT | os.WNOHANG) is None:
            return True
        for proc in Path("/proc").iterdir():
            if not proc.name.isdecimal() or proc.name == str(pgid):
                continue
            try:
                fields = (proc / "stat").read_bytes().rsplit(b")", 1)[1].split()
            except (FileNotFoundError, ProcessLookupError):
                continue
            if int(fields[2]) == pgid:
                return True
        return False
    raise BridgeError("stdio process-group inspection is unavailable on this platform")

def stop_bridge_group(pgid: int, *, graceful: bool) -> list[str]:
    # Keep the launcher unreaped until all group operations finish. A zombie
    # pins the original PGID even when a helper outlives the launcher.
    deadline = time.monotonic() + BRIDGE_PROBE_GROUP_TIMEOUT_S

    def quiescent(until: float) -> bool:
        while True:
            try:
                if not bridge_group_has_live_members(pgid):
                    return True
            except (OSError, ValueError, IndexError, AttributeError, BridgeError):
                return False
            remaining = until - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(0.01, remaining))

    if quiescent(min(deadline, time.monotonic() + (0.15 if graceful else 0))):
        return []
    issues = []
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pgid, sig)
        except OSError:
            # The group may have drained between inspection and signalling.
            if quiescent(time.monotonic()):
                return issues
            if sig == signal.SIGKILL:
                issues.append("stdio process-group signalling failed")
                try:
                    # Popen.kill() can reap via poll() before signalling.
                    os.kill(pgid, signal.SIGKILL)
                except ProcessLookupError:
                    pass  # Reap and group checks below still require evidence.
                except OSError:
                    issues.append("stdio child stop could not be confirmed")
        until = min(deadline, time.monotonic() + 0.20) if sig == signal.SIGTERM else deadline
        if quiescent(until):
            return issues
    return [*issues, "stdio process-group shutdown could not be confirmed"]


def cleanup_bridge_stdio(child: subprocess.Popen | None, reader: selectors.BaseSelector | None,
                         *, handshake_passed: bool) -> list[str]:
    issues = []
    if child is not None:
        issues.extend(stop_bridge_group(child.pid, graceful=handshake_passed))
        try:
            code = child.wait(timeout=BRIDGE_PROBE_REAP_TIMEOUT_S)
            if handshake_passed and code != 0:
                issues.append("stdio bridge did not exit cleanly")
        except (OSError, ValueError, subprocess.SubprocessError):
            issues.append("stdio child reap could not be confirmed")
        for name, stream in (("input", child.stdin), ("output", child.stdout)):
            if stream is not None and not stream.closed:
                try:
                    stream.close()
                except (OSError, ValueError):
                    issues.append(f"stdio child {name} could not be closed")
    if reader is not None:
        try:
            reader.close()
        except (OSError, ValueError):
            issues.append("stdio selector could not be closed")
    return issues

def probe_bridge_stdio(node: str, package: Path, home: Path, read_env: dict[str, str]) -> None:
    # The real home is needed to read the already-validated policy. Nothing
    # beyond MCP discovery is sent, and ambient preload/credential vars stay out.
    env = {**read_env, "HOME": str(home)}
    env.pop("TIKTOKEN_CACHE_DIR", None)
    deadline = time.monotonic() + BRIDGE_PROBE_TIMEOUT_S
    child = reader = None
    failure = None
    try:
        try:
            reader = selectors.DefaultSelector()
            child = subprocess.Popen([node, str(package / "dist/index.js")], cwd=package, env=env,
                                     bufsize=0, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, start_new_session=True)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise BridgeError("stdio probe could not start") from error
        exchange_bridge_stdio(child, reader, deadline)
    except BridgeError as error:
        failure = error
    except (ValueError, RecursionError):
        failure = BridgeError("invalid stdio JSON-RPC response")
    except (OSError, subprocess.SubprocessError):
        failure = BridgeError("stdio bridge stopped during handshake")
    finally:
        cleanup = cleanup_bridge_stdio(child, reader, handshake_passed=failure is None)

    if failure is not None:
        if cleanup:
            raise BridgeError(f"{failure}; " + "; ".join(cleanup)) from failure
        raise failure
    if cleanup:
        raise BridgeError("; ".join(cleanup))


def connector_command(node: str, entry: Path) -> str:
    def quote(value: str) -> str:
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise BridgeError("connector command paths must fit on one line")
        return '"' + "".join(("\\" if char in '\\"$`' else "") + char for char in value) + '"'

    return f"{quote(node)} {quote(str(entry))}"


def run_bridge_gates(repo: Path, read_env: dict[str, str], *, deploy: bool = False,
                     dry: bool = False) -> list[str]:
    package = repo / "mcps" / BRIDGE_NAME
    try:
        home = Path.home()
        bridge_policy(home)
        print("INTENT_BRIDGE: intentd executable verified")
        node, launch = bridge_build_gate(package, deploy=deploy, dry=dry, read_env=read_env)
        if not deploy:
            probe_bridge_stdio(node, package, home, read_env)
    except BridgeError as error:
        return [f"intent-bridge: {error}"]
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        return ["intent-bridge: package inputs, toolchain or npm build could not be verified"]
    if not deploy:
        print("INTENT_BRIDGE: stdio v2 tools verified: " + ", ".join(sorted(BRIDGE_V2_TOOLS)))
        print("INTENT_BRIDGE: server only; Gemini Task exposure not tested")
    print("Intent Bridge stdio command:")
    print(launch)
    return []


def discover_bridge_repo_root(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    repo = Path(__file__).resolve().parent.parent
    if not (repo / "mcps" / BRIDGE_NAME).is_dir():
        raise BridgeError("locate this script in a checkout containing mcps/intent-bridge or pass --repo")
    return repo


def cmd_check(args: argparse.Namespace) -> int:
    if args.intent_bridge_only:
        repo = discover_bridge_repo_root(args.repo)
        issues = run_bridge_gates(repo, bridge_read_environment(include_audit_cache=False))
        if issues:
            print(f"INTENT_BRIDGE_CHECK: FAIL ({len(issues)} issue(s))")
            for item in issues:
                print(f"  - {item}")
            return 1
        print("INTENT_BRIDGE_CHECK: PASS (0 issues)")
        return 0

    repo = discover_repo_root(args.repo, allow_cwd=not args.intent_bridge)
    target_dir = Path(args.specialists_dir).expanduser().resolve()
    ms_cfg = (Path(args.ms_config) if args.ms_config is not None else default_ms_config_path()).expanduser().resolve()
    preserve_models = bool(getattr(args, "preserve_local_models", False))
    issues: list[str] = []

    audit_env = bridge_read_environment() if args.intent_bridge else None
    specialist_error = run_specialist_audit(repo, env=audit_env, read_only=args.intent_bridge)
    if specialist_error:
        issues.append(specialist_error)

    diff = compare_specialists(repo, target_dir, preserve_local_models=preserve_models)
    for name in diff["missing"]:
        issues.append(f"specialists: MISSING in {target_dir}: {name}")
    for name in diff["modified"]:
        issues.append(f"specialists: DRIFTED vs {target_dir}: {name}")

    ms_globals = parse_ms_global_paths(ms_cfg)
    repo_skills = (repo / "skills").resolve()
    if repo_skills not in ms_globals:
        issues.append(f"ms config missing {repo_skills} in [skill_paths].global ({ms_cfg})")

    for dupe in find_stale_duplicates(repo, ms_globals):
        issues.append(f"stale duplicate Grimoire skill in sibling ms path: {dupe}")

    require_up = bool(getattr(args, "require_upstreams", False))
    has_up = (repo / "upstreams").exists() or (repo / "upstreams").is_symlink() or require_up
    upstream_issues = (
        [UPSTREAM_MODULE_ISSUE]
        if has_up and sync_upstream is None
        else sync_upstream.verify_repo_upstreams(repo, require_present=require_up)
        if has_up
        else []
    )
    issues.extend(upstream_issues)

    print(f"Repo:            {repo}")
    print(
        f"Specialists dir: {target_dir} "
        f"(synced={len(diff['unchanged'])}, missing={len(diff['missing'])}, "
        f"drifted={len(diff['modified'])}, extra={len(diff['extra'])})"
    )
    print(f"Specialist audit (budgets, hygiene, Pi guard sentinel parity): {'FAIL' if specialist_error else 'PASS'}")
    if has_up:
        print(f"Upstreams lock:  {'FAIL' if upstream_issues else 'PASS'}")
    if args.require_pi_extensions:
        issues.extend(require_or_sync_pi_extensions(repo, args.pi_extensions_dir))
    else:
        issues.extend(report_pi_extensions(repo, args.pi_extensions_dir))
    print(f"ms config:       {ms_cfg} (global_paths={len(ms_globals)})")
    if audit_env is not None:
        issues.extend(run_bridge_gates(repo, audit_env))
    if issues:
        print(f"DEPLOY_CHECK: FAIL ({len(issues)} issue(s))")
        for item in issues:
            print(f"  - {item}")
        return 1
    print("DEPLOY_CHECK: PASS (0 issues)")
    return 0


def cmd_deploy(args: argparse.Namespace) -> int:
    if args.sync_pi_extensions and args.skip_audit:
        print("Pi extensions: --sync-pi-extensions requires audits; remove --skip-audit.")
        return 1
    repo = discover_repo_root(args.repo, allow_cwd=not args.intent_bridge)
    target_dir = Path(args.specialists_dir).expanduser().resolve()
    ms_cfg = (Path(args.ms_config) if args.ms_config is not None else default_ms_config_path()).expanduser().resolve()
    dry = bool(args.dry_run)
    preserve_models = bool(getattr(args, "preserve_local_models", False))
    audit_env = bridge_read_environment() if args.intent_bridge else None

    # 1. Fail-closed offline audit & read-only upstream lock gate
    require_up = bool(getattr(args, "require_upstreams", False))
    if not args.skip_audit or args.intent_bridge or require_up:
        if sync_upstream is None:
            print("UPSTREAM LOCK FAILED — aborting local deploy (0 target files modified):")
            print(f"  - {UPSTREAM_MODULE_ISSUE}")
            return 1
        upstream_issues = sync_upstream.verify_repo_upstreams(repo, require_present=require_up)
        if upstream_issues:
            print("UPSTREAM LOCK FAILED — aborting local deploy (0 target files modified):")
            for err in upstream_issues:
                print(f"  - {err}")
            return 1
    if not args.skip_audit or args.intent_bridge:
        ok, errs = run_repo_audits(repo, env=audit_env, read_only=args.intent_bridge)
        if not ok:
            print("AUDIT FAILED — aborting local deploy (0 target files modified):")
            for err in errs:
                print(f"  - {err}")
            return 1
        print("AUDIT GATE: PASS")

    if audit_env is not None:
        issues = run_bridge_gates(repo, audit_env, deploy=True, dry=dry)
        if issues:
            for issue in issues:
                print(f"  - {issue}")
            return 1

    if args.sync_pi_extensions:
        issues = require_or_sync_pi_extensions(repo, args.pi_extensions_dir, sync=True, dry=dry)
        if issues:
            for issue in issues:
                print(f"  - {issue}")
            return 1
    elif dry:
        for issue in report_pi_extensions(repo, args.pi_extensions_dir):
            print(f"WARNING: {issue}")

    # 2. Sync specialists/*.md -> target_dir
    src_dir = repo / "specialists"
    diff = compare_specialists(repo, target_dir, preserve_local_models=preserve_models)
    if not dry:
        target_dir.mkdir(parents=True, exist_ok=True)
    for name in diff["missing"] + diff["modified"]:
        tag = "CREATE" if name in diff["missing"] else "UPDATE"
        print(f"  [{tag}{'/DRY' if dry else ''}] {target_dir / name}")
        if not dry:
            src_path = src_dir / name
            dst_path = target_dir / name
            payload = expected_specialist_bytes(src_path, dst_path, preserve_local_models=preserve_models)
            atomic_write_regular_file(target_dir, name, payload, 0o644)
    if args.prune:
        for name in diff["extra"]:
            print(f"  [PRUNE{'/DRY' if dry else ''}] {target_dir / name}")
            if not dry:
                (target_dir / name).unlink()
    print(
        f"Specialists sync: created={len(diff['missing'])}, updated={len(diff['modified'])}, "
        f"unchanged={len(diff['unchanged'])}, extra_preserved={0 if args.prune else len(diff['extra'])}"
    )

    # 3. Verify ms config & optionally deduplicate stale copies
    ms_globals = parse_ms_global_paths(ms_cfg)
    repo_skills = (repo / "skills").resolve()
    if repo_skills not in ms_globals:
        print(f"WARNING: ms config ({ms_cfg}) does not include {repo_skills} in [skill_paths].global")

    dupes = find_stale_duplicates(repo, ms_globals)
    if dupes:
        if args.dedup_stale:
            for dupe in dupes:
                print(f"  [DEDUP{'/DRY' if dry else ''}] removing stale duplicate {dupe}")
                if not dry:
                    if dupe.is_symlink() or dupe.is_file():
                        dupe.unlink()
                    else:
                        shutil.rmtree(dupe)
        else:
            print(
                f"WARNING: found {len(dupes)} stale duplicate Grimoire skill(s) in sibling ms paths "
                "(pass --dedup-stale to remove):"
            )
            for dupe in dupes:
                print(f"  - {dupe}")

    # 4. Refresh ms index
    if not args.skip_ms_index:
        ms_bin = shutil.which("ms")
        if not ms_bin:
            print("WARNING: `ms` binary not found on PATH; skipping `ms index --force`.")
        elif dry:
            print(f"  [MS_INDEX/DRY] would run: {ms_bin} index --force")
        else:
            proc = subprocess.run([ms_bin, "index", "--force"], capture_output=True, text=True)
            if proc.returncode != 0:
                print(f"MS INDEX FAILED (exit {proc.returncode}):\n{proc.stdout}\n{proc.stderr}")
                return 1
            print("MS INDEX: PASS")

    print("LOCAL DEPLOY: DONE" + (" (dry-run)" if dry else ""))
    return 0


def cmd_pull_specialists(args: argparse.Namespace) -> int:
    repo = discover_repo_root(args.repo)
    target_dir = Path(args.specialists_dir).expanduser().resolve()
    src_dir = repo / "specialists"
    dry = bool(args.dry_run)

    if not target_dir.is_dir():
        print(f"Specialists directory not found: {target_dir}")
        return 1

    pulled = 0
    for lp in sorted(target_dir.glob("*.md")):
        rp = src_dir / lp.name
        if not rp.exists() or rp.read_bytes() != lp.read_bytes():
            tag = "NEW" if not rp.exists() else "PULL"
            print(f"  [{tag}{'/DRY' if dry else ''}] {rp}")
            pulled += 1
            if not dry:
                shutil.copy2(lp, rp)
    print(f"Pulled {pulled} specialist file(s) from {target_dir} -> {src_dir}")

    if not dry and not args.skip_audit:
        specialist_error = run_specialist_audit(repo)
        if specialist_error:
            print(specialist_error)
            return 1
        print("Specialist audit: PASS")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Fail-closed local deploy & sync CLI for Grimoire.")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--repo", default=None, help="Grimoire repository root (default: auto-detected).")
        sp.add_argument(
            "--specialists-dir",
            default=str(Path.home() / ".intent" / "specialists"),
            help="Target Intent specialists directory (default: ~/.intent/specialists).",
        )
        sp.add_argument(
            "--ms-config",
            help="Path to meta_skill (`ms`) config.toml.",
        )

    def add_pi_extensions_dir(sp: argparse.ArgumentParser) -> None:
        sp.add_argument(
            "--pi-extensions-dir",
            default=str(Path.home() / ".pi" / "agent" / "extensions"),
            help="Pi extensions directory (default: ~/.pi/agent/extensions); writes require opt-in.",
        )

    pd = sub.add_parser(
        "deploy",
        help="Run audits, sync specialists, optionally deduplicate stale copies, and refresh ms index.",
    )
    add_common(pd)
    add_pi_extensions_dir(pd)
    pd.add_argument("--skip-audit", action="store_true", help="Skip offline benchmark/specialists audit gate.")
    pd.add_argument(
        "--preserve-local-models",
        action="store_true",
        help="Preserve existing codingAgent/model/reasoningEffort/modelOptions frontmatter in target specialists.",
    )
    pd.add_argument("--sync-pi-extensions", action="store_true", help="Install repo-owned .ts extensions after audits.")
    pd.add_argument("--prune", action="store_true", help="Remove extra .md files in target specialists dir not in repo.")
    pd.add_argument(
        "--dedup-stale",
        action="store_true",
        help="Remove stale duplicate Grimoire skill dirs in sibling ms global paths.",
    )
    pd.add_argument("--skip-ms-index", action="store_true", help="Skip running `ms index --force`.")
    pd.add_argument("--dry-run", action="store_true", help="Print planned actions without writing or deleting files.")
    pd.add_argument(
        "--intent-bridge",
        action="store_true",
        help="Validate policy and prepare the checkout's intent-bridge package.",
    )
    pd.add_argument(
        "--require-upstreams",
        action="store_true",
        help="Require upstreams/ directory and verified read-only upstream locks.",
    )
    pd.set_defaults(func=cmd_deploy)

    pc = sub.add_parser(
        "check",
        help="Check specialist audits, specialists sync, Pi extension drift, upstream locks, and ms config.",
    )
    add_common(pc)
    add_pi_extensions_dir(pc)
    pc.add_argument(
        "--preserve-local-models",
        action="store_true",
        help="Ignore local codingAgent/model/reasoningEffort/modelOptions differences in target specialists.",
    )
    pc.add_argument(
        "--intent-bridge",
        action="store_true",
        help="Also verify policy and the checkout's intent-bridge build.",
    )
    pc.add_argument(
        "--intent-bridge-only",
        action="store_true",
        help="Verify policy, build stamp and live stdio without specialist, Pi or ms checks.",
    )
    pc.add_argument(
        "--require-pi-extensions",
        action="store_true",
        help="Fail if a repo-owned Pi extension is missing or drifted.",
    )
    pc.add_argument(
        "--require-upstreams",
        action="store_true",
        help="Require upstreams/ directory and verified read-only upstream locks.",
    )
    pc.set_defaults(func=cmd_check)

    pp = sub.add_parser(
        "pull-specialists",
        help="Pull edited specialists from ~/.intent/specialists back into repo and audit.",
    )
    add_common(pp)
    pp.add_argument("--skip-audit", action="store_true", help="Skip audit-specialists after pulling.")
    pp.add_argument("--dry-run", action="store_true", help="Print planned pulls without editing repo files.")
    pp.set_defaults(func=cmd_pull_specialists)

    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        return args.func(args)
    except BridgeError as error:
        print(f"intent-bridge: {error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
