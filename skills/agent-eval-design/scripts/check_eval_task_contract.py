#!/usr/bin/env python3
"""Zero-dependency stdlib static contract scanner for containerized agent-eval task directories.

Compatible with baseline Python 3.9+ (uses stdlib tomllib on Python 3.11+ and a strict
stdlib TOML subset parser fallback on Python 3.9/3.10).

Static filesystem/text checks ONLY — cannot prove runtime container isolation,
kernel network enforcement, or live verifier bidirectionality.

Exit codes:
  0 — Static contract checks PASSED
  1 — Static contract violation(s) detected
  2 — Missing/malformed task directory, unreadable file, or invalid task.toml syntax
"""

from __future__ import annotations

import argparse
import json
import os
import posixpath
import re
import shlex
import sys
from pathlib import Path
from typing import Any

STATIC_CAVEAT = (
    "static filesystem/text scan only — does not prove runtime container separation, "
    "network enforcement, or live bidirectional verifier behavior"
)

CANARY_RE = re.compile(
    r"^\s*<!--[^>]*\bcanary\b[^>]*\bGUID\b[\s:=]+"
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b[^>]*-->",
    re.IGNORECASE,
)
DOCKER_FROM_RE = re.compile(r"^\s*FROM\s+\S+", re.IGNORECASE)
DOCKER_COPY_ADD_RE = re.compile(r"^\s*(COPY|ADD)\s+(.+)$", re.IGNORECASE)
DOCKER_USER_RE = re.compile(r"^\s*USER\s+(\S+)", re.IGNORECASE)
REWARD_WIPE_RE = re.compile(
    r"(?:^\s*rm\s+(?:-[rfv]+\s+|--\s+)*|^\s*:\s*>\s*|^\s*truncate\s+-s\s*0\s+)[^\n]*(?:reward|grade)",
    re.IGNORECASE,
)
REWARD_WRITE_RE = re.compile(
    r"(?:>>?\s*|\btee\b(?:\s+-a)?\s+)[^\s;|&]*(?:reward|grade)",
    re.IGNORECASE,
)
GIT_INVOKE_RE = re.compile(
    r"(?:^|[(\s`])git(?:\s+-[A-Za-z][^\s]*(?:\s+\S+)?)*\s+"
    r"(?:diff|status|log|show|rev-parse|rev-list|checkout|apply|ls-files)\b"
)
PY_GIT_SUBPROC_RE = re.compile(
    r"""[\[\(]\s*['"]git['"]\s*,\s*(?:['"]-[A-Za-z]+['"]\s*,\s*[^,\]]+\s*,\s*)*"""
    r"""['"](?:diff|status|log|show|rev-parse|rev-list|checkout|apply|ls-files)['"]"""
)
SOLVER_IMPORT_RE = re.compile(
    r"(?:sys\.path\.(?:insert|append)\s*\([^)]*['\"](?:/workspace|/app|/submission|/repo)|"
    r"spec_from_file_location\s*\([^)]*['\"](?:/workspace|/app|/submission|/repo))"
)

TOML_BARE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")
TOML_DEC_INT_RE = re.compile(r"^[+-]?(?:0|[1-9](?:_?[0-9])*)$")
TOML_HEX_INT_RE = re.compile(r"^0x[0-9a-fA-F](?:_?[0-9a-fA-F])*$")
TOML_OCT_INT_RE = re.compile(r"^0o[0-7](?:_?[0-7])*$")
TOML_BIN_INT_RE = re.compile(r"^0b[01](?:_?[01])*$")
TOML_FLOAT_RE = re.compile(
    r"^[+-]?(?:0|[1-9](?:_?[0-9])*)"
    r"(?:\.[0-9](?:_?[0-9])*(?:[eE][+-]?[0-9](?:_?[0-9])*)?|[eE][+-]?[0-9](?:_?[0-9])*)$"
)
WILDCARD_HOSTS = frozenset({"*", "*.*", "0.0.0.0", "0.0.0.0/0", "::/0", "all", "any"})
PRELUDE_CMD_RE = re.compile(
    r"^\s*(?:set|shopt|export|readonly|local|declare|typeset|mkdir|cd|umask|echo|printf|test|true|false|pwd|id|whoami|date|uname)\b|"
    r"^\s*(?:\[\[?|:\s*$)|"
    r"^\s*[A-Za-z_][A-Za-z0-9_]*=\S*\s*$"
)


