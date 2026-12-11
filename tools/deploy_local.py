#!/usr/bin/env python3
"""Fail-closed local development & deployment CLI for Grimoire (Option A).

Keeps a local Grimoire checkout (typically `main`) as the Single Source of Truth:
  - Runs offline benchmark hygiene & specialists audits before deploying.
    Exact counts require both the tiktoken package and local encoding data.
  - Verifies `meta_skill` (`ms`) indexes `<repo>/skills` directly and detects stale
    duplicate Grimoire copies in sibling `ms` global skill paths.
  - Syncs `<repo>/specialists/*.md` <-> `~/.intent/specialists/` (with drift checks
    and pull-back support).
  - Compares Pi extensions by default; audited installation and strict checks are opt-in.
  - Refreshes the local `ms` index via `ms index --force`.

Usage:
  python3 tools/deploy_local.py deploy [--dry-run] [--dedup-stale] [--prune] [--intent-bridge] [--sync-pi-extensions]
  python3 tools/deploy_local.py check [--intent-bridge] [--require-pi-extensions]
  python3 tools/deploy_local.py pull-specialists [--dry-run]
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import platform
from importlib.util import find_spec
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from uuid import uuid4
from pathlib import Path

if __package__:
    from tools import sync_upstream
else:
    import sync_upstream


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
    """Extract `global = [...]` entries under `[skill_paths]` without external TOML deps."""
    if not config_path.is_file():
        return []
    text = config_path.read_text(encoding="utf-8")
    in_section = False
    buf: list[str] = []
    collecting = False
    for raw in text.splitlines():
        line = re.sub(r"#.*$", "", raw).strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            in_section = line == "[skill_paths]"
            collecting = False
            continue
        if not in_section:
            continue
        if not collecting:
            m = re.match(r"^global\s*=\s*(.+)$", line)
            if m:
                rhs = m.group(1).strip()
                buf.append(rhs)
                if "]" in rhs:
                    break
                collecting = True
        else:
            buf.append(line)
            if "]" in line:
                break
    if not buf:
        return []
    try:
        items = ast.literal_eval(" ".join(buf))
    except Exception:
        return []
    if not isinstance(items, list):
        return []
    return [Path(str(x)).expanduser().resolve() for x in items if isinstance(x, str)]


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


def run_specialist_audit(repo: Path, *, env: dict[str, str] | None = None,
                         read_only: bool = False) -> str | None:
    bench = repo / "tools" / "skill-benchmark" / "benchmark.py"
    if not bench.is_file():
        return f"Missing benchmark CLI: {bench}"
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


def run_repo_audits(repo: Path, *, env: dict[str, str] | None = None,
                    read_only: bool = False) -> tuple[bool, list[str]]:
    bench = repo / "tools" / "skill-benchmark" / "benchmark.py"
    if not bench.is_file():
        return False, [f"Missing benchmark CLI: {bench}"]
    errors: list[str] = []

    suites_dir = repo / "tools" / "skill-benchmark" / "suites"
    suites = sorted(suites_dir.glob("*.json")) if suites_dir.is_dir() else []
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


def compare_specialists(repo: Path, target_dir: Path) -> dict[str, list[str]]:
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
        elif sp.read_bytes() != dp.read_bytes():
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
BRIDGE_MANIFESTS = ("package.json", "package-lock.json", "tsconfig.json")
DEFAULT_INTENTD = "/Applications/Intent.app/Contents/Resources/intentd/intentd"
IO_CHUNK_BYTES = 1024 * 1024


class BridgeError(Exception):
    """A fixed, safe diagnostic, never a value read from the host."""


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


def tree_inventory(root: Path, *, exclude: str = "", npm_links: bool = False) -> dict[str, str]:
    """Inventory names, content and mode, following no directories through links."""
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise BridgeError("expected a regular directory")
    files = {}

    def visit(folder: Path):
        for path in sorted(folder.iterdir()):
            name = path.relative_to(root).as_posix()
            mode = path.lstat().st_mode
            if name == exclude:
                continue
            if stat.S_ISDIR(mode):
                visit(path)
            elif stat.S_ISREG(mode):
                files[name] = f"{stat.S_IMODE(mode):o}:{hash_file(path)}"
            elif npm_links and stat.S_ISLNK(mode) and path.parent == root / ".bin":
                target = path.resolve(strict=True)
                if not target.is_relative_to(root) or not executable(target):
                    raise BridgeError("invalid npm executable link")
                files[name] = "link:" + os.readlink(path)
            else:
                raise BridgeError("unexpected non-regular build input or artifact")

    visit(root)
    return files


def bridge_inputs(package: Path) -> dict:
    manifests = {name: hash_file(package / name) for name in BRIDGE_MANIFESTS}
    npm_config = package / ".npmrc"
    if npm_config.exists() or npm_config.is_symlink():
        manifests[npm_config.name] = hash_file(npm_config)
    return {"manifests": manifests, "src": tree_inventory(package / "src")}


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


def bridge_read_environment() -> dict[str, str]:
    # Audits validate warm encoding data by hash. No inherited temp discovery,
    # bootstrap, package-manager logging, user cache, or preload environment.
    cache = os.environ.get("TIKTOKEN_CACHE_DIR", os.environ.get("DATA_GYM_CACHE_DIR", "/tmp/data-gym-cache"))
    disabled = f"{os.devnull}/grimoire-read-only"
    return {
        "PATH": os.environ.get("PATH", os.defpath),
        "HOME": disabled, "TMPDIR": disabled, "TEMP": disabled, "TMP": disabled,
        "XDG_CACHE_HOME": disabled, "XDG_CONFIG_HOME": disabled, "XDG_DATA_HOME": disabled,
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1", "PYTHONIOENCODING": "utf-8",
        "TIKTOKEN_CACHE_DIR": str(Path(cache).resolve()) if cache else "",
        "NODE_DISABLE_COMPILE_CACHE": "1",
        "NPM_CONFIG_CACHE": disabled, "NPM_CONFIG_USERCONFIG": os.devnull,
        "NPM_CONFIG_GLOBALCONFIG": f"{disabled}/npmrc",
        "NPM_CONFIG_LOGS_MAX": "0", "NPM_CONFIG_UPDATE_NOTIFIER": "false",
    }


def installed_dependencies(package: Path) -> dict:
    lock = json.loads((package / "package-lock.json").read_text(encoding="utf-8"))
    if (not isinstance(lock, dict) or lock.get("lockfileVersion") != 3
            or not isinstance(lock.get("packages"), dict)):
        raise BridgeError("unsupported npm lock format")
    deps = tree_inventory(package / "node_modules", npm_links=True)
    for name, record in lock["packages"].items():
        if name == "":
            continue
        parts = name.split("/")
        if (parts[0] != "node_modules" or any(p in ("", ".", "..") for p in parts)
                or not isinstance(record, dict) or not isinstance(record.get("version"), str)):
            raise BridgeError("unsupported npm lock dependency")
        if name[len("node_modules/"):] + "/package.json" not in deps:
            raise BridgeError("missing locked npm dependency")
        manifest = json.loads((package / name / "package.json").read_text(encoding="utf-8"))
        if not isinstance(manifest, dict) or manifest.get("version") != record["version"]:
            raise BridgeError("incorrect locked npm dependency version")
    return deps


def bridge_artifacts(package: Path) -> dict:
    entry = package / "dist/index.js"
    if not stat.S_ISREG(entry.lstat().st_mode) or not executable(entry):
        raise BridgeError("dist/index.js must be a regular executable")
    return {"dist": tree_inventory(package / "dist", exclude=BRIDGE_RECEIPT),
            "dependencies": installed_dependencies(package)}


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


def bridge_build_gate(package: Path, *, deploy: bool, dry: bool, read_env: dict[str, str]) -> str:
    if package.resolve(strict=True) != package or not package.is_dir():
        raise BridgeError("expected a package directory inside this checkout")
    inputs = bridge_inputs(package)
    node, npm = shutil.which("node", path=read_env["PATH"]), shutil.which("npm", path=read_env["PATH"])
    if not node or not npm:
        raise BridgeError("Node 20 or later and npm are required on PATH")
    node, npm = str(Path(node).absolute()), str(Path(npm).absolute())
    launch = connector_command(node, package / "dist/index.js")
    if dry:
        print("INTENT_BRIDGE: plan only — reuse verified build or run npm ci --include=dev and npm run build")
        return launch

    receipt_path = package / "dist" / BRIDGE_RECEIPT
    toolchain = bridge_toolchain(package, node, npm, read_env)
    expected = {"schema": 1, "toolchain": toolchain, "inputs": inputs}
    try:
        if not stat.S_ISDIR(receipt_path.parent.lstat().st_mode):
            raise BridgeError("expected a regular dist directory")
        with open_regular(receipt_path) as receipt:
            saved = json.load(receipt)
        current = {**expected, **bridge_artifacts(package)}
        if saved == current:
            print("INTENT_BRIDGE: build verified (reused)")
            return launch
    except (BridgeError, OSError, ValueError, RecursionError) as error:
        if not deploy:
            raise BridgeError("missing, damaged or stale build receipt, outputs or dependencies") from error
        print("INTENT_BRIDGE: rebuilding because artifacts could not be verified")
    else:
        if not deploy:
            raise BridgeError("stale build receipt, outputs or dependencies")
        print("INTENT_BRIDGE: rebuilding because inputs or artifacts changed")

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
    if bridge_inputs(package) != inputs:
        raise BridgeError("build inputs changed during npm execution")
    current = {**expected, **bridge_artifacts(package)}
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
    return launch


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
        bridge_policy(Path.home())
        launch = bridge_build_gate(package, deploy=deploy, dry=dry, read_env=read_env)
    except BridgeError as error:
        return [f"intent-bridge: {error}"]
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        return ["intent-bridge: package inputs, toolchain or npm build could not be verified"]
    print("Gemini.app → Connectors → Local MCP → Command (registration not verified):")
    print(launch)
    return []


def cmd_check(args: argparse.Namespace) -> int:
    repo = discover_repo_root(args.repo, allow_cwd=not args.intent_bridge)
    target_dir = Path(args.specialists_dir).expanduser().resolve()
    ms_cfg = Path(args.ms_config).expanduser().resolve()
    issues: list[str] = []

    audit_env = bridge_read_environment() if args.intent_bridge else None
    specialist_error = run_specialist_audit(repo, env=audit_env, read_only=args.intent_bridge)
    if specialist_error:
        issues.append(specialist_error)

    diff = compare_specialists(repo, target_dir)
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
    upstream_issues = sync_upstream.verify_repo_upstreams(repo, require_present=require_up) if has_up else []
    issues.extend(upstream_issues)

    print(f"Repo:            {repo}")
    print(f"Specialists dir: {target_dir} (synced={len(diff['unchanged'])}, missing={len(diff['missing'])}, drifted={len(diff['modified'])}, extra={len(diff['extra'])})")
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
    ms_cfg = Path(args.ms_config).expanduser().resolve()
    dry = bool(args.dry_run)
    audit_env = bridge_read_environment() if args.intent_bridge else None

    # 1. Fail-closed offline audit & read-only upstream lock gate
    require_up = bool(getattr(args, "require_upstreams", False))
    if not args.skip_audit or args.intent_bridge or require_up:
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
    diff = compare_specialists(repo, target_dir)
    if not dry:
        target_dir.mkdir(parents=True, exist_ok=True)
    for name in diff["missing"] + diff["modified"]:
        tag = "CREATE" if name in diff["missing"] else "UPDATE"
        print(f"  [{tag}{'/DRY' if dry else ''}] {target_dir / name}")
        if not dry:
            shutil.copy2(src_dir / name, target_dir / name)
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
            print(f"WARNING: found {len(dupes)} stale duplicate Grimoire skill(s) in sibling ms paths (pass --dedup-stale to remove):")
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
            default=str(default_ms_config_path()),
            help="Path to meta_skill (`ms`) config.toml.",
        )

    def add_pi_extensions_dir(sp: argparse.ArgumentParser) -> None:
        sp.add_argument(
            "--pi-extensions-dir",
            default=str(Path.home() / ".pi" / "agent" / "extensions"),
            help="Pi extensions directory (default: ~/.pi/agent/extensions); writes require opt-in.",
        )

    pd = sub.add_parser("deploy", help="Run audits, sync specialists, optionally deduplicate stale copies, and refresh ms index.")
    add_common(pd)
    add_pi_extensions_dir(pd)
    pd.add_argument("--skip-audit", action="store_true", help="Skip offline benchmark/specialists audit gate.")
    pd.add_argument("--sync-pi-extensions", action="store_true", help="Install repo-owned .ts extensions after audits.")
    pd.add_argument("--prune", action="store_true", help="Remove extra .md files in target specialists dir not in repo.")
    pd.add_argument("--dedup-stale", action="store_true", help="Remove stale duplicate Grimoire skill dirs in sibling ms global paths.")
    pd.add_argument("--skip-ms-index", action="store_true", help="Skip running `ms index --force`.")
    pd.add_argument("--dry-run", action="store_true", help="Print planned actions without writing or deleting files.")
    pd.add_argument("--intent-bridge", action="store_true", help="Validate policy and prepare the checkout's intent-bridge package.")
    pd.add_argument("--require-upstreams", action="store_true", help="Require upstreams/ directory and verified read-only upstream locks.")
    pd.set_defaults(func=cmd_deploy)

    pc = sub.add_parser("check", help="Check specialist audits, specialists sync, Pi extension drift, upstream locks, and ms config.")
    add_common(pc)
    add_pi_extensions_dir(pc)
    pc.add_argument("--intent-bridge", action="store_true", help="Verify policy and the checkout's intent-bridge build.")
    pc.add_argument("--require-pi-extensions", action="store_true", help="Fail if a repo-owned Pi extension is missing or drifted.")
    pc.add_argument("--require-upstreams", action="store_true", help="Require upstreams/ directory and verified read-only upstream locks.")
    pc.set_defaults(func=cmd_check)

    pp = sub.add_parser("pull-specialists", help="Pull edited specialists from ~/.intent/specialists back into repo and audit.")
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
