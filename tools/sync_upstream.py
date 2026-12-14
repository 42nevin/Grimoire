#!/usr/bin/env python3
"""Fail-closed read-only upstream sparse mirror & triage lock for Grimoire.

Tracks upstream repository subtrees (such as `pstack/` from
`https://github.com/cursor/plugins.git` and `.github/` from
`https://github.com/vczh-libraries/GacUI.git`) under `upstreams/<upstream-id>/`—strictly
outside `skills/` so `meta_skill` (`ms`) never indexes raw upstream prompts:

  1. Sparse blobless fetch (`git init` + `git fetch --filter=blob:none --depth 1`
     + `git sparse-checkout set ...`) pulling only text instruction artifacts
     while excluding noisy/binary prefixes and media extensions.
  2. Untrusted-text security hygiene scan rejecting symlinks, non-regular files,
     NUL/control bytes, Trojan-Source bidi overrides, and invisible Unicode tag
     smuggling before any file touches the checkout.
  3. Cryptographic read-only manifest (`lock.json`) with per-file SHA-256,
     aggregate Merkle `tree_sha256`, and `0444` read-only file permissions on disk.
  4. Unit-level triage & drift gate (`mapping.json`) covering every upstream
     skill, principle, playbook, agent, prompt, guideline, job, learning ledger,
     guide, and helper with `reviewed_sha256` tracking so upstream changes after
     `--bump` fail closed until explicitly reviewed.

Usage:
  python3 tools/sync_upstream.py --bump [--upstream cursor-plugins|gacui] [--ref REF] [--allow-untriaged]
  python3 tools/sync_upstream.py sync [--upstream ID] [--ref REF] [--source-url URL] [--dry-run]
  python3 tools/sync_upstream.py verify [--repo REPO] [--upstream ID]
  python3 tools/sync_upstream.py report [--repo REPO] [--upstream ID] [--output PATH]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

LOCK_SCHEMA_VERSION = 1
MAPPING_SCHEMA_VERSION = 1
DEFAULT_UPSTREAM_ID = "cursor-plugins"
DEFAULT_SOURCE_URL = "https://github.com/cursor/plugins.git"
DEFAULT_TRACKED_REF = "main"
DEFAULT_SPARSE_ROOTS = ("pstack",)
DEFAULT_EXCLUDE_PREFIXES = (
    "pstack/assets/",
    "pstack/automations/",
    "pstack/docs/guide/images/",
    "pstack/skills/statechart/scripts/test/",
)
GACUI_SOURCE_URL = "https://github.com/vczh-libraries/GacUI.git"
GACUI_TRACKED_REF = "master"
GACUI_SPARSE_ROOTS = (".github",)
GACUI_EXCLUDE_PREFIXES = (
    ".github/TaskLogs/",
)
DEFAULT_EXCLUDE_EXTENSIONS = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".pdf",
    ".mp4",
    ".mov",
    ".woff",
    ".woff2",
    ".ttf",
    ".zip",
    ".tar",
    ".gz",
)
HEX_SHA1_RE = re.compile(r"^[0-9a-f]{40}$")
HEX_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
UPSTREAM_ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
GITHUB_TREE_URL_RE = re.compile(
    r"^https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/tree/([^/]+)/(.+?)/?$"
)

ALLOWED_DISPOSITIONS = {
    "covered_by",          # Already fully satisfied or superseded by existing Grimoire skill(s)
    "distilled_into",      # Upstream delta already distilled into existing Grimoire skill(s)
    "distill_pending",     # Queued to distill specific high-signal clauses into existing Grimoire skill(s)
    "planned_new_skill",   # Queued to become (or merge into) a new Grimoire micro-leaf / skill
    "reference_only",      # Tracked as optional domain/router reference; no standalone Grimoire leaf needed
    "excluded",            # Explicitly rejected (host-coupled, Tier-2 gate violation, or cold-recalled prose)
}
ALLOWED_PRIORITIES = {"P0", "P1", "P2", "P3", "none"}
REPORT_KIND_TITLES: tuple[tuple[str, str], ...] = (
    ("skill", "Operational Skills"),
    ("principle", "Engineering Principles"),
    ("playbook", "Task Playbooks"),
    ("agent", "Subagents"),
    ("instruction", "Root Instructions"),
    ("prompt", "Workflow Prompts"),
    ("guideline", "Engineering & Execution Guidelines"),
    ("job", "Verification Jobs & SOPs"),
    ("learning", "Frequency-Ranked Learning Ledgers"),
    ("guide", "Coding-Agent & Harness Guides"),
    ("helper", "Build & Execution Wrapper Helpers"),
)
ALLOWED_UNIT_KINDS = {kind for kind, _ in REPORT_KIND_TITLES}


@dataclass(frozen=True)
class UpstreamPreset:
    upstream_id: str
    source_url: str
    tracked_ref: str
    sparse_roots: tuple[str, ...]
    exclude_prefixes: tuple[str, ...]
    exclude_extensions: tuple[str, ...] = DEFAULT_EXCLUDE_EXTENSIONS


UPSTREAM_PRESETS: dict[str, UpstreamPreset] = {
    "cursor-plugins": UpstreamPreset(
        upstream_id="cursor-plugins",
        source_url=DEFAULT_SOURCE_URL,
        tracked_ref=DEFAULT_TRACKED_REF,
        sparse_roots=DEFAULT_SPARSE_ROOTS,
        exclude_prefixes=DEFAULT_EXCLUDE_PREFIXES,
    ),
    "gacui": UpstreamPreset(
        upstream_id="gacui",
        source_url=GACUI_SOURCE_URL,
        tracked_ref=GACUI_TRACKED_REF,
        sparse_roots=GACUI_SPARSE_ROOTS,
        exclude_prefixes=GACUI_EXCLUDE_PREFIXES,
    ),
}


class UpstreamError(Exception):
    """Fail-closed upstream sync or verification error."""


def parse_github_tree_url(url: str) -> tuple[str, str, str] | None:
    """Parse `https://github.com/<owner>/<repo>/tree/<ref>/<subpath>` into `(clone_url, ref, subpath)`."""
    m = GITHUB_TREE_URL_RE.fullmatch(url.strip())
    if not m:
        return None
    owner_repo, ref, subpath = m.group(1), m.group(2), m.group(3)
    validate_rel_posix_path(subpath)
    return f"https://github.com/{owner_repo}.git", ref, subpath


def infer_upstream_id_from_url(source_url: str) -> str | None:
    normalized = source_url.rstrip("/")
    if not normalized.endswith(".git") and normalized.startswith("https://github.com/"):
        normalized_git = normalized + ".git"
    else:
        normalized_git = normalized
    for uid, preset in UPSTREAM_PRESETS.items():
        if preset.source_url.lower() in (normalized.lower(), normalized_git.lower()):
            return uid
    return None


if __package__:
    from tools._common import (
        discover_repo_root as _discover_repo_root,
        reject_json_constant,
        strict_json,
        unique_json_object,
    )
else:
    from _common import (  # type: ignore[no-redef]
        discover_repo_root as _discover_repo_root,
        reject_json_constant,
        strict_json,
        unique_json_object,
    )


def load_strict_json(path: Path) -> dict[str, Any]:
    with open_regular_ro(path) as f:
        raw = f.read().decode("utf-8")
    data = strict_json(raw)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected top-level JSON object")
    return data


def discover_repo_root(explicit: str | None) -> Path:
    return _discover_repo_root(explicit, anchor=__file__)


@contextmanager
def open_regular_ro(path: Path):
    if not hasattr(os, "O_NOFOLLOW"):
        raise UpstreamError("platform does not support O_NOFOLLOW safe file access")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise UpstreamError(f"cannot safely open regular file {path}: {exc}") from exc
    with os.fdopen(fd, "rb") as handle:
        st = os.fstat(handle.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise UpstreamError(f"expected regular file, got non-regular mode at {path}")
        yield handle


def validate_rel_posix_path(rel: str) -> None:
    if not isinstance(rel, str) or not rel or "\0" in rel or rel.startswith("/") or "\\" in rel:
        raise UpstreamError(f"invalid relative path {rel!r}")
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise UpstreamError(f"unsafe relative path traversal {rel!r}")


def has_excluded_extension(rel: str, exclude_extensions: tuple[str, ...] | list[str]) -> bool:
    lower = rel.lower()
    return any(lower.endswith(ext.lower()) for ext in exclude_extensions)


def is_forbidden_unicode(cp: int, *, at_start: bool) -> str | None:
    if 0x202A <= cp <= 0x202E or 0x2066 <= cp <= 0x2069 or cp in (0x061C, 0x200E, 0x200F):
        return f"Trojan-Source bidirectional control U+{cp:04X}"
    if 0xE0000 <= cp <= 0xE007F or 0xE0100 <= cp <= 0xE01EF:
        return f"invisible Unicode tag/variation smuggling character U+{cp:04X}"
    if cp in (0x200B, 0x200C, 0x2060):
        return f"zero-width invisible mark U+{cp:04X}"
    if cp == 0xFEFF and not at_start:
        return "mid-file zero-width no-break space U+FEFF"
    if cp < 32 and cp not in (9, 10, 13):
        return f"disallowed ASCII control byte 0x{cp:02X}"
    if cp == 0x7F:
        return "disallowed ASCII DEL 0x7F"
    return None


def scan_untrusted_bytes(rel: str, data: bytes) -> None:
    """Reject binary payloads, NULs, bidi overrides, and invisible prompt-injection tags."""
    if b"\x00" in data:
        raise UpstreamError(f"{rel}: binary NUL byte detected")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise UpstreamError(f"{rel}: non-UTF-8 file rejected ({exc})") from exc

    line_no = 1
    for idx, ch in enumerate(text):
        if ch == "\n":
            line_no += 1
            continue
        reason = is_forbidden_unicode(ord(ch), at_start=(idx == 0))
        if reason is not None:
            raise UpstreamError(f"{rel}:{line_no}: untrusted text hygiene failure ({reason})")


def compute_tree_sha256(files_manifest: dict[str, dict[str, Any]]) -> str:
    h = hashlib.sha256()
    for rel in sorted(files_manifest):
        meta = files_manifest[rel]
        h.update(f"{rel}\0{meta['bytes']}\0{meta['sha256']}\n".encode("utf-8"))
    return h.hexdigest()


@dataclass(frozen=True)
class UpstreamUnit:
    unit_id: str
    kind: str
    rel_path: str
    sha256: str


def discover_trackable_units(files_manifest: dict[str, dict[str, Any]]) -> dict[str, UpstreamUnit]:
    """Identify every discrete trackable instruction unit in `pstack/` or `.github/` mirrors."""
    units: dict[str, UpstreamUnit] = {}

    def register(kind: str, name: str, rel: str, sha: str) -> None:
        uid = f"{kind}:{name}"
        units[uid] = UpstreamUnit(unit_id=uid, kind=kind, rel_path=rel, sha256=sha)

    for rel in sorted(files_manifest):
        sha = str(files_manifest[rel]["sha256"])

        # --- cursor-plugins / pstack patterns ---
        m_skill = re.fullmatch(r"pstack/skills/([A-Za-z0-9_.-]+)/SKILL\.md", rel)
        if m_skill:
            name = m_skill.group(1)
            kind = "principle" if name.startswith("principle-") else "skill"
            register(kind, name, rel, sha)
            continue

        m_pb = re.fullmatch(r"pstack/skills/poteto-mode/playbooks/([A-Za-z0-9_.-]+)\.md", rel)
        if m_pb:
            name = m_pb.group(1)
            if name.lower() != "readme":
                register("playbook", name, rel, sha)
            continue

        m_alt_pb = re.fullmatch(r"pstack/playbooks/([A-Za-z0-9_.-]+)\.md", rel)
        if m_alt_pb:
            name = m_alt_pb.group(1)
            if name.lower() != "readme":
                register("playbook", name, rel, sha)
            continue

        m_agent = re.fullmatch(r"pstack/agents/([A-Za-z0-9_.-]+)\.md", rel)
        if m_agent:
            name = m_agent.group(1)
            if name.lower() != "readme":
                register("agent", name, rel, sha)
            continue

        # --- .github agent-harness patterns (GacUI & standard .github layouts) ---
        m_gh_root = re.fullmatch(r"\.github/(copilot-instructions|AGENTS|CLAUDE)\.md", rel)
        if m_gh_root:
            register("instruction", m_gh_root.group(1), rel, sha)
            continue

        m_gh_skill = re.fullmatch(r"\.github/skills/([A-Za-z0-9_.-]+)/SKILL\.md", rel)
        if m_gh_skill:
            name = m_gh_skill.group(1)
            kind = "principle" if name.startswith("principle-") else "skill"
            register(kind, name, rel, sha)
            continue

        m_gh_agent = re.fullmatch(r"\.github/agents/([A-Za-z0-9_.-]+?)(?:\.agent)?\.md", rel)
        if m_gh_agent:
            name = m_gh_agent.group(1)
            if name.lower() != "readme":
                register("agent", name, rel, sha)
            continue

        m_gh_instr = re.fullmatch(r"\.github/instructions/([A-Za-z0-9_.-]+?)(?:\.instructions)?\.md", rel)
        if m_gh_instr:
            name = m_gh_instr.group(1)
            if name.lower() != "readme":
                register("instruction", name, rel, sha)
            continue

        m_gh_prompt = re.fullmatch(r"\.github/prompts/([A-Za-z0-9_.-]+?)(?:\.prompt)?\.md", rel)
        if m_gh_prompt:
            name = m_gh_prompt.group(1)
            if name.lower() != "readme":
                register("prompt", name, rel, sha)
            continue

        m_gh_guide = re.fullmatch(r"\.github/Guidelines/([A-Za-z0-9_.-]+)\.md", rel)
        if m_gh_guide:
            name = m_gh_guide.group(1)
            if name.lower() != "readme":
                register("guideline", name, rel, sha)
            continue

        m_gh_job = re.fullmatch(r"\.github/Jobs/([A-Za-z0-9_.-]+?)(?:\.prompt)?\.md", rel)
        if m_gh_job:
            name = m_gh_job.group(1)
            if name.lower() != "readme":
                register("job", name, rel, sha)
            continue

        m_gh_learning = re.fullmatch(r"\.github/Learning/([A-Za-z0-9_.-]+)\.md", rel)
        if m_gh_learning:
            register("learning", m_gh_learning.group(1), rel, sha)
            continue

        if rel == ".github/KnowledgeBase/Learning.md":
            register("learning", "KnowledgeBase_Learning", rel, sha)
            continue

        if rel == ".github/KnowledgeBase/Index.md":
            register("guide", "KnowledgeBase_Index", rel, sha)
            continue

        m_ca_manual = re.fullmatch(r"\.github/KnowledgeBase/manual/coding-agent/([A-Za-z0-9_./-]+)\.md", rel)
        if m_ca_manual:
            slug = m_ca_manual.group(1).replace("/", "-")
            register("guide", f"coding-agent-{slug}", rel, sha)
            continue

        m_proj_ca = re.fullmatch(
            r"\.github/KnowledgeBase/manual/([A-Za-z0-9_.-]+)/coding-agent/([A-Za-z0-9_./-]+)\.md",
            rel,
        )
        if m_proj_ca:
            proj = m_proj_ca.group(1)
            slug = m_proj_ca.group(2).replace("/", "-")
            register("guide", f"{proj}-coding-agent-{slug}", rel, sha)
            continue

        m_ut_manual = re.fullmatch(r"\.github/KnowledgeBase/manual/unittest/([A-Za-z0-9_.-]+)\.md", rel)
        if m_ut_manual:
            register("guide", f"unittest-{m_ut_manual.group(1)}", rel, sha)
            continue

        m_ps_helper = re.fullmatch(r"\.github/Scripts/(copilot[A-Za-z0-9_.-]+)\.ps1", rel)
        if m_ps_helper:
            register("helper", m_ps_helper.group(1), rel, sha)
            continue

        if rel == ".github/Ubuntu/build.sh":
            register("helper", "ubuntu-build", rel, sha)
            continue

    return units


def walk_regular_tree(root: Path, *, base: Path) -> dict[str, bytes]:
    """Walk `root` without following symlinks; return `{rel_posix: raw_bytes}`."""
    if root.is_symlink() or not stat.S_ISDIR(root.lstat().st_mode):
        raise UpstreamError(f"expected regular directory at {root}")
    collected: dict[str, bytes] = {}

    def visit(folder: Path) -> None:
        for entry in sorted(folder.iterdir()):
            if entry.name == ".DS_Store":
                continue
            st = entry.lstat()
            rel = entry.relative_to(base).as_posix()
            validate_rel_posix_path(rel)
            if stat.S_ISLNK(st.st_mode):
                raise UpstreamError(f"symlink forbidden in upstream mirror: {rel}")
            if stat.S_ISDIR(st.st_mode):
                visit(entry)
            elif stat.S_ISREG(st.st_mode):
                with open_regular_ro(entry) as f:
                    collected[rel] = f.read()
            else:
                raise UpstreamError(f"non-regular file forbidden in upstream mirror: {rel}")

    visit(root)
    return collected


def make_tree_writable_for_replace(target: Path) -> None:
    if not target.exists() and not target.is_symlink():
        return
    if target.is_symlink():
        target.unlink()
        return
    for dirpath, dirnames, filenames in os.walk(target, topdown=True, followlinks=False):
        dp = Path(dirpath)
        try:
            dp.chmod(0o755)
        except OSError:
            pass
        for fn in filenames:
            fp = dp / fn
            if not fp.is_symlink():
                try:
                    fp.chmod(0o644)
                except OSError:
                    pass
        for dn in dirnames:
            sub = dp / dn
            if not sub.is_symlink():
                try:
                    sub.chmod(0o755)
                except OSError:
                    pass


def scratch_parent_outside(repo: Path) -> Path:
    repo_resolved = repo.resolve()
    candidates = [os.environ.get("TMPDIR"), os.environ.get("TEMP"), os.environ.get("TMP"), "/tmp", "/var/tmp"]
    for cand in candidates:
        if cand and Path(cand).is_absolute():
            p = Path(cand).resolve()
            if p.is_dir() and os.access(p, os.W_OK | os.X_OK) and not p.is_relative_to(repo_resolved):
                return p
    raise UpstreamError("no writable temporary directory outside repository checkout")


def fetch_sparse_upstream(
    *,
    source_url: str,
    ref: str,
    sparse_roots: tuple[str, ...],
    exclude_prefixes: tuple[str, ...],
    exclude_extensions: tuple[str, ...] = DEFAULT_EXCLUDE_EXTENSIONS,
    scratch_parent: Path,
) -> tuple[str, str, dict[str, bytes]]:
    """Fetch sparse roots at `ref` in an isolated temp git repo; return `(sha, commit_date, files)`."""
    git_bin = shutil.which("git")
    if not git_bin:
        raise UpstreamError("`git` binary not found on PATH")

    env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "echo",
        "LC_ALL": "C",
    }

    with tempfile.TemporaryDirectory(prefix="grimoire-upstream-", dir=scratch_parent) as td:
        tmp_repo = Path(td) / "checkout"
        tmp_repo.mkdir(parents=True, exist_ok=True)

        def run_git(*git_args: str) -> str:
            proc = subprocess.run(
                [git_bin, *git_args],
                cwd=tmp_repo,
                env=env,
                capture_output=True,
                text=True,
                timeout=180,
            )
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout).strip()
                raise UpstreamError(f"git {' '.join(git_args)} failed (exit {proc.returncode}): {detail}")
            return proc.stdout.strip()

        run_git("init", "--quiet")
        run_git("remote", "add", "origin", source_url)
        run_git("sparse-checkout", "init", "--cone")
        run_git("sparse-checkout", "set", *sparse_roots)
        run_git("fetch", "--quiet", "--filter=blob:none", "--depth", "1", "--no-tags", "origin", ref)
        run_git("checkout", "--quiet", "--detach", "FETCH_HEAD")

        pinned_sha = run_git("rev-parse", "--verify", "HEAD")
        if not HEX_SHA1_RE.fullmatch(pinned_sha):
            raise UpstreamError(f"unexpected upstream HEAD SHA: {pinned_sha!r}")
        commit_date = run_git("show", "-s", "--format=%cI", "HEAD")

        extracted: dict[str, bytes] = {}
        for sroot in sparse_roots:
            validate_rel_posix_path(sroot)
            root_path = tmp_repo / sroot
            if not root_path.exists():
                raise UpstreamError(f"sparse root {sroot!r} not found in upstream {source_url}@{pinned_sha}")
            if root_path.is_symlink() or not root_path.is_dir():
                raise UpstreamError(f"sparse root {sroot!r} must be a regular directory")

            for dirpath, dirnames, filenames in os.walk(root_path, topdown=True, followlinks=False):
                dp = Path(dirpath)
                kept_dirs: list[str] = []
                for dn in sorted(dirnames):
                    sub = dp / dn
                    rel_dir = sub.relative_to(tmp_repo).as_posix() + "/"
                    if any(rel_dir.startswith(ex) for ex in exclude_prefixes):
                        continue
                    if sub.is_symlink():
                        raise UpstreamError(f"symlink directory forbidden in upstream: {rel_dir}")
                    kept_dirs.append(dn)
                dirnames[:] = kept_dirs

                for fn in sorted(filenames):
                    if fn == ".DS_Store":
                        continue
                    fp = dp / fn
                    rel = fp.relative_to(tmp_repo).as_posix()
                    validate_rel_posix_path(rel)
                    if any(rel.startswith(ex) for ex in exclude_prefixes):
                        continue
                    if has_excluded_extension(rel, exclude_extensions):
                        continue
                    st = fp.lstat()
                    if stat.S_ISLNK(st.st_mode):
                        raise UpstreamError(f"symlink file forbidden in upstream: {rel}")
                    if not stat.S_ISREG(st.st_mode):
                        raise UpstreamError(f"non-regular file forbidden in upstream: {rel}")
                    with open_regular_ro(fp) as f:
                        raw = f.read()
                    scan_untrusted_bytes(rel, raw)
                    extracted[rel] = raw

        if not extracted:
            raise UpstreamError("upstream sparse fetch matched 0 files after exclusions")
        return pinned_sha, commit_date, extracted


def build_lock_payload(
    *,
    upstream_id: str,
    source_url: str,
    tracked_ref: str,
    pinned_sha: str,
    pinned_commit_date: str,
    sparse_roots: tuple[str, ...],
    exclude_prefixes: tuple[str, ...],
    exclude_extensions: tuple[str, ...] = DEFAULT_EXCLUDE_EXTENSIONS,
    extracted: dict[str, bytes],
    materialized: bool = True,
) -> dict[str, Any]:
    files_manifest: dict[str, dict[str, Any]] = {}
    total_bytes = 0
    for rel in sorted(extracted):
        raw = extracted[rel]
        size = len(raw)
        total_bytes += size
        files_manifest[rel] = {
            "bytes": size,
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
    payload: dict[str, Any] = {
        "schema_version": LOCK_SCHEMA_VERSION,
        "upstream_id": upstream_id,
        "source_url": source_url,
        "tracked_ref": tracked_ref,
        "pinned_sha": pinned_sha,
        "pinned_commit_date": pinned_commit_date,
        "sparse_roots": list(sparse_roots),
        "exclude_prefixes": list(exclude_prefixes),
        "exclude_extensions": list(exclude_extensions),
        "unicode_scan": "clean",
        "file_count": len(files_manifest),
        "total_bytes": total_bytes,
        "tree_sha256": compute_tree_sha256(files_manifest),
        "files": files_manifest,
    }
    if not materialized:
        payload["materialized"] = False
    return payload


def mirror_root(upstream_dir: Path, sparse_root: str) -> Path:
    validate_rel_posix_path(sparse_root)
    path = upstream_dir
    for part in sparse_root.split("/"):
        path /= part
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise UpstreamError(f"expected regular mirror directory: {path}")
    return path


def prune_upstream_mirror_dirs(upstream_dir: Path, sparse_roots: tuple[str, ...] | list[str]) -> int:
    """Remove materialized sparse root directories under `upstream_dir`; return removed file count."""
    roots = [mirror_root(upstream_dir, root) for root in sparse_roots]
    removed_files = 0
    for root in roots:
        if not root.exists():
            continue
        removed_files += sum(len(filenames) for _, _, filenames in os.walk(root, followlinks=False))
        make_tree_writable_for_replace(root)
        shutil.rmtree(root)
    return removed_files


def write_lock_atomically(upstream_dir: Path, lock: dict[str, Any]) -> None:
    lock_path = upstream_dir / "lock.json"
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=upstream_dir, prefix=".lock.json.tmp-", delete=False
    ) as handle:
        tmp_lock = Path(handle.name)
        try:
            handle.write(json.dumps(lock, indent=2, ensure_ascii=False) + "\n")
            handle.close()
            tmp_lock.chmod(0o644)
            tmp_lock.replace(lock_path)
        finally:
            tmp_lock.unlink(missing_ok=True)


def write_mirror_atomically(
    upstream_dir: Path,
    sparse_roots: tuple[str, ...],
    extracted: dict[str, bytes],
    lock: dict[str, Any],
    *,
    materialize: bool = True,
) -> None:
    if upstream_dir.parent.is_symlink() or upstream_dir.is_symlink():
        raise UpstreamError("upstream mirror directories must not be symlinks")
    upstream_dir.mkdir(parents=True, exist_ok=True)
    if not materialize:
        prune_upstream_mirror_dirs(upstream_dir, sparse_roots)
        write_lock_atomically(upstream_dir, lock)
        return

    destinations = [mirror_root(upstream_dir, root) for root in sparse_roots]
    for sroot, dest_root in zip(sparse_roots, destinations):
        safe_tag = sroot.strip("/.").replace("/", "-") or "root"
        staging_root = upstream_dir / f".staging-{safe_tag}-{os.getpid()}"
        if staging_root.exists():
            make_tree_writable_for_replace(staging_root)
            shutil.rmtree(staging_root)
        staging_root.mkdir(parents=True, exist_ok=True)
        try:
            for rel, raw in sorted(extracted.items()):
                if rel == sroot or rel.startswith(sroot + "/"):
                    sub_rel = Path(rel).relative_to(sroot)
                    out_file = staging_root / sub_rel
                    out_file.parent.mkdir(parents=True, exist_ok=True)
                    out_file.write_bytes(raw)
                    out_file.chmod(0o444)
            if dest_root.exists():
                make_tree_writable_for_replace(dest_root)
                shutil.rmtree(dest_root)
            dest_root.parent.mkdir(parents=True, exist_ok=True)
            staging_root.rename(dest_root)
        finally:
            if staging_root.exists():
                make_tree_writable_for_replace(staging_root)
                shutil.rmtree(staging_root, ignore_errors=True)

    write_lock_atomically(upstream_dir, lock)


def verify_single_upstream(
    repo: Path,
    upstream_id: str,
    *,
    allow_untriaged: bool = False,
) -> list[str]:
    """Verify read-only hash lock, directory isolation, hygiene, and triage coverage."""
    issues: list[str] = []
    if not UPSTREAM_ID_RE.fullmatch(upstream_id):
        return [f"upstreams/{upstream_id}: invalid upstream id"]

    skills_dir = repo / "skills"
    forbidden_skill_Leak_names = {upstream_id, "pstack", *UPSTREAM_PRESETS.keys()}
    if any((skills_dir / name).exists() for name in forbidden_skill_Leak_names):
        issues.append("skills/ isolation breach: raw upstream directory found inside skills/")

    upstream_dir = repo / "upstreams" / upstream_id
    if not upstream_dir.exists():
        return [f"upstreams/{upstream_id}: missing upstream directory"]
    if upstream_dir.parent.is_symlink() or upstream_dir.is_symlink() or not upstream_dir.is_dir():
        return [f"upstreams/{upstream_id}: must be a regular directory (not symlink)"]

    lock_path = upstream_dir / "lock.json"
    if not lock_path.exists():
        return [f"upstreams/{upstream_id}/lock.json: missing read-only lockfile"]

    try:
        lock = load_strict_json(lock_path)
    except (UpstreamError, ValueError, OSError) as exc:
        return [f"upstreams/{upstream_id}/lock.json: invalid lockfile ({exc})"]

    required_keys = {
        "schema_version", "upstream_id", "source_url", "tracked_ref", "pinned_sha",
        "pinned_commit_date", "sparse_roots", "exclude_prefixes", "exclude_extensions",
        "unicode_scan", "file_count", "total_bytes", "tree_sha256", "files",
    }
    optional_keys = {"materialized"}
    actual_keys = set(lock.keys())
    missing = sorted(required_keys - actual_keys)
    extra = sorted(actual_keys - (required_keys | optional_keys))
    if missing or extra:
        issues.append(f"upstreams/{upstream_id}/lock.json: schema key mismatch (missing={missing}, extra={extra})")
        return issues

    materialized = lock.get("materialized", True)
    if not isinstance(materialized, bool):
        issues.append(f"upstreams/{upstream_id}/lock.json: materialized must be a boolean")
        return issues

    if lock["schema_version"] != LOCK_SCHEMA_VERSION or isinstance(lock["schema_version"], bool):
        issues.append(f"upstreams/{upstream_id}/lock.json: unsupported schema_version {lock['schema_version']!r}")
    if lock["upstream_id"] != upstream_id:
        issues.append(f"upstreams/{upstream_id}/lock.json: upstream_id {lock['upstream_id']!r} != {upstream_id!r}")
    if not isinstance(lock["pinned_sha"], str) or not HEX_SHA1_RE.fullmatch(lock["pinned_sha"]):
        issues.append(f"upstreams/{upstream_id}/lock.json: invalid 40-hex pinned_sha {lock['pinned_sha']!r}")
    if not isinstance(lock["tree_sha256"], str) or not HEX_SHA256_RE.fullmatch(lock["tree_sha256"]):
        issues.append(f"upstreams/{upstream_id}/lock.json: invalid 64-hex tree_sha256")
    if lock["unicode_scan"] != "clean":
        issues.append(f"upstreams/{upstream_id}/lock.json: unicode_scan must be 'clean'")

    sparse_roots = lock["sparse_roots"]
    exclude_prefixes = lock["exclude_prefixes"]
    exclude_extensions = lock["exclude_extensions"]
    files_manifest = lock["files"]
    if (not isinstance(sparse_roots, list) or not sparse_roots
            or any(not isinstance(s, str) for s in sparse_roots)):
        issues.append(f"upstreams/{upstream_id}/lock.json: sparse_roots must be a non-empty string list")
        return issues
    if not isinstance(exclude_prefixes, list) or any(not isinstance(e, str) for e in exclude_prefixes):
        issues.append(f"upstreams/{upstream_id}/lock.json: exclude_prefixes must be a string list")
        return issues
    if not isinstance(exclude_extensions, list) or any(not isinstance(e, str) or not e.startswith(".") for e in exclude_extensions):
        issues.append(f"upstreams/{upstream_id}/lock.json: exclude_extensions must be a list of dot-prefixed extensions")
        return issues
    if not isinstance(files_manifest, dict) or not files_manifest:
        issues.append(f"upstreams/{upstream_id}/lock.json: files must be a non-empty object")
        return issues

    calc_total_bytes = 0
    for rel, meta in sorted(files_manifest.items()):
        try:
            validate_rel_posix_path(rel)
        except UpstreamError as exc:
            issues.append(f"upstreams/{upstream_id}/lock.json: {exc}")
            continue
        if not any(rel == sr or rel.startswith(sr + "/") for sr in sparse_roots):
            issues.append(f"upstreams/{upstream_id}/lock.json: {rel} outside declared sparse_roots")
        if any(rel.startswith(ex) for ex in exclude_prefixes):
            issues.append(f"upstreams/{upstream_id}/lock.json: {rel} matches excluded prefix")
        if has_excluded_extension(rel, exclude_extensions):
            issues.append(f"upstreams/{upstream_id}/lock.json: {rel} matches excluded extension")
        if (not isinstance(meta, dict) or set(meta.keys()) != {"bytes", "sha256"}
                or isinstance(meta.get("bytes"), bool) or not isinstance(meta.get("bytes"), int)
                or meta["bytes"] < 0 or not isinstance(meta.get("sha256"), str)
                or not HEX_SHA256_RE.fullmatch(meta["sha256"])):
            issues.append(f"upstreams/{upstream_id}/lock.json: malformed entry for {rel}")
            continue
        calc_total_bytes += meta["bytes"]

    if issues:
        return issues

    if lock["file_count"] != len(files_manifest):
        issues.append(f"upstreams/{upstream_id}/lock.json: file_count {lock['file_count']} != {len(files_manifest)}")
    if lock["total_bytes"] != calc_total_bytes:
        issues.append(f"upstreams/{upstream_id}/lock.json: total_bytes {lock['total_bytes']} != {calc_total_bytes}")
    expected_tree_sha = compute_tree_sha256(files_manifest)
    if lock["tree_sha256"] != expected_tree_sha:
        issues.append(f"upstreams/{upstream_id}/lock.json: tree_sha256 mismatch (tampered lockfile)")

    try:
        roots = [(root, mirror_root(upstream_dir, root)) for root in sparse_roots]
    except UpstreamError as exc:
        return [*issues, f"upstreams/{upstream_id}: {exc}"]

    if materialized:
        actual_files: dict[str, bytes] = {}
        for sroot, root_dir in roots:
            if not root_dir.exists():
                issues.append(f"upstreams/{upstream_id}/{sroot}: missing locked sparse root directory")
                continue
            try:
                actual_files.update(walk_regular_tree(root_dir, base=upstream_dir))
            except UpstreamError as exc:
                issues.append(f"upstreams/{upstream_id}: {exc}")

        locked_paths = set(files_manifest.keys())
        actual_paths = set(actual_files.keys())

        for missing_rel in sorted(locked_paths - actual_paths):
            issues.append(f"upstreams/{upstream_id}/{missing_rel}: READONLY_LOCK_MISSING (file deleted from mirror)")
        for extra_rel in sorted(actual_paths - locked_paths):
            issues.append(f"upstreams/{upstream_id}/{extra_rel}: READONLY_LOCK_EXTRA (untracked file added to mirror)")

        for common_rel in sorted(locked_paths & actual_paths):
            raw = actual_files[common_rel]
            meta = files_manifest[common_rel]
            actual_sha = hashlib.sha256(raw).hexdigest()
            if len(raw) != meta["bytes"] or actual_sha != meta["sha256"]:
                issues.append(
                    f"upstreams/{upstream_id}/{common_rel}: READONLY_LOCK_TAMPERED "
                    f"(expected sha256={meta['sha256'][:12]}..., got {actual_sha[:12]}...)"
                )
                continue
            try:
                scan_untrusted_bytes(common_rel, raw)
            except UpstreamError as exc:
                issues.append(f"upstreams/{upstream_id}/{exc}")
    else:
        for sroot, root_dir in roots:
            if not root_dir.exists() and not root_dir.is_symlink():
                continue
            try:
                stray_files = walk_regular_tree(root_dir, base=upstream_dir)
            except UpstreamError as exc:
                issues.append(f"upstreams/{upstream_id}: {exc}")
                continue
            if stray_files:
                for extra_rel in sorted(stray_files):
                    issues.append(
                        f"upstreams/{upstream_id}/{extra_rel}: READONLY_LOCK_EXTRA (stray file in pruned metadata-only mirror)"
                    )
            else:
                issues.append(
                    f"upstreams/{upstream_id}/{sroot}: READONLY_LOCK_EXTRA (stray directory in pruned metadata-only mirror)"
                )

    if not allow_untriaged and not issues:
        issues.extend(verify_upstream_mapping(repo, upstream_id, lock))

    return issues


def verify_upstream_mapping(repo: Path, upstream_id: str, lock: dict[str, Any]) -> list[str]:
    """Ensure every discovered upstream instruction unit is triaged and current."""
    issues: list[str] = []
    upstream_dir = repo / "upstreams" / upstream_id
    mapping_path = upstream_dir / "mapping.json"
    if not mapping_path.exists():
        return [f"upstreams/{upstream_id}/mapping.json: missing triage mapping file"]

    try:
        mapping = load_strict_json(mapping_path)
    except (UpstreamError, ValueError, OSError) as exc:
        return [f"upstreams/{upstream_id}/mapping.json: invalid JSON ({exc})"]

    if mapping.get("schema_version") != MAPPING_SCHEMA_VERSION or isinstance(mapping.get("schema_version"), bool):
        issues.append(f"upstreams/{upstream_id}/mapping.json: unsupported schema_version")
    if mapping.get("upstream_id") != upstream_id:
        issues.append(f"upstreams/{upstream_id}/mapping.json: upstream_id mismatch")
    if mapping.get("pinned_sha") != lock["pinned_sha"]:
        issues.append(
            f"upstreams/{upstream_id}/mapping.json: pinned_sha {mapping.get('pinned_sha')!r} "
            f"!= lock.json {lock['pinned_sha']!r} (re-triage required after bump)"
        )

    entries = mapping.get("units")
    if not isinstance(entries, dict):
        return [f"upstreams/{upstream_id}/mapping.json: 'units' must be a JSON object"]

    discovered = discover_trackable_units(lock["files"])

    for uid in sorted(set(discovered) - set(entries)):
        u = discovered[uid]
        issues.append(f"upstreams/{upstream_id}/mapping.json: UNTRIAGED_UPSTREAM_UNIT {uid} ({u.rel_path})")

    for stale_uid in sorted(set(entries) - set(discovered)):
        issues.append(f"upstreams/{upstream_id}/mapping.json: STALE_UPSTREAM_UNIT {stale_uid} (no longer in lock.json)")

    for uid in sorted(set(discovered) & set(entries)):
        u = discovered[uid]
        rec = entries[uid]
        if not isinstance(rec, dict):
            issues.append(f"upstreams/{upstream_id}/mapping.json: {uid} entry must be an object")
            continue
        kind = rec.get("kind")
        if kind not in ALLOWED_UNIT_KINDS or kind != u.kind:
            issues.append(f"upstreams/{upstream_id}/mapping.json: {uid} kind {kind!r} != expected {u.kind!r}")
        if rec.get("upstream_path") != u.rel_path:
            issues.append(f"upstreams/{upstream_id}/mapping.json: {uid} upstream_path mismatch")
        if rec.get("reviewed_sha256") != u.sha256:
            issues.append(
                f"upstreams/{upstream_id}/mapping.json: NEEDS_RE_TRIAGE {uid} "
                f"(upstream file changed since reviewed_sha256)"
            )
        disp = rec.get("disposition")
        if disp not in ALLOWED_DISPOSITIONS:
            issues.append(f"upstreams/{upstream_id}/mapping.json: {uid} invalid disposition {disp!r}")
        prio = rec.get("priority", "none")
        if prio not in ALLOWED_PRIORITIES:
            issues.append(f"upstreams/{upstream_id}/mapping.json: {uid} invalid priority {prio!r}")
        rationale = rec.get("rationale")
        if not isinstance(rationale, str) or not rationale.strip():
            issues.append(f"upstreams/{upstream_id}/mapping.json: {uid} requires non-empty rationale")

        targets = rec.get("grimoire_targets", [])
        if not isinstance(targets, list) or any(not isinstance(t, str) or not t for t in targets):
            issues.append(f"upstreams/{upstream_id}/mapping.json: {uid} grimoire_targets must be a string list")
            continue

        if disp in {"covered_by", "distilled_into", "distill_pending"} and not targets:
            issues.append(f"upstreams/{upstream_id}/mapping.json: {uid} ({disp}) requires >= 1 existing grimoire_targets path")
        for target in targets:
            try:
                validate_rel_posix_path(target)
            except UpstreamError as exc:
                issues.append(f"upstreams/{upstream_id}/mapping.json: {uid} invalid target {target!r} ({exc})")
                continue
            if not (target.startswith("skills/") or target.startswith("specialists/") or target.startswith("tools/") or target.startswith("pi-extensions/")):
                issues.append(f"upstreams/{upstream_id}/mapping.json: {uid} target {target!r} outside canonical Grimoire dirs")
                continue
            if disp in {"covered_by", "distilled_into", "distill_pending", "reference_only"}:
                if not (repo / target).is_file():
                    issues.append(f"upstreams/{upstream_id}/mapping.json: {uid} target file not found: {target}")

        if disp == "planned_new_skill":
            planned = rec.get("planned_targets", [])
            if (not isinstance(planned, list) or not planned
                    or any(not isinstance(p, str) or not p.startswith("skills/") for p in planned)):
                issues.append(f"upstreams/{upstream_id}/mapping.json: {uid} (planned_new_skill) requires planned_targets under skills/")

    return issues


def verify_repo_upstreams(repo: Path, *, require_present: bool = False) -> list[str]:
    """Entry point called by `deploy_local.py check` and `deploy_local.py deploy`."""
    issues: list[str] = []
    skills_dir = repo / "skills"
    if any((skills_dir / name).exists() for name in ("pstack", *UPSTREAM_PRESETS.keys())):
        issues.append("skills/ isolation breach: raw upstream directory found inside skills/")

    upstreams_root = repo / "upstreams"
    if not upstreams_root.exists():
        if require_present:
            issues.append("upstreams/: directory missing (--require-upstreams set)")
        return issues
    if upstreams_root.is_symlink() or not stat.S_ISDIR(upstreams_root.lstat().st_mode):
        return [*issues, "upstreams/: must be a regular directory (not symlink)"]

    subdirs = [
        p for p in sorted(upstreams_root.iterdir())
        if p.name != ".DS_Store" and (p.is_dir() or p.is_symlink())
    ]
    if not subdirs:
        return [*issues, "upstreams/: empty directory (expected >= 1 locked upstream mirror)"]

    for sub in subdirs:
        if sub.is_symlink():
            issues.append(f"upstreams/{sub.name}: symlink forbidden")
            continue
        issues.extend(verify_single_upstream(repo, sub.name))
    return issues


def render_markdown_report(lock: dict[str, Any], mapping: dict[str, Any]) -> str:
    units: dict[str, dict[str, Any]] = mapping["units"]
    by_kind: dict[str, list[tuple[str, dict[str, Any]]]] = {k: [] for k, _ in REPORT_KIND_TITLES}
    by_disp: dict[str, int] = {}
    for uid, rec in sorted(units.items()):
        by_kind.setdefault(rec["kind"], []).append((uid, rec))
        by_disp[rec["disposition"]] = by_disp.get(rec["disposition"], 0) + 1

    lines = [
        f"# Upstream Lock & Distillation Ledger (`{lock['upstream_id']}`)",
        "",
        f"- **Upstream**: `{lock['source_url']}` (`{lock['tracked_ref']}` @ `{lock['pinned_sha']}`, `{lock['pinned_commit_date']}`)",
        f"- **Locked Snapshot**: `{lock['file_count']}` files, `{lock['total_bytes']}` bytes, `tree_sha256={lock['tree_sha256'][:16]}...`",
        f"- **Triaged Units**: `{len(units)}` total ("
        + ", ".join(f"`{k}`={len(v)}" for k, v in by_kind.items() if v)
        + ")",
        "- **Disposition Breakdown**: " + ", ".join(f"`{k}`={v}" for k, v in sorted(by_disp.items())),
        "",
    ]

    section_no = 0
    for kind, title in REPORT_KIND_TITLES:
        rows = by_kind.get(kind, [])
        if not rows:
            continue
        section_no += 1
        lines.extend([
            f"## {section_no}. {title} ({len(rows)})",
            "",
            "| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |",
            "| --- | --- | :---: | --- | --- |",
        ])
        for uid, rec in rows:
            short_name = uid.split(":", 1)[1]
            t_list = rec.get("grimoire_targets", []) + [f"*(planned)* {p}" for p in rec.get("planned_targets", [])]
            targets_str = ", ".join(f"`{t}`" for t in t_list) if t_list else "—"
            rationale = rec["rationale"].replace("|", "\\|")
            lines.append(
                f"| `{short_name}` | `{rec['disposition']}` | `{rec.get('priority', 'none')}` | {targets_str} | {rationale} |"
            )
        lines.append("")

    return "\n".join(lines)


def resolve_sync_parameters(
    repo: Path,
    args: argparse.Namespace,
) -> tuple[str, str, str, tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """Resolve `(upstream_id, source_url, ref, sparse_roots, exclude_prefixes, exclude_extensions)`."""
    raw_url: str | None = getattr(args, "source_url", None)
    parsed_tree = parse_github_tree_url(raw_url) if raw_url else None
    url_clone, url_ref, url_sparse = parsed_tree if parsed_tree else (raw_url, None, None)

    explicit_upstream: str | None = getattr(args, "upstream", None)
    if explicit_upstream:
        upstream_id = explicit_upstream
    elif url_clone:
        upstream_id = infer_upstream_id_from_url(url_clone) or DEFAULT_UPSTREAM_ID
    else:
        upstream_id = DEFAULT_UPSTREAM_ID

    existing_lock: dict[str, Any] = {}
    if not UPSTREAM_ID_RE.fullmatch(upstream_id):
        raise UpstreamError(f"invalid upstream id {upstream_id!r}")
    lock_path = repo / "upstreams" / upstream_id / "lock.json"
    if lock_path.is_file():
        try:
            loaded = load_strict_json(lock_path)
            if loaded.get("upstream_id") == upstream_id:
                existing_lock = loaded
        except (UpstreamError, ValueError, OSError):
            existing_lock = {}

    preset = UPSTREAM_PRESETS.get(upstream_id)

    source_url = (
        url_clone
        or (str(existing_lock["source_url"]) if isinstance(existing_lock.get("source_url"), str) else None)
        or (preset.source_url if preset else DEFAULT_SOURCE_URL)
    )
    ref = (
        getattr(args, "ref", None)
        or url_ref
        or (str(existing_lock["tracked_ref"]) if isinstance(existing_lock.get("tracked_ref"), str) else None)
        or (preset.tracked_ref if preset else DEFAULT_TRACKED_REF)
    )

    cli_sparse = getattr(args, "sparse_root", None) or []
    if cli_sparse:
        sparse_roots = tuple(cli_sparse)
    elif url_sparse:
        sparse_roots = (url_sparse,)
    elif isinstance(existing_lock.get("sparse_roots"), list) and existing_lock["sparse_roots"]:
        sparse_roots = tuple(str(x) for x in existing_lock["sparse_roots"])
    elif preset:
        sparse_roots = preset.sparse_roots
    else:
        sparse_roots = DEFAULT_SPARSE_ROOTS

    cli_ex_pref = getattr(args, "exclude_prefix", None) or []
    if cli_ex_pref:
        exclude_prefixes = tuple(cli_ex_pref)
    elif isinstance(existing_lock.get("exclude_prefixes"), list):
        exclude_prefixes = tuple(str(x) for x in existing_lock["exclude_prefixes"])
    elif preset:
        exclude_prefixes = preset.exclude_prefixes
    else:
        exclude_prefixes = DEFAULT_EXCLUDE_PREFIXES

    cli_ex_ext = getattr(args, "exclude_ext", None) or []
    if cli_ex_ext:
        exclude_extensions = tuple(cli_ex_ext)
    elif isinstance(existing_lock.get("exclude_extensions"), list):
        exclude_extensions = tuple(str(x) for x in existing_lock["exclude_extensions"])
    elif preset:
        exclude_extensions = preset.exclude_extensions
    else:
        exclude_extensions = DEFAULT_EXCLUDE_EXTENSIONS

    return upstream_id, source_url, ref, sparse_roots, exclude_prefixes, exclude_extensions


def cmd_sync(args: argparse.Namespace) -> int:
    repo = discover_repo_root(args.repo)
    try:
        (
            upstream_id,
            source_url,
            tracked_ref,
            sparse_roots,
            exclude_prefixes,
            exclude_extensions,
        ) = resolve_sync_parameters(repo, args)
        fetch_ref = tracked_ref
        if getattr(args, "pinned", False):
            lock_path = repo / "upstreams" / upstream_id / "lock.json"
            if not lock_path.is_file():
                raise UpstreamError(f"upstreams/{upstream_id}/lock.json: --pinned requires an existing lock.json")
            existing_lock = load_strict_json(lock_path)
            locked_sha = existing_lock.get("pinned_sha")
            if not isinstance(locked_sha, str) or not HEX_SHA1_RE.fullmatch(locked_sha):
                raise UpstreamError(f"upstreams/{upstream_id}/lock.json: --pinned requires a valid pinned_sha")
            fetch_ref = locked_sha
    except (UpstreamError, ValueError, OSError) as exc:
        print(f"UPSTREAM_SYNC: FAIL ({exc})")
        return 1

    materialize = not getattr(args, "metadata_only", False)
    scratch_parent = scratch_parent_outside(repo)

    try:
        pinned_sha, commit_date, extracted = fetch_sparse_upstream(
            source_url=source_url,
            ref=fetch_ref,
            sparse_roots=sparse_roots,
            exclude_prefixes=exclude_prefixes,
            exclude_extensions=exclude_extensions,
            scratch_parent=scratch_parent,
        )
        lock = build_lock_payload(
            upstream_id=upstream_id,
            source_url=source_url,
            tracked_ref=tracked_ref,
            pinned_sha=pinned_sha,
            pinned_commit_date=commit_date,
            sparse_roots=sparse_roots,
            exclude_prefixes=exclude_prefixes,
            exclude_extensions=exclude_extensions,
            extracted=extracted,
            materialized=materialize,
        )
    except UpstreamError as exc:
        print(f"UPSTREAM_SYNC: FAIL ({exc})")
        return 1

    units = discover_trackable_units(lock["files"])
    upstream_dir = repo / "upstreams" / upstream_id

    if args.dry_run:
        print(
            f"UPSTREAM_SYNC (dry-run): {upstream_id}@{pinned_sha[:12]} "
            f"(files={lock['file_count']}, bytes={lock['total_bytes']}, units={len(units)}, materialized={materialize})"
        )
        return 0

    try:
        write_mirror_atomically(upstream_dir, sparse_roots, extracted, lock, materialize=materialize)
    except (OSError, UpstreamError) as exc:
        print(f"UPSTREAM_SYNC: FAIL writing mirror ({exc})")
        return 1

    issues = verify_single_upstream(repo, upstream_id, allow_untriaged=args.allow_untriaged)
    mode_label = "MIRRORED" if materialize else "LOCKED_METADATA_ONLY"
    print(
        f"UPSTREAM_SYNC: {mode_label} {upstream_id}@{pinned_sha[:12]} "
        f"(files={lock['file_count']}, bytes={lock['total_bytes']}, units={len(units)})"
    )
    if issues:
        print(f"UPSTREAM_VERIFY: FAIL ({len(issues)} triage/lock issue(s)):")
        for item in issues:
            print(f"  - {item}")
        return 1

    print("UPSTREAM_VERIFY: PASS")
    return 0


def cmd_prune_mirror(args: argparse.Namespace) -> int:
    repo = discover_repo_root(args.repo)
    upstreams_root = repo / "upstreams"
    if args.upstream:
        target_ids = [args.upstream]
    else:
        if not upstreams_root.is_dir():
            print("UPSTREAM_PRUNE: FAIL (upstreams/ directory missing)")
            return 1
        target_ids = [
            p.name for p in sorted(upstreams_root.iterdir())
            if p.name != ".DS_Store" and p.is_dir() and not p.is_symlink()
        ]
    if not target_ids:
        print("UPSTREAM_PRUNE: FAIL (no upstream directories found)")
        return 1

    for uid in target_ids:
        issues = verify_single_upstream(repo, uid, allow_untriaged=args.allow_untriaged)
        if issues:
            print(f"UPSTREAM_PRUNE: FAIL (pre-prune verification failed for {uid}):")
            for item in issues:
                print(f"  - {item}")
            return 1

    total_removed = 0
    for uid in target_ids:
        up_dir = upstreams_root / uid
        lock = load_strict_json(up_dir / "lock.json")
        if args.dry_run:
            print(f"UPSTREAM_PRUNE (dry-run): {uid} (sparse_roots={lock['sparse_roots']})")
            continue
        try:
            removed = prune_upstream_mirror_dirs(up_dir, lock["sparse_roots"])
            lock["materialized"] = False
            write_lock_atomically(up_dir, lock)
        except (OSError, UpstreamError) as exc:
            print(f"UPSTREAM_PRUNE: FAIL ({uid}: {exc})")
            return 1
        total_removed += removed
        post_issues = verify_single_upstream(repo, uid, allow_untriaged=args.allow_untriaged)
        if post_issues:
            print(f"UPSTREAM_PRUNE: FAIL (post-prune verification failed for {uid}):")
            for item in post_issues:
                print(f"  - {item}")
            return 1
        print(f"UPSTREAM_PRUNE: PRUNED {uid} (removed_files={removed})")

    if not args.dry_run:
        print(f"UPSTREAM_PRUNE: PASS (total_removed_files={total_removed})")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    repo = discover_repo_root(args.repo)
    if args.upstream:
        issues = verify_single_upstream(repo, args.upstream, allow_untriaged=args.allow_untriaged)
    else:
        issues = verify_repo_upstreams(repo, require_present=True)
    if issues:
        print(f"UPSTREAM_VERIFY: FAIL ({len(issues)} issue(s)):")
        for item in issues:
            print(f"  - {item}")
        return 1
    print("UPSTREAM_VERIFY: PASS (0 issues)")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    repo = discover_repo_root(args.repo)
    upstream_id = args.upstream or DEFAULT_UPSTREAM_ID
    issues = verify_single_upstream(repo, upstream_id, allow_untriaged=False)
    if issues:
        print(f"UPSTREAM_REPORT: FAIL (verify failed with {len(issues)} issue(s)):")
        for item in issues:
            print(f"  - {item}")
        return 1
    upstream_dir = repo / "upstreams" / upstream_id
    lock = load_strict_json(upstream_dir / "lock.json")
    mapping = load_strict_json(upstream_dir / "mapping.json")
    md = render_markdown_report(lock, mapping)
    if args.output:
        out_p = Path(args.output).expanduser().resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(md, encoding="utf-8")
        print(f"Wrote upstream report: {out_p}")
    else:
        print(md)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Fail-closed read-only upstream sparse mirror & triage lock.")
    p.add_argument("--bump", action="store_true", help="Shortcut for `sync` pulling the latest tracked upstream ref.")
    p.add_argument("--repo", default=None, help="Grimoire repository root (default: auto-detected).")
    p.add_argument("--upstream", default=None, help=f"Upstream identifier (default: {DEFAULT_UPSTREAM_ID}).")
    p.add_argument("--source-url", default=None, help="Upstream git clone URL, GitHub /tree/<ref>/<path> URL, or local repo path.")
    p.add_argument("--ref", default=None, help="Branch, tag, or 40-hex commit SHA to fetch.")
    p.add_argument("--metadata-only", action="store_true", help="Write lock.json without keeping raw upstream mirror files on disk.")
    p.add_argument("--pinned", action="store_true", help="Re-materialize the exact pinned_sha from existing lock.json.")
    p.add_argument("--allow-untriaged", action="store_true", help="Allow missing/drifted mapping.json during initial bump.")
    p.add_argument("--dry-run", action="store_true", help="Fetch and scan in scratch space without writing upstreams/.")

    sub = sub_parsers = p.add_subparsers(dest="cmd", required=False)

    ps = sub_parsers.add_parser("sync", help="Fetch sparse upstream snapshot, scan untrusted text, and write lock.json.")
    ps.add_argument("--repo", default=None, help="Grimoire repository root.")
    ps.add_argument("--upstream", default=None)
    ps.add_argument("--source-url", default=None)
    ps.add_argument("--ref", default=None)
    ps.add_argument("--sparse-root", action="append", default=[])
    ps.add_argument("--exclude-prefix", action="append", default=[])
    ps.add_argument("--exclude-ext", action="append", default=[])
    ps.add_argument("--metadata-only", action="store_true", help="Write lock.json without keeping raw upstream mirror files on disk.")
    ps.add_argument("--pinned", action="store_true", help="Fetch and materialize the exact pinned_sha recorded in lock.json.")
    ps.add_argument("--allow-untriaged", action="store_true")
    ps.add_argument("--dry-run", action="store_true")
    ps.set_defaults(func=cmd_sync)

    pp = sub_parsers.add_parser("prune-mirror", help="Delete materialized raw mirror directories while preserving cryptographic lock.json + mapping.json.")
    pp.add_argument("--repo", default=None, help="Grimoire repository root.")
    pp.add_argument("--upstream", default=None, help="Specific upstream id (default: all under upstreams/).")
    pp.add_argument("--allow-untriaged", action="store_true")
    pp.add_argument("--dry-run", action="store_true")
    pp.set_defaults(func=cmd_prune_mirror)

    pv = sub.add_parser("verify", help="Verify read-only hash lock, untrusted-text hygiene, and triage mapping.")
    pv.add_argument("--repo", default=None, help="Grimoire repository root.")
    pv.add_argument("--upstream", default=None, help="Specific upstream id (default: all under upstreams/).")
    pv.add_argument("--allow-untriaged", action="store_true")
    pv.set_defaults(func=cmd_verify)

    pr = sub.add_parser("report", help="Render Markdown triage & distillation ledger from lock.json + mapping.json.")
    pr.add_argument("--repo", default=None, help="Grimoire repository root.")
    pr.add_argument("--upstream", default=DEFAULT_UPSTREAM_ID)
    pr.add_argument("--output", default=None, help="Optional output Markdown file path.")
    pr.set_defaults(func=cmd_report)

    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.cmd is None:
        if args.bump:
            args.sparse_root = []
            args.exclude_prefix = []
            args.exclude_ext = []
            return cmd_sync(args)
        parser.print_help()
        return 2
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