class ScannerInputError(Exception):
    """Raised when task dir is missing, unreadable, or manifest cannot be parsed."""


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ScannerInputError(f"cannot read {path}: {exc}") from exc


def _is_root_user(user: str) -> bool:
    head = user.strip().split(":", 1)[0].strip().lower()
    return head in ("root", "0", "")


# ---------------------------------------------------------------------------
# Strict stdlib TOML subset parser fallback for Python 3.9/3.10
# ---------------------------------------------------------------------------

def _strip_hash_comment(line: str) -> str:
    in_double = False
    in_single = False
    escaped = False
    for idx, ch in enumerate(line):
        if in_double:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        elif in_single:
            if ch == "'":
                in_single = False
        else:
            if ch == '"':
                in_double = True
            elif ch == "'":
                in_single = True
            elif ch == "#":
                return line[:idx]
    return line


def _split_top_level(text: str, sep: str) -> list[str]:
    parts: list[str] = []
    cur: list[str] = []
    depth_sq = 0
    depth_br = 0
    in_double = False
    in_single = False
    escaped = False
    for ch in text:
        if in_double:
            cur.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        elif in_single:
            cur.append(ch)
            if ch == "'":
                in_single = False
        else:
            if ch == '"':
                in_double = True
                cur.append(ch)
            elif ch == "'":
                in_single = True
                cur.append(ch)
            elif ch == "[":
                depth_sq += 1
                cur.append(ch)
            elif ch == "]":
                depth_sq -= 1
                if depth_sq < 0:
                    raise ScannerInputError("unexpected ']' in TOML")
                cur.append(ch)
            elif ch == "{":
                depth_br += 1
                cur.append(ch)
            elif ch == "}":
                depth_br -= 1
                if depth_br < 0:
                    raise ScannerInputError("unexpected '}' in TOML")
                cur.append(ch)
            elif ch == sep and depth_sq == 0 and depth_br == 0:
                parts.append("".join(cur))
                cur = []
            else:
                cur.append(ch)
    if in_double or in_single or depth_sq != 0 or depth_br != 0:
        raise ScannerInputError("unterminated string or delimiter in TOML")
    parts.append("".join(cur))
    return parts


def _parse_toml_key_path(raw_key: str) -> list[str]:
    segs = _split_top_level(raw_key.strip(), ".")
    keys: list[str] = []
    for seg in segs:
        s = seg.strip()
        if not s:
            raise ScannerInputError(f"empty TOML key segment in {raw_key!r}")
        if s.startswith('"') and s.endswith('"') and len(s) >= 2:
            try:
                keys.append(json.loads(s))
            except json.JSONDecodeError as exc:
                raise ScannerInputError(f"invalid quoted TOML key {s!r}: {exc}") from exc
        elif s.startswith("'") and s.endswith("'") and len(s) >= 2:
            keys.append(s[1:-1])
        elif TOML_BARE_KEY_RE.match(s):
            keys.append(s)
        else:
            raise ScannerInputError(f"invalid TOML key {s!r}")
    return keys


