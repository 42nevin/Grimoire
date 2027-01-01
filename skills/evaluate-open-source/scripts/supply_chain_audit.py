#!/usr/bin/env python3
"""Tri-state direct & lockfile-transitive dependency supply-chain risk auditor.

Collects and reconciles supply-chain evidence across Cargo (`Cargo.toml` + `Cargo.lock`),
npm (`package.json` + `package-lock.json` / `npm-shrinkwrap.json`), PyPI (`pyproject.toml`
PEP 621/735 + `requirements*.txt` + `uv.lock`), and Go (`go.mod` block-aware + `go 1.17+`
indirect sweep) using only the Python 3.9+ standard library (3.11+ for TOML).

Enforces two epistemic invariants structurally:
  1. Unavailable data is never reported as risk: every criterion resolves to
     `assessed_clean` (requires a concrete measured datum), `assessed_flagged`
     (requires a reason), or `unassessable` (requires a reason; HTTP 404/410
     provable absence is distinguished from rate limits and offline cache misses).
  2. An empty advisory response is never reported as `assessed_clean` unless the
     package's existence in its public registry/proxy was independently verified,
     and non-registry dependencies (`path`, `git`, `workspace`, `file:`) are never
     queried against public registries by name.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from email.message import Message
from enum import Enum
from pathlib import Path
from typing import Any, Sequence

STALE_DAYS = 730
LOW_DOWNLOADS_PER_WEEK = 1000
CACHE_MAX_AGE_SECONDS = 6 * 60 * 60
HTTP_TIMEOUT_SECONDS = 30
OSV_BATCH_MAX = 500
USER_AGENT = {"User-Agent": "supply-chain-audit/1.0"}

TIER_A = ("advisories", "deprecated", "archived", "staleness")
TIER_B = ("publisher_concentration", "install_script")
TIER_SCORECARD = ("dangerous_workflow", "token_permissions", "binary_artifacts", "code_review")
TIER_INFO = ("provenance", "security_policy", "downloads")
CRITERIA = TIER_A + TIER_B + TIER_SCORECARD + TIER_INFO

SCORECARD_CHECKS: dict[str, tuple[str, int]] = {
    "Dangerous-Workflow": ("dangerous_workflow", 10),
    "Binary-Artifacts": ("binary_artifacts", 10),
    "Token-Permissions": ("token_permissions", 10),
    "Code-Review": ("code_review", 5),
}

CRITERION_LABELS: dict[str, str] = {
    "advisories": "Known advisories",
    "deprecated": "Deprecated or yanked",
    "archived": "Repository archived",
    "staleness": "Maintenance activity",
    "publisher_concentration": "Publisher concentration",
    "install_script": "Install-time / build script execution",
    "dangerous_workflow": "Dangerous CI workflow (Scorecard)",
    "binary_artifacts": "Checked-in binaries (Scorecard)",
    "token_permissions": "CI token permissions (Scorecard)",
    "code_review": "Second-reviewer coverage (Scorecard)",
    "provenance": "Publish provenance",
    "security_policy": "Security policy published",
    "downloads": "Download volume",
}

NON_REGISTRY_REASON = (
    "resolves from outside its public registry, so public registry/advisory data does not apply"
)


class State(str, Enum):
    CLEAN = "assessed_clean"
    FLAGGED = "assessed_flagged"
    UNASSESSABLE = "unassessable"


@dataclass
class Signal:
    state: State
    detail: str
    value: Any = None

    @classmethod
    def clean(cls, detail: str, value: Any) -> Signal:
        if not detail:
            raise ValueError("clean signal requires measurement detail")
        if value is None:
            raise ValueError(f"clean signal requires non-None supporting datum ({detail!r})")
        return cls(State.CLEAN, detail, value)

    @classmethod
    def flagged(cls, detail: str, value: Any) -> Signal:
        if not detail:
            raise ValueError("flagged signal requires a reason")
        return cls(State.FLAGGED, detail, value)

    @classmethod
    def unassessable(cls, reason: str, value: Any = None) -> Signal:
        if not reason:
            raise ValueError("unassessable signal requires a reason")
        return cls(State.UNASSESSABLE, reason, value)


@dataclass
class Dependency:
    ecosystem: str  # "crates.io" | "npm" | "PyPI" | "Go"
    name: str
    version: str | None = None
    version_source: str = "unresolved"
    dev: bool | None = None
    repo: str | None = None
    exists: bool | None = None
    non_registry_reason: str | None = None
    signals: dict[str, Signal] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.ecosystem}:{self.name}"

    def flagged_criteria(self) -> list[str]:
        return [c for c in CRITERIA if c in self.signals and self.signals[c].state is State.FLAGGED]


class ReconciliationError(RuntimeError):
    """Raised when dependency counts or tri-state coverage fail to reconcile."""


class Unavailable(Exception):
    """Source could not provide a measurement (never treated as clean or flagged)."""


class NotFound(Unavailable):
    """HTTP 404 / 410 provable non-existence."""


class RepoIdentifierError(Unavailable):
    """Repository URL is unparseable or hosted outside supported APIs."""


@dataclass
class _HttpResponse:
    status: int
    text: str
    headers: Message = field(default_factory=Message)


class CachingHttp:
    """Zero-dependency caching HTTP client with UID verification and atomic writes."""

    def __init__(self, cache_dir: Path, *, offline: bool = False, auth_marker: str = "anon") -> None:
        self.cache_dir = cache_dir
        self.offline = offline
        self.auth_marker = auth_marker
        self.cache_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.cache_caveat = self._verify_owner()
        self.opener = urllib.request.build_opener()
        self.stats = {"hits": 0, "fetched": 0, "offline_misses": 0, "errors": 0, "stale": 0}
        self.oldest_hit_seconds = 0.0

    def _verify_owner(self) -> str | None:
        if self.cache_dir.is_symlink():
            raise SystemExit(
                f"error: cache directory {self.cache_dir} must not be a symlink; "
                f"pass --cache with a private directory"
            )
        if not hasattr(os, "getuid"):
            return f"cache ownership could not be checked on this platform ({self.cache_dir})"
        st = self.cache_dir.lstat()
        if st.st_uid != os.getuid():
            raise SystemExit(
                f"error: cache directory {self.cache_dir} is owned by another user; "
                f"pass --cache with a private directory"
            )
        return None

    def _cache_path(self, method: str, url: str, body: str) -> Path:
        digest = hashlib.sha256(f"{method} {url} {body} {self.auth_marker}".encode("utf-8")).hexdigest()[:32]
        return self.cache_dir / f"{digest}.json"

    def _read_cache(self, path: Path) -> tuple[dict[str, Any], float] | None:
        if not path.is_file() or path.is_symlink():
            return None
        try:
            stored = json.loads(path.read_text(encoding="utf-8"), strict=False)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            self.stats["errors"] += 1
            path.unlink(missing_ok=True)
            return None
        meta = stored.get("__meta") if isinstance(stored, dict) else None
        body = stored.get("body") if isinstance(stored, dict) else None
        if not isinstance(meta, dict) or not isinstance(body, dict):
            self.stats["errors"] += 1
            path.unlink(missing_ok=True)
            return None
        try:
            fetched_at = float(meta.get("fetched_at", 0))
        except (TypeError, ValueError):
            self.stats["errors"] += 1
            path.unlink(missing_ok=True)
            return None
        age = time.time() - fetched_at
        if age < 0:
            age = float("inf")
        return stored, age

    def _write_cache(self, path: Path, body: dict[str, Any], status: int) -> None:
        payload = {"__meta": {"fetched_at": time.time(), "status": status}, "body": body}
        tmp = path.with_suffix(f".tmp-{os.getpid()}")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(tmp, path)

    def _is_rate_limited(self, resp: _HttpResponse) -> bool:
        return resp.status == 429 or (
            resp.status == 403 and resp.headers.get("x-ratelimit-remaining") == "0"
        )

    def _raw_open(self, method: str, url: str, headers: dict[str, str], payload: dict[str, Any] | None) -> _HttpResponse:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(url, data=data, headers={**USER_AGENT, **headers}, method=method)
        if payload is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with self.opener.open(req, timeout=HTTP_TIMEOUT_SECONDS) as resp:
                return _HttpResponse(resp.status, resp.read().decode("utf-8", "replace"), resp.headers)
        except urllib.error.HTTPError as exc:
            with exc:
                return _HttpResponse(exc.code, exc.read().decode("utf-8", "replace"), exc.headers)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            self.stats["errors"] += 1
            raise Unavailable(f"network failure: {exc}") from exc

    def _request(self, method: str, url: str, headers: dict[str, str], payload: dict[str, Any] | None) -> dict[str, Any]:
        body_key = json.dumps(payload, sort_keys=True) if payload else ""
        cpath = self._cache_path(method, url, body_key)
        cached = self._read_cache(cpath)
        if cached is not None:
            stored, age = cached
            if self.offline or age <= CACHE_MAX_AGE_SECONDS:
                self.stats["hits"] += 1
                self.oldest_hit_seconds = max(self.oldest_hit_seconds, age)
                if stored["__meta"].get("status") == 404:
                    raise NotFound(f"404 cached for {url}")
                return stored["body"]
            self.stats["stale"] += 1

        if self.offline:
            self.stats["offline_misses"] += 1
            raise Unavailable(f"offline cache miss for {url}")

        resp = self._raw_open(method, url, headers, payload)
        if self._is_rate_limited(resp):
            after = resp.headers.get("Retry-After")
            delay = min(float(after), 15.0) if (after and after.isdigit()) else 2.0
            time.sleep(delay)
            resp = self._raw_open(method, url, headers, payload)
            if self._is_rate_limited(resp):
                self.stats["errors"] += 1
                raise Unavailable(f"rate limited by {url}")

        if resp.status in (404, 410):
            self._write_cache(cpath, {}, 404)
            raise NotFound(f"HTTP {resp.status} from {url}")
        if resp.status >= 400:
            self.stats["errors"] += 1
            raise Unavailable(f"HTTP {resp.status} from {url}")
        try:
            decoded = json.loads(resp.text, strict=False)
        except json.JSONDecodeError as exc:
            self.stats["errors"] += 1
            raise Unavailable(f"invalid JSON from {url}: {exc}") from exc
        if not isinstance(decoded, dict):
            decoded = {"items": decoded}
        self.stats["fetched"] += 1
        self._write_cache(cpath, decoded, 200)
        return decoded

    def get_json(self, url: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
        return self._request("GET", url, headers or {}, None)

    def post_json(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", url, {}, payload)


# --------------------------------------------------------- Manifest Parsers


def _read_utf8(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise SystemExit(f"error: {path} is not valid UTF-8: {exc}") from exc
    except OSError as exc:
        raise SystemExit(f"error: cannot read {path}: {exc}") from exc


def _read_json_obj(path: Path) -> dict[str, Any]:
    try:
        obj = json.loads(_read_utf8(path), strict=False)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"error: {path} is not valid JSON: {exc}") from exc
    if not isinstance(obj, dict):
        raise SystemExit(f"error: {path} root must be a JSON object")
    return obj


def _read_toml_obj(path: Path) -> dict[str, Any]:
    if sys.version_info < (3, 11):
        raise SystemExit(f"error: rerun with Python 3.11+ to parse TOML in {path}")
    import tomllib

    try:
        return tomllib.loads(_read_utf8(path))
    except tomllib.TOMLDecodeError as exc:
        raise SystemExit(f"error: {path} is not valid TOML: {exc}") from exc


_EXACT_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.\-+]+)?$")
_NPM_ALIAS_RE = re.compile(r"^npm:(?P<name>@?[^@]+(?:/[^@]+)?)@")
_NPM_NON_REG_PREFIXES = ("file:", "link:", "workspace:", "portal:", "git+", "git:", "http://", "https://")


def _cargo_crates_io_source(src: str) -> bool:
    return (
        src.startswith("registry+https://github.com/rust-lang/crates.io-index")
        or src == "registry+sparse+https://index.crates.io/"
    )


def _parse_cargo(project: Path) -> tuple[list[Dependency], list[str]]:
    manifest = project / "Cargo.toml"
    if not manifest.is_file():
        return [], []
    data = _read_toml_obj(manifest)

    # Collect [patch.crates-io] (and explicit crates.io index URL) overrides.
    patched_crates: dict[str, str] = {}
    patch_tbl = data.get("patch") if isinstance(data.get("patch"), dict) else {}
    for reg_key, entries in patch_tbl.items():
        if reg_key not in {"crates-io", "https://github.com/rust-lang/crates.io-index"}:
            continue
        if not isinstance(entries, dict):
            continue
        for alias_key, spec in entries.items():
            target_pkg = str(spec.get("package") or alias_key) if isinstance(spec, dict) else str(alias_key)
            if isinstance(spec, dict) and spec.get("path"):
                patched_crates[target_pkg] = f"overridden via [patch.{reg_key}] path {spec['path']}, not crates.io"
            elif isinstance(spec, dict) and spec.get("git"):
                patched_crates[target_pkg] = f"overridden via [patch.{reg_key}] git {spec['git']}, not crates.io"

    root_pkg_name: str | None = None
    pkg_sec = data.get("package")
    if isinstance(pkg_sec, dict) and pkg_sec.get("name"):
        root_pkg_name = str(pkg_sec["name"])

    locked_entries: dict[str, list[tuple[str, bool, str]]] = {}
    root_direct_lock_versions: dict[str, set[str]] = {}
    lock_path = project / "Cargo.lock"
    if lock_path.is_file():
        lock_packages = _read_toml_obj(lock_path).get("package") or []
        for pkg in lock_packages:
            if not isinstance(pkg, dict) or not pkg.get("name") or not pkg.get("version"):
                continue
            pname = str(pkg["name"])
            pver = str(pkg["version"])
            src = str(pkg.get("source") or "")
            is_reg = _cargo_crates_io_source(src)
            locked_entries.setdefault(pname, []).append((pver, is_reg, src))
            if root_pkg_name and pname == root_pkg_name and not src:
                for dep_ref in pkg.get("dependencies") or []:
                    if not isinstance(dep_ref, str):
                        continue
                    parts = dep_ref.split()
                    if len(parts) >= 2:
                        root_direct_lock_versions.setdefault(parts[0], set()).add(parts[1])

    deps: list[Dependency] = []
    notes: list[str] = []

    def absorb_table(tbl: Any, is_dev: bool) -> None:
        if not isinstance(tbl, dict):
            return
        for alias_key, spec in tbl.items():
            pkg_name = str(spec.get("package") or alias_key) if isinstance(spec, dict) else str(alias_key)
            non_reg: str | None = None
            exact_pin: str | None = None
            if isinstance(spec, str):
                ver_req = spec.strip().removeprefix("=")
                if _EXACT_SEMVER_RE.match(ver_req) and spec.strip().startswith("="):
                    exact_pin = ver_req
            elif isinstance(spec, dict):
                if spec.get("path"):
                    non_reg = f"resolves from local path {spec['path']}, not crates.io"
                elif spec.get("git"):
                    non_reg = f"resolves from git {spec['git']}, not crates.io"
                elif spec.get("registry"):
                    non_reg = f"resolves from custom registry {spec['registry']}, not crates.io"
                elif isinstance(spec.get("version"), str):
                    vraw = spec["version"].strip()
                    if vraw.startswith("=") and _EXACT_SEMVER_RE.match(vraw[1:].strip()):
                        exact_pin = vraw[1:].strip()

            if not non_reg and pkg_name in patched_crates:
                non_reg = patched_crates[pkg_name]

            version: str | None = None
            vsource = "unresolved"
            entries = locked_entries.get(pkg_name) or []
            if len(entries) == 1:
                lver, is_reg, _src = entries[0]
                version, vsource = lver, "lockfile"
                if not is_reg and not non_reg:
                    non_reg = "resolves from a non-crates.io source in Cargo.lock"
            elif len(entries) > 1:
                # Try disambiguating using root package's Cargo.lock dependency edge or exact manifest pin.
                direct_vers = root_direct_lock_versions.get(pkg_name) or set()
                matched = [e for e in entries if e[0] in direct_vers]
                if not matched and exact_pin:
                    matched = [e for e in entries if e[0] == exact_pin]
                if len(matched) == 1:
                    lver, is_reg, _src = matched[0]
                    version, vsource = lver, "lockfile"
                    if not is_reg and not non_reg:
                        non_reg = "resolves from a non-crates.io source in Cargo.lock"
                else:
                    vers_list = ", ".join(e[0] for e in entries)
                    vsource = "ambiguous-lockfile"
                    notes.append(
                        f"`{pkg_name}` has multiple versions in Cargo.lock ({vers_list}); "
                        "direct version could not be uniquely resolved."
                    )
                    if any(not e[1] for e in entries) and not non_reg:
                        non_reg = "includes a non-crates.io source among multiple Cargo.lock entries"
            elif exact_pin:
                version, vsource = exact_pin, "manifest-pin"

            if non_reg:
                notes.append(f"`{pkg_name}` {non_reg}.")
            deps.append(
                Dependency(
                    ecosystem="crates.io",
                    name=pkg_name,
                    version=version,
                    version_source=vsource,
                    dev=is_dev,
                    non_registry_reason=non_reg,
                )
            )

    absorb_table(data.get("dependencies"), False)
    absorb_table(data.get("build-dependencies"), True)
    absorb_table(data.get("dev-dependencies"), True)
    ws_deps = (data.get("workspace") or {}).get("dependencies") if isinstance(data.get("workspace"), dict) else None
    absorb_table(ws_deps, False)
    for target_cfg in (data.get("target") or {}).values() if isinstance(data.get("target"), dict) else []:
        if isinstance(target_cfg, dict):
            absorb_table(target_cfg.get("dependencies"), False)
            absorb_table(target_cfg.get("build-dependencies"), True)
            absorb_table(target_cfg.get("dev-dependencies"), True)
    return deps, notes


def _cargo_all_locked(project: Path) -> tuple[list[tuple[str, str, str, bool | None]], list[dict[str, str]], str | None]:
    lock_path = project / "Cargo.lock"
    if not lock_path.is_file():
        return [], [], None
    ws_members: set[str] = set()
    manifest = project / "Cargo.toml"
    if manifest.is_file():
        pkg_sec = _read_toml_obj(manifest).get("package")
        if isinstance(pkg_sec, dict) and pkg_sec.get("name"):
            ws_members.add(str(pkg_sec["name"]))
    attested: list[tuple[str, str, str, bool | None]] = []
    unverifiable: list[dict[str, str]] = []
    for pkg in _read_toml_obj(lock_path).get("package") or []:
        if not isinstance(pkg, dict) or not pkg.get("name") or not pkg.get("version"):
            continue
        name, ver = str(pkg["name"]), str(pkg["version"])
        src = str(pkg.get("source") or "")
        if not src and name in ws_members:
            continue
        if _cargo_crates_io_source(src):
            attested.append(("crates.io", name, ver, None))
        elif src:
            unverifiable.append(
                {"ecosystem": "crates.io", "name": name, "version": ver, "reason": f"resolves from {src}, not crates.io"}
            )
        else:
            unverifiable.append(
                {
                    "ecosystem": "crates.io",
                    "name": name,
                    "version": ver,
                    "reason": "local path or workspace crate (no registry source in Cargo.lock)",
                }
            )
    return attested, unverifiable, "Cargo.lock"


def _parse_npm(project: Path) -> tuple[list[Dependency], list[str]]:
    manifest = project / "package.json"
    if not manifest.is_file():
        return [], []
    data = _read_json_obj(manifest)
    locked: dict[str, str] = {}
    locked_non_reg: dict[str, str] = {}
    for lname in ("package-lock.json", "npm-shrinkwrap.json"):
        lp = project / lname
        if lp.is_file():
            ldoc = _read_json_obj(lp)
            for k, entry in (ldoc.get("packages") or {}).items():
                if k.startswith("node_modules/") and isinstance(entry, dict):
                    pkg_key = k.removeprefix("node_modules/")
                    if entry.get("version"):
                        locked[pkg_key] = str(entry["version"])
                    resolved = str(entry.get("resolved") or "")
                    if entry.get("link"):
                        locked_non_reg[pkg_key] = f"resolves as local link in {lname}, not the npm registry"
                    elif resolved and not resolved.startswith("https://registry.npmjs.org/"):
                        locked_non_reg[pkg_key] = f"resolves from {resolved} in {lname}, not the npm registry"
            for k, entry in (ldoc.get("dependencies") or {}).items():
                if isinstance(entry, dict):
                    if entry.get("version") and k not in locked:
                        locked[k] = str(entry["version"])
                    resolved = str(entry.get("resolved") or "")
                    if resolved and not resolved.startswith("https://registry.npmjs.org/") and k not in locked_non_reg:
                        locked_non_reg[k] = f"resolves from {resolved} in {lname}, not the npm registry"
            if locked or locked_non_reg:
                break

    deps: list[Dependency] = []
    notes: list[str] = []
    for field_name, is_dev in (("dependencies", False), ("devDependencies", True), ("optionalDependencies", False)):
        tbl = data.get(field_name) or {}
        if not isinstance(tbl, dict):
            continue
        for decl_name, raw_spec in tbl.items():
            spec = str(raw_spec or "").strip()
            target_name = decl_name
            if spec.startswith("npm:"):
                m_al = _NPM_ALIAS_RE.match(spec)
                if not m_al:
                    notes.append(f"`{decl_name}` uses an unparseable npm alias ({spec}).")
                    continue
                target_name = m_al.group("name")
                notes.append(f"`{decl_name}` aliases `{target_name}`; auditing `{target_name}`.")
            elif any(spec.startswith(p) for p in _NPM_NON_REG_PREFIXES) or (
                "/" in spec and not any(c in spec for c in "^~<>= .*") and spec.count("/") == 1
            ):
                reason = f"resolves from {spec}, not the npm registry"
                notes.append(f"`{decl_name}` {reason}.")
                deps.append(Dependency(ecosystem="npm", name=decl_name, dev=is_dev, non_registry_reason=reason))
                continue

            ver = locked.get(decl_name)
            vsrc = "lockfile" if ver else "unresolved"
            if not ver and _EXACT_SEMVER_RE.match(spec):
                ver, vsrc = spec, "manifest-pin"
            non_reg = locked_non_reg.get(decl_name)
            if non_reg:
                notes.append(f"`{decl_name}` {non_reg}.")
            deps.append(
                Dependency(
                    ecosystem="npm",
                    name=target_name,
                    version=ver,
                    version_source=vsrc,
                    dev=is_dev,
                    non_registry_reason=non_reg,
                )
            )
    return deps, notes


def _npm_all_locked(project: Path) -> tuple[list[tuple[str, str, str, bool | None]], list[dict[str, str]], str | None]:
    for lname in ("package-lock.json", "npm-shrinkwrap.json"):
        lp = project / lname
        if not lp.is_file():
            continue
        ldoc = _read_json_obj(lp)
        packages = ldoc.get("packages")
        attested: list[tuple[str, str, str, bool | None]] = []
        unverifiable: list[dict[str, str]] = []
        if isinstance(packages, dict):
            for k, entry in packages.items():
                if not isinstance(entry, dict) or "node_modules/" not in k or entry.get("link") or not entry.get("version"):
                    continue
                name = str(entry.get("name") or k.rsplit("node_modules/", 1)[1])
                ver = str(entry["version"])
                resolved = str(entry.get("resolved") or "")
                if entry.get("integrity") and resolved.startswith("https://registry.npmjs.org/"):
                    attested.append(("npm", name, ver, bool(entry.get("dev"))))
                else:
                    unverifiable.append(
                        {
                            "ecosystem": "npm",
                            "name": name,
                            "version": ver,
                            "reason": f"resolves from {resolved or 'undeclared source'} or lacks registry integrity hash",
                        }
                    )
            return attested, unverifiable, lname

        # Support lockfileVersion 1 nested `dependencies` map.
        v1_deps = ldoc.get("dependencies")
        if isinstance(v1_deps, dict):
            def walk_v1(dep_map: dict[str, Any]) -> None:
                for dep_name, entry in dep_map.items():
                    if not isinstance(entry, dict):
                        continue
                    ver = str(entry.get("version") or "")
                    if ver:
                        resolved = str(entry.get("resolved") or "")
                        if entry.get("integrity") and resolved.startswith("https://registry.npmjs.org/"):
                            attested.append(("npm", str(dep_name), ver, bool(entry.get("dev"))))
                        else:
                            unverifiable.append(
                                {
                                    "ecosystem": "npm",
                                    "name": str(dep_name),
                                    "version": ver,
                                    "reason": f"resolves from {resolved or 'undeclared source'} or lacks registry integrity hash",
                                }
                            )
                    nested = entry.get("dependencies")
                    if isinstance(nested, dict):
                        walk_v1(nested)

            walk_v1(v1_deps)
            return attested, unverifiable, lname
        return [], [], None
    return [], [], None


_PEP503_RE = re.compile(r"[-_.]+")
_REQ_SPLIT_RE = re.compile(r"[<>=!~\[;@]")
_PEP440_PIN_RE = re.compile(r"^v?[0-9][0-9A-Za-z.+!_-]*$")
_PEP508_URL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\s*(?:\[[^\]]*\]\s*)?@\s*(\S+)")
_PY_NAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?$")
_DEV_TOKENS = frozenset(
    "test tests testing dev development doc docs lint linting type types typing typecheck check checks bench benchmark benchmarks ci".split()
)


def _norm_pypi(name: str) -> str:
    return _PEP503_RE.sub("-", name).lower()


def _is_dev_label(label: str) -> bool:
    return any(tok in _DEV_TOKENS for tok in re.split(r"[^a-z0-9]+", label.lower()))


def _is_public_pypi_registry(url: Any) -> bool:
    if not isinstance(url, str) or not url.strip():
        return False
    parsed = urllib.parse.urlsplit(url.strip())
    if parsed.scheme.lower() != "https":
        return False
    host = (parsed.hostname or "").lower()
    if host not in {"pypi.org", "pypi.python.org"}:
        return False
    if parsed.port not in (None, 443):
        return False
    path = parsed.path.rstrip("/")
    return path in {"", "/simple"}


def _join_continuation_lines(lines: Sequence[str]) -> list[str]:
    joined: list[str] = []
    buf = ""
    for raw in lines:
        stripped_end = raw.rstrip("\r\n")
        if stripped_end.endswith("\\"):
            buf += stripped_end[:-1] + " "
        else:
            joined.append(buf + stripped_end)
            buf = ""
    if buf:
        joined.append(buf)
    return joined


def _extract_pep440_exact_pin(spec: str) -> str | None:
    no_marker = spec.split("#", 1)[0].split(";", 1)[0].strip()
    if "==" not in no_marker:
        return None
    pin = re.split(r"[\s,;]", no_marker.split("==", 1)[1].strip().strip(","), maxsplit=1)[0].strip()
    if pin and "*" not in pin and _PEP440_PIN_RE.match(pin):
        return pin.removeprefix("v")
    return None


@dataclass
class _ReqFileNode:
    path: Path
    is_dev_stem: bool
    local_private_index: str | None = None
    req_edges: list[Path] = field(default_factory=list)
    con_edges: list[Path] = field(default_factory=list)
    raw_specs: list[tuple[str, str]] = field(default_factory=list)
    raw_pins: list[tuple[str, str]] = field(default_factory=list)


def _parse_pypi(project: Path) -> tuple[list[Dependency], list[str]]:
    # Per-package occurrences: (raw_spec, is_dev, private_index_url)
    occurrences: dict[str, list[tuple[str, bool, str | None]]] = {}
    constraint_pins_by_pkg: dict[str, set[str]] = {}
    notes: list[str] = []
    seen_notes: set[str] = set()
    project_root = project.resolve()

    def _add_note(msg: str) -> None:
        if msg not in seen_notes:
            seen_notes.add(msg)
            notes.append(msg)

    def _within_project(p: Path) -> bool:
        try:
            return p.is_relative_to(project_root)
        except AttributeError:
            return str(p).startswith(str(project_root) + os.sep) or p == project_root

    def _parse_spec_line(no_comment: str) -> tuple[str, str] | None:
        no_marker = no_comment.split(";", 1)[0].strip()
        cand = _REQ_SPLIT_RE.split(no_marker, 1)[0].strip()
        if not cand or not _PY_NAME_RE.match(cand):
            return None
        return (_norm_pypi(cand), no_comment)

    # 1. Absorb inline pyproject.toml declarations directly into occurrences.
    pyproject = project / "pyproject.toml"
    if pyproject.is_file():
        data = _read_toml_obj(pyproject)
        proj = data.get("project") if isinstance(data.get("project"), dict) else {}

        def _absorb_inline(items: Sequence[Any], is_dev: bool) -> None:
            for raw in items:
                if not isinstance(raw, str):
                    continue
                no_comment = raw.split("#", 1)[0].strip()
                if not no_comment or no_comment.startswith("-"):
                    continue
                parsed = _parse_spec_line(no_comment)
                if parsed:
                    canon, spec_str = parsed
                    occurrences.setdefault(canon, []).append((spec_str, is_dev, None))

        _absorb_inline(proj.get("dependencies") or [], False)
        for extra, items in (proj.get("optional-dependencies") or {}).items():
            if isinstance(items, list):
                _absorb_inline(items, _is_dev_label(str(extra)))
        for items in (data.get("dependency-groups") or {}).values() if isinstance(data.get("dependency-groups"), dict) else []:
            if isinstance(items, list):
                _absorb_inline(items, True)

    # 2. Build one iterative graph of canonical in-project requirements/constraints files
    #    and typed edges (-r vs -c), following BOTH edge types through non-glob files
    #    before choosing top-level requirement roots.
    discovered_req_files = sorted(project.glob("requirements*.txt"))
    nodes: dict[Path, _ReqFileNode] = {}
    discover_queue: list[Path] = [f.resolve() for f in discovered_req_files if f.is_file()]
    q_idx = 0

    while q_idx < len(discover_queue):
        cur_path = discover_queue[q_idx]
        q_idx += 1
        if cur_path in nodes or not cur_path.is_file():
            continue
        node = _ReqFileNode(path=cur_path, is_dev_stem=_is_dev_label(cur_path.stem))
        nodes[cur_path] = node
        joined_lines = _join_continuation_lines(_read_utf8(cur_path).splitlines())

        private_indexes: list[str] = []
        for raw in joined_lines:
            no_comment = raw.split("#", 1)[0].strip()
            if not no_comment:
                continue
            if no_comment.startswith("-"):
                m_idx = re.match(
                    r"^(?:-i\s*(\S+)|(?:--index-url|--extra-index-url)(?:=|\s+)(\S+))",
                    no_comment,
                )
                if m_idx:
                    idx_url = m_idx.group(1) or m_idx.group(2)
                    if not _is_public_pypi_registry(idx_url):
                        private_indexes.append(idx_url)
                    continue
                m_req = re.match(r"^(?:-r\s*(\S+)|--requirement(?:=|\s+)(\S+))", no_comment)
                if m_req:
                    inc_raw = m_req.group(1) or m_req.group(2)
                    inc_path = (cur_path.parent / inc_raw).resolve()
                    if not _within_project(inc_path):
                        _add_note(f"Skipped requirements include outside project root: {inc_raw}")
                    elif not inc_path.is_file():
                        _add_note(f"Referenced requirements file not found: {inc_raw}")
                    else:
                        if inc_path not in node.req_edges:
                            node.req_edges.append(inc_path)
                        if inc_path not in nodes:
                            discover_queue.append(inc_path)
                    continue
                m_con = re.match(r"^(?:-c\s*(\S+)|--constraint(?:=|\s+)(\S+))", no_comment)
                if m_con:
                    inc_raw = m_con.group(1) or m_con.group(2)
                    inc_path = (cur_path.parent / inc_raw).resolve()
                    if not _within_project(inc_path):
                        _add_note(f"Skipped constraints include outside project root: {inc_raw}")
                    elif not inc_path.is_file():
                        _add_note(f"Referenced constraints file not found: {inc_raw}")
                    else:
                        if inc_path not in node.con_edges:
                            node.con_edges.append(inc_path)
                        if inc_path not in nodes:
                            discover_queue.append(inc_path)
                    continue
                continue
            parsed = _parse_spec_line(no_comment)
            if parsed:
                canon, spec_str = parsed
                node.raw_specs.append((canon, spec_str))
                pin = _extract_pep440_exact_pin(spec_str)
                if pin:
                    node.raw_pins.append((canon, pin))

        if private_indexes:
            node.local_private_index = sorted(set(private_indexes))[0]

    # 3. Determine requirement roots without ever promoting constraint-only nodes.
    discovered_paths = [f.resolve() for f in discovered_req_files if f.resolve() in nodes]
    has_req_parent = {dst for n in nodes.values() for dst in n.req_edges if dst != n.path}
    has_con_parent = {dst for n in nodes.values() for dst in n.con_edges if dst != n.path}

    primary_roots = [
        p for p in discovered_paths if p not in has_req_parent and p not in has_con_parent
    ]

    # Trace nodes reachable from primary roots through BOTH -r and -c edges.
    reached_from_primary: set[Path] = set()
    reach_stack = list(primary_roots)
    while reach_stack:
        p = reach_stack.pop()
        if p in reached_from_primary:
            continue
        reached_from_primary.add(p)
        node = nodes[p]
        for nxt in (*node.req_edges, *node.con_edges):
            if nxt not in reached_from_primary:
                reach_stack.append(nxt)

    # Seed rootless -r source cycles among discovered globs without promoting constraint-only nodes.
    cycle_roots = [
        p
        for p in discovered_paths
        if p not in reached_from_primary and (p in has_req_parent or p not in has_con_parent)
    ]
    req_roots = [*primary_roots, *cycle_roots]

    # 4. State-based iterative propagation over (path, role, eff_private, eff_dev).
    #    Each state is processed once, propagating private and dev by OR down paths.
    visited_states: set[tuple[Path, str, str | None, bool]] = set()
    state_queue: list[tuple[Path, str, str | None, bool]] = [
        (p, "req", None, False) for p in req_roots
    ]
    sq_idx = 0
    while sq_idx < len(state_queue):
        cur_p, role, inh_private, inh_dev = state_queue[sq_idx]
        sq_idx += 1
        node = nodes[cur_p]
        if role == "con":
            state_key = (cur_p, "con", None, False)
            if state_key in visited_states:
                continue
            visited_states.add(state_key)
            for canon, pin in node.raw_pins:
                constraint_pins_by_pkg.setdefault(canon, set()).add(pin)
            for c_dst in node.con_edges:
                state_queue.append((c_dst, "con", None, False))
            continue

        # role == "req": propagate private index and dev flag by OR.
        eff_private = inh_private or node.local_private_index
        eff_dev = inh_dev or node.is_dev_stem
        state_key = (cur_p, "req", eff_private, eff_dev)
        if state_key in visited_states:
            continue
        visited_states.add(state_key)

        for canon, spec_str in node.raw_specs:
            occurrences.setdefault(canon, []).append((spec_str, eff_dev, eff_private))
        for r_dst in node.req_edges:
            state_queue.append((r_dst, "req", eff_private, eff_dev))
        for c_dst in node.con_edges:
            state_queue.append((c_dst, "con", None, False))

    if not occurrences:
        return [], notes

    locked_versions: dict[str, list[str]] = {}
    non_reg_uv: dict[str, str] = {}
    uv_lock = project / "uv.lock"
    if uv_lock.is_file():
        for pkg in _read_toml_obj(uv_lock).get("package") or []:
            if not isinstance(pkg, dict) or not pkg.get("name"):
                continue
            cname = _norm_pypi(str(pkg["name"]))
            if pkg.get("version"):
                ver_str = str(pkg["version"])
                if ver_str not in locked_versions.setdefault(cname, []):
                    locked_versions[cname].append(ver_str)
            src = pkg.get("source") or {}
            if isinstance(src, dict):
                if src.get("editable"):
                    non_reg_uv[cname] = f"editable source {src['editable']}"
                elif src.get("virtual"):
                    non_reg_uv[cname] = f"virtual source {src['virtual']}"
                elif src.get("registry"):
                    reg_url = src["registry"]
                    if not _is_public_pypi_registry(reg_url):
                        non_reg_uv[cname] = f"custom registry {reg_url}"
                else:
                    non_reg_uv[cname] = f"{next(iter(src), 'non-registry')} source"

    # 5. Deterministic join by canonical package before emission:
    #    - any non-public origin (URL or private index) across ANY occurrence wins
    #    - dev is True only if ALL occurrences are dev
    #    - pin resolution is deterministic (sorted unique pins, never traversal-order dependent)
    deps: list[Dependency] = []
    for canon in sorted(occurrences):
        occs = occurrences[canon]
        is_dev = all(o[1] for o in occs)

        url_origins: set[str] = set()
        priv_indexes: set[str] = set()
        manifest_pins: set[str] = set()
        for raw_spec, _occ_dev, occ_priv in occs:
            no_marker = raw_spec.split("#", 1)[0].split(";", 1)[0].strip()
            m_url = _PEP508_URL_RE.match(no_marker)
            if m_url:
                url_origins.add(m_url.group(1))
            if occ_priv:
                priv_indexes.add(occ_priv)
            pin = _extract_pep440_exact_pin(raw_spec)
            if pin:
                manifest_pins.add(pin)

        non_reg: str | None = None
        if url_origins:
            non_reg = f"resolves from {sorted(url_origins)[0]}, not PyPI"
        elif priv_indexes:
            non_reg = f"configured with non-public index {sorted(priv_indexes)[0]}, not PyPI"
        elif canon in non_reg_uv:
            non_reg = f"resolves from {non_reg_uv[canon]} in uv.lock, not PyPI"

        sorted_mpins = sorted(manifest_pins)
        sorted_cpins = sorted(constraint_pins_by_pkg.get(canon, set()))
        has_manifest_conflict = len(sorted_mpins) > 1
        has_constraint_conflict = len(sorted_cpins) > 1
        manifest_pin: str | None = sorted_mpins[0] if len(sorted_mpins) == 1 else None
        if has_manifest_conflict:
            _add_note(
                f"`{canon}` has conflicting manifest pins ({', '.join(sorted_mpins)}); version left unresolved."
            )
        constraint_pin: str | None = sorted_cpins[0] if len(sorted_cpins) == 1 else None
        if has_constraint_conflict:
            _add_note(
                f"`{canon}` has conflicting constraint pins ({', '.join(sorted_cpins)}); constraint pin not applied."
            )

        ver: str | None = None
        vsrc = "unresolved"
        uv_vers = locked_versions.get(canon) or []
        if len(uv_vers) == 1:
            ver, vsrc = uv_vers[0], "lockfile"
        elif len(uv_vers) > 1:
            eff_pin = manifest_pin or constraint_pin
            if eff_pin and eff_pin in uv_vers:
                ver, vsrc = eff_pin, "lockfile"
            else:
                vsrc = "ambiguous-lockfile"
                _add_note(
                    f"`{canon}` has multiple versions in uv.lock ({', '.join(uv_vers)}); "
                    "direct version could not be uniquely resolved."
                )
        elif manifest_pin:
            ver, vsrc = manifest_pin, "manifest-pin"
        elif has_manifest_conflict:
            vsrc = "conflicting-pins"
        elif constraint_pin:
            ver, vsrc = constraint_pin, "constraint-pin"
        elif has_constraint_conflict:
            vsrc = "conflicting-pins"

        if non_reg:
            _add_note(f"`{canon}` {non_reg}.")
        deps.append(
            Dependency(
                ecosystem="PyPI",
                name=canon,
                version=ver,
                version_source=vsrc,
                dev=is_dev,
                non_registry_reason=non_reg,
            )
        )
    return deps, notes


def _uv_all_locked(project: Path) -> tuple[list[tuple[str, str, str, bool | None]], list[dict[str, str]], str | None]:
    uv_lock = project / "uv.lock"
    if not uv_lock.is_file():
        return [], [], None
    attested: list[tuple[str, str, str, bool | None]] = []
    unverifiable: list[dict[str, str]] = []
    for pkg in _read_toml_obj(uv_lock).get("package") or []:
        if not isinstance(pkg, dict) or not pkg.get("name") or not pkg.get("version"):
            continue
        src = pkg.get("source") or {}
        if isinstance(src, dict) and (src.get("editable") or src.get("virtual")):
            continue
        cname, ver = _norm_pypi(str(pkg["name"])), str(pkg["version"])
        reg_url = src.get("registry") if isinstance(src, dict) else None
        if isinstance(src, dict) and _is_public_pypi_registry(reg_url):
            attested.append(("PyPI", cname, ver, None))
        elif isinstance(src, dict) and reg_url:
            unverifiable.append(
                {
                    "ecosystem": "PyPI",
                    "name": cname,
                    "version": ver,
                    "reason": f"resolves from custom registry {reg_url}, not PyPI",
                }
            )
        else:
            kind = next(iter(src), "unknown") if isinstance(src, dict) else "unknown"
            unverifiable.append(
                {"ecosystem": "PyPI", "name": cname, "version": ver, "reason": f"resolves from {kind} source, not PyPI"}
            )
    return attested, unverifiable, "uv.lock"


_GOMOD_BLOCK_RE = re.compile(r"^(require|replace|exclude|retract)\s*\($")
_GOMOD_REQ_RE = re.compile(
    r'^\s*(?:require\s+)?(?:"([^"]+)"|`([^`]+)`|([\w.\-]+(?:\.[\w.\-]+)*/[^\s]+))\s+(?:"(v[^"]+)"|`(v[^`]+)`|(v[^\s]+))'
)
_GOMOD_REPLACE_RE = re.compile(
    r'^\s*(?:replace\s+)?(?P<old>"[^"]+"|`[^`]+`|[^\s=>]+)'
    r'(?:\s+(?P<old_ver>"v[^"]+"|`v[^`]+`|v[^\s=>]+))?'
    r'\s*=>\s*(?P<target>.+?)\s*$'
)
_GO_VER_RE = re.compile(r"^go\s+(\d+)\.(\d+)", re.MULTILINE)


def _unquote_gomod_token(tok: str) -> str:
    s = tok.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "`"):
        return s[1:-1]
    return s


def _extract_gomod_replaces(text: str) -> tuple[dict[tuple[str, str | None], str], int]:
    """Return `({(old_mod, old_ver_or_None): replacement_target}, other_directive_count)`."""
    replaces: dict[tuple[str, str | None], str] = {}
    other_directives = 0
    block: str | None = None
    for raw in text.splitlines():
        no_comment = raw.split("//", 1)[0].strip()
        if not no_comment:
            continue
        if m_op := _GOMOD_BLOCK_RE.match(no_comment):
            block = m_op.group(1)
            continue
        if no_comment == ")":
            block = None
            continue
        if block == "replace" or re.match(r"^replace\s+", no_comment):
            m_rep = _GOMOD_REPLACE_RE.match(no_comment)
            if m_rep:
                old_mod = _unquote_gomod_token(m_rep.group("old"))
                old_ver = m_rep.group("old_ver")
                old_ver_norm = _unquote_gomod_token(old_ver).removeprefix("v") if old_ver else None
                replaces[(old_mod, old_ver_norm)] = m_rep.group("target").strip()
        elif block in {"exclude", "retract"} or re.match(r"^(?:exclude|retract)\s+", no_comment):
            other_directives += 1
    return replaces, other_directives


def _lookup_gomod_replace(replaces: dict[tuple[str, str | None], str], mod: str, ver: str) -> str | None:
    if (mod, ver) in replaces:
        return replaces[(mod, ver)]
    if (mod, None) in replaces:
        return replaces[(mod, None)]
    return None


def _classify_gomod_line(line: str, block: str | None) -> tuple[str | None, str]:
    stripped = line.strip()
    if m_op := _GOMOD_BLOCK_RE.match(stripped):
        return m_op.group(1), "ignore"
    if stripped == ")":
        return None, "ignore"
    if block in {"replace", "exclude", "retract"} or re.match(r"^(?:replace|exclude|retract)\s+", stripped):
        return block, "directive"
    if block not in {"require", None}:
        return block, "ignore"
    if not _GOMOD_REQ_RE.match(line):
        return block, "ignore"
    if block is None and not re.match(r"^require\s+", stripped):
        return block, "ignore"
    return block, ("indirect" if "// indirect" in line else "require")


def _extract_gomod_req(line: str) -> tuple[str, str] | None:
    m = _GOMOD_REQ_RE.match(line)
    if not m:
        return None
    mod = m.group(1) or m.group(2) or m.group(3)
    ver = m.group(4) or m.group(5) or m.group(6)
    return (mod, ver.removeprefix("v"))


def _parse_go(project: Path) -> tuple[list[Dependency], list[str]]:
    gomod = project / "go.mod"
    if not gomod.is_file():
        return [], []
    text = _read_utf8(gomod)
    replaces, other_directives = _extract_gomod_replaces(text)
    deps: list[Dependency] = []
    notes: list[str] = []
    block: str | None = None
    for ln in text.splitlines():
        block, kind = _classify_gomod_line(ln, block)
        if kind == "require":
            req = _extract_gomod_req(ln)
            if req:
                mod_name, mod_ver = req
                replaced_to = _lookup_gomod_replace(replaces, mod_name, mod_ver)
                non_reg = (
                    f"replaced via go.mod replace directive -> {replaced_to}" if replaced_to else None
                )
                if non_reg:
                    notes.append(f"`{mod_name}` {non_reg}; original module not queried against public Go proxy/OSV.")
                deps.append(
                    Dependency(
                        ecosystem="Go",
                        name=mod_name,
                        version=mod_ver,
                        version_source="go-mod-minimum",
                        dev=None,
                        non_registry_reason=non_reg,
                    )
                )
    if other_directives:
        notes.append(f"{other_directives} exclude/retract directives in go.mod were noted and excluded from direct requirements.")
    return deps, notes


def _go_all_indirect(project: Path) -> tuple[list[tuple[str, str, str, bool | None]], list[dict[str, str]], str | None]:
    gomod = project / "go.mod"
    if not gomod.is_file():
        return [], [], None
    text = _read_utf8(gomod)
    m_ver = _GO_VER_RE.search(text)
    if not m_ver or (int(m_ver.group(1)), int(m_ver.group(2))) < (1, 17):
        return [], [], None
    replaces, _ = _extract_gomod_replaces(text)
    out: list[tuple[str, str, str, bool | None]] = []
    unverifiable: list[dict[str, str]] = []
    block: str | None = None
    for ln in text.splitlines():
        block, kind = _classify_gomod_line(ln, block)
        if kind == "indirect":
            req = _extract_gomod_req(ln)
            if req:
                mod_name, mod_ver = req
                replaced_to = _lookup_gomod_replace(replaces, mod_name, mod_ver)
                if replaced_to:
                    unverifiable.append(
                        {
                            "ecosystem": "Go",
                            "name": mod_name,
                            "version": mod_ver,
                            "reason": f"replaced via go.mod replace directive -> {replaced_to}",
                        }
                    )
                else:
                    out.append(("Go", mod_name, mod_ver, None))
    return out, unverifiable, "go.mod"


# --------------------------------------------------------- Source Adapters


_AUTOMATION_HINTS = ("-bot", "bot-", "-ci", "npm-cli", "github-actions", "dependabot", "renovate")
_TWO_SEGMENT_FORGES = ("github.com", "bitbucket.org")
_HOST_SHORTHAND = {"github": "github.com", "gitlab": "gitlab.com", "bitbucket": "bitbucket.org"}


def _looks_automated(account: str) -> bool:
    low = account.lower()
    return low in {"bot", "ci"} or any(h in low for h in _AUTOMATION_HINTS)


def normalize_repo_slug(raw: str) -> str:
    text = (raw or "").strip().removeprefix("git+")
    text = text.split("#", 1)[0].split("?", 1)[0].strip()
    for prefix, host in _HOST_SHORTHAND.items():
        if text.startswith(f"{prefix}:") and not text.startswith(f"{prefix}://"):
            text = f"{host}/{text[len(prefix) + 1 :]}"
            break
    for scheme in ("https://", "http://", "ssh://", "git://"):
        text = text.removeprefix(scheme)
    if "@" in text.split("/", 1)[0]:
        text = text.split("@", 1)[1].replace(":", "/", 1)
    text = text.strip("/").removeprefix("www.")
    parts = [p for p in text.split("/") if p]
    if parts and "." not in parts[0] and len(parts) == 2:
        parts = ["github.com", *parts]
    if parts:
        parts[0] = parts[0].lower()
    if parts and parts[0] in _TWO_SEGMENT_FORGES and len(parts) > 3:
        parts = parts[:3]
    elif parts and "-" in parts[1:]:
        # Preserve GitLab subgroup hierarchies while stripping `/-/tree/...` UI suffixes.
        dash_idx = parts.index("-", 1)
        parts = parts[:dash_idx]
    if parts:
        parts[-1] = parts[-1].removesuffix(".git")
    return "/".join(parts)


def _check_osv_count(queries: Sequence[Any], results: Sequence[Any]) -> None:
    if len(results) != len(queries):
        raise Unavailable(f"OSV returned {len(results)} results for {len(queries)} positional queries")


def osv_query_batch(http: CachingHttp, queries: Sequence[tuple[str, str, str | None]]) -> list[list[str]]:
    out: list[list[str]] = []
    for start in range(0, len(queries), OSV_BATCH_MAX):
        chunk = queries[start : start + OSV_BATCH_MAX]
        payload = {
            "queries": [
                {"package": {"name": n, "ecosystem": e}, **({"version": v} if v else {})}
                for e, n, v in chunk
            ]
        }
        doc = http.post_json("https://api.osv.dev/v1/querybatch", payload)
        results = doc.get("results") or []
        _check_osv_count(chunk, results)
        out.extend([str(v["id"]) for v in (r or {}).get("vulns", []) if isinstance(v, dict) and v.get("id")] for r in results)
    return out


def fetch_crates_io(http: CachingHttp, name: str, version: str | None) -> dict[str, Any]:
    quoted = urllib.parse.quote(name, safe="")
    doc = http.get_json(f"https://crates.io/api/v1/crates/{quoted}")
    crate = doc.get("crate") or {}
    versions = doc.get("versions") or []
    latest = crate.get("max_stable_version") or crate.get("max_version")
    target_ver = version or latest
    ver_doc = next((v for v in versions if isinstance(v, dict) and v.get("num") == target_ver), None)

    owners_list: list[str] = []
    try:
        owners_doc = http.get_json(f"https://crates.io/api/v1/crates/{quoted}/owners")
        for u in owners_doc.get("users") or []:
            if isinstance(u, dict) and u.get("login"):
                owners_list.append(str(u["login"]))
    except Unavailable:
        pass

    repo_raw = crate.get("repository")
    return {
        "latest": str(latest) if latest else None,
        "yanked": bool(ver_doc.get("yanked")) if isinstance(ver_doc, dict) else None,
        "yank_version": target_ver if isinstance(ver_doc, dict) else None,
        "maintainers": owners_list,
        "human_maintainers": [m for m in owners_list if not _looks_automated(m)],
        "automated_maintainers": [m for m in owners_list if _looks_automated(m)],
        "downloads_recent": crate.get("recent_downloads"),
        "repository": normalize_repo_slug(repo_raw) if isinstance(repo_raw, str) and repo_raw else None,
    }


def fetch_npm(http: CachingHttp, name: str, version: str | None = None) -> dict[str, Any]:
    quoted = urllib.parse.quote(name, safe="@").replace("/", "%2F")
    doc = http.get_json(f"https://registry.npmjs.org/{quoted}")
    latest = (doc.get("dist-tags") or {}).get("latest")
    versions = doc.get("versions") or {}
    target_ver = version or latest
    vdoc: dict[str, Any] | None = None
    if target_ver and isinstance(versions, dict) and target_ver in versions and isinstance(versions[target_ver], dict):
        vdoc = versions[target_ver]
    elif version:
        # Try version-specific manifest endpoint if abbreviated packument omitted the locked version.
        try:
            ver_quoted = urllib.parse.quote(version, safe="")
            cand = http.get_json(f"https://registry.npmjs.org/{quoted}/{ver_quoted}")
            if isinstance(cand, dict) and cand.get("version"):
                vdoc = cand
        except Unavailable:
            vdoc = None
    elif not latest:
        raise Unavailable("npm packument dist-tags.latest missing from versions table")

    maintainers = [
        str(m.get("name") if isinstance(m, dict) else m)
        for m in (doc.get("maintainers") or [])
        if (m.get("name") if isinstance(m, dict) else m)
    ]
    repo = (vdoc.get("repository") if vdoc else None) or doc.get("repository")
    repo_url = repo.get("url") if isinstance(repo, dict) else repo
    if vdoc is not None:
        scripts = vdoc.get("scripts") if isinstance(vdoc.get("scripts"), dict) else {}
        has_install: bool | None = bool(vdoc.get("hasInstallScript")) or any(
            k in scripts for k in ("preinstall", "install", "postinstall")
        )
        provenance: bool | None = bool((vdoc.get("dist") or {}).get("attestations"))
        deprecated: Any = vdoc.get("deprecated")
        version_found = True
    else:
        has_install = None
        provenance = None
        deprecated = None
        version_found = False

    return {
        "latest": str(latest) if latest else None,
        "resolved_version": str(target_ver) if target_ver else None,
        "version_found": version_found,
        "maintainers": maintainers,
        "human_maintainers": [m for m in maintainers if not _looks_automated(m)],
        "automated_maintainers": [m for m in maintainers if _looks_automated(m)],
        "has_install_script": has_install,
        "provenance": provenance,
        "deprecated": deprecated,
        "repository": normalize_repo_slug(repo_url) if isinstance(repo_url, str) and repo_url else None,
    }


def fetch_pypi(http: CachingHttp, name: str, version: str | None) -> dict[str, Any]:
    doc = http.get_json(f"https://pypi.org/pypi/{name}/json")
    info = doc.get("info") or {}
    releases = doc.get("releases") or {}
    latest = info.get("version")
    target = version if (version and version in releases) else None
    files = releases.get(target) if target else None
    urls = info.get("project_urls") or {}
    repo_url = None
    for label in ("Source", "Source Code", "Repository", "Code", "GitHub", "Homepage"):
        cand = urls.get(label)
        if isinstance(cand, str) and ("github.com" in cand or "gitlab" in cand):
            repo_url = cand
            break
    return {
        "latest": str(latest) if latest else None,
        "yank_version": target,
        "yanked": any(bool(f.get("yanked")) for f in files if isinstance(f, dict)) if isinstance(files, list) else None,
        "yanked_reason": (
            next((f.get("yanked_reason") for f in files if isinstance(f, dict) and f.get("yanked")), None)
            if isinstance(files, list)
            else None
        ),
        "repository": normalize_repo_slug(repo_url) if repo_url else None,
    }


def fetch_go_proxy_latest(http: CachingHttp, module: str) -> dict[str, Any]:
    escaped = re.sub(r"[A-Z]", lambda m: "!" + m.group(0).lower(), module)
    return http.get_json(f"https://proxy.golang.org/{escaped}/@latest")


def fetch_depsdev_repo(http: CachingHttp, ecosystem: str, name: str, version: str | None) -> str:
    sys_map = {"npm": "npm", "PyPI": "pypi", "Go": "go", "crates.io": "cargo"}
    sys_name = sys_map.get(ecosystem)
    if not sys_name or not version:
        raise Unavailable("missing ecosystem or resolved version for deps.dev lookup")
    v_arg = f"v{version}" if (sys_name == "go" and not version.startswith("v")) else version
    quoted = name.replace("/", "%2F")
    doc = http.get_json(f"https://api.deps.dev/v3alpha/systems/{sys_name}/packages/{quoted}/versions/{v_arg}")
    for proj in doc.get("relatedProjects") or []:
        if isinstance(proj, dict) and proj.get("relationType") == "SOURCE_REPO":
            ident = (proj.get("projectKey") or {}).get("id")
            if isinstance(ident, str) and ident:
                return normalize_repo_slug(ident)
    for lnk in doc.get("links") or []:
        if isinstance(lnk, dict) and lnk.get("label") == "SOURCE_REPO" and lnk.get("url"):
            return normalize_repo_slug(str(lnk["url"]))
    raise Unavailable("deps.dev lists no SOURCE_REPO relation")


def fetch_github_repo(http: CachingHttp, repo_id: str, token: str | None) -> dict[str, Any]:
    slug = normalize_repo_slug(repo_id)
    if not slug.startswith("github.com/"):
        raise RepoIdentifierError(f"non-GitHub repository host: {slug}")
    owner_repo = slug.removeprefix("github.com/")
    if owner_repo.count("/") != 1:
        raise RepoIdentifierError(f"invalid GitHub owner/repo: {repo_id}")
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    doc = http.get_json(f"https://api.github.com/repos/{owner_repo}", headers=headers)

    owner = owner_repo.split("/", 1)[0]
    sec_policy: bool | None = False
    inconclusive = False
    for cand in (
        f"{owner_repo}/contents/SECURITY.md",
        f"{owner_repo}/contents/.github/SECURITY.md",
        f"{owner}/.github/contents/SECURITY.md",
    ):
        try:
            http.get_json(f"https://api.github.com/repos/{cand}", headers=headers)
            sec_policy = True
            break
        except NotFound:
            continue
        except Unavailable:
            inconclusive = True
    if sec_policy is False and inconclusive:
        sec_policy = None

    return {
        "pushed_at": doc.get("pushed_at"),
        "archived": bool(doc.get("archived")),
        "security_policy": sec_policy,
    }


def fetch_scorecard(http: CachingHttp, repo_id: str) -> dict[str, int]:
    slug = normalize_repo_slug(repo_id)
    doc = http.get_json(f"https://api.scorecard.dev/projects/{slug}")
    scores = {str(c["name"]): int(c.get("score", -1)) for c in (doc.get("checks") or []) if isinstance(c, dict) and c.get("name")}
    return {name: scores[name] for name in SCORECARD_CHECKS if name in scores}


def detect_gh_token() -> str | None:
    try:
        out = subprocess.run(
            ["gh", "auth", "token"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
            check=False,
        )
        return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


# --------------------------------------------------------- Signal Assembly


def _unavailable_reason(exc: Exception, source_label: str) -> str:
    txt = str(exc)
    if isinstance(exc, NotFound):
        return f"not published on {source_label}"
    if "rate limited" in txt:
        return f"{source_label} rate-limited this run"
    if "offline" in txt:
        return f"{source_label} entry missing from local cache during --offline run"
    return f"{source_label} unavailable"


def _human_days(days: int) -> str:
    if days < 60:
        return f"{days} days"
    if days < 730:
        return f"{round(days / 30.4)} months"
    return f"{days / 365.25:.0f} years"


def _staleness_signal(pushed_at: str | None) -> Signal:
    if not pushed_at:
        return Signal.unassessable("repository metadata carries no pushed_at timestamp")
    try:
        dt = datetime.fromisoformat(pushed_at.replace("Z", "+00:00"))
    except ValueError:
        return Signal.unassessable(f"unparseable pushed_at timestamp {pushed_at!r}")
    if dt.tzinfo is None:
        return Signal.unassessable(f"timezone-naive pushed_at timestamp {pushed_at!r}")
    days = (datetime.now(timezone.utc) - dt).days
    if days < 0:
        return Signal.clean("pushed recently (ahead of local clock)", pushed_at)
    if days > STALE_DAYS:
        return Signal.flagged(f"no push in {_human_days(days)} (last {pushed_at[:10]})", pushed_at)
    return Signal.clean(f"pushed {_human_days(days)} ago", pushed_at)


def _publisher_signal(maintainers: list[str], humans: list[str], bots: list[str], provenance: bool) -> Signal:
    if provenance:
        return Signal.unassessable(
            "publishes from CI with provenance; effective publisher set is repo merge ACL (not externally observable)",
            maintainers,
        )
    if not maintainers:
        return Signal.unassessable("registry returned 0 listed publishers", [])
    if not humans:
        return Signal.unassessable("all listed registry accounts match automation heuristics", maintainers)
    if len(humans) == 1:
        bot_note = f" (excluding automated: {', '.join(bots)})" if bots else ""
        return Signal.flagged(f"single human publisher ({humans[0]}){bot_note}", maintainers)
    return Signal.clean(f"{len(humans)} human publishers hold registry ACL", maintainers)


def _enrich_repo_and_scorecard(http: CachingHttp, dep: Dependency, gh_tok: str | None) -> None:
    if not dep.repo:
        for c in ("archived", "staleness", "security_policy", *TIER_SCORECARD):
            dep.signals[c] = Signal.unassessable("no source repository resolved for package")
        return
    try:
        rmeta = fetch_github_repo(http, dep.repo, gh_tok)
    except RepoIdentifierError as exc:
        for c in ("archived", "staleness", "security_policy", *TIER_SCORECARD):
            dep.signals[c] = Signal.unassessable(str(exc), dep.repo)
        return
    except Unavailable as exc:
        reason = _unavailable_reason(exc, "GitHub API")
        for c in ("archived", "staleness", "security_policy", *TIER_SCORECARD):
            dep.signals[c] = Signal.unassessable(reason)
        return

    dep.signals["archived"] = (
        Signal.flagged("source repository is archived", True)
        if rmeta["archived"]
        else Signal.clean("source repository is active", False)
    )
    dep.signals["staleness"] = _staleness_signal(rmeta["pushed_at"])
    pol = rmeta["security_policy"]
    dep.signals["security_policy"] = (
        Signal.unassessable("could not verify SECURITY.md presence")
        if pol is None
        else Signal.clean("SECURITY.md published" if pol else "no SECURITY.md found", pol)
    )

    try:
        sc = fetch_scorecard(http, dep.repo)
    except Unavailable as exc:
        sc_reason = (
            "OpenSSF Scorecard has no report for this repository"
            if isinstance(exc, NotFound)
            else _unavailable_reason(exc, "Scorecard API")
        )
        for c in TIER_SCORECARD:
            dep.signals[c] = Signal.unassessable(sc_reason)
        return

    for check_name, (crit, threshold) in SCORECARD_CHECKS.items():
        val = sc.get(check_name)
        if val is None or val < 0:
            dep.signals[crit] = Signal.unassessable(f"Scorecard did not evaluate {check_name}")
        elif threshold is not None and val < threshold:
            dep.signals[crit] = Signal.flagged(f"{check_name} scored {val}/10 (< {threshold})", val)
        else:
            dep.signals[crit] = Signal.clean(f"{check_name} scored {val}/10", val)


AMBIGUOUS_VERSION_SOURCES = ("ambiguous-lockfile", "conflicting-pins")


def _advisory_signal(dep: Dependency, osv_map: dict[str, list[str]]) -> Signal:
    if dep.version_source == "ambiguous-lockfile":
        return Signal.unassessable(
            "lockfile lists multiple versions; direct version could not be uniquely resolved for advisory lookup"
        )
    if dep.version_source == "conflicting-pins":
        return Signal.unassessable(
            "conflicting version pins declared; direct version could not be uniquely resolved for advisory lookup"
        )
    if dep.key not in osv_map:
        return Signal.unassessable("OSV did not return a result for this package")
    ids = osv_map[dep.key]
    if not ids:
        if dep.exists is not True:
            return Signal.unassessable(
                "OSV returned 0 advisories, but package existence in its registry was not confirmed"
            )
        return Signal.clean("0 advisories recorded for resolved version", [])
    noun = "advisory" if len(ids) == 1 else "advisories"
    return Signal.flagged(
        f"{len(ids)} {noun} ({', '.join(ids[:5])}) @ {dep.version or 'unpinned'} ({dep.version_source})",
        ids,
    )


def discover_direct_dependencies(project: Path) -> tuple[list[Dependency], list[str]]:
    found: list[Dependency] = []
    notes: list[str] = []
    for parser in (_parse_cargo, _parse_npm, _parse_pypi, _parse_go):
        d_list, n_list = parser(project)
        found.extend(d_list)
        notes.extend(n_list)
    dedup: dict[str, Dependency] = {}
    for d in found:
        prev = dedup.get(d.key)
        if prev is None or (prev.dev is True and d.dev is not True):
            dedup[d.key] = d
    return list(dedup.values()), notes


def run_audit(project: Path, *, cache_dir: Path, offline: bool) -> dict[str, Any]:
    deps, notes = discover_direct_dependencies(project)
    if not deps:
        raise SystemExit(
            f"error: 0 direct dependencies discovered under {project} (refusing vacuous report)"
        )

    gh_tok = None if offline else detect_gh_token()
    http = CachingHttp(cache_dir, offline=offline, auth_marker="gh" if gh_tok else "anon")
    if http.cache_caveat:
        notes.append(http.cache_caveat)

    reg_deps = [d for d in deps if not d.non_registry_reason]
    for d in deps:
        if d.non_registry_reason:
            for c in CRITERIA:
                d.signals[c] = Signal.unassessable(NON_REGISTRY_REASON, d.non_registry_reason)

    reg_cache: dict[str, dict[str, Any]] = {}
    for d in reg_deps:
        try:
            if d.ecosystem == "crates.io":
                meta = fetch_crates_io(http, d.name, d.version)
            elif d.ecosystem == "npm":
                meta = fetch_npm(http, d.name, d.version)
            elif d.ecosystem == "PyPI":
                meta = fetch_pypi(http, d.name, d.version)
            else:
                fetch_go_proxy_latest(http, d.name)
                meta = {}
            d.exists = True
            reg_cache[d.key] = meta
            if not d.version and d.version_source not in AMBIGUOUS_VERSION_SOURCES and meta.get("latest"):
                d.version = str(meta["latest"])
                d.version_source = "latest-release"
            if not d.repo and meta.get("repository"):
                d.repo = str(meta["repository"])
        except NotFound:
            d.exists = False
        except Unavailable:
            pass

    osv_map: dict[str, list[str]] = {}
    osv_eligible = [d for d in reg_deps if d.version_source not in AMBIGUOUS_VERSION_SOURCES]
    if osv_eligible:
        try:
            batch_res = osv_query_batch(http, [(d.ecosystem, d.name, d.version) for d in osv_eligible])
            _check_osv_count(osv_eligible, batch_res)
            osv_map = {d.key: ids for d, ids in zip(osv_eligible, batch_res)}
        except Unavailable as exc:
            notes.append(f"OSV batch query unavailable ({exc}); direct advisory coverage is unassessable.")

    for d in reg_deps:
        if not d.repo and d.version:
            try:
                d.repo = fetch_depsdev_repo(http, d.ecosystem, d.name, d.version)
            except Unavailable:
                if d.ecosystem == "Go":
                    guess = normalize_repo_slug(re.sub(r"/v\d+$", "", d.name))
                    if guess.startswith(("github.com/", "gitlab.com/")):
                        d.repo = guess

    for d in reg_deps:
        d.signals["advisories"] = _advisory_signal(d, osv_map)
        meta = reg_cache.get(d.key)
        if d.ecosystem == "npm":
            if meta is None:
                for c in ("deprecated", "publisher_concentration", "install_script", "provenance"):
                    d.signals[c] = Signal.unassessable("npm registry metadata unavailable")
            else:
                if not meta.get("version_found"):
                    ver_lbl = meta.get("resolved_version") or d.version or "unknown"
                    d.signals["deprecated"] = Signal.unassessable(f"npm version {ver_lbl} metadata unavailable")
                    d.signals["install_script"] = Signal.unassessable(f"npm version {ver_lbl} metadata unavailable")
                    d.signals["provenance"] = Signal.unassessable(f"npm version {ver_lbl} metadata unavailable")
                    d.signals["publisher_concentration"] = _publisher_signal(
                        meta["maintainers"], meta["human_maintainers"], meta["automated_maintainers"], False
                    )
                else:
                    dep_msg = meta.get("deprecated")
                    d.signals["deprecated"] = (
                        Signal.flagged(f"deprecated: {dep_msg}", dep_msg)
                        if dep_msg
                        else Signal.clean("not deprecated", False)
                    )
                    d.signals["publisher_concentration"] = _publisher_signal(
                        meta["maintainers"],
                        meta["human_maintainers"],
                        meta["automated_maintainers"],
                        bool(meta["provenance"]),
                    )
                    d.signals["install_script"] = (
                        Signal.flagged("declares npm install hook script", True)
                        if meta["has_install_script"]
                        else Signal.clean("no install hook script", False)
                    )
                    d.signals["provenance"] = Signal.clean(
                        "publishes with provenance" if meta["provenance"] else "no publish provenance",
                        bool(meta["provenance"]),
                    )
            try:
                quoted = urllib.parse.quote(d.name, safe="@").replace("/", "%2F")
                dl = int(http.get_json(f"https://api.npmjs.org/downloads/point/last-week/{quoted}").get("downloads", -1))
                if dl >= 0:
                    vol = "low" if dl < LOW_DOWNLOADS_PER_WEEK else "normal"
                    d.signals["downloads"] = Signal.clean(f"{dl:,}/week ({vol})", dl)
                else:
                    d.signals["downloads"] = Signal.unassessable("npm returned no download count")
            except Unavailable as exc:
                d.signals["downloads"] = Signal.unassessable(_unavailable_reason(exc, "npm downloads API"))

        elif d.ecosystem == "crates.io":
            if meta is None:
                d.signals["deprecated"] = Signal.unassessable("crates.io metadata unavailable")
                d.signals["publisher_concentration"] = Signal.unassessable("crates.io owners unavailable")
                d.signals["downloads"] = Signal.unassessable("crates.io downloads unavailable")
            else:
                if d.version_source == "ambiguous-lockfile":
                    d.signals["deprecated"] = Signal.unassessable(
                        "Cargo.lock lists multiple versions; direct version could not be uniquely resolved"
                    )
                elif meta["yanked"] is None:
                    d.signals["deprecated"] = Signal.unassessable(f"version {d.version} not found on crates.io")
                elif meta["yanked"]:
                    d.signals["deprecated"] = Signal.flagged(f"crate version {meta['yank_version']} is yanked", True)
                else:
                    d.signals["deprecated"] = Signal.clean(f"crate version {meta['yank_version']} is not yanked", False)
                d.signals["publisher_concentration"] = _publisher_signal(
                    meta["maintainers"], meta["human_maintainers"], meta["automated_maintainers"], False
                )
                dl_recent = meta.get("downloads_recent")
                if isinstance(dl_recent, int):
                    d.signals["downloads"] = Signal.clean(f"{dl_recent:,} recent downloads (90d)", dl_recent)
                else:
                    d.signals["downloads"] = Signal.unassessable("crates.io recent_downloads missing")
            d.signals["install_script"] = Signal.unassessable(
                "Cargo build.rs execution requires inspecting crate tarball contents"
            )
            d.signals["provenance"] = Signal.unassessable("crates.io publish provenance not exposed via v1 API")

        elif d.ecosystem == "PyPI":
            d.signals["publisher_concentration"] = Signal.unassessable("PyPI exposes no public upload ACL")
            d.signals["downloads"] = Signal.unassessable("PyPI JSON API disables download counters")
            d.signals["provenance"] = Signal.unassessable("PyPI attestation bundle not inspected")
            d.signals["install_script"] = Signal.unassessable("depends on wheel vs sdist selection at install time")
            if d.version_source == "ambiguous-lockfile":
                d.signals["deprecated"] = Signal.unassessable(
                    "uv.lock lists multiple versions; direct version could not be uniquely resolved"
                )
            elif d.version_source == "conflicting-pins":
                d.signals["deprecated"] = Signal.unassessable(
                    "conflicting version pins declared; direct version could not be uniquely resolved"
                )
            elif meta is None or meta["yanked"] is None:
                d.signals["deprecated"] = Signal.unassessable(f"PyPI yank status unavailable for {d.version or d.name}")
            elif meta["yanked"]:
                d.signals["deprecated"] = Signal.flagged(
                    f"release {meta['yank_version']} is yanked ({meta['yanked_reason'] or 'no reason'})", True
                )
            else:
                d.signals["deprecated"] = Signal.clean(f"release {meta['yank_version']} is not yanked", False)

        else:  # Go
            d.signals["publisher_concentration"] = Signal.unassessable("Go modules use VCS write ACLs, not a registry ACL")
            d.signals["downloads"] = Signal.unassessable("Go module proxy publishes no download counters")
            d.signals["provenance"] = Signal.unassessable("Go relies on sumdb rather than registry publish attestations")
            d.signals["deprecated"] = Signal.unassessable("Go module deprecation requires reading upstream go.mod")
            d.signals["install_script"] = Signal.clean("Go module downloads execute no install-time hooks", False)

        _enrich_repo_and_scorecard(http, d, gh_tok)

    transitive = _sweep_transitive(http, project, deps, notes)
    return _assemble_and_validate_artifact(project, deps, notes, transitive, http)


def _sweep_transitive(
    http: CachingHttp, project: Path, direct_deps: Sequence[Dependency], notes: list[str]
) -> dict[str, Any]:
    gathered: list[tuple[str, str, str, bool | None]] = []
    unverifiable: list[dict[str, str]] = []
    sources_used: list[str] = []
    for att, unv, src in (
        _cargo_all_locked(project),
        _npm_all_locked(project),
        _uv_all_locked(project),
        _go_all_indirect(project),
    ):
        gathered.extend(att)
        unverifiable.extend(unv)
        if src:
            sources_used.append(src)

    if not sources_used:
        return {
            "examined": False,
            "reason": "no supported lockfile present (Cargo.lock, package-lock.json, uv.lock, or go 1.17+ go.mod)",
            "sources": [],
            "lockfile_entries": 0,
            "excluded_direct": 0,
            "total": 0,
            "checked": 0,
            "flagged": [],
            "unverifiable": [],
        }

    direct_triples = {(d.ecosystem, d.name, d.version) for d in direct_deps if d.version}
    all_triples = {(e, n, v) for e, n, v, _ in gathered} | {
        (u["ecosystem"], u["name"], u["version"]) for u in unverifiable
    }

    merged: dict[tuple[str, str, str], bool | None] = {}
    for eco, name, ver, is_dev in gathered:
        key = (eco, name, ver)
        if key in direct_triples:
            continue
        if key not in merged or is_dev is False:
            merged[key] = is_dev

    dedup_unv: list[dict[str, str]] = []
    seen_unv = set(merged) | direct_triples
    for u in unverifiable:
        ukey = (u["ecosystem"], u["name"], u["version"])
        if ukey not in seen_unv:
            seen_unv.add(ukey)
            dedup_unv.append(u)

    for eco, name, ver in sorted(merged):
        if eco != "Go":
            continue
        try:
            fetch_go_proxy_latest(http, name)
        except NotFound:
            del merged[(eco, name, ver)]
            dedup_unv.append({"ecosystem": eco, "name": name, "version": ver, "reason": "Go module proxy returned 404/410"})
        except Unavailable:
            del merged[(eco, name, ver)]
            dedup_unv.append({"ecosystem": eco, "name": name, "version": ver, "reason": "Go module proxy unreachable"})

    triples = sorted(merged)
    excluded_direct = len(all_triples & direct_triples)
    total_beyond = len(triples) + len(dedup_unv)
    flagged: list[dict[str, Any]] = []
    checked = 0
    reason: str | None = None

    if triples:
        try:
            res = osv_query_batch(http, triples)
            _check_osv_count(triples, res)
            checked = len(triples)
            for (e, n, v), ids in zip(triples, res):
                if ids:
                    flagged.append({"ecosystem": e, "name": n, "version": v, "dev": merged[(e, n, v)], "advisories": ids})
        except Unavailable as exc:
            reason = f"OSV unreachable ({exc})"
            notes.append(f"Transitive OSV sweep unavailable: {exc}")

    return {
        "examined": True,
        "reason": reason,
        "sources": sources_used,
        "lockfile_entries": len(all_triples),
        "excluded_direct": excluded_direct,
        "total": total_beyond,
        "checked": checked,
        "flagged": flagged,
        "unverifiable": sorted(dedup_unv, key=lambda x: (x["ecosystem"], x["name"])),
    }


def _assemble_and_validate_artifact(
    project: Path,
    deps: list[Dependency],
    notes: list[str],
    transitive: dict[str, Any],
    http: CachingHttp,
) -> dict[str, Any]:
    keys = [d.key for d in deps]
    if len(keys) != len(set(keys)):
        raise ReconciliationError("duplicate dependency keys detected")

    expected = set(CRITERIA)
    cov_rows: dict[str, dict[str, int]] = {}
    for d in deps:
        if set(d.signals) != expected:
            raise ReconciliationError(f"{d.key} missing criteria: {sorted(expected - set(d.signals))}")

    for c in CRITERIA:
        counts = {st.value: 0 for st in State}
        for d in deps:
            counts[d.signals[c].state.value] += 1
        if sum(counts.values()) != len(deps):
            raise ReconciliationError(f"coverage mismatch on {c}")
        cov_rows[c] = counts

    if transitive["examined"]:
        if transitive["total"] + transitive["excluded_direct"] != transitive["lockfile_entries"]:
            raise ReconciliationError("transitive lockfile ledger failed to reconcile")
        if transitive["checked"] + len(transitive["unverifiable"]) != transitive["total"] and not (
            transitive["checked"] == 0 and transitive.get("reason")
        ):
            raise ReconciliationError("transitive checked + unverifiable != total")

    ecosystems: dict[str, int] = {}
    for d in deps:
        ecosystems[d.ecosystem] = ecosystems.get(d.ecosystem, 0) + 1

    return {
        "target": str(project.resolve()),
        "scanned_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "ecosystems": dict(sorted(ecosystems.items())),
        "http_stats": http.stats,
        "coverage": {"total_dependencies": len(deps), "criteria": cov_rows},
        "transitive": transitive,
        "notes": notes,
        "dependencies": [
            {
                **{k: v for k, v in asdict(d).items() if k != "signals"},
                "flagged": d.flagged_criteria(),
                "signals": {
                    k: {"state": s.state.value, "detail": s.detail, "value": s.value}
                    for k, s in d.signals.items()
                },
            }
            for d in sorted(deps, key=lambda item: (item.ecosystem, item.name))
        ],
    }


def _safe_cell(val: Any) -> str:
    if val is None:
        return ""
    text = re.sub(r"\s+", " ", str(val)).strip()
    for ch in ("\\", "|", "`", "[", "]", "<", ">", "*", "_"):
        text = text.replace(ch, f"\\{ch}")
    return text


def _safe_code(val: Any) -> str:
    if val is None:
        return ""
    text = re.sub(r"\s+", " ", str(val)).strip()
    return text.replace("`", "'").replace("|", "\\|").replace("<", "&lt;").replace(">", "&gt;")


def render_markdown(artifact: dict[str, Any]) -> str:
    cov = artifact["coverage"]
    total = cov["total_dependencies"]
    ecos = ", ".join(f"{k}: {v}" for k, v in artifact["ecosystems"].items())
    tier_a_assessed = min(
        cov["criteria"][c][State.CLEAN.value] + cov["criteria"][c][State.FLAGGED.value]
        for c in TIER_A
    )
    lines = [
        f"# Dependency Supply-Chain Audit (`{Path(artifact['target']).name}`)",
        "",
        f"- **Direct dependencies**: `{total}` ({ecos})",
        f"- **Lowest Tier-A coverage**: `{tier_a_assessed}/{total}` assessed",
    ]
    trans = artifact["transitive"]
    if trans["examined"]:
        lines.append(
            f"- **Transitive lockfile advisories** (`{', '.join(trans['sources'])}`): "
            f"`{len(trans['flagged'])}` flagged across `{trans['checked']}` attested packages "
            f"(`{len(trans['unverifiable'])}` unverifiable)"
        )
    else:
        lines.append(f"- **Transitive lockfile advisories**: not examined ({trans['reason']})")
    lines.append("")

    # Order findings by blast radius: production/runtime direct -> dev/build direct -> transitive.
    flagged_deps = [d for d in artifact["dependencies"] if d["flagged"]]
    prod_flagged = [d for d in flagged_deps if d["dev"] is not True]
    dev_flagged = [d for d in flagged_deps if d["dev"] is True]

    lines.append("## 1. Direct Dependency Findings (Ordered by Blast Radius)")
    lines.append("")
    if not flagged_deps:
        lines.append("No flagged signals among assessed criteria (inspect Coverage below for unassessable gaps).")
        lines.append("")
    else:
        lines.extend(
            [
                "| Scope | Package | Version | Flagged Criteria & Evidence |",
                "| --- | --- | --- | --- |",
            ]
        )
        for scope_label, group in (("runtime", prod_flagged), ("dev/build", dev_flagged)):
            for d in group:
                ver_disp = f"{d['version'] or 'unpinned'} ({d['version_source']})"
                details = "; ".join(
                    f"**{CRITERION_LABELS[c]}**: {_safe_cell(d['signals'][c]['detail'])}"
                    for c in d["flagged"]
                )
                lines.append(
                    f"| `{scope_label}` | `{_safe_code(d['ecosystem'])}:{_safe_code(d['name'])}` | `{_safe_code(ver_disp)}` | {details} |"
                )
        lines.append("")

    if trans["examined"] and trans["flagged"]:
        lines.extend(
            [
                "## 2. Transitive Lockfile Advisories",
                "",
                "| Package | Locked Version | Advisories |",
                "| --- | --- | --- |",
            ]
        )
        for tf in trans["flagged"]:
            lines.append(
                f"| `{_safe_code(tf['ecosystem'])}:{_safe_code(tf['name'])}` | `{_safe_code(tf['version'])}` | `{_safe_code(', '.join(tf['advisories']))}` |"
            )
        lines.append("")

    lines.extend(
        [
            "## 3. Tri-State Coverage Matrix",
            "",
            "| Criterion | Clean | Flagged | Unassessable |",
            "| --- | ---: | ---: | ---: |",
        ]
    )
    for c in CRITERIA:
        row = cov["criteria"][c]
        lines.append(
            f"| {CRITERION_LABELS[c]} | {row[State.CLEAN.value]} | {row[State.FLAGGED.value]} | {row[State.UNASSESSABLE.value]} |"
        )
    lines.append("")

    if artifact["notes"]:
        lines.append("## 4. Method & Caveats")
        lines.append("")
        for n in artifact["notes"]:
            lines.append(f"- {_safe_cell(n)}")
        lines.append("")

    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Tri-state direct & lockfile-transitive dependency supply-chain auditor."
    )
    p.add_argument("project", type=Path, help="Target project directory containing manifests")
    p.add_argument("--format", choices=("markdown", "json"), default="markdown", help="Stdout report format")
    p.add_argument("--json-out", type=Path, help="Optional path to write full JSON artifact")
    p.add_argument("--md-out", type=Path, help="Optional path to write Markdown report")
    p.add_argument(
        "--cache",
        type=Path,
        default=Path(tempfile.gettempdir()) / f"supply-chain-audit-cache-{os.getuid() if hasattr(os, 'getuid') else 'local'}",
        help="Private HTTP cache directory outside the audited repository",
    )
    p.add_argument("--offline", action="store_true", help="Read only from local cache without network requests")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.project.is_dir():
        print(f"error: project directory not found: {args.project}", file=sys.stderr)
        return 1
    try:
        artifact = run_audit(args.project, cache_dir=args.cache, offline=args.offline)
    except ReconciliationError as exc:
        print(f"error: reconciliation failed: {exc}", file=sys.stderr)
        return 1

    json_text = json.dumps(artifact, indent=2, sort_keys=True) + "\n"
    md_text = render_markdown(artifact)

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json_text, encoding="utf-8")
    if args.md_out:
        args.md_out.parent.mkdir(parents=True, exist_ok=True)
        args.md_out.write_text(md_text, encoding="utf-8")

    sys.stdout.write(json_text if args.format == "json" else md_text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
