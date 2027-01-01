#!/usr/bin/env python3
"""Offline CLI for empirical skill benchmarking: token budgets, hygiene, suite validation, and report rendering.

Usage:
  python3 tools/skill-benchmark/benchmark.py audit --suite tools/skill-benchmark/suites/engineering-four-skills.json [--baseline HEAD]
  uv run --with tiktoken python3 tools/skill-benchmark/benchmark.py audit --suite tools/skill-benchmark/suites/engineering-four-skills.json --baseline HEAD~1
  python3 tools/skill-benchmark/benchmark.py audit-specialists [--baseline HEAD] [--max-role-reminder-tokens 80]
  python3 tools/skill-benchmark/benchmark.py validate-suite --suite tools/skill-benchmark/suites/engineering-four-skills.json
  python3 tools/skill-benchmark/benchmark.py report --input tools/skill-benchmark/results/latest.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any
from unittest.mock import patch

_TOOLS_DIR = Path(__file__).resolve().parents[1]
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from _common import discover_repo_root as _discover_repo_root, load_strict_json, strict_json  # noqa: E402

SCHEMA_VERSION = 1
COMMIT_SHA_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
DEFAULT_PORTABILITY_PATTERNS = [
    (r"/Users/[A-Za-z0-9._-]+/", "hardcoded macOS user home path"),
    (r"/home/[A-Za-z0-9._-]+/", "hardcoded Linux user home path"),
    (r"[A-Za-z]:\\Users\\[A-Za-z0-9._-]+\\", "hardcoded Windows user home path"),
    (r"\.\./records/", "hardcoded sibling records archive path"),
]
SPECIALIST_PROSE_PORTABILITY_PATTERNS = [
    (r"(?:\./)?scripts/[A-Za-z0-9_.-]+\.(?:sh|py)", "repo-specific helper script path in specialist prompt"),
    (r"[\u4e00-\u9fff]+", "non-portable CJK text in English specialist prompt"),
]
ALLOWED_MODEL_OPTION_KEYS = {"provider", "model", "reasoningEffort", "hint"}
CORE_SPECIALIST_IDS = {
    "product-manager", "marshal", "spec-writer", "implementor", "qa-reviewer",
    "test-runner", "desktop-operator", "sherlock", "scout",
}
CAPABILITY_SUITE = Path("tools/skill-benchmark/suites/capability-protocol-skills.json")
SKILL_ID = r"[a-z0-9]+(?:-[a-z0-9]+)*"
ACTIVATED_SKILL_FILE = re.compile(rf"skills/({SKILL_ID})/(?:SKILL\.md|references/(?:[\w-]+/)*[\w-]+\.md)")
INTENT_GUARD_SENTINEL = re.compile(r"<!--\s*intent-guard:[^<>]*?-->")
TIKTOKEN_CACHE_SETUP = (
    "Set TIKTOKEN_CACHE_DIR to a populated cache or, on a connected machine, prefetch both "
    "encodings with: uv run --with tiktoken python -c "
    """'import tiktoken; tiktoken.get_encoding("o200k_base"); tiktoken.get_encoding("cl100k_base")'"""
)


def probe_pi_guard_sentinels(repo: Path, declared: set[str]) -> set[str]:
    if not declared:
        return set()
    extensions = repo / "pi-extensions"
    if not any(extensions.glob("*.ts")):
        return set()
    harness = Path(__file__).resolve().with_name("probe-pi-guards.mjs")
    proc = subprocess.run(
        ["node", "--experimental-strip-types", str(harness), str(extensions)],
        input=json.dumps(sorted(declared)), capture_output=True, text=True, timeout=10,
    )
    if proc.returncode != 0:
        raise ValueError(proc.stderr.strip() or f"Node exited {proc.returncode}")
    handled = json.loads(proc.stdout)
    if not isinstance(handled, list) or any(not isinstance(marker, str) or marker not in declared for marker in handled):
        raise ValueError("invalid Pi guard probe result")
    return set(handled)


class LocalEncodingCacheError(ValueError):
    pass


def read_local_tiktoken_data(blobpath: str, expected_hash: str | None = None) -> bytes:
    configured = os.environ.get("TIKTOKEN_CACHE_DIR", os.environ.get("DATA_GYM_CACHE_DIR"))
    if configured == "":
        raise LocalEncodingCacheError("tiktoken encoding cache is disabled by an empty cache setting.")
    directory = Path(configured) if configured is not None else Path(tempfile.gettempdir()) / "data-gym-cache"
    key = hashlib.sha1(blobpath.encode(), usedforsecurity=False).hexdigest()
    cached = directory / key
    name = blobpath.rsplit("/", 1)[-1]
    try:
        data = cached.read_bytes()
    except OSError as exc:
        raise LocalEncodingCacheError(f"tiktoken encoding cache is missing or cannot read {name}: {exc}") from exc
    if expected_hash is not None and hashlib.sha256(data).hexdigest() != expected_hash:
        raise LocalEncodingCacheError(f"tiktoken encoding cache has invalid data for {name}: {cached}")
    return data


class Tokenizer:
    def __init__(self) -> None:
        self.mode = "regex_fallback"
        self.init_error: str | None = None
        self._o2 = None
        self._cl = None
        try:
            import tiktoken.load  # type: ignore

            # Replace the cache read itself: tiktoken normally downloads on a miss
            # and may delete corrupt cache entries before retrying.
            with patch.object(tiktoken.load, "read_file_cached", read_local_tiktoken_data):
                self._o2 = tiktoken.get_encoding("o200k_base")
                self._cl = tiktoken.get_encoding("cl100k_base")
            self.mode = "tiktoken"
        except LocalEncodingCacheError as exc:
            self.init_error = f"{exc}\n  - {TIKTOKEN_CACHE_SETUP}"
        except Exception as exc:
            self.init_error = (
                f"{type(exc).__name__}: {exc}\n"
                "  - Install tiktoken or run this command via uv run --with tiktoken."
            )

    def count(self, text: str) -> tuple[int, int]:
        if self._o2 is not None and self._cl is not None:
            return len(self._o2.encode(text)), len(self._cl.encode(text))
        approx = len(re.findall(r"[A-Za-z0-9_]+|[^\sA-Za-z0-9_]", text))
        return approx, approx


def split_frontmatter(text: str) -> tuple[str, str]:
    m = re.match(r"^---\n(.*?\n)---\n(.*)$", text, re.S)
    return (m.group(1), m.group(2)) if m else ("", text)


def strip_yaml_quotes(value: str) -> str:
    val = value.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
        return val[1:-1]
    return val


def parse_yaml_string_list(value: str) -> list[str]:
    raw = value.strip()
    if not raw:
        return []
    if raw.startswith("[") and raw.endswith("]"):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if str(x).strip()]
        except Exception:
            pass
        inner = raw[1:-1]
        return [strip_yaml_quotes(part) for part in inner.split(",") if strip_yaml_quotes(part)]
    return [strip_yaml_quotes(raw)]


def parse_frontmatter_fields(fm: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    cur_key: str | None = None
    for line in fm.splitlines():
        m = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if m:
            cur_key = m.group(1)
            fields[cur_key] = m.group(2).strip()
        elif cur_key and (line.startswith(" ") or line.startswith("\t")):
            fields[cur_key] = (fields[cur_key] + " " + line.strip()).strip()
    return fields


def validate_model_options_frontmatter(fm: str) -> list[str]:
    """Validate single-line JSON `modelOptions` array matching Intent `intentd` frontmatter rules."""
    lines = fm.splitlines()
    start_idx: int | None = None
    inline_val = ""
    for idx, line in enumerate(lines):
        m = re.match(r"^modelOptions:\s*(.*)$", line)
        if m:
            start_idx = idx
            inline_val = m.group(1).strip()
            break
    if start_idx is None:
        return []

    for raw in lines[start_idx + 1 :]:
        if raw and not raw[0].isspace():
            break
        stripped = raw.strip()
        if stripped and not stripped.startswith("#"):
            return [
                "modelOptions must be a single-line JSON array of { provider?, model, reasoningEffort?, hint } objects "
                "(multi-line YAML breaks Intent's line-by-line frontmatter parser)"
            ]

    if not inline_val or inline_val.startswith("#"):
        return [
            "modelOptions must be a single-line JSON array of { provider?, model, reasoningEffort?, hint } objects"
        ]

    try:
        parsed = json.loads(inline_val)
    except Exception as exc:
        return [
            f"modelOptions must be a valid single-line JSON array ({exc})"
        ]

    if not isinstance(parsed, list):
        return ["modelOptions must be a JSON array of { provider?, model, reasoningEffort?, hint } objects"]

    errors: list[str] = []
    for idx, entry in enumerate(parsed):
        if not isinstance(entry, dict):
            errors.append(f"modelOptions[{idx}] entries must be {{ provider?, model, reasoningEffort?, hint }} objects")
            continue
        unknown = sorted(set(entry) - ALLOWED_MODEL_OPTION_KEYS)
        if unknown:
            errors.append(f"modelOptions[{idx}] has unknown key(s): {', '.join(unknown)}")
        model_v = entry.get("model")
        if not isinstance(model_v, str) or not model_v.strip():
            errors.append(f"modelOptions[{idx}] entry model must be a non-empty string")
        elif ":" in model_v:
            errors.append(
                f"modelOptions[{idx}] entry model {model_v!r} must be bare (compound 'provider:model' ids are rejected)"
            )
        hint_v = entry.get("hint")
        if not isinstance(hint_v, str) or not hint_v.strip():
            errors.append(f"modelOptions[{idx}] entry hint must be a non-empty string")
        if "provider" in entry:
            prov_v = entry["provider"]
            if not isinstance(prov_v, str) or not prov_v.strip():
                errors.append(f"modelOptions[{idx}] entry provider must be a non-empty string")
        if "reasoningEffort" in entry:
            eff_v = entry["reasoningEffort"]
            if not isinstance(eff_v, str) or not eff_v.strip():
                errors.append(f"modelOptions[{idx}] entry reasoningEffort must be a non-empty string")

    return errors


class BaselineError(ValueError):
    pass


def baseline_git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    except OSError as exc:
        raise BaselineError(f"cannot run Git: {exc}") from exc


def resolve_baseline(repo: Path, ref: str, source: str) -> str:
    if not isinstance(ref, str) or not ref.strip():
        raise BaselineError(f"{source} must be a non-empty Git ref")
    proc = baseline_git(repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
    sha = proc.stdout.strip()
    if proc.returncode != 0 or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha):
        raise BaselineError(f"{source} {ref!r} does not resolve to a commit")
    return sha


def git_list_dir_md(repo: Path, ref: str, rel_dir: str) -> list[str]:
    clean_dir = rel_dir.strip("/")
    proc = baseline_git(
        repo, "ls-tree", "-z", "--full-tree", "--name-only", ref, "--", f":(literal){clean_dir}/",
    )
    if proc.returncode != 0:
        raise BaselineError(f"cannot list {clean_dir!r} at {ref}: {proc.stderr.strip()}")
    out: list[str] = []
    for p in proc.stdout.split("\0"):
        if p.endswith(".md") and Path(p).parent.as_posix() == clean_dir:
            out.append(p)
    return sorted(out)


def _is_bundled_skill_companion_script(repo: Path | None, rel: str, matched: str) -> bool:
    """Allow `skills/<skill>/*.md` in mixed specialist suites to reference bundled `scripts/*` inside `skills/`."""
    if repo is None or not rel.startswith("skills/"):
        return False
    clean = matched.removeprefix("./")
    cand = ((repo / rel).parent / clean).resolve()
    skills_root = (repo / "skills").resolve()
    return cand.is_relative_to(skills_root) and cand.is_file()


def audit_specialist_text(
    rel: str,
    text: str,
    forbid: list[tuple[re.Pattern[str], str]],
    prose_forbid: list[tuple[re.Pattern[str], str]],
    known_ids: set[str] | None = None,
    repo: Path | None = None,
) -> list[str]:
    """Validate YAML frontmatter, modelOptions, teamAgents, and portability rules for one specialist file."""
    errors: list[str] = []
    fm, body = split_frontmatter(text)
    fm_fields = parse_frontmatter_fields(fm)
    rr = strip_yaml_quotes(fm_fields.get("roleReminder", ""))

    if not fm:
        errors.append(f"{rel}: missing YAML frontmatter")
    else:
        if not strip_yaml_quotes(fm_fields.get("name", "")):
            errors.append(f"{rel}: missing frontmatter name")
        if not strip_yaml_quotes(fm_fields.get("description", "")):
            errors.append(f"{rel}: missing frontmatter description")
        if "modelOptions" in fm_fields:
            for err in validate_model_options_frontmatter(fm):
                errors.append(f"{rel}: {err}")
        if known_ids is not None and "teamAgents" in fm_fields:
            for member in parse_yaml_string_list(fm_fields["teamAgents"]):
                if member not in known_ids:
                    errors.append(f"{rel}: teamAgents references unknown specialist `{member}`")

    for line_no, line in enumerate(text.splitlines(), 1):
        for pat, desc in forbid:
            m = pat.search(line)
            if m:
                errors.append(f"{rel}:{line_no}: matched {desc} ({m.group(0)!r})")

    if rr:
        for pat, desc in prose_forbid:
            for m in pat.finditer(rr):
                if desc.startswith("repo-specific helper") and _is_bundled_skill_companion_script(repo, rel, m.group(0)):
                    continue
                errors.append(f"{rel}:roleReminder: matched {desc} ({m.group(0)!r})")
                break

    body_start_line = (fm.count("\n") + 3) if fm else 1
    for offset, line in enumerate(body.splitlines()):
        line_no = body_start_line + offset
        for pat, desc in prose_forbid:
            for m in pat.finditer(line):
                if desc.startswith("repo-specific helper") and _is_bundled_skill_companion_script(repo, rel, m.group(0)):
                    continue
                errors.append(f"{rel}:{line_no}: matched {desc} ({m.group(0)!r})")
                break

    return errors


def git_entry_state(repo: Path, ref: str, rel_path: str) -> str:
    """Return 'regular' (100644/100755 blob), 'absent' (no entry), or 'non_regular' (120000 symlink/tree/etc.)."""
    proc = baseline_git(repo, "ls-tree", "-z", "--full-tree", ref, "--", f":(literal){rel_path}")
    if proc.returncode != 0:
        raise BaselineError(f"cannot inspect {rel_path!r} at {ref}: {proc.stderr.strip()}")
    if not proc.stdout:
        return "absent"
    if proc.stdout.startswith(("100644 blob ", "100755 blob ")):
        return "regular"
    return "non_regular"


def git_read(repo: Path, ref: str, rel_path: str) -> str | None:
    state = git_entry_state(repo, ref, rel_path)
    if state == "absent":
        return None
    if state != "regular":
        raise BaselineError(f"cannot read {rel_path!r} at {ref}: not a regular file")
    proc = baseline_git(repo, "cat-file", "blob", f"{ref}:{rel_path}")
    if proc.returncode == 0:
        return proc.stdout
    raise BaselineError(f"cannot read {rel_path!r} at {ref}: {proc.stderr.strip()}")


def git_regular_file_exists(repo: Path, ref: str, rel_path: str) -> bool:
    return git_entry_state(repo, ref, rel_path) == "regular"


def _is_skill_path(rel: object) -> bool:
    return isinstance(rel, str) and bool(PurePosixPath(rel).parts) and PurePosixPath(rel).parts[0] == "skills"


def has_worktree_symlink_component(repo: Path, rel: str) -> bool:
    """Return True if any repo-relative component or leaf in worktree is a symlink (via lstat)."""
    cur = repo.resolve()
    for part in PurePosixPath(rel).parts:
        cur = cur / part
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            return False
        except OSError:
            return True
        if stat.S_ISLNK(st.st_mode):
            return True
    return False


def is_safe_repo_rel_path(repo: Path, rel: object, *, check_worktree: bool = True) -> bool:
    if not isinstance(rel, str) or not rel or "\0" in rel:
        return False
    posix = PurePosixPath(rel)
    windows = PureWindowsPath(rel)
    if (
        not posix.parts
        or posix.is_absolute()
        or windows.drive
        or "\\" in rel
        or ".." in posix.parts
        or posix.as_posix() != rel
    ):
        return False
    if check_worktree:
        if has_worktree_symlink_component(repo, rel):
            return False
        try:
            resolved_repo = repo.resolve()
            return (resolved_repo / rel).resolve().is_relative_to(resolved_repo)
        except OSError:
            return False
    return True


def is_regular_worktree_file(repo: Path, rel: object) -> bool:
    """Return True iff rel is a safe regular file in worktree with zero symlink components."""
    if not isinstance(rel, str) or not is_safe_repo_rel_path(repo, rel, check_worktree=True):
        return False
    target = repo.resolve() / rel
    try:
        st = os.lstat(target)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode)


def git_suites_at_ref(repo: Path, ref: str) -> dict[str, dict[str, Any]]:
    """Load top-level suite JSONs committed under tools/skill-benchmark/suites/ at ref, keyed by suite name."""
    proc = baseline_git(
        repo, "ls-tree", "-z", "--full-tree", ref, "--", ":(literal)tools/skill-benchmark/suites/",
    )
    if proc.returncode != 0:
        raise BaselineError(f"cannot list suites at {ref}: {proc.stderr.strip()}")
    entries: list[tuple[str, str]] = []
    for item in proc.stdout.split("\0"):
        if not item or "\t" not in item:
            continue
        meta, path = item.split("\t", 1)
        if not path.endswith(".json") or PurePosixPath(path).parent.as_posix() != "tools/skill-benchmark/suites":
            continue
        parts = meta.split(" ")
        if len(parts) != 3 or parts[0] not in ("100644", "100755") or parts[1] != "blob":
            continue
        entries.append((path, parts[2]))
    if not entries:
        return {}
    batch_in = "".join(f"{oid}\n" for _, oid in entries).encode("utf-8")
    try:
        batch = subprocess.run(
            ["git", "-C", str(repo), "cat-file", "--batch"],
            input=batch_in,
            capture_output=True,
        )
    except OSError as exc:
        raise BaselineError(f"cannot run Git: {exc}") from exc
    if batch.returncode != 0:
        raise BaselineError(f"cannot batch-read suites at {ref}: {batch.stderr.decode('utf-8', 'replace').strip()}")
    buf = batch.stdout
    pos = 0
    found: dict[str, dict[str, Any]] = {}
    for path, _ in entries:
        nl = buf.find(b"\n", pos)
        if nl < 0:
            break
        header = buf[pos:nl].decode("utf-8", "replace").split(" ")
        pos = nl + 1
        if len(header) < 3 or header[1] != "blob":
            continue
        size = int(header[2])
        raw_bytes = buf[pos : pos + size]
        pos += size + 1  # trailing newline after blob payload
        try:
            parsed = strict_json(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            continue
        if isinstance(parsed, dict) and "skills" in parsed:
            sname = parsed.get("name") or PurePosixPath(path).stem
            if isinstance(sname, str) and sname:
                found[sname] = parsed
    return found


def load_historical_suite_at_ref(
    repo: Path,
    git_sha: str,
    suite: dict[str, Any],
    *,
    suite_path: Path | None = None,
    cache: dict[tuple[str, str], dict[str, Any] | None] | None = None,
) -> dict[str, Any] | None:
    """Resolve the authoritative historical suite JSON committed at git_sha (by path or suite name)."""
    suite_rel: str | None = None
    if suite_path is not None:
        resolved_suite = suite_path.resolve()
        resolved_repo = repo.resolve()
        if resolved_suite.is_relative_to(resolved_repo):
            suite_rel = resolved_suite.relative_to(resolved_repo).as_posix()
    suite_name = suite.get("name") or (suite_path.stem if suite_path is not None else "")
    cache_key = (git_sha, suite_rel or f"name:{suite_name}")
    if cache is not None and cache_key in cache:
        return cache[cache_key]

    hist_suite: dict[str, Any] | None = None
    if suite_rel is not None and git_regular_file_exists(repo, git_sha, suite_rel):
        raw = git_read(repo, git_sha, suite_rel)
        if raw is not None:
            try:
                parsed = strict_json(raw)
                if isinstance(parsed, dict):
                    hist_suite = parsed
            except ValueError:
                hist_suite = None
    if hist_suite is None and isinstance(suite_name, str) and suite_name:
        hist_suite = git_suites_at_ref(repo, git_sha).get(suite_name)

    if cache is not None:
        cache[cache_key] = hist_suite
    return hist_suite


def skill_entry_order_errors(paths: list[str] | tuple[str, ...], label: str) -> list[str]:
    """Ensure skill references follow their owning SKILL.md entry."""
    entries: set[str] = set()
    errors: list[str] = []
    for rel in paths:
        match = ACTIVATED_SKILL_FILE.fullmatch(rel) if isinstance(rel, str) else None
        if not match:
            continue
        sid = match.group(1)
        if rel.endswith("/SKILL.md"):
            entries.add(sid)
        elif sid not in entries:
            errors.append(f"{label}: {rel} must follow its SKILL.md entry")
    return errors


@dataclass(frozen=True)
class BaselineOverrides:
    pinned_ref: str | None
    baseline_files: dict[str, tuple[str, ...]]
    baseline_activated: dict[str, tuple[str, ...]]
    has_explicit_manifest: bool = False


def resolve_pinned_sha(repo: Path, ref: object, source: str) -> str:
    if not isinstance(ref, str) or not COMMIT_SHA_RE.fullmatch(ref):
        raise BaselineError(f"{source} must be a full commit SHA")
    return resolve_baseline(repo, ref, source)


def _validate_md_path_list(
    repo: Path,
    values: object,
    label: str,
    *,
    check_worktree: bool = False,
) -> tuple[str, ...]:
    if not isinstance(values, list) or not values:
        raise BaselineError(f"{label} must be a non-empty list of .md paths")
    seen: set[str] = set()
    out: list[str] = []
    for rel in values:
        if not isinstance(rel, str) or not rel.endswith(".md") or not is_safe_repo_rel_path(
            repo, rel, check_worktree=check_worktree
        ):
            raise BaselineError(f"{label}: invalid or unsafe .md path {rel!r}")
        if rel in seen:
            raise BaselineError(f"{label}: duplicate path {rel!r}")
        seen.add(rel)
        out.append(rel)
    return tuple(out)


def _validate_raw_activation_list(values: object, label: str) -> tuple[str, ...]:
    if not isinstance(values, list) or any(not isinstance(item, str) for item in values):
        raise BaselineError(f"{label} must be a list of repository-relative skill paths")
    return tuple(values)


def resolve_baseline_overrides(
    repo: Path,
    suite: dict[str, Any],
    *,
    suite_path: Path | None = None,
    manifest_path: Path | None = None,
) -> BaselineOverrides:
    target_kind = suite.get("target_kind", "skill")
    suite_skills = suite.get("skills", {})
    suite_scenarios = suite.get("scenarios", {})
    if not isinstance(suite_skills, dict):
        raise BaselineError("suite 'skills' must be an object")
    if suite_scenarios is None:
        suite_scenarios = {}
    if not isinstance(suite_scenarios, dict):
        raise BaselineError("suite 'scenarios' must be an object")

    pinned_ref: str | None = None
    if "baseline_ref" in suite:
        pinned_ref = resolve_pinned_sha(repo, suite["baseline_ref"], "suite baseline_ref")

    baseline_files: dict[str, tuple[str, ...]] = {}
    baseline_activated: dict[str, tuple[str, ...]] = {}

    for sk, cfg in suite_skills.items():
        if isinstance(cfg, dict) and "baseline_files" in cfg:
            baseline_files[sk] = _validate_md_path_list(
                repo, cfg["baseline_files"], f"skill {sk!r} baseline_files", check_worktree=False
            )

    inline_activated = False
    for sk, sc in suite_scenarios.items():
        if isinstance(sc, dict) and "baseline_activated_skill_files" in sc:
            if target_kind != "specialist":
                raise BaselineError(f"scenario {sk!r}: baseline_activated_skill_files require a specialist suite")
            baseline_activated[sk] = _validate_raw_activation_list(
                sc["baseline_activated_skill_files"], f"scenario {sk!r} baseline_activated_skill_files"
            )
            inline_activated = True

    has_manifest = False
    if manifest_path is not None:
        has_manifest = True
        try:
            manifest = load_strict_json(manifest_path)
        except (OSError, ValueError) as exc:
            raise BaselineError(f"cannot load baseline manifest {manifest_path}: {exc}") from exc
        if not isinstance(manifest, dict):
            raise BaselineError("baseline manifest must be a JSON object")
        unknown_top = sorted(set(manifest) - {"schema_version", "baseline_ref", "description", "suites"})
        if unknown_top:
            raise BaselineError(f"baseline manifest has unknown key(s): {', '.join(unknown_top)}")
        if manifest.get("schema_version") != SCHEMA_VERSION:
            raise BaselineError(
                f"baseline manifest requires schema_version={SCHEMA_VERSION}, got {manifest.get('schema_version')!r}"
            )
        manifest_sha = resolve_pinned_sha(repo, manifest.get("baseline_ref"), "baseline manifest baseline_ref")
        if pinned_ref is not None and manifest_sha != pinned_ref:
            raise BaselineError(
                f"baseline manifest baseline_ref {manifest_sha} conflicts with suite baseline_ref {pinned_ref}"
            )
        pinned_ref = manifest_sha

        suites_map = manifest.get("suites")
        if not isinstance(suites_map, dict) or not suites_map:
            raise BaselineError("baseline manifest 'suites' must be a non-empty object")
        suite_name = suite.get("name") or (suite_path.stem if suite_path is not None else "")
        known_git_suites = set(git_suites_at_ref(repo, manifest_sha))
        if suite_path is not None:
            hist_at_path = load_historical_suite_at_ref(repo, manifest_sha, suite, suite_path=suite_path)
            if isinstance(hist_at_path, dict):
                hist_name = hist_at_path.get("name") or suite_path.stem
                if isinstance(hist_name, str) and hist_name:
                    known_git_suites.add(hist_name)
        if known_git_suites:
            unknown_suites = sorted(k for k in suites_map if k not in known_git_suites)
        else:
            unknown_suites = sorted(k for k in suites_map if k != suite_name)
        if unknown_suites:
            raise BaselineError(
                f"baseline manifest contains unknown suite(s) at {manifest_sha}: {', '.join(unknown_suites)}"
            )
        if not isinstance(suite_name, str) or suite_name not in suites_map:
            raise BaselineError(f"baseline manifest has no entry for suite {suite_name!r}")
        entry = suites_map[suite_name]
        if not isinstance(entry, dict):
            raise BaselineError(f"baseline manifest entry for {suite_name!r} must be an object")
        unknown_entry = sorted(set(entry) - {"target_kind", "skills", "scenarios"})
        if unknown_entry:
            raise BaselineError(
                f"baseline manifest entry {suite_name!r} has unknown key(s): {', '.join(unknown_entry)}"
            )
        if "target_kind" in entry and entry["target_kind"] != target_kind:
            raise BaselineError(
                f"baseline manifest target_kind {entry['target_kind']!r} != suite target_kind {target_kind!r}"
            )

        manifest_skills = entry.get("skills", {})
        if not isinstance(manifest_skills, dict):
            raise BaselineError(f"baseline manifest {suite_name!r}.skills must be an object")
        for sk, scfg in manifest_skills.items():
            if sk not in suite_skills:
                raise BaselineError(f"baseline manifest references unknown skill {sk!r} for suite {suite_name!r}")
            if not isinstance(scfg, dict) or set(scfg) != {"baseline_files"}:
                raise BaselineError(
                    f"baseline manifest {suite_name!r}.skills.{sk} must contain only 'baseline_files'"
                )
            bfiles = _validate_md_path_list(
                repo,
                scfg["baseline_files"],
                f"baseline manifest {suite_name!r}.skills.{sk}.baseline_files",
                check_worktree=False,
            )
            if sk in baseline_files and baseline_files[sk] != bfiles:
                raise BaselineError(f"conflicting baseline_files for {sk!r} between suite and baseline manifest")
            baseline_files[sk] = bfiles

        manifest_scenarios = entry.get("scenarios", {})
        if not isinstance(manifest_scenarios, dict):
            raise BaselineError(f"baseline manifest {suite_name!r}.scenarios must be an object")
        if manifest_scenarios and target_kind != "specialist":
            raise BaselineError(
                f"baseline manifest {suite_name!r}.scenarios requires a specialist suite"
            )
        for sk, sccfg in manifest_scenarios.items():
            if sk not in suite_scenarios:
                raise BaselineError(f"baseline manifest references unknown scenario {sk!r} for suite {suite_name!r}")
            if not isinstance(sccfg, dict) or set(sccfg) != {"baseline_activated_skill_files"}:
                raise BaselineError(
                    f"baseline manifest {suite_name!r}.scenarios.{sk} must contain only 'baseline_activated_skill_files'"
                )
            bact = _validate_raw_activation_list(
                sccfg["baseline_activated_skill_files"],
                f"baseline manifest {suite_name!r}.scenarios.{sk}.baseline_activated_skill_files",
            )
            if sk in baseline_activated and baseline_activated[sk] != bact:
                raise BaselineError(
                    f"conflicting baseline_activated_skill_files for {sk!r} between suite and baseline manifest"
                )
            baseline_activated[sk] = bact

    if inline_activated and pinned_ref is None:
        raise BaselineError("inline baseline_activated_skill_files require suite baseline_ref tied to a resolved SHA")

    return BaselineOverrides(
        pinned_ref=pinned_ref,
        baseline_files=baseline_files,
        baseline_activated=baseline_activated,
        has_explicit_manifest=has_manifest,
    )


def is_verified_historical_cold_case(
    hist_suite: dict[str, Any] | None,
    scenario_key: str,
    git_sha: str,
    baseline_files: list[str] | tuple[str, ...],
) -> tuple[bool, str]:
    """Allow historical no-activation strictly from Git evidence at git_sha (never worktree)."""
    if any(_is_skill_path(rel) for rel in baseline_files):
        return False, f"scenario {scenario_key!r} loads skill files in baseline_files at {git_sha}"
    if not isinstance(hist_suite, dict):
        return False, f"no committed historical suite found at {git_sha} to verify cold case {scenario_key!r}"

    hist_scenarios = hist_suite.get("scenarios")
    hist_skills = hist_suite.get("skills")
    if not isinstance(hist_scenarios, dict) or scenario_key not in hist_scenarios:
        return False, f"scenario {scenario_key!r} did not exist in historical suite at {git_sha}"

    hist_sc = hist_scenarios[scenario_key]
    if isinstance(hist_sc, dict) and hist_sc.get("activated_skill_files"):
        return False, f"scenario {scenario_key!r} had activated_skill_files at {git_sha}"
    if isinstance(hist_skills, dict) and isinstance(hist_skills.get(scenario_key), dict):
        hist_files = hist_skills[scenario_key].get("files", [])
        if isinstance(hist_files, list) and any(_is_skill_path(rel) for rel in hist_files):
            return False, f"scenario {scenario_key!r} preloaded skill files at {git_sha}"
    return True, ""


def validate_worktree_roster(
    repo: Path,
    suite: dict[str, Any],
    *,
    selected_keys: list[str] | tuple[str, ...] | None = None,
    check_files_exist: bool = True,
    check_activated_exist: bool = True,
    require_md_files: bool = True,
) -> list[str]:
    """Unified worktree roster validation shared by validate-suite, cmd_audit, and build_plan."""
    errors: list[str] = []
    target_kind = suite.get("target_kind", "skill")
    skills = suite.get("skills", {})
    scenarios = suite.get("scenarios", {})
    if not isinstance(skills, dict) or not skills:
        return ["'skills' must be a non-empty object"]
    if scenarios is None:
        scenarios = {}
    keys = list(selected_keys) if selected_keys is not None else list(skills)

    for sk in keys:
        cfg = skills.get(sk)
        if not isinstance(cfg, dict):
            errors.append(f"skill '{sk}': must be an object")
            continue
        files = cfg.get("files")
        if not isinstance(files, list) or not files:
            errors.append(f"skill '{sk}': missing 'files'")
            files = []
        else:
            if require_md_files and target_kind == "skill" and (
                not isinstance(files[0], str) or not files[0].endswith("SKILL.md")
            ):
                errors.append(f"skill '{sk}': first file must be SKILL.md")
            seen: set[str] = set()
            for rel in files:
                if not isinstance(rel, str) or not is_safe_repo_rel_path(
                    repo, rel, check_worktree=check_files_exist
                ):
                    errors.append(f"skill '{sk}': unsafe repository path {rel!r}")
                    continue
                if target_kind == "specialist":
                    if require_md_files and not rel.endswith(".md"):
                        errors.append(f"skill '{sk}': specialist files must end with .md")
                    if _is_skill_path(rel):
                        errors.append(
                            f"skill '{sk}': specialist files must be actor-only (cannot include skill file {rel!r})"
                        )
                if rel in seen:
                    errors.append(f"skill '{sk}': duplicate file {rel}")
                seen.add(rel)
                if check_files_exist and not is_regular_worktree_file(repo, rel):
                    errors.append(f"skill '{sk}': missing or non-regular file {rel}")
            if target_kind == "skill":
                errors.extend(skill_entry_order_errors(files, f"skill '{sk}' files"))

        if isinstance(scenarios, dict) and sk in scenarios and isinstance(scenarios[sk], dict):
            sc = scenarios[sk]
            if "activated_skill_files" in sc:
                if target_kind != "specialist":
                    errors.append(f"scenario '{sk}': activated_skill_files require a specialist suite")
                else:
                    act = sc["activated_skill_files"]
                    errors.extend(
                        activated_skill_errors(
                            repo, act, sk, git_ref=None, check_exists=check_activated_exist
                        )
                    )
                    if isinstance(act, (list, tuple)) and files:
                        overlap = sorted(set(act) & set(files))
                        if overlap:
                            errors.append(
                                f"scenario '{sk}': activated_skill_files overlaps files: {', '.join(overlap)}"
                            )
    return errors


def validate_baseline_rosters(
    repo: Path,
    suite: dict[str, Any],
    overrides: BaselineOverrides,
    git_sha: str,
    *,
    suite_path: Path | None = None,
    selected_keys: list[str] | tuple[str, ...] | None = None,
    check_fallback_git_exists: bool = False,
) -> list[str]:
    """Validate effective baseline_files and baseline_activated_skill_files against git_sha."""
    errors: list[str] = []
    target_kind = suite.get("target_kind", "skill")
    suite_skills = suite.get("skills", {})
    suite_scenarios = suite.get("scenarios", {})
    if not isinstance(suite_scenarios, dict):
        suite_scenarios = {}
    keys = list(selected_keys) if selected_keys is not None else list(suite_skills)

    suite_cache: dict[tuple[str, str], dict[str, Any] | None] = {}
    hist_suite = load_historical_suite_at_ref(repo, git_sha, suite, suite_path=suite_path, cache=suite_cache)
    hist_skills = hist_suite.get("skills", {}) if isinstance(hist_suite, dict) else {}
    hist_scenarios = hist_suite.get("scenarios", {}) if isinstance(hist_suite, dict) else {}

    is_pinned = overrides.pinned_ref is not None
    # Preserve legacy NEW accounting only when genuinely absent in pin-only (no-manifest, no-hist-suite)
    # or unpinned offline audits; present non-regular entries (e.g. 120000 symlinks) ALWAYS fail closed.
    allow_absent_fallback = (
        (not overrides.has_explicit_manifest)
        and (not check_fallback_git_exists)
        and (not is_pinned or hist_suite is None)
    )

    for sk in keys:
        cur_files = tuple(suite_skills.get(sk, {}).get("files", ()))
        has_bfiles_override = sk in overrides.baseline_files
        eff_bfiles = overrides.baseline_files[sk] if has_bfiles_override else cur_files

        if target_kind == "specialist":
            for rel in eff_bfiles:
                if _is_skill_path(rel):
                    errors.append(
                        f"skill '{sk}': specialist baseline_files must be actor-only (cannot include skill file {rel!r})"
                    )

        check_files_at_sha = has_bfiles_override or check_fallback_git_exists or is_pinned
        if check_files_at_sha:
            if target_kind == "skill" and eff_bfiles:
                if not eff_bfiles[0].endswith("SKILL.md"):
                    errors.append(f"skill '{sk}': baseline_files first file must be SKILL.md")
                errors.extend(skill_entry_order_errors(eff_bfiles, f"skill '{sk}' baseline_files"))
            for rel in eff_bfiles:
                if not is_safe_repo_rel_path(repo, rel, check_worktree=False):
                    errors.append(f"{sk}: baseline_files unsafe path {rel!r}")
                    continue
                state = git_entry_state(repo, git_sha, rel)
                if state == "non_regular" or (state == "absent" and (has_bfiles_override or not allow_absent_fallback)):
                    errors.append(f"{sk}: baseline_files {rel} is not a regular file at {git_sha}")
            if (has_bfiles_override or is_pinned) and isinstance(hist_suite, dict):
                if not isinstance(hist_skills, dict) or sk not in hist_skills:
                    errors.append(f"skill '{sk}': did not exist in historical suite at {git_sha}")
                else:
                    raw_hist_files = hist_skills[sk].get("files", [])
                    if isinstance(raw_hist_files, list):
                        expected_hist_files = tuple(
                            p for p in raw_hist_files
                            if isinstance(p, str) and (target_kind != "specialist" or not _is_skill_path(p))
                        )
                        if expected_hist_files and tuple(eff_bfiles) != expected_hist_files:
                            errors.append(
                                f"skill '{sk}': baseline_files does not match historical suite at {git_sha}"
                            )
        else:
            # Even in unpinned fallback audits, never silently treat a present non-regular Git entry as NEW.
            for rel in eff_bfiles:
                if is_safe_repo_rel_path(repo, rel, check_worktree=False) and git_entry_state(repo, git_sha, rel) == "non_regular":
                    errors.append(f"{sk}: baseline_files {rel} is not a regular file at {git_sha}")

        if target_kind != "specialist":
            if sk in overrides.baseline_activated:
                errors.append(f"scenario '{sk}': baseline_activated_skill_files require a specialist suite")
            continue

        has_bact_override = sk in overrides.baseline_activated
        cur_sc = suite_scenarios.get(sk)
        if has_bact_override:
            eff_bact = overrides.baseline_activated[sk]
        elif isinstance(cur_sc, dict) and isinstance(cur_sc.get("activated_skill_files"), (list, tuple)):
            eff_bact = tuple(cur_sc["activated_skill_files"])
        else:
            eff_bact = ()

        # Always enforce disjoint effective actor and activated rosters (explicit override AND fallback).
        if eff_bact and eff_bfiles:
            overlap = sorted(set(eff_bact) & set(eff_bfiles))
            if overlap:
                errors.append(
                    f"scenario '{sk}': effective baseline_activated_skill_files overlaps baseline_files: {', '.join(overlap)}"
                )

        check_act_at_sha = has_bact_override or is_pinned
        if check_act_at_sha:
            if not eff_bact:
                if has_bact_override or isinstance(hist_suite, dict):
                    ok, reason = is_verified_historical_cold_case(hist_suite, sk, git_sha, eff_bfiles)
                    if not ok:
                        errors.append(
                            f"scenario '{sk}': historical no-activation allowed only for verified cold cases ({reason})"
                        )
            else:
                if has_bact_override or not allow_absent_fallback:
                    errors.extend(
                        activated_skill_errors(
                            repo,
                            eff_bact,
                            f"{sk} baseline_activated_skill_files",
                            git_ref=git_sha,
                            allow_empty=False,
                        )
                    )
                else:
                    # Pin-only with no manifest and no committed hist_suite: reject non-regular Git entries
                    # (e.g. 120000 symlinks) and syntax/order bugs without rejecting genuinely absent NEW skills.
                    errors.extend(
                        activated_skill_errors(
                            repo,
                            eff_bact,
                            f"{sk} baseline_activated_skill_files",
                            git_ref=None,
                            allow_empty=False,
                            check_exists=False,
                        )
                    )
                    for rel in eff_bact:
                        if is_safe_repo_rel_path(repo, rel, check_worktree=False) and git_entry_state(repo, git_sha, rel) == "non_regular":
                            errors.append(f"{sk} baseline_activated_skill_files: {rel} is not a regular file at {git_sha}")
                if isinstance(hist_suite, dict):
                    if not isinstance(hist_scenarios, dict) or sk not in hist_scenarios:
                        errors.append(f"scenario '{sk}': did not exist in historical suite at {git_sha}")
                    else:
                        hist_sc = hist_scenarios[sk]
                        if isinstance(hist_sc, dict) and "activated_skill_files" in hist_sc:
                            expected_hist_act = tuple(hist_sc["activated_skill_files"])
                        else:
                            raw_hf = hist_skills.get(sk, {}).get("files", []) if isinstance(hist_skills, dict) else []
                            expected_hist_act = tuple(p for p in raw_hf if _is_skill_path(p))
                        if not expected_hist_act:
                            errors.append(
                                f"scenario '{sk}': cannot heat historically cold case at {git_sha}"
                            )
                        elif tuple(eff_bact) != expected_hist_act:
                            errors.append(
                                f"scenario '{sk}': baseline_activated_skill_files does not match historical suite at {git_sha}"
                            )
        elif eff_bact:
            # Unpinned fallback audit: reject present non-regular Git entries (e.g. 120000 symlinks).
            for rel in eff_bact:
                if is_safe_repo_rel_path(repo, rel, check_worktree=False) and git_entry_state(repo, git_sha, rel) == "non_regular":
                    errors.append(f"{sk} baseline_activated_skill_files: {rel} is not a regular file at {git_sha}")

    return errors


def load_suite(path: Path) -> dict[str, Any]:
    data = load_strict_json(path)
    if not isinstance(data, dict) or "skills" not in data:
        raise ValueError(f"Invalid suite file (missing 'skills'): {path}")
    return data


def discover_repo_root(explicit: str | None) -> Path:
    return _discover_repo_root(explicit, anchor=Path(__file__))


@dataclass
class FileMetric:
    rel_path: str
    skill_key: str
    is_entrypoint: bool
    new_o2: int
    new_cl: int
    new_bytes: int
    new_lines: int
    fm_new_o2: int = 0
    old_o2: int | None = None
    old_cl: int | None = None
    old_bytes: int | None = None
    old_lines: int | None = None
    fm_old_o2: int | None = None


@dataclass
class SpecialistMetric:
    rel_path: str
    specialist_id: str
    new_o2: int
    new_cl: int
    new_bytes: int
    new_lines: int
    fm_new_o2: int
    rr_new_o2: int
    body_new_o2: int
    old_o2: int | None = None
    old_bytes: int | None = None
    fm_old_o2: int | None = None
    rr_old_o2: int | None = None
    body_old_o2: int | None = None


def extract_relative_skill_links(text: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for pat in (
        r"`((?:references|assets|scripts)/[A-Za-z0-9_./-]+)`",
        r"\]\(((?:\.\./)?(?:references|assets|scripts)/[A-Za-z0-9_./-]+)(?:#[^)]*)?\)",
    ):
        for target in re.findall(pat, text):
            if target not in seen:
                seen.add(target)
                found.append(target)
    return found


def extract_markdown_companion_links(text: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for target in re.findall(r"\]\(((?:\.\./)?(?:references|assets|scripts)/[A-Za-z0-9_./-]+)(?:#[^)]*)?\)", text):
        if target not in seen:
            seen.add(target)
            found.append(target)
    return found


_SH_PYTHON_HEREDOC_RE = re.compile(
    r"(?:^\s*|[;&|]\s*)(?:exec\s+)?(?:env\s+)?python3?(?:\.\d+)?\b[^#\n]*<<(-?)\s*(['\"])([A-Za-z_][A-Za-z0-9_]*)\2"
)

_INDEX_QUALIFIER_EVIDENCE: dict[str, str] = {
    "async": r"\b(?:async|asyncio|await)\b",
    "uv": r"\buv\b",
    "ty": r"\bty\b",
    "typing": r"\b(?:typing|typecheck|type-check|type hint|pyright|mypy|ty)\b",
    "security": r"\b(?:security|deserialization|subprocess|crypto|secret|vuln|threat|cwe)\b",
    "webgpu": r"\bwebgpu\b",
    "metal": r"\bmetal\b",
    "oklch": r"\boklch\b",
    "fts5": r"\bfts5\b",
    "wal": r"\bwal\b",
    "bidi": r"\bbidi\b",
    "ime": r"\bime\b",
    "wcag": r"\bwcag\b",
    "dtcg": r"\bdtcg\b",
    "lttb": r"\blttb\b",
    "appkit": r"\bappkit\b",
    "worktree": r"\bworktree",
    "dwarf": r"\bdwarf\b",
    "ast-grep": r"\bast-grep\b",
    "dag": r"\bdag\b",
    "crdt": r"\bcrdt\b",
    "loro": r"\bloro\b",
    "boltffi": r"\bboltffi\b",
    "tla+": r"\btla\+",
    "kani": r"\bkani\b",
    "lean 4": r"\blean\s*4\b",
    "ownership": r"\bownership\b",
    "lifetime": r"\blifetime",
    "actors": r"\bactor",
    "harness": r"\bharness\b",
    "hygiene": r"\bhygiene\b",
    "merge": r"\bmerge",
    "flake": r"\bflake",
    "chore": r"\bchore",
}


def _extract_shell_python_heredocs(source: str) -> list[tuple[int, str]]:
    """Return `(start_line_1based, python_source)` for each quoted Python heredoc in a shell script."""
    heredocs: list[tuple[int, str]] = []
    lines = source.splitlines(keepends=True)
    idx = 0
    while idx < len(lines):
        line = lines[idx]
        m = _SH_PYTHON_HEREDOC_RE.search(line)
        if not m:
            idx += 1
            continue
        strip_tabs = m.group(1) == "-"
        delim = m.group(3)
        start_line = idx + 2
        idx += 1
        body_lines: list[str] = []
        while idx < len(lines):
            raw = lines[idx]
            candidate = raw.lstrip("\t") if strip_tabs else raw
            if candidate.rstrip("\r\n") == delim:
                idx += 1
                break
            body_lines.append(candidate)
            idx += 1
        heredocs.append((start_line, "".join(body_lines)))
    return heredocs


def check_companion_script_syntax(rel: str, abs_path: Path, source: str) -> list[str]:
    suffix = abs_path.suffix.lower()
    if suffix == ".py":
        try:
            compile(source, rel, "exec")
        except SyntaxError as exc:
            return [f"{rel}:{exc.lineno or 1}: python syntax error ({exc.msg})"]
        return []
    if suffix in {".js", ".mjs", ".cjs"}:
        try:
            proc = subprocess.run(
                ["node", "--check", str(abs_path)],
                capture_output=True,
                text=True,
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return [f"{rel}: node syntax check failed ({exc})"]
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip().splitlines()
            msg = detail[0] if detail else f"node --check exited {proc.returncode}"
            return [f"{rel}: javascript syntax error ({msg})"]
        return []
    if suffix in {".sh", ".bash"}:
        first_line = source.splitlines()[0] if source else ""
        shell_bin = "sh" if (suffix == ".sh" and first_line.strip() in {"#!/bin/sh", "#!/usr/bin/env sh"}) else "bash"
        try:
            proc = subprocess.run(
                [shell_bin, "-n", str(abs_path)],
                capture_output=True,
                text=True,
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return [f"{rel}: {shell_bin} syntax check failed ({exc})"]
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip().splitlines()
            msg = detail[0] if detail else f"{shell_bin} -n exited {proc.returncode}"
            return [f"{rel}: shell syntax error ({msg})"]
        errors: list[str] = []
        for start_line, py_body in _extract_shell_python_heredocs(source):
            try:
                compile(py_body, f"{rel}:heredoc:{start_line}", "exec")
            except SyntaxError as exc:
                err_line = start_line + (exc.lineno or 1) - 1
                errors.append(f"{rel}:{err_line}: embedded python heredoc syntax error ({exc.msg})")
        return errors
    return []


def _parse_index_explicit_only_skills(repo: Path) -> set[str] | None:
    """Return skill IDs listed under `### Explicit only` in `/index`, or None if `/index` is absent."""
    idx_path = repo / "skills" / "index-librorum-prohibitorum" / "SKILL.md"
    if not idx_path.is_file():
        return None
    explicit_ids: set[str] = set()
    in_explicit = False
    for line in idx_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped == "### Explicit only":
            in_explicit = True
            continue
        if in_explicit and stripped.startswith("#"):
            break
        if in_explicit:
            m = re.match(r"^-\s+([a-z0-9-]+):", stripped)
            if m:
                explicit_ids.add(m.group(1))
    return explicit_ids


def _parse_yaml_scalar(rel: str, line_no: int, key: str, raw_val: str) -> tuple[str, bool, str | None]:
    """Parse a YAML scalar with optional inline `#` comment; returns `(value, was_quoted, error)`."""
    val = raw_val.strip()
    if not val:
        return ("", False, None)
    if val[0] in ("'", '"'):
        quote = val[0]
        buf: list[str] = []
        escaped = False
        end_idx = -1
        for i in range(1, len(val)):
            ch = val[i]
            if quote == '"' and escaped:
                buf.append(ch)
                escaped = False
                continue
            if quote == '"' and ch == "\\":
                escaped = True
                continue
            if ch == quote:
                end_idx = i
                break
            buf.append(ch)
        if end_idx < 0:
            return ("", True, f"{rel}:{line_no}: unterminated quoted string for {key!r}")
        trailing = val[end_idx + 1 :].strip()
        if trailing and not trailing.startswith("#"):
            return ("", True, f"{rel}:{line_no}: unexpected trailing content after quoted value for {key!r}")
        return ("".join(buf), True, None)
    # Unquoted scalar: strip `# ...` inline comment preceded by whitespace (or leading `#`).
    if val.startswith("#"):
        return ("", False, None)
    cleaned = re.split(r"\s+#", val, maxsplit=1)[0].strip()
    return (cleaned, False, None)


def _parse_openai_yaml(rel: str, text: str) -> tuple[dict[str, dict[str, tuple[str, bool]]], list[str]]:
    """Minimal strict stdlib parser for `agents/openai.yaml` (strict 2-level mapping)."""
    errors: list[str] = []
    sections: dict[str, dict[str, tuple[str, bool]]] = {}
    section_child_indent: dict[str, int] = {}
    current_section: str | None = None
    for line_no, raw in enumerate(text.splitlines(), 1):
        if "\t" in raw:
            errors.append(f"{rel}:{line_no}: tabs are forbidden in agents/openai.yaml")
            continue
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if ":" not in stripped:
            errors.append(f"{rel}:{line_no}: malformed YAML line (missing ':')")
            continue
        key, _, rest = stripped.partition(":")
        key = key.strip()
        val_raw = rest.strip()
        if not key or not re.fullmatch(r"[A-Za-z0-9_-]+", key):
            errors.append(f"{rel}:{line_no}: invalid YAML key {key!r}")
            continue
        if indent == 0:
            if val_raw and not val_raw.startswith("#"):
                errors.append(f"{rel}:{line_no}: top-level key {key!r} must open a mapping section")
                continue
            if key in sections:
                errors.append(f"{rel}:{line_no}: duplicate top-level section {key!r}")
                continue
            current_section = key
            sections[current_section] = {}
        else:
            if current_section is None:
                errors.append(f"{rel}:{line_no}: indented key {key!r} before any top-level section")
                continue
            expected_indent = section_child_indent.get(current_section)
            if expected_indent is None:
                section_child_indent[current_section] = indent
            elif indent != expected_indent:
                errors.append(
                    f"{rel}:{line_no}: unsupported nested or inconsistent indentation "
                    f"({indent} spaces; expected {expected_indent})"
                )
                continue
            if key in sections[current_section]:
                errors.append(f"{rel}:{line_no}: duplicate key {key!r} in section {current_section!r}")
                continue
            parsed_val, was_quoted, val_err = _parse_yaml_scalar(rel, line_no, key, val_raw)
            if val_err:
                errors.append(val_err)
                continue
            if not was_quoted and not parsed_val:
                errors.append(
                    f"{rel}:{line_no}: nested mapping or empty value for key {key!r} is not supported in agents/openai.yaml"
                )
                continue
            sections[current_section][key] = (parsed_val, was_quoted)
    return sections, errors


def _extract_frontmatter_description(md_text: str) -> str:
    lines = md_text.splitlines()
    if not lines or lines[0].strip() != "---":
        return ""
    for line in lines[1:]:
        if line.strip() == "---":
            break
        m = re.match(r"^\s*description\s*:\s*(.+)$", line)
        if m:
            val = m.group(1).strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            return val
    return ""


def _audit_openai_yaml(
    repo: Path,
    skill_name: str,
    skill_dir: Path,
    forbid: list[tuple[re.Pattern[str], str]],
) -> list[str]:
    errors: list[str] = []
    agents_dir = skill_dir / "agents"
    yaml_path = agents_dir / "openai.yaml"
    explicit_in_index = _parse_index_explicit_only_skills(repo)
    is_explicit_in_index = explicit_in_index is not None and skill_name in explicit_in_index

    entry_md = skill_dir / "SKILL.md"
    fm_desc = _extract_frontmatter_description(entry_md.read_text(encoding="utf-8")) if entry_md.is_file() else ""
    has_explicit_desc = bool(re.search(r"\bexplicit(?:ly)?\b", fm_desc, re.IGNORECASE))

    allow_implicit: bool | None = None
    if agents_dir.is_symlink():
        return [f"skills/{skill_name}/agents: symlink directory forbidden"]
    if yaml_path.is_symlink():
        return [f"skills/{skill_name}/agents/openai.yaml: symlink file forbidden"]
    if yaml_path.is_file():
        rel = yaml_path.relative_to(repo).as_posix()
        try:
            raw_text = yaml_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return [f"{rel}: agents/openai.yaml must be valid UTF-8 text"]
        for line_no, line in enumerate(raw_text.splitlines(), 1):
            for pat, desc in forbid:
                m = pat.search(line)
                if m:
                    errors.append(f"{rel}:{line_no}: matched {desc} ({m.group(0)!r})")
        sections, parse_errs = _parse_openai_yaml(rel, raw_text)
        errors.extend(parse_errs)
        if not parse_errs:
            policy = sections.get("policy")
            if policy and "allow_implicit_invocation" in policy:
                raw_val, was_quoted = policy["allow_implicit_invocation"]
                raw_bool = raw_val.strip().lower()
                if was_quoted:
                    errors.append(
                        f"{rel}: policy.allow_implicit_invocation must be an unquoted YAML boolean, got quoted {raw_val!r}"
                    )
                elif raw_bool == "false":
                    allow_implicit = False
                elif raw_bool == "true":
                    allow_implicit = True
                else:
                    errors.append(
                        f"{rel}: policy.allow_implicit_invocation must be boolean 'true' or 'false', got {raw_bool!r}"
                    )

    if allow_implicit is False:
        if not has_explicit_desc:
            errors.append(
                f"skills/{skill_name}/agents/openai.yaml sets allow_implicit_invocation: false, "
                f"but skills/{skill_name}/SKILL.md description lacks explicit-only phrasing"
            )
        if explicit_in_index is not None and skill_name != "index-librorum-prohibitorum" and not is_explicit_in_index:
            errors.append(
                f"skills/{skill_name}/agents/openai.yaml sets allow_implicit_invocation: false, "
                "but skill is not listed under `### Explicit only` in /index"
            )

    if is_explicit_in_index:
        if not has_explicit_desc:
            errors.append(
                f"skills/{skill_name}/SKILL.md is listed under `### Explicit only` in /index, "
                "but its frontmatter description lacks explicit-only phrasing"
            )
        if yaml_path.is_file() and allow_implicit is not False:
            errors.append(
                f"skills/{skill_name}/agents/openai.yaml must set `policy.allow_implicit_invocation: false` "
                "to match `### Explicit only` in /index"
            )

    return errors


def audit_index_semantic_qualifiers(repo: Path) -> list[str]:
    """Verify unambiguous capability/tech qualifiers in `/index` rows match their owning skill corpus."""
    idx_path = repo / "skills" / "index-librorum-prohibitorum" / "SKILL.md"
    if not idx_path.is_file():
        return []
    errors: list[str] = []
    idx_rel = idx_path.relative_to(repo).as_posix()
    for line_no, line in enumerate(idx_path.read_text(encoding="utf-8").splitlines(), 1):
        m = re.match(r"^-\s+([a-z0-9-]+):\s*(.+)$", line.strip())
        if not m:
            continue
        sid, blurb = m.group(1), m.group(2)
        skill_dir = repo / "skills" / sid
        entry_md = skill_dir / "SKILL.md"
        if not entry_md.is_file():
            continue
        corpus_parts = [entry_md.read_text(encoding="utf-8")]
        refs_dir = skill_dir / "references"
        if refs_dir.is_dir() and not refs_dir.is_symlink():
            for rp in sorted(refs_dir.rglob("*.md")):
                if rp.is_file() and not rp.is_symlink():
                    corpus_parts.append(rp.read_text(encoding="utf-8"))
        corpus = "\n".join(corpus_parts).lower()
        # Only inspect positive capability claims before any `NOT ...` abstention clause.
        pos_blurb = re.split(r"\bNOT\b", blurb, maxsplit=1)[0].lower()
        for tok, evidence_pat in _INDEX_QUALIFIER_EVIDENCE.items():
            if re.search(rf"(?<![a-z0-9-]){re.escape(tok)}(?![a-z0-9-])", pos_blurb):
                if not re.search(evidence_pat, corpus):
                    errors.append(
                        f"{idx_rel}:{line_no}: router qualifier {tok!r} for `{sid}` "
                        f"has no owner evidence in skills/{sid}/"
                    )
    return errors


def audit_skill_companion_tree(
    repo: Path,
    skill_name: str,
    suite_files: list[str],
    forbid: list[tuple[re.Pattern[str], str]],
) -> list[str]:
    """Verify non-Markdown companion files under skills/<skill>/{references,scripts,assets}/."""
    errors: list[str] = []
    skill_dir = repo / "skills" / skill_name
    if not skill_dir.is_dir():
        return errors
    skill_dir_resolved = skill_dir.resolve()

    md_sources: list[Path] = []
    entry_md = skill_dir / "SKILL.md"
    if entry_md.is_file():
        md_sources.append(entry_md)
    refs_dir = skill_dir / "references"
    if refs_dir.is_dir() and not refs_dir.is_symlink():
        md_sources.extend(sorted(p for p in refs_dir.rglob("*.md") if p.is_file() and not p.is_symlink()))

    referenced_files: set[Path] = set()
    for md_path in md_sources:
        md_rel = md_path.relative_to(repo).as_posix()
        md_text = md_path.read_text(encoding="utf-8")
        # Enforce broken-link checks on explicit Markdown links inside references/*.md
        # (SKILL.md links are already checked on entrypoint).
        if md_path != entry_md:
            for md_link in extract_markdown_companion_links(md_text):
                cand = (md_path.parent / md_link).resolve() if md_link.startswith("../") else (skill_dir / md_link).resolve()
                if not cand.is_file():
                    errors.append(f"{md_rel}: broken reference link `{md_link}`")
        for raw_link in extract_relative_skill_links(md_text):
            cand = (md_path.parent / raw_link).resolve() if raw_link.startswith("../") else (skill_dir / raw_link).resolve()
            if cand.is_relative_to(skill_dir_resolved) and cand.is_file():
                referenced_files.add(cand)

    suite_file_set = set(suite_files)
    enforces_full_skill = bool(suite_files and suite_files[0] == f"skills/{skill_name}/SKILL.md")

    for sub_name in ("references", "scripts", "assets"):
        sub_root = skill_dir / sub_name
        if not sub_root.exists() and not sub_root.is_symlink():
            continue
        if sub_root.is_symlink():
            errors.append(f"skills/{skill_name}/{sub_name}: symlink directory forbidden")
            continue
        for dirpath, dirnames, filenames in os.walk(sub_root, topdown=True, followlinks=False):
            dp = Path(dirpath)
            kept_dirs: list[str] = []
            for dn in sorted(dirnames):
                if dn == "__pycache__":
                    continue
                sub_d = dp / dn
                if sub_d.is_symlink():
                    errors.append(f"{sub_d.relative_to(repo).as_posix()}: symlink directory forbidden")
                    continue
                kept_dirs.append(dn)
            dirnames[:] = kept_dirs

            for fn in sorted(filenames):
                if fn == ".DS_Store" or fn.endswith(".pyc"):
                    continue
                fp = dp / fn
                rel = fp.relative_to(repo).as_posix()
                if fp.is_symlink():
                    errors.append(f"{rel}: symlink file forbidden")
                    continue
                resolved_fp = fp.resolve()
                if enforces_full_skill and resolved_fp not in referenced_files:
                    errors.append(
                        f"{rel}: orphan skill companion file (not referenced by SKILL.md or references/*.md)"
                    )
                if sub_name == "references" and fn.endswith(".md"):
                    if enforces_full_skill and rel not in suite_file_set:
                        errors.append(f"{rel}: reference markdown missing from suite files list")
                    continue

                try:
                    comp_text = fp.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    if sub_name == "scripts":
                        errors.append(f"{rel}: companion script must be valid UTF-8 text")
                    continue

                for line_no, line in enumerate(comp_text.splitlines(), 1):
                    for pat, desc in forbid:
                        m = pat.search(line)
                        if m:
                            errors.append(f"{rel}:{line_no}: matched {desc} ({m.group(0)!r})")

                if sub_name == "scripts":
                    errors.extend(check_companion_script_syntax(rel, fp, comp_text))

    errors.extend(_audit_openai_yaml(repo, skill_name, skill_dir, forbid))
    if skill_name == "index-librorum-prohibitorum":
        errors.extend(audit_index_semantic_qualifiers(repo))

    return errors


def activated_skill_errors(
    repo: Path,
    paths: object,
    label: str,
    *,
    git_ref: str | None = None,
    allow_empty: bool = False,
    check_exists: bool = True,
) -> list[str]:
    """Validate an explicitly ordered activation against its own tree, without discovering extra prompt inputs."""
    if not isinstance(paths, (list, tuple)):
        return [f"{label}: activated_skill_files must be a non-empty ordered list"]
    if not paths:
        return [] if allow_empty else [f"{label}: activated_skill_files must be a non-empty ordered list"]
    seen: set[str] = set()
    entries: set[str] = set()
    errors: list[str] = []
    for rel in paths:
        if not isinstance(rel, str) or not is_safe_repo_rel_path(
            repo, rel, check_worktree=(check_exists and git_ref is None)
        ):
            errors.append(f"{label}: invalid or unsafe activated skill file {rel!r}")
            continue
        match = ACTIVATED_SKILL_FILE.fullmatch(rel)
        if not match:
            errors.append(f"{label}: invalid or missing activated skill file {rel!r}")
            continue
        if check_exists:
            if git_ref is None:
                exists = is_regular_worktree_file(repo, rel)
            else:
                exists = git_regular_file_exists(repo, git_ref, rel)
            if not exists:
                if git_ref is None:
                    errors.append(f"{label}: invalid or missing activated skill file {rel!r}")
                else:
                    errors.append(f"{label}: {rel} is not a regular file at {git_ref}")
                continue
        sid = match.group(1)
        if rel in seen:
            errors.append(f"{label}: duplicate activated skill file {rel}")
        seen.add(rel)
        if rel.endswith("/SKILL.md"):
            entries.add(sid)
        elif sid not in entries:
            errors.append(f"{label}: {rel} must follow its SKILL.md entry")
    return errors


def capability_inventory_errors(repo: Path, suite: dict[str, Any]) -> list[str]:
    """Check the routing manifest against role declarations and the actual skill tree."""
    errors: list[str] = []
    manifest_skills: set[str] = set()
    for key, cfg in suite["skills"].items():
        files = cfg.get("files", [])
        entry = f"skills/{key}/SKILL.md"
        if not files or files[0] != entry or cfg.get("name") != key:
            errors.append(f"{key}: capability inventory requires the canonical entry {entry}")
            continue
        errors.extend(activated_skill_errors(repo, files, key))
        for rel in files:
            if not isinstance(rel, str) or not (repo / rel).resolve().is_relative_to(repo):
                continue
            if not rel.startswith(f"skills/{key}/"):
                errors.append(f"{key}: foreign file in capability inventory: {rel}")
                continue
            path = repo / rel
            if not path.is_file():
                continue
            for ref in extract_relative_skill_links(path.read_text(encoding="utf-8")):
                target = (path.parent / ref).resolve() if ref.startswith("../") else (repo / f"skills/{key}" / ref).resolve()
                if not target.is_relative_to(repo.resolve()) or not target.is_file():
                    errors.append(f"{rel}: broken reference link `{ref}`")
                    continue
                target_rel = target.relative_to(repo.resolve()).as_posix()
                if ACTIVATED_SKILL_FILE.fullmatch(target_rel) and target_rel not in files:
                    errors.append(f"{rel}: missing inventory reference {ref}")
        manifest_skills.add(key)

    # Verify every skill on disk is covered by a benchmark suite without duplicate manifest entries.
    sibling_owners: dict[str, str] = {}
    suites_dir = (repo / CAPABILITY_SUITE).parent
    for sibling in sorted(suites_dir.glob("*.json")) if suites_dir.is_dir() else ():
        if sibling.name == CAPABILITY_SUITE.name:
            continue
        other = load_suite(sibling)
        if other.get("target_kind", "skill") != "skill":
            continue
        for cfg in other["skills"].values():
            if not isinstance(cfg, dict) or not isinstance(cfg.get("name"), str):
                continue
            files = cfg.get("files")
            if isinstance(files, list) and files and files[0] == f"skills/{cfg['name']}/SKILL.md":
                sibling_owners.setdefault(cfg["name"], sibling.name)

    for dup in sorted(manifest_skills & sibling_owners.keys()):
        errors.append(f"{dup}: duplicated in {CAPABILITY_SUITE.name} (already covered by {sibling_owners[dup]})")

    covered_skills = manifest_skills | sibling_owners.keys()
    skills_dir = repo / "skills"
    if skills_dir.is_dir():
        disk_skills = {entry.parent.name for entry in skills_dir.glob("*/SKILL.md")}
        for uncovered in sorted(disk_skills - covered_skills):
            errors.append(f"skills/{uncovered}/SKILL.md: skill on disk is not covered by any benchmark suite")

    profiles = {path.stem: path for path in (repo / "specialists").glob("*.md")}
    for missing in sorted(CORE_SPECIALIST_IDS - profiles.keys()):
        errors.append(f"specialists/{missing}.md: missing core specialist")
    return errors


def load_forbid_patterns(regexes: list[str], forbid_file: str | None) -> list[tuple[re.Pattern[str], str]]:
    out: list[tuple[re.Pattern[str], str]] = [
        (re.compile(pat), desc) for pat, desc in DEFAULT_PORTABILITY_PATTERNS
    ]
    for rx in regexes:
        out.append((re.compile(rx), f"custom forbid regex: {rx}"))
    if forbid_file:
        with open(forbid_file, "r", encoding="utf-8") as f:
            for idx, line in enumerate(f, 1):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                out.append((re.compile(line), f"{forbid_file}:{idx}"))
    return out


def cmd_validate_suite(args: argparse.Namespace) -> int:
    repo = discover_repo_root(args.repo)
    suite_path = Path(args.suite).resolve()
    suite = load_suite(suite_path)
    errors: list[str] = []

    if suite.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"Expected schema_version={SCHEMA_VERSION}, got {suite.get('schema_version')!r}")

    target_kind = suite.get("target_kind", "skill")
    if target_kind not in ("skill", "specialist"):
        errors.append(f"Unsupported target_kind={target_kind!r} (expected 'skill' or 'specialist')")

    skills = suite.get("skills", {})
    if not isinstance(skills, dict) or not skills:
        errors.append("'skills' must be a non-empty object")
    else:
        errors.extend(
            validate_worktree_roster(
                repo, suite, check_files_exist=True, check_activated_exist=True, require_md_files=True
            )
        )
        for key, cfg in skills.items():
            if isinstance(cfg, dict) and "baseline_files" in cfg:
                bfiles = cfg.get("baseline_files")
                if not isinstance(bfiles, list) or not bfiles or any(not isinstance(f, str) or not f.endswith(".md") for f in bfiles):
                    errors.append(f"skill '{key}': baseline_files must be a non-empty list of .md paths")
                elif target_kind == "specialist":
                    for rel in bfiles:
                        if _is_skill_path(rel):
                            errors.append(
                                f"skill '{key}': specialist baseline_files must be actor-only (cannot include skill file {rel!r})"
                            )

    seen_shorthands: set[str] = set()
    for item in suite.get("shorthands", []):
        sid = item.get("id", "")
        if not sid or sid in seen_shorthands:
            errors.append(f"duplicate or empty shorthand id: {sid!r}")
        seen_shorthands.add(sid)
        if not item.get("question") or not item.get("gold"):
            errors.append(f"shorthand '{sid}' missing question or gold")

    scenarios = suite.get("scenarios", {})
    has_inline_baseline_act = False
    for sk, sc in scenarios.items():
        if sk not in skills:
            errors.append(f"scenario '{sk}' not declared in 'skills'")
            if "activated_skill_files" in sc:
                if target_kind != "specialist":
                    errors.append(f"scenario '{sk}': activated_skill_files require a specialist suite")
                else:
                    errors.extend(activated_skill_errors(repo, sc["activated_skill_files"], sk))
        if not sc.get("prompt"):
            errors.append(f"scenario '{sk}' missing prompt")
        if "baseline_activated_skill_files" in sc:
            has_inline_baseline_act = True
        rubric = sc.get("rubric", [])
        if not rubric:
            errors.append(f"scenario '{sk}' has empty rubric")
        seen_cids: set[str] = set()
        for r in rubric:
            cid = r.get("id", "")
            if not cid or cid in seen_cids or not r.get("description"):
                errors.append(f"scenario '{sk}': invalid or duplicate rubric item {cid!r}")
            seen_cids.add(cid)

    manifest_path = Path(args.baseline_manifest).resolve() if getattr(args, "baseline_manifest", None) else None
    if manifest_path is not None or "baseline_ref" in suite or has_inline_baseline_act:
        try:
            overrides = resolve_baseline_overrides(
                repo, suite, suite_path=suite_path, manifest_path=manifest_path
            )
            if overrides.pinned_ref is not None:
                errors.extend(
                    validate_baseline_rosters(
                        repo, suite, overrides, overrides.pinned_ref, suite_path=suite_path
                    )
                )
        except BaselineError as exc:
            errors.append(str(exc))

    if suite_path.name == CAPABILITY_SUITE.name and not errors:
        errors.extend(capability_inventory_errors(repo, suite))
    if errors:
        print(f"SUITE VALIDATION FAILED ({len(errors)} issue(s)):")
        for e in errors:
            print(f"  - {e}")
        return 1

    print(
        f"SUITE VALID: {suite.get('name', suite_path.name)} "
        f"(skills={len(skills)}, shorthands={len(suite.get('shorthands', []))}, "
        f"scenarios={len(scenarios)}, rubric_criteria={sum(len(s['rubric']) for s in scenarios.values())})"
    )
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    repo = discover_repo_root(args.repo)
    suite_path = Path(args.suite).resolve()
    suite = load_suite(suite_path)
    manifest_path = Path(args.baseline_manifest).resolve() if getattr(args, "baseline_manifest", None) else None
    if manifest_path is not None and args.baseline is None:
        raise BaselineError("--baseline-manifest requires --baseline")

    baseline = None
    overrides = BaselineOverrides(pinned_ref=None, baseline_files={}, baseline_activated={}, has_explicit_manifest=False)
    if args.baseline is not None:
        baseline = resolve_baseline(repo, args.baseline, "--baseline")
        if "baseline_ref" in suite:
            pinned = resolve_baseline(repo, suite["baseline_ref"], "suite baseline_ref")
            if baseline != pinned:
                raise BaselineError(f"--baseline resolves to {baseline}, but suite baseline_ref requires {pinned}")
        overrides = resolve_baseline_overrides(
            repo, suite, suite_path=suite_path, manifest_path=manifest_path
        )
        if overrides.pinned_ref is not None and baseline != overrides.pinned_ref:
            raise BaselineError(
                f"--baseline resolves to {baseline}, but baseline manifest requires {overrides.pinned_ref}"
            )
        roster_errors = validate_baseline_rosters(
            repo, suite, overrides, baseline, suite_path=suite_path
        )
        if roster_errors:
            raise BaselineError("; ".join(roster_errors))
    tok = Tokenizer()
    forbid = load_forbid_patterns(args.forbid_regex or [], args.forbid_file)
    prose_forbid = [(re.compile(pat), desc) for pat, desc in SPECIALIST_PROSE_PORTABILITY_PATTERNS]
    target_kind = suite.get("target_kind", "skill")
    spec_dir = repo / "specialists"
    known_spec_ids = {p.stem for p in spec_dir.glob("*.md")} if (target_kind == "specialist" and spec_dir.is_dir()) else None

    metrics: list[FileMetric] = []
    routed_metrics: list[FileMetric] = []
    hygiene_errors = (
        capability_inventory_errors(repo, suite)
        if suite_path.name == CAPABILITY_SUITE.name else []
    )
    hygiene_errors.extend(
        validate_worktree_roster(
            repo, suite, check_files_exist=True, check_activated_exist=True, require_md_files=True
        )
    )
    if target_kind == "specialist" and baseline is None:
        for sk, cfg in suite["skills"].items():
            if isinstance(cfg, dict) and isinstance(cfg.get("baseline_files"), list):
                for rel in cfg["baseline_files"]:
                    if _is_skill_path(rel):
                        hygiene_errors.append(
                            f"skill '{sk}': specialist baseline_files must be actor-only (cannot include skill file {rel!r})"
                        )
    cross_link_errors: list[str] = []
    seen_specialist_rels: set[str] = set()
    seen_routed_rels: set[str] = set()
    seen_companion_skills: set[str] = set()
    measured_by_rel: dict[str, FileMetric] = {}
    baseline_cache: dict[tuple[str, bool], tuple[int, int, int, int, int] | None] = {}

    def read_baseline_stats(rel: str, is_entry: bool) -> tuple[int, int, int, int, int] | None:
        if baseline is None:
            return None
        ck = (rel, is_entry)
        if ck not in baseline_cache:
            old_text = git_read(repo, baseline, rel)
            if old_text is None:
                baseline_cache[ck] = None
            else:
                o_o2, o_cl = tok.count(old_text)
                o_b = len(old_text.encode("utf-8"))
                o_l = old_text.count("\n")
                fm_o2 = tok.count(split_frontmatter(old_text)[0])[0] if is_entry else 0
                baseline_cache[ck] = (o_o2, o_cl, o_b, o_l, fm_o2)
        return baseline_cache[ck]

    scenarios = suite.get("scenarios", {})
    uses_explicit_baseline_map = baseline is not None and (
        overrides.has_explicit_manifest
        or "baseline_ref" in suite
        or bool(overrides.baseline_activated)
    )
    eff_bfiles: dict[str, tuple[str, ...]] = {}
    eff_bact: dict[str, tuple[str, ...]] = {}
    baseline_unique_files: list[str] = []
    baseline_unique_files_set: set[str] = set()
    baseline_unique_routed: list[str] = []
    baseline_unique_routed_set: set[str] = set()
    if baseline is not None:
        for sk, cfg in suite["skills"].items():
            bf = overrides.baseline_files.get(sk, tuple(cfg.get("files", ())))
            eff_bfiles[sk] = bf
            for rel in bf:
                if rel not in baseline_unique_files_set:
                    baseline_unique_files_set.add(rel)
                    baseline_unique_files.append(rel)
        if target_kind == "specialist" and isinstance(scenarios, dict):
            for sk in suite["skills"]:
                if sk in overrides.baseline_activated:
                    ba = overrides.baseline_activated[sk]
                else:
                    sc = scenarios.get(sk)
                    raw_act = sc.get("activated_skill_files") if isinstance(sc, dict) else None
                    ba = tuple(p for p in raw_act if isinstance(p, str)) if isinstance(raw_act, (list, tuple)) else ()
                eff_bact[sk] = ba
                for rel in ba:
                    if rel not in baseline_unique_files_set and rel not in baseline_unique_routed_set:
                        baseline_unique_routed_set.add(rel)
                        baseline_unique_routed.append(rel)

    suite_files_by_skill: dict[str, list[str]] = {}
    if target_kind == "skill":
        for _cfg in suite["skills"].values():
            _sname = _cfg.get("name", "")
            for _f in _cfg.get("files", []):
                if _f not in suite_files_by_skill.setdefault(_sname, []):
                    suite_files_by_skill[_sname].append(_f)

    for sk, cfg in suite["skills"].items():
        skill_name = cfg["name"]
        companions = cfg.get("companion_skills", [])
        bfiles = overrides.baseline_files.get(sk, tuple(cfg.get("baseline_files", ())))
        has_skill_bfiles_override = (
            target_kind == "skill" and baseline is not None and sk in overrides.baseline_files
        )
        skill_bfiles_set = set(bfiles) if has_skill_bfiles_override else None
        for idx, rel in enumerate(cfg["files"]):
            if target_kind == "specialist" and rel in seen_specialist_rels:
                continue
            if target_kind == "specialist":
                seen_specialist_rels.add(rel)

            abs_p = repo / rel
            if not is_regular_worktree_file(repo, rel):
                continue
            new_text = abs_p.read_text(encoding="utf-8")
            is_entry = rel.endswith("SKILL.md") or target_kind == "specialist"
            n_o2, n_cl = tok.count(new_text)
            fm_new, _ = split_frontmatter(new_text) if is_entry else ("", new_text)
            fm_n_o2 = tok.count(fm_new)[0] if is_entry else 0

            fm_old_o2: int | None = None
            o_o2 = o_cl = o_b = o_l = None
            if baseline is not None:
                if target_kind == "specialist" and uses_explicit_baseline_map:
                    stats = read_baseline_stats(rel, is_entry) if rel in baseline_unique_files_set else None
                elif has_skill_bfiles_override:
                    stats = read_baseline_stats(rel, is_entry) if (skill_bfiles_set and rel in skill_bfiles_set) else None
                else:
                    # Legacy unpinned specialist baseline_files map 1:1 by index when present.
                    baseline_rel = (
                        bfiles[idx]
                        if target_kind == "specialist" and not suite.get("baseline_ref") and idx < len(bfiles)
                        else rel
                    )
                    stats = read_baseline_stats(baseline_rel, is_entry)
                if stats is not None:
                    o_o2, o_cl, o_b, o_l, fm_old_o2 = stats

            metric = FileMetric(
                rel_path=rel,
                skill_key=sk,
                is_entrypoint=is_entry,
                new_o2=n_o2,
                new_cl=n_cl,
                new_bytes=len(new_text.encode("utf-8")),
                new_lines=new_text.count("\n"),
                fm_new_o2=fm_n_o2,
                old_o2=o_o2,
                old_cl=o_cl,
                old_bytes=o_b,
                old_lines=o_l,
                fm_old_o2=fm_old_o2,
            )
            metrics.append(metric)
            measured_by_rel.setdefault(rel, metric)

            if target_kind == "specialist":
                hygiene_errors.extend(
                    audit_specialist_text(rel, new_text, forbid, prose_forbid, known_ids=known_spec_ids, repo=repo)
                )
                continue

            # Frontmatter, relative reference links, and companion cross-links on SKILL.md
            if is_entry:
                fm_fields = parse_frontmatter_fields(fm_new)
                actual_name = strip_yaml_quotes(fm_fields.get("name", ""))
                if actual_name != skill_name:
                    hygiene_errors.append(
                        f"{rel}: frontmatter name {actual_name!r} != expected {skill_name!r}"
                    )
                if not strip_yaml_quotes(fm_fields.get("description", "")):
                    hygiene_errors.append(f"{rel}: missing frontmatter description")
                for ref_match in extract_relative_skill_links(new_text):
                    ref_target = abs_p.parent / ref_match
                    if not ref_target.is_file():
                        hygiene_errors.append(f"{rel}: broken reference link `{ref_match}`")
                for comp in companions:
                    if comp not in new_text:
                        cross_link_errors.append(f"{rel}: missing companion link `{comp}`")

            # Portability / forbidden pattern scan
            for line_no, line in enumerate(new_text.splitlines(), 1):
                for pat, desc in forbid:
                    m = pat.search(line)
                    if m:
                        hygiene_errors.append(f"{rel}:{line_no}: matched {desc} ({m.group(0)!r})")

        if has_skill_bfiles_override:
            cur_set = set(cfg["files"])
            for old_rel in bfiles:
                if old_rel in cur_set:
                    continue
                is_old_entry = old_rel.endswith("SKILL.md")
                stats = read_baseline_stats(old_rel, is_old_entry)
                if stats is not None:
                    o_o2, o_cl, o_b, o_l, fm_old_o2 = stats
                    metrics.append(
                        FileMetric(
                            rel_path=f"{old_rel} (REMOVED)",
                            skill_key=sk,
                            is_entrypoint=is_old_entry,
                            new_o2=0,
                            new_cl=0,
                            new_bytes=0,
                            new_lines=0,
                            fm_new_o2=0,
                            old_o2=o_o2,
                            old_cl=o_cl,
                            old_bytes=o_b,
                            old_lines=o_l,
                            fm_old_o2=fm_old_o2,
                        )
                    )

        if target_kind == "skill" and skill_name not in seen_companion_skills:
            seen_companion_skills.add(skill_name)
            hygiene_errors.extend(
                audit_skill_companion_tree(repo, skill_name, suite_files_by_skill.get(skill_name, cfg["files"]), forbid)
            )

    if target_kind == "specialist" and uses_explicit_baseline_map:
        for old_rel in baseline_unique_files:
            if old_rel in seen_specialist_rels:
                continue
            stats = read_baseline_stats(old_rel, True)
            if stats is not None:
                o_o2, o_cl, o_b, o_l, fm_old_o2 = stats
                metrics.append(
                    FileMetric(
                        rel_path=f"{old_rel} (REMOVED)",
                        skill_key="__baseline__",
                        is_entrypoint=True,
                        new_o2=0,
                        new_cl=0,
                        new_bytes=0,
                        new_lines=0,
                        fm_new_o2=0,
                        old_o2=o_o2,
                        old_cl=o_cl,
                        old_bytes=o_b,
                        old_lines=o_l,
                        fm_old_o2=fm_old_o2,
                    )
                )

    if target_kind == "specialist" and isinstance(scenarios, dict):
        script_pat, script_desc = prose_forbid[0]
        for sk, sc in scenarios.items():
            if not isinstance(sc, dict) or "activated_skill_files" not in sc:
                continue
            act_paths = sc["activated_skill_files"]
            if not isinstance(act_paths, (list, tuple)):
                continue
            for rel in act_paths:
                if not isinstance(rel, str) or rel in seen_routed_rels or rel in seen_specialist_rels:
                    continue
                if not is_regular_worktree_file(repo, rel):
                    continue
                abs_p = repo / rel
                seen_routed_rels.add(rel)
                new_text = abs_p.read_text(encoding="utf-8")
                is_entry = rel.endswith("SKILL.md")
                n_o2, n_cl = tok.count(new_text)
                fm_new, _ = split_frontmatter(new_text) if is_entry else ("", new_text)
                fm_n_o2 = tok.count(fm_new)[0] if is_entry else 0
                fm_old_o2 = None
                o_o2 = o_cl = o_b = o_l = None
                if baseline is not None:
                    if not uses_explicit_baseline_map or rel in baseline_unique_routed_set:
                        stats = read_baseline_stats(rel, is_entry)
                        if stats is not None:
                            o_o2, o_cl, o_b, o_l, fm_old_o2 = stats
                metric = FileMetric(
                    rel_path=rel,
                    skill_key=sk,
                    is_entrypoint=is_entry,
                    new_o2=n_o2,
                    new_cl=n_cl,
                    new_bytes=len(new_text.encode("utf-8")),
                    new_lines=new_text.count("\n"),
                    fm_new_o2=fm_n_o2,
                    old_o2=o_o2,
                    old_cl=o_cl,
                    old_bytes=o_b,
                    old_lines=o_l,
                    fm_old_o2=fm_old_o2,
                )
                routed_metrics.append(metric)
                measured_by_rel.setdefault(rel, metric)
                for line_no, line in enumerate(new_text.splitlines(), 1):
                    for pat, desc in forbid:
                        m = pat.search(line)
                        if m:
                            hygiene_errors.append(f"{rel}:{line_no}: matched {desc} ({m.group(0)!r})")
                    for m in script_pat.finditer(line):
                        if not _is_bundled_skill_companion_script(repo, rel, m.group(0)):
                            hygiene_errors.append(f"{rel}:{line_no}: matched {script_desc} ({m.group(0)!r})")
                            break

        if uses_explicit_baseline_map:
            for old_rel in baseline_unique_routed:
                if old_rel in seen_routed_rels or old_rel in seen_specialist_rels:
                    continue
                is_old_entry = old_rel.endswith("SKILL.md")
                stats = read_baseline_stats(old_rel, is_old_entry)
                if stats is not None:
                    o_o2, o_cl, o_b, o_l, fm_old_o2 = stats
                    routed_metrics.append(
                        FileMetric(
                            rel_path=f"{old_rel} (REMOVED)",
                            skill_key="__baseline__",
                            is_entrypoint=is_old_entry,
                            new_o2=0,
                            new_cl=0,
                            new_bytes=0,
                            new_lines=0,
                            fm_new_o2=0,
                            old_o2=o_o2,
                            old_cl=o_cl,
                            old_bytes=o_b,
                            old_lines=o_l,
                            fm_old_o2=fm_old_o2,
                        )
                    )

    def sum_occurrences(
        new_paths: list[str],
        old_paths: list[str] | None = None,
    ) -> dict[str, int | None]:
        occ_n_o2 = occ_n_cl = occ_n_b = occ_o_o2 = occ_o_b = 0
        occ_count = 0
        occ_count_old = 0
        for rel in new_paths:
            m = measured_by_rel.get(rel)
            if m is None:
                continue
            occ_count += 1
            occ_n_o2 += m.new_o2
            occ_n_cl += m.new_cl
            occ_n_b += m.new_bytes
        if baseline is not None:
            for rel in (old_paths if old_paths is not None else new_paths):
                stats = read_baseline_stats(rel, rel.endswith("SKILL.md") or target_kind == "specialist")
                if stats is not None:
                    occ_count_old += 1
                    occ_o_o2 += stats[0]
                    occ_o_b += stats[2]
        return {
            "count": occ_count,
            "count_old": occ_count_old if baseline is not None else None,
            "o200k_new": occ_n_o2,
            "o200k_old": occ_o_o2 if baseline is not None else None,
            "cl100k_new": occ_n_cl,
            "bytes_new": occ_n_b,
            "bytes_old": occ_o_b if baseline is not None else None,
        }

    file_occ_paths: list[str] = []
    file_occ_paths_old: list[str] = []
    routed_occ_paths: list[str] = []
    routed_occ_paths_old: list[str] = []
    for sk, cfg in suite["skills"].items():
        file_occ_paths.extend(cfg.get("files", []))
        if baseline is not None:
            file_occ_paths_old.extend(eff_bfiles.get(sk, ()))
        if target_kind == "specialist" and isinstance(scenarios, dict):
            sc = scenarios.get(sk)
            if isinstance(sc, dict) and isinstance(sc.get("activated_skill_files"), (list, tuple)):
                routed_occ_paths.extend(p for p in sc["activated_skill_files"] if isinstance(p, str))
            if baseline is not None:
                routed_occ_paths_old.extend(eff_bact.get(sk, ()))
    occ_files = sum_occurrences(file_occ_paths, file_occ_paths_old if baseline is not None else None)
    occ_routed = sum_occurrences(routed_occ_paths, routed_occ_paths_old if baseline is not None else None)
    occ_combined = sum_occurrences(
        file_occ_paths + routed_occ_paths,
        (file_occ_paths_old + routed_occ_paths_old) if baseline is not None else None,
    )

    active_metrics_count = sum(1 for m in metrics if not m.rel_path.endswith(" (REMOVED)"))
    active_routed_count = sum(1 for m in routed_metrics if not m.rel_path.endswith(" (REMOVED)"))

    # Print table
    has_base = baseline is not None
    print(f"Tokenizer: {tok.mode}" + (f" | Baseline: {baseline}" if has_base else ""))
    if has_base:
        print(f"{'File':<82} {'Old_o2':>6} {'New_o2':>6} {'%o2':>7} {'New_cl':>6} {'OldB':>7} {'NewB':>7} {'NewL':>5}")
        print("-" * 136)
    else:
        print(f"{'File':<82} {'o200k':>6} {'cl100k':>6} {'Bytes':>7} {'Lines':>5}")
        print("-" * 112)

    tot_n_o2 = tot_n_cl = tot_n_b = tot_n_l = 0
    tot_o_o2 = tot_o_b = 0
    fm_n = fm_o = sk_n = sk_o = ref_n = ref_o = 0

    for m in metrics:
        tot_n_o2 += m.new_o2
        tot_n_cl += m.new_cl
        tot_n_b += m.new_bytes
        tot_n_l += m.new_lines
        if m.is_entrypoint:
            fm_n += m.fm_new_o2
            sk_n += m.new_o2
        else:
            ref_n += m.new_o2

        if has_base:
            if m.old_o2 is not None and m.old_bytes is not None:
                tot_o_o2 += m.old_o2
                tot_o_b += m.old_bytes
                if m.is_entrypoint:
                    fm_o += m.fm_old_o2 or 0
                    sk_o += m.old_o2
                else:
                    ref_o += m.old_o2
                pct = f"{(m.new_o2 - m.old_o2) / m.old_o2 * 100:>6.1f}%"
                print(
                    f"{m.rel_path:<82} {m.old_o2:>6} {m.new_o2:>6} {pct:>7} {m.new_cl:>6} "
                    f"{m.old_bytes:>7} {m.new_bytes:>7} {m.new_lines:>5}"
                )
            else:
                print(
                    f"{m.rel_path:<82} {'NEW':>6} {m.new_o2:>6} {'n/a':>7} {m.new_cl:>6} "
                    f"{'n/a':>7} {m.new_bytes:>7} {m.new_lines:>5}"
                )
        else:
            print(f"{m.rel_path:<82} {m.new_o2:>6} {m.new_cl:>6} {m.new_bytes:>7} {m.new_lines:>5}")

    def fmt_pct(new_v: int, old_v: int) -> str:
        return f"{(new_v - old_v) / old_v * 100:>6.1f}%" if old_v else "   n/a"

    entry_label = (
        "  - Full specialist profiles (includes frontmatter)"
        if target_kind == "specialist"
        else "  - Full SKILL.md (includes frontmatter)"
    )
    if has_base:
        print("-" * 136)
        print(
            f"{f'TOTAL ({active_metrics_count} files)':<82} {tot_o_o2:>6} {tot_n_o2:>6} {fmt_pct(tot_n_o2, tot_o_o2):>7} "
            f"{tot_n_cl:>6} {tot_o_b:>7} {tot_n_b:>7} {tot_n_l:>5}"
        )
        print(f"{'  - Frontmatter (subset of entry; host-dependent)':<82} {fm_o:>6} {fm_n:>6} {fmt_pct(fm_n, fm_o):>7}")
        print(f"{entry_label:<82} {sk_o:>6} {sk_n:>6} {fmt_pct(sk_n, sk_o):>7}")
        print(f"{'  - On-demand references/':<82} {ref_o:>6} {ref_n:>6} {fmt_pct(ref_n, ref_o):>7}")
    else:
        print("-" * 112)
        print(f"{f'TOTAL ({active_metrics_count} files)':<82} {tot_n_o2:>6} {tot_n_cl:>6} {tot_n_b:>7} {tot_n_l:>5}")
        print(f"{'  - Frontmatter (subset of entry; host-dependent)':<82} {fm_n:>6}")
        print(f"{entry_label:<82} {sk_n:>6}")
        print(f"{'  - On-demand references/':<82} {ref_n:>6}")

    rt_n_o2 = rt_n_cl = rt_n_b = rt_n_l = 0
    rt_o_o2 = rt_o_b = 0
    for m in routed_metrics:
        rt_n_o2 += m.new_o2
        rt_n_cl += m.new_cl
        rt_n_b += m.new_bytes
        rt_n_l += m.new_lines
        if has_base and m.old_o2 is not None and m.old_bytes is not None:
            rt_o_o2 += m.old_o2
            rt_o_b += m.old_bytes

    comb_files = active_metrics_count + active_routed_count
    comb_n_o2 = tot_n_o2 + rt_n_o2
    comb_n_cl = tot_n_cl + rt_n_cl
    comb_n_b = tot_n_b + rt_n_b
    comb_n_l = tot_n_l + rt_n_l
    comb_o_o2 = tot_o_o2 + rt_o_o2
    comb_o_b = tot_o_b + rt_o_b

    if routed_metrics:
        print("\nRouted activated_skill_files (unique targets outside `files`):")
        if has_base:
            print(f"{'Routed File':<82} {'Old_o2':>6} {'New_o2':>6} {'%o2':>7} {'New_cl':>6} {'OldB':>7} {'NewB':>7} {'NewL':>5}")
            print("-" * 136)
        else:
            print(f"{'Routed File':<82} {'o200k':>6} {'cl100k':>6} {'Bytes':>7} {'Lines':>5}")
            print("-" * 112)
        for m in routed_metrics:
            if has_base:
                if m.old_o2 is not None and m.old_bytes is not None:
                    pct = f"{(m.new_o2 - m.old_o2) / m.old_o2 * 100:>6.1f}%"
                    print(
                        f"{m.rel_path:<82} {m.old_o2:>6} {m.new_o2:>6} {pct:>7} {m.new_cl:>6} "
                        f"{m.old_bytes:>7} {m.new_bytes:>7} {m.new_lines:>5}"
                    )
                else:
                    print(
                        f"{m.rel_path:<82} {'NEW':>6} {m.new_o2:>6} {'n/a':>7} {m.new_cl:>6} "
                        f"{'n/a':>7} {m.new_bytes:>7} {m.new_lines:>5}"
                    )
            else:
                print(f"{m.rel_path:<82} {m.new_o2:>6} {m.new_cl:>6} {m.new_bytes:>7} {m.new_lines:>5}")
        if has_base:
            print("-" * 136)
            print(
                f"{f'ROUTED UNIQUE ({active_routed_count} files)':<82} {rt_o_o2:>6} {rt_n_o2:>6} {fmt_pct(rt_n_o2, rt_o_o2):>7} "
                f"{rt_n_cl:>6} {rt_o_b:>7} {rt_n_b:>7} {rt_n_l:>5}"
            )
            print(
                f"{f'COMBINED UNIQUE ({comb_files} files)':<82} {comb_o_o2:>6} {comb_n_o2:>6} {fmt_pct(comb_n_o2, comb_o_o2):>7} "
                f"{comb_n_cl:>6} {comb_o_b:>7} {comb_n_b:>7} {comb_n_l:>5}"
            )
        else:
            print("-" * 112)
            print(f"{f'ROUTED UNIQUE ({active_routed_count} files)':<82} {rt_n_o2:>6} {rt_n_cl:>6} {rt_n_b:>7} {rt_n_l:>5}")
            print(f"{f'COMBINED UNIQUE ({comb_files} files)':<82} {comb_n_o2:>6} {comb_n_cl:>6} {comb_n_b:>7} {comb_n_l:>5}")

    if target_kind == "specialist" and (routed_metrics or occ_files["count"] != active_metrics_count):
        print(
            f"\nPER-CASE OCCURRENCES: "
            f"files={occ_files['count']} ({occ_files['bytes_new']} B, {occ_files['o200k_new']} o200k, {occ_files['cl100k_new']} cl100k) | "
            f"routed={occ_routed['count']} ({occ_routed['bytes_new']} B, {occ_routed['o200k_new']} o200k, {occ_routed['cl100k_new']} cl100k) | "
            f"combined={occ_combined['count']} ({occ_combined['bytes_new']} B, {occ_combined['o200k_new']} o200k, {occ_combined['cl100k_new']} cl100k)"
        )

    print("\nHYGIENE_AUDIT:", "PASS (0 issues)" if not hygiene_errors else f"FAIL ({len(hygiene_errors)} issues)")
    for e in hygiene_errors:
        print(f"  - {e}")
    print("CROSS_LINK_AUDIT:", "PASS (all companion links present)" if not cross_link_errors else f"FAIL ({len(cross_link_errors)} issues)")
    for e in cross_link_errors:
        print(f"  - {e}")

    if args.json:
        totals_payload: dict[str, Any] = {
            "files": active_metrics_count,
            "o200k_new": tot_n_o2,
            "o200k_old": tot_o_o2 if has_base else None,
            "cl100k_new": tot_n_cl,
            "bytes_new": tot_n_b,
            "bytes_old": tot_o_b if has_base else None,
            "lines_new": tot_n_l,
            "frontmatter_o200k_new": fm_n,
            "skill_md_o200k_new": sk_n,
            "references_o200k_new": ref_n,
        }
        payload: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "suite": suite.get("name"),
            "tokenizer": tok.mode,
            "baseline": baseline,
            "totals": totals_payload,
            "files": [m.__dict__ for m in metrics],
            "hygiene_errors": hygiene_errors,
            "cross_link_errors": cross_link_errors,
        }
        if target_kind == "specialist":
            totals_payload.update(
                {
                    "routed_files": active_routed_count,
                    "routed_o200k_new": rt_n_o2,
                    "routed_o200k_old": rt_o_o2 if has_base else None,
                    "routed_cl100k_new": rt_n_cl,
                    "routed_bytes_new": rt_n_b,
                    "routed_bytes_old": rt_o_b if has_base else None,
                    "combined_unique_files": comb_files,
                    "combined_unique_o200k_new": comb_n_o2,
                    "combined_unique_o200k_old": comb_o_o2 if has_base else None,
                    "combined_unique_cl100k_new": comb_n_cl,
                    "combined_unique_bytes_new": comb_n_b,
                    "combined_unique_bytes_old": comb_o_b if has_base else None,
                    "occurrences": {
                        "files": occ_files,
                        "routed": occ_routed,
                        "combined": occ_combined,
                    },
                }
            )
            payload["routed_files"] = [m.__dict__ for m in routed_metrics]
        out_p = Path(args.json)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"Wrote JSON report: {out_p}")

    return 1 if (hygiene_errors or cross_link_errors) else 0


def cmd_audit_specialists(args: argparse.Namespace) -> int:
    repo = discover_repo_root(args.repo)
    baseline = resolve_baseline(repo, args.baseline, "--baseline") if args.baseline is not None else None
    spec_dir = (repo / args.dir).resolve()
    if not spec_dir.is_dir():
        print(f"SPECIALISTS_HYGIENE_AUDIT: FAIL (missing directory: {args.dir})")
        return 1

    tok = Tokenizer()
    if tok.mode != "tiktoken":
        print("SPECIALISTS_HYGIENE_AUDIT: FAIL (token cap requires exact tiktoken counts)")
        print(f"  - {tok.init_error}")
        return 1
    forbid = load_forbid_patterns(args.forbid_regex or [], args.forbid_file)
    prose_forbid = [(re.compile(pat), desc) for pat, desc in SPECIALIST_PROSE_PORTABILITY_PATTERNS]

    files = sorted(spec_dir.glob("*.md"))
    active_rels = {str(p.relative_to(repo)) for p in files}
    known_ids = {p.stem for p in files}
    metrics: list[SpecialistMetric] = []
    hygiene_errors: list[str] = []
    sentinel_locations: list[tuple[str, int, str]] = []
    core_bytes = 0

    # A project with no capability manifest can still audit its own partial role catalog.
    manifest = repo / CAPABILITY_SUITE
    if manifest.is_file():
        hygiene_errors.extend(capability_inventory_errors(repo, load_suite(manifest)))

    if not files:
        hygiene_errors.append(f"{args.dir}: no specialist markdown files found")

    for abs_p in files:
        rel = str(abs_p.relative_to(repo))
        raw = abs_p.read_bytes()
        new_text = raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
        if abs_p.stem in CORE_SPECIALIST_IDS:
            core_bytes += len(raw)
            if len(raw) > args.max_core_specialist_bytes:
                hygiene_errors.append(
                    f"{rel}: {len(raw)} B exceeds core specialist file cap ({args.max_core_specialist_bytes} B)"
                )
        for marker in INTENT_GUARD_SENTINEL.finditer(new_text):
            line = new_text.count("\n", 0, marker.start()) + 1
            sentinel_locations.append((rel, line, marker.group()))

        fm_new, body_new = split_frontmatter(new_text)
        fm_fields = parse_frontmatter_fields(fm_new)
        rr_new = strip_yaml_quotes(fm_fields.get("roleReminder", ""))

        n_o2, n_cl = tok.count(new_text)
        fm_n_o2 = tok.count(fm_new)[0] if fm_new else 0
        rr_n_o2 = tok.count(rr_new)[0] if rr_new else 0
        body_n_o2 = tok.count(body_new)[0] if body_new else 0

        o_o2 = o_b = fm_o = rr_o = body_o = None
        if baseline is not None:
            old_text = git_read(repo, baseline, rel)
            if old_text is not None:
                o_o2 = tok.count(old_text)[0]
                o_b = len(old_text.encode("utf-8"))
                fm_old, body_old = split_frontmatter(old_text)
                rr_old = strip_yaml_quotes(parse_frontmatter_fields(fm_old).get("roleReminder", ""))
                fm_o = tok.count(fm_old)[0] if fm_old else 0
                rr_o = tok.count(rr_old)[0] if rr_old else 0
                body_o = tok.count(body_old)[0] if body_old else 0

        metrics.append(
            SpecialistMetric(
                rel_path=rel,
                specialist_id=abs_p.stem,
                new_o2=n_o2,
                new_cl=n_cl,
                new_bytes=len(raw),
                new_lines=new_text.count("\n"),
                fm_new_o2=fm_n_o2,
                rr_new_o2=rr_n_o2,
                body_new_o2=body_n_o2,
                old_o2=o_o2,
                old_bytes=o_b,
                fm_old_o2=fm_o,
                rr_old_o2=rr_o,
                body_old_o2=body_o,
            )
        )

        hygiene_errors.extend(
            audit_specialist_text(rel, new_text, forbid, prose_forbid, known_ids=known_ids)
        )

        # Token budgets
        if args.max_role_reminder_tokens is not None and rr_n_o2 > args.max_role_reminder_tokens:
            hygiene_errors.append(
                f"{rel}: roleReminder ({rr_n_o2} tok) exceeds max roleReminder tokens ({args.max_role_reminder_tokens})"
            )
        if args.max_total_tokens is not None and n_o2 > args.max_total_tokens:
            hygiene_errors.append(
                f"{rel}: total ({n_o2} tok) exceeds max total tokens ({args.max_total_tokens})"
            )

    declared_sentinels = {sentinel for _, _, sentinel in sentinel_locations}
    try:
        handled_sentinels = probe_pi_guard_sentinels(repo, declared_sentinels)
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        hygiene_errors.append(f"Pi guard runtime probe failed (requires Node.js with TypeScript stripping): {exc}")
        handled_sentinels = set()
    for rel, line, sentinel in sentinel_locations:
        if sentinel not in handled_sentinels:
            hygiene_errors.append(
                f"{rel}:{line}: unhandled Pi guard sentinel {sentinel} (no active tool_call handler blocked a source edit)"
            )

    if core_bytes > args.max_core_specialists_total_bytes:
        hygiene_errors.append(
            f"core specialist total: {core_bytes} B exceeds combined cap ({args.max_core_specialists_total_bytes} B)"
        )

    if baseline is not None:
        for old_rel in git_list_dir_md(repo, baseline, args.dir):
            if old_rel in active_rels:
                continue
            old_text = git_read(repo, baseline, old_rel)
            if old_text is None:
                raise BaselineError(f"listed file {old_rel!r} disappeared from baseline {baseline}")
            fm_old, body_old = split_frontmatter(old_text)
            rr_old = strip_yaml_quotes(parse_frontmatter_fields(fm_old).get("roleReminder", ""))
            metrics.append(
                SpecialistMetric(
                    rel_path=f"{old_rel} (REMOVED)",
                    specialist_id=Path(old_rel).stem,
                    new_o2=0,
                    new_cl=0,
                    new_bytes=0,
                    new_lines=0,
                    fm_new_o2=0,
                    rr_new_o2=0,
                    body_new_o2=0,
                    old_o2=tok.count(old_text)[0],
                    old_bytes=len(old_text.encode("utf-8")),
                    fm_old_o2=tok.count(fm_old)[0] if fm_old else 0,
                    rr_old_o2=tok.count(rr_old)[0] if rr_old else 0,
                    body_old_o2=tok.count(body_old)[0] if body_old else 0,
                )
            )

    has_base = baseline is not None
    print(f"Tokenizer: {tok.mode}" + (f" | Baseline: {baseline}" if has_base else ""))
    if has_base:
        print(f"{'Specialist':<42} {'Old_o2':>6} {'New_o2':>6} {'%o2':>7} {'FM':>5} {'RR':>5} {'Body':>6} {'Bytes':>7} {'Lines':>5}")
        print("-" * 97)
    else:
        print(f"{'Specialist':<42} {'o200k':>6} {'cl100k':>6} {'FM':>5} {'RR':>5} {'Body':>6} {'Bytes':>7} {'Lines':>5}")
        print("-" * 89)

    tot_n = tot_cl = tot_b = tot_l = fm_n = rr_n = body_n = 0
    tot_o = tot_o_b = fm_o_tot = rr_o_tot = body_o_tot = 0
    for m in metrics:
        tot_n += m.new_o2
        tot_cl += m.new_cl
        tot_b += m.new_bytes
        tot_l += m.new_lines
        fm_n += m.fm_new_o2
        rr_n += m.rr_new_o2
        body_n += m.body_new_o2
        if has_base:
            if m.old_o2 is not None:
                tot_o += m.old_o2
                tot_o_b += m.old_bytes or 0
                fm_o_tot += m.fm_old_o2 or 0
                rr_o_tot += m.rr_old_o2 or 0
                body_o_tot += m.body_old_o2 or 0
                pct = f"{(m.new_o2 - m.old_o2) / m.old_o2 * 100:>6.1f}%" if m.old_o2 else "   n/a"
                print(
                    f"{m.rel_path:<42} {m.old_o2:>6} {m.new_o2:>6} {pct:>7} "
                    f"{m.fm_new_o2:>5} {m.rr_new_o2:>5} {m.body_new_o2:>6} {m.new_bytes:>7} {m.new_lines:>5}"
                )
            else:
                print(
                    f"{m.rel_path:<42} {'NEW':>6} {m.new_o2:>6} {'n/a':>7} "
                    f"{m.fm_new_o2:>5} {m.rr_new_o2:>5} {m.body_new_o2:>6} {m.new_bytes:>7} {m.new_lines:>5}"
                )
        else:
            print(
                f"{m.rel_path:<42} {m.new_o2:>6} {m.new_cl:>6} "
                f"{m.fm_new_o2:>5} {m.rr_new_o2:>5} {m.body_new_o2:>6} {m.new_bytes:>7} {m.new_lines:>5}"
            )

    def fmt_pct(new_v: int, old_v: int) -> str:
        return f"{(new_v - old_v) / old_v * 100:>6.1f}%" if old_v else "   n/a"

    if has_base:
        print("-" * 97)
        print(
            f"{f'TOTAL ({len(files)} active)':<42} {tot_o:>6} {tot_n:>6} {fmt_pct(tot_n, tot_o):>7} "
            f"{fm_n:>5} {rr_n:>5} {body_n:>6} {tot_b:>7} {tot_l:>5}"
        )
        print(f"{'  - Frontmatter':<42} {fm_o_tot:>6} {fm_n:>6} {fmt_pct(fm_n, fm_o_tot):>7}")
        print(f"{'  - roleReminder (per-turn)':<42} {rr_o_tot:>6} {rr_n:>6} {fmt_pct(rr_n, rr_o_tot):>7}")
        print(f"{'  - Prompt body':<42} {body_o_tot:>6} {body_n:>6} {fmt_pct(body_n, body_o_tot):>7}")
        print(f"{'  - Bytes':<42} {tot_o_b:>6} {tot_b:>6} {fmt_pct(tot_b, tot_o_b):>7}")
    else:
        print("-" * 89)
        print(
            f"{f'TOTAL ({len(files)} files)':<42} {tot_n:>6} {tot_cl:>6} "
            f"{fm_n:>5} {rr_n:>5} {body_n:>6} {tot_b:>7} {tot_l:>5}"
        )

    print(f"Core specialist bytes: {core_bytes}/{args.max_core_specialists_total_bytes} B "
          f"({args.max_core_specialist_bytes} B per file cap)")
    print(f"Pi guard sentinel parity: {len(declared_sentinels & handled_sentinels)}/{len(declared_sentinels)} handled")
    print(
        "\nSPECIALISTS_HYGIENE_AUDIT:",
        "PASS (0 issues)" if not hygiene_errors else f"FAIL ({len(hygiene_errors)} issues)",
    )
    for e in hygiene_errors:
        print(f"  - {e}")

    if args.json:
        payload = {
            "schema_version": SCHEMA_VERSION,
            "dir": args.dir,
            "tokenizer": tok.mode,
            "baseline": baseline,
            "totals": {
                "files": len(files),
                "o200k_new": tot_n,
                "o200k_old": tot_o if has_base else None,
                "cl100k_new": tot_cl,
                "bytes_new": tot_b,
                "bytes_old": tot_o_b if has_base else None,
                "lines_new": tot_l,
                "frontmatter_o200k_new": fm_n,
                "frontmatter_o200k_old": fm_o_tot if has_base else None,
                "role_reminder_o200k_new": rr_n,
                "role_reminder_o200k_old": rr_o_tot if has_base else None,
                "body_o200k_new": body_n,
                "body_o200k_old": body_o_tot if has_base else None,
            },
            "files": [m.__dict__ for m in metrics],
            "hygiene_errors": hygiene_errors,
        }
        out_p = Path(args.json)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"Wrote JSON report: {out_p}")

    return 1 if hygiene_errors else 0


def cmd_report(args: argparse.Namespace) -> int:
    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    lines: list[str] = [f"# Skill Benchmark Report ({data.get('suite', 'unknown')})", ""]

    exp_a = data.get("experiment_a")
    if exp_a and exp_a.get("grades"):
        models = exp_a.get("models", [])
        lines.append("## Experiment A — Zero-Skill Shorthand Recall")
        lines.append("")
        hdr = "| Shorthand | " + " | ".join(models) + " | Note |"
        sep = "| --- | " + " | ".join([":---:"] * len(models)) + " | --- |"
        lines.extend([hdr, sep])
        pass_counts = {m: 0 for m in models}
        for g in exp_a["grades"]:
            scores = g.get("scores", {})
            for m in models:
                if scores.get(m) == "PASS":
                    pass_counts[m] += 1
            row = f"| `{g['id']}` | " + " | ".join(scores.get(m, "-") for m in models) + f" | {g.get('note', '')} |"
            lines.append(row)
        total = len(exp_a["grades"])
        summary = ", ".join(f"`{m}`: **{pass_counts[m]}/{total}**" for m in models)
        lines.extend(["", f"**Recall PASS totals**: {summary}", ""])

    exp_b = data.get("experiment_b")
    if exp_b and exp_b.get("unblinded_grades"):
        arms = exp_b.get("arms", [])
        unblinded = exp_b["unblinded_grades"]
        lines.append("## Experiment B — Blinded Behavioral Compliance")
        lines.append("")
        hdr = "| Arm | Total PASS | PARTIAL | FAIL | " + " | ".join(unblinded.keys()) + " |"
        sep = "| --- | :---: | :---: | :---: | " + " | ".join([":---:"] * len(unblinded)) + " |"
        lines.extend([hdr, sep])
        for arm in arms:
            p = pt = fl = tot = 0
            per_sk: list[str] = []
            for sk, arm_map in unblinded.items():
                checks = arm_map.get(arm, [])
                sp = sum(1 for c in checks if c["status"] == "PASS")
                spt = sum(1 for c in checks if c["status"] == "PARTIAL")
                sfl = sum(1 for c in checks if c["status"] == "FAIL")
                p += sp; pt += spt; fl += sfl; tot += len(checks)
                per_sk.append(f"{sp}/{len(checks)}")
            lines.append(f"| `{arm}` | **{p}/{tot}** | {pt} | {fl} | " + " | ".join(per_sk) + " |")
        lines.append("")

        misses: list[str] = []
        for sk, arm_map in unblinded.items():
            for arm in arms:
                for c in arm_map.get(arm, []):
                    if c["status"] != "PASS":
                        misses.append(f"- `{sk}` / `{arm}` / `{c['criterion']}` (**{c['status']}**): {c['evidence']}")
        if misses:
            lines.append("### Non-PASS Diagnostics")
            lines.append("")
            lines.extend(misses)
            lines.append("")

    md = "\n".join(lines)
    if args.output:
        out_p = Path(args.output)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(md, encoding="utf-8")
        print(f"Wrote Markdown report: {out_p}")
    else:
        print(md)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Empirical benchmark CLI for Grimoire skills.")
    sub = p.add_subparsers(dest="cmd", required=True)

    pa = sub.add_parser("audit", help="Measure token budgets, portability hygiene, and cross-link integrity.")
    pa.add_argument("--suite", required=True, help="Path to suite JSON file.")
    pa.add_argument("--repo", default=None, help="Repository root (default: auto-detected git root).")
    pa.add_argument("--baseline", default=None, help="Git ref to diff token counts against (e.g. HEAD or a commit SHA).")
    pa.add_argument("--baseline-manifest", default=None, help="Optional comparison manifest JSON tying historical rosters/activations to one resolved SHA.")
    pa.add_argument("--forbid-regex", action="append", default=[], help="Additional forbidden regex pattern (repeatable).")
    pa.add_argument("--forbid-file", default=None, help="Optional newline-delimited file of forbidden regex patterns.")
    pa.add_argument("--json", default=None, help="Optional path to emit structured JSON audit output.")
    pa.set_defaults(func=cmd_audit)

    ps = sub.add_parser(
        "audit-specialists",
        help="Measure token budgets and enforce portability/hygiene checks across specialists/*.md.",
    )
    ps.add_argument("--dir", default="specialists", help="Specialists directory relative to repo root (default: specialists).")
    ps.add_argument("--repo", default=None, help="Repository root (default: auto-detected git root).")
    ps.add_argument("--baseline", default=None, help="Git ref to diff token counts against (e.g. HEAD or a commit SHA).")
    ps.add_argument("--forbid-regex", action="append", default=[], help="Additional forbidden regex pattern (repeatable).")
    ps.add_argument("--forbid-file", default=None, help="Optional newline-delimited file of forbidden regex patterns.")
    ps.add_argument("--max-role-reminder-tokens", type=int, default=80, help="o200k token cap per specialist roleReminder (default: %(default)s).")
    ps.add_argument("--max-core-specialist-bytes", type=int, default=4200, help="Byte cap per core specialist file (default: %(default)s).")
    ps.add_argument("--max-core-specialists-total-bytes", type=int, default=23000, help="Combined byte cap for core specialist files (default: %(default)s).")
    ps.add_argument("--max-total-tokens", type=int, default=None, help="Optional o200k token cap per specialist file.")
    ps.add_argument("--json", default=None, help="Optional path to emit structured JSON audit output.")
    ps.set_defaults(func=cmd_audit_specialists)

    pv = sub.add_parser("validate-suite", help="Validate a benchmark suite JSON file.")
    pv.add_argument("--suite", required=True, help="Path to suite JSON file.")
    pv.add_argument("--repo", default=None, help="Repository root (default: auto-detected git root).")
    pv.add_argument("--baseline-manifest", default=None, help="Optional comparison manifest JSON to validate alongside the suite.")
    pv.set_defaults(func=cmd_validate_suite)

    pr = sub.add_parser("report", help="Render Markdown summary tables from an eval_workflow.py JSON result.")
    pr.add_argument("--input", required=True, help="Path to eval result JSON file.")
    pr.add_argument("--output", default=None, help="Optional Markdown output path (default: stdout).")
    pr.set_defaults(func=cmd_report)

    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        return args.func(args)
    except BaselineError as exc:
        print(f"BASELINE_AUDIT: FAIL ({exc})", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