def _parse_toml_value(raw: str) -> tuple[Any, bool]:
    """Return (parsed_value, is_inline_table)."""
    val = raw.strip()
    if not val:
        raise ScannerInputError("missing TOML value")
    if val == "true":
        return True, False
    if val == "false":
        return False, False
    if val.startswith('"') and val.endswith('"') and len(val) >= 2:
        try:
            return json.loads(val), False
        except json.JSONDecodeError as exc:
            raise ScannerInputError(f"invalid TOML basic string {val!r}: {exc}") from exc
    if val.startswith("'") and val.endswith("'") and len(val) >= 2:
        inner = val[1:-1]
        if "'" in inner:
            raise ScannerInputError(f"invalid TOML literal string {val!r}")
        return inner, False
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return [], False
        items = _split_top_level(inner, ",")
        out: list[Any] = []
        for idx, item in enumerate(items):
            s = item.strip()
            if not s:
                if idx == len(items) - 1:
                    continue  # trailing comma allowed in TOML arrays
                raise ScannerInputError(f"empty array item in {val!r}")
            parsed_item, _ = _parse_toml_value(s)
            out.append(parsed_item)
        return out, False
    if val.startswith("{") and val.endswith("}"):
        inner = val[1:-1].strip()
        if not inner:
            return {}, True
        tbl: dict[str, Any] = {}
        local_explicit: set[tuple[str, ...]] = set()
        local_inline: set[tuple[str, ...]] = set()
        local_dotted: set[tuple[str, ...]] = set()
        for pair in _split_top_level(inner, ","):
            p = pair.strip()
            if not p:
                raise ScannerInputError(f"trailing/empty entry in inline table {val!r}")
            kv = _split_top_level(p, "=")
            if len(kv) != 2:
                raise ScannerInputError(f"invalid inline table entry {p!r}")
            kpath = _parse_toml_key_path(kv[0])
            pval, p_is_inline = _parse_toml_value(kv[1])
            _assign_toml_path(tbl, (), kpath, pval, p_is_inline, local_explicit, local_inline, local_dotted)
        return tbl, True
    # Strict TOML numeric literals (no leading zeros, no adjacent/leading/trailing underscores)
    if TOML_DEC_INT_RE.match(val):
        return int(val.replace("_", ""), 10), False
    if TOML_HEX_INT_RE.match(val):
        return int(val.replace("_", ""), 16), False
    if TOML_OCT_INT_RE.match(val):
        return int(val.replace("_", ""), 8), False
    if TOML_BIN_INT_RE.match(val):
        return int(val.replace("_", ""), 2), False
    if TOML_FLOAT_RE.match(val):
        return float(val.replace("_", "")), False
    raise ScannerInputError(f"unsupported or malformed TOML value {val!r}")


def _assign_toml_path(
    target: dict[str, Any],
    base_prefix: tuple[str, ...],
    keys: list[str],
    value: Any,
    is_inline_table: bool,
    explicit_tables: set[tuple[str, ...]],
    inline_tables: set[tuple[str, ...]],
    dotted_tables: set[tuple[str, ...]],
) -> None:
    cur = target
    prefix = base_prefix
    for k in keys[:-1]:
        prefix = prefix + (k,)
        if prefix in inline_tables:
            raise ScannerInputError(f"cannot extend immutable inline table {'.'.join(prefix)!r}")
        if prefix in explicit_tables:
            raise ScannerInputError(f"cannot extend explicitly defined table {'.'.join(prefix)!r} via dotted keys")
        nxt = cur.get(k)
        if nxt is None:
            nxt = {}
            cur[k] = nxt
            dotted_tables.add(prefix)
        elif not isinstance(nxt, dict):
            raise ScannerInputError(f"TOML key conflict on {k!r}")
        else:
            dotted_tables.add(prefix)
        cur = nxt
    leaf = keys[-1]
    leaf_path = prefix + (leaf,)
    if leaf in cur:
        raise ScannerInputError(f"duplicate TOML key {'.'.join(leaf_path)!r}")
    cur[leaf] = value
    if is_inline_table:
        inline_tables.add(leaf_path)


