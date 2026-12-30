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
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import patch

_TOOLS_DIR = Path(__file__).resolve().parents[1]
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from _common import discover_repo_root as _discover_repo_root, load_strict_json  # noqa: E402

SCHEMA_VERSION = 1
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


def git_read(repo: Path, ref: str, rel_path: str) -> str | None:
    proc = baseline_git(repo, "cat-file", "blob", f"{ref}:{rel_path}")
    if proc.returncode == 0:
        return proc.stdout

    # Only a successful tree lookup with no entry makes this a new file.
    entry = baseline_git(repo, "ls-tree", "--full-tree", ref, "--", f":(literal){rel_path}")
    if entry.returncode != 0:
        raise BaselineError(f"cannot inspect {rel_path!r} at {ref}: {entry.stderr.strip()}")
    if not entry.stdout:
        return None
    raise BaselineError(f"cannot read {rel_path!r} at {ref}: {proc.stderr.strip()}")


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
        return []
    return []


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

    return errors


def activated_skill_errors(repo: Path, paths: object, label: str) -> list[str]:
    """Validate an explicitly ordered activation, without discovering extra prompt inputs."""
    if not isinstance(paths, (list, tuple)) or not paths:
        return [f"{label}: activated_skill_files must be a non-empty ordered list"]
    seen, entries, errors = set(), set(), []
    for rel in paths:
        match = ACTIVATED_SKILL_FILE.fullmatch(rel) if isinstance(rel, str) else None
        if not match or not (repo / rel).resolve().is_relative_to(repo) or not (repo / rel).is_file():
            errors.append(f"{label}: invalid or missing activated skill file {rel!r}")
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
    for key, cfg in skills.items():
        files = cfg.get("files", [])
        if not files:
            errors.append(f"skill '{key}': missing 'files'")
        elif target_kind == "skill" and not files[0].endswith("SKILL.md"):
            errors.append(f"skill '{key}': first file must be SKILL.md")
        elif target_kind == "specialist" and any(not f.endswith(".md") for f in files):
            errors.append(f"skill '{key}': specialist files must end with .md")
        for rel in files:
            if not (repo / rel).is_file():
                errors.append(f"skill '{key}': missing file {rel}")
        if "baseline_files" in cfg:
            bfiles = cfg.get("baseline_files")
            if not isinstance(bfiles, list) or not bfiles or any(not isinstance(f, str) or not f.endswith(".md") for f in bfiles):
                errors.append(f"skill '{key}': baseline_files must be a non-empty list of .md paths")

    seen_shorthands: set[str] = set()
    for item in suite.get("shorthands", []):
        sid = item.get("id", "")
        if not sid or sid in seen_shorthands:
            errors.append(f"duplicate or empty shorthand id: {sid!r}")
        seen_shorthands.add(sid)
        if not item.get("question") or not item.get("gold"):
            errors.append(f"shorthand '{sid}' missing question or gold")

    scenarios = suite.get("scenarios", {})
    for sk, sc in scenarios.items():
        if sk not in skills:
            errors.append(f"scenario '{sk}' not declared in 'skills'")
        if not sc.get("prompt"):
            errors.append(f"scenario '{sk}' missing prompt")
        if "activated_skill_files" in sc:
            if target_kind != "specialist":
                errors.append(f"scenario '{sk}': activated_skill_files require a specialist suite")
            errors.extend(activated_skill_errors(repo, sc["activated_skill_files"], sk))
        rubric = sc.get("rubric", [])
        if not rubric:
            errors.append(f"scenario '{sk}' has empty rubric")
        seen_cids: set[str] = set()
        for r in rubric:
            cid = r.get("id", "")
            if not cid or cid in seen_cids or not r.get("description"):
                errors.append(f"scenario '{sk}': invalid or duplicate rubric item {cid!r}")
            seen_cids.add(cid)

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
    suite = load_suite(Path(args.suite).resolve())
    baseline = None
    if args.baseline is not None:
        baseline = resolve_baseline(repo, args.baseline, "--baseline")
        if "baseline_ref" in suite:
            pinned = resolve_baseline(repo, suite["baseline_ref"], "suite baseline_ref")
            if baseline != pinned:
                raise BaselineError(f"--baseline resolves to {baseline}, but suite baseline_ref requires {pinned}")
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
        if Path(args.suite).name == CAPABILITY_SUITE.name else []
    )
    cross_link_errors: list[str] = []
    seen_specialist_rels: set[str] = set()
    seen_routed_rels: set[str] = set()
    seen_companion_skills: set[str] = set()
    measured_by_rel: dict[str, FileMetric] = {}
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
        bfiles = cfg.get("baseline_files", [])
        for idx, rel in enumerate(cfg["files"]):
            if target_kind == "specialist" and rel in seen_specialist_rels:
                continue
            if target_kind == "specialist":
                seen_specialist_rels.add(rel)

            abs_p = repo / rel
            if not abs_p.is_file():
                hygiene_errors.append(f"Missing file: {rel}")
                continue
            new_text = abs_p.read_text(encoding="utf-8")
            is_entry = rel.endswith("SKILL.md") or target_kind == "specialist"
            n_o2, n_cl = tok.count(new_text)
            fm_new, _ = split_frontmatter(new_text) if is_entry else ("", new_text)
            fm_n_o2 = tok.count(fm_new)[0] if is_entry else 0

            # Pinned workflow baseline_files describe whole scenario rosters, not 1:1 profiles.
            baseline_rel = (bfiles[idx] if target_kind == "specialist" and not suite.get("baseline_ref")
                            and idx < len(bfiles) else rel)
            fm_old_o2: int | None = None
            o_o2 = o_cl = o_b = o_l = None
            if baseline is not None:
                old_text = git_read(repo, baseline, baseline_rel)
                if old_text is not None:
                    o_o2, o_cl = tok.count(old_text)
                    o_b = len(old_text.encode("utf-8"))
                    o_l = old_text.count("\n")
                    if is_entry:
                        fm_old, _ = split_frontmatter(old_text)
                        fm_old_o2 = tok.count(fm_old)[0]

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

        if target_kind == "skill" and skill_name not in seen_companion_skills:
            seen_companion_skills.add(skill_name)
            hygiene_errors.extend(
                audit_skill_companion_tree(repo, skill_name, suite_files_by_skill.get(skill_name, cfg["files"]), forbid)
            )

    scenarios = suite.get("scenarios", {})
    if target_kind == "specialist" and isinstance(scenarios, dict):
        for sk, sc in scenarios.items():
            if not isinstance(sc, dict) or "activated_skill_files" not in sc:
                continue
            act_paths = sc["activated_skill_files"]
            hygiene_errors.extend(activated_skill_errors(repo, act_paths, sk))
            if not isinstance(act_paths, (list, tuple)):
                continue
            for rel in act_paths:
                if not isinstance(rel, str) or rel in seen_routed_rels or rel in seen_specialist_rels:
                    continue
                abs_p = repo / rel
                if not abs_p.is_file():
                    continue
                seen_routed_rels.add(rel)
                new_text = abs_p.read_text(encoding="utf-8")
                is_entry = rel.endswith("SKILL.md")
                n_o2, n_cl = tok.count(new_text)
                fm_new, _ = split_frontmatter(new_text) if is_entry else ("", new_text)
                fm_n_o2 = tok.count(fm_new)[0] if is_entry else 0
                fm_old_o2 = None
                o_o2 = o_cl = o_b = o_l = None
                if baseline is not None:
                    old_text = git_read(repo, baseline, rel)
                    if old_text is not None:
                        o_o2, o_cl = tok.count(old_text)
                        o_b = len(old_text.encode("utf-8"))
                        o_l = old_text.count("\n")
                        if is_entry:
                            fm_old, _ = split_frontmatter(old_text)
                            fm_old_o2 = tok.count(fm_old)[0]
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

    def sum_occurrences(paths_list: list[str]) -> dict[str, int | None]:
        occ_n_o2 = occ_n_cl = occ_n_b = occ_o_o2 = occ_o_b = 0
        occ_count = 0
        for rel in paths_list:
            m = measured_by_rel.get(rel)
            if m is None:
                continue
            occ_count += 1
            occ_n_o2 += m.new_o2
            occ_n_cl += m.new_cl
            occ_n_b += m.new_bytes
            if baseline is not None and m.old_o2 is not None and m.old_bytes is not None:
                occ_o_o2 += m.old_o2
                occ_o_b += m.old_bytes
        return {
            "count": occ_count,
            "o200k_new": occ_n_o2,
            "o200k_old": occ_o_o2 if baseline is not None else None,
            "cl100k_new": occ_n_cl,
            "bytes_new": occ_n_b,
            "bytes_old": occ_o_b if baseline is not None else None,
        }

    file_occ_paths: list[str] = []
    routed_occ_paths: list[str] = []
    for sk, cfg in suite["skills"].items():
        file_occ_paths.extend(cfg.get("files", []))
        if target_kind == "specialist" and isinstance(scenarios, dict):
            sc = scenarios.get(sk)
            if isinstance(sc, dict) and isinstance(sc.get("activated_skill_files"), (list, tuple)):
                routed_occ_paths.extend(p for p in sc["activated_skill_files"] if isinstance(p, str))
    occ_files = sum_occurrences(file_occ_paths)
    occ_routed = sum_occurrences(routed_occ_paths)
    occ_combined = sum_occurrences(file_occ_paths + routed_occ_paths)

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
            f"{f'TOTAL ({len(metrics)} files)':<82} {tot_o_o2:>6} {tot_n_o2:>6} {fmt_pct(tot_n_o2, tot_o_o2):>7} "
            f"{tot_n_cl:>6} {tot_o_b:>7} {tot_n_b:>7} {tot_n_l:>5}"
        )
        print(f"{'  - Frontmatter (subset of entry; host-dependent)':<82} {fm_o:>6} {fm_n:>6} {fmt_pct(fm_n, fm_o):>7}")
        print(f"{entry_label:<82} {sk_o:>6} {sk_n:>6} {fmt_pct(sk_n, sk_o):>7}")
        print(f"{'  - On-demand references/':<82} {ref_o:>6} {ref_n:>6} {fmt_pct(ref_n, ref_o):>7}")
    else:
        print("-" * 112)
        print(f"{f'TOTAL ({len(metrics)} files)':<82} {tot_n_o2:>6} {tot_n_cl:>6} {tot_n_b:>7} {tot_n_l:>5}")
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

    comb_files = len(metrics) + len(routed_metrics)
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
                f"{f'ROUTED UNIQUE ({len(routed_metrics)} files)':<82} {rt_o_o2:>6} {rt_n_o2:>6} {fmt_pct(rt_n_o2, rt_o_o2):>7} "
                f"{rt_n_cl:>6} {rt_o_b:>7} {rt_n_b:>7} {rt_n_l:>5}"
            )
            print(
                f"{f'COMBINED UNIQUE ({comb_files} files)':<82} {comb_o_o2:>6} {comb_n_o2:>6} {fmt_pct(comb_n_o2, comb_o_o2):>7} "
                f"{comb_n_cl:>6} {comb_o_b:>7} {comb_n_b:>7} {comb_n_l:>5}"
            )
        else:
            print("-" * 112)
            print(f"{f'ROUTED UNIQUE ({len(routed_metrics)} files)':<82} {rt_n_o2:>6} {rt_n_cl:>6} {rt_n_b:>7} {rt_n_l:>5}")
            print(f"{f'COMBINED UNIQUE ({comb_files} files)':<82} {comb_n_o2:>6} {comb_n_cl:>6} {comb_n_b:>7} {comb_n_l:>5}")

    if target_kind == "specialist" and (routed_metrics or occ_files["count"] != len(metrics)):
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
            "files": len(metrics),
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
                    "routed_files": len(routed_metrics),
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