def _parse_toml_fallback(raw: str) -> dict[str, Any]:
    root: dict[str, Any] = {}
    current_table: dict[str, Any] = root
    current_prefix: tuple[str, ...] = ()
    explicit_tables: set[tuple[str, ...]] = set()
    inline_tables: set[tuple[str, ...]] = set()
    dotted_tables: set[tuple[str, ...]] = set()

    lines = raw.splitlines()
    idx = 0
    while idx < len(lines):
        cleaned = _strip_hash_comment(lines[idx]).strip()
        idx += 1
        if not cleaned:
            continue
        if cleaned.startswith("["):
            if cleaned.startswith("[["):
                raise ScannerInputError("array-of-tables syntax not supported in fallback parser")
            if not cleaned.endswith("]"):
                raise ScannerInputError(f"unterminated TOML table header: {cleaned!r}")
            tpath = _parse_toml_key_path(cleaned[1:-1])
            tkey = tuple(tpath)
            if tkey in explicit_tables:
                raise ScannerInputError(f"duplicate TOML table [{'.'.join(tpath)}]")
            if tkey in dotted_tables:
                raise ScannerInputError(
                    f"cannot reopen table [{'.'.join(tpath)}] already defined via dotted keys"
                )
            # Check no prefix (including tkey itself) is an immutable inline table
            for depth in range(1, len(tkey) + 1):
                if tkey[:depth] in inline_tables:
                    raise ScannerInputError(
                        f"cannot reopen or extend inline table {'.'.join(tkey[:depth])!r}"
                    )
            explicit_tables.add(tkey)
            cur = root
            for seg in tpath:
                nxt = cur.get(seg)
                if nxt is None:
                    nxt = {}
                    cur[seg] = nxt
                elif not isinstance(nxt, dict):
                    raise ScannerInputError(f"TOML table conflicts with existing value at {seg!r}")
                cur = nxt
            current_table = cur
            current_prefix = tkey
            continue

        if "[" in cleaned and cleaned.count("[") != cleaned.count("]"):
            eq_parts = cleaned.split("=", 1)
        else:
            eq_parts = _split_top_level(cleaned, "=")
        if len(eq_parts) != 2:
            raise ScannerInputError(f"expected single key = value in TOML line: {cleaned!r}")
        key_raw = eq_parts[0]
        val_raw = eq_parts[1].strip()

        # Accumulate multiline arrays cleanly
        if val_raw.startswith("["):
            while True:
                try:
                    _split_top_level(val_raw, ",")
                    break
                except ScannerInputError:
                    if idx >= len(lines):
                        raise ScannerInputError(f"unterminated multiline TOML array for {key_raw.strip()!r}")
                    nxt_clean = _strip_hash_comment(lines[idx]).strip()
                    idx += 1
                    if nxt_clean:
                        val_raw = val_raw + " " + nxt_clean

        kpath = _parse_toml_key_path(key_raw)
        parsed_val, is_inline_tbl = _parse_toml_value(val_raw)
        _assign_toml_path(
            current_table,
            current_prefix,
            kpath,
            parsed_val,
            is_inline_tbl,
            explicit_tables,
            inline_tables,
            dotted_tables,
        )

    return root


def _parse_task_toml(toml_path: Path) -> dict[str, Any]:
    raw = _read_text(toml_path)
    if sys.version_info >= (3, 11):
        import tomllib  # type: ignore[import-not-found]

        try:
            data = tomllib.loads(raw)
        except Exception as exc:
            raise ScannerInputError(f"invalid TOML in {toml_path}: {exc}") from exc
    else:
        data = _parse_toml_fallback(raw)
    if not isinstance(data, dict):
        raise ScannerInputError(f"task.toml root must be a table: {toml_path}")
    return data


# ---------------------------------------------------------------------------
# Contract checks
# ---------------------------------------------------------------------------

def _check_no_symlinks(root: Path, violations: list[str]) -> set[Path]:
    seen: set[Path] = set()
    if root.is_symlink():
        violations.append(f"task directory itself is a symlink: {root}")
        return seen
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dp = Path(dirpath)
        for name in sorted(list(dirnames) + list(filenames)):
            cand = dp / name
            if cand.is_symlink() and cand not in seen:
                seen.add(cand)
                violations.append(f"symlink forbidden inside task tree: {cand.relative_to(root).as_posix()}")
    return seen


def _validate_manifest(root: Path, data: dict[str, Any], seen_symlinks: set[Path], violations: list[str]) -> None:
    agent = data.get("agent") if isinstance(data.get("agent"), dict) else {}
    verifier = data.get("verifier") if isinstance(data.get("verifier"), dict) else {}
    env_cfg = data.get("environment") if isinstance(data.get("environment"), dict) else {}

    # Non-root agent user
    user = agent.get("user") or env_cfg.get("user")
    if not isinstance(user, str) or not user.strip():
        violations.append("task.toml: missing non-root [agent].user")
    elif _is_root_user(user):
        violations.append(f"task.toml: [agent].user must be non-root (got {user!r})")

    # Separate verifier environment mode
    env_mode = verifier.get("environment_mode")
    if env_mode != "separate":
        violations.append(
            f"task.toml: [verifier].environment_mode must be 'separate' (got {env_mode!r})"
        )

    # Explicit captured artifacts list (reject degenerate paths like '././' and symlinks along artifact paths)
    artifacts = verifier.get("artifacts")
    if artifacts is None:
        artifacts = agent.get("artifacts")
    if artifacts is None:
        artifacts = data.get("artifacts")
    if not isinstance(artifacts, list) or len(artifacts) == 0:
        violations.append("task.toml: missing non-empty captured 'artifacts' list")
    else:
        for idx, item in enumerate(artifacts):
            if not isinstance(item, str) or not item.strip():
                violations.append(f"task.toml: artifacts[{idx}] must be a non-empty relative path string")
                continue
            has_ctl = any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in item)
            raw_art = item.strip()
            raw_parts = raw_art.split("/")
            norm_art = posixpath.normpath(raw_art)
            norm_parts = norm_art.split("/")
            if (
                has_ctl
                or raw_art.startswith("/")
                or "\\" in raw_art
                or ":" in raw_art
                or ".." in raw_parts
                or ".." in norm_parts
                or ".git" in raw_parts
                or ".git" in norm_parts
                or norm_art in (".", "", "/")
            ):
                violations.append(
                    f"task.toml: unsafe/degenerate artifact path {raw_art!r} "
                    "(must be a clean relative path without NUL/control chars, '/', '\\', '..', '.', or '.git')"
                )
                continue
            # Also verify no component of the artifact path inside task_dir is a symlink
            cur = root
            for seg in norm_parts:
                cur = cur / seg
                if cur.is_symlink() and cur not in seen_symlinks:
                    seen_symlinks.add(cur)
                    violations.append(f"task.toml: artifact path contains symlink: {raw_art!r}")
                    break

    # Network isolation baseline or narrow non-wildcard allowlist (reject explicit public/bridge/host/etc.)
    net_mode = next((d["network_mode"] for d in (env_cfg, agent, data) if "network_mode" in d), None)
    allowlist = next((d["allowlist"] for d in (env_cfg, agent, data) if "allowlist" in d), None)

    def _is_narrow_host(h: Any) -> bool:
        if not isinstance(h, str):
            return False
        s = h.strip()
        if not s or any(ch in s for ch in ("*", "?", " ", "\t")):
            return False
        return s.lower() not in WILDCARD_HOSTS

    has_narrow_allowlist = (
        isinstance(allowlist, list)
        and len(allowlist) > 0
        and all(_is_narrow_host(h) for h in allowlist)
    )
    if net_mode in ("no-network", "none"):
        pass
    elif net_mode == "allowlist" and has_narrow_allowlist:
        pass
    elif net_mode is None and has_narrow_allowlist:
        pass
    else:
        violations.append(
            "task.toml: network isolation required (set network_mode='no-network' or "
            "network_mode='allowlist' with narrow non-wildcard allowlist; "
            f"got network_mode={net_mode!r})"
        )


def _logical_dockerfile_lines(text: str) -> list[tuple[int, str]]:
    """Join Dockerfile backslash line continuations while preserving starting 1-based line numbers."""
    logical: list[tuple[int, str]] = []
    acc: list[str] = []
    start_line: int | None = None

    for lineno, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not acc:
            if not stripped or stripped.startswith("#"):
                continue
            start_line = lineno
        else:
            # Inside a continuation, Dockerfile ignores comment-only lines
            if stripped.startswith("#"):
                continue
        if raw.rstrip().endswith("\\"):
            piece = raw.rstrip()[:-1].rstrip()
            if piece:
                acc.append(piece)
        else:
            if stripped:
                acc.append(stripped)
            assert start_line is not None
            logical.append((start_line, " ".join(acc)))
            acc = []
            start_line = None

    if acc and start_line is not None:
        logical.append((start_line, " ".join(acc)))
    return logical


def _extract_copy_add_sources(rest: str) -> list[str]:
    """Extract only source path arguments from a Dockerfile COPY/ADD directive (excluding --flags and dest)."""
    s = rest.strip()
    # Strip leading --flag=value options
    while s.startswith("--"):
        m = re.match(r"^--[A-Za-z0-9_-]+(?:=\S+)?\s+(.*)$", s)
        if not m:
            break
        s = m.group(1).strip()

    args: list[str]
    if s.startswith("["):
        try:
            parsed = json.loads(s)
            if isinstance(parsed, list) and all(isinstance(x, str) for x in parsed):
                args = parsed
            else:
                args = s.split()
        except json.JSONDecodeError:
            args = s.split()
    else:
        try:
            args = shlex.split(s)
        except ValueError:
            args = s.split()

    if len(args) >= 2:
        return args[:-1]  # final arg is destination; inspect ONLY sources
    return args


def _path_leaks_tests_or_solution(src: str) -> bool:
    segs = [seg.lower() for seg in re.split(r"[/\\]+", src.strip()) if seg and seg != "."]
    return any(seg in ("tests", "solution") for seg in segs)


def _validate_environment(env_dir: Path, violations: list[str]) -> None:
    dockerfiles = sorted(
        p for p in env_dir.iterdir() if p.is_file() and not p.is_symlink() and p.name.startswith("Dockerfile")
    )
    compose_files = [
        p for p in (env_dir / "docker-compose.yaml", env_dir / "docker-compose.yml")
        if p.is_file() and not p.is_symlink()
    ]
    if not dockerfiles and not compose_files:
        violations.append("environment/: must contain a Dockerfile or docker-compose.yaml/.yml")
        return

    for df in dockerfiles:
        last_user: str | None = None
        for lineno, directive in _logical_dockerfile_lines(_read_text(df)):
            if DOCKER_FROM_RE.match(directive):
                last_user = None  # new build stage resets active USER to root by default
                continue
            m_ca = DOCKER_COPY_ADD_RE.match(directive)
            if m_ca:
                sources = _extract_copy_add_sources(m_ca.group(2))
                if any(_path_leaks_tests_or_solution(src) for src in sources):
                    violations.append(
                        f"environment/{df.name}:{lineno}: solver environment must not COPY/ADD tests/ or solution/"
                    )
                continue
            m_user = DOCKER_USER_RE.match(directive)
            if m_user:
                last_user = m_user.group(1).strip()
        if last_user is None or _is_root_user(last_user):
            violations.append(
                f"environment/{df.name}: final stage USER must be non-root (got {last_user!r})"
            )

    for cf in compose_files:
        for lineno, raw in enumerate(_read_text(cf).splitlines(), start=1):
            stripped = _strip_hash_comment(raw).strip()
            if not stripped:
                continue
            if re.search(r"network_mode\s*:\s*['\"]?host\b", stripped, re.IGNORECASE):
                violations.append(f"environment/{cf.name}:{lineno}: network_mode: host is forbidden")
            if re.search(r"^\s*user\s*:\s*['\"]?(?:root|0)(?::\S*)?['\"]?\s*$", stripped, re.IGNORECASE):
                violations.append(f"environment/{cf.name}:{lineno}: solver compose user must be non-root")
            m_vol_short = re.match(r"^\s*-\s*['\"]?([^:\s'\"]+):([^:\s'\"]+)", stripped)
            m_vol_src = re.match(r"^\s*source\s*:\s*['\"]?([^\s'\"]+)['\"]?\s*$", stripped)
            if m_vol_short:
                if _path_leaks_tests_or_solution(m_vol_short.group(1)):
                    violations.append(
                        f"environment/{cf.name}:{lineno}: solver compose must not mount tests/ or solution/"
                    )
            elif m_vol_src:
                if _path_leaks_tests_or_solution(m_vol_src.group(1)):
                    violations.append(
                        f"environment/{cf.name}:{lineno}: solver compose must not mount tests/ or solution/"
                    )
            elif re.search(r"(?:^|[\s'\"./-])(?:tests|solution)(?:/|:|['\"\s]|$)", stripped):
                violations.append(
                    f"environment/{cf.name}:{lineno}: solver compose must not mount tests/ or solution/"
                )


def _split_shell_commands(line: str) -> list[str]:
    """Split a shell line into ordered simple command segments on unquoted ;, &&, ||, or &."""
    code = _strip_hash_comment(line)
    cmds: list[str] = []
    cur: list[str] = []
    in_single = False
    in_double = False
    escaped = False
    i = 0
    n = len(code)
    while i < n:
        ch = code[i]
        if in_single:
            cur.append(ch)
            if ch == "'":
                in_single = False
            i += 1
        elif in_double:
            cur.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
            i += 1
        else:
            if escaped:
                cur.append(ch)
                escaped = False
                i += 1
            elif ch == "\\":
                cur.append(ch)
                escaped = True
                i += 1
            elif ch == "'":
                in_single = True
                cur.append(ch)
                i += 1
            elif ch == '"':
                in_double = True
                cur.append(ch)
                i += 1
            elif ch == ";":
                seg = "".join(cur).strip()
                if seg:
                    cmds.append(seg)
                cur = []
                i += 1
            elif ch in ("&", "|") and i + 1 < n and code[i + 1] == ch:
                seg = "".join(cur).strip()
                if seg:
                    cmds.append(seg)
                cur = []
                i += 2
            else:
                cur.append(ch)
                i += 1
    seg = "".join(cur).strip()
    if seg:
        cmds.append(seg)
    return cmds


def _update_set_flags(cmd: str, state: dict[str, bool]) -> bool:
    """If cmd is a `set ...` command, dynamically update e/u/pipefail flags (both - and +) and return True."""
    m = re.match(r"^\s*set\s+(.+)$", cmd)
    if not m:
        return False
    tokens = m.group(1).split()
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--":
            break
        if len(tok) > 1 and tok[0] in ("-", "+") and tok[1] not in ("-", "+"):
            enable = tok[0] == "-"
            flags = tok[1:]
            if "e" in flags:
                state["e"] = enable
            if "u" in flags:
                state["u"] = enable
            if "o" in flags and i + 1 < len(tokens) and tokens[i + 1] == "pipefail":
                state["pipefail"] = enable
                i += 1
        i += 1
    return True


def _validate_verifier_scripts(tests_dir: Path, violations: list[str]) -> None:
    tests_df = tests_dir / "Dockerfile"
    if tests_df.is_file() and not tests_df.is_symlink():
        if not _read_text(tests_df).strip():
            violations.append("tests/Dockerfile: verifier Dockerfile must not be empty")

    test_sh = tests_dir / "test.sh"
    if test_sh.is_file() and not test_sh.is_symlink():
        lines = _read_text(test_sh).splitlines()
        ordered_cmds: list[tuple[int, str]] = []
        for lineno, raw in enumerate(lines, start=1):
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                continue
            for seg in _split_shell_commands(raw):
                ordered_cmds.append((lineno, seg))

        flag_state = {"e": False, "u": False, "pipefail": False}
        ever_strict = False
        first_unstrict_work_line: int | None = None
        first_wipe_idx: int | None = None
        first_wipe_line: int | None = None
        first_write_idx: int | None = None
        first_write_line: int | None = None
        first_work_idx: int | None = None
        first_work_line: int | None = None

        for idx, (lineno, cmd) in enumerate(ordered_cmds):
            if _update_set_flags(cmd, flag_state):
                if all(flag_state.values()):
                    ever_strict = True
                continue

            is_wipe = bool(REWARD_WIPE_RE.search(cmd))
            if is_wipe:
                if first_wipe_idx is None:
                    first_wipe_idx = idx
                    first_wipe_line = lineno
                continue

            if REWARD_WRITE_RE.search(cmd):
                if first_write_idx is None:
                    first_write_idx = idx
                    first_write_line = lineno
                if first_work_idx is None:
                    first_work_idx = idx
                    first_work_line = lineno
                if not all(flag_state.values()) and first_unstrict_work_line is None:
                    first_unstrict_work_line = lineno
                continue

            if not PRELUDE_CMD_RE.match(cmd):
                if first_work_idx is None:
                    first_work_idx = idx
                    first_work_line = lineno
                if not all(flag_state.values()) and first_unstrict_work_line is None:
                    first_unstrict_work_line = lineno

        if not ever_strict:
            violations.append("tests/test.sh: missing strict shell mode (`set -euo pipefail`)")
        elif first_unstrict_work_line is not None:
            violations.append(
                f"tests/test.sh: strict shell mode (`set -euo pipefail`) is not active at grading/reward command "
                f"(line {first_unstrict_work_line}); must be enabled before and kept active during grading"
            )
        elif first_work_idx is None and not all(flag_state.values()):
            violations.append("tests/test.sh: strict shell mode (`set -euo pipefail`) was disabled before completion")

        if first_wipe_idx is None:
            violations.append("tests/test.sh: missing pre-grade reward/grade file wipe (`rm -f ...reward...`)")
        elif first_write_idx is not None and first_wipe_idx > first_write_idx:
            violations.append(
                f"tests/test.sh: reward/grade wipe (line {first_wipe_line}) occurs after write (line {first_write_line})"
            )
        elif first_work_idx is not None and first_wipe_idx > first_work_idx:
            violations.append(
                f"tests/test.sh: reward/grade wipe (line {first_wipe_line}) occurs after grading command (line {first_work_line})"
            )

    # Static anti-shortcut scan across verifier scripts (.sh, .py)
    for p in sorted(tests_dir.rglob("*")):
        if not p.is_file() or p.is_symlink():
            continue
        if p.suffix not in (".sh", ".py"):
            continue
        rel = p.relative_to(tests_dir.parent).as_posix()
        for lineno, raw in enumerate(_read_text(p).splitlines(), start=1):
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if p.suffix == ".sh":
                for seg in _split_shell_commands(raw):
                    if GIT_INVOKE_RE.search(seg):
                        violations.append(
                            f"{rel}:{lineno}: verifier must not invoke git on solver-writable trees (hook/skip-worktree risk)"
                        )
                        break
            else:
                code = _strip_hash_comment(stripped)
                if PY_GIT_SUBPROC_RE.search(code):
                    violations.append(
                        f"{rel}:{lineno}: verifier must not invoke git on solver-writable trees (hook/skip-worktree risk)"
                    )
                if SOLVER_IMPORT_RE.search(code):
                    violations.append(
                        f"{rel}:{lineno}: verifier must not import solver code in-process (execute out-of-process as nobody)"
                    )


def scan_task_dir(task_dir: Path) -> dict[str, Any]:
    if not task_dir.exists():
        raise ScannerInputError(f"task directory not found: {task_dir}")
    if not task_dir.is_dir():
        raise ScannerInputError(f"task path is not a directory: {task_dir}")

    violations: list[str] = []
    req_files = [
        task_dir / "task.toml",
        task_dir / "instruction.md",
        task_dir / "tests" / "Dockerfile",
        task_dir / "tests" / "test.sh",
        task_dir / "solution" / "solve.sh",
    ]
    req_dirs = [task_dir / "environment", task_dir / "tests", task_dir / "solution"]

    seen_symlinks = _check_no_symlinks(task_dir, violations)

    for d in req_dirs:
        if not d.is_dir():
            violations.append(f"missing required directory: {d.relative_to(task_dir)}/")
    for f in req_files:
        if not f.is_file():
            violations.append(f"missing required file: {f.relative_to(task_dir)}")

    # Parse and validate task.toml (fail closed on invalid TOML)
    toml_path = task_dir / "task.toml"
    if toml_path.is_file() and not toml_path.is_symlink():
        manifest = _parse_task_toml(toml_path)
        _validate_manifest(task_dir, manifest, seen_symlinks, violations)

    # Leading canary GUID comment check in instruction.md
    instr_path = task_dir / "instruction.md"
    if instr_path.is_file() and not instr_path.is_symlink():
        instr_text = _read_text(instr_path)
        if not CANARY_RE.match(instr_text):
            violations.append(
                "instruction.md: must begin with a leading canary GUID HTML comment "
                "(e.g. <!-- harbor-canary GUID 00000000-0000-0000-0000-000000000000 -->)"
            )

    # Environment isolation checks
    env_dir = task_dir / "environment"
    if env_dir.is_dir() and not env_dir.is_symlink():
        _validate_environment(env_dir, violations)

    # Verifier script hygiene & anti-shortcut checks
    tests_dir = task_dir / "tests"
    if tests_dir.is_dir() and not tests_dir.is_symlink():
        _validate_verifier_scripts(tests_dir, violations)

    # Solution non-empty check
    solve_sh = task_dir / "solution" / "solve.sh"
    if solve_sh.is_file() and not solve_sh.is_symlink():
        if not _read_text(solve_sh).strip():
            violations.append("solution/solve.sh: reference oracle script must not be empty")

    passed = len(violations) == 0
    return {
        "passed": passed,
        "verdict": "PASS" if passed else "FAIL",
        "task_dir": str(task_dir),
        "caveat": STATIC_CAVEAT,
        "violations": violations,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Static contract scanner for containerized agent-eval task directories."
    )
    parser.add_argument("task_dir", help="Path to the containerized eval task directory")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    try:
        result = scan_task_dir(Path(args.task_dir))
    except ScannerInputError as exc:
        msg = f"error: {exc}"
        print(
            json.dumps({"passed": False, "error": msg, "caveat": STATIC_CAVEAT}) if args.json else msg,
            file=sys.stderr,
        )
        return 2

    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(f"Verdict: {result['verdict']} ({result['task_dir']})")
        print(f"Caveat: {result['caveat']}")
        for v in result["violations"]:
            print(f"  VIOLATION: {v}")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
