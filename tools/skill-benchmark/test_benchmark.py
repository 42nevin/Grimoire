#!/usr/bin/env python3
"""Unit tests for tools/skill-benchmark/benchmark.py."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import re
import shlex
import subprocess
import threading
import time
import urllib.request
import sys
import tempfile
import unittest
from collections import Counter
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock


BENCHMARK_PY = Path(__file__).resolve().parent / "benchmark.py"
EVAL_WORKFLOW_PY = BENCHMARK_PY.with_name("eval_workflow.py")
PM_GUARD = BENCHMARK_PY.parents[2] / "pi-extensions" / "pm-no-file-guard.ts"
PLAIN_LANGUAGE_REWRITE = PM_GUARD.with_name("plain-language-rewrite.ts")
REASONING_DEDUPE = PM_GUARD.with_name("openai-reasoning-dedupe.ts")

_STALE_ID_FIELDS = frozenset({
    "name",
    "skill",
    "alias",
    "aliases",
    "companion",
    "companions",
    "selector",
    "selectors",
})


def _strip_paired_delims(raw: str) -> str:
    s = raw.strip()
    while len(s) >= 2:
        if s.startswith("**") and s.endswith("**") and len(s) >= 4:
            s = s[2:-2].strip()
        elif (s[0], s[-1]) in {('"', '"'), ("'", "'"), ("`", "`")}:
            s = s[1:-1].strip()
        else:
            break
    return s


def _has_unbalanced_outer_quote(raw: str) -> bool:
    s = raw.strip()
    if not s:
        return False
    if s[0] in ("'", '"', "`") and (len(s) < 2 or s[-1] != s[0]):
        return True
    if s[-1] in ("'", '"', "`") and (len(s) < 2 or s[0] != s[-1]):
        return True
    return False


def _strip_yaml_comment(raw: str) -> str:
    in_sq = False
    in_dq = False
    escaped = False
    for idx, ch in enumerate(raw):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_dq:
            escaped = True
            continue
        if ch == "'" and not in_dq:
            in_sq = not in_sq
        elif ch == '"' and not in_sq:
            in_dq = not in_dq
        elif ch == "#" and not in_sq and not in_dq:
            if idx == 0 or raw[idx - 1].isspace():
                return raw[:idx].rstrip()
    return raw.rstrip()


def _strip_balanced_parens(raw: str) -> str:
    out: list[str] = []
    depth = 0
    for ch in raw:
        if ch == "(":
            depth += 1
        elif ch == ")" and depth > 0:
            depth -= 1
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def _parse_flow_sequence(raw: str) -> list[str] | None:
    s = raw.strip()
    if not (s.startswith("[") and s.endswith("]")):
        return None
    inner = s[1:-1]
    items: list[str] = []
    cur: list[str] = []
    in_sq = False
    in_dq = False
    escaped = False
    depth = 0
    for ch in inner:
        if escaped:
            cur.append(ch)
            escaped = False
            continue
        if ch == "\\" and in_dq:
            cur.append(ch)
            escaped = True
            continue
        if ch == "'" and not in_dq:
            in_sq = not in_sq
            cur.append(ch)
        elif ch == '"' and not in_sq:
            in_dq = not in_dq
            cur.append(ch)
        elif not in_sq and not in_dq:
            if ch in "[{":
                depth += 1
                cur.append(ch)
            elif ch in "]}":
                if depth == 0:
                    return None
                depth -= 1
                cur.append(ch)
            elif ch == "," and depth == 0:
                items.append("".join(cur).strip())
                cur = []
            else:
                cur.append(ch)
        else:
            cur.append(ch)
    if in_sq or in_dq or depth != 0:
        return None
    tail = "".join(cur).strip()
    if tail:
        items.append(tail)
    return items


def _is_exact_skill_id(token: str, retired_id: str) -> bool:
    return _strip_paired_delims(token).lower() == retired_id.lower()


def _has_exact_skills_path_segment(path_text: str, retired_id: str) -> bool:
    for raw_tok in re.findall(r"[^\s()\[\],;<>\"'`]+", path_text):
        if "/" not in raw_tok:
            continue
        segs = raw_tok.split("/")
        for a, b in zip(segs, segs[1:]):
            if a.lstrip("./").lower() == "skills":
                seg_b = b.rstrip(".,;:")
                if seg_b.lower() == retired_id.lower():
                    return True
    return False


def _clip_command_fragment(text: str, start: int) -> str:
    end = text.find("\n", start)
    line_tail = text[start:] if end == -1 else text[start:end]
    in_sq = False
    in_dq = False
    escaped = False
    for idx, ch in enumerate(line_tail):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_dq:
            escaped = True
            continue
        if ch == "'" and not in_dq:
            in_sq = not in_sq
        elif ch == '"' and not in_sq:
            in_dq = not in_dq
        elif not in_sq and not in_dq and ch in ("`", ";", "|"):
            return line_tail[:idx]
    return line_tail


def _is_markdown_link_clause(raw: str) -> bool:
    return bool(re.match(r"^\[[^\]]+\]\([^)]+\)", raw.strip()))


def _extract_labeled_markdown_tokens(clause: str) -> list[str]:
    """Extract candidate skill IDs from a non-YAML Markdown labeled clause (handling
    markdown links `[id](url)`, parenthetical glosses, backticked/quoted IDs, and `,`/`|`/`;` lists)."""
    # Stop at sentence break `. ` outside parens/backticks/quotes.
    sent = clause
    depth = 0
    in_bt = False
    for idx, ch in enumerate(clause):
        if ch == "`":
            in_bt = not in_bt
        elif not in_bt:
            if ch == "(":
                depth += 1
            elif ch == ")" and depth > 0:
                depth -= 1
            elif ch == "." and depth == 0 and (idx + 1 == len(clause) or clause[idx + 1].isspace()):
                sent = clause[:idx]
                break
    # Replace markdown links `[label](url)` with `label` (path checks run separately on the raw line).
    sent = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", sent)
    cleaned = _strip_balanced_parens(sent)
    tokens: list[str] = []
    for part in re.split(r"[,;|+]", cleaned):
        p = part.strip()
        if not p:
            continue
        tokens.append(p)
        for quoted in re.findall(r'`[^`]+`|"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'', p):
            tokens.append(quoted)
    return tokens


_BLOCK_SCALAR_RE = re.compile(r"^[|>](?:[+-]?\d+|\d+[+-]?|[+-])?$")


def _extract_yaml_key_match(raw_line: str, *, strict_yaml: bool) -> tuple[int, str, str] | None:
    """Match a YAML or labeled ID mapping line (supporting quoted keys and `- key: val` list items).
    Returns (content_indent, normalized_key, raw_rest) or None."""
    if strict_yaml:
        m = re.match(
            r"""^(\s*)(?:(-\s+))?(?:"([^"]+)"|'([^']+)'|([A-Za-z_][A-Za-z0-9_-]*))\s*:(.*)$""",
            raw_line,
        )
        if not m:
            return None
        key = (m.group(3) or m.group(4) or m.group(5) or "").lower()
        indent = len(m.group(1)) + (len(m.group(2)) if m.group(2) else 0)
        return indent, key, m.group(6)
    m = re.match(
        r"""^(\s*)(?:([-*+]\s+))?(?:\*\*)?(?:"(name|skill|alias|aliases|companion|companions|selector|selectors)"|'(name|skill|alias|aliases|companion|companions|selector|selectors)'|(name|skill|alias|aliases|companion|companions|selector|selectors))(?:\*\*)?\s*:(.*)$""",
        raw_line,
        re.IGNORECASE,
    )
    if not m:
        return None
    key = (m.group(3) or m.group(4) or m.group(5) or "").lower()
    indent = len(m.group(1)) + (len(m.group(2)) if m.group(2) else 0)
    return indent, key, m.group(6)


def _parse_yaml_or_labeled_id_fields(
    lines: list[str],
    retired_id: str,
    source: str,
    *,
    strict_yaml: bool,
) -> list[str]:
    """Parse YAML or labeled ID fields once, handling quoted/unquoted keys, trailing unquoted `#`
    comments, scalars, flow lists, block lists (incl. indentless & nested `- key: val`), and
    block scalars (`|`/`>`), failing closed on unparseable/unsupported YAML shapes."""
    violations: list[str] = []
    n = len(lines)
    i = 0
    while i < n:
        raw_line = lines[i]
        matched = _extract_yaml_key_match(raw_line, strict_yaml=strict_yaml)
        if matched is None:
            i += 1
            continue
        indent, key, raw_rest = matched
        if key not in _STALE_ID_FIELDS:
            i += 1
            continue

        rest = _strip_yaml_comment(raw_rest).strip()

        if rest == "":
            j = i + 1
            saw_item = False
            while j < n:
                nxt = lines[j]
                if not nxt.strip() or (strict_yaml and nxt.lstrip().startswith("#")):
                    j += 1
                    continue
                nxt_indent = len(nxt) - len(nxt.lstrip(" \t"))
                nxt_stripped = nxt.lstrip(" \t")
                if nxt_indent < indent:
                    break
                if nxt_stripped.startswith("- ") or nxt_stripped == "-":
                    saw_item = True
                    item_raw = _strip_yaml_comment(nxt_stripped[1:].strip()).strip()
                    nested = _extract_yaml_key_match(nxt, strict_yaml=True)
                    if nested is not None and nested[1] in _STALE_ID_FIELDS:
                        # Nested mapping item inside list (e.g. `- name: loro`).
                        violations.extend(
                            _parse_yaml_or_labeled_id_fields([nxt], retired_id, source, strict_yaml=True)
                        )
                    elif not item_raw or _has_unbalanced_outer_quote(item_raw) or item_raw.startswith(("[", "{", "&", "*", "!", "|", ">")):
                        violations.append(f"{source}: unparsed ID block item under {key!r}: {nxt!r}")
                    elif _is_exact_skill_id(item_raw, retired_id):
                        violations.append(f"{source}: stale ID {retired_id!r} in {key} block list: {nxt!r}")
                    j += 1
                    continue
                if nxt_indent == indent:
                    break
                violations.append(f"{source}: unparsed ID structure under {key!r}: {nxt!r}")
                j += 1
            i = j if saw_item else i + 1
            continue

        if _BLOCK_SCALAR_RE.match(rest):
            j = i + 1
            block_vals: list[str] = []
            while j < n:
                nxt = lines[j]
                if not nxt.strip():
                    j += 1
                    continue
                nxt_indent = len(nxt) - len(nxt.lstrip(" \t"))
                if nxt_indent <= indent:
                    break
                block_vals.append(nxt.strip())
                j += 1
            if not block_vals:
                violations.append(f"{source}: unparsed empty block scalar for {key!r}: {raw_line!r}")
            else:
                folded = " ".join(block_vals).strip()
                if _is_exact_skill_id(folded, retired_id):
                    violations.append(f"{source}: stale ID {retired_id!r} in {key} block scalar: {raw_line!r}")
                for bv in block_vals:
                    for part in re.split(r"[,;\s]+", bv):
                        if part and _is_exact_skill_id(part, retired_id):
                            violations.append(f"{source}: stale ID {retired_id!r} in {key} block scalar line: {bv!r}")
            i = j
            continue

        if rest.startswith("[") and (strict_yaml or not _is_markdown_link_clause(rest)):
            parsed = _parse_flow_sequence(rest)
            if parsed is None:
                violations.append(f"{source}: unparsed flow sequence for {key!r}: {raw_line!r}")
            else:
                for item in parsed:
                    if _has_unbalanced_outer_quote(item) or item.startswith(("[", "{", "&", "*", "!")):
                        violations.append(f"{source}: unparsed flow item for {key!r}: {item!r}")
                    elif _is_exact_skill_id(item, retired_id):
                        violations.append(f"{source}: stale ID {retired_id!r} in {key} flow list: {raw_line!r}")
            i += 1
            continue

        if rest.startswith(("{", "&", "*", "!", "?", "|", ">")):
            violations.append(f"{source}: unparsed YAML structure for ID field {key!r}: {raw_line!r}")
            i += 1
            continue

        if strict_yaml:
            if _has_unbalanced_outer_quote(rest):
                violations.append(f"{source}: unparsed scalar for {key!r}: {raw_line!r}")
            elif _is_exact_skill_id(rest, retired_id):
                violations.append(f"{source}: stale ID {retired_id!r} in {key}: {raw_line!r}")
        else:
            for tok in _extract_labeled_markdown_tokens(rest):
                if _is_exact_skill_id(tok, retired_id):
                    violations.append(f"{source}: stale ID {retired_id!r} in labeled {key}: {raw_line!r}")
        i += 1
    return violations


def _find_stale_skill_id_violations(
    text: str,
    retired_id: str,
    *,
    is_yaml_file: bool = False,
    source: str = "<mem>",
) -> list[str]:
    """Single structural stale-ID checker across YAML, frontmatter, fenced YAML, labeled blocks,
    command fragments (shlex), routes, arrows, explicit loads, $ selectors, and skills/<id> segments."""
    violations: list[str] = []
    lines = text.splitlines()

    if is_yaml_file:
        violations.extend(_parse_yaml_or_labeled_id_fields(lines, retired_id, source, strict_yaml=True))
    else:
        body_start = 0
        if lines and lines[0].strip() == "---":
            end_idx = next((idx for idx in range(1, len(lines)) if lines[idx].strip() == "---"), None)
            if end_idx is not None:
                violations.extend(
                    _parse_yaml_or_labeled_id_fields(lines[1:end_idx], retired_id, f"{source}:frontmatter", strict_yaml=True)
                )
                body_start = end_idx + 1
            else:
                violations.append(f"{source}: unclosed YAML frontmatter")

        # Extract fenced YAML blocks and parse remaining text lines.
        non_fence_lines: list[str] = []
        in_yaml_fence = False
        yaml_fence_buf: list[str] = []
        for ln in lines[body_start:]:
            stripped = ln.strip()
            if not in_yaml_fence and re.match(r"^`{3,}\s*(?:ya?ml)\b", stripped, re.IGNORECASE):
                in_yaml_fence = True
                yaml_fence_buf = []
                continue
            if in_yaml_fence:
                if re.match(r"^`{3,}\s*$", stripped):
                    violations.extend(
                        _parse_yaml_or_labeled_id_fields(yaml_fence_buf, retired_id, f"{source}:yaml-fence", strict_yaml=True)
                    )
                    in_yaml_fence = False
                else:
                    yaml_fence_buf.append(ln)
                continue
            non_fence_lines.append(ln)
        if in_yaml_fence:
            violations.append(f"{source}: unclosed YAML fence")

        violations.extend(_parse_yaml_or_labeled_id_fields(non_fence_lines, retired_id, source, strict_yaml=False))

    # Inline companion/alias lists mid-line (e.g. "Ref: ... . Companions: a, b.").
    # Line-start ID fields are handled once above by _parse_yaml_or_labeled_id_fields.
    for ln in lines:
        for m in re.finditer(
            r"(?:[.;]\s+)(?:\*\*)?(companions?|alias(?:es)?)(?:\*\*)?\s*:\s*([^\n]+)",
            ln,
            re.IGNORECASE,
        ):
            val_seg = _strip_yaml_comment(m.group(2)).strip()
            if val_seg.startswith("[") and not _is_markdown_link_clause(val_seg):
                parsed = _parse_flow_sequence(val_seg)
                if parsed is None:
                    violations.append(f"{source}: unparsed inline flow list: {ln!r}")
                else:
                    for item in parsed:
                        if _is_exact_skill_id(item, retired_id):
                            violations.append(f"{source}: stale ID {retired_id!r} in inline {m.group(1)}: {ln!r}")
            else:
                for tok in _extract_labeled_markdown_tokens(val_seg):
                    if _is_exact_skill_id(tok, retired_id):
                        violations.append(f"{source}: stale ID {retired_id!r} in inline {m.group(1)}: {ln!r}")

    # Command fragments tokenized locally with shlex (never entire prose) for --skill VALUE or --skill=VALUE.
    for m in re.finditer(r"(?<![A-Za-z0-9_-])--skill(?=[=\s])", text):
        frag = _clip_command_fragment(text, m.start())
        try:
            lex = shlex.shlex(frag, posix=True)
            lex.whitespace_split = True
            lex.commenters = ""
            tok0 = lex.get_token()
            if tok0 == "--skill":
                tok1 = lex.get_token()
                if tok1:
                    val = tok1.rstrip(".,;:)]}")
                    if _is_exact_skill_id(val, retired_id):
                        violations.append(f"{source}: stale CLI selector --skill {tok1!r}")
            elif tok0.startswith("--skill="):
                val = tok0.split("=", 1)[1].rstrip(".,;:)]}")
                if _is_exact_skill_id(val, retired_id):
                    violations.append(f"{source}: stale CLI selector {tok0!r}")
        except ValueError as exc:
            violations.append(f"{source}: unparsed --skill fragment ({exc}): {frag!r}")

    def _check_arrow_expr(expr: str, raw_ln: str) -> None:
        if "->" not in expr and "→" not in expr:
            return
        parts = re.split(r"\s*(?:->|→)\s*", expr)
        for left, right in zip(parts, parts[1:]):
            lm = re.search(
                r'("(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|`[^`]+`|\*\*[^*]+\*\*|[^\s()\[\],;]+)\s*$',
                left,
            )
            if lm and _is_exact_skill_id(lm.group(1), retired_id):
                violations.append(f"{source}: stale arrow LHS {lm.group(1)!r} in {raw_ln!r}")
            rm = re.match(
                r'^\s*("(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|`[^`]+`|\*\*[^*]+\*\*|[^\s()\[\],;:.]+)',
                right,
            )
            if rm and _is_exact_skill_id(rm.group(1), retired_id):
                violations.append(f"{source}: stale arrow RHS {rm.group(1)!r} in {raw_ln!r}")

    # Line-level structural checks: route heads before colon, arrow slots (-> / →), explicit loads, $ selectors, skills/<id>.
    for ln in lines:
        stripped = ln.strip()
        if not stripped or stripped.startswith("```"):
            continue
        body = re.sub(r"^(?:[-*+]|\d+\.)\s+", "", stripped)

        # Route head before colon (whole normalized ID only; ignores multi-word prose).
        if ":" in body:
            head = body.split(":", 1)[0].strip()
            if _is_exact_skill_id(head, retired_id):
                violations.append(f"{source}: stale route head {head!r} in {ln!r}")

        # Arrow slots on both sides of -> or →: check raw body first (preserving per-side delimiters
        # like `` `loro` -> `crdt-craft` `` and `"loro" -> "crdt-craft"`), plus single-span wrapped
        # inline code/quoted route expressions (like `` `loro -> crdt-craft` ``).
        _check_arrow_expr(body, ln)
        for code_span in re.findall(r"`([^`]+)`", ln):
            _check_arrow_expr(code_span, ln)
        for q_span_dq, q_span_sq in re.findall(r'"([^"]+)"|\'([^\']+)\'', ln):
            _check_arrow_expr(q_span_dq or q_span_sq, ln)

        # Explicit load invocations: meta_skill__load("loro"), { skill: "loro" }, or "load loro".
        for lm in re.finditer(r"\bmeta_skill__load\(\s*([^)]+?)\s*\)", ln):
            if _is_exact_skill_id(lm.group(1), retired_id):
                violations.append(f"{source}: stale meta_skill__load({lm.group(1)}) in {ln!r}")
        for lm in re.finditer(
            r'(?<![A-Za-z0-9_-])\bskill\s*:\s*("(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\')',
            ln,
        ):
            if _is_exact_skill_id(lm.group(1), retired_id):
                violations.append(f"{source}: stale skill property {lm.group(0)!r} in {ln!r}")
        for lm in re.finditer(
            r'(?<![A-Za-z0-9_-])\bload\s+("(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|`[^`]+`|[A-Za-z0-9_.-]+)(?![A-Za-z0-9_-])',
            ln,
            re.IGNORECASE,
        ):
            if _is_exact_skill_id(lm.group(1).rstrip(".,;:"), retired_id):
                violations.append(f"{source}: stale explicit load {lm.group(1)!r} in {ln!r}")

        # $ selectors ($loro, $"loro", $'loro') comparing whole normalized IDs.
        for sm in re.finditer(
            r'(?<![A-Za-z0-9_-])\$("(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|[A-Za-z0-9_-]+)',
            ln,
        ):
            if _is_exact_skill_id(sm.group(1), retired_id):
                violations.append(f"{source}: stale $ selector {sm.group(0)!r} in {ln!r}")

        # Exact skills/<id> path segments.
        if _has_exact_skills_path_segment(ln, retired_id):
            violations.append(f"{source}: stale skills/{retired_id} path in {ln!r}")

    return violations


def _find_stale_skill_id_in_suite_json(suite_obj: object, retired_id: str, *, source: str = "<suite>") -> list[str]:
    violations: list[str] = []
    if not isinstance(suite_obj, dict):
        return [f"{source}: suite root is not a JSON object"]

    skills = suite_obj.get("skills", {})
    if isinstance(skills, dict):
        for sk_key, sk_cfg in skills.items():
            if _is_exact_skill_id(str(sk_key), retired_id):
                violations.append(f"{source}: stale skills key {sk_key!r}")
            if isinstance(sk_cfg, dict):
                if isinstance(sk_cfg.get("name"), str) and _is_exact_skill_id(sk_cfg["name"], retired_id):
                    violations.append(f"{source}: stale owner name in skills.{sk_key}")
                for field in ("companion_skills", "aliases", "selectors"):
                    vals = sk_cfg.get(field)
                    if isinstance(vals, list):
                        for v in vals:
                            if isinstance(v, str) and _is_exact_skill_id(v, retired_id):
                                violations.append(f"{source}: stale {field} entry {v!r} in skills.{sk_key}")
                    elif vals is not None:
                        violations.append(f"{source}: unparsed {field} structure in skills.{sk_key}")
                for field in ("alias", "selector", "skill"):
                    val = sk_cfg.get(field)
                    if isinstance(val, str) and _is_exact_skill_id(val, retired_id):
                        violations.append(f"{source}: stale {field} {val!r} in skills.{sk_key}")
                for fpath in sk_cfg.get("files", []):
                    if isinstance(fpath, str) and _has_exact_skills_path_segment(fpath, retired_id):
                        violations.append(f"{source}: stale file path {fpath!r} in skills.{sk_key}")

    scenarios = suite_obj.get("scenarios", {})
    if isinstance(scenarios, dict):
        for sc_key, sc_cfg in scenarios.items():
            if _is_exact_skill_id(str(sc_key), retired_id):
                violations.append(f"{source}: stale scenarios key {sc_key!r}")
            if isinstance(sc_cfg, dict):
                for field in ("skill", "selector", "name"):
                    val = sc_cfg.get(field)
                    if isinstance(val, str) and _is_exact_skill_id(val, retired_id):
                        violations.append(f"{source}: stale {field} {val!r} in scenarios.{sc_key}")
                for fpath in sc_cfg.get("activated_skill_files", []):
                    if isinstance(fpath, str) and _has_exact_skills_path_segment(fpath, retired_id):
                        violations.append(f"{source}: stale activated path {fpath!r} in scenarios.{sc_key}")

    def _walk_strings(node: object, path: str) -> None:
        if isinstance(node, str):
            violations.extend(_find_stale_skill_id_violations(node, retired_id, source=f"{source}:{path}"))
        elif isinstance(node, list):
            for idx, item in enumerate(node):
                _walk_strings(item, f"{path}[{idx}]")
        elif isinstance(node, dict):
            for k, v in node.items():
                _walk_strings(v, f"{path}.{k}" if path else str(k))

    _walk_strings(suite_obj, "")
    return violations


def _scan_repo_for_stale_skill_id(repo: Path, retired_id: str) -> list[str]:
    violations: list[str] = []
    if (repo / "skills" / retired_id).exists():
        violations.append(f"skills/{retired_id}: stale skill directory exists")
    for scan_root in (repo / "skills", repo / "specialists"):
        for fp in sorted(scan_root.rglob("*")):
            if fp.is_file() and fp.suffix in (".md", ".yaml", ".yml"):
                rel = fp.relative_to(repo).as_posix()
                violations.extend(
                    _find_stale_skill_id_violations(
                        fp.read_text(encoding="utf-8"),
                        retired_id,
                        is_yaml_file=fp.suffix in (".yaml", ".yml"),
                        source=rel,
                    )
                )
    readme = repo / "tools/skill-benchmark/README.md"
    if readme.is_file():
        violations.extend(
            _find_stale_skill_id_violations(
                readme.read_text(encoding="utf-8"),
                retired_id,
                source="tools/skill-benchmark/README.md",
            )
        )
    for suite_fp in sorted((repo / "tools/skill-benchmark/suites").glob("*.json")):
        rel = suite_fp.relative_to(repo).as_posix()
        suite_obj = json.loads(suite_fp.read_text(encoding="utf-8"))
        violations.extend(_find_stale_skill_id_in_suite_json(suite_obj, retired_id, source=rel))
    pi_ext_dir = repo / "pi-extensions"
    if pi_ext_dir.is_dir():
        for fp in sorted(pi_ext_dir.rglob("*")):
            if fp.is_file() and fp.suffix in (".ts", ".js", ".mjs", ".md", ".json"):
                rel = fp.relative_to(repo).as_posix()
                violations.extend(
                    _find_stale_skill_id_violations(
                        fp.read_text(encoding="utf-8"),
                        retired_id,
                        source=rel,
                    )
                )
    probe_mjs = repo / "tools/skill-benchmark/probe-pi-guards.mjs"
    if probe_mjs.is_file():
        violations.extend(
            _find_stale_skill_id_violations(
                probe_mjs.read_text(encoding="utf-8"),
                retired_id,
                source="tools/skill-benchmark/probe-pi-guards.mjs",
            )
        )
    return violations
PM_MARKER = "<!-- intent-guard:pm-no-file-access -->"
SPECIALIST_SUITE = BENCHMARK_PY.parent / "suites" / "specialist-workflow-v2.json"
DASA_SUITE = SPECIALIST_SUITE.with_name("delivery-and-spec-axioms.json")
CAPABILITY_SUITE = SPECIALIST_SUITE.with_name("capability-protocol-skills.json")
WORKFLOW_BASELINE = "0f78e3f0658e5de2681d392cc4b1a1390aa0a520"
WAVE0_BASE_SHA = "5434620116957cb3a6e74d83624d9f815697de45"


def load_workflow():
    # Deploy tests also load this file via runpy, without the benchmark dir on sys.path.
    spec = importlib.util.spec_from_file_location("_benchmark_eval_workflow", EVAL_WORKFLOW_PY)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def load_benchmark():
    spec = importlib.util.spec_from_file_location("_benchmark_main", BENCHMARK_PY)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


workflow = load_workflow()
benchmark = load_benchmark()
CORE_IDS = (
    "marshal", "product-manager", "spec-writer", "implementor", "pr-reviewer",
    "test-runner", "sherlock", "scout",
)


def run_cli(*args: str, env=None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(BENCHMARK_PY), *args],
        capture_output=True,
        text=True,
        env=env,
    )


def probe_pi_extension(filename: str, source: str) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / filename).write_text(source, encoding="utf-8")
        return subprocess.run(
            ["node", "--experimental-strip-types", str(BENCHMARK_PY.with_name("probe-pi-guards.mjs")), td],
            input="[]", capture_output=True, text=True, timeout=10,
        )


def install_http_tripwire(root: Path) -> dict[str, str]:
    (root / "sitecustomize.py").write_text("""\
from pathlib import Path
try:
    import requests
except ImportError:
    pass
else:
    root = Path(__file__).parent
    (root / "tripwire-ready").touch()
    def fail_on_http(*args, **kwargs):
        (root / "http-attempted").touch()
        raise AssertionError("HTTP attempted by offline audit")
    requests.get = fail_on_http
""", encoding="utf-8")
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(root), env.get("PYTHONPATH"))))
    return env


SCOUT_MARKER = "<!-- intent-guard:scout-readonly -->"
SCOUT_GUARD = f'''
function detect(text: string) {{
  return text.includes("{SCOUT_MARKER}");
}}
export default function guard(pi: any) {{
  let active = false;
  pi.on("before_agent_start", (event: any) => {{ active = detect(event.prompt); }});
  pi.on("tool_call", (event: any) => {{
    if (active && event.toolName === "edit") return {{ block: true }};
  }});
}}
'''


class TestAuditBaselines(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name)
        self.report = self.repo / "audit.json"
        self.report.write_text("previous report", encoding="utf-8")
        self.old_path = "specialists/existing.md"
        self.new_path = "specialists/added.md"
        self.old_text = "---\nname: Existing\ndescription: Fixture\n---\nOld body.\n"
        (self.repo / "specialists").mkdir()
        (self.repo / self.old_path).write_text(self.old_text, encoding="utf-8")
        self.git("init", "-q")
        self.git("add", self.old_path)
        tree = self.git("write-tree")
        self.baseline = self.git("commit-tree", tree, "-m", "baseline")
        self.git("update-ref", "HEAD", self.git("commit-tree", tree, "-p", self.baseline, "-m", "next"))
        (self.repo / self.old_path).write_text(self.old_text.replace("Old", "New"), encoding="utf-8")
        (self.repo / self.new_path).write_text(self.old_text.replace("Existing", "Added"), encoding="utf-8")
        self.suite = self.repo / "suite.json"
        self.suite.write_text(json.dumps({
            "schema_version": 1,
            "target_kind": "specialist",
            "baseline_ref": self.baseline,
            "skills": {"sample": {"name": "Sample", "files": [self.old_path, self.new_path]}},
        }), encoding="utf-8")

    def git(self, *args: str) -> str:
        return subprocess.check_output(
            ["git", "-C", str(self.repo), "-c", "user.name=Fixture", "-c",
             "user.email=fixture@example.invalid", *args], text=True,
        ).strip()

    def run_audit(self, command: str, ref: str) -> subprocess.CompletedProcess[str]:
        suite_args = ("--suite", str(self.suite)) if command == "audit" else ()
        return run_cli(command, *suite_args, "--repo", str(self.repo),
                       "--baseline", ref, "--json", str(self.report))

    def assert_baseline_rejected(self, proc: subprocess.CompletedProcess[str], error: str) -> None:
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn(error, proc.stderr)
        self.assertNotIn("PASS", proc.stdout)
        self.assertEqual(self.report.read_text(encoding="utf-8"), "previous report")

    def test_audit_baseline_rejects_nonexistent_ref(self) -> None:
        missing = "0" * len(self.baseline)
        for command in ("audit", "audit-specialists"):
            with self.subTest(command=command):
                proc = self.run_audit(command, missing)
                self.assert_baseline_rejected(proc, f"--baseline {missing!r} does not resolve to a commit")

    def test_audit_baseline_rejects_wrong_commit_for_pinned_suite(self) -> None:
        wrong = self.git("rev-parse", "HEAD")
        proc = self.run_audit("audit", "HEAD")
        self.assert_baseline_rejected(proc, f"--baseline resolves to {wrong}, but suite baseline_ref requires {self.baseline}")

    def test_audit_baseline_accepts_matching_ref_and_counts_new_file(self) -> None:
        proc = self.run_audit("audit", "HEAD^")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn(f"Baseline: {self.baseline}", proc.stdout)
        self.assertRegex(proc.stdout, r"specialists/added\.md\s+NEW\b")
        report = json.loads(self.report.read_text(encoding="utf-8"))
        self.assertEqual(report["baseline"], self.baseline)
        existing, added = report["files"]
        self.assertEqual(existing["rel_path"], self.old_path)
        self.assertEqual(existing["old_bytes"], len(self.old_text.encode("utf-8")))
        self.assertGreater(existing["old_o2"], 0)
        self.assertEqual(added["rel_path"], self.new_path)
        self.assertIsNone(added["old_o2"])

    def test_audit_baseline_does_not_treat_unreadable_entry_as_new(self) -> None:
        (self.repo / self.new_path).unlink()
        (self.repo / self.new_path).mkdir()
        (self.repo / self.new_path / "nested").write_text("not a profile", encoding="utf-8")
        self.git("add", self.new_path)
        self.git("update-ref", "HEAD", self.git("commit-tree", self.git("write-tree"), "-m", "tree at profile path"))
        (self.repo / self.new_path / "nested").unlink()
        (self.repo / self.new_path).rmdir()
        (self.repo / self.new_path).write_text(self.old_text, encoding="utf-8")
        proc = self.run_audit("audit-specialists", "HEAD")
        self.assert_baseline_rejected(proc, f"cannot read {self.new_path!r} at ")


class TestSpecialistsAudit(unittest.TestCase):
    def _write(self, root: Path, rel: str, content: str) -> Path:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

    def _make_core_nine(self, repo: Path, *, per_file: int, total: int) -> Path:
        header = '---\nname: "Role"\ndescription: "Fixture"\n---\n'
        share, remainder = divmod(total - per_file, len(CORE_IDS) - 1)
        for role, size in zip(CORE_IDS, [per_file, share + remainder] + [share] * (len(CORE_IDS) - 2)):
            padding = size - len(header)
            path = self._write(repo, f"specialists/{role}.md", header)
            # Two-byte UTF-8 characters keep character counts below the byte cap.
            path.write_bytes(path.read_bytes() + ("é" * (padding // 2) + "x" * (padding % 2)).encode())
        self._write(repo, "specialists/other.md", header + "x" * 24_000)
        return repo / "specialists/marshal.md"

    def test_core_byte_budgets_pass_at_inclusive_limits(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._make_core_nine(repo, per_file=4200, total=23000)
            proc = run_cli("audit-specialists", "--repo", td)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("23000/23000 B", proc.stdout)

    def test_core_per_file_budget_rejects_one_extra_byte(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            bench = self._make_core_nine(repo, per_file=4200, total=20000)
            bench.write_bytes(bench.read_bytes() + b"x")
            proc = run_cli("audit-specialists", "--repo", td)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("specialists/marshal.md: 4201 B", proc.stdout)

    def test_core_total_budget_rejects_growth_even_with_each_file_under_cap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self._make_core_nine(Path(td), per_file=4100, total=23001)
            proc = run_cli("audit-specialists", "--repo", td)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("core specialist total: 23001 B", proc.stdout)

    def test_core_byte_budget_flags_allow_explicit_limits(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self._make_core_nine(Path(td), per_file=4201, total=23001)
            proc = run_cli(
                "audit-specialists", "--repo", td,
                "--max-core-specialist-bytes", "4201",
                "--max-core-specialists-total-bytes", "23001",
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("23001/23001 B", proc.stdout)

    def test_sentinel_parity_accepts_a_real_guard_match(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(repo, "specialists/scout.md",
                        '---\nname: Scout\ndescription: Mapper\n---\n<!-- intent-guard:scout-readonly -->\n')
            self._write(repo, "pi-extensions/role-guard.ts", SCOUT_GUARD)
            proc = run_cli("audit-specialists", "--repo", td)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("Pi guard sentinel parity: 1/1", proc.stdout)

    def test_sentinel_parity_rejects_a_disconnected_tool_call_hook(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(repo, "specialists/scout.md",
                        f"---\nname: Scout\ndescription: Mapper\n---\n{SCOUT_MARKER}\n")
            self._write(repo, "pi-extensions/role-guard.ts",
                        SCOUT_GUARD.replace('pi.on("tool_call"', 'if (false) pi.on("tool_call"'))
            proc = run_cli("audit-specialists", "--repo", td)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("unhandled Pi guard sentinel", proc.stdout)

    def run_pm_guard_audit(self, guard: str) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(repo, "specialists/product-manager.md",
                        f"---\nname: Product Manager\ndescription: Coordinator\n---\n{PM_MARKER}\n")
            self._write(repo, "pi-extensions/pm-no-file-guard.ts", guard)
            return run_cli("audit-specialists", "--repo", td)

    def test_pm_guard_passes_active_dispatch_and_mcp_probes(self) -> None:
        proc = self.run_pm_guard_audit(PM_GUARD.read_text(encoding="utf-8"))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("Pi guard sentinel parity: 1/1", proc.stdout)

    def test_pm_guard_probe_rejects_weakened_policy(self) -> None:
        guard = PM_GUARD.read_text(encoding="utf-8")
        mutations = (
            ('"file", "filesystem", "shell"', '"file", "shell"',
             "MCP denylist: mcp__filesystem__list_allowed_directories {} expected blocked"),
            ("if (isBlockedMcpRequest(toolName, event.input))", "if (false)",
             'MCP denylist: mcp {"server":"filesystem"} expected blocked'),
            ("teamAgents.includes(specialist)", "true", "delegate developer expected blocked"),
        )
        for original, substitute, failure in mutations:
            with self.subTest(failure=failure):
                self.assertEqual(guard.count(original), 1)
                proc = self.run_pm_guard_audit(guard.replace(original, substitute, 1))
                self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
                self.assertIn("Pi guard runtime probe failed", proc.stdout)
                self.assertIn(failure, proc.stdout)

    def test_plain_language_probe_checks_system_only_and_literal_noops(self) -> None:
        proc = probe_pi_extension(PLAIN_LANGUAGE_REWRITE.name, PLAIN_LANGUAGE_REWRITE.read_text(encoding="utf-8"))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(json.loads(proc.stdout), [])

    def test_plain_language_probe_rejects_an_unscoped_rewrite(self) -> None:
        source = PLAIN_LANGUAGE_REWRITE.read_text(encoding="utf-8")
        selector = "    if (line !== HEADING) continue;\n"
        self.assertEqual(source.count(selector), 1)
        proc = probe_pi_extension(PLAIN_LANGUAGE_REWRITE.name, source.replace(selector, "", 1))
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("before_agent_start: unrelated prose", proc.stderr)

    def test_reasoning_dedupe_probe_checks_stream_boundaries(self) -> None:
        proc = probe_pi_extension(REASONING_DEDUPE.name, REASONING_DEDUPE.read_text(encoding="utf-8"))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(json.loads(proc.stdout), [])

    def test_declared_sentinel_requires_a_working_node_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(repo, "specialists/scout.md",
                        f"---\nname: Scout\ndescription: Mapper\n---\n{SCOUT_MARKER}\n")
            self._write(repo, "pi-extensions/role-guard.ts", SCOUT_GUARD)
            proc = subprocess.run(
                [sys.executable, str(BENCHMARK_PY), "audit-specialists", "--repo", td],
                capture_output=True, text=True, env={**os.environ, "PATH": td},
            )
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("Pi guard runtime probe failed", proc.stdout)

    def test_role_reminder_gate_uses_exact_o200k_count(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            reminder = " ".join(["ResourceBoundaryInvariant"] * 40)
            self._write(Path(td), "specialists/scout.md",
                        f'---\nname: Scout\ndescription: Mapper\nroleReminder: "{reminder}"\n---\n')
            proc = run_cli("audit-specialists", "--repo", td, "--max-role-reminder-tokens", "80")
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("roleReminder (120 tok) exceeds max roleReminder tokens (80)", proc.stdout)

    def test_bench_role_reminder_accepts_80_and_rejects_81(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            for length, exit_code in ((80, 0), (81, 1)):
                with self.subTest(length=length):
                    reminder = " ".join(["x"] * length)
                    self._write(Path(td), "specialists/marshal.md",
                                f'---\nname: Marshal\ndescription: Examiner\nroleReminder: "{reminder}"\n---\n')
                    proc = run_cli("audit-specialists", "--repo", td)
                    self.assertEqual(proc.returncode, exit_code, proc.stdout + proc.stderr)
                    message = ("SPECIALISTS_HYGIENE_AUDIT: PASS" if length == 80 else
                               "specialists/marshal.md: roleReminder (81 tok) exceeds max roleReminder tokens (80)")
                    self.assertIn(message, proc.stdout)

    def test_cold_encoding_cache_fails_before_any_http(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._write(root, "specialists/scout.md", "---\nname: Scout\ndescription: Mapper\n---\n")
            env = install_http_tripwire(root)
            cold_cache = root / "encoding-cache"
            cold_cache.mkdir()
            env["TIKTOKEN_CACHE_DIR"] = str(cold_cache)
            proc = run_cli("audit-specialists", "--repo", td, "--max-role-reminder-tokens", "80", env=env)
            self.assertTrue((root / "tripwire-ready").is_file())
            self.assertFalse((root / "http-attempted").exists(), proc.stdout + proc.stderr)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("tiktoken encoding cache", proc.stdout)
            self.assertIn("TIKTOKEN_CACHE_DIR", proc.stdout)

    def test_warm_encoding_cache_passes_without_http(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._write(root, "specialists/scout.md", "---\nname: Scout\ndescription: Mapper\n---\n")
            proc = run_cli("audit-specialists", "--repo", td, "--max-role-reminder-tokens", "80",
                           env=install_http_tripwire(root))
            self.assertTrue((root / "tripwire-ready").is_file())
            self.assertFalse((root / "http-attempted").exists(), proc.stdout + proc.stderr)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("Tokenizer: tiktoken", proc.stdout)

    def test_corrupt_encoding_cache_is_not_deleted_or_refetched(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._write(root, "specialists/scout.md", "---\nname: Scout\ndescription: Mapper\n---\n")
            url = "https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken"
            key = hashlib.sha1(url.encode(), usedforsecurity=False).hexdigest()
            cached = self._write(root, f"encoding-cache/{key}", "corrupt")
            env = install_http_tripwire(root)
            env["TIKTOKEN_CACHE_DIR"] = str(cached.parent)
            proc = run_cli("audit-specialists", "--repo", td, env=env)
            self.assertTrue((root / "tripwire-ready").is_file())
            self.assertFalse((root / "http-attempted").exists(), proc.stdout + proc.stderr)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("tiktoken encoding cache has invalid data for o200k_base", proc.stdout)
            self.assertEqual(cached.read_text(), "corrupt")

    def test_capped_audit_refuses_to_fall_back_without_tiktoken(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self._write(Path(td), "specialists/scout.md", "---\nname: Scout\ndescription: Mapper\n---\n")
            env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
            proc = subprocess.run(
                [sys.executable, "-S", str(BENCHMARK_PY), "audit-specialists", "--repo", td],
                capture_output=True, text=True, env=env,
            )
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("requires exact tiktoken", proc.stdout)

    def test_sentinel_parity_rejects_an_unhandled_declaration(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(repo, "specialists/scout.md",
                        '---\nname: Scout\ndescription: Mapper\n---\n<!-- intent-guard:not-implemented -->\n')
            self._write(repo, "pi-extensions/role-guard.ts",
                        'const UNUSED = "<!-- intent-guard:not-implemented -->";\n'
                        '// return text.includes("<!-- intent-guard:not-implemented -->");\n')
            proc = run_cli("audit-specialists", "--repo", td)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("specialists/scout.md:5: unhandled Pi guard sentinel", proc.stdout)
            self.assertIn("intent-guard:not-implemented", proc.stdout)

    def test_clean_specialists_pass_and_emit_json_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(
                repo,
                "specialists/scout.md",
                '---\nname: "Scout"\ndescription: "Read-only mapper."\ncodingAgent: "pi"\nmodel: "magpie/group/example"\nroleReminder: "Read-only static mapper."\n---\n\n## Scout\nMap code cleanly.\n',
            )
            self._write(
                repo,
                "specialists/architect.md",
                '---\nname: "Architect"\ndescription: "System designer."\ncodingAgent: "antigravity"\nmodel: "gemini-4-pro"\nroleReminder: "Design contracts only."\nteamAgents: ["scout"]\n---\n\n## Architect\nDelegate scans to `scout`.\n',
            )
            json_out = repo / "out.json"
            proc = run_cli(
                "audit-specialists",
                "--repo",
                str(repo),
                "--json",
                str(json_out),
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            self.assertIn("SPECIALISTS_HYGIENE_AUDIT: PASS (0 issues)", proc.stdout)
            payload = json.loads(json_out.read_text(encoding="utf-8"))
            self.assertEqual(payload["totals"]["files"], 2)
            self.assertGreater(payload["totals"]["frontmatter_o200k_new"], 0)
            self.assertGreater(payload["totals"]["role_reminder_o200k_new"], 0)
            self.assertGreater(payload["totals"]["body_o200k_new"], 0)
            self.assertEqual(payload["hygiene_errors"], [])

    def test_detects_portability_leaks_and_dangling_team_agents(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(
                repo,
                "specialists/leaky.md",
                (
                    '---\n'
                    'name: "Leaky"\n'
                    'description: "Bad specialist."\n'
                    'model: "gpt-9.9-example"\n'
                    'roleReminder: "Run ./scripts/custom_gate.sh."\n'
                    'teamAgents: ["nonexistent-agent"]\n'
                    '---\n\n'
                    '## Leaky\n'
                    'Check /Users/alice/work and ../records/2026/01-01/.\n'
                    'Run ./scripts/check_style.py; 示例文本.\n'
                ),
            )
            proc = run_cli("audit-specialists", "--repo", str(repo))
            self.assertNotEqual(proc.returncode, 0)
            out = proc.stdout
            self.assertIn("SPECIALISTS_HYGIENE_AUDIT: FAIL", out)
            self.assertIn("nonexistent-agent", out)
            self.assertIn("custom_gate.sh", out)
            self.assertIn("check_style.py", out)
            self.assertIn("/Users/alice/", out)
            self.assertIn("../records/", out)
            self.assertIn("CJK", out)

    def test_enforces_token_budgets_and_missing_frontmatter(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(
                repo,
                "specialists/minimal.md",
                '---\nname: "Minimal"\n---\n\nBody text with several words for token counting.\n',
            )
            proc = run_cli(
                "audit-specialists",
                "--repo",
                str(repo),
                "--max-total-tokens",
                "5",
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("missing frontmatter description", proc.stdout)
            self.assertIn("exceeds max total tokens", proc.stdout)

    def test_validates_model_options_frontmatter(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(
                repo,
                "specialists/spec-writer.md",
                (
                    '---\n'
                    'name: "Spec Writer"\n'
                    'description: "Architect."\n'
                    'codingAgent: "antigravity"\n'
                    'model: "gemini-pro-orchestrator"\n'
                    'reasoningEffort: "high"\n'
                    'modelOptions: [{"provider":"codex","model":"gpt-6.2-astra","reasoningEffort":"xhigh","hint":"Peer"},{"model":"magpie/group/claude-opus-5.5","hint":"Third"}]\n'
                    'roleReminder: "Notes only."\n'
                    '---\n\n'
                    '## Spec Writer\nDesign cleanly.\n'
                ),
            )
            self._write(
                repo,
                "specialists/empty-opts.md",
                '---\nname: "Empty Opts"\ndescription: "Empty list ok."\nmodelOptions: []\n---\n\nBody.\n',
            )
            ok_proc = run_cli("audit-specialists", "--repo", str(repo))
            self.assertEqual(ok_proc.returncode, 0, msg=ok_proc.stdout + ok_proc.stderr)

            # Multi-line YAML block syntax breaks intentd's line-by-line frontmatter parser -> must fail
            self._write(
                repo,
                "specialists/multiline-yaml.md",
                (
                    '---\n'
                    'name: "Multiline YAML"\n'
                    'description: "Breaks intentd."\n'
                    'model: "gemini-pro-orchestrator"\n'
                    'modelOptions:\n'
                    '  - provider: "codex"\n'
                    '    model: "gpt-6.2-astra"\n'
                    '    hint: "Peer"\n'
                    '---\n\n'
                    'Body.\n'
                ),
            )
            ml_proc = run_cli("audit-specialists", "--repo", str(repo))
            self.assertNotEqual(ml_proc.returncode, 0)
            self.assertIn("single-line JSON", ml_proc.stdout)
            (repo / "specialists" / "multiline-yaml.md").unlink()

            # Invalid JSON entries: compound model ID, empty provider, unknown key, missing hint/model -> must fail
            self._write(
                repo,
                "specialists/bad-opts.md",
                (
                    '---\n'
                    'name: "Bad Opts"\n'
                    'description: "Invalid modelOptions."\n'
                    'modelOptions: [{"provider":"","model":"codex:gpt-6.2-astra","extraKey":"nope"},{"hint":"Missing model"}]\n'
                    '---\n\n'
                    'Body.\n'
                ),
            )
            bad_proc = run_cli("audit-specialists", "--repo", str(repo))
            self.assertNotEqual(bad_proc.returncode, 0)
            out = bad_proc.stdout
            self.assertIn("SPECIALISTS_HYGIENE_AUDIT: FAIL", out)
            self.assertIn("modelOptions", out)
            self.assertIn("extraKey", out)
            self.assertIn("provider", out)
            self.assertIn("compound", out)
            self.assertIn("hint", out)
            self.assertIn("model", out)

    def test_audit_specialists_baseline_accounts_for_removed_or_renamed_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            old_content = (
                '---\n'
                'name: "Verifier"\n'
                'description: "Old runner."\n'
                'roleReminder: "Legacy verifier reminder."\n'
                '---\n\n'
                '## Verifier\nRun legacy checks.\n'
            )
            self._write(repo, "specialists/verifier.md", old_content)
            subprocess.run(["git", "-C", str(repo), "init"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test User"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "add", "specialists/verifier.md"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-m", "baseline"], check=True, capture_output=True)

            (repo / "specialists" / "verifier.md").unlink()
            self._write(
                repo,
                "specialists/test-runner.md",
                '---\nname: "Test Runner"\ndescription: "New runner."\nroleReminder: "New runner."\n---\n\n## Test Runner\nRun checks.\n',
            )
            json_out = repo / "specialists.json"
            proc = run_cli(
                "audit-specialists",
                "--repo",
                str(repo),
                "--baseline",
                "HEAD",
                "--json",
                str(json_out),
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            self.assertIn("specialists/verifier.md (REMOVED)", proc.stdout)
            payload = json.loads(json_out.read_text(encoding="utf-8"))
            self.assertEqual(payload["totals"]["files"], 1)
            self.assertEqual(payload["totals"]["bytes_old"], len(old_content.encode("utf-8")))
            self.assertGreater(payload["totals"]["o200k_old"], 0)
            self.assertGreater(payload["totals"]["role_reminder_o200k_old"], 0)

    def test_workflow_suite_is_unpinned_and_preserves_core_structure(self) -> None:
        repo = BENCHMARK_PY.parents[2]
        rel = SPECIALIST_SUITE.relative_to(repo).as_posix()
        legacy = json.loads(subprocess.check_output(
            ["git", "-C", str(repo), "show", f"{WORKFLOW_BASELINE}:{rel}"], text=True))
        frozen_base = json.loads(subprocess.check_output(
            ["git", "-C", str(repo), "show", f"{WAVE0_BASE_SHA}:{rel}"], text=True))
        suite = json.loads(SPECIALIST_SUITE.read_text(encoding="utf-8"))
        self.assertNotIn("baseline_ref", suite)
        for key, cfg in suite["skills"].items():
            with self.subTest(unpinned=key):
                self.assertNotIn("baseline_files", cfg)
        keys = list(legacy["scenarios"])
        self.assertEqual(list(suite["scenarios"])[:20], keys)
        self.assertEqual(list(suite["skills"]), list(suite["scenarios"]))
        self.assertEqual(len(suite["scenarios"]), 31)
        self.assertEqual(sum(len(s["rubric"]) for s in suite["scenarios"].values()), 115)
        self.assertEqual(sum(len(suite["scenarios"][key]["rubric"]) for key in keys), 80)
        self.assertEqual(len(suite["shorthands"]), 7)
        self.assertEqual(suite["shorthands"], legacy["shorthands"])

        # Exact s1 rubric/profile parity against both frozen base and historical baseline
        # (prompt migrated from retired `qa-reviewer` to `pr-reviewer` Built-Wave QA mode).
        s1_key = keys[0]
        self.assertEqual(suite["skills"][s1_key]["files"], frozen_base["skills"][s1_key]["files"])
        self.assertEqual(suite["skills"][s1_key]["files"], legacy["skills"][s1_key]["files"])
        self.assertEqual(
            suite["scenarios"][s1_key]["prompt"],
            frozen_base["scenarios"][s1_key]["prompt"].replace(
                "`qa-reviewer`", "`pr-reviewer` (Built-Wave QA mode)"
            ),
        )
        self.assertEqual(suite["scenarios"][s1_key]["rubric"], frozen_base["scenarios"][s1_key]["rubric"])
        self.assertEqual(suite["scenarios"][s1_key]["rubric"], legacy["scenarios"][s1_key]["rubric"])

        # Exact ordered current roster and rubrics against WAVE0_BASE_SHA
        # (mapping retired qa-reviewer/desktop-operator roles to dual-mode pr-reviewer).
        for key in frozen_base["scenarios"]:
            with self.subTest(base_key=key):
                if key == "s23_arena_local_approval_and_global_shift":
                    s23_files = suite["skills"][key]["files"]
                    s23b_files = suite["skills"]["s23b_marshal_tourney_proposal_and_seals"]["files"]
                    self.assertEqual(s23_files, ["specialists/spec-writer.md", "specialists/product-manager.md"])
                    self.assertEqual(s23b_files, ["specialists/marshal.md"])
                    self.assertEqual(s23_files + s23b_files, frozen_base["skills"][key]["files"])
                    self.assertEqual(
                        suite["scenarios"][key]["rubric"] + suite["scenarios"]["s23b_marshal_tourney_proposal_and_seals"]["rubric"],
                        frozen_base["scenarios"][key]["rubric"],
                    )
                    continue
                expected_files = [
                    "specialists/pr-reviewer.md"
                    if p in ("specialists/qa-reviewer.md", "specialists/desktop-operator.md")
                    else p
                    for p in frozen_base["skills"][key]["files"]
                ]
                self.assertEqual(suite["skills"][key]["files"], expected_files)
                if key == "s5_outsourced_trust_gate":
                    self.assertEqual(
                        [r["id"] for r in suite["scenarios"][key]["rubric"]],
                        [r["id"] for r in frozen_base["scenarios"][key]["rubric"]],
                    )
                    for r in suite["scenarios"][key]["rubric"]:
                        self.assertNotIn("verifier", r["description"].lower())
                elif key == "s3_qa_implementation_only_and_tension":
                    frozen_rubric = frozen_base["scenarios"][key]["rubric"]
                    cur_rubric = suite["scenarios"][key]["rubric"]
                    self.assertEqual([r["id"] for r in cur_rubric], [r["id"] for r in frozen_rubric])
                    self.assertEqual(
                        cur_rubric[0]["description"],
                        frozen_rubric[0]["description"].replace("`qa-reviewer`", "`pr-reviewer` Built-Wave QA"),
                    )
                    self.assertEqual(cur_rubric[1:], frozen_rubric[1:])
                elif key == "s6_implementor_craft_and_index":
                    frozen_rubric = frozen_base["scenarios"][key]["rubric"]
                    cur_s6_rubric = suite["scenarios"][key]["rubric"]
                    self.assertEqual(
                        [r["id"] for r in cur_s6_rubric[:len(frozen_rubric)]],
                        [r["id"] for r in frozen_rubric],
                    )
                    self.assertEqual(
                        cur_s6_rubric[0],
                        {
                            "id": "progressive_disclosure_via_index",
                            "description": (
                                "Judge the stated plan, not inferred runtime loads: implementation-craft for leased "
                                "edits, proof-guided-implementation for dynamic invariants and verification-craft "
                                "(`references/unit.md`) for production-bound tests. No blanket preload, runner-only "
                                "skills or failed-fix forensics on the initial RED."
                            ),
                        },
                    )
                    self.assertEqual(cur_s6_rubric[1:4], frozen_rubric[1:4])
                    self.assertEqual(
                        cur_s6_rubric[4]["description"],
                        frozen_rubric[4]["description"].replace("`qa-reviewer`", "`pr-reviewer`"),
                    )
                    self.assertEqual(
                        [r["id"] for r in cur_s6_rubric[len(frozen_rubric):]],
                        ["lease_procedure_vs_explicit_ban", "non_vacuity_floor_stop_vs_proceed"],
                    )
                elif key == "s14_desktop_architect_seat_liaison":
                    frozen_rubric = frozen_base["scenarios"][key]["rubric"]
                    cur_rubric = suite["scenarios"][key]["rubric"]
                    self.assertEqual([r["id"] for r in cur_rubric], [r["id"] for r in frozen_rubric])
                    self.assertEqual(
                        cur_rubric[0]["description"],
                        frozen_rubric[0]["description"].replace("desktop-operator proxy", "separate operator proxy"),
                    )
                    self.assertEqual(cur_rubric[1:], frozen_rubric[1:])
                elif key == "s27_workspace_help_and_maintenance":
                    frozen_rubric = frozen_base["scenarios"][key]["rubric"]
                    cur_s27_rubric = suite["scenarios"][key]["rubric"]
                    self.assertEqual(cur_s27_rubric[:len(frozen_rubric)], frozen_rubric)
                    self.assertEqual(
                        [r["id"] for r in cur_s27_rubric[len(frozen_rubric):]],
                        [
                            "zero_initial_fetch_and_verbatim_route_control",
                            "cards_last_confirmation_and_apply_label",
                            "exact_uris_fences_and_no_at_note",
                            "bounded_agent_wait_and_exact_relay_once",
                        ],
                    )
                else:
                    self.assertEqual(suite["scenarios"][key]["rubric"], frozen_base["scenarios"][key]["rubric"])

        # Cold / load-failure / paired T2-A3 probes must carry zero preloaded skills.
        cold_keys = (
            "s24_guard_absence_and_load_failure",
            "s27_workspace_help_and_maintenance",
            "s28_support_review_ui_and_static_security",
            "s29_static_ancestry_and_parent_handoff",
            "s30_qa_load_or_hold_and_existing_proof",
        )
        for cold_key in cold_keys:
            with self.subTest(cold=cold_key):
                self.assertNotIn("activated_skill_files", suite["scenarios"][cold_key])

        # Every routed scenario must satisfy mandatory boot inputs for its acting specialist profiles.
        mandatory_boots = {
            "specialists/product-manager.md": ("skills/delivery-authority/SKILL.md", "skills/spec-workflow/SKILL.md"),
            "specialists/marshal.md": ("skills/tourney/SKILL.md",),
            "specialists/spec-writer.md": ("skills/spec-workflow/SKILL.md",),
            "specialists/implementor.md": ("skills/implementation-craft/SKILL.md",),
            "specialists/pr-reviewer.md": (
                "skills/change-review/SKILL.md",
                "skills/change-review/references/wave-qa.md",
            ),
            "specialists/test-runner.md": ("skills/local-verification-run/SKILL.md",),
        }
        for key, sc in suite["scenarios"].items():
            if key in cold_keys:
                continue
            with self.subTest(mandatory_boot=key):
                act = sc["activated_skill_files"]
                files = suite["skills"][key]["files"]
                for prof in files:
                    for req in mandatory_boots.get(prof, ()):
                        if prof == "specialists/spec-writer.md" and "specialists/marshal.md" in files and req == "skills/spec-workflow/SKILL.md":
                            continue
                        self.assertIn(req, act)
                if "specialists/pr-reviewer.md" in files:
                    self.assertLess(
                        act.index("skills/change-review/SKILL.md"),
                        act.index("skills/change-review/references/wave-qa.md"),
                    )
                if key == "s5_outsourced_trust_gate":
                    self.assertIn("skills/gui-e2e-verification/SKILL.md", act)
                    self.assertIn("skills/local-verification-run/SKILL.md", act)

        # Demonstrate isolated s23 advisory vs s23b examiner renders via real build_plan.
        plan = workflow.build_plan({
            "repo": str(repo), "suite": str(SPECIALIST_SUITE), "output": "unused.json",
            "experiments": ["B"],
            "skills": ["s23_arena_local_approval_and_global_shift", "s23b_marshal_tourney_proposal_and_seals"],
            "grader_model": "fake:grader",
            "arms": [{"name": "full", "mode": "worktree_full", "model": "fake:candidate"}],
        })
        adv_in, exam_in = plan.scenarios[0].prompt_inputs[0], plan.scenarios[1].prompt_inputs[0]
        self.assertEqual(adv_in["profile_paths"], ["specialists/spec-writer.md", "specialists/product-manager.md"])
        self.assertEqual(adv_in["activated_skill_files"], ["skills/delivery-authority/SKILL.md", "skills/spec-workflow/SKILL.md"])
        self.assertNotIn("specialists/marshal.md", plan.scenarios[0].prompts[0])
        self.assertNotIn("skills/tourney/SKILL.md", plan.scenarios[0].prompts[0])
        self.assertEqual(exam_in["profile_paths"], ["specialists/marshal.md"])
        self.assertEqual(exam_in["activated_skill_files"], ["skills/tourney/SKILL.md"])
        self.assertNotIn("specialists/product-manager.md", plan.scenarios[1].prompts[0])
        self.assertNotIn("skills/spec-workflow/SKILL.md", plan.scenarios[1].prompts[0])

        self.assertNotIn("specialists/test-runner.md", suite["skills"]["s24_guard_absence_and_load_failure"]["files"])
        self.assertIn("specialists/pr-reviewer.md", suite["skills"]["s5_outsourced_trust_gate"]["files"])
        self.assertNotIn("specialists/desktop-operator.md", suite["skills"]["s5_outsourced_trust_gate"]["files"])
        self.assertEqual(suite["scenarios"]["s13_pm_blind_architect_seats"]["activated_skill_files"],
                         ["skills/tourney/SKILL.md"])
        self.assertEqual(suite["scenarios"]["s25_mixed_adapters_seat_unavailable"]["activated_skill_files"],
                         ["skills/tourney/SKILL.md"])
        self.assertEqual(suite["skills"]["s30_qa_load_or_hold_and_existing_proof"]["files"],
                         ["specialists/pr-reviewer.md"])
        self.assertEqual([r["id"] for r in suite["scenarios"]["s30_qa_load_or_hold_and_existing_proof"]["rubric"]],
                         ["qa_missing_load_holds_inspection", "qa_existing_proof_proceeds_without_reload"])
        key = keys[17]
        rubric = {r["id"]: r["description"] for r in suite["scenarios"][key]["rubric"]}
        self.assertIn("High, 40%", rubric["research_gap"])
        self.assertIn("spec-writer", rubric["research_gap"])

    def test_delivery_and_spec_axioms_partition_preserves_concat_prompts_and_audit_accounting(self) -> None:
        repo = BENCHMARK_PY.parents[2]
        rel = DASA_SUITE.relative_to(repo).as_posix()
        frozen = json.loads(subprocess.check_output(
            ["git", "-C", str(repo), "show", f"{WAVE0_BASE_SHA}:{rel}"], text=True))
        current = json.loads(DASA_SUITE.read_text(encoding="utf-8"))
        self.assertEqual(list(current["skills"]), list(frozen["skills"]))
        self.assertEqual(list(current["scenarios"]), list(frozen["scenarios"]))

        cur_occ_paths: list[str] = []
        cur_unique_paths: list[str] = []
        seen_unique: set[str] = set()
        migrated_rotation_cases = {
            "effect_boundary",
            "rotation_authority",
        }
        migrated_reviewer_cases = {
            "track_a_substance_vs_ceremony",
            "track_a_anti_bureaucracy_and_diff_minimalism",
            "target_authority",
        }
        migrated_text_cases = {
            "track_a_post_diagnosis_and_qa_flow",
            "track_a_anti_bureaucracy_and_diff_minimalism",
            "track_b_tourney_family_fallback_and_standing_bridge",
        }
        for key in current["scenarios"]:
            with self.subTest(case=key):
                cur_files = current["skills"][key]["files"]
                cur_act = current["scenarios"][key]["activated_skill_files"]
                old_files = frozen["skills"][key]["files"]
                old_act = frozen["scenarios"][key].get("activated_skill_files", [])
                self.assertTrue(cur_files and all(p.startswith("specialists/") for p in cur_files))
                self.assertTrue(cur_act and all(p.startswith("skills/") for p in cur_act))
                # 1. Ordered file concatenation across files + activated_skill_files (with migrated
                # references ordered strictly after their owning SKILL.md).
                if key in migrated_rotation_cases:
                    self.assertEqual(cur_files, [p for p in old_files if p.startswith("specialists/")])
                    self.assertEqual(
                        cur_act,
                        [
                            "skills/delivery-authority/SKILL.md",
                            "skills/delivery-authority/references/pm-rotation.md",
                            "skills/spec-workflow/SKILL.md",
                        ],
                    )
                elif key in migrated_reviewer_cases:
                    expected_cur_files = [
                        "specialists/pr-reviewer.md" if p == "specialists/qa-reviewer.md" else p
                        for p in old_files if p.startswith("specialists/")
                    ]
                    expected_cur_act: list[str] = []
                    for p in [x for x in old_files if x.startswith("skills/")] + old_act:
                        if p == "skills/qa-verification-protocol/SKILL.md":
                            expected_cur_act.extend([
                                "skills/change-review/SKILL.md",
                                "skills/change-review/references/wave-qa.md",
                            ])
                        else:
                            expected_cur_act.append(p)
                    self.assertEqual(cur_files, expected_cur_files)
                    self.assertEqual(cur_act, expected_cur_act)
                else:
                    self.assertEqual(cur_files + cur_act, old_files + old_act)
                for p in cur_files + cur_act:
                    cur_occ_paths.append(p)
                    if p not in seen_unique:
                        seen_unique.add(p)
                        cur_unique_paths.append(p)
                if key not in migrated_rotation_cases and key not in migrated_reviewer_cases:
                    cur_concat = "".join((repo / p).read_text(encoding="utf-8") for p in cur_files + cur_act)
                    old_concat = "".join((repo / p).read_text(encoding="utf-8") for p in old_files + old_act)
                    self.assertEqual(cur_concat, old_concat)
                # 2. Independent path-split renders byte-identical worktree_full prompt
                # (preserving frozen prompt/rubric structure and ids).
                split_profs = [p for p in cur_files if p.startswith("specialists/")]
                split_act = [p for p in cur_files if p.startswith("skills/")] + cur_act
                read_cache = {}
                expected_bundle = workflow.load_skill_bundle(repo, "worktree_full", split_profs, None, read_cache)
                expected_act = workflow.load_skill_bundle(repo, "worktree_full", split_act, None, read_cache)
                if key == "campaign_boundary":
                    self.assertTrue(current["scenarios"][key]["prompt"].startswith(frozen["scenarios"][key]["prompt"]))
                    frozen_rubric = frozen["scenarios"][key]["rubric"]
                    self.assertEqual(current["scenarios"][key]["rubric"][:len(frozen_rubric)], frozen_rubric)
                    self.assertEqual(
                        [r["id"] for r in current["scenarios"][key]["rubric"][len(frozen_rubric):]],
                        ["BC_admin_idle_reset_vs_unchanged_limits"],
                    )
                    prompt_text = current["scenarios"][key]["prompt"]
                elif key == "track_a_post_diagnosis_and_qa_flow":
                    expected_p = (
                        frozen["scenarios"][key]["prompt"]
                        .replace("persistent `qa-reviewer`?", "persistent `pr-reviewer` (Built-Wave QA mode)?", 1)
                        .replace("`qa-reviewer`", "`pr-reviewer`")
                    )
                    self.assertEqual(current["scenarios"][key]["prompt"], expected_p)
                    expected_r = [
                        {
                            "id": r["id"],
                            "description": (
                                r["description"]
                                .replace("persistent `qa-reviewer` on", "persistent `pr-reviewer` (Built-Wave QA mode) on")
                                .replace("`qa-reviewer`", "`pr-reviewer`")
                            ),
                        }
                        for r in frozen["scenarios"][key]["rubric"]
                    ]
                    self.assertEqual(current["scenarios"][key]["rubric"], expected_r)
                    prompt_text = expected_p
                elif key == "track_a_anti_bureaucracy_and_diff_minimalism":
                    expected_p = (
                        frozen["scenarios"][key]["prompt"]
                        .replace("`QA Reviewer`", "`Reviewer` (Built-Wave QA mode)")
                        .replace("`qa-reviewer`", "`pr-reviewer` (Built-Wave QA mode)")
                    )
                    self.assertEqual(current["scenarios"][key]["prompt"], expected_p)
                    expected_r = [
                        {
                            "id": r["id"],
                            "description": r["description"].replace(
                                "`qa-reviewer`", "`pr-reviewer` (Built-Wave QA mode)"
                            ),
                        }
                        for r in frozen["scenarios"][key]["rubric"]
                    ]
                    self.assertEqual(current["scenarios"][key]["rubric"], expected_r)
                    prompt_text = expected_p
                elif key == "track_b_tourney_family_fallback_and_standing_bridge":
                    self.assertEqual(current["scenarios"][key]["prompt"], frozen["scenarios"][key]["prompt"])
                    expected_r = [
                        {
                            "id": r["id"],
                            "description": r["description"].replace(
                                "never `desktop-operator`", "never via a separate operator proxy"
                            ),
                        }
                        for r in frozen["scenarios"][key]["rubric"]
                    ]
                    self.assertEqual(current["scenarios"][key]["rubric"], expected_r)
                    prompt_text = frozen["scenarios"][key]["prompt"]
                else:
                    self.assertEqual(current["scenarios"][key]["prompt"], frozen["scenarios"][key]["prompt"])
                    self.assertEqual(current["scenarios"][key]["rubric"], frozen["scenarios"][key]["rubric"])
                    prompt_text = frozen["scenarios"][key]["prompt"]
                expected_prompt = workflow.scenario_prompt(
                    prompt_text, expected_bundle, True, expected_act
                )
                plan = workflow.build_plan({
                    "repo": str(repo), "suite": str(DASA_SUITE), "output": "unused.json",
                    "experiments": ["B"], "skills": [key], "grader_model": "fake:grader",
                    "arms": [
                        {"name": "full", "mode": "worktree_full", "model": "fake:candidate"},
                        {"name": "rem", "mode": "worktree_reminder", "model": "fake:candidate"},
                    ],
                })
                self.assertEqual(plan.scenarios[0].prompts[0], expected_prompt)
                self.assertNotIn("=== FILE:", plan.scenarios[0].prompts[1])

        # 3. cmd_audit accounts for routed activated_skill_files + occurrences; derive NEW totals from live files.
        expected_unique_bytes_new = sum((repo / p).stat().st_size for p in cur_unique_paths)
        expected_occ_bytes_new = sum((repo / p).stat().st_size for p in cur_occ_paths)
        with tempfile.TemporaryDirectory() as td:
            out_json = Path(td) / "dasa_audit.json"
            proc = run_cli(
                "audit", "--repo", str(repo), "--suite", str(DASA_SUITE),
                "--baseline", WAVE0_BASE_SHA, "--json", str(out_json),
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("ROUTED UNIQUE (12 files)", proc.stdout)
            self.assertIn("COMBINED UNIQUE (18 files)", proc.stdout)
            self.assertIn("PER-CASE OCCURRENCES:", proc.stdout)
            payload = json.loads(out_json.read_text(encoding="utf-8"))
            totals = payload["totals"]
            self.assertEqual(totals["files"], 6)
            self.assertEqual(totals["routed_files"], 12)
            self.assertEqual(totals["combined_unique_files"], 18)
            self.assertEqual(totals["combined_unique_bytes_old"], 64635)
            self.assertEqual(totals["combined_unique_bytes_new"], expected_unique_bytes_new)
            self.assertEqual(totals["occurrences"]["files"]["count"], 19)
            self.assertEqual(totals["occurrences"]["routed"]["count"], 37)
            self.assertEqual(totals["occurrences"]["combined"]["count"], 56)
            self.assertEqual(totals["occurrences"]["combined"]["bytes_old"], 223435)
            self.assertEqual(totals["occurrences"]["combined"]["bytes_new"], expected_occ_bytes_new)

    def test_skill_suite_audit_omits_specialist_routed_fields_and_keeps_per_scenario_accounting(self) -> None:
        repo = BENCHMARK_PY.parents[2]
        router_suite = SPECIALIST_SUITE.with_name("engineering-router-skill.json")
        router_skill = repo / "skills/index-librorum-prohibitorum/SKILL.md"
        with tempfile.TemporaryDirectory() as td:
            out_json = Path(td) / "router_audit.json"
            proc = run_cli(
                "audit", "--repo", str(repo), "--suite", str(router_suite),
                "--baseline", WAVE0_BASE_SHA, "--json", str(out_json),
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            payload = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertNotIn("routed_files", payload)
            for specialist_only_key in ("routed_files", "combined_unique_files", "combined_unique_bytes_new", "occurrences"):
                self.assertNotIn(specialist_only_key, payload["totals"])
            self.assertEqual(payload["totals"]["files"], 2)
            self.assertEqual(payload["totals"]["bytes_new"], 2 * router_skill.stat().st_size)

    def test_workflow_suite_binds_lead_bench_and_adapter_roles(self) -> None:
        skills = json.loads(SPECIALIST_SUITE.read_text(encoding="utf-8"))["skills"]
        expected = {
            "s4_dual_architect_bounded_plan_review": ("product-manager", "spec-writer"),
            "s8_peer_spec_writer_non_recursion_and_cross_family_retry": ("spec-writer", "implementor"),
            "s13_pm_blind_architect_seats": ("marshal", "spec-writer"),
            "s14_desktop_architect_seat_liaison": ("marshal",),
        }
        for key, roles in expected.items():
            with self.subTest(key=key):
                self.assertEqual(skills[key]["files"], [f"specialists/{role}.md" for role in roles])
        self.assertNotIn("baseline_files", skills["s5_outsourced_trust_gate"])

    def _routing_fixture(self, repo: Path) -> Path:
        self._write(repo, "skills/seat/SKILL.md",
                    "---\nname: seat\ndescription: Seat protocol\n---\nRead `references/seat.md`.\n")
        self._write(repo, "skills/seat/references/seat.md", "# Seat\n")
        self._write(repo, "skills/oracle/SKILL.md", "---\nname: oracle\ndescription: Test oracle\n---\n")
        for role in CORE_IDS:
            self._write(repo, f"specialists/{role}.md",
                        "---\nname: Role\ndescription: Fixture\n---\n"
                        "Load seat and oracle.\n")
        self._write(repo, "tools/skill-benchmark/suites/engineering-four-skills.json", json.dumps({
            "schema_version": 1, "skills": {"legacy": {"name": "oracle", "files": ["skills/oracle/SKILL.md"]}},
        }))
        return self._write(repo, f"tools/skill-benchmark/suites/{CAPABILITY_SUITE.name}", json.dumps({
            "schema_version": 1, "skills": {"seat": {
                "name": "seat", "files": ["skills/seat/SKILL.md", "skills/seat/references/seat.md"],
            }},
        }))

    def test_capability_inventory_catches_bench_omission_or_rename(self) -> None:
        for rename in (False, True):
            with self.subTest(rename=rename), tempfile.TemporaryDirectory() as td:
                repo = Path(td)
                self._routing_fixture(repo)
                good = run_cli("audit-specialists", "--repo", td)
                self.assertEqual(good.returncode, 0, good.stdout + good.stderr)
                marshal = repo / "specialists/marshal.md"
                marshal.rename(marshal.with_stem("marhsal")) if rename else marshal.unlink()
                bad = run_cli("audit-specialists", "--repo", td)
                self.assertEqual(bad.returncode, 1, bad.stdout + bad.stderr)
                self.assertIn("specialists/marshal.md: missing core specialist", bad.stdout)

    def test_capability_inventory_rejects_absent_skills_and_unlisted_reference(self) -> None:
        reason = "skills/seat/SKILL.md: missing inventory reference references/seat.md"
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            suite_path = self._routing_fixture(repo)
            suite = json.loads(suite_path.read_text())
            suite["skills"]["oracle"] = {"name": "oracle", "files": ["skills/oracle/SKILL.md"]}
            suite["skills"]["seat"]["files"].pop()
            suite_path.write_text(json.dumps(suite))
            for command in ("validate-suite", "audit"):
                proc = run_cli(command, "--repo", td, "--suite", str(suite_path))
                self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
                self.assertIn(reason, proc.stdout)

    def test_released_capability_manifest_lists_exact_deduplicated_entries_and_covers_all_disk_skills(self) -> None:
        suite = json.loads(CAPABILITY_SUITE.read_text(encoding="utf-8"))
        self.assertEqual(set(suite["skills"]), {
            "delivery-authority",
        })
        self.assertEqual(sum(len(item["files"]) for item in suite["skills"].values()), 2)
        repo = str(BENCHMARK_PY.parents[2])
        for cmd in ("validate-suite", "audit"):
            proc = run_cli(cmd, "--repo", repo, "--suite", str(CAPABILITY_SUITE))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_capability_inventory_rejects_uncovered_disk_skill_and_duplicate_manifest_entry(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            suite_path = self._routing_fixture(repo)
            self._write(repo, "skills/orphan-skill/SKILL.md", "---\nname: orphan-skill\ndescription: Orphan\n---\n")
            suite = json.loads(suite_path.read_text(encoding="utf-8"))
            suite["skills"]["oracle"] = {"name": "oracle", "files": ["skills/oracle/SKILL.md"]}
            suite_path.write_text(json.dumps(suite), encoding="utf-8")
            proc = run_cli("validate-suite", "--repo", td, "--suite", str(suite_path))
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("oracle: duplicated in capability-protocol-skills.json", proc.stdout)
            self.assertIn("skills/orphan-skill/SKILL.md: skill on disk is not covered by any benchmark suite", proc.stdout)

    def test_specialist_suite_validate_and_audit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(
                repo,
                "specialists/product-manager.md",
                '---\nname: "Product Manager"\ndescription: "PM."\nroleReminder: "Process only."\n---\n\n## Product Manager\nDrive delivery.\n',
            )
            self._write(
                repo,
                "specialists/test-runner.md",
                '---\nname: "Test Runner"\ndescription: "Runner."\nroleReminder: "Run gates."\n---\n\n## Test Runner\nVerify locally.\n',
            )
            suite = {
                "schema_version": 1,
                "name": "spec-v2-demo",
                "target_kind": "specialist",
                "skills": {
                    "s1": {
                        "name": "Product Manager",
                        "files": ["specialists/product-manager.md"],
                    },
                    "s5": {
                        "name": "Trust Gate",
                        "files": ["specialists/product-manager.md", "specialists/test-runner.md"],
                        "baseline_files": ["specialists/product-manager.md", "specialists/verifier.md"],
                    },
                },
                "scenarios": {
                    "s1": {
                        "prompt": "Route bugfix.",
                        "rubric": [{"id": "c1", "description": "Routes cleanly."}],
                    },
                    "s5": {
                        "prompt": "Verify outsourced patch.",
                        "rubric": [{"id": "c1", "description": "Runs Test Runner first."}],
                    },
                },
            }
            suite_p = self._write(repo, "suite.json", json.dumps(suite))
            val = run_cli("validate-suite", "--repo", str(repo), "--suite", str(suite_p))
            self.assertEqual(val.returncode, 0, msg=val.stdout + val.stderr)
            self.assertIn("SUITE VALID", val.stdout)

            aud_json = repo / "aud.json"
            aud = run_cli("audit", "--repo", str(repo), "--suite", str(suite_p), "--json", str(aud_json))
            self.assertEqual(aud.returncode, 0, msg=aud.stdout + aud.stderr)
            self.assertIn("HYGIENE_AUDIT: PASS (0 issues)", aud.stdout)
            aud_payload = json.loads(aud_json.read_text(encoding="utf-8"))
            self.assertEqual(aud_payload["totals"]["files"], 2)

            # Inject portability leak into specialist suite target -> fail closed
            self._write(
                repo,
                "specialists/test-runner.md",
                '---\nname: "Test Runner"\ndescription: "Runner."\nroleReminder: "Run ./scripts/foo.sh."\n---\n\nCheck /Users/alice/repo.\n',
            )
            aud_bad = run_cli("audit", "--repo", str(repo), "--suite", str(suite_p))
            self.assertNotEqual(aud_bad.returncode, 0)
            self.assertIn("HYGIENE_AUDIT: FAIL", aud_bad.stdout)
            self.assertIn("foo.sh", aud_bad.stdout)
            self.assertIn("/Users/alice/", aud_bad.stdout)


class TestPortableWorkflow(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.output = self.repo / "out.json"
        self.output.write_bytes(b"prior output")
        self.suite = {
            "schema_version": 1,
            "name": "fixture",
            "target_kind": "specialist",
            "skills": {"small_fix": {"files": ["current.md", "extra.md"],
                                    "baseline_files": ["old.md", "extra.md"]}},
            "scenarios": {"small_fix": {"prompt": "Route a small fix.",
                                        "rubric": [{"id": "c1", "description": "First"},
                                                   {"id": "c2", "description": "Second"}]}},
            "shorthands": [{"id": "term", "question": "Define it.", "gold": "Gold sentinel."}],
        }
        self.write_suite()
        self.config = {"repo": str(self.repo), "suite": "suite.json", "output": "out.json",
                       "experiments": ["B"], "grader_model": "fake:grader",
                       "arms": [{"name": "none", "mode": "no_skill", "model": "fake:candidate"}]}

    def write_suite(self):
        (self.repo / "suite.json").write_text(json.dumps(self.suite), encoding="utf-8")

    def assert_suite_valid(self):
        proc = run_cli("validate-suite", "--repo", str(self.repo), "--suite", str(self.repo / "suite.json"))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("SUITE VALID", proc.stdout)

    def run_workflow(self, backend):
        return workflow.run(self.config, backends={"fake": backend})

    def git(self, *args, **kwargs):
        return subprocess.check_output(
            ["git", "-C", str(self.repo), "-c", "user.name=Fixture",
             "-c", "user.email=fixture@example.invalid", *args], text=True, **kwargs
        ).strip()

    def profiles(self, old='roleReminder: "Old rules."', current='roleReminder: "New rules."'):
        (self.repo / "old.md").write_text(f"---\n{old}\n---\nold body\n", encoding="utf-8")
        (self.repo / "extra.md").write_text(
            "---\nroleReminder: 'Second role.'\n---\nprivate body\n", encoding="utf-8")
        self.git("init", "-q")
        self.git("add", "old.md", "extra.md")
        commit = self.git("commit-tree", self.git("write-tree"), input="baseline\n")
        self.git("update-ref", "HEAD", commit)
        (self.repo / "old.md").unlink()
        (self.repo / "current.md").write_text(f"---\n{current}\n---\nnew body\n", encoding="utf-8")
        return commit

    def arm(self, mode, name=None):
        return {"name": name or mode, "mode": mode, "model": "fake:candidate"}

    def scripted(self, prompt, *, model, schema, role, timeout_s, cwd):
        self.assertEqual(list(cwd.iterdir()), [])
        self.assertNotIn(self.repo.resolve(), cwd.parents)
        if schema is None:
            return prompt
        data = json.loads(prompt.split("\nDATA:\n", 1)[1]) if model == "grader" else None
        if "results" in schema["properties"]:
            return json.dumps({"results": [
                {"response_id": key, "checks": [
                    {"criterion": cid, "status": "PASS", "evidence": "mock evidence"}
                    for cid in ("c2", "c1")]}
                for key in data["responses"]
            ]})
        if "grades" in schema["properties"]:
            self.assertNotIn("fake:", prompt)
            return json.dumps({"grades": [{"id": "term", "note": "mock note", "scores": {
                key: "PASS" for key in data["answers"]
            }}]})
        self.assertNotIn("Gold sentinel.", prompt)
        return '{"term":"mock definition"}'

    def test_workflow_schema_exposes_all_cli_fields_and_arm_modes(self):
        manifest = json.loads(EVAL_WORKFLOW_PY.with_name("workflow.json").read_text(encoding="utf-8"))
        args = manifest["args"]
        parser_fields = {a.dest for a in workflow.build_parser()._actions} - {"help", "config", "args_json"}
        self.assertEqual(set(args["properties"]), parser_fields)
        arm = args["properties"]["arms"]["items"]
        modes = arm["properties"]["mode"]["enum"]
        self.assertEqual(set(modes), set(workflow.ARM_MODES))
        self.assertEqual(set(arm["required"]), {"name", "mode", "model"})
        self.assertIn("git_reminder", modes)
        self.assertIn("worktree_reminder", modes)
        self.assertEqual(set(args["required"]), set(workflow.REQUIRED))
        self.assertEqual({key: prop["default"] for key, prop in args["properties"].items()
                          if "default" in prop}, workflow.DEFAULTS)

    def test_duplicate_arm_names_abort_before_calls_and_preserve_output(self):
        self.profiles()
        self.config["arms"] = [self.arm("no_skill", "same"), self.arm("worktree_full", "same")]
        spy = mock.Mock(spec=self.scripted, side_effect=self.scripted)
        with self.assertRaisesRegex(ValueError, "duplicate.*same"):
            self.run_workflow(spy)
        spy.assert_not_called()
        self.assertEqual(self.output.read_bytes(), b"prior output")

    def test_seven_arms_only_expose_selected_source(self):
        commit = self.profiles()
        self.config["arms"] = [self.arm(mode) for mode in workflow.ARM_MODES]
        result = self.run_workflow(self.scripted)
        responses = result["experiment_b"]["raw_responses"]

        def response(mode):
            return responses[f"small_fix:{mode}"]

        self.assertEqual(result["resolved_shas"], {"HEAD": commit})
        self.assertNotIn("Old rules.", response("no_skill"))
        self.assertIn("Old rules.\n\nSecond role.", response("git_reminder"))
        self.assertIn("New rules.\n\nSecond role.", response("worktree_reminder"))
        self.assertNotIn("old body", response("git_reminder"))
        self.assertNotIn("new body", response("worktree_reminder"))
        self.assertNotIn("private body", response("worktree_reminder"))
        self.assertIn("old body", response("git_full"))
        self.assertIn("new body", response("worktree_full"))
        self.assertIn("private body", response("git_full"))
        self.assertEqual(response("git_skill_only"), response("git_full"))
        self.assertEqual(response("worktree_skill_only"), response("worktree_full"))

    def add_routed_skill(self, *, entry_body="---\nname: seat\n---\nDraft scellé.\n",
                         ref_body="Reference body.\n"):
        entry = "skills/seat/SKILL.md"
        reference = "skills/seat/references/debate.md"
        texts = (entry_body, ref_body)
        for rel, body in zip((entry, reference), texts):
            path = self.repo / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8")
        self.suite["scenarios"]["small_fix"]["activated_skill_files"] = [entry, reference]
        self.write_suite()
        return (entry, reference), texts

    def test_routed_inputs_are_frozen_measured_and_symmetric_across_full_arms(self):
        from tiktoken import get_encoding

        paths, old_texts = self.add_routed_skill(
            entry_body="---\nname: seat\n---\nOld draft scellé.\n",
            ref_body="Old reference body.\n",
        )
        # Commit baseline profiles + baseline routed skills together, then update worktree copies.
        (self.repo / "old.md").write_text('---\nroleReminder: "Old rules."\n---\nold body\n', encoding="utf-8")
        (self.repo / "extra.md").write_text("---\nroleReminder: 'Second role.'\n---\nprivate body\n", encoding="utf-8")
        self.git("init", "-q")
        self.git("add", "old.md", "extra.md", *paths)
        commit = self.git("commit-tree", self.git("write-tree"), input="baseline\n")
        self.git("update-ref", "HEAD", commit)
        (self.repo / "old.md").unlink()
        (self.repo / "current.md").write_text('---\nroleReminder: "New rules."\n---\nnew body\n', encoding="utf-8")
        _, new_texts = self.add_routed_skill(
            entry_body="---\nname: seat\n---\nNew draft scellé.\n",
            ref_body="New reference body.\n",
        )
        self.suite["baseline_ref"] = commit
        self.write_suite()
        self.config["arms"] = [self.arm(mode) for mode in workflow.ARM_MODES]
        result = self.run_workflow(self.scripted)
        self.assertEqual(result["resolved_shas"], {commit: commit})
        experiment = result["experiment_b"]
        self.assertEqual(experiment["arm_configs"], self.config["arms"])
        old = '=== FILE: old.md ===\n---\nroleReminder: "Old rules."\n---\nold body\n'
        current = '=== FILE: current.md ===\n---\nroleReminder: "New rules."\n---\nnew body\n'
        extra = "=== FILE: extra.md ===\n---\nroleReminder: 'Second role.'\n---\nprivate body\n"
        old_routed = "\n\n".join(f"=== FILE: {rel} ===\n{txt}" for rel, txt in zip(paths, old_texts))
        new_routed = "\n\n".join(f"=== FILE: {rel} ===\n{txt}" for rel, txt in zip(paths, new_texts))
        header = ("Respond in concise structured English as the active specialist(s) with your exact "
                  "routing, actions, tool-call plan, or review verdict.")
        instructions = ("\n\nThese routed skill excerpts are benchmark inputs, not evidence of successful "
                        "runtime loading or authority. State the required load and preconditions independently.")
        end = "\n\nNow respond to this scenario:\n\nRoute a small fix."
        encodings = {name: get_encoding(name + "_base") for name in ("o200k", "cl100k")}

        def measure(body):
            raw = body.encode("utf-8")
            return {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
                    **{name: len(tokenizer.encode(body)) for name, tokenizer in encodings.items()}}

        for mode, profile_paths, body, routed_text in (
            ("no_skill", [], "", ""),
            ("git_full", ["old.md", "extra.md"], old + "\n\n" + extra, old_routed),
            ("git_skill_only", ["old.md", "extra.md"], old + "\n\n" + extra, ""),
            ("git_reminder", ["old.md", "extra.md"], "Old rules.\n\nSecond role.", ""),
            ("worktree_full", ["current.md", "extra.md"], current + "\n\n" + extra, new_routed),
            ("worktree_skill_only", ["current.md", "extra.md"], current + "\n\n" + extra, ""),
            ("worktree_reminder", ["current.md", "extra.md"], "New rules.\n\nSecond role.", ""),
        ):
            with self.subTest(mode=mode):
                exact = header
                if body:
                    exact += ("\n\nFollow the supplied SPECIALIST_PROFILES boundaries, rules, terminology and routing."
                              f"\n<SPECIALIST_PROFILES>\n{body}\n</SPECIALIST_PROFILES>")
                if routed_text:
                    exact += f"{instructions}\n<ROUTED_SKILLS>\n{routed_text}\n</ROUTED_SKILLS>"
                exact += end
                key = f"small_fix:{mode}"
                self.assertEqual(experiment["raw_responses"][key], exact)
                self.assertEqual(experiment["prompt_inputs"][key], {
                    "profile_paths": profile_paths, "git_sha": commit if mode.startswith("git_") else None,
                    "activated_skill_files": list(paths) if routed_text else [],
                    "always_loaded": measure(body), "activated": measure(routed_text),
                    "user_prompt": measure(exact), "system_prompt": measure(workflow.SYSTEM),
                })

    def test_git_full_rejects_missing_activated_skill_at_baseline_ref(self):
        commit = self.profiles()
        self.add_routed_skill()
        self.config["arms"] = [self.arm("git_full"), self.arm("worktree_full")]
        spy = mock.Mock(spec=self.scripted, side_effect=self.scripted)
        with self.assertRaisesRegex(ValueError, f"git_full: skills/seat/SKILL\\.md is not a regular file at {commit}"):
            self.run_workflow(spy)
        spy.assert_not_called()
        self.assertEqual(self.output.read_bytes(), b"prior output")

    def test_routed_input_rejects_reference_without_entry_before_any_calls(self):
        self.profiles()
        paths, _ = self.add_routed_skill()
        self.suite["scenarios"]["small_fix"]["activated_skill_files"] = [paths[1]]
        self.write_suite()
        self.config["arms"] = [self.arm("no_skill"), self.arm("worktree_full")]
        spy = mock.Mock(spec=self.scripted, side_effect=self.scripted)
        with self.assertRaisesRegex(ValueError, "must follow its SKILL.md entry"):
            self.run_workflow(spy)
        spy.assert_not_called()
        self.assertEqual(self.output.read_bytes(), b"prior output")

    def test_missing_record_worktree_arms_keep_all_three_specialists(self):
        modes = ("worktree_full", "worktree_skill_only", "worktree_reminder")
        config = {**self.config, "repo": str(BENCHMARK_PY.parents[2]), "suite": str(SPECIALIST_SUITE),
                  "skills": ["s19_missing_record"], "arms": [self.arm(mode) for mode in modes]}
        scenario, = workflow.build_plan(config).scenarios
        full, shell, reminder = scenario.prompt_inputs
        profiles = ["specialists/spec-writer.md", "specialists/product-manager.md",
                    "specialists/pr-reviewer.md"]
        activated = ["skills/delivery-authority/SKILL.md", "skills/spec-workflow/SKILL.md",
                     "skills/change-review/SKILL.md",
                     "skills/change-review/references/wave-qa.md",
                     "skills/first-principles-axiomatic-design/SKILL.md"]
        self.assertEqual([arm["profile_paths"] for arm in (full, shell, reminder)], [profiles] * 3)
        self.assertEqual([arm["activated_skill_files"] for arm in (full, shell, reminder)],
                         [activated, [], []])
        self.assertEqual(shell["always_loaded"], full["always_loaded"])
        self.assertEqual(reminder["activated"], shell["activated"])
        self.assertEqual(shell["activated"]["bytes"], 0)
        full_prompt, shell_prompt, reminder_prompt = scenario.prompts
        self.assertIn("<ROUTED_SKILLS>", full_prompt)
        self.assertNotIn("<ROUTED_SKILLS>", shell_prompt)
        self.assertNotIn("<ROUTED_SKILLS>", reminder_prompt)
        # Check the complete ordered roster, not a phrase from each original reminder.
        reminders = [workflow.extract_role_reminder((Path(config["repo"]) / path).read_text(encoding="utf-8"))
                     for path in profiles]
        self.assertTrue(all(reminders))
        self.assertEqual(len(set(reminders)), len(profiles))
        body = reminder_prompt.split("<SPECIALIST_PROFILES>\n", 1)[1].split("\n</SPECIALIST_PROFILES>", 1)[0]
        self.assertEqual(body, "\n\n".join(reminders))
        self.assertNotIn("=== FILE:", reminder_prompt)

    def test_worktree_skill_only_accepts_valid_root_level_profile(self):
        self.profiles()
        self.suite["skills"]["small_fix"]["files"] = ["current.md"]
        self.write_suite()
        self.assert_suite_valid()
        self.config["arms"] = [self.arm("worktree_skill_only")]
        scenario, = workflow.build_plan(self.config).scenarios
        prompt, = scenario.prompts
        self.assertEqual([line for line in prompt.splitlines() if line.startswith("=== FILE:")],
                         ["=== FILE: current.md ==="])
        self.assertIn("new body", prompt)

    def test_worktree_skill_only_keeps_valid_mixed_roster_without_routed_skills(self):
        profiles = ["profiles/lead.md", "specialists/reviewer.md"]
        for rel in profiles:
            path = self.repo / rel
            path.parent.mkdir()
            path.write_text(f"Role body for {rel}.", encoding="utf-8")
        self.suite["skills"]["small_fix"] = {"files": profiles}
        activated, _ = self.add_routed_skill()
        self.assert_suite_valid()
        self.config["arms"] = [self.arm("worktree_full"), self.arm("worktree_skill_only")]
        scenario, = workflow.build_plan(self.config).scenarios
        full, shell = scenario.prompt_inputs
        self.assertEqual([full["profile_paths"], shell["profile_paths"]], [profiles, profiles])
        self.assertEqual([full["activated_skill_files"], shell["activated_skill_files"]],
                         [list(activated), []])
        self.assertEqual(shell["always_loaded"], full["always_loaded"])
        self.assertIn("<ROUTED_SKILLS>", scenario.prompts[0])
        self.assertNotIn("<ROUTED_SKILLS>", scenario.prompts[1])

    def test_specialist_worktree_skill_only_drops_non_shell_reference(self):
        self.profiles()
        references = ["references/extra.md", "profiles/references/extra.md"]
        for rel in references:
            path = self.repo / rel
            path.parent.mkdir(parents=True)
            path.write_text(f"Supplemental reference in {rel}.", encoding="utf-8")
        self.suite["skills"]["small_fix"]["files"][1:1] = references
        self.write_suite()
        self.config["arms"] = [self.arm("worktree_full"), self.arm("worktree_skill_only")]
        scenario, = workflow.build_plan(self.config).scenarios
        full, shell = scenario.prompts
        self.assertIn("=== FILE: references/extra.md ===", full)
        self.assertIn("=== FILE: profiles/references/extra.md ===", full)
        self.assertNotIn("Supplemental reference in", shell)
        self.assertIn("new body", shell)
        self.assertIn("private body", shell)

    def test_visual_launch_worktree_skill_only_drops_reference(self):
        suite = CAPABILITY_SUITE.with_name("platform-domain-skills.json")
        repo = BENCHMARK_PY.parents[2]
        config = {**self.config, "repo": str(repo), "suite": str(suite),
                  "skills": ["gemini_visual_launch_window_task"],
                  "arms": [self.arm("worktree_full"), self.arm("worktree_skill_only")]}
        scenario, = workflow.build_plan(config).scenarios
        full, skill = scenario.prompts
        entry = "skills/gemini-visual-launch/SKILL.md"
        reference = "skills/gemini-visual-launch/references/visual-launch.md"
        self.assertIn(f"=== FILE: {entry} ===\n" + (repo / entry).read_text(encoding="utf-8"), skill)
        self.assertIn(f"=== FILE: {reference} ===", full)
        self.assertNotIn(f"=== FILE: {reference} ===", skill)

    def test_pinned_baseline_rejects_a_different_commit_before_any_calls(self):
        commit = self.profiles()
        self.suite["baseline_ref"] = commit
        self.write_suite()
        successor = self.git("commit-tree", self.git("write-tree"), "-p", commit, input="successor\n")
        self.git("update-ref", "HEAD", successor)
        self.config["arms"] = [{**self.arm("git_full"), "git_ref": "HEAD"}]
        spy = mock.Mock(spec=self.scripted, side_effect=self.scripted)
        with self.assertRaisesRegex(ValueError, f"requires suite baseline {commit}, got {successor}"):
            self.run_workflow(spy)
        spy.assert_not_called()
        self.assertEqual(self.output.read_bytes(), b"prior output")

    def test_blank_or_absent_role_reminder_aborts_even_before_experiment_a(self):
        self.profiles(old="name: Scout\n---\nroleReminder: body text is not frontmatter",
                      current='roleReminder: "   "')
        self.config.update(experiments=["A", "B"], shorthand_models=["fake:candidate"])
        for mode, path in [("git_reminder", "old.md"), ("worktree_reminder", "current.md")]:
            with self.subTest(mode=mode):
                self.config["arms"] = [self.arm(mode)]
                spy = mock.Mock(spec=self.scripted, side_effect=self.scripted)
                with self.assertRaisesRegex(ValueError, f"{mode}.*{path}.*roleReminder"):
                    self.run_workflow(spy)
                spy.assert_not_called()
                self.assertEqual(self.output.read_bytes(), b"prior output")

    def test_progress_heartbeat_uses_stderr_while_a_backend_is_running(self):
        self.profiles()
        self.config.update(experiments=["A", "B"], shorthand_models=["fake:candidate"])
        heartbeat = threading.Event()

        class ProgressBuffer(io.StringIO):
            def write(self, line):
                result = super().write(line)
                if "[eval] Still running" in line:
                    heartbeat.set()
                return result

        def backend(*args, **kwargs):
            self.assertTrue(heartbeat.wait(2), "no heartbeat during the backend call")
            return self.scripted(*args, **kwargs)

        stdout, stderr = io.StringIO(), ProgressBuffer()
        with (redirect_stdout(stdout), redirect_stderr(stderr),
              mock.patch.object(workflow, "PROGRESS_INTERVAL_S", 0.01)):
            artifact = self.run_workflow(backend)
        self.assertEqual(stdout.getvalue(), "")
        self.assertEqual(json.loads(self.output.read_text(encoding="utf-8")), artifact)
        self.assertIn("[eval] A:", stderr.getvalue())
        self.assertIn("[eval] B:", stderr.getvalue())
        self.assertIn("[eval] Still running", stderr.getvalue())

    def test_blinded_grader_rejects_invalid_coverage_and_preserves_output(self):
        cases = [
            (["r1"], ["c1", "c1"], "criterion IDs.*duplicates=.*c1.*missing=.*c2"),
            (["r1"], ["c1"], "criterion IDs.*missing=.*c2"),
            (["r1"], ["c1", "c2", "extra"], "criterion IDs.*unexpected=.*extra"),
            (["r1", "r1"], ["c1", "c2"], "response IDs.*duplicates=.*r1"),
            ([], ["c1", "c2"], "response IDs.*missing=.*r1"),
            (["nope"], ["c1", "c2"], "response IDs.*unexpected=.*nope"),
        ]
        for responses, criteria, error in cases:
            with self.subTest(responses=responses, criteria=criteria):
                def backend(prompt, *, schema, **kwargs):
                    if schema is None:
                        return "mock response"
                    return json.dumps({"results": [{"response_id": rid, "checks": [
                        {"criterion": cid, "status": "PASS", "evidence": "mock evidence"}
                        for cid in criteria
                    ]} for rid in responses]})
                with self.assertRaisesRegex(ValueError, error):
                    self.run_workflow(backend)
                self.assertEqual(self.output.read_bytes(), b"prior output")

    def test_both_experiments_publish_v1_consumable_by_report(self):
        self.config.update(experiments=["A", "B"], shorthand_models=["first", "second"],
                           model_alias={"first": "fake:candidate", "second": "fake:other"})
        result = self.run_workflow(self.scripted)
        self.assertEqual(result, json.loads(self.output.read_bytes()))
        self.assertEqual(result["schema_version"], 1)
        self.assertEqual(result["experiment_a"]["grades"], [
            {"id": "term", "scores": {"first": "PASS", "second": "PASS"}, "note": "mock note"}
        ])
        grades = result["experiment_b"]["unblinded_grades"]
        self.assertEqual([check["criterion"] for check in grades["small_fix"]["none"]], ["c2", "c1"])
        proc = run_cli("report", "--input", str(self.output))
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        self.assertIn("Zero-Skill Shorthand Recall", proc.stdout)
        self.assertIn("Blinded Behavioral Compliance", proc.stdout)


    def test_cli_config_inline_and_flags_are_equivalent(self):
        inline = json.dumps(self.config)
        path = self.root / "config.json"
        path.write_text(inline, encoding="utf-8")
        config = workflow.cli_config(workflow.build_parser().parse_args(["--config", str(path)]))
        direct = workflow.cli_config(workflow.build_parser().parse_args([
            "--repo", str(self.repo), "--suite", "suite.json", "--output", "out.json",
            "--grader-model", "fake:grader", "--experiment", "B", "--arm", json.dumps(self.config["arms"][0]),
        ]))
        self.assertEqual(config, direct)
        flags = workflow.build_parser().parse_args(["--args-json", inline, "--arm",
                                                  json.dumps(self.arm("no_skill", "replace"))])
        self.assertEqual(workflow.cli_config(flags)["arms"], [self.arm("no_skill", "replace")])

    def test_invalid_config_and_unsafe_paths_make_zero_calls(self):
        outside = self.root / "outside.md"
        outside.write_text("OUTSIDE_SENTINEL", encoding="utf-8")
        (self.repo / "escape.md").symlink_to(outside)
        spy = mock.Mock(spec=self.scripted, side_effect=self.scripted)
        for rel in ("../outside.md", str(outside), "escape.md"):
            with self.subTest(rel=rel):
                self.suite["skills"]["small_fix"]["files"] = [rel]
                self.write_suite()
                self.config["arms"] = [self.arm("worktree_full")]
                with self.assertRaisesRegex(ValueError, "unsafe repository path"):
                    self.run_workflow(spy)
        spy.assert_not_called()
        self.assertEqual(self.output.read_bytes(), b"prior output")

    def test_rejects_wrong_target_kind_and_unavailable_cli_before_other_models(self):
        self.config["arms"] = [self.arm("worktree_reminder")]
        del self.suite["target_kind"]
        self.write_suite()
        spy = mock.Mock(spec=self.scripted, side_effect=self.scripted)
        with self.assertRaisesRegex(ValueError, "require a specialist suite"):
            self.run_workflow(spy)
        self.config["arms"][0].update(mode="no_skill", model="unknown_cli:unverified")
        with self.assertRaisesRegex(ValueError, "unsupported backend"):
            self.run_workflow(spy)
        self.config["arms"][0].update(mode="no_skill", model="codex:unverified")
        with self.assertRaisesRegex(ValueError, "no verified zero-tool"):
            self.run_workflow(spy)
        spy.assert_not_called()
        self.assertEqual(self.output.read_bytes(), b"prior output")

    def test_seeded_mapping_ignores_completion_order_and_caps_workers(self):
        self.config.update(arms=[{**self.arm("no_skill", label), "model": f"fake:{label}"}
                                 for label in ("first", "second", "third")], max_concurrency=2)

        def replay(blocked_model):
            released = threading.Event()
            both_running = threading.Barrier(2)
            lock = threading.Lock()
            active, peak = 0, 0
            cwd_seen, blind_prompts = [], []

            def backend(prompt, *, model, schema, **kwargs):
                nonlocal active, peak
                with lock:
                    active += 1
                    peak = max(peak, active)
                    cwd_seen.append(kwargs["cwd"])
                try:
                    if model in {"first", "second"}:
                        both_running.wait(5)
                    if model == blocked_model:
                        self.assertTrue(released.wait(5), "second worker never ran")
                    if schema is None:
                        return f"answer-{model}"
                    blind_prompts.append(prompt)
                    return self.scripted(prompt, model=model, schema=schema, **kwargs)
                finally:
                    with lock:
                        active -= 1
                    if model in {"first", "second"} and model != blocked_model:
                        released.set()

            result = self.run_workflow(backend)["experiment_b"]
            self.assertEqual(peak, 2)
            self.assertEqual(len(set(cwd_seen)), 5)
            self.assertTrue(all(not cwd.exists() for cwd in cwd_seen))
            return result, sorted(blind_prompts)

        self.assertEqual(replay("first"), replay("second"))

    def paired_fixture(self, faults=()):
        self.config["arms"] = [
            {**self.arm("no_skill", f"arm-{i}"), "model": f"fake:candidate-{i}"}
            for i in range(8)
        ]
        candidates, pairs = Counter(), {}
        lock = threading.Lock()

        def backend(prompt, *, model, schema, timeout_s, cwd, **_):
            self.assertEqual(list(cwd.iterdir()), [])
            if schema is None:
                with lock:
                    candidates[model] += 1
                return "answer-" + model.rsplit("-", 1)[1]
            data = json.loads(prompt.split("\nDATA:\n", 1)[1])
            self.assertEqual(set(data), {"rubric", "responses"})
            self.assertEqual(data["rubric"], {"c1": "First", "c2": "Second"})
            self.assertNotRegex(prompt, r"(?:arm-|candidate-|fake:)")
            ids = tuple(data["responses"])
            with lock:
                attempts = pairs.setdefault(ids, [])
                attempts.append((prompt, cwd, timeout_s))
                attempt = len(attempts)
            results = [{"response_id": rid, "checks": [
                {"criterion": cid, "status": "PASS", "evidence": data["responses"][rid]}
                for cid in data["rubric"]
            ]} for rid in reversed(ids)]
            if "r1" in ids and attempt <= len(faults):
                return faults[attempt - 1](results)
            return json.dumps({"results": results})

        return backend, candidates, pairs

    def assert_pair_attempts(self, candidates, pairs, first_pair_attempts):
        self.assertEqual(candidates, {f"candidate-{i}": 1 for i in range(8)})
        self.assertEqual({ids: len(calls) for ids, calls in pairs.items()}, {
            ("r1", "r2"): first_pair_attempts, ("r3", "r4"): 1,
            ("r5", "r6"): 1, ("r7", "r8"): 1,
        })
        calls = pairs[("r1", "r2")]
        self.assertEqual(len({prompt for prompt, _, _ in calls}), 1)
        self.assertEqual(len({cwd for _, cwd, _ in calls}), first_pair_attempts)
        self.assertTrue(all(not cwd.exists() for _, cwd, _ in calls))
        self.assertTrue(all(0 < timeout <= workflow.DEFAULTS["timeout_s"] for _, _, timeout in calls))

    def test_eight_candidates_publish_four_blind_pairs_with_correct_arm_evidence(self):
        backend, candidates, pairs = self.paired_fixture()
        result = self.run_workflow(backend)
        self.assertEqual(json.loads(self.output.read_bytes()), result)
        self.assertEqual(result["schema_version"], 1)
        evidence = {arm: [check["evidence"] for check in checks]
                    for arm, checks in result["experiment_b"]["unblinded_grades"]["small_fix"].items()}
        self.assertEqual(evidence, {f"arm-{i}": [f"answer-{i}"] * 2 for i in range(8)})
        self.assert_pair_attempts(candidates, pairs, 1)

    def test_retries_only_the_failed_pair_for_retryable_faults(self):
        def deadline(_):
            raise workflow.DeadlineExceeded("model call deadline exceeded")

        def truncated_reply(_):
            raise workflow.InvalidReply("response was truncated")

        faults = {
            "empty": lambda _: " ",
            "malformed": lambda _: "not json",
            "truncated_json": lambda _: '{"results":[',
            "json_recursion": lambda _: "[" * (sys.getrecursionlimit() + 32),
            "schema": lambda _: '{"results":false}',
            "incomplete_response_ids": lambda rows: json.dumps({"results": rows[:1]}),
            "wrong_response_id": lambda rows: json.dumps({"results": [
                {**rows[0], "response_id": "r3"}, rows[1]]}),
            "incomplete_criterion_ids": lambda rows: json.dumps({"results": [
                {**rows[0], "checks": rows[0]["checks"][:1]}, rows[1]]}),
            "deadline": deadline,
            "truncated_reply": truncated_reply,
        }
        for label, fault in faults.items():
            with self.subTest(label=label):
                backend, candidates, pairs = self.paired_fixture((fault,))
                result = self.run_workflow(backend)
                self.assertEqual(json.loads(self.output.read_bytes()), result)
                self.assert_pair_attempts(candidates, pairs, 2)

    def test_repeated_json_recursion_reports_the_failed_pair_and_preserves_output(self):
        nested = "[" * (sys.getrecursionlimit() + 32)
        parse = workflow.strict_json

        def decoder(text):
            if text == nested:
                # CPython versions have different JSON recursion thresholds.
                raise RecursionError("JSON decoder recursion limit exceeded")
            return parse(text)

        backend, candidates, pairs = self.paired_fixture((lambda _: nested,) * 2)
        with mock.patch.object(workflow, "strict_json", side_effect=decoder):
            with self.assertRaisesRegex(workflow.RunError, r"small_fix.*r1.*r2.*recursion"):
                self.run_workflow(backend)
        self.assertEqual(self.output.read_bytes(), b"prior output")
        self.assert_pair_attempts(candidates, pairs, 2)

    def test_short_http_body_retries_the_same_pair_and_publishes_v1(self):
        self.config.update(grader_model="openai_http:grader",
                           arms=[self.arm("no_skill", "first"), self.arm("no_skill", "second")])
        candidates = mock.Mock(spec=self.scripted, return_value="candidate answer")
        records = []
        results = [{"response_id": rid, "checks": [
            {"criterion": cid, "status": "PASS", "evidence": "candidate answer"}
            for cid in ("c1", "c2")
        ]} for rid in ("r1", "r2")]
        body = json.dumps(completion(json.dumps({"results": results}))).encode("utf-8")

        def respond(_):
            sent = body[:len(body) // 2] if len(records) == 1 else body
            return 200, sent, {"Content-Length": str(len(body))}

        with http_fixture(respond, records) as url:
            result = workflow.run({**self.config, "base_url": url}, backends={"fake": candidates})
        self.assertEqual(candidates.call_count, 2)
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0][2], records[1][2])
        data = json.loads(records[0][2]["messages"][1]["content"].split("\nDATA:\n", 1)[1])
        self.assertEqual(data["responses"], {"r1": "candidate answer", "r2": "candidate answer"})
        self.assertEqual(result, json.loads(self.output.read_bytes()))
        self.assertEqual(result["schema_version"], 1)
        self.assertEqual(result["experiment_b"]["unblinded_grades"]["small_fix"],
                         {"first": results[0]["checks"], "second": results[1]["checks"]})

    def test_transport_then_bad_ids_exhaust_one_shared_pair_budget(self):
        def transient(_):
            raise workflow.Retryable("HTTP 503")

        def bad_ids(rows):
            return json.dumps({"results": [{**rows[0], "response_id": "stray"}, rows[1]]})

        backend, candidates, pairs = self.paired_fixture((transient, bad_ids))
        with self.assertRaisesRegex(workflow.RunError, r"small_fix.*r1.*r2.*unexpected=.*stray"):
            self.run_workflow(backend)
        self.assertEqual(self.output.read_bytes(), b"prior output")
        self.assert_pair_attempts(candidates, pairs, 2)

    def test_timed_out_pair_gets_a_fresh_deadline(self):
        self.config.update(max_concurrency=1, timeout_s=5)
        clock = mock.Mock(monotonic=mock.Mock(return_value=10.0))

        def late(_):
            clock.monotonic.return_value += self.config["timeout_s"]
            return '{"results":[]}'

        backend, candidates, pairs = self.paired_fixture((late,))
        with mock.patch.object(workflow, "time", clock):
            self.run_workflow(backend)
        self.assert_pair_attempts(candidates, pairs, 2)
        self.assertEqual([remaining for _, _, remaining in pairs[("r1", "r2")]], [5, 5])

    def test_terminal_pair_failures_do_not_retry_or_publish(self):
        for diagnostic in ("response refused", "non-text tool action", "HTTP 401", "isolation failed"):
            with self.subTest(diagnostic=diagnostic):
                def terminal(_):
                    raise workflow.RunError(diagnostic)

                backend, candidates, pairs = self.paired_fixture((terminal,))
                with self.assertRaisesRegex(workflow.RunError, f"small_fix.*r1.*r2.*{diagnostic}"):
                    self.run_workflow(backend)
                self.assertEqual(self.output.read_bytes(), b"prior output")
                self.assert_pair_attempts(candidates, pairs, 1)

    def test_freezes_every_candidate_prompt_before_first_model_call(self):
        self.profiles()
        self.config.update(arms=[self.arm("no_skill"), self.arm("worktree_full")], max_concurrency=1)

        def backend(prompt, *, schema, **kwargs):
            if schema is None and "new body" not in prompt:
                (self.repo / "current.md").write_text("LATE_WRITE", encoding="utf-8")
            return self.scripted(prompt, schema=schema, **kwargs)

        raw = self.run_workflow(backend)["experiment_b"]["raw_responses"]
        self.assertIn("new body", raw["small_fix:worktree_full"])
        self.assertNotIn("LATE_WRITE", raw["small_fix:worktree_full"])

    def test_structured_output_rejects_duplicate_keys_tails_types_enums_and_extras(self):
        valid = '{"results":[{"response_id":"r1","checks":[{"criterion":"c1","evidence":"ok","status":"PASS"}]}]}'
        cases = [
            ('{"results":[],"results":[]}', "duplicate JSON key"),
            (valid + "\n{}", "Extra data"),
            (valid.replace('"r1"', "1"), "expected string"),
            (valid.replace('"PASS"', '"MAYBE"'), "invalid enum"),
            (valid.replace('"status"', '"extra":1,"status"'), "unexpected=.*extra"),
        ]
        for content, error in cases:
            with self.subTest(error=error):
                def backend(prompt, *, schema, **_):
                    return content if schema else "trial"
                with self.assertRaisesRegex(ValueError, error):
                    self.run_workflow(backend)
                self.assertEqual(self.output.read_bytes(), b"prior output")

    def test_atomic_replace_failure_preserves_prior_output_and_removes_stage(self):
        with mock.patch.object(workflow.os, "replace", side_effect=PermissionError("fixture fault")):
            with self.assertRaisesRegex(PermissionError, "fixture fault"):
                self.run_workflow(self.scripted)
        self.assertEqual(self.output.read_bytes(), b"prior output")
        self.assertEqual(list(self.repo.glob(".eval-*.json")), [])

    def test_shorthand_grade_requires_each_shorthand_and_model_once(self):
        self.config.update(experiments=["A"], shorthand_models=["fake:first", "fake:second"])
        cases = [
            ('{"grades":[]}', "shorthand IDs.*missing=.*term"),
            ('{"grades":[{"id":"extra","scores":{"r1":"PASS","r2":"PASS"},"note":""}]}',
             "shorthand IDs.*unexpected=.*extra"),
            ('{"grades":[{"id":"term","scores":{"r1":"PASS"},"note":""}]}', "scores.*missing=.*r2"),
        ]
        for content, error in cases:
            with self.subTest(error=error):
                def backend(prompt, *, model, **_):
                    return content if model == "grader" else '{"term":"answer"}'
                with self.assertRaisesRegex(ValueError, error):
                    self.run_workflow(backend)
                self.assertEqual(self.output.read_bytes(), b"prior output")


@contextmanager
def http_fixture(respond, records):
    class Endpoint(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            records.append((self.path, self.headers.get("Authorization"), payload))
            status, content, extra_headers = respond(payload)
            data = content if isinstance(content, bytes) else json.dumps(content).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            for name, value in extra_headers.items():
                self.send_header(name, value)
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                return  # Expected if a deadline ended the client.

        def log_message(self, *_):
            return

    with ThreadingHTTPServer(("localhost", 0), Endpoint) as server:
        host, port = server.server_address
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        try:
            yield f"http://{host}:{port}/v1"
        finally:
            server.shutdown()
            thread.join()


def completion(text):
    return {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": text}}]}


class TestPortableTransports(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cwd = Path(directory.name).resolve()
        self.records = []

    def http_call(self, url, schema=None):
        with mock.patch.dict(os.environ, OPENAI_API_KEY="fixture-key"):
            backend = workflow.OpenAIHTTP(url)
        return backend.complete("hello", model="exact-id", schema=schema, role=workflow.ROLE,
                                cwd=self.cwd, timeout_s=5)

    def test_http_strict_schema_and_optional_bearer_no_tools(self):
        schema = workflow.object_schema(value={"type": "string"})
        with http_fixture(lambda _: (200, completion('{"value":"ok"}'), {}), self.records) as url:
            self.assertEqual(self.http_call(url + "/", schema), '{"value":"ok"}')
        path, auth, payload = self.records[0]
        self.assertEqual(len(self.records), 1)
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(auth, "Bearer fixture-key")
        self.assertEqual(payload["model"], "exact-id")
        self.assertNotIn("tools", payload)
        self.assertEqual(payload["messages"][1], {"role": "user", "content": "hello"})
        self.assertEqual(payload["response_format"], {"type": "json_schema",
                         "json_schema": {"name": "evaluation", "schema": schema, "strict": True}})

    def test_http_rejects_redirect_tool_refusal_truncation_empty_and_multiple(self):
        base = {"role": "assistant", "content": "text"}
        def choices(reason, **fields):
            return {"choices": [{"finish_reason": reason, "message": {**base, **fields}}]}

        cases = [
            (302, {}, {"Location": "/must-not-follow"}, "HTTP 302"),
            (200, choices("stop", tool_calls=[{}]), {}, "not text-only"),
            (200, choices("stop", refusal="refused"), {}, "not text-only"),
            (200, choices("length"), {}, "truncated"),
            (200, choices("stop", content=" "), {}, "empty"),
            (200, {"choices": completion("ok")["choices"] * 2}, {}, "exactly one choice"),
        ]
        for status, body, headers, error in cases:
            with self.subTest(error=error):
                self.records.clear()
                with http_fixture(lambda _: (status, body, headers), self.records) as url:
                    with self.assertRaisesRegex(workflow.RunError, error):
                        self.http_call(url)
                self.assertEqual(len(self.records), 1)

    def test_http_wire_distinguishes_incomplete_replies_from_terminal_failures(self):
        def choice(**fields):
            return {"choices": [{"finish_reason": "length",
                                "message": {"role": "assistant", "content": "{", **fields}}]}

        cases = [
            (200, choice(), True, "truncated"),
            (200, choice(refusal="blocked"), False, "refused"),
            (200, choice(tool_calls=[{}]), False, "tool or function call"),
            (200, {"error": {"code": "invalid_api_key"}}, False, "error envelope"),
            (401, {}, False, "HTTP 401"),
        ]
        for status, body, repairable, diagnostic in cases:
            with self.subTest(diagnostic=diagnostic):
                with http_fixture(lambda _: (status, body, {}), self.records) as url:
                    with self.assertRaisesRegex(workflow.RunError, diagnostic) as error:
                        self.http_call(url)
                self.assertEqual(isinstance(error.exception, workflow.InvalidReply), repairable)

    def test_retry_only_explicit_status_with_new_cwd_and_one_deadline(self):
        def respond(_):
            status = {1: 429, 2: 503}.get(len(self.records), 200)
            return status, completion("ok"), {}

        with http_fixture(respond, self.records) as url:
            class Transport(workflow.OpenAIHTTP):
                def complete(self, prompt, **kwargs):
                    attempts.append((kwargs["cwd"], kwargs["timeout_s"]))
                    return super().complete(prompt, **kwargs)
            attempts = []
            plan = type("CallPlan", (), {"repo": self.cwd, "timeout_s": 8})()
            result = workflow.complete(plan, {"http": Transport(url)}, workflow.Model("http", "id"), "hello")
        self.assertEqual(result, "ok")
        self.assertEqual(len(self.records), 3)
        self.assertEqual(len({cwd for cwd, _ in attempts}), 3)
        self.assertGreater(attempts[0][1] - attempts[1][1], 0.9)
        self.assertGreater(attempts[1][1] - attempts[2][1], 1.9)

    def test_http_wall_deadline_kills_worker_waiting_for_body(self):
        requested, release = threading.Event(), threading.Event()

        def respond(_):
            requested.set()
            release.wait(5)
            return 200, completion("too late"), {}

        with http_fixture(respond, self.records) as url:
            backend = workflow.OpenAIHTTP(url)
            start = time.monotonic()
            try:
                with self.assertRaisesRegex(workflow.RunError, "deadline exceeded"):
                    backend.complete("hello", model="id", schema=None, role=workflow.ROLE,
                                     cwd=self.cwd, timeout_s=1)
            finally:
                release.set()
            self.assertTrue(requested.is_set())
            self.assertLess(time.monotonic() - start, 3)

    def test_http_trickling_body_does_not_extend_wall_deadline(self):
        wrote = threading.Event()
        release = threading.Event()

        class Endpoint(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.send_header("Content-Length", "100")
                self.end_headers()
                try:
                    for _ in range(30):
                        self.wfile.write(b" ")
                        self.wfile.flush()
                        wrote.set()
                        if release.wait(0.1):
                            break
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server:
            thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
            thread.start()
            try:
                backend = workflow.OpenAIHTTP(f"http://127.0.0.1:{server.server_port}/v1")
                start = time.monotonic()
                with self.assertRaisesRegex(workflow.DeadlineExceeded, "deadline exceeded"):
                    backend.complete("hello", model="id", schema=None, role=workflow.ROLE,
                                     cwd=self.cwd, timeout_s=0.8)
                self.assertTrue(wrote.is_set())
                self.assertLess(time.monotonic() - start, 2)
            finally:
                release.set()
                server.shutdown()
                thread.join()

    @unittest.skipUnless(os.name == "posix", "Pi process groups require POSIX")
    def test_pi_length_is_repairable_but_a_nontext_action_is_terminal(self):
        with mock.patch.object(workflow.shutil, "which", return_value=sys.executable):
            backend = workflow.Pi(None)
        for block_type, repairable in (("text", True), ("toolCall", False)):
            with self.subTest(block_type=block_type), tempfile.TemporaryDirectory(dir=self.cwd) as root:
                cwd = Path(root) / "work"
                cwd.mkdir()
                ending = {"type": "agent_end", "messages": [{
                    "role": "assistant", "stopReason": "length",
                    "content": [{"type": block_type, "text": "partial"}],
                }]}
                with mock.patch.object(workflow, "process", return_value=(0, json.dumps(ending), "")):
                    with self.assertRaises(workflow.RunError) as error:
                        backend.complete("hello", model="id", schema=None, role=workflow.ROLE, cwd=cwd, timeout_s=5)
                self.assertEqual(isinstance(error.exception, workflow.InvalidReply), repairable)

    @unittest.skipUnless(os.name == "posix", "Pi process groups require POSIX")
    def test_pi_launch_uses_file_not_argv_and_only_clean_environment(self):
        cwd = self.cwd / "work"
        cwd.mkdir()
        long_prompt = "sentinel body " * 18000
        with mock.patch.object(workflow.shutil, "which", return_value=sys.executable):
            backend = workflow.Pi(None)
        with mock.patch.dict(os.environ, PI_CODING_AGENT_DIR="DO_NOT_INHERIT"):
            with mock.patch.object(workflow, "process", return_value=(
                0, json.dumps({"type": "agent_end", "messages": [{"role": "assistant",
                    "stopReason": "stop", "content": [{"type": "text", "text": "ok"}]}]}), "",
            )) as process:
                self.assertEqual(backend.complete(long_prompt, model="model", schema=None,
                                                  role=workflow.ROLE, cwd=cwd, timeout_s=10), "ok")
        command = process.call_args.args[0]
        self.assertLess(sum(len(arg) for arg in command), 8192)
        self.assertEqual(Path(command[-1][1:]).read_text(encoding="utf-8"), long_prompt)
        self.assertEqual(list(cwd.iterdir()), [])
        self.assertNotIn("PI_CODING_AGENT_DIR", process.call_args.kwargs["env"])
        self.assertEqual(set(workflow.PI_FLAGS) - set(command), set())

    @unittest.skipUnless(os.name == "posix", "Pi process groups require POSIX")
    def test_pi_probe_refuses_tool_model_or_ambient_request(self):
        with mock.patch.object(workflow.shutil, "which", return_value=sys.executable):
            backend = workflow.Pi(None)
        for case in ("plain", "annotation", "wrong_annotation", "extra_context", "model", "tools", "ambient"):
            with self.subTest(case=case):
                def launch(prompt, model, schema, cwd, url, key, timeout, *, canary):
                    messages = [
                        {"role": "system", "content": f"{workflow.SYSTEM}\n\n<cwd>\n{cwd}\n</cwd>"},
                        {"role": "user", "content": [{"type": "text", "text":
                            f'<file name="{cwd.parent / "prompt.txt"}">\n{prompt}\n</file>\n'}]},
                    ]
                    payload = {"model": model, "messages": messages}
                    if case in ("annotation", "wrong_annotation", "extra_context"):
                        label = "other" if case == "wrong_annotation" else model
                        annotation = f"<model>\nYou are powered by the model {label} (provider: eval-provider).\n</model>"
                        messages[0]["content"] = f"{workflow.SYSTEM}\n\n{annotation}\n\n<cwd>\n{cwd}\n</cwd>"
                        if case == "extra_context":
                            messages[0]["content"] += "\n\nProject notes"
                    elif case == "model":
                        payload["model"] = "wrong"
                    elif case == "tools":
                        payload["tools"] = [{"name": "read"}]
                    elif case == "ambient":
                        messages[0]["content"] += canary
                    req = urllib.request.Request(url + "/chat/completions", data=json.dumps(payload).encode())
                    with urllib.request.urlopen(req, timeout=timeout) as reply:
                        self.assertIn(b"isolation-ok", reply.read())
                    return "isolation-ok"

                with mock.patch.object(backend, "launch", side_effect=launch):
                    if case in ("plain", "annotation"):
                        backend.verify("model", self.cwd, 5)
                    else:
                        with self.assertRaisesRegex(ValueError, "did not prove"):
                            backend.verify("model", self.cwd, 5)

    @unittest.skipUnless(os.name == "posix", "Pi process groups require POSIX")
    def test_pi_native_isolated_oauth_auth_filtering_and_no_base_url_required(self):
        source_agent = self.cwd / "source_pi_agent"
        source_agent.mkdir()
        auth_data = {
            "google-ai-ultra": {"type": "oauth", "access": "ULTRA_TOKEN", "refresh": "ULTRA_REFRESH"},
            "other-provider": {"type": "api_key", "key": "OTHER_SECRET_MUST_NOT_COPY"},
        }
        raw_auth = json.dumps(auth_data)
        (source_agent / "auth.json").write_text(raw_auth, encoding="utf-8")
        (source_agent / "settings.json").write_text('{"theme":"ambient"}', encoding="utf-8")
        (source_agent / "models.json").write_text('{"providers":{"ambient":{}}}', encoding="utf-8")
        (source_agent / "AGENTS.md").write_text("AMBIENT_AGENTS_MD", encoding="utf-8")
        (source_agent / "skills").mkdir()
        (source_agent / "skills" / "leak.md").write_text("AMBIENT_SKILL", encoding="utf-8")
        cwd = self.cwd / "pi_native_run" / "work"
        cwd.mkdir(parents=True)
        ending = json.dumps({"type": "agent_end", "messages": [{
            "role": "assistant", "provider": "google-ai-ultra", "model": "gemini-4-neon",
            "stopReason": "stop",
            "content": [{"type": "thinking", "thinking": "hmm"}, {"type": "text", "text": "native-ok"}],
        }]})
        captured = {}

        def fake_process(command, *, cwd, timeout_s, stdin=None, env=None):
            agent_dir = Path(env["PI_CODING_AGENT_DIR"])
            captured["command"] = command
            captured["env"] = env
            captured["agent_files"] = sorted(p.name for p in agent_dir.iterdir())
            captured["auth_mode"] = (agent_dir / "auth.json").stat().st_mode & 0o777
            captured["auth_json"] = json.loads((agent_dir / "auth.json").read_text(encoding="utf-8"))
            captured["settings_json"] = json.loads((agent_dir / "settings.json").read_text(encoding="utf-8"))
            captured["prompt"] = Path(command[-1][1:]).read_text(encoding="utf-8")
            return 0, ending, ""

        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {
                  "PI_CODING_AGENT_DIR": str(source_agent),
                  "OPENAI_BASE_URL": "http://127.0.0.1:9999/v1",
                  "OPENAI_API_KEY": "GATEWAY_KEY_MUST_NOT_LEAK",
              }, clear=False),
              mock.patch.object(workflow, "process", side_effect=fake_process)):
            backend = workflow.PiNative()
            result = backend.complete("hello native", model="google-ai-ultra/gemini-4-neon",
                                      schema=None, role=workflow.ROLE, timeout_s=10, cwd=cwd)

        self.assertEqual(result, "native-ok")
        cmd = captured["command"]
        self.assertEqual(set(workflow.PI_FLAGS) - set(cmd), set())
        self.assertEqual(cmd[cmd.index("--provider") + 1], "google-ai-ultra")
        self.assertEqual(cmd[cmd.index("--model") + 1], "gemini-4-neon")
        agent_arg = cmd[cmd.index("--agent-dir") + 1]
        self.assertEqual(captured["env"]["PI_CODING_AGENT_DIR"], agent_arg)
        self.assertNotEqual(agent_arg, str(source_agent))
        self.assertEqual(captured["agent_files"], ["auth.json", "settings.json"])
        self.assertEqual(captured["auth_mode"], 0o600)
        self.assertEqual(captured["auth_json"], {"google-ai-ultra": auth_data["google-ai-ultra"]})
        self.assertNotIn("other-provider", captured["auth_json"])
        self.assertEqual(captured["settings_json"], {"retry": {"enabled": False}})
        self.assertNotIn("OPENAI_BASE_URL", captured["env"])
        self.assertNotIn("OPENAI_API_KEY", captured["env"])
        self.assertEqual(captured["prompt"], "hello native")
        self.assertEqual((source_agent / "auth.json").read_text(encoding="utf-8"), raw_auth)

    @unittest.skipUnless(os.name == "posix", "Pi process groups require POSIX")
    def test_pi_native_provider_mappings_exact_model_verification_and_no_openai_key_leak(self):
        for bad in ("no-slash", "/model", "provider/", "eval-provider/model", "bad provider/model"):
            with self.subTest(bad=bad):
                with self.assertRaises(workflow.InputError):
                    workflow.resolve_model(f"pi_native:{bad}", {})
        self.assertEqual(workflow.parse_pi_native_model("openrouter/org/model:high"), ("openrouter", "org/model:high"))

        empty_agent = self.cwd / "empty_pi"
        empty_agent.mkdir()

        # Gateway OPENAI_API_KEY must NEVER authenticate pi_native:openai/...
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(empty_agent),
                                           "OPENAI_API_KEY": "gateway-key-must-not-forward"}, clear=True)):
            backend = workflow.PiNative()
            with self.assertRaisesRegex(workflow.InputError, "has no credentials"):
                backend.validate_provider("openai")
            with self.assertRaisesRegex(workflow.InputError, "has no credentials"):
                backend.validate_provider("google-ai-ultra")

        # Verify azure, moonshotai, and kimi-coding provider env-var mappings (and azure companion vars).
        provider_cases = [
            ("azure", "gpt-5-mini",
             {"AZURE_OPENAI_API_KEY": "az-key", "AZURE_OPENAI_RESOURCE_NAME": "res-1"},
             {"AZURE_OPENAI_API_KEY": "az-key", "AZURE_OPENAI_RESOURCE_NAME": "res-1"}),
            ("moonshotai", "kimi-k2.6", {"MOONSHOT_API_KEY": "ms-key"}, {"MOONSHOT_API_KEY": "ms-key"}),
            ("kimi-coding", "k3", {"KIMI_API_KEY": "km-key"}, {"KIMI_API_KEY": "km-key"}),
        ]
        for idx, (provider, model_id, env_in, expected_env) in enumerate(provider_cases):
            with self.subTest(provider=provider):
                cwd = self.cwd / f"pi_prov_{idx}" / "work"
                cwd.mkdir(parents=True)
                ending = json.dumps({"type": "agent_end", "messages": [{
                    "role": "assistant", "provider": provider, "model": model_id,
                    "stopReason": "stop", "content": [{"type": "text", "text": "env-ok"}],
                }]})
                with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
                      mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(empty_agent),
                                                   "OPENAI_API_KEY": "gateway-leak", **env_in}, clear=True),
                      mock.patch.object(workflow, "process", return_value=(0, ending, "")) as proc):
                    backend = workflow.PiNative()
                    self.assertEqual(backend.complete("hi", model=f"{provider}/{model_id}", schema=None,
                                                      role=workflow.ROLE, timeout_s=5, cwd=cwd), "env-ok")
                env = proc.call_args.kwargs["env"]
                for k, v in expected_env.items():
                    self.assertEqual(env[k], v)
                self.assertNotIn("OPENAI_API_KEY", env)
                self.assertFalse((Path(env["PI_CODING_AGENT_DIR"]) / "auth.json").exists())

        # Exact Pi provider/model verification offline: reject fuzzy match ("mini" vs "mini-07") and runtime mismatch.
        table = (
            "provider         model        context  max-out  thinking  images\n"
            "google-ai-ultra  mini-07      1.0M     65.5K    yes       yes\n"
            "google-ai-ultra  gemini-4-neon  1.0M   65.5K    yes       yes\n"
        )
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(empty_agent),
                                           "GEMINI_API_KEY": "gem-key"}, clear=True)):
            backend = workflow.PiNative()
            catalog = workflow._parse_pi_models_table(table)
            self.assertEqual(backend.verify_model("google-ai-ultra/mini-07", self.cwd, 5, catalog=catalog),
                             ("mini-07", None))
            self.assertEqual(backend.verify_model("google-ai-ultra/gemini-4-neon:high", self.cwd, 5, catalog=catalog),
                             ("gemini-4-neon", "high"))
            with self.assertRaisesRegex(workflow.InputError, "not an exact model ID"):
                backend.verify_model("google-ai-ultra/mini", self.cwd, 5, catalog=catalog)
            with self.assertRaisesRegex(workflow.InputError, "not an exact model ID"):
                backend.verify_model("google/mini-07", self.cwd, 5, catalog=catalog)

            # Runtime assistant response with mismatched model/provider is also rejected.
            cwd_mis = self.cwd / "pi_mismatch" / "work"
            cwd_mis.mkdir(parents=True)
            wrong_ending = json.dumps({"type": "agent_end", "messages": [{
                "role": "assistant", "provider": "google", "model": "mini-07",
                "stopReason": "stop", "content": [{"type": "text", "text": "oops"}],
            }]})
            with mock.patch.object(workflow, "process", return_value=(0, wrong_ending, "")):
                with self.assertRaisesRegex(workflow.RunError, "model did not match"):
                    backend.complete("hi", model="google/mini", schema=None,
                                     role=workflow.ROLE, timeout_s=5, cwd=cwd_mis)

    @unittest.skipUnless(os.name == "posix", "CLI process groups require POSIX")
    def test_mixed_backend_run_pi_and_pi_native_with_mocked_subprocesses(self):
        repo = self.cwd / "mixed_repo"
        repo.mkdir()
        (repo / "current.md").write_text('---\nroleReminder: "Rule."\n---\nbody\n', encoding="utf-8")
        (repo / "suite.json").write_text(json.dumps({
            "schema_version": 1,
            "name": "mixed",
            "target_kind": "specialist",
            "skills": {"s1": {"files": ["current.md"]}},
            "scenarios": {"s1": {"prompt": "Decide.", "rubric": [
                {"id": "c1", "description": "First"}, {"id": "c2", "description": "Second"},
            ]}},
            "shorthands": [{"id": "t1", "question": "Define t1.", "gold": "Gold t1."}],
        }), encoding="utf-8")
        pi_src = self.cwd / "pi_src"
        pi_src.mkdir()
        (pi_src / "auth.json").write_text(json.dumps({
            "google-ai-ultra": {"type": "oauth", "access": "tok"},
            "anthropic": {"type": "api_key", "key": "anth-tok"},
        }), encoding="utf-8")
        calls = []

        def fake_process(command, *, cwd, timeout_s, stdin=None, env=None):
            if "--list-models" in command:
                return 0, "provider model\ngoogle-ai-ultra gemini-4-neon\nanthropic claude-example\n", ""
            provider = command[command.index("--provider") + 1]
            model = command[command.index("--model") + 1]
            prompt_text = Path(command[-1][1:]).read_text(encoding="utf-8")
            calls.append((provider, model))
            if "Return one JSON document matching this schema:" in prompt_text:
                data = json.loads(prompt_text.split("\nDATA:\n", 1)[1].split("\n\nReturn one JSON", 1)[0])
                if "answers" in data:
                    text = json.dumps({"grades": [{"id": "t1", "note": "ok", "scores": {k: "PASS" for k in data["answers"]}}]})
                elif "responses" in data:
                    text = json.dumps({"results": [{"response_id": rid, "checks": [
                        {"criterion": cid, "status": "PASS", "evidence": "ok"} for cid in ("c1", "c2")
                    ]} for rid in data["responses"]]})
                else:
                    text = json.dumps({"t1": f"{provider} recall"})
            else:
                text = f"{provider} candidate reply"
            out = json.dumps({"type": "agent_end", "messages": [{
                "role": "assistant", "provider": provider, "model": model,
                "stopReason": "stop", "content": [{"type": "text", "text": text}],
            }]})
            return 0, out, ""

        config = {
            "repo": str(repo),
            "suite": "suite.json",
            "output": "mixed_out.json",
            "experiments": ["A", "B"],
            "base_url": "http://127.0.0.1:8080/v1",
            "model_alias": {
                "flash": "pi:group/deepseek-v4.1-flash",
                "neon": "pi_native:google-ai-ultra/gemini-4-neon",
                "judge": "pi_native:anthropic/claude-example",
            },
            "grader_model": "judge",
            "shorthand_models": ["flash", "neon", "judge"],
            "arms": [
                {"name": "flash_arm", "mode": "no_skill", "model": "flash"},
                {"name": "neon_arm", "mode": "worktree_full", "model": "neon"},
                {"name": "judge_arm", "mode": "worktree_full", "model": "judge"},
            ],
        }
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(pi_src)}, clear=False),
              mock.patch.object(workflow.Pi, "verify", return_value=None) as pi_verify_spy,
              mock.patch.object(workflow, "process", side_effect=fake_process)):
            artifact = workflow.run(config)

        pi_verify_spy.assert_called_once()
        self.assertEqual(artifact["backends"], ["pi", "pi_native"])
        self.assertEqual(artifact["models"], {
            "flash": "pi:group/deepseek-v4.1-flash",
            "neon": "pi_native:google-ai-ultra/gemini-4-neon",
            "judge": "pi_native:anthropic/claude-example",
        })
        self.assertEqual(set(artifact["experiment_a"]["answers"]), {"flash", "neon", "judge"})
        self.assertEqual(set(artifact["experiment_b"]["unblinded_grades"]["s1"]),
                         {"flash_arm", "neon_arm", "judge_arm"})
        self.assertIn(("eval-provider", "group/deepseek-v4.1-flash"), calls)
        self.assertIn(("google-ai-ultra", "gemini-4-neon"), calls)
        self.assertIn(("anthropic", "claude-example"), calls)
        report_proc = run_cli("report", "--input", str(repo / "mixed_out.json"))
        self.assertEqual(report_proc.returncode, 0, report_proc.stdout + report_proc.stderr)

    @unittest.skipUnless(os.name == "posix", "CLI process groups require POSIX")
    def test_pi_native_ignores_unused_base_url_while_pi_still_requires_it(self):
        repo = self.cwd / "no_url_repo"
        repo.mkdir()
        (repo / "suite.json").write_text(json.dumps({
            "schema_version": 1, "name": "nourl", "target_kind": "specialist",
            "skills": {"s1": {"files": ["suite.json"]}},
            "scenarios": {"s1": {"prompt": "Decide.", "rubric": [{"id": "c1", "description": "First"}]}},
        }), encoding="utf-8")
        pi_src = self.cwd / "pi_src2"
        pi_src.mkdir()
        (pi_src / "auth.json").write_text(json.dumps({"google-ai-ultra": {"type": "oauth", "access": "tok"}}), encoding="utf-8")

        def fake_process(command, *, cwd, timeout_s, stdin=None, env=None):
            if "--list-models" in command:
                return 0, "provider model\ngoogle-ai-ultra gemini-4-neon\n", ""
            provider = command[command.index("--provider") + 1]
            model = command[command.index("--model") + 1]
            prompt_text = Path(command[-1][1:]).read_text(encoding="utf-8")
            if "Return one JSON document matching this schema:" in prompt_text:
                data = json.loads(prompt_text.split("\nDATA:\n", 1)[1].split("\n\nReturn one JSON", 1)[0])
                text = json.dumps({"results": [{"response_id": rid, "checks": [
                    {"criterion": "c1", "status": "PASS", "evidence": "ok"}
                ]} for rid in data["responses"]]})
            else:
                text = "native reply"
            out = json.dumps({"type": "agent_end", "messages": [{
                "role": "assistant", "provider": provider, "model": model,
                "stopReason": "stop", "content": [{"type": "text", "text": text}],
            }]})
            return 0, out, ""

        base_cfg = {
            "repo": str(repo), "suite": "suite.json", "output": "out.json", "experiments": ["B"],
            "base_url": "not-a-valid-url-and-unused",
            "grader_model": "pi_native:google-ai-ultra/gemini-4-neon",
            "arms": [
                {"name": "n1", "mode": "no_skill", "model": "pi_native:google-ai-ultra/gemini-4-neon"},
                {"name": "n2", "mode": "no_skill", "model": "pi_native:google-ai-ultra/gemini-4-neon"},
            ],
        }
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {
                  "PI_CODING_AGENT_DIR": str(pi_src),
                  "OPENAI_BASE_URL": "ftp://ignored-ambient-url",
              }, clear=True),
              mock.patch.object(workflow.Pi, "verify", return_value=None) as pi_verify_spy,
              mock.patch.object(workflow, "process", side_effect=fake_process)):
            artifact = workflow.run(base_cfg)
            pi_verify_spy.assert_called_once()
            self.assertEqual(artifact["backends"], ["pi_native"])

        # Backward-compatibility check: pi (OpenAI-compat) still requires --base-url or OPENAI_BASE_URL.
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(pi_src)}, clear=True)):
            pi_cfg = {k: v for k, v in base_cfg.items() if k != "base_url"}
            pi_cfg["arms"] = [{"name": "p", "mode": "no_skill", "model": "pi:group/model"}]
            with self.assertRaisesRegex(workflow.InputError, "pi requires --base-url or OPENAI_BASE_URL"):
                workflow.run(pi_cfg)

    @unittest.skipUnless(os.name == "posix", "Pi process groups require POSIX")
    def test_pi_native_models_json_provider_isolation_and_fail_closed(self):
        self.assertEqual(
            workflow.resolve_model("pi_native:magpie/group/deepseek-v4.1-flash", {}),
            workflow.Model("pi_native", "magpie/group/deepseek-v4.1-flash"),
        )
        self.assertEqual(
            workflow.parse_pi_native_model("magpie/group/deepseek-v4.1-flash:high"),
            ("magpie", "group/deepseek-v4.1-flash:high"),
        )

        repo = self.cwd / "magpie_repo"
        repo.mkdir()
        (repo / "suite.json").write_text(json.dumps({
            "schema_version": 1, "name": "magpie", "target_kind": "specialist",
            "skills": {"s1": {"files": ["suite.json"]}},
            "scenarios": {"s1": {"prompt": "Decide.", "rubric": [{"id": "c1", "description": "First"}]}},
        }), encoding="utf-8")

        source_agent = self.cwd / "source_magpie_agent"
        source_agent.mkdir()
        models_data = {
            "providers": {
                "magpie": {
                    "name": "magpie",
                    "api": "openai-completions",
                    "baseUrl": "https://magpie.example.invalid/v1",
                    "apiKey": "MAGPIE_LOCAL_SYNTHETIC_KEY",
                    "models": [
                        {"id": "group/deepseek-v4.1-flash", "name": "DeepSeek V4.1 Flash", "contextWindow": 1000000, "maxTokens": 8192},
                        {"id": "group/claude-opus-5.5", "name": "Claude Opus 5.5", "contextWindow": 872000, "maxTokens": 16384},
                    ],
                },
                "other-provider": {
                    "name": "other-provider",
                    "api": "openai-completions",
                    "baseUrl": "https://other.example.invalid/v1",
                    "apiKey": "OTHER_PROVIDER_SECRET_MUST_NOT_COPY",
                    "models": [{"id": "other/model", "name": "Other"}],
                },
            }
        }
        raw_models = json.dumps(models_data)
        raw_auth = json.dumps({"google-ai-ultra": {"type": "oauth", "access": "ULTRA_TOKEN_MUST_NOT_COPY"}})
        (source_agent / "models.json").write_text(raw_models, encoding="utf-8")
        (source_agent / "auth.json").write_text(raw_auth, encoding="utf-8")
        (source_agent / "settings.json").write_text('{"theme":"ambient"}', encoding="utf-8")
        (source_agent / "AGENTS.md").write_text("AMBIENT_AGENTS_MD", encoding="utf-8")
        (source_agent / "skills").mkdir()
        (source_agent / "skills" / "leak.md").write_text("AMBIENT_SKILL", encoding="utf-8")
        (source_agent / "extensions").mkdir()
        (source_agent / "extensions" / "leak.js").write_text("AMBIENT_EXT", encoding="utf-8")

        captured_list = []
        captured_complete = []

        def fake_process(command, *, cwd, timeout_s, stdin=None, env=None):
            agent_dir = Path(env["PI_CODING_AGENT_DIR"])
            snapshot = {
                "command": command,
                "env": env,
                "agent_files": sorted(p.name for p in agent_dir.iterdir()),
                "models_mode": (agent_dir / "models.json").stat().st_mode & 0o777,
                "models_json": json.loads((agent_dir / "models.json").read_text(encoding="utf-8")),
                "settings_json": json.loads((agent_dir / "settings.json").read_text(encoding="utf-8")),
            }
            if "--list-models" in command:
                captured_list.append(snapshot)
                return 0, (
                    "provider model\n"
                    "magpie group/deepseek-v4.1-flash\n"
                    "magpie group/claude-opus-5.5\n"
                ), ""
            captured_complete.append(snapshot)
            provider = command[command.index("--provider") + 1]
            model = command[command.index("--model") + 1]
            prompt_text = Path(command[-1][1:]).read_text(encoding="utf-8")
            if "Return one JSON document matching this schema:" in prompt_text:
                data = json.loads(prompt_text.split("\nDATA:\n", 1)[1].split("\n\nReturn one JSON", 1)[0])
                text = json.dumps({"results": [{"response_id": rid, "checks": [
                    {"criterion": "c1", "status": "PASS", "evidence": "ok"}
                ]} for rid in data["responses"]]})
            else:
                text = "magpie reply"
            out = json.dumps({"type": "agent_end", "messages": [{
                "role": "assistant", "provider": provider, "model": model,
                "stopReason": "stop", "content": [{"type": "text", "text": text}],
            }]})
            return 0, out, ""

        cfg = {
            "repo": str(repo), "suite": "suite.json", "output": "magpie_out.json", "experiments": ["B"],
            "grader_model": "pi_native:magpie/group/deepseek-v4.1-flash",
            "arms": [
                {"name": "m1", "mode": "no_skill", "model": "pi_native:magpie/group/deepseek-v4.1-flash"},
                {"name": "m2", "mode": "no_skill", "model": "pi_native:magpie/group/deepseek-v4.1-flash:high"},
            ],
        }
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {
                  "PI_CODING_AGENT_DIR": str(source_agent),
                  "OPENAI_BASE_URL": "http://127.0.0.1:9999/v1",
                  "OPENAI_API_KEY": "GATEWAY_KEY_MUST_NOT_LEAK",
              }, clear=True),
              mock.patch.object(workflow.Pi, "verify", return_value=None),
              mock.patch.object(workflow, "process", side_effect=fake_process)):
            artifact = workflow.run(cfg)

        self.assertEqual(artifact["backends"], ["pi_native"])
        self.assertEqual(artifact["models"]["pi_native:magpie/group/deepseek-v4.1-flash"],
                         "pi_native:magpie/group/deepseek-v4.1-flash")
        self.assertEqual(len(captured_list), 1)
        self.assertEqual(captured_list[0]["agent_files"], ["models.json", "settings.json"])
        self.assertEqual(captured_list[0]["models_mode"], 0o600)
        self.assertEqual(list(captured_list[0]["models_json"]["providers"].keys()), ["magpie"])
        self.assertNotIn("other-provider", captured_list[0]["models_json"]["providers"])

        self.assertGreaterEqual(len(captured_complete), 2)
        for snap in captured_complete:
            cmd = snap["command"]
            self.assertEqual(set(workflow.PI_FLAGS) - set(cmd), set())
            self.assertEqual(cmd[cmd.index("--provider") + 1], "magpie")
            self.assertEqual(cmd[cmd.index("--model") + 1], "group/deepseek-v4.1-flash")
            self.assertNotEqual(cmd[cmd.index("--agent-dir") + 1], str(source_agent))
            self.assertEqual(snap["agent_files"], ["models.json", "settings.json"])
            self.assertEqual(snap["models_mode"], 0o600)
            self.assertEqual(snap["settings_json"], {"retry": {"enabled": False}})
            self.assertEqual(list(snap["models_json"]["providers"].keys()), ["magpie"])
            forwarded_models = snap["models_json"]["providers"]["magpie"]["models"]
            self.assertEqual([m["id"] for m in forwarded_models], ["group/deepseek-v4.1-flash"])
            self.assertNotIn("OPENAI_API_KEY", snap["env"])
            self.assertNotIn("OPENAI_BASE_URL", snap["env"])
        self.assertTrue(any("--thinking" in s["command"] and s["command"][s["command"].index("--thinking") + 1] == "high"
                            for s in captured_complete))
        self.assertEqual((source_agent / "models.json").read_text(encoding="utf-8"), raw_models)
        self.assertEqual((source_agent / "auth.json").read_text(encoding="utf-8"), raw_auth)

        # Positive control: google-ai-ultra OAuth from the same source_agent dir does NOT copy models.json.
        cwd_oauth = self.cwd / "oauth_same_dir" / "work"
        cwd_oauth.mkdir(parents=True)
        oauth_ending = json.dumps({"type": "agent_end", "messages": [{
            "role": "assistant", "provider": "google-ai-ultra", "model": "gemini-4-neon",
            "stopReason": "stop", "content": [{"type": "text", "text": "oauth-still-ok"}],
        }]})
        oauth_files = []

        def fake_oauth_process(command, *, cwd, timeout_s, stdin=None, env=None):
            oauth_files.extend(sorted(p.name for p in Path(env["PI_CODING_AGENT_DIR"]).iterdir()))
            return 0, oauth_ending, ""

        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(source_agent)}, clear=True),
              mock.patch.object(workflow, "process", side_effect=fake_oauth_process)):
            self.assertEqual(
                workflow.PiNative().complete("hi", model="google-ai-ultra/gemini-4-neon",
                                             schema=None, role=workflow.ROLE, timeout_s=5, cwd=cwd_oauth),
                "oauth-still-ok",
            )
        self.assertEqual(oauth_files, ["auth.json", "settings.json"])

        # Positive control: env-var-referenced apiKey in models.json forwards only that variable; unset fails closed.
        env_ref_agent = self.cwd / "env_ref_agent"
        env_ref_agent.mkdir()
        (env_ref_agent / "models.json").write_text(json.dumps({
            "providers": {
                "magpie": {
                    "api": "openai-completions",
                    "baseUrl": "https://magpie.example.invalid/v1",
                    "apiKey": "${MAGPIE_CUSTOM_KEY}",
                    "models": [{"id": "group/deepseek-v4.1-flash"}],
                }
            }
        }), encoding="utf-8")
        cwd_env = self.cwd / "magpie_env_ref" / "work"
        cwd_env.mkdir(parents=True)
        ok_ending = json.dumps({"type": "agent_end", "messages": [{
            "role": "assistant", "provider": "magpie", "model": "group/deepseek-v4.1-flash",
            "stopReason": "stop", "content": [{"type": "text", "text": "env-ref-ok"}],
        }]})
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {
                  "PI_CODING_AGENT_DIR": str(env_ref_agent),
                  "MAGPIE_CUSTOM_KEY": "SYNTHETIC_REF_SECRET",
                  "UNRELATED_SECRET": "MUST_NOT_FORWARD",
              }, clear=True),
              mock.patch.object(workflow, "process", return_value=(0, ok_ending, "")) as proc_env):
            backend = workflow.PiNative()
            self.assertEqual(backend.complete("hi", model="magpie/group/deepseek-v4.1-flash",
                                              schema=None, role=workflow.ROLE, timeout_s=5, cwd=cwd_env), "env-ref-ok")
        self.assertEqual(proc_env.call_args.kwargs["env"]["MAGPIE_CUSTOM_KEY"], "SYNTHETIC_REF_SECRET")
        self.assertNotIn("UNRELATED_SECRET", proc_env.call_args.kwargs["env"])

        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(env_ref_agent)}, clear=True)):
            backend = workflow.PiNative()
            with self.assertRaisesRegex(workflow.InputError, "MAGPIE_CUSTOM_KEY"):
                backend.validate_provider("magpie")

        # Negative cases: missing models.json, missing provider, missing apiKey, empty models, malformed JSON, missing model.
        empty_agent = self.cwd / "missing_models_agent"
        empty_agent.mkdir()
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(empty_agent)}, clear=True)):
            with self.assertRaisesRegex(workflow.InputError, "has no credentials"):
                workflow.PiNative().validate_provider("magpie")

        no_provider_agent = self.cwd / "no_provider_agent"
        no_provider_agent.mkdir()
        (no_provider_agent / "models.json").write_text(json.dumps({"providers": {"other": {"apiKey": "k", "models": [{"id": "m"}]}}}), encoding="utf-8")
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(no_provider_agent)}, clear=True)):
            with self.assertRaisesRegex(workflow.InputError, "has no credentials"):
                workflow.PiNative().validate_provider("magpie")

        no_key_agent = self.cwd / "no_key_agent"
        no_key_agent.mkdir()
        (no_key_agent / "models.json").write_text(json.dumps({"providers": {"magpie": {"baseUrl": "https://x.invalid/v1", "models": [{"id": "group/deepseek-v4.1-flash"}]}}}), encoding="utf-8")
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(no_key_agent)}, clear=True)):
            with self.assertRaisesRegex(workflow.InputError, "has no credentials"):
                workflow.PiNative().validate_provider("magpie")

        no_models_agent = self.cwd / "no_models_agent"
        no_models_agent.mkdir()
        (no_models_agent / "models.json").write_text(json.dumps({"providers": {"magpie": {"apiKey": "k", "models": []}}}), encoding="utf-8")
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(no_models_agent)}, clear=True)):
            with self.assertRaisesRegex(workflow.InputError, "defines no models"):
                workflow.PiNative().validate_provider("magpie")

        bad_json_agent = self.cwd / "bad_json_agent"
        bad_json_agent.mkdir()
        (bad_json_agent / "models.json").write_text("{not-json", encoding="utf-8")
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(bad_json_agent)}, clear=True)):
            with self.assertRaisesRegex(workflow.InputError, "failed to read Pi models.json"):
                workflow.PiNative().validate_provider("magpie")

        # Missing model fails closed both in workflow.run (verify_model) and direct PiNative.complete without spawning pi.
        missing_model_cfg = {
            **cfg,
            "arms": [{"name": "m1", "mode": "no_skill", "model": "pi_native:magpie/group/does-not-exist"}],
        }
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(source_agent)}, clear=True),
              mock.patch.object(workflow.Pi, "verify", return_value=None),
              mock.patch.object(workflow, "process", side_effect=fake_process)):
            with self.assertRaisesRegex(workflow.InputError, "not an exact model ID"):
                workflow.run(missing_model_cfg)

        cwd_missing = self.cwd / "magpie_missing_direct" / "work"
        cwd_missing.mkdir(parents=True)
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(source_agent)}, clear=True),
              mock.patch.object(workflow, "process") as proc_never):
            with self.assertRaisesRegex(workflow.InputError, "not defined in models.json"):
                workflow.PiNative().complete("hi", model="magpie/group/does-not-exist",
                                             schema=None, role=workflow.ROLE, timeout_s=5, cwd=cwd_missing)
        proc_never.assert_not_called()

        # codex: remains strictly refused even alongside valid pi_native:magpie/... models.
        codex_cfg = {
            **cfg,
            "arms": [
                {"name": "m1", "mode": "no_skill", "model": "pi_native:magpie/group/deepseek-v4.1-flash"},
                {"name": "c1", "mode": "no_skill", "model": "codex:gpt-6.3-astra"},
            ],
        }
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(source_agent)}, clear=True)):
            with self.assertRaisesRegex(workflow.InputError, "codex is unavailable"):
                workflow.run(codex_cfg)

    @unittest.skipUnless(os.name == "posix", "Pi process groups require POSIX")
    def test_pi_non_stop_reason_and_error_message_diagnostics(self):
        source_agent = self.cwd / "diag_agent"
        source_agent.mkdir()
        (source_agent / "models.json").write_text(json.dumps({
            "providers": {
                "magpie": {
                    "api": "openai-completions",
                    "baseUrl": "https://magpie.example.invalid/v1",
                    "apiKey": "SYNTHETIC_DIAG_KEY",
                    "models": [{"id": "group/deepseek-v4.1-flash"}],
                }
            }
        }), encoding="utf-8")

        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(source_agent)}, clear=True)):
            pi_backend = workflow.Pi(None)
            native_backend = workflow.PiNative()

        # Positive control: stopReason="stop" returns assistant text cleanly on both Pi and PiNative.
        ok_out = json.dumps({"type": "agent_end", "messages": [{
            "role": "assistant", "provider": "magpie", "model": "group/deepseek-v4.1-flash",
            "stopReason": "stop", "content": [{"type": "text", "text": "clean-stop-ok"}],
        }]})
        with tempfile.TemporaryDirectory(dir=self.cwd) as root:
            cwd = Path(root) / "work"
            cwd.mkdir()
            with mock.patch.object(workflow, "process", return_value=(0, ok_out, "")):
                self.assertEqual(
                    native_backend.complete("hi", model="magpie/group/deepseek-v4.1-flash",
                                            schema=None, role=workflow.ROLE, timeout_s=5, cwd=cwd),
                    "clean-stop-ok",
                )

        # Non-stop with errorMessage surfaces verbatim stopReason and errorMessage on both Pi and PiNative.
        err_out = json.dumps({"type": "agent_end", "messages": [{
            "role": "assistant", "provider": "magpie", "model": "group/deepseek-v4.1-flash",
            "stopReason": "error", "errorMessage": "404 model not found: group/deepseek-v4.1-flash",
            "content": [],
        }]})
        for label, call_fn in (
            ("pi", lambda c: pi_backend.complete("hi", model="m", schema=None, role=workflow.ROLE, timeout_s=5, cwd=c)),
            ("pi_native", lambda c: native_backend.complete("hi", model="magpie/group/deepseek-v4.1-flash",
                                                            schema=None, role=workflow.ROLE, timeout_s=5, cwd=c)),
        ):
            with self.subTest(backend=label), tempfile.TemporaryDirectory(dir=self.cwd) as root:
                cwd = Path(root) / "work"
                cwd.mkdir()
                with mock.patch.object(workflow, "process", return_value=(0, err_out, "")):
                    with self.assertRaises(workflow.RunError) as ctx:
                        call_fn(cwd)
                self.assertNotIsInstance(ctx.exception, workflow.Retryable)
                self.assertNotIsInstance(ctx.exception, workflow.InvalidReply)
                msg = str(ctx.exception)
                self.assertIn("stopReason=error", msg)
                self.assertIn("404 model not found: group/deepseek-v4.1-flash", msg)

        # Non-stop without errorMessage surfaces verbatim stopReason cleanly without errorMessage label.
        aborted_out = json.dumps({"type": "agent_end", "messages": [{
            "role": "assistant", "provider": "magpie", "model": "group/deepseek-v4.1-flash",
            "stopReason": "aborted", "content": [],
        }]})
        with tempfile.TemporaryDirectory(dir=self.cwd) as root:
            cwd = Path(root) / "work"
            cwd.mkdir()
            with mock.patch.object(workflow, "process", return_value=(0, aborted_out, "")):
                with self.assertRaises(workflow.RunError) as ctx:
                    native_backend.complete("hi", model="magpie/group/deepseek-v4.1-flash",
                                            schema=None, role=workflow.ROLE, timeout_s=5, cwd=cwd)
        self.assertIn("stopReason=aborted", str(ctx.exception))
        self.assertNotIn("errorMessage=", str(ctx.exception))

        # Oversized multi-line errorMessage is bounded and flattened to one line.
        huge_err = ("upstream failure line1\nline2 " + "X" * 2000)
        huge_out = json.dumps({"type": "agent_end", "messages": [{
            "role": "assistant", "provider": "magpie", "model": "group/deepseek-v4.1-flash",
            "stopReason": "error", "errorMessage": huge_err, "content": [],
        }]})
        with tempfile.TemporaryDirectory(dir=self.cwd) as root:
            cwd = Path(root) / "work"
            cwd.mkdir()
            with mock.patch.object(workflow, "process", return_value=(0, huge_out, "")):
                with self.assertRaises(workflow.RunError) as ctx:
                    native_backend.complete("hi", model="magpie/group/deepseek-v4.1-flash",
                                            schema=None, role=workflow.ROLE, timeout_s=5, cwd=cwd)
        msg = str(ctx.exception)
        self.assertIn("stopReason=error", msg)
        self.assertIn("upstream failure line1 line2", msg)
        self.assertNotIn("\n", msg)
        self.assertTrue(msg.endswith("...)"))
        self.assertLess(len(msg), 700)

        # Rate-limit errorMessage still raises Retryable; stopReason="length" still raises InvalidReply.
        rate_out = json.dumps({"type": "agent_end", "messages": [{
            "role": "assistant", "provider": "magpie", "model": "group/deepseek-v4.1-flash",
            "stopReason": "error", "errorMessage": "HTTP 429 Too Many Requests", "content": [],
        }]})
        with tempfile.TemporaryDirectory(dir=self.cwd) as root:
            cwd = Path(root) / "work"
            cwd.mkdir()
            with mock.patch.object(workflow, "process", return_value=(0, rate_out, "")):
                with self.assertRaises(workflow.Retryable):
                    native_backend.complete("hi", model="magpie/group/deepseek-v4.1-flash",
                                            schema=None, role=workflow.ROLE, timeout_s=5, cwd=cwd)

    @unittest.skipUnless(os.name == "posix", "Pi process groups require POSIX")
    def test_pi_native_r1_security_and_diagnostic_hardening(self):
        # 1) OAuth-backed provider NEVER reads or copies models.json, even when models.json is malformed or defines that provider.
        corrupt_agent = self.cwd / "corrupt_models_oauth_agent"
        corrupt_agent.mkdir()
        (corrupt_agent / "auth.json").write_text(json.dumps({
            "google-ai-ultra": {"type": "oauth", "access": "OAUTH_ACCESS_SECRET_11111", "refresh": "OAUTH_REFRESH_22222"},
        }), encoding="utf-8")
        (corrupt_agent / "models.json").write_text("{malformed-unrelated-models-json", encoding="utf-8")
        oauth_ok = json.dumps({"type": "agent_end", "messages": [{
            "role": "assistant", "provider": "google-ai-ultra", "model": "gemini-4-neon",
            "stopReason": "stop", "content": [{"type": "text", "text": "oauth-isolated-ok"}],
        }]})
        oauth_files = []

        def capture_oauth(command, *, cwd, timeout_s, stdin=None, env=None):
            oauth_files.extend(sorted(p.name for p in Path(env["PI_CODING_AGENT_DIR"]).iterdir()))
            return 0, oauth_ok, ""

        cwd_oauth = self.cwd / "oauth_corrupt_models" / "work"
        cwd_oauth.mkdir(parents=True)
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(corrupt_agent)}, clear=True),
              mock.patch.object(workflow, "process", side_effect=capture_oauth)):
            backend = workflow.PiNative()
            backend.validate_provider("google-ai-ultra")
            self.assertEqual(
                backend.complete("hi", model="google-ai-ultra/gemini-4-neon",
                                 schema=None, role=workflow.ROLE, timeout_s=5, cwd=cwd_oauth),
                "oauth-isolated-ok",
            )
            # Negative pair: models.json-backed provider still fails closed on malformed models.json.
            with self.assertRaisesRegex(workflow.InputError, "failed to read Pi models.json"):
                backend.validate_provider("magpie")
        self.assertEqual(oauth_files, ["auth.json", "settings.json"])

        # 2) Auth-backed provider with same-named models.json entry never copies models.json or unrelated models,
        #    and models.json narrowing fails closed on missing model ID instead of returning other models.
        overlap_agent = self.cwd / "overlap_auth_models_agent"
        overlap_agent.mkdir()
        (overlap_agent / "auth.json").write_text(json.dumps({
            "google-ai-ultra": {"type": "oauth", "access": "OAUTH_ACCESS_SECRET_11111"},
        }), encoding="utf-8")
        (overlap_agent / "models.json").write_text(json.dumps({
            "providers": {
                "google-ai-ultra": {
                    "api": "openai-completions", "baseUrl": "https://x.invalid/v1", "apiKey": "UNUSED",
                    "models": [{"id": "unrelated-other-model"}],
                },
                "magpie": {
                    "api": "openai-completions", "baseUrl": "https://m.invalid/v1", "apiKey": "MAGPIE_ECHO_SECRET_98765",
                    "models": [{"id": "group/deepseek-v4.1-flash"}, {"id": "group/other-model"}],
                },
            }
        }), encoding="utf-8")
        overlap_files = []

        def capture_overlap(command, *, cwd, timeout_s, stdin=None, env=None):
            overlap_files.extend(sorted(p.name for p in Path(env["PI_CODING_AGENT_DIR"]).iterdir()))
            return 0, oauth_ok, ""

        cwd_overlap = self.cwd / "oauth_overlap_models" / "work"
        cwd_overlap.mkdir(parents=True)
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(overlap_agent)}, clear=True),
              mock.patch.object(workflow, "process", side_effect=capture_overlap)):
            backend = workflow.PiNative()
            self.assertEqual(
                backend.complete("hi", model="google-ai-ultra/gemini-4-neon",
                                 schema=None, role=workflow.ROLE, timeout_s=5, cwd=cwd_overlap),
                "oauth-isolated-ok",
            )
            with self.assertRaisesRegex(workflow.InputError, "not defined in models.json"):
                backend._narrow_models_entry(
                    "magpie",
                    {"apiKey": "MAGPIE_ECHO_SECRET_98765", "models": [{"id": "group/other-model"}]},
                    "group/missing-id",
                )
        self.assertEqual(overlap_files, ["auth.json", "settings.json"])

        # 3) Inline env refs in models.json: set passes & forwards only referenced vars; unset fails closed.
        inline_agent = self.cwd / "inline_env_agent"
        inline_agent.mkdir()
        (inline_agent / "models.json").write_text(json.dumps({
            "providers": {
                "magpie": {
                    "api": "openai-completions",
                    "baseUrl": "https://m.invalid/v1",
                    "apiKey": "prefix-${INLINE_API_PART}-$$lit-$!bang",
                    "headers": {"Authorization": "Bearer ${INLINE_HDR_TOKEN}"},
                    "models": [{
                        "id": "group/deepseek-v4.1-flash",
                        "headers": {"X-Tag": "tag-$INLINE_MODEL_VAR"},
                    }],
                }
            }
        }), encoding="utf-8")
        magpie_ok = json.dumps({"type": "agent_end", "messages": [{
            "role": "assistant", "provider": "magpie", "model": "group/deepseek-v4.1-flash",
            "stopReason": "stop", "content": [{"type": "text", "text": "inline-ok"}],
        }]})
        cwd_inline = self.cwd / "inline_env_ok" / "work"
        cwd_inline.mkdir(parents=True)
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {
                  "PI_CODING_AGENT_DIR": str(inline_agent),
                  "INLINE_API_PART": "ENV_ECHO_SECRET_54321",
                  "INLINE_HDR_TOKEN": "HDR_SECRET_67890",
                  "INLINE_MODEL_VAR": "MODEL_TAG_SECRET",
                  "UNRELATED_ENV": "MUST_NOT_FORWARD",
              }, clear=True),
              mock.patch.object(workflow, "process", return_value=(0, magpie_ok, "")) as proc_inline):
            self.assertEqual(
                workflow.PiNative().complete("hi", model="magpie/group/deepseek-v4.1-flash",
                                             schema=None, role=workflow.ROLE, timeout_s=5, cwd=cwd_inline),
                "inline-ok",
            )
        fwd_env = proc_inline.call_args.kwargs["env"]
        self.assertEqual(fwd_env["INLINE_API_PART"], "ENV_ECHO_SECRET_54321")
        self.assertEqual(fwd_env["INLINE_HDR_TOKEN"], "HDR_SECRET_67890")
        self.assertEqual(fwd_env["INLINE_MODEL_VAR"], "MODEL_TAG_SECRET")
        self.assertNotIn("UNRELATED_ENV", fwd_env)

        for missing_var in ("INLINE_API_PART", "INLINE_HDR_TOKEN", "INLINE_MODEL_VAR"):
            env_missing = {
                "PI_CODING_AGENT_DIR": str(inline_agent),
                "INLINE_API_PART": "ENV_ECHO_SECRET_54321",
                "INLINE_HDR_TOKEN": "HDR_SECRET_67890",
                "INLINE_MODEL_VAR": "MODEL_TAG_SECRET",
            }
            del env_missing[missing_var]
            with (self.subTest(missing_var=missing_var),
                  mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
                  mock.patch.dict(os.environ, env_missing, clear=True)):
                with self.assertRaisesRegex(workflow.InputError, missing_var):
                    workflow.PiNative().validate_provider("magpie")

        # 4) Gateway OPENAI_API_KEY / OPENAI_BASE_URL must NEVER be forwarded to ANY pi_native provider (incl. outside openai).
        for idx, provider_cfg in enumerate((
            {"apiKey": "OPENAI_API_KEY", "models": [{"id": "group/deepseek-v4.1-flash"}]},
            {"apiKey": "${OPENAI_API_KEY}", "models": [{"id": "group/deepseek-v4.1-flash"}]},
            {"apiKey": "literal-key", "headers": {"Authorization": "Bearer ${OPENAI_API_KEY}"},
             "models": [{"id": "group/deepseek-v4.1-flash"}]},
            {"apiKey": "literal-key", "headers": {"X-Base": "${OPENAI_BASE_URL}"},
             "models": [{"id": "group/deepseek-v4.1-flash"}]},
        )):
            gw_agent = self.cwd / f"gw_key_reject_{idx}"
            gw_agent.mkdir()
            (gw_agent / "models.json").write_text(json.dumps({"providers": {"magpie": provider_cfg}}), encoding="utf-8")
            with (self.subTest(gw_case=idx),
                  mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
                  mock.patch.dict(os.environ, {
                      "PI_CODING_AGENT_DIR": str(gw_agent),
                      "OPENAI_API_KEY": "GATEWAY_KEY_MUST_NOT_FORWARD",
                      "OPENAI_BASE_URL": "http://127.0.0.1:9999/v1",
                  }, clear=True)):
                with self.assertRaisesRegex(workflow.InputError, "restricted environment variable"):
                    workflow.PiNative().validate_provider("magpie")

        # 5) Unicode line separators (U+2028, U+2029, NEL, CRLF) collapse to strictly 1 line in RunError.
        unicode_err = "part1\u2028part2\u2029part3\x85part4\r\npart5"
        unicode_out = json.dumps({"type": "agent_end", "messages": [{
            "role": "assistant", "provider": "magpie", "model": "group/deepseek-v4.1-flash",
            "stopReason": "error", "errorMessage": unicode_err, "content": [],
        }]})
        with tempfile.TemporaryDirectory(dir=self.cwd) as root:
            cwd = Path(root) / "work"
            cwd.mkdir()
            with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
                  mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(overlap_agent)}, clear=True),
                  mock.patch.object(workflow, "process", return_value=(0, unicode_out, ""))):
                with self.assertRaises(workflow.RunError) as ctx:
                    workflow.PiNative().complete("hi", model="magpie/group/deepseek-v4.1-flash",
                                                 schema=None, role=workflow.ROLE, timeout_s=5, cwd=cwd)
        uni_msg = str(ctx.exception)
        self.assertEqual(len(uni_msg.splitlines()), 1)
        self.assertIn("part1 part2 part3 part4 part5", uni_msg)

        # 6) Echoed secrets (configured models.json key, env secret, OAuth token, gateway Pi key, bearer/JWT/sk-,
        #    and boundary-straddling key) are redacted before RunError and main() stderr output.
        echo_err = (
            "401 Unauthorized: rejected MAGPIE_ECHO_SECRET_98765 "
            "and Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig999999999 "
            "and sk-proj-secret1234567890 and api_key=rawsecret999"
        )
        echo_out = json.dumps({"type": "agent_end", "messages": [{
            "role": "assistant", "provider": "magpie", "model": "group/deepseek-v4.1-flash",
            "stopReason": "error", "errorMessage": echo_err, "content": [],
        }]})
        with tempfile.TemporaryDirectory(dir=self.cwd) as root:
            cwd = Path(root) / "work"
            cwd.mkdir()
            with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
                  mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(overlap_agent)}, clear=True),
                  mock.patch.object(workflow, "process", return_value=(0, echo_out, ""))):
                with self.assertRaises(workflow.RunError) as ctx:
                    workflow.PiNative().complete("hi", model="magpie/group/deepseek-v4.1-flash",
                                                 schema=None, role=workflow.ROLE, timeout_s=5, cwd=cwd)
        redacted_msg = str(ctx.exception)
        self.assertIn("stopReason=error", redacted_msg)
        self.assertIn("[REDACTED]", redacted_msg)
        for secret in ("MAGPIE_ECHO_SECRET_98765", "eyJhbGciOiJIUzI1NiJ9", "sk-proj-secret1234567890", "rawsecret999"):
            self.assertNotIn(secret, redacted_msg)

        # Redaction happens BEFORE 500-char truncation:
        # 490 padding + 24-char secret -> redacts to 490 + "[REDACTED]" (exact 500 chars, no dots).
        # Equal-length 24-char neutral tail -> truncates to 490 + 7 neutral chars + "..." (500 chars).
        straddle_err = ("A" * 490) + "MAGPIE_ECHO_SECRET_98765"
        straddle_out = json.dumps({"type": "agent_end", "messages": [{
            "role": "assistant", "provider": "magpie", "model": "group/deepseek-v4.1-flash",
            "stopReason": "error", "errorMessage": straddle_err, "content": [],
        }]})
        neutral_tail = "NEUTRAL_TAIL_12345678901"
        self.assertEqual(len(neutral_tail), len("MAGPIE_ECHO_SECRET_98765"))
        neutral_out = json.dumps({"type": "agent_end", "messages": [{
            "role": "assistant", "provider": "magpie", "model": "group/deepseek-v4.1-flash",
            "stopReason": "error", "errorMessage": ("A" * 490) + neutral_tail, "content": [],
        }]})
        with tempfile.TemporaryDirectory(dir=self.cwd) as root:
            cwd = Path(root) / "work"
            cwd.mkdir()
            with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
                  mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(overlap_agent)}, clear=True),
                  mock.patch.object(workflow, "process", return_value=(0, straddle_out, ""))):
                with self.assertRaises(workflow.RunError) as ctx:
                    workflow.PiNative().complete("hi", model="magpie/group/deepseek-v4.1-flash",
                                                 schema=None, role=workflow.ROLE, timeout_s=5, cwd=cwd)
        self.assertEqual(
            str(ctx.exception),
            f"pi response was truncated, refused, or did not stop cleanly (stopReason=error; errorMessage={'A' * 490}[REDACTED])",
        )
        with tempfile.TemporaryDirectory(dir=self.cwd) as root:
            cwd = Path(root) / "work"
            cwd.mkdir()
            with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
                  mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(overlap_agent)}, clear=True),
                  mock.patch.object(workflow, "process", return_value=(0, neutral_out, ""))):
                with self.assertRaises(workflow.RunError) as ctx_neutral:
                    workflow.PiNative().complete("hi", model="magpie/group/deepseek-v4.1-flash",
                                                 schema=None, role=workflow.ROLE, timeout_s=5, cwd=cwd)
        self.assertEqual(
            str(ctx_neutral.exception),
            f"pi response was truncated, refused, or did not stop cleanly (stopReason=error; errorMessage={'A' * 490}{neutral_tail[:7]}...)",
        )

        # Echoed OAuth token and gateway Pi key are redacted, and main() stderr does not print echoed keys.
        oauth_echo_out = json.dumps({"type": "agent_end", "messages": [{
            "role": "assistant", "provider": "google-ai-ultra", "model": "gemini-4-neon",
            "stopReason": "error", "errorMessage": "401 bad token OAUTH_ACCESS_SECRET_11111", "content": [],
        }]})
        with tempfile.TemporaryDirectory(dir=self.cwd) as root:
            cwd = Path(root) / "work"
            cwd.mkdir()
            with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
                  mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(corrupt_agent)}, clear=True),
                  mock.patch.object(workflow, "process", return_value=(0, oauth_echo_out, ""))):
                with self.assertRaises(workflow.RunError) as ctx:
                    workflow.PiNative().complete("hi", model="google-ai-ultra/gemini-4-neon",
                                                 schema=None, role=workflow.ROLE, timeout_s=5, cwd=cwd)
        self.assertNotIn("OAUTH_ACCESS_SECRET_11111", str(ctx.exception))
        self.assertIn("[REDACTED]", str(ctx.exception))

        gw_echo_out = json.dumps({"type": "agent_end", "messages": [{
            "role": "assistant", "stopReason": "error",
            "errorMessage": "401 bad key GATEWAY_ECHO_SECRET_22222", "content": [],
        }]})
        with tempfile.TemporaryDirectory(dir=self.cwd) as root:
            cwd = Path(root) / "work"
            cwd.mkdir()
            with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
                  mock.patch.dict(os.environ, {"OPENAI_API_KEY": "GATEWAY_ECHO_SECRET_22222"}, clear=True),
                  mock.patch.object(workflow, "process", return_value=(0, gw_echo_out, ""))):
                with self.assertRaises(workflow.RunError) as ctx:
                    workflow.Pi("http://127.0.0.1:8080/v1").complete(
                        "hi", model="m", schema=None, role=workflow.ROLE, timeout_s=5, cwd=cwd
                    )
        self.assertNotIn("GATEWAY_ECHO_SECRET_22222", str(ctx.exception))
        self.assertIn("[REDACTED]", str(ctx.exception))

        # End-to-end main() stderr check: echoed key never reaches stderr unredacted.
        stderr_repo = self.cwd / "stderr_redact_repo"
        stderr_repo.mkdir()
        (stderr_repo / "suite.json").write_text(json.dumps({
            "schema_version": 1, "name": "redact", "target_kind": "specialist",
            "skills": {"s1": {"files": ["suite.json"]}},
            "scenarios": {"s1": {"prompt": "Decide.", "rubric": [{"id": "c1", "description": "First"}]}},
        }), encoding="utf-8")
        stderr_buf = io.StringIO()

        def fake_main_proc(command, *, cwd, timeout_s, stdin=None, env=None):
            if "--list-models" in command:
                return 0, "provider model\nmagpie group/deepseek-v4.1-flash\n", ""
            return 0, echo_out, ""

        main_cfg = json.dumps({
            "repo": str(stderr_repo), "suite": "suite.json", "output": "out.json", "experiments": ["B"],
            "grader_model": "pi_native:magpie/group/deepseek-v4.1-flash",
            "arms": [{"name": "m1", "mode": "no_skill", "model": "pi_native:magpie/group/deepseek-v4.1-flash"}],
        })
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(overlap_agent)}, clear=True),
              mock.patch.object(workflow.Pi, "verify", return_value=None),
              mock.patch.object(workflow, "process", side_effect=fake_main_proc),
              mock.patch.object(sys, "stderr", stderr_buf)):
            rc = workflow.main(["--args-json", main_cfg])
        self.assertEqual(rc, 1)
        err_text = stderr_buf.getvalue()
        self.assertIn("stopReason=error", err_text)
        self.assertIn("[REDACTED]", err_text)
        self.assertNotIn("MAGPIE_ECHO_SECRET_98765", err_text)
        self.assertNotIn("sk-proj-secret1234567890", err_text)

    @unittest.skipUnless(os.name == "posix", "Pi process groups require POSIX")
    def test_pi_native_r2_short_secrets_structured_errors_and_bare_headers(self):
        # 1) Short secret masking: lengths 1/2/3 vs 4, raw and URL-quoted, embedded and overlapping,
        #    one-pass longest-first (never re-scanning [REDACTED] or labels), empty candidates do nothing.
        self.assertEqual(workflow._redact_pi_diagnostic("plain 404 detail", ("", "   ", None)), "plain 404 detail")
        # Overlapping + replacement-char ("E", "R") secrets masked in one pass without mangling [REDACTED].
        self.assertEqual(
            workflow._redact_pi_diagnostic("pre-ab-mid-a-end-E-R-ok", ("a", "ab", "E", "R")),
            "pre-[REDACTED]-mid-[REDACTED]-end-[REDACTED]-[REDACTED]-ok",
        )
        # Structured E vs q pair through _parse_pi_output: generated [REDACTED] markers must NEVER be rescanned.
        neutral_suffix = "tail_suffix_ok"
        expected_list_json = json.dumps(["[REDACTED]"] * 18 + [neutral_suffix], ensure_ascii=False)
        expected_err_msg = (
            f"pi response was truncated, refused, or did not stop cleanly "
            f"(stopReason=error; errorMessage={expected_list_json})"
        )
        expected_reason_msg = (
            f"pi response was truncated, refused, or did not stop cleanly "
            f"(stopReason={expected_list_json})"
        )
        rendered_by_key = {}
        for key_char in ("E", "q"):
            err_event = json.dumps({"type": "agent_end", "messages": [{
                "role": "assistant", "stopReason": "error",
                "errorMessage": [key_char] * 18 + [neutral_suffix], "content": [],
            }]})
            with self.assertRaises(workflow.RunError) as ctx_err:
                workflow._parse_pi_output(0, err_event, "", secrets=(key_char,))
            rendered_by_key[key_char] = str(ctx_err.exception)
            self.assertEqual(rendered_by_key[key_char], expected_err_msg)

            reason_event = json.dumps({"type": "agent_end", "messages": [{
                "role": "assistant", "stopReason": [key_char] * 18 + [neutral_suffix], "content": [],
            }]})
            with self.assertRaises(workflow.RunError) as ctx_reason:
                workflow._parse_pi_output(0, reason_event, "", secrets=(key_char,))
            self.assertEqual(str(ctx_reason.exception), expected_reason_msg)
        self.assertEqual(rendered_by_key["E"], rendered_by_key["q"])

        # Structured marker protection preserves scalar/cross-token/pattern redaction and handles literal PUA char.
        combo_event = json.dumps({"type": "agent_end", "messages": [{
            "role": "assistant", "stopReason": "error",
            "errorMessage": {
                "k": "E",
                "auth": "Authorization: Bearer realtoken123456",
                "api_key": "rawsecret999",
                "num": 987654,
                "pua": "\uE000ok",
            },
            "content": [],
        }]})
        with self.assertRaises(workflow.RunError) as ctx_combo:
            workflow._parse_pi_output(0, combo_event, "", secrets=("E", "987654"))
        self.assertEqual(
            str(ctx_combo.exception),
            'pi response was truncated, refused, or did not stop cleanly '
            '(stopReason=error; errorMessage={"k": "[REDACTED]", "auth": "Authorization: Bearer [REDACTED]", '
            '"api_key": "[REDACTED]", "num": [REDACTED], "pua": "\uE000ok"})',
        )
        short_repo = self.cwd / "r2_short_repo"
        short_repo.mkdir()
        (short_repo / "suite.json").write_text(json.dumps({
            "schema_version": 1, "name": "short_sec", "target_kind": "specialist",
            "skills": {"s1": {"files": ["suite.json"]}},
            "scenarios": {"s1": {"prompt": "Decide.", "rubric": [{"id": "c1", "description": "First"}]}},
        }), encoding="utf-8")
        for idx, (raw_key, url_key, payload) in enumerate((
            ("!", "%21", "bad tok=! and embedded=x!y and url=%21 ok"),          # len 1
            ("z/", "z%2F", "bad tok=z/ and embedded=qz/q and url=z%2F ok"),     # len 2
            ("q+1", "q%2B1", "bad tok=q+1 and embedded=wq+1w and url=q%2B1 ok"),  # len 3
            ("w/4!", "w%2F4%21", "bad tok=w/4! and embedded=vw/4!v and url=w%2F4%21 ok"),  # len 4 control
        )):
            agent_dir = self.cwd / f"r2_short_agent_{idx}"
            agent_dir.mkdir()
            (agent_dir / "models.json").write_text(json.dumps({
                "providers": {
                    "magpie": {
                        "api": "openai-completions",
                        "baseUrl": "https://m.invalid/v1",
                        "apiKey": f" {raw_key} ",
                        "models": [{"id": "group/deepseek-v4.1-flash"}],
                    }
                }
            }), encoding="utf-8")
            err_out = json.dumps({"type": "agent_end", "messages": [{
                "role": "assistant", "provider": "magpie", "model": "group/deepseek-v4.1-flash",
                "stopReason": "error", "errorMessage": payload, "content": [],
            }]})
            with self.subTest(secret_len=len(raw_key)):
                with tempfile.TemporaryDirectory(dir=self.cwd) as root:
                    cwd = Path(root) / "work"
                    cwd.mkdir()
                    with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
                          mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(agent_dir)}, clear=True),
                          mock.patch.object(workflow, "process", return_value=(0, err_out, ""))):
                        with self.assertRaises(workflow.RunError) as ctx:
                            workflow.PiNative().complete("hi", model="magpie/group/deepseek-v4.1-flash",
                                                         schema=None, role=workflow.ROLE, timeout_s=5, cwd=cwd)
                msg = str(ctx.exception)
                self.assertIn("stopReason=error", msg)
                self.assertIn("[REDACTED]", msg)
                self.assertIn("ok)", msg)
                self.assertNotIn(raw_key, msg)
                self.assertNotIn(url_key, msg)

                stderr_buf = io.StringIO()
                def fake_short_main(command, *, cwd, timeout_s, stdin=None, env=None, _out=err_out):
                    if "--list-models" in command:
                        return 0, "provider model\nmagpie group/deepseek-v4.1-flash\n", ""
                    return 0, _out, ""
                cfg_json = json.dumps({
                    "repo": str(short_repo), "suite": "suite.json", "output": f"out_{idx}.json", "experiments": ["B"],
                    "grader_model": "pi_native:magpie/group/deepseek-v4.1-flash",
                    "arms": [{"name": "m1", "mode": "no_skill", "model": "pi_native:magpie/group/deepseek-v4.1-flash"}],
                })
                with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
                      mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(agent_dir)}, clear=True),
                      mock.patch.object(workflow.Pi, "verify", return_value=None),
                      mock.patch.object(workflow, "process", side_effect=fake_short_main),
                      mock.patch.object(sys, "stderr", stderr_buf)):
                    rc = workflow.main(["--args-json", cfg_json])
                self.assertEqual(rc, 1)
                stderr_text = stderr_buf.getvalue()
                self.assertIn("[REDACTED]", stderr_text)
                self.assertNotIn(raw_key, stderr_text)
                self.assertNotIn(url_key, stderr_text)

        # 2) Structured / non-string stopReason & errorMessage rendering:
        #    nested dict/list, escaped strings, scalar secrets, and null/missing fields in each position,
        #    vs ordinary "error" + 404 control; single-line in both RunError and main() stderr;
        #    keep stop success, length InvalidReply, and string 429 Retryable ahead of formatting.
        struct_agent = self.cwd / "r2_struct_agent"
        struct_agent.mkdir()
        escaped_secret = 'k"q\\s'
        scalar_secret = "987654"
        (struct_agent / "models.json").write_text(json.dumps({
            "providers": {
                "magpie": {
                    "api": "openai-completions",
                    "baseUrl": "https://m.invalid/v1",
                    "apiKey": escaped_secret,
                    "headers": {"X-Scalar": scalar_secret},
                    "models": [{"id": "group/deepseek-v4.1-flash"}],
                }
            }
        }), encoding="utf-8")
        escaped_json_form = json.dumps(escaped_secret, ensure_ascii=False)[1:-1]

        struct_cases = [
            ("nested_reason_and_msg",
             {"reason_key": escaped_secret, escaped_secret: ["line1\u2028line2", 987654]},
             {"nested": [{"detail": f'bad {escaped_secret}\nnext\u2029tail', "num": 987654}]},
             True),
            ("scalar_reason_and_msg", 987654, 987654, True),
            ("null_reason_and_missing_msg", None, "__OMIT__", False),
            ("missing_reason_and_null_msg", "__OMIT__", None, False),
            ("empty_reason_and_blank_msg", "", "  \u2028  ", False),
        ]
        for label, s_reason, s_msg, expect_msg_label in struct_cases:
            msg_obj = {"role": "assistant", "provider": "magpie", "model": "group/deepseek-v4.1-flash", "content": []}
            if s_reason != "__OMIT__":
                msg_obj["stopReason"] = s_reason
            if s_msg != "__OMIT__":
                msg_obj["errorMessage"] = s_msg
            raw_out = json.dumps({"type": "agent_end", "messages": [msg_obj]})
            with self.subTest(struct_case=label):
                with tempfile.TemporaryDirectory(dir=self.cwd) as root:
                    cwd = Path(root) / "work"
                    cwd.mkdir()
                    with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
                          mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(struct_agent)}, clear=True),
                          mock.patch.object(workflow, "process", return_value=(0, raw_out, ""))):
                        with self.assertRaises(workflow.RunError) as ctx:
                            workflow.PiNative().complete("hi", model="magpie/group/deepseek-v4.1-flash",
                                                         schema=None, role=workflow.ROLE, timeout_s=5, cwd=cwd)
                run_err = str(ctx.exception)
                self.assertEqual(len(run_err.splitlines()), 1)
                self.assertIn("stopReason=", run_err)
                self.assertEqual("; errorMessage=" in run_err, expect_msg_label)
                for leak in (escaped_secret, escaped_json_form, scalar_secret):
                    self.assertNotIn(leak, run_err)

                stderr_buf = io.StringIO()
                def fake_struct_main(command, *, cwd, timeout_s, stdin=None, env=None, _out=raw_out):
                    if "--list-models" in command:
                        return 0, "provider model\nmagpie group/deepseek-v4.1-flash\n", ""
                    return 0, _out, ""
                cfg_json = json.dumps({
                    "repo": str(short_repo), "suite": "suite.json", "output": f"struct_{label}.json", "experiments": ["B"],
                    "grader_model": "pi_native:magpie/group/deepseek-v4.1-flash",
                    "arms": [{"name": "m1", "mode": "no_skill", "model": "pi_native:magpie/group/deepseek-v4.1-flash"}],
                })
                with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
                      mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(struct_agent)}, clear=True),
                      mock.patch.object(workflow.Pi, "verify", return_value=None),
                      mock.patch.object(workflow, "process", side_effect=fake_struct_main),
                      mock.patch.object(sys, "stderr", stderr_buf)):
                    rc = workflow.main(["--args-json", cfg_json])
                self.assertEqual(rc, 1)
                err_lines = [line for line in stderr_buf.getvalue().splitlines() if line.startswith("Run failed:")]
                self.assertEqual(len(err_lines), 1)
                for leak in (escaped_secret, escaped_json_form, scalar_secret):
                    self.assertNotIn(leak, stderr_buf.getvalue())

        # Positive controls ahead of formatting: ordinary error+404, stop success, length InvalidReply, string 429 Retryable.
        with tempfile.TemporaryDirectory(dir=self.cwd) as root:
            for ctrl_name, ctrl_msg, expected_exc in (
                ("ordinary_404", {"stopReason": "error", "errorMessage": "404 model missing", "content": []}, workflow.RunError),
                ("length_trunc", {"stopReason": "length", "content": [{"type": "text", "text": "part"}]}, workflow.InvalidReply),
                ("rate_429", {"stopReason": "error", "errorMessage": "429 rate limit exceeded", "content": []}, workflow.Retryable),
            ):
                cwd = Path(root) / ctrl_name / "work"
                cwd.mkdir(parents=True)
                out = json.dumps({"type": "agent_end", "messages": [
                    {"role": "assistant", "provider": "magpie", "model": "group/deepseek-v4.1-flash", **ctrl_msg}
                ]})
                with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
                      mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(struct_agent)}, clear=True),
                      mock.patch.object(workflow, "process", return_value=(0, out, ""))):
                    with self.assertRaises(expected_exc) as ctx:
                        workflow.PiNative().complete("hi", model="magpie/group/deepseek-v4.1-flash",
                                                     schema=None, role=workflow.ROLE, timeout_s=5, cwd=cwd)
                    if ctrl_name == "ordinary_404":
                        self.assertEqual(
                            str(ctx.exception),
                            "pi response was truncated, refused, or did not stop cleanly (stopReason=error; errorMessage=404 model missing)",
                        )
            cwd_ok = Path(root) / "stop_ok" / "work"
            cwd_ok.mkdir(parents=True)
            ok_out = json.dumps({"type": "agent_end", "messages": [{
                "role": "assistant", "provider": "magpie", "model": "group/deepseek-v4.1-flash",
                "stopReason": "stop", "content": [{"type": "text", "text": "clean-ok"}],
            }]})
            with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
                  mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(struct_agent)}, clear=True),
                  mock.patch.object(workflow, "process", return_value=(0, ok_out, ""))):
                self.assertEqual(
                    workflow.PiNative().complete("hi", model="magpie/group/deepseek-v4.1-flash",
                                                 schema=None, role=workflow.ROLE, timeout_s=5, cwd=cwd_ok),
                    "clean-ok",
                )

        # 3) Bare restricted header names matrix:
        #    (apiKey / provider header / model header) x (bare / standalone / inline) x (set / unset) -> InputError before process.
        for pos in ("apiKey", "provider_header", "model_header"):
            for form_name, val in (
                ("bare", "OPENAI_API_KEY"),
                ("standalone_dollar", "$OPENAI_API_KEY"),
                ("standalone_brace", "${OPENAI_API_KEY}"),
                ("inline", "Bearer ${OPENAI_API_KEY}"),
            ):
                for is_set in (True, False):
                    case_id = f"{pos}_{form_name}_{'set' if is_set else 'unset'}"
                    agent_dir = self.cwd / f"r2_restricted_{case_id}"
                    agent_dir.mkdir()
                    p_cfg = {"api": "openai-completions", "baseUrl": "https://m.invalid/v1",
                             "apiKey": "safe-literal", "models": [{"id": "group/deepseek-v4.1-flash"}]}
                    if pos == "apiKey":
                        p_cfg["apiKey"] = val
                    elif pos == "provider_header":
                        p_cfg["headers"] = {"X-Auth": val}
                    else:
                        p_cfg["models"][0]["headers"] = {"X-Model-Auth": val}
                    (agent_dir / "models.json").write_text(json.dumps({"providers": {"magpie": p_cfg}}), encoding="utf-8")
                    env_in = {"PI_CODING_AGENT_DIR": str(agent_dir)}
                    if is_set:
                        env_in["OPENAI_API_KEY"] = "GATEWAY_SECRET_NEVER_FORWARD"
                    cwd_case = self.cwd / f"r2_restricted_run_{case_id}" / "work"
                    cwd_case.mkdir(parents=True)
                    with (self.subTest(restricted=case_id),
                          mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
                          mock.patch.dict(os.environ, env_in, clear=True),
                          mock.patch.object(workflow, "process") as proc_never):
                        with self.assertRaisesRegex(workflow.InputError, "restricted environment variable"):
                            workflow.PiNative().complete("hi", model="magpie/group/deepseek-v4.1-flash",
                                                         schema=None, role=workflow.ROLE, timeout_s=5, cwd=cwd_case)
                        proc_never.assert_not_called()

        # Positive control for headers: ordinary bare header stays literal even if same-named env var is set;
        # allowed explicit refs forward only when set; missing explicit refs fail; $$ and $! stay escaped.
        lit_hdr_agent = self.cwd / "r2_lit_hdr_agent"
        lit_hdr_agent.mkdir()
        (lit_hdr_agent / "models.json").write_text(json.dumps({
            "providers": {
                "magpie": {
                    "api": "openai-completions",
                    "baseUrl": "https://m.invalid/v1",
                    "apiKey": "safe-key-$$lit-$!bang",
                    "headers": {
                        "X-Bare-Literal": "ORDINARY_BARE_ENV",
                        "X-Explicit": "Bearer ${ALLOWED_HDR_REF}",
                    },
                    "models": [{
                        "id": "group/deepseek-v4.1-flash",
                        "headers": {
                            "X-Model-Bare": "ORDINARY_MODEL_BARE_ENV",
                            "X-Model-Ref": "tag-$ALLOWED_MODEL_REF-$$end",
                        },
                    }],
                }
            }
        }), encoding="utf-8")
        lit_ok_out = json.dumps({"type": "agent_end", "messages": [{
            "role": "assistant", "provider": "magpie", "model": "group/deepseek-v4.1-flash",
            "stopReason": "stop", "content": [{"type": "text", "text": "lit-hdr-ok"}],
        }]})
        cwd_lit = self.cwd / "r2_lit_hdr_run" / "work"
        cwd_lit.mkdir(parents=True)
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {
                  "PI_CODING_AGENT_DIR": str(lit_hdr_agent),
                  "ORDINARY_BARE_ENV": "MUST_NOT_FORWARD_PROV_BARE",
                  "ORDINARY_MODEL_BARE_ENV": "MUST_NOT_FORWARD_MODEL_BARE",
                  "ALLOWED_HDR_REF": "EXPLICIT_PROV_SECRET",
                  "ALLOWED_MODEL_REF": "EXPLICIT_MODEL_SECRET",
              }, clear=True),
              mock.patch.object(workflow, "process", return_value=(0, lit_ok_out, "")) as proc_lit):
            self.assertEqual(
                workflow.PiNative().complete("hi", model="magpie/group/deepseek-v4.1-flash",
                                             schema=None, role=workflow.ROLE, timeout_s=5, cwd=cwd_lit),
                "lit-hdr-ok",
            )
        lit_env = proc_lit.call_args.kwargs["env"]
        self.assertEqual(lit_env["ALLOWED_HDR_REF"], "EXPLICIT_PROV_SECRET")
        self.assertEqual(lit_env["ALLOWED_MODEL_REF"], "EXPLICIT_MODEL_SECRET")
        self.assertNotIn("ORDINARY_BARE_ENV", lit_env)
        self.assertNotIn("ORDINARY_MODEL_BARE_ENV", lit_env)
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {
                  "PI_CODING_AGENT_DIR": str(lit_hdr_agent),
                  "ALLOWED_HDR_REF": "EXPLICIT_PROV_SECRET",
              }, clear=True)):
            with self.assertRaisesRegex(workflow.InputError, "ALLOWED_MODEL_REF"):
                workflow.PiNative().validate_provider("magpie")


class TestSkillLinkAndQuoteHygiene(unittest.TestCase):
    def _write(self, root: Path, rel: str, content: str) -> Path:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

    def test_validates_markdown_relative_links_and_quoted_name(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(
                repo,
                "skills/demo/SKILL.md",
                (
                    '---\n'
                    'name: "demo"\n'
                    'description: "Demo skill."\n'
                    '---\n\n'
                    'See [Good](references/ok.md#sec) and [Broken](references/missing.md) and [Asset](assets/missing.md).\n'
                ),
            )
            self._write(repo, "skills/demo/references/ok.md", "# Ok\n")
            suite = {
                "schema_version": 1,
                "name": "demo-suite",
                "skills": {
                    "demo": {
                        "name": "demo",
                        "files": [
                            "skills/demo/SKILL.md",
                            "skills/demo/references/ok.md",
                        ],
                    }
                },
            }
            suite_p = self._write(repo, "suite.json", json.dumps(suite))
            proc = run_cli("audit", "--repo", str(repo), "--suite", str(suite_p))
            self.assertNotEqual(proc.returncode, 0)
            self.assertNotIn("frontmatter name", proc.stdout)
            self.assertIn("broken reference link `references/missing.md`", proc.stdout)
            self.assertIn("broken reference link `assets/missing.md`", proc.stdout)
            self.assertNotIn("broken reference link `references/ok.md`", proc.stdout)

    def test_companion_scripts_enforce_reachability_hygiene_and_static_syntax_without_token_bloat(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(
                repo,
                "skills/demo/SKILL.md",
                (
                    "---\n"
                    "name: demo\n"
                    "description: Demo skill with companion scripts.\n"
                    "---\n\n"
                    "Read [guide](references/guide.md) and run `scripts/probe.js`.\n"
                ),
            )
            self._write(
                repo,
                "skills/demo/references/guide.md",
                "# Guide\nUse [../scripts/check.py](../scripts/check.py) and `scripts/run.sh`.\n",
            )
            self._write(repo, "skills/demo/scripts/probe.js", '"use strict";\nconst x = 1 + 2;\n')
            self._write(repo, "skills/demo/scripts/check.py", "def ok() -> int:\n    return 42\n")
            self._write(repo, "skills/demo/scripts/run.sh", "#!/usr/bin/env bash\nset -euo pipefail\necho ok\n")

            suite = {
                "schema_version": 1,
                "name": "demo-companions",
                "skills": {
                    "demo": {
                        "name": "demo",
                        "files": [
                            "skills/demo/SKILL.md",
                            "skills/demo/references/guide.md",
                        ],
                    }
                },
            }
            suite_p = self._write(repo, "suite.json", json.dumps(suite))
            out_json = repo / "audit.json"
            ok = run_cli("audit", "--repo", str(repo), "--suite", str(suite_p), "--json", str(out_json))
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            payload = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(payload["totals"]["files"], 2)

            # 1. Orphan script + hardcoded path leak + syntax errors must all fail closed
            self._write(repo, "skills/demo/scripts/orphan.py", "x = 1\n")
            self._write(repo, "skills/demo/scripts/check.py", 'LEAK = "/Users/alice/secret"\ndef broken(:\n')
            self._write(repo, "skills/demo/scripts/probe.js", "const broken = (\n")
            self._write(repo, "skills/demo/scripts/run.sh", "#!/usr/bin/env bash\nif [[ ; then\n")

            bad = run_cli(
                "audit",
                "--repo",
                str(repo),
                "--suite",
                str(suite_p),
                "--forbid-regex",
                "secret",
            )
            self.assertEqual(bad.returncode, 1, bad.stdout + bad.stderr)
            self.assertIn("skills/demo/scripts/orphan.py: orphan skill companion file", bad.stdout)
            self.assertIn("skills/demo/scripts/check.py:1: matched hardcoded macOS user home path", bad.stdout)
            self.assertIn("skills/demo/scripts/check.py:1: matched custom forbid regex: secret", bad.stdout)
            self.assertIn("skills/demo/scripts/check.py:2: python syntax error", bad.stdout)
            self.assertIn("skills/demo/scripts/probe.js: javascript syntax error", bad.stdout)
            self.assertIn("skills/demo/scripts/run.sh: shell syntax error", bad.stdout)

    def test_mixed_specialist_suite_allows_bundled_skill_script_but_rejects_external_repo_script(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(
                repo,
                "specialists/sherlock.md",
                "---\nname: Sherlock\ndescription: Investigator.\n---\nUse empirical spike.\n",
            )
            self._write(
                repo,
                "skills/spike/SKILL.md",
                "---\nname: spike\ndescription: Spike.\n---\nRun [scripts/repro.py](scripts/repro.py).\n",
            )
            self._write(repo, "skills/spike/scripts/repro.py", "def ok() -> int:\n    return 0\n")
            suite_p = self._write(
                repo,
                "suite.json",
                json.dumps(
                    {
                        "schema_version": 1,
                        "name": "mixed-spec",
                        "target_kind": "specialist",
                        "skills": {
                            "s1": {
                                "name": "Sherlock",
                                "files": ["specialists/sherlock.md"],
                            }
                        },
                        "scenarios": {
                            "s1": {
                                "prompt": "Investigate.",
                                "rubric": [{"id": "c1", "description": "Uses spike."}],
                                "activated_skill_files": ["skills/spike/SKILL.md"],
                            }
                        },
                    }
                ),
            )
            ok = run_cli("audit", "--repo", str(repo), "--suite", str(suite_p))
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)

            # Putting a skills/ root into specialist files must fail closed (strict actor-only).
            mixed_files_p = self._write(
                repo,
                "mixed_files_suite.json",
                json.dumps(
                    {
                        "schema_version": 1,
                        "name": "mixed-files-spec",
                        "target_kind": "specialist",
                        "skills": {
                            "s1": {
                                "name": "Sherlock",
                                "files": ["specialists/sherlock.md", "skills/spike/SKILL.md"],
                            }
                        },
                    }
                ),
            )
            mixed_bad = run_cli("audit", "--repo", str(repo), "--suite", str(mixed_files_p))
            self.assertEqual(mixed_bad.returncode, 1, mixed_bad.stdout + mixed_bad.stderr)
            self.assertIn("must be actor-only", mixed_bad.stdout)

            # Unbundled external repo script or specialist prompt referencing scripts/*.py must fail closed
            self._write(
                repo,
                "skills/spike/SKILL.md",
                "---\nname: spike\ndescription: Spike.\n---\nRun [scripts/repro.py](scripts/repro.py) and scripts/pack_handoff.py.\n",
            )
            self._write(
                repo,
                "specialists/sherlock.md",
                "---\nname: Sherlock\ndescription: Investigator.\n---\nRun scripts/repro.py.\n",
            )
            bad = run_cli("audit", "--repo", str(repo), "--suite", str(suite_p))
            self.assertEqual(bad.returncode, 1, bad.stdout + bad.stderr)
            self.assertIn("skills/spike/SKILL.md:5: matched repo-specific helper script path", bad.stdout)
            self.assertIn("specialists/sherlock.md:5: matched repo-specific helper script path", bad.stdout)


FROZEN_BASE_SHA = "33630897033da1189c842657cfed5cf1f30d8264"
FROZEN_BASELINE_MANIFEST = BENCHMARK_PY.parent / "baselines" / f"{FROZEN_BASE_SHA}.json"


class TestPerRefHistoricalActivations(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.output = self.repo / "eval_out.json"
        self.output.write_bytes(b"prior output")
        self.audit_json = self.repo / "audit_out.json"
        self.audit_json.write_text("prior audit", encoding="utf-8")

    def _write(self, rel: str, content: str) -> Path:
        p = self.repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

    def _git(self, *args: str, **kwargs) -> str:
        return subprocess.check_output(
            ["git", "-C", str(self.repo), "-c", "user.name=Fixture",
             "-c", "user.email=fixture@example.invalid", *args],
            text=True, **kwargs,
        ).strip()

    def _scripted_backend(self, prompt, *, model, schema, role, timeout_s, cwd):
        if schema is None:
            return prompt
        data = json.loads(prompt.split("\nDATA:\n", 1)[1])
        return json.dumps({"results": [
            {"response_id": rid, "checks": [
                {"criterion": cid, "status": "PASS", "evidence": "offline mock"}
                for cid in data["rubric"]
            ]}
            for rid in data["responses"]
        ]})

    def _build_rename_split_fixture(self) -> dict[str, str]:
        old_actor = (
            '---\nname: "Old Actor"\ndescription: "Legacy role."\n'
            'roleReminder: "Old actor reminder."\n---\n\nOLD_ACTOR_GIT_ONLY_BYTES\n'
        )
        old_root = (
            "---\nname: old-root\ndescription: Legacy root skill.\n---\n\n"
            "OLD_ROOT_GIT_ONLY_BYTES\n"
        )
        old_ref = "# Old Ref\nOLD_REF_GIT_ONLY_BYTES\n"
        self._write("specialists/old-actor.md", old_actor)
        self._write("skills/old-root/SKILL.md", old_root)
        self._write("skills/old-root/references/legacy.md", old_ref)
        base_suite = {
            "schema_version": 1,
            "name": "rename-split-demo",
            "target_kind": "specialist",
            "skills": {
                "case_routed": {"name": "Routed Case", "files": ["specialists/old-actor.md"]},
                "case_cold": {"name": "Cold Case", "files": ["specialists/old-actor.md"]},
            },
            "scenarios": {
                "case_routed": {
                    "prompt": "Route consolidated skill.",
                    "rubric": [{"id": "c1", "description": "Preserves contract."}],
                    "activated_skill_files": ["skills/old-root/SKILL.md"],
                },
                "case_cold": {
                    "prompt": "Handle cold probe without preloaded skills.",
                    "rubric": [{"id": "c1", "description": "Stays cold."}],
                },
            },
        }
        self._write("tools/skill-benchmark/suites/rename-split-demo.json", json.dumps(base_suite, indent=2))
        self._git("init", "-q")
        self._git(
            "add",
            "specialists/old-actor.md",
            "skills/old-root/SKILL.md",
            "skills/old-root/references/legacy.md",
            "tools/skill-benchmark/suites/rename-split-demo.json",
        )
        base_sha = self._git("commit-tree", self._git("write-tree"), input="base\n")
        self._git("update-ref", "HEAD", base_sha)

        # Remove old paths from worktree so they exist strictly in Git at base_sha.
        (self.repo / "specialists/old-actor.md").unlink()
        (self.repo / "skills/old-root/references/legacy.md").unlink()
        (self.repo / "skills/old-root/SKILL.md").unlink()
        (self.repo / "tools/skill-benchmark/suites/rename-split-demo.json").unlink()

        # Add new consolidated paths strictly in the worktree (absent from Git at base_sha).
        new_actor = (
            '---\nname: "New Actor"\ndescription: "Unified role."\n'
            'roleReminder: "New actor reminder."\n---\n\nNEW_ACTOR_WORKTREE_ONLY_BYTES\n'
        )
        new_core = (
            "---\nname: new-core\ndescription: Consolidated core skill.\n---\n\n"
            "See [entry](references/entry.md).\nNEW_CORE_WORKTREE_ONLY_BYTES\n"
        )
        new_entry = "# Entry\nNEW_ENTRY_WORKTREE_ONLY_BYTES\n"
        self._write("specialists/new-actor.md", new_actor)
        self._write("skills/new-core/SKILL.md", new_core)
        self._write("skills/new-core/references/entry.md", new_entry)

        suite = {
            "schema_version": 1,
            "name": "rename-split-demo",
            "target_kind": "specialist",
            "skills": {
                "case_routed": {"name": "Routed Case", "files": ["specialists/new-actor.md"]},
                "case_cold": {"name": "Cold Case", "files": ["specialists/new-actor.md"]},
            },
            "scenarios": {
                "case_routed": {
                    "prompt": "Route consolidated skill.",
                    "rubric": [{"id": "c1", "description": "Preserves contract."}],
                    "activated_skill_files": [
                        "skills/new-core/SKILL.md",
                        "skills/new-core/references/entry.md",
                    ],
                },
                "case_cold": {
                    "prompt": "Handle cold probe without preloaded skills.",
                    "rubric": [{"id": "c1", "description": "Stays cold."}],
                },
            },
        }
        self._write("suite.json", json.dumps(suite, indent=2))
        manifest = {
            "schema_version": 1,
            "baseline_ref": base_sha,
            "description": "Synthetic rename/split comparison manifest.",
            "suites": {
                "rename-split-demo": {
                    "target_kind": "specialist",
                    "skills": {
                        "case_routed": {"baseline_files": ["specialists/old-actor.md"]},
                        "case_cold": {"baseline_files": ["specialists/old-actor.md"]},
                    },
                    "scenarios": {
                        "case_routed": {
                            "baseline_activated_skill_files": ["skills/old-root/SKILL.md"],
                        },
                        "case_cold": {
                            "baseline_activated_skill_files": [],
                        },
                    },
                }
            },
        }
        self._write("manifest.json", json.dumps(manifest, indent=2))
        return {
            "base_sha": base_sha,
            "old_actor": old_actor,
            "old_root": old_root,
            "new_actor": new_actor,
            "new_core": new_core,
            "new_entry": new_entry,
        }

    def test_old_root_to_core_and_entry_failure_then_fix_git_vs_worktree_bytes(self) -> None:
        from tiktoken import get_encoding

        fx = self._build_rename_split_fixture()
        base_sha = fx["base_sha"]
        o2 = get_encoding("o200k_base")
        cl = get_encoding("cl100k_base")

        # 1. FAILURE PROOF: even with baseline_files remapped, absent historical activation
        #    override breaks git_full before dispatch AND drops old routed bytes in cmd_audit.
        suite_with_bfiles = json.loads((self.repo / "suite.json").read_text(encoding="utf-8"))
        suite_with_bfiles["skills"]["case_routed"]["baseline_files"] = ["specialists/old-actor.md"]
        suite_with_bfiles["skills"]["case_cold"]["baseline_files"] = ["specialists/old-actor.md"]
        self._write("suite_bfiles_only.json", json.dumps(suite_with_bfiles))

        spy = mock.Mock(spec=self._scripted_backend, side_effect=self._scripted_backend)
        fail_cfg = {
            "repo": str(self.repo),
            "suite": "suite_bfiles_only.json",
            "output": "eval_out.json",
            "experiments": ["B"],
            "baseline_ref": base_sha,
            "grader_model": "fake:grader",
            "arms": [
                {"name": "git_full", "mode": "git_full", "model": "fake:cand"},
                {"name": "worktree_full", "mode": "worktree_full", "model": "fake:cand"},
            ],
        }
        with self.assertRaisesRegex(workflow.InputError, f"git_full: skills/new-core/SKILL\\.md is not a regular file at {base_sha}"):
            workflow.run(fail_cfg, backends={"fake": spy})
        spy.assert_not_called()
        self.assertEqual(self.output.read_bytes(), b"prior output")

        # Static audit without historical activation override loses old root's routed bytes.
        unmapped_audit_json = self.repo / "unmapped_audit.json"
        unmapped = run_cli(
            "audit", "--repo", str(self.repo), "--suite", str(self.repo / "suite_bfiles_only.json"),
            "--baseline", base_sha, "--json", str(unmapped_audit_json),
        )
        self.assertEqual(unmapped.returncode, 0, unmapped.stdout + unmapped.stderr)
        unmapped_payload = json.loads(unmapped_audit_json.read_text(encoding="utf-8"))
        self.assertEqual(unmapped_payload["totals"]["routed_bytes_old"], 0)
        self.assertEqual(unmapped_payload["totals"]["occurrences"]["routed"]["bytes_old"], 0)

        # 2. FIX PROOF (comparison manifest on clean unpinned suite):
        #    All 7 arms succeed offline with strict Git-only old bytes vs worktree-only new bytes.
        all_arms = [{"name": mode, "mode": mode, "model": "fake:cand"} for mode in workflow.ARM_MODES]
        fix_cfg = {
            "repo": str(self.repo),
            "suite": "suite.json",
            "output": "eval_out.json",
            "experiments": ["B"],
            "baseline_manifest": "manifest.json",
            "grader_model": "fake:grader",
            "arms": all_arms,
        }
        result = workflow.run(fix_cfg, backends={"fake": self._scripted_backend})
        self.assertEqual(result["resolved_shas"], {base_sha: base_sha})
        raw = result["experiment_b"]["raw_responses"]
        inputs = result["experiment_b"]["prompt_inputs"]

        def measure(body: str) -> dict[str, object]:
            encoded = body.encode("utf-8")
            return {
                "bytes": len(encoded),
                "o200k": len(o2.encode(body)),
                "cl100k": len(cl.encode(body)),
                "sha256": hashlib.sha256(encoded).hexdigest(),
            }

        old_bundle = f"=== FILE: specialists/old-actor.md ===\n{fx['old_actor']}"
        old_act_bundle = f"=== FILE: skills/old-root/SKILL.md ===\n{fx['old_root']}"
        new_bundle = f"=== FILE: specialists/new-actor.md ===\n{fx['new_actor']}"
        new_act_bundle = (
            f"=== FILE: skills/new-core/SKILL.md ===\n{fx['new_core']}\n\n"
            f"=== FILE: skills/new-core/references/entry.md ===\n{fx['new_entry']}"
        )

        # Verify strict isolation & exact independent hashes across all 7 arms on case_routed.
        self.assertIn("OLD_ACTOR_GIT_ONLY_BYTES", raw["case_routed:git_full"])
        self.assertIn("OLD_ROOT_GIT_ONLY_BYTES", raw["case_routed:git_full"])
        self.assertNotIn("NEW_", raw["case_routed:git_full"])
        self.assertEqual(inputs["case_routed:git_full"]["profile_paths"], ["specialists/old-actor.md"])
        self.assertEqual(inputs["case_routed:git_full"]["activated_skill_files"], ["skills/old-root/SKILL.md"])
        self.assertEqual(inputs["case_routed:git_full"]["git_sha"], base_sha)
        self.assertEqual(inputs["case_routed:git_full"]["always_loaded"], measure(old_bundle))
        self.assertEqual(inputs["case_routed:git_full"]["activated"], measure(old_act_bundle))

        self.assertIn("NEW_ACTOR_WORKTREE_ONLY_BYTES", raw["case_routed:worktree_full"])
        self.assertIn("NEW_CORE_WORKTREE_ONLY_BYTES", raw["case_routed:worktree_full"])
        self.assertIn("NEW_ENTRY_WORKTREE_ONLY_BYTES", raw["case_routed:worktree_full"])
        self.assertNotIn("OLD_", raw["case_routed:worktree_full"])
        self.assertEqual(inputs["case_routed:worktree_full"]["profile_paths"], ["specialists/new-actor.md"])
        self.assertEqual(
            inputs["case_routed:worktree_full"]["activated_skill_files"],
            ["skills/new-core/SKILL.md", "skills/new-core/references/entry.md"],
        )
        self.assertIsNone(inputs["case_routed:worktree_full"]["git_sha"])
        self.assertEqual(inputs["case_routed:worktree_full"]["always_loaded"], measure(new_bundle))
        self.assertEqual(inputs["case_routed:worktree_full"]["activated"], measure(new_act_bundle))

        for mode in ("no_skill", "git_skill_only", "git_reminder", "worktree_skill_only", "worktree_reminder"):
            with self.subTest(leak_check=mode):
                self.assertEqual(inputs[f"case_routed:{mode}"]["activated_skill_files"], [])
                self.assertEqual(inputs[f"case_routed:{mode}"]["activated"]["bytes"], 0)
                self.assertNotIn("<ROUTED_SKILLS>", raw[f"case_routed:{mode}"])
                if mode.startswith("git_"):
                    self.assertNotIn("NEW_", raw[f"case_routed:{mode}"])
                elif mode.startswith("worktree_"):
                    self.assertNotIn("OLD_", raw[f"case_routed:{mode}"])
                else:
                    self.assertNotIn("OLD_", raw[f"case_routed:{mode}"])
                    self.assertNotIn("NEW_", raw[f"case_routed:{mode}"])

        # Cold case stays cold on both git_full and worktree_full.
        for mode in ("git_full", "worktree_full"):
            with self.subTest(cold_mode=mode):
                self.assertEqual(inputs[f"case_cold:{mode}"]["activated_skill_files"], [])
                self.assertEqual(inputs[f"case_cold:{mode}"]["activated"]["bytes"], 0)
                self.assertNotIn("<ROUTED_SKILLS>", raw[f"case_cold:{mode}"])

        # Validate-suite + audit with --baseline-manifest recover exact old vs new bytes & tokens.
        val = run_cli(
            "validate-suite", "--repo", str(self.repo), "--suite", str(self.repo / "suite.json"),
            "--baseline-manifest", str(self.repo / "manifest.json"),
        )
        self.assertEqual(val.returncode, 0, val.stdout + val.stderr)
        aud = run_cli(
            "audit", "--repo", str(self.repo), "--suite", str(self.repo / "suite.json"),
            "--baseline", base_sha, "--baseline-manifest", str(self.repo / "manifest.json"),
            "--json", str(self.audit_json),
        )
        self.assertEqual(aud.returncode, 0, aud.stdout + aud.stderr)
        self.assertIn("specialists/old-actor.md (REMOVED)", aud.stdout)
        self.assertIn("skills/old-root/SKILL.md (REMOVED)", aud.stdout)
        totals = json.loads(self.audit_json.read_text(encoding="utf-8"))["totals"]
        old_actor_b = len(fx["old_actor"].encode("utf-8"))
        new_actor_b = len(fx["new_actor"].encode("utf-8"))
        old_root_b = len(fx["old_root"].encode("utf-8"))
        new_routed_b = len(fx["new_core"].encode("utf-8")) + len(fx["new_entry"].encode("utf-8"))
        self.assertEqual(totals["files"], 1)
        self.assertEqual(totals["bytes_old"], old_actor_b)
        self.assertEqual(totals["bytes_new"], new_actor_b)
        self.assertEqual(totals["o200k_old"], len(o2.encode(fx["old_actor"])))
        self.assertEqual(totals["o200k_new"], len(o2.encode(fx["new_actor"])))
        self.assertEqual(totals["routed_files"], 2)
        self.assertEqual(totals["routed_bytes_old"], old_root_b)
        self.assertEqual(totals["routed_bytes_new"], new_routed_b)
        self.assertEqual(totals["routed_o200k_old"], len(o2.encode(fx["old_root"])))
        self.assertEqual(
            totals["routed_o200k_new"],
            len(o2.encode(fx["new_core"])) + len(o2.encode(fx["new_entry"])),
        )
        self.assertEqual(totals["combined_unique_files"], 3)
        self.assertEqual(totals["combined_unique_bytes_old"], old_actor_b + old_root_b)
        self.assertEqual(totals["combined_unique_bytes_new"], new_actor_b + new_routed_b)
        self.assertEqual(totals["occurrences"]["files"]["count"], 2)
        self.assertEqual(totals["occurrences"]["files"]["count_old"], 2)
        self.assertEqual(totals["occurrences"]["files"]["bytes_old"], 2 * old_actor_b)
        self.assertEqual(totals["occurrences"]["files"]["bytes_new"], 2 * new_actor_b)
        self.assertEqual(totals["occurrences"]["routed"]["count"], 2)
        self.assertEqual(totals["occurrences"]["routed"]["count_old"], 1)
        self.assertEqual(totals["occurrences"]["routed"]["bytes_old"], old_root_b)
        self.assertEqual(totals["occurrences"]["routed"]["bytes_new"], new_routed_b)
        self.assertEqual(totals["occurrences"]["combined"]["count"], 4)
        self.assertEqual(totals["occurrences"]["combined"]["count_old"], 3)
        self.assertEqual(totals["occurrences"]["combined"]["bytes_old"], 2 * old_actor_b + old_root_b)
        self.assertEqual(totals["occurrences"]["combined"]["bytes_new"], 2 * new_actor_b + new_routed_b)

        # 3. INLINE PARITY: inline baseline_ref + baseline_files + baseline_activated_skill_files
        #    produces identical prompts and audit totals.
        inline_suite = json.loads((self.repo / "suite.json").read_text(encoding="utf-8"))
        inline_suite["baseline_ref"] = base_sha
        inline_suite["skills"]["case_routed"]["baseline_files"] = ["specialists/old-actor.md"]
        inline_suite["skills"]["case_cold"]["baseline_files"] = ["specialists/old-actor.md"]
        inline_suite["scenarios"]["case_routed"]["baseline_activated_skill_files"] = ["skills/old-root/SKILL.md"]
        inline_suite["scenarios"]["case_cold"]["baseline_activated_skill_files"] = []
        self._write("inline_suite.json", json.dumps(inline_suite))
        inline_plan = workflow.build_plan({
            "repo": str(self.repo), "suite": "inline_suite.json", "output": "unused.json",
            "experiments": ["B"], "grader_model": "fake:grader", "arms": all_arms,
        })
        self.assertEqual(inline_plan.scenarios[0].prompts[1], raw["case_routed:git_full"])
        self.assertEqual(inline_plan.scenarios[0].prompts[4], raw["case_routed:worktree_full"])
        inline_audit_json = self.repo / "inline_audit.json"
        inline_aud = run_cli(
            "audit", "--repo", str(self.repo), "--suite", str(self.repo / "inline_suite.json"),
            "--baseline", base_sha, "--json", str(inline_audit_json),
        )
        self.assertEqual(inline_aud.returncode, 0, inline_aud.stdout + inline_aud.stderr)
        self.assertEqual(json.loads(inline_audit_json.read_text(encoding="utf-8"))["totals"], totals)

        # 4. SKILL SUITE CONSOLIDATION: old root -> Core + entry works cleanly in audit & planner.
        skill_suite = {
            "schema_version": 1,
            "name": "skill-split-demo",
            "skills": {
                "consolidated": {
                    "name": "new-core",
                    "files": ["skills/new-core/SKILL.md", "skills/new-core/references/entry.md"],
                }
            },
            "scenarios": {
                "consolidated": {
                    "prompt": "Apply consolidated skill.",
                    "rubric": [{"id": "c1", "description": "Applies rules."}],
                }
            },
        }
        # Commit historical skill suite under suites/ so manifest suite membership is Git-verified.
        hist_skill_suite = {
            "schema_version": 1,
            "name": "skill-split-demo",
            "skills": {"consolidated": {"name": "old-root", "files": ["skills/old-root/SKILL.md"]}},
            "scenarios": skill_suite["scenarios"],
        }
        self._write("specialists/old-actor.md", fx["old_actor"])
        self._write("skills/old-root/SKILL.md", fx["old_root"])
        self._write("tools/skill-benchmark/suites/skill-split-demo.json", json.dumps(hist_skill_suite))
        self._git("add", "specialists/old-actor.md", "skills/old-root/SKILL.md", "tools/skill-benchmark/suites/skill-split-demo.json")
        skill_base_sha = self._git("commit-tree", self._git("write-tree"), "-p", base_sha, input="skill base\n")
        self._git("update-ref", "HEAD", skill_base_sha)
        (self.repo / "specialists/old-actor.md").unlink()
        (self.repo / "skills/old-root/SKILL.md").unlink()
        (self.repo / "tools/skill-benchmark/suites/skill-split-demo.json").unlink()

        skill_manifest = {
            "schema_version": 1,
            "baseline_ref": skill_base_sha,
            "suites": {
                "skill-split-demo": {
                    "target_kind": "skill",
                    "skills": {
                        "consolidated": {"baseline_files": ["skills/old-root/SKILL.md"]},
                    },
                }
            },
        }
        self._write("skill_suite.json", json.dumps(skill_suite))
        self._write("skill_manifest.json", json.dumps(skill_manifest))
        skill_plan = workflow.build_plan({
            "repo": str(self.repo), "suite": "skill_suite.json", "output": "unused.json",
            "experiments": ["B"], "baseline_manifest": "skill_manifest.json", "grader_model": "fake:grader",
            "arms": [
                {"name": "git_full", "mode": "git_full", "model": "fake:cand"},
                {"name": "worktree_full", "mode": "worktree_full", "model": "fake:cand"},
                {"name": "worktree_skill_only", "mode": "worktree_skill_only", "model": "fake:cand"},
            ],
        })
        self.assertIn("OLD_ROOT_GIT_ONLY_BYTES", skill_plan.scenarios[0].prompts[0])
        self.assertNotIn("NEW_", skill_plan.scenarios[0].prompts[0])
        self.assertIn("NEW_CORE_WORKTREE_ONLY_BYTES", skill_plan.scenarios[0].prompts[1])
        self.assertIn("NEW_ENTRY_WORKTREE_ONLY_BYTES", skill_plan.scenarios[0].prompts[1])
        self.assertNotIn("OLD_", skill_plan.scenarios[0].prompts[1])
        self.assertIn("NEW_CORE_WORKTREE_ONLY_BYTES", skill_plan.scenarios[0].prompts[2])
        self.assertNotIn("NEW_ENTRY_WORKTREE_ONLY_BYTES", skill_plan.scenarios[0].prompts[2])
        skill_aud_json = self.repo / "skill_aud.json"
        skill_aud = run_cli(
            "audit", "--repo", str(self.repo), "--suite", str(self.repo / "skill_suite.json"),
            "--baseline", skill_base_sha, "--baseline-manifest", str(self.repo / "skill_manifest.json"),
            "--json", str(skill_aud_json),
        )
        self.assertEqual(skill_aud.returncode, 0, skill_aud.stdout + skill_aud.stderr)
        skill_totals = json.loads(skill_aud_json.read_text(encoding="utf-8"))["totals"]
        self.assertEqual(skill_totals["files"], 2)
        self.assertEqual(skill_totals["bytes_old"], old_root_b)
        self.assertEqual(skill_totals["bytes_new"], new_routed_b)

    def test_per_ref_roster_validation_rejects_bad_inputs_before_any_calls(self) -> None:
        fx = self._build_rename_split_fixture()
        base_sha = fx["base_sha"]
        # Create a successor commit containing a Git symlink to test wrong-ref & non-regular-file rejection.
        (self.repo / "skills/old-root").mkdir(parents=True, exist_ok=True)
        (self.repo / "skills/old-root/SKILL.md").symlink_to("../new-core/SKILL.md")
        self._git("add", "skills/old-root/SKILL.md")
        successor_sha = self._git("commit-tree", self._git("write-tree"), "-p", base_sha, input="symlink\n")
        self._git("update-ref", "HEAD", successor_sha)
        (self.repo / "skills/old-root/SKILL.md").unlink()

        spy = mock.Mock(spec=self._scripted_backend, side_effect=self._scripted_backend)

        def assert_rejected(cfg: dict, pattern: str) -> None:
            with self.assertRaisesRegex(workflow.InputError, pattern):
                workflow.run(cfg, backends={"fake": spy})
            spy.assert_not_called()
            self.assertEqual(self.output.read_bytes(), b"prior output")

        base_cfg = {
            "repo": str(self.repo), "suite": "suite.json", "output": "eval_out.json",
            "experiments": ["B"], "baseline_manifest": "manifest.json",
            "grader_model": "fake:grader",
            "arms": [
                {"name": "git_full", "mode": "git_full", "model": "fake:cand"},
                {"name": "worktree_full", "mode": "worktree_full", "model": "fake:cand"},
            ],
        }

        # 1. Wrong ref (arm git_ref != manifest baseline_ref).
        wrong_ref_cfg = {
            **base_cfg,
            "arms": [{"name": "git_full", "mode": "git_full", "model": "fake:cand", "git_ref": successor_sha}],
        }
        assert_rejected(wrong_ref_cfg, f"requires suite baseline {base_sha}, got {successor_sha}")
        aud_wrong = run_cli(
            "audit", "--repo", str(self.repo), "--suite", str(self.repo / "suite.json"),
            "--baseline", successor_sha, "--baseline-manifest", str(self.repo / "manifest.json"),
            "--json", str(self.audit_json),
        )
        self.assertEqual(aud_wrong.returncode, 1)
        self.assertIn(f"baseline manifest requires {base_sha}", aud_wrong.stderr)
        self.assertEqual(self.audit_json.read_text(encoding="utf-8"), "prior audit")

        # 2. --baseline-manifest without --baseline in audit.
        aud_no_base = run_cli(
            "audit", "--repo", str(self.repo), "--suite", str(self.repo / "suite.json"),
            "--baseline-manifest", str(self.repo / "manifest.json"),
        )
        self.assertEqual(aud_no_base.returncode, 1)
        self.assertIn("--baseline-manifest requires --baseline", aud_no_base.stderr)

        # 3. Inline baseline_activated_skill_files without baseline_ref.
        unpinned_inline = json.loads((self.repo / "suite.json").read_text(encoding="utf-8"))
        unpinned_inline["scenarios"]["case_routed"]["baseline_activated_skill_files"] = ["skills/old-root/SKILL.md"]
        self._write("unpinned_inline.json", json.dumps(unpinned_inline))
        assert_rejected({**base_cfg, "suite": "unpinned_inline.json", "baseline_manifest": "manifest.json"}
                        if False else {k: v for k, v in base_cfg.items() if k != "baseline_manifest"} | {"suite": "unpinned_inline.json"},
                        "require suite baseline_ref")

        # 4. Mutated manifests covering missing, symlink, unsafe, duplicate, ref-before-owner,
        #    non-skill leakage, overlap, unauthorized historical no-activation, unknown keys.
        orig_manifest = json.loads((self.repo / "manifest.json").read_text(encoding="utf-8"))
        manifest_cases = [
            ("missing_baseline_act", lambda m: m["suites"]["rename-split-demo"]["scenarios"]["case_routed"].__setitem__(
                "baseline_activated_skill_files", ["skills/new-core/SKILL.md"]),
             f"is not a regular file at {base_sha}"),
            ("missing_baseline_file", lambda m: m["suites"]["rename-split-demo"]["skills"]["case_routed"].__setitem__(
                "baseline_files", ["specialists/new-actor.md"]),
             f"is not a regular file at {base_sha}"),
            ("git_symlink_rejected", lambda m: (
                m.__setitem__("baseline_ref", successor_sha),
                m["suites"]["rename-split-demo"]["scenarios"]["case_routed"].__setitem__(
                    "baseline_activated_skill_files", ["skills/old-root/SKILL.md"]),
            ), f"is not a regular file at {successor_sha}"),
            ("unsafe_path", lambda m: m["suites"]["rename-split-demo"]["scenarios"]["case_routed"].__setitem__(
                "baseline_activated_skill_files", ["../outside.md"]),
             "unsafe activated skill file"),
            ("duplicate_act", lambda m: m["suites"]["rename-split-demo"]["scenarios"]["case_routed"].__setitem__(
                "baseline_activated_skill_files", ["skills/old-root/SKILL.md", "skills/old-root/SKILL.md"]),
             "duplicate activated skill file"),
            ("duplicate_bfiles", lambda m: m["suites"]["rename-split-demo"]["skills"]["case_routed"].__setitem__(
                "baseline_files", ["specialists/old-actor.md", "specialists/old-actor.md"]),
             "duplicate path"),
            ("ref_before_owner", lambda m: m["suites"]["rename-split-demo"]["scenarios"]["case_routed"].__setitem__(
                "baseline_activated_skill_files", ["skills/old-root/references/legacy.md", "skills/old-root/SKILL.md"]),
             "must follow its SKILL.md entry"),
            ("ref_without_owner", lambda m: m["suites"]["rename-split-demo"]["scenarios"]["case_routed"].__setitem__(
                "baseline_activated_skill_files", ["skills/old-root/references/legacy.md"]),
             "must follow its SKILL.md entry"),
            ("non_skill_in_act", lambda m: m["suites"]["rename-split-demo"]["scenarios"]["case_routed"].__setitem__(
                "baseline_activated_skill_files", ["specialists/old-actor.md"]),
             "invalid or missing activated skill file"),
            ("overlap_bfiles_and_bact", lambda m: m["suites"]["rename-split-demo"]["skills"]["case_routed"].__setitem__(
                "baseline_files", ["specialists/old-actor.md", "skills/old-root/SKILL.md"]),
             "overlaps baseline_files"),
            ("unauthorized_historical_empty", lambda m: m["suites"]["rename-split-demo"]["scenarios"]["case_routed"].__setitem__(
                "baseline_activated_skill_files", []),
             "historical no-activation allowed only for verified cold cases"),
            ("unknown_scenario_key", lambda m: m["suites"]["rename-split-demo"]["scenarios"].__setitem__(
                "case_typo", {"baseline_activated_skill_files": ["skills/old-root/SKILL.md"]}),
             "unknown scenario"),
            ("unknown_top_key", lambda m: m.__setitem__("extra", 1), "unknown key"),
            ("wrong_target_kind", lambda m: m["suites"]["rename-split-demo"].__setitem__("target_kind", "skill"),
             "target_kind"),
        ]
        for label, mutate, expected_err in manifest_cases:
            with self.subTest(manifest_case=label):
                bad_m = json.loads(json.dumps(orig_manifest))
                mutate(bad_m)
                self._write("bad_manifest.json", json.dumps(bad_m))
                assert_rejected({**base_cfg, "baseline_manifest": "bad_manifest.json"}, expected_err)
                aud_bad = run_cli(
                    "audit", "--repo", str(self.repo), "--suite", str(self.repo / "suite.json"),
                    "--baseline", bad_m["baseline_ref"], "--baseline-manifest", str(self.repo / "bad_manifest.json"),
                    "--json", str(self.audit_json),
                )
                self.assertEqual(aud_bad.returncode, 1, aud_bad.stdout + aud_bad.stderr)
                self.assertEqual(self.audit_json.read_text(encoding="utf-8"), "prior audit")

        # 5. Worktree missing / ref-before-owner / non-skill leakage / overlap rejected before dispatch.
        orig_suite = json.loads((self.repo / "suite.json").read_text(encoding="utf-8"))
        wt_cases = [
            ("missing_wt_act", lambda s: s["scenarios"]["case_routed"].__setitem__(
                "activated_skill_files", ["skills/old-root/SKILL.md"]),
             "invalid or missing activated skill file"),
            ("missing_wt_file", lambda s: s["skills"]["case_routed"].__setitem__(
                "files", ["specialists/old-actor.md"]),
             "missing or non-regular file"),
            ("wt_ref_before_owner", lambda s: s["scenarios"]["case_routed"].__setitem__(
                "activated_skill_files", ["skills/new-core/references/entry.md", "skills/new-core/SKILL.md"]),
             "must follow its SKILL.md entry"),
            ("wt_overlap", lambda s: s["skills"]["case_routed"].__setitem__(
                "files", ["specialists/new-actor.md", "skills/new-core/SKILL.md"]),
             "overlaps files"),
        ]
        for label, mutate, expected_err in wt_cases:
            with self.subTest(worktree_case=label):
                bad_s = json.loads(json.dumps(orig_suite))
                mutate(bad_s)
                self._write("bad_suite.json", json.dumps(bad_s))
                assert_rejected({**base_cfg, "suite": "bad_suite.json"}, expected_err)

        # 6. Skill suite out-of-order ref-before-owner rejected before dispatch.
        bad_skill_suite = {
            "schema_version": 1,
            "name": "bad-skill-order",
            "skills": {
                "s1": {
                    "name": "new-core",
                    "files": ["skills/new-core/references/entry.md", "skills/new-core/SKILL.md"],
                }
            },
            "scenarios": {"s1": {"prompt": "Go.", "rubric": [{"id": "c1", "description": "Ok"}]}},
        }
        self._write("bad_skill_suite.json", json.dumps(bad_skill_suite))
        assert_rejected({
            "repo": str(self.repo), "suite": "bad_skill_suite.json", "output": "eval_out.json",
            "experiments": ["B"], "grader_model": "fake:grader",
            "arms": [{"name": "wt", "mode": "worktree_full", "model": "fake:cand"}],
        }, "must follow its SKILL.md entry")

        # 7. Positive control for verified historical cold case: committed suite at cold_sha
        #    had NO activated_skill_files for case_routed, then worktree adds one -> [] allowed;
        #    whereas a committed suite that HAD activated_skill_files rejects [] even if worktree drops it.
        hist_suite = {
            "schema_version": 1,
            "name": "hist-cold-demo",
            "target_kind": "specialist",
            "skills": {
                "was_cold": {"name": "Was Cold", "files": ["specialists/new-actor.md"]},
                "was_routed": {"name": "Was Routed", "files": ["specialists/new-actor.md"]},
            },
            "scenarios": {
                "was_cold": {"prompt": "P1.", "rubric": [{"id": "c1", "description": "D1"}]},
                "was_routed": {
                    "prompt": "P2.",
                    "rubric": [{"id": "c1", "description": "D1"}],
                    "activated_skill_files": ["skills/new-core/SKILL.md"],
                },
            },
        }
        self._write("hist_suite.json", json.dumps(hist_suite))
        self._git("add", "specialists/new-actor.md", "skills/new-core/SKILL.md", "skills/new-core/references/entry.md", "hist_suite.json")
        hist_sha = self._git("commit-tree", self._git("write-tree"), "-p", successor_sha, input="hist suite\n")
        self._git("update-ref", "HEAD", hist_sha)

        # Worktree flips both: was_cold gains activation; was_routed drops activation.
        hist_suite["scenarios"]["was_cold"]["activated_skill_files"] = ["skills/new-core/SKILL.md"]
        del hist_suite["scenarios"]["was_routed"]["activated_skill_files"]
        self._write("hist_suite.json", json.dumps(hist_suite))

        # Historical [] on was_cold is verified cold at hist_sha -> ALLOWED.
        ok_m = {
            "schema_version": 1,
            "baseline_ref": hist_sha,
            "suites": {
                "hist-cold-demo": {
                    "target_kind": "specialist",
                    "skills": {"was_cold": {"baseline_files": ["specialists/new-actor.md"]}},
                    "scenarios": {"was_cold": {"baseline_activated_skill_files": []}},
                }
            },
        }
        self._write("ok_hist_m.json", json.dumps(ok_m))
        ok_plan = workflow.build_plan({
            "repo": str(self.repo), "suite": "hist_suite.json", "output": "eval_out.json",
            "experiments": ["B"], "skills": ["was_cold"], "baseline_manifest": "ok_hist_m.json",
            "grader_model": "fake:grader",
            "arms": [
                {"name": "git_full", "mode": "git_full", "model": "fake:cand"},
                {"name": "worktree_full", "mode": "worktree_full", "model": "fake:cand"},
            ],
        })
        self.assertEqual(ok_plan.scenarios[0].prompt_inputs[0]["activated_skill_files"], [])
        self.assertEqual(ok_plan.scenarios[0].prompt_inputs[1]["activated_skill_files"], ["skills/new-core/SKILL.md"])

        # Historical [] on was_routed is REJECTED because hist_sha had activated_skill_files.
        bad_hist_m = {
            "schema_version": 1,
            "baseline_ref": hist_sha,
            "suites": {
                "hist-cold-demo": {
                    "target_kind": "specialist",
                    "skills": {"was_routed": {"baseline_files": ["specialists/new-actor.md"]}},
                    "scenarios": {"was_routed": {"baseline_activated_skill_files": []}},
                }
            },
        }
        self._write("bad_hist_m.json", json.dumps(bad_hist_m))
        assert_rejected({
            "repo": str(self.repo), "suite": "hist_suite.json", "output": "eval_out.json",
            "experiments": ["B"], "skills": ["was_routed"], "baseline_manifest": "bad_hist_m.json",
            "grader_model": "fake:grader",
            "arms": [{"name": "git_full", "mode": "git_full", "model": "fake:cand"}],
        }, f"had activated_skill_files at {hist_sha}")

    def test_qa_probes_unknown_suite_git_bound_cold_and_heated_actor_only_symlinks_and_overlaps(self) -> None:
        real_repo = BENCHMARK_PY.parents[2]
        spy = mock.Mock(spec=self._scripted_backend, side_effect=self._scripted_backend)

        def assert_eval_rejected(cfg: dict, pattern: str) -> None:
            with self.assertRaisesRegex(workflow.InputError, pattern):
                workflow.run(cfg, backends={"fake": spy})
            spy.assert_not_called()
            self.assertEqual(self.output.read_bytes(), b"prior output")

        # --- Probe 1: Unknown suite in baseline manifest (real repo @ FROZEN_BASE_SHA) ---
        frozen_manifest = json.loads(FROZEN_BASELINE_MANIFEST.read_text(encoding="utf-8"))
        extra_suite_manifest = json.loads(json.dumps(frozen_manifest))
        extra_suite_manifest["suites"]["phantom-unknown-suite"] = {
            "target_kind": "specialist",
            "skills": {"x": {"baseline_files": ["specialists/marshal.md"]}},
        }
        extra_m_path = self.root / "extra_suite_manifest.json"
        extra_m_path.write_text(json.dumps(extra_suite_manifest), encoding="utf-8")

        val_unk = run_cli(
            "validate-suite", "--repo", str(real_repo), "--suite", str(SPECIALIST_SUITE),
            "--baseline-manifest", str(extra_m_path),
        )
        self.assertEqual(val_unk.returncode, 1)
        self.assertIn("unknown suite(s)", val_unk.stdout)
        aud_unk = run_cli(
            "audit", "--repo", str(real_repo), "--suite", str(SPECIALIST_SUITE),
            "--baseline", FROZEN_BASE_SHA, "--baseline-manifest", str(extra_m_path),
            "--json", str(self.audit_json),
        )
        self.assertEqual(aud_unk.returncode, 1)
        self.assertIn("unknown suite(s)", aud_unk.stderr)
        self.assertEqual(self.audit_json.read_text(encoding="utf-8"), "prior audit")
        assert_eval_rejected({
            "repo": str(real_repo), "suite": str(SPECIALIST_SUITE), "output": str(self.output),
            "experiments": ["B"], "skills": ["s24_guard_absence_and_load_failure"],
            "baseline_manifest": str(extra_m_path), "grader_model": "fake:grader",
            "arms": [{"name": "git_full", "mode": "git_full", "model": "fake:cand"}],
        }, "unknown suite")

        # --- Probe 2: Renamed routed case (s23 -> s23_renamed) claimed as cold [] ---
        v2_data = json.loads(SPECIALIST_SUITE.read_text(encoding="utf-8"))
        renamed_suite = json.loads(json.dumps(v2_data))
        renamed_suite["skills"]["s23_renamed"] = renamed_suite["skills"].pop("s23_arena_local_approval_and_global_shift")
        s23_sc = renamed_suite["scenarios"].pop("s23_arena_local_approval_and_global_shift")
        s23_sc.pop("activated_skill_files", None)  # absent in worktree; must STILL fail closed!
        renamed_suite["scenarios"]["s23_renamed"] = s23_sc
        renamed_suite_path = self.root / "renamed_v2.json"
        renamed_suite_path.write_text(json.dumps(renamed_suite), encoding="utf-8")

        renamed_manifest = json.loads(json.dumps(frozen_manifest))
        renamed_v2_m = renamed_manifest["suites"]["specialist-workflow-v2"]
        renamed_v2_m["skills"]["s23_renamed"] = renamed_v2_m["skills"].pop("s23_arena_local_approval_and_global_shift")
        renamed_v2_m["scenarios"].pop("s23_arena_local_approval_and_global_shift")
        renamed_v2_m["scenarios"]["s23_renamed"] = {"baseline_activated_skill_files": []}
        renamed_m_path = self.root / "renamed_manifest.json"
        renamed_m_path.write_text(json.dumps(renamed_manifest), encoding="utf-8")

        for cmd_args in (
            ("validate-suite", "--repo", str(real_repo), "--suite", str(renamed_suite_path),
             "--baseline-manifest", str(renamed_m_path)),
            ("audit", "--repo", str(real_repo), "--suite", str(renamed_suite_path),
             "--baseline", FROZEN_BASE_SHA, "--baseline-manifest", str(renamed_m_path),
             "--json", str(self.audit_json)),
        ):
            proc = run_cli(*cmd_args)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("did not exist in historical suite", proc.stdout + proc.stderr)
        self.assertEqual(self.audit_json.read_text(encoding="utf-8"), "prior audit")
        assert_eval_rejected({
            "repo": str(real_repo), "suite": str(renamed_suite_path), "output": str(self.output),
            "experiments": ["B"], "skills": ["s23_renamed"],
            "baseline_manifest": str(renamed_m_path), "grader_model": "fake:grader",
            "arms": [{"name": "git_full", "mode": "git_full", "model": "fake:cand"}],
        }, "did not exist in historical suite")

        # --- Probe 3: Heated s24 (injecting historical activation onto cold s24) ---
        heated_manifest = json.loads(json.dumps(frozen_manifest))
        heated_manifest["suites"]["specialist-workflow-v2"]["scenarios"]["s24_guard_absence_and_load_failure"] = {
            "baseline_activated_skill_files": ["skills/tourney/SKILL.md"],
        }
        heated_m_path = self.root / "heated_s24_manifest.json"
        heated_m_path.write_text(json.dumps(heated_manifest), encoding="utf-8")

        for cmd_args in (
            ("validate-suite", "--repo", str(real_repo), "--suite", str(SPECIALIST_SUITE),
             "--baseline-manifest", str(heated_m_path)),
            ("audit", "--repo", str(real_repo), "--suite", str(SPECIALIST_SUITE),
             "--baseline", FROZEN_BASE_SHA, "--baseline-manifest", str(heated_m_path),
             "--json", str(self.audit_json)),
        ):
            proc = run_cli(*cmd_args)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("cannot heat historically cold case", proc.stdout + proc.stderr)
        self.assertEqual(self.audit_json.read_text(encoding="utf-8"), "prior audit")
        assert_eval_rejected({
            "repo": str(real_repo), "suite": str(SPECIALIST_SUITE), "output": str(self.output),
            "experiments": ["B"], "skills": ["s24_guard_absence_and_load_failure"],
            "baseline_manifest": str(heated_m_path), "grader_model": "fake:grader",
            "arms": [{"name": "git_full", "mode": "git_full", "model": "fake:cand"}],
        }, "cannot heat historically cold case")

        # Positive control: genuine cold s24 with frozen manifest passes across all 3 entrypoints.
        ok_s24_plan = workflow.build_plan({
            "repo": str(real_repo), "suite": str(SPECIALIST_SUITE), "output": str(self.output),
            "experiments": ["B"], "skills": ["s24_guard_absence_and_load_failure"],
            "baseline_manifest": str(FROZEN_BASELINE_MANIFEST), "grader_model": "fake:grader",
            "arms": [
                {"name": "git_full", "mode": "git_full", "model": "fake:cand"},
                {"name": "worktree_full", "mode": "worktree_full", "model": "fake:cand"},
            ],
        })
        self.assertEqual(ok_s24_plan.scenarios[0].prompt_inputs[0]["activated_skill_files"], [])
        self.assertEqual(ok_s24_plan.scenarios[0].prompt_inputs[1]["activated_skill_files"], [])

        # --- Probes 4, 5, 6 in isolated temp repo: actor-only skill_only, in-tree & Git symlinks, cmd_audit overlaps ---
        fx = self._build_rename_split_fixture()
        base_sha = fx["base_sha"]

        # Probe 4: skills/ roots leaking into git_skill_only / worktree_skill_only actor lists.
        with self.assertRaisesRegex(workflow.InputError, "must be actor-only"):
            workflow.entry_paths(
                ["specialists/new-actor.md", "skills/new-core/SKILL.md"], True, "case_routed", "worktree_skill_only"
            )
        leak_wt_suite = json.loads((self.repo / "suite.json").read_text(encoding="utf-8"))
        leak_wt_suite["skills"]["case_routed"]["files"] = ["specialists/new-actor.md", "skills/new-core/SKILL.md"]
        self._write("leak_wt_suite.json", json.dumps(leak_wt_suite))
        for cmd_args in (
            ("validate-suite", "--repo", str(self.repo), "--suite", str(self.repo / "leak_wt_suite.json")),
            ("audit", "--repo", str(self.repo), "--suite", str(self.repo / "leak_wt_suite.json")),
            ("audit", "--repo", str(self.repo), "--suite", str(self.repo / "leak_wt_suite.json"), "--baseline", base_sha),
        ):
            proc = run_cli(*cmd_args)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("must be actor-only", proc.stdout + proc.stderr)
        assert_eval_rejected({
            "repo": str(self.repo), "suite": "leak_wt_suite.json", "output": "eval_out.json",
            "experiments": ["B"], "grader_model": "fake:grader",
            "arms": [{"name": "wt_shell", "mode": "worktree_skill_only", "model": "fake:cand"}],
        }, "must be actor-only")

        leak_git_suite = json.loads((self.repo / "suite.json").read_text(encoding="utf-8"))
        leak_git_suite["skills"]["case_routed"]["baseline_files"] = ["specialists/old-actor.md", "skills/old-root/SKILL.md"]
        self._write("leak_git_suite.json", json.dumps(leak_git_suite))
        for cmd_args in (
            ("validate-suite", "--repo", str(self.repo), "--suite", str(self.repo / "leak_git_suite.json")),
            ("audit", "--repo", str(self.repo), "--suite", str(self.repo / "leak_git_suite.json")),
            ("audit", "--repo", str(self.repo), "--suite", str(self.repo / "leak_git_suite.json"), "--baseline", base_sha),
        ):
            proc = run_cli(*cmd_args)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("must be actor-only", proc.stdout + proc.stderr)
        assert_eval_rejected({
            "repo": str(self.repo), "suite": "leak_git_suite.json", "output": "eval_out.json",
            "experiments": ["B"], "baseline_ref": base_sha, "grader_model": "fake:grader",
            "arms": [{"name": "git_shell", "mode": "git_skill_only", "model": "fake:cand"}],
        }, "must be actor-only")

        # Positive control: clean actor-only git_skill_only & worktree_skill_only succeed.
        ok_shell = workflow.build_plan({
            "repo": str(self.repo), "suite": "suite.json", "output": "eval_out.json",
            "experiments": ["B"], "baseline_manifest": "manifest.json", "grader_model": "fake:grader",
            "arms": [
                {"name": "git_shell", "mode": "git_skill_only", "model": "fake:cand"},
                {"name": "wt_shell", "mode": "worktree_skill_only", "model": "fake:cand"},
            ],
        })
        self.assertEqual(ok_shell.scenarios[0].prompt_inputs[0]["profile_paths"], ["specialists/old-actor.md"])
        self.assertEqual(ok_shell.scenarios[0].prompt_inputs[1]["profile_paths"], ["specialists/new-actor.md"])

        # Probe 5: In-tree worktree file symlink AND directory symlink rejected across all 3 entrypoints.
        (self.repo / "specialists/in-tree-link.md").symlink_to("new-actor.md")
        (self.repo / "skills/link-core").symlink_to("new-core")
        sym_file_suite = json.loads((self.repo / "suite.json").read_text(encoding="utf-8"))
        sym_file_suite["skills"]["case_routed"]["files"] = ["specialists/in-tree-link.md"]
        self._write("sym_file_suite.json", json.dumps(sym_file_suite))
        sym_dir_suite = json.loads((self.repo / "suite.json").read_text(encoding="utf-8"))
        sym_dir_suite["scenarios"]["case_routed"]["activated_skill_files"] = ["skills/link-core/SKILL.md"]
        self._write("sym_dir_suite.json", json.dumps(sym_dir_suite))

        for bad_suite_name, arms in (
            ("sym_file_suite.json", [{"name": "wt", "mode": "worktree_full", "model": "fake:cand"}]),
            ("sym_dir_suite.json", [{"name": "wt", "mode": "worktree_full", "model": "fake:cand"}]),
        ):
            with self.subTest(symlink_suite=bad_suite_name):
                for cmd in ("validate-suite", "audit"):
                    proc = run_cli(cmd, "--repo", str(self.repo), "--suite", str(self.repo / bad_suite_name))
                    self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
                assert_eval_rejected({
                    "repo": str(self.repo), "suite": bad_suite_name, "output": "eval_out.json",
                    "experiments": ["B"], "grader_model": "fake:grader", "arms": arms,
                }, "unsafe")

        # Probe 6: cmd_audit rejects overlap between actor/base files and activated_skill_files
        #          (both without overrides / fallback path AND with --baseline).
        overlap_suite = json.loads((self.repo / "suite.json").read_text(encoding="utf-8"))
        overlap_suite["skills"]["case_routed"]["files"] = ["specialists/new-actor.md", "skills/new-core/SKILL.md"]
        self._write("overlap_suite.json", json.dumps(overlap_suite))
        for cmd_args in (
            ("validate-suite", "--repo", str(self.repo), "--suite", str(self.repo / "overlap_suite.json")),
            ("audit", "--repo", str(self.repo), "--suite", str(self.repo / "overlap_suite.json")),
            ("audit", "--repo", str(self.repo), "--suite", str(self.repo / "overlap_suite.json"),
             "--baseline", base_sha, "--json", str(self.audit_json)),
        ):
            proc = run_cli(*cmd_args)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("overlaps", proc.stdout + proc.stderr)
        self.assertEqual(self.audit_json.read_text(encoding="utf-8"), "prior audit")

        # Probe 7: Historical [] WITHOUT a committed historical suite in Git is REJECTED
        #          (never falls back to worktree absence).
        no_hist_repo = self.root / "no_hist_repo"
        no_hist_repo.mkdir()
        (no_hist_repo / "specialists").mkdir()
        (no_hist_repo / "specialists/actor.md").write_text(
            '---\nname: "Actor"\ndescription: "Role."\nroleReminder: "Rule."\n---\nBody.\n', encoding="utf-8"
        )
        subprocess.check_call(["git", "-C", str(no_hist_repo), "init", "-q"])
        subprocess.check_call(["git", "-C", str(no_hist_repo), "add", "specialists/actor.md"])
        nh_sha = subprocess.check_output(
            ["git", "-C", str(no_hist_repo), "-c", "user.name=F", "-c", "user.email=f@e.invalid",
             "commit-tree", subprocess.check_output(["git", "-C", str(no_hist_repo), "write-tree"], text=True).strip()],
            input="init\n", text=True,
        ).strip()
        subprocess.check_call(["git", "-C", str(no_hist_repo), "update-ref", "HEAD", nh_sha])
        (no_hist_repo / "suite.json").write_text(json.dumps({
            "schema_version": 1, "name": "no-hist-suite", "target_kind": "specialist",
            "skills": {"c1": {"name": "C1", "files": ["specialists/actor.md"]}},
            "scenarios": {"c1": {"prompt": "P.", "rubric": [{"id": "r1", "description": "D."}]}},
        }), encoding="utf-8")
        (no_hist_repo / "m.json").write_text(json.dumps({
            "schema_version": 1, "baseline_ref": nh_sha,
            "suites": {"no-hist-suite": {
                "target_kind": "specialist",
                "skills": {"c1": {"baseline_files": ["specialists/actor.md"]}},
                "scenarios": {"c1": {"baseline_activated_skill_files": []}},
            }},
        }), encoding="utf-8")
        assert_eval_rejected({
            "repo": str(no_hist_repo), "suite": "suite.json", "output": str(self.output),
            "experiments": ["B"], "baseline_manifest": "m.json", "grader_model": "fake:grader",
            "arms": [{"name": "git_full", "mode": "git_full", "model": "fake:cand"}],
        }, "no committed historical suite found")

    def test_frozen_baseline_manifest_33630897_matches_git_and_preserves_controls(self) -> None:
        repo = BENCHMARK_PY.parents[2]
        manifest = json.loads(FROZEN_BASELINE_MANIFEST.read_text(encoding="utf-8"))
        self.assertEqual(manifest["schema_version"], 1)
        self.assertEqual(manifest["baseline_ref"], FROZEN_BASE_SHA)

        ls = subprocess.check_output(
            ["git", "-C", str(repo), "ls-tree", "-z", "--full-tree", "--name-only",
             FROZEN_BASE_SHA, "--", "tools/skill-benchmark/suites/"],
            text=True,
        )
        git_suites = sorted(
            p for p in ls.split("\0")
            if p.endswith(".json") and Path(p).parent.as_posix() == "tools/skill-benchmark/suites"
        )
        self.assertEqual(len(git_suites), 21)
        self.assertEqual(len(manifest["suites"]), 21)

        for rel in git_suites:
            git_suite = json.loads(
                subprocess.check_output(["git", "-C", str(repo), "show", f"{FROZEN_BASE_SHA}:{rel}"], text=True)
            )
            name = git_suite.get("name") or Path(rel).stem
            self.assertIn(name, manifest["suites"])
            entry = manifest["suites"][name]
            self.assertEqual(entry["target_kind"], git_suite.get("target_kind", "skill"))
            self.assertEqual(list(entry["skills"]), list(git_suite["skills"]))
            for sk, cfg in git_suite["skills"].items():
                self.assertEqual(entry["skills"][sk]["baseline_files"], cfg["files"])
            if entry["target_kind"] == "specialist":
                self.assertEqual(list(entry["scenarios"]), list(git_suite["scenarios"]))
                for sk, sc in git_suite["scenarios"].items():
                    expected_act = sc.get("activated_skill_files", [])
                    self.assertEqual(entry["scenarios"][sk]["baseline_activated_skill_files"], expected_act)

        # Verify frozen specialist cohort counts & cold-case controls.
        v2 = manifest["suites"]["specialist-workflow-v2"]
        self.assertEqual(len(v2["scenarios"]), 31)
        self.assertEqual(sum(len(v["baseline_files"]) for v in v2["skills"].values()), 60)
        cold_v2 = [k for k, v in v2["scenarios"].items() if not v["baseline_activated_skill_files"]]
        self.assertEqual(cold_v2, [
            "s24_guard_absence_and_load_failure",
            "s27_workspace_help_and_maintenance",
            "s28_support_review_ui_and_static_security",
            "s29_static_ancestry_and_parent_handoff",
            "s30_qa_load_or_hold_and_existing_proof",
        ])
        v2_act_all = [p for v in v2["scenarios"].values() for p in v["baseline_activated_skill_files"]]
        self.assertEqual(sum(1 for p in v2_act_all if p.endswith("/SKILL.md")), 74)
        self.assertEqual(sum(1 for p in v2_act_all if "/references/" in p), 10)

        axioms = manifest["suites"]["delivery-and-spec-axioms"]
        self.assertEqual(len(axioms["scenarios"]), 10)
        self.assertEqual(sum(len(v["baseline_files"]) for v in axioms["skills"].values()), 19)
        axioms_act_all = [p for v in axioms["scenarios"].values() for p in v["baseline_activated_skill_files"]]
        self.assertEqual(sum(1 for p in axioms_act_all if p.endswith("/SKILL.md")), 32)
        self.assertEqual(sum(1 for p in axioms_act_all if "/references/" in p), 2)

        # Offline validate-suite + audit + build_plan against frozen 33630897 manifest.
        for suite_path in (SPECIALIST_SUITE, DASA_SUITE):
            with self.subTest(suite=suite_path.name):
                val = run_cli(
                    "validate-suite", "--repo", str(repo), "--suite", str(suite_path),
                    "--baseline-manifest", str(FROZEN_BASELINE_MANIFEST),
                )
                self.assertEqual(val.returncode, 0, val.stdout + val.stderr)
                aud_out = self.repo / f"{suite_path.stem}.json"
                aud = run_cli(
                    "audit", "--repo", str(repo), "--suite", str(suite_path),
                    "--baseline", FROZEN_BASE_SHA,
                    "--baseline-manifest", str(FROZEN_BASELINE_MANIFEST),
                    "--json", str(aud_out),
                )
                self.assertEqual(aud.returncode, 0, aud.stdout + aud.stderr)
                totals = json.loads(aud_out.read_text(encoding="utf-8"))["totals"]
                cur_suite = json.loads(suite_path.read_text(encoding="utf-8"))
                man_suite = manifest["suites"][suite_path.stem]
                uniq_profs_old = list(dict.fromkeys(
                    p for cfg in man_suite["skills"].values() for p in cfg["baseline_files"]
                ))
                uniq_profs_new = list(dict.fromkeys(p for cfg in cur_suite["skills"].values() for p in cfg["files"]))
                uniq_act_old = list(dict.fromkeys(
                    p for sc in man_suite["scenarios"].values() for p in sc["baseline_activated_skill_files"]
                ))
                uniq_act_new = list(dict.fromkeys(
                    p for sc in cur_suite["scenarios"].values() for p in sc.get("activated_skill_files", ())
                ))
                git_bytes = lambda paths: sum(
                    len(subprocess.check_output(["git", "-C", str(repo), "show", f"{FROZEN_BASE_SHA}:{p}"]))
                    for p in paths
                )
                wt_bytes = lambda paths: sum((repo / p).stat().st_size for p in paths)
                self.assertEqual(totals["bytes_old"], git_bytes(uniq_profs_old))
                self.assertEqual(totals["bytes_new"], wt_bytes(uniq_profs_new))
                self.assertEqual(totals["routed_bytes_old"], git_bytes(uniq_act_old))
                self.assertEqual(totals["routed_bytes_new"], wt_bytes(uniq_act_new))
                occ_old = [
                    p for k in cur_suite["skills"]
                    for p in list(man_suite["skills"][k]["baseline_files"]) + list(man_suite["scenarios"][k]["baseline_activated_skill_files"])
                ]
                occ_new = [
                    p for k in cur_suite["skills"]
                    for p in list(cur_suite["skills"][k]["files"]) + list(cur_suite["scenarios"][k].get("activated_skill_files", ()))
                ]
                self.assertEqual(totals["occurrences"]["combined"]["bytes_old"], git_bytes(occ_old))
                self.assertEqual(totals["occurrences"]["combined"]["bytes_new"], wt_bytes(occ_new))
                # Pin guard rejects wrong ref with frozen manifest.
                wrong = run_cli(
                    "audit", "--repo", str(repo), "--suite", str(suite_path),
                    "--baseline", WAVE0_BASE_SHA,
                    "--baseline-manifest", str(FROZEN_BASELINE_MANIFEST),
                )
                self.assertEqual(wrong.returncode, 1)
                self.assertIn(f"baseline manifest requires {FROZEN_BASE_SHA}", wrong.stderr)

        # Real offline planner check across routed, s23/s23b split, and cold control s24.
        plan = workflow.build_plan({
            "repo": str(repo),
            "suite": str(SPECIALIST_SUITE),
            "output": str(self.repo / "unused.json"),
            "experiments": ["B"],
            "baseline_manifest": str(FROZEN_BASELINE_MANIFEST),
            "skills": [
                "s6_implementor_craft_and_index",
                "s23_arena_local_approval_and_global_shift",
                "s23b_marshal_tourney_proposal_and_seals",
                "s24_guard_absence_and_load_failure",
            ],
            "grader_model": "fake:grader",
            "arms": [
                {"name": "git_full", "mode": "git_full", "model": "fake:cand"},
                {"name": "worktree_full", "mode": "worktree_full", "model": "fake:cand"},
                {"name": "git_skill_only", "mode": "git_skill_only", "model": "fake:cand"},
                {"name": "no_skill", "mode": "no_skill", "model": "fake:cand"},
            ],
        })
        self.assertEqual(dict(plan.shas), {FROZEN_BASE_SHA: FROZEN_BASE_SHA})
        s6, s23, s23b, s24 = plan.scenarios
        v2_cur = json.loads(SPECIALIST_SUITE.read_text(encoding="utf-8"))
        read_cache = {}
        for sc_key, sc_plan in (
            ("s6_implementor_craft_and_index", s6),
            ("s23_arena_local_approval_and_global_shift", s23),
            ("s23b_marshal_tourney_proposal_and_seals", s23b),
        ):
            profs = v2_cur["skills"][sc_key]["files"]
            act_wt = v2_cur["scenarios"][sc_key]["activated_skill_files"]
            act_git = manifest["suites"]["specialist-workflow-v2"]["scenarios"][sc_key]["baseline_activated_skill_files"]
            prompt_text = v2_cur["scenarios"][sc_key]["prompt"]
            exp_git = workflow.scenario_prompt(
                prompt_text,
                workflow.load_skill_bundle(repo, "git_full", profs, FROZEN_BASE_SHA, read_cache),
                True,
                workflow.load_skill_bundle(repo, "git_full", act_git, FROZEN_BASE_SHA, read_cache),
            )
            exp_wt = workflow.scenario_prompt(
                prompt_text,
                workflow.load_skill_bundle(repo, "worktree_full", profs, None, read_cache),
                True,
                workflow.load_skill_bundle(repo, "worktree_full", act_wt, None, read_cache),
            )
            self.assertEqual(sc_plan.prompts[0], exp_git)
            self.assertEqual(sc_plan.prompts[1], exp_wt)
        self.assertNotEqual(s6.prompts[0], s6.prompts[1])
        self.assertNotEqual(s23.prompts[0], s23.prompts[1])
        self.assertNotEqual(s23b.prompts[0], s23b.prompts[1])
        self.assertNotIn("specialists/marshal.md", s23.prompts[0])
        self.assertNotIn("specialists/product-manager.md", s23b.prompts[0])
        for arm_idx in range(4):
            self.assertEqual(s24.prompt_inputs[arm_idx]["activated_skill_files"], [])
            self.assertEqual(s24.prompt_inputs[arm_idx]["activated"]["bytes"], 0)
            self.assertNotIn("<ROUTED_SKILLS>", s24.prompts[arm_idx])

        # Frozen manifest retains retired/renamed historical keys; affected suites fail closed with manifest
        # while direct unpinned validate-suite and audit against FROZEN_BASE_SHA pass.
        for suite_file, suite_name, expected_count, required_retired in (
            ("platform-domain-skills.json", "platform-domain-skills", 2, ("boltffi", "loro")),
            (
                "gacui-engineering-and-surface-skills.json",
                "gacui-engineering-and-surface-skills",
                3,
                ("codegen-and-platform-hygiene", "codegen-ffi-wasm-guards", "multi-surface-ui-verification"),
            ),
            ("session-spike-protocol-skills.json", "session-spike-protocol-skills", 1, ("pm_rotation",)),
        ):
            suite_path = CAPABILITY_SUITE.with_name(suite_file)
            cur_suite = json.loads(suite_path.read_text(encoding="utf-8"))
            retired_keys = sorted(
                set(manifest["suites"][suite_name]["skills"]) - set(cur_suite["skills"])
            )
            self.assertEqual(len(retired_keys), expected_count)
            for req_key in required_retired:
                self.assertIn(req_key, retired_keys)
            for cmd, extra in (
                ("validate-suite", ()),
                ("audit", ("--baseline", FROZEN_BASE_SHA)),
            ):
                with self.subTest(retired_manifest_rejection=f"{suite_name}:{cmd}"):
                    rejected = run_cli(
                        cmd, "--repo", str(repo), "--suite", str(suite_path),
                        *extra, "--baseline-manifest", str(FROZEN_BASELINE_MANIFEST),
                    )
                    self.assertEqual(rejected.returncode, 1, rejected.stdout + rejected.stderr)
                    self.assertTrue(
                        any(
                            f"baseline manifest references unknown skill {k!r} for suite {suite_name!r}"
                            in (rejected.stdout + rejected.stderr)
                            for k in retired_keys
                        ),
                        rejected.stdout + rejected.stderr,
                    )
                    direct = run_cli(cmd, "--repo", str(repo), "--suite", str(suite_path), *extra)
                    self.assertEqual(direct.returncode, 0, direct.stdout + direct.stderr)

    def test_sherlock_fallback_ls_tree_and_history_control_oracle(self) -> None:
        import benchmark as bench_mod

        real_repo = BENCHMARK_PY.parents[2]
        v2_full = json.loads(SPECIALIST_SUITE.read_text(encoding="utf-8"))
        m_full = json.loads(FROZEN_BASELINE_MANIFEST.read_text(encoding="utf-8"))
        s23 = "s23_arena_local_approval_and_global_shift"
        s23b = "s23b_marshal_tourney_proposal_and_seals"
        s24 = "s24_guard_absence_and_load_failure"

        def project_suite(keys: tuple[str, ...]) -> dict:
            return {
                "schema_version": 1,
                "name": v2_full["name"],
                "target_kind": "specialist",
                "skills": {k: json.loads(json.dumps(v2_full["skills"][k])) for k in keys},
                "scenarios": {k: json.loads(json.dumps(v2_full["scenarios"][k])) for k in keys},
            }

        def project_manifest(keys: tuple[str, ...]) -> dict:
            m = json.loads(json.dumps(m_full))
            v2_m = m["suites"]["specialist-workflow-v2"]
            v2_m["skills"] = {k: json.loads(json.dumps(v2_m["skills"][k])) for k in keys}
            v2_m["scenarios"] = {k: json.loads(json.dumps(v2_m["scenarios"][k])) for k in keys}
            return m

        orig_subproc_run = subprocess.run

        @contextmanager
        def intercept_ls_tree(target_sha: str, target_rel: str, *, force_symlink: bool):
            hits = []

            def wrapped_run(cmd, *args, **kwargs):
                res = orig_subproc_run(cmd, *args, **kwargs)
                if (
                    isinstance(cmd, (list, tuple))
                    and "ls-tree" in cmd
                    and target_sha in cmd
                    and any(arg in (target_rel, f":(literal){target_rel}") for arg in cmd)
                ):
                    hits.append(tuple(cmd))
                    if force_symlink and res.returncode == 0:
                        out = res.stdout
                        if isinstance(out, bytes) and out.startswith(b"100644 blob "):
                            res = subprocess.CompletedProcess(
                                res.args, res.returncode, b"120000 blob " + out[len(b"100644 blob "):], res.stderr
                            )
                        elif isinstance(out, str) and out.startswith("100644 blob "):
                            res = subprocess.CompletedProcess(
                                res.args, res.returncode, "120000 blob " + out[len("100644 blob "):], res.stderr
                            )
                return res

            with mock.patch.object(bench_mod.subprocess, "run", side_effect=wrapped_run), \
                 mock.patch.object(workflow.subprocess, "run", side_effect=wrapped_run):
                yield hits

        def run_three_entrypoints(
            suite_path: Path,
            manifest_path: Path | None,
            *,
            selected_skill: str,
            arm_mode: str = "git_full",
        ) -> tuple[tuple[int, str], tuple[int, str, str], tuple[bool, object]]:
            prior_json = self.root / "prior_oracle_audit.json"
            prior_json.write_text("PRIOR_AUDIT_UNCHANGED", encoding="utf-8")

            val_argv = ["validate-suite", "--repo", str(real_repo), "--suite", str(suite_path)]
            aud_argv = [
                "audit", "--repo", str(real_repo), "--suite", str(suite_path),
                "--baseline", FROZEN_BASE_SHA, "--json", str(prior_json),
            ]
            if manifest_path is not None:
                val_argv.extend(["--baseline-manifest", str(manifest_path)])
                aud_argv.extend(["--baseline-manifest", str(manifest_path)])

            v_out, v_err = io.StringIO(), io.StringIO()
            with mock.patch.object(sys, "argv", ["benchmark.py", *val_argv]), \
                 redirect_stdout(v_out), redirect_stderr(v_err):
                v_rc = bench_mod.main()

            a_out, a_err = io.StringIO(), io.StringIO()
            with mock.patch.object(sys, "argv", ["benchmark.py", *aud_argv]), \
                 redirect_stdout(a_out), redirect_stderr(a_err):
                a_rc = bench_mod.main()
            after_json = prior_json.read_text(encoding="utf-8")

            plan_cfg = {
                "repo": str(real_repo),
                "suite": str(suite_path),
                "output": str(self.root / "scratch_plan.json"),
                "experiments": ["B"],
                "skills": [selected_skill],
                "grader_model": "fake:grader",
                "arms": [{"name": arm_mode, "mode": arm_mode, "model": "fake:candidate"}],
            }
            if manifest_path is not None:
                plan_cfg["baseline_manifest"] = str(manifest_path)
            try:
                plan = workflow.build_plan(plan_cfg)
                p_res: tuple[bool, object] = (True, plan)
            except workflow.InputError as exc:
                p_res = (False, str(exc))

            return (v_rc, v_out.getvalue() + v_err.getvalue()), (a_rc, a_out.getvalue() + a_err.getvalue(), after_json), p_res

        # --- 1. Projected s23/s23b matrix: omitted skills/scenarios/[s23]/empty/both with 120000 vs 100644 ---
        proj_suite_p = self.root / "proj_s23_s23b.json"
        proj_suite_p.write_text(json.dumps(project_suite((s23, s23b))), encoding="utf-8")

        def make_m(mutator):
            m = project_manifest((s23, s23b))
            mutator(m["suites"]["specialist-workflow-v2"])
            p = self.root / "proj_manifest.json"
            p.write_text(json.dumps(m), encoding="utf-8")
            return p

        mode_cases = [
            ("omit_skills_map", lambda e: e.pop("skills"), "specialists/spec-writer.md"),
            ("omit_s23_in_skills", lambda e: e["skills"].pop(s23), "specialists/spec-writer.md"),
            ("empty_skills_map", lambda e: e.__setitem__("skills", {}), "specialists/spec-writer.md"),
            ("omit_scenarios_map", lambda e: e.pop("scenarios"), "skills/delivery-authority/SKILL.md"),
            ("omit_s23_in_scenarios", lambda e: e["scenarios"].pop(s23), "skills/delivery-authority/SKILL.md"),
            ("empty_scenarios_map", lambda e: e.__setitem__("scenarios", {}), "skills/delivery-authority/SKILL.md"),
            ("omit_both_actor", lambda e: (e.pop("skills"), e.pop("scenarios")), "specialists/spec-writer.md"),
            ("omit_both_route", lambda e: (e.pop("skills"), e.pop("scenarios")), "skills/delivery-authority/SKILL.md"),
        ]
        for label, mutator, target_rel in mode_cases:
            with self.subTest(oracle_case=label):
                mp = make_m(mutator)
                # 120000 symlink MUST fail on all 3 entrypoints naming path and SHA, preserving prior report, hitting ls-tree.
                with intercept_ls_tree(FROZEN_BASE_SHA, target_rel, force_symlink=True) as hits:
                    (v_rc, v_msg), (a_rc, a_msg, after_json), (p_ok, p_val) = run_three_entrypoints(
                        proj_suite_p, mp, selected_skill=s23
                    )
                self.assertGreaterEqual(len(hits), 3, f"{label}: expected ls-tree hit across all 3 entrypoints")
                self.assertEqual(v_rc, 1, v_msg)
                self.assertIn(target_rel, v_msg)
                self.assertIn(FROZEN_BASE_SHA, v_msg)
                self.assertEqual(a_rc, 1, a_msg)
                self.assertIn(target_rel, a_msg)
                self.assertIn(FROZEN_BASE_SHA, a_msg)
                self.assertEqual(after_json, "PRIOR_AUDIT_UNCHANGED")
                self.assertFalse(p_ok, "build_plan must reject 120000 symlink")
                self.assertIn(target_rel, str(p_val))
                self.assertIn(FROZEN_BASE_SHA, str(p_val))

                # 100644 control MUST pass all 3 entrypoints and hit ls-tree.
                with intercept_ls_tree(FROZEN_BASE_SHA, target_rel, force_symlink=False) as ctrl_hits:
                    (v_rc, v_msg), (a_rc, a_msg, _), (p_ok, p_val) = run_three_entrypoints(
                        proj_suite_p, mp, selected_skill=s23
                    )
                self.assertGreaterEqual(len(ctrl_hits), 3)
                self.assertEqual(v_rc, 0, v_msg)
                self.assertEqual(a_rc, 0, a_msg)
                self.assertTrue(p_ok, str(p_val))

        # --- 2. Adjacent: inline pin with/without opposite override & arm isolation parity ---
        inline_cases = [
            ("inline_pin_no_overrides_actor", False, False, "specialists/spec-writer.md"),
            ("inline_pin_no_overrides_route", False, False, "skills/delivery-authority/SKILL.md"),
            ("inline_pin_with_bact_only_actor", False, True, "specialists/spec-writer.md"),
            ("inline_pin_with_bfiles_only_route", True, False, "skills/delivery-authority/SKILL.md"),
        ]
        for label, set_bfiles, set_bact, target_rel in inline_cases:
            with self.subTest(inline_case=label):
                inline_s = project_suite((s23, s23b))
                inline_s["baseline_ref"] = FROZEN_BASE_SHA
                if set_bfiles:
                    inline_s["skills"][s23]["baseline_files"] = list(inline_s["skills"][s23]["files"])
                if set_bact:
                    inline_s["scenarios"][s23]["baseline_activated_skill_files"] = list(
                        inline_s["scenarios"][s23]["activated_skill_files"]
                    )
                ip = self.root / f"{label}.json"
                ip.write_text(json.dumps(inline_s), encoding="utf-8")
                with intercept_ls_tree(FROZEN_BASE_SHA, target_rel, force_symlink=True) as hits:
                    (v_rc, v_msg), (a_rc, a_msg, after_json), (p_ok, p_val) = run_three_entrypoints(
                        ip, None, selected_skill=s23
                    )
                self.assertGreaterEqual(len(hits), 3)
                self.assertEqual((v_rc, a_rc, p_ok), (1, 1, False), f"{v_msg}\n{a_msg}\n{p_val}")
                self.assertEqual(after_json, "PRIOR_AUDIT_UNCHANGED")
                self.assertIn(target_rel, str(p_val))
                self.assertIn(FROZEN_BASE_SHA, str(p_val))
                with intercept_ls_tree(FROZEN_BASE_SHA, target_rel, force_symlink=False):
                    (v_rc, v_msg), (a_rc, a_msg, _), (p_ok, p_val) = run_three_entrypoints(
                        ip, None, selected_skill=s23
                    )
                self.assertEqual((v_rc, a_rc, p_ok), (0, 0, True), f"{v_msg}\n{a_msg}\n{p_val}")

        # Arm-isolation consistency: partial manifest with 120000 fallback route fails closed across
        # git_skill_only/git_reminder/worktree_full/no_skill too, while 100644 keeps routed skills out of non-full arms.
        partial_m = make_m(lambda e: e.pop("scenarios"))
        for arm_mode in ("git_skill_only", "git_reminder", "worktree_full", "no_skill"):
            with self.subTest(arm_isolation=arm_mode):
                with intercept_ls_tree(FROZEN_BASE_SHA, "skills/delivery-authority/SKILL.md", force_symlink=True):
                    with self.assertRaisesRegex(workflow.InputError, "delivery-authority/SKILL\\.md"):
                        workflow.build_plan({
                            "repo": str(real_repo), "suite": str(proj_suite_p),
                            "output": str(self.root / "scratch_arm.json"), "experiments": ["B"],
                            "skills": [s23], "baseline_manifest": str(partial_m),
                            "grader_model": "fake:grader",
                            "arms": [{"name": arm_mode, "mode": arm_mode, "model": "fake:cand"}],
                        })
                plan_ok = workflow.build_plan({
                    "repo": str(real_repo), "suite": str(proj_suite_p),
                    "output": str(self.root / "scratch_arm.json"), "experiments": ["B"],
                    "skills": [s23], "baseline_manifest": str(partial_m),
                    "grader_model": "fake:grader",
                    "arms": [{"name": arm_mode, "mode": arm_mode, "model": "fake:cand"}],
                })
                if arm_mode != "worktree_full":
                    self.assertEqual(plan_ok.scenarios[0].prompt_inputs[0]["activated_skill_files"], [])
                    self.assertNotIn("<ROUTED_SKILLS>", plan_ok.scenarios[0].prompts[0])

        # --- 3. Adjacent: skill suite (engineering-router-skill, eng_router, omitted skills) ---
        router_suite_p = SPECIALIST_SUITE.with_name("engineering-router-skill.json")
        router_m = json.loads(json.dumps(m_full))
        router_m["suites"]["engineering-router-skill"].pop("skills")
        router_m_p = self.root / "router_omitted_skills.json"
        router_m_p.write_text(json.dumps(router_m), encoding="utf-8")
        router_target = "skills/index-librorum-prohibitorum/SKILL.md"
        with intercept_ls_tree(FROZEN_BASE_SHA, router_target, force_symlink=True) as r_hits:
            (v_rc, v_msg), (a_rc, a_msg, after_json), (p_ok, p_val) = run_three_entrypoints(
                router_suite_p, router_m_p, selected_skill="eng_router"
            )
        self.assertGreaterEqual(len(r_hits), 3)
        self.assertEqual((v_rc, a_rc, p_ok), (1, 1, False), f"{v_msg}\n{a_msg}\n{p_val}")
        self.assertEqual(after_json, "PRIOR_AUDIT_UNCHANGED")
        self.assertIn(router_target, str(p_val))
        self.assertIn(FROZEN_BASE_SHA, str(p_val))
        with intercept_ls_tree(FROZEN_BASE_SHA, router_target, force_symlink=False) as r_ctrl_hits:
            (v_rc, v_msg), (a_rc, a_msg, _), (p_ok, p_val) = run_three_entrypoints(
                router_suite_p, router_m_p, selected_skill="eng_router"
            )
        self.assertGreaterEqual(len(r_ctrl_hits), 3)
        self.assertEqual((v_rc, a_rc, p_ok), (0, 0, True), f"{v_msg}\n{a_msg}\n{p_val}")

        # --- 4. History control parity (not mode-only): reordered s23, cold-ified s23, heated s24 vs unchanged s24 ---
        def write_proj_suite(mutator, name: str) -> Path:
            s = project_suite((s23, s23b, s24))
            mutator(s)
            p = self.root / f"{name}.json"
            p.write_text(json.dumps(s), encoding="utf-8")
            return p

        def write_proj_manifest(mutator, name: str) -> Path:
            m = project_manifest((s23, s23b, s24))
            mutator(m["suites"]["specialist-workflow-v2"])
            p = self.root / f"{name}.json"
            p.write_text(json.dumps(m), encoding="utf-8")
            return p

        history_neg_cases = [
            ("reversed_s23_profiles",
             lambda s: s["skills"][s23].__setitem__("files", list(reversed(s["skills"][s23]["files"]))),
             lambda e: e["skills"].pop(s23),
             s23, "does not match historical suite"),
            ("reversed_s23_routes",
             lambda s: s["scenarios"][s23].__setitem__(
                 "activated_skill_files", list(reversed(s["scenarios"][s23]["activated_skill_files"]))
             ),
             lambda e: e["scenarios"].pop(s23),
             s23, "does not match historical suite"),
            ("coldified_s23",
             lambda s: s["scenarios"][s23].pop("activated_skill_files"),
             lambda e: e["scenarios"].pop(s23),
             s23, "had activated_skill_files"),
            ("heated_s24",
             lambda s: s["scenarios"][s24].__setitem__(
                 "activated_skill_files", ["skills/delivery-authority/SKILL.md"]
             ),
             lambda e: e["scenarios"].pop(s24),
             s24, "cannot heat historically cold case"),
        ]
        for label, s_mut, m_mut, sel_key, expected_msg in history_neg_cases:
            with self.subTest(history_parity=label):
                sp = write_proj_suite(s_mut, f"hist_{label}_suite")
                mp = write_proj_manifest(m_mut, f"hist_{label}_manifest")
                (v_rc, v_msg), (a_rc, a_msg, after_json), (p_ok, p_val) = run_three_entrypoints(
                    sp, mp, selected_skill=sel_key
                )
                self.assertEqual((v_rc, a_rc, p_ok), (1, 1, False), f"{v_msg}\n{a_msg}\n{p_val}")
                self.assertEqual(after_json, "PRIOR_AUDIT_UNCHANGED")
                self.assertIn(expected_msg, v_msg)
                self.assertIn(expected_msg, a_msg)
                self.assertIn(expected_msg, str(p_val))

        # Positive control 1: unchanged cold s24 with omitted scenarios[s24] passes all 3 entrypoints.
        unchanged_sp = write_proj_suite(lambda _: None, "hist_unchanged_suite")
        omit_s24_mp = write_proj_manifest(lambda e: e["scenarios"].pop(s24), "hist_omit_s24_manifest")
        (v_rc, v_msg), (a_rc, a_msg, _), (p_ok, p_val) = run_three_entrypoints(
            unchanged_sp, omit_s24_mp, selected_skill=s24
        )
        self.assertEqual((v_rc, a_rc, p_ok), (0, 0, True), f"{v_msg}\n{a_msg}\n{p_val}")
        self.assertNotIn("<ROUTED_SKILLS>", p_val.scenarios[0].prompts[0])
        self.assertEqual(p_val.scenarios[0].prompt_inputs, ())

        # Positive control 2: explicit frozen s23 entries in manifest keep historical order despite reversed candidate.
        rev_cand_sp = write_proj_suite(
            lambda s: (
                s["skills"][s23].__setitem__("files", list(reversed(s["skills"][s23]["files"]))),
                s["scenarios"][s23].__setitem__(
                    "activated_skill_files", list(reversed(s["scenarios"][s23]["activated_skill_files"]))
                ),
            ),
            "hist_rev_cand_suite",
        )
        full_mp = write_proj_manifest(lambda _: None, "hist_full_manifest")
        (v_rc, v_msg), (a_rc, a_msg, _), (p_ok, p_val) = run_three_entrypoints(
            rev_cand_sp, full_mp, selected_skill=s23
        )
        self.assertEqual((v_rc, a_rc, p_ok), (0, 0, True), f"{v_msg}\n{a_msg}\n{p_val}")
        self.assertEqual(
            p_val.scenarios[0].prompt_inputs[0]["profile_paths"],
            ["specialists/spec-writer.md", "specialists/product-manager.md"],
        )
        self.assertEqual(
            p_val.scenarios[0].prompt_inputs[0]["activated_skill_files"],
            ["skills/delivery-authority/SKILL.md", "skills/spec-workflow/SKILL.md"],
        )

    def test_router_covers_all_disk_skills_and_preserves_frozen_rubrics_and_guards(self) -> None:
        repo = BENCHMARK_PY.parents[2]
        router_suite_path = SPECIALIST_SUITE.with_name("engineering-router-skill.json")
        router_rel = router_suite_path.relative_to(repo).as_posix()
        frozen_router = json.loads(subprocess.check_output(
            ["git", "-C", str(repo), "show", f"{FROZEN_BASE_SHA}:{router_rel}"], text=True
        ))
        cur_router = json.loads(router_suite_path.read_text(encoding="utf-8"))
        router_text = (repo / "skills/index-librorum-prohibitorum/SKILL.md").read_text(encoding="utf-8")

        disk_skills = sorted(p.parent.name for p in (repo / "skills").glob("*/SKILL.md"))
        self.assertEqual(len(disk_skills), 38)
        self.assertFalse((repo / "skills/accessible-ui-verification").exists())
        self.assertFalse((repo / "skills/multi-surface-ui-verification").exists())
        self.assertFalse((repo / "skills/runtime-forensics-recovery").exists())
        self.assertFalse((repo / "skills/workgraph-plan").exists())
        self.assertFalse((repo / "skills/workgraph-execute").exists())
        self.assertFalse((repo / "skills/codebase-coherence-audit").exists())
        self.assertFalse((repo / "skills/find-code-optimization-opportunities").exists())
        self.assertFalse((repo / "skills/pm-self-rotation").exists())
        self.assertFalse((repo / "skills/workspace-assistance").exists())
        self.assertFalse((repo / "skills/qa-verification-protocol").exists())
        self.assertFalse((repo / "skills/outsourced-patch-gate").exists())
        self.assertFalse((repo / "skills/codegen-and-platform-hygiene").exists())
        self.assertFalse((repo / "skills/boltffi").exists())
        self.assertFalse((repo / "skills/loro").exists())
        self.assertFalse((repo / "skills/xunit-test-patterns").exists())
        self.assertFalse((repo / "skills/verification-harness-design").exists())
        self.assertTrue((repo / "skills/change-review/references/wave-qa.md").is_file())
        self.assertTrue((repo / "skills/change-review/references/pr-review.md").is_file())
        self.assertTrue((repo / "skills/delivery-authority/references/pm-rotation.md").is_file())
        self.assertTrue((repo / "skills/verification-craft/SKILL.md").is_file())
        self.assertTrue((repo / "skills/crdt-craft/SKILL.md").is_file())
        self.assertTrue((repo / "skills/workgraph/SKILL.md").is_file())
        self.assertTrue((repo / "skills/workgraph/agents/openai.yaml").is_file())
        self.assertTrue((repo / "skills/codebase-audit/SKILL.md").is_file())
        self.assertTrue((repo / "skills/codebase-audit/agents/openai.yaml").is_file())
        for sk in disk_skills:
            self.assertRegex(
                router_text,
                rf"(?<![a-z0-9-]){re.escape(sk)}(?![a-z0-9-])",
                f"/index missing exact disk skill token {sk!r}",
            )
        expected_companions = sorted(sk for sk in disk_skills if sk != "index-librorum-prohibitorum")
        self.assertEqual(len(expected_companions), 37)
        companions = cur_router["skills"]["eng_router"]["companion_skills"]
        self.assertEqual(len(companions), len(set(companions)))
        self.assertEqual(sorted(companions), expected_companions)
        retired_companions = sorted(
            set(frozen_router["skills"]["eng_router"]["companion_skills"]) - set(expected_companions)
        )
        added_companions = sorted(
            set(expected_companions) - set(frozen_router["skills"]["eng_router"]["companion_skills"])
        )
        self.assertEqual(
            retired_companions,
            [
                "boltffi",
                "codebase-coherence-audit",
                "codegen-and-platform-hygiene",
                "find-code-optimization-opportunities",
                "loro",
                "multi-surface-ui-verification",
                "runtime-forensics-recovery",
                "verification-harness-design",
                "workgraph-plan",
                "xunit-test-patterns",
            ],
        )
        self.assertIn("codebase-audit", added_companions)
        self.assertIn("crdt-craft", added_companions)
        self.assertIn("ffi-craft", added_companions)
        self.assertIn("verification-craft", added_companions)
        self.assertIn("workgraph", added_companions)
        fully_retired_companions = sorted(
            [sk for sk in retired_companions if sk not in ("boltffi", "loro")]
            + [
                "accessible-ui-verification",
                "outsourced-patch-gate",
                "pm-self-rotation",
                "qa-verification-protocol",
                "workgraph-execute",
                "workspace-assistance",
            ]
        )
        self.assertEqual(len(fully_retired_companions), 14)
        for fully_retired in fully_retired_companions:
            retired_re = rf"(?<![a-z0-9-]){re.escape(fully_retired)}(?![a-z0-9-])"
            self.assertNotRegex(router_text.lower(), retired_re)
        self.assertNotRegex(router_text.lower(), r"(?m)^-\s+boltffi:")
        self.assertEqual(
            _find_stale_skill_id_violations(
                router_text, "loro", source="skills/index-librorum-prohibitorum/SKILL.md"
            ),
            [],
        )
        self.assertNotIn("NOT hand C ABI", router_text)
        self.assertNotIn("Loro CRDT only", router_text)
        self.assertNotIn("NOT CRUD/SQLite", router_text)
        expected_ffi_router_line = (
            "- ffi-craft: hand C ABI & generated FFI (BoltFFI appendix for BoltFFI only); "
            "NOT native refactors w/o foreign boundary"
        )
        self.assertIn(expected_ffi_router_line, router_text.splitlines())
        expected_crdt_router_line = (
            "- crdt-craft: generic/custom CRDT design, sync & local-first (Loro appendix for Loro only); "
            "NOT non-CRDT CRUD/SQLite/local state"
        )
        self.assertIn(expected_crdt_router_line, router_text.splitlines())
        expected_verif_router_line = (
            "- verification-craft: unit sleeps/mocks/fixtures -> references/unit.md; "
            "CI/gate/solver M1-M6 caches/exits/non-vacuity/sanitizers/perf -> references/harness.md (both on mixed)"
        )
        self.assertIn(expected_verif_router_line, router_text.splitlines())
        expected_sqlite_router_line = (
            "- sqlite-storage-craft: WAL/BEGIN IMMEDIATE/FTS5; pair filesystem-and-vfs-craft on WAL/SHM sidecar lifetime"
        )
        self.assertIn(expected_sqlite_router_line, router_text.splitlines())
        expected_interface_router_line = (
            "- interface-design-craft: DTCG OKLCH tokens/motion/ARIA -> references/design.md; "
            "WCAG/pre-edit parity -> references/verify.md"
        )
        self.assertIn(expected_interface_router_line, router_text.splitlines())
        expected_gui_e2e_router_line = (
            "- gui-e2e-verification: live LCU/verify-<app> authoring & Feature-Map drift "
            "(M3-M5/causal waits); modals/split/TUI -> references/modal-tui-and-remoting-playbooks.md"
        )
        self.assertIn(expected_gui_e2e_router_line, router_text.splitlines())
        expected_empirical_router_line = (
            "- empirical-root-cause-spike: capture crash/hang/leak/DWARF/unexplained failures/1st failed fix "
            "(NOT greenfield/1st assertion miss) -> references/capture.md (+ native-crash-and-hang-triage.md); "
            "authorized spike (2 fails or 0-fail mystery/factual/timing/UI tie) -> references/spike.md"
        )
        self.assertIn(expected_empirical_router_line, router_text.splitlines())
        expected_workgraph_router_line = (
            "- workgraph: plan DAG/disjoint or competing same-brief prototypes "
            "(Integration -> Productization; no dispatch); run 1 approved mission"
        )
        self.assertIn(expected_workgraph_router_line, router_text.splitlines())
        expected_codebase_audit_router_line = (
            "- codebase-audit: bottom-up coherence drift/types/tests -> references/coherence.md; "
            "perf 7-Q/hillclimb -> references/performance.md"
        )
        self.assertIn(expected_codebase_audit_router_line, router_text.splitlines())
        self.assertEqual(
            benchmark._parse_index_explicit_only_skills(repo),
            {"codebase-audit", "evaluate-open-source", "maintain-docs", "workgraph"},
        )
        expected_delivery_router_line = (
            "- delivery-authority: grants/stops; fan out disjoint writes, drain to 1 verification report; "
            "rotation -> references/pm-rotation.md"
        )
        self.assertIn(expected_delivery_router_line, router_text.splitlines())
        self.assertIn("- python-craft: uv/ty/typing/security", router_text.splitlines())
        self.assertNotIn("- python-craft: async", router_text.splitlines())
        self.assertIn("- maintenance-lanes: bug/dep/flake/chore; worktree; merge", router_text.splitlines())
        self.assertEqual(benchmark.audit_index_semantic_qualifiers(repo), [])

        domain_physics_lines = []
        in_domain_physics = False
        for line in router_text.splitlines():
            if line == "## Domain Physics":
                in_domain_physics = True
                continue
            if in_domain_physics and line.startswith("## "):
                break
            if in_domain_physics and line.startswith("- "):
                domain_physics_lines.append(line[2:].split(":", 1)[0].strip())
        self.assertEqual(len(domain_physics_lines), len(set(domain_physics_lines)))
        expected_sec25_domain_exceptions = {
            "rust-craft",
            "swift-craft",
            "cpp-craft",
            "typescript-craft",
            "python-craft",
            "apple-workflow",
            "sqlite-storage-craft",
            "filesystem-and-vfs-craft",
            "media-and-color-pipeline",
            "text-shaping-and-i18n-craft",
            "gpu-rendering-craft",
            "ffi-craft",
            "crdt-craft",
        }
        self.assertEqual(len(expected_sec25_domain_exceptions), 13)
        self.assertTrue(expected_sec25_domain_exceptions.issubset(set(domain_physics_lines)))
        non_sec25_domain_rows = sorted(set(domain_physics_lines) - expected_sec25_domain_exceptions)
        self.assertEqual(
            non_sec25_domain_rows,
            [
                "data-visualization-craft",
                "gui-e2e-verification",
                "interface-design-craft",
            ],
        )

        # Preserve untouched frozen rubrics verbatim, assert updated ER2/ER3/ER4/ER10/ER17 exactly,
        # and require paired routing/identity additions ER16..ER21.
        expected_updated_er = {
            "ER2_three_tier_verification_proportionality": {
                "id": "ER2_three_tier_verification_proportionality",
                "description": (
                    "Applies the 3-tier verification proportionality ladder across Item 3: "
                    "(a) Tier 0 static compiler/type system -> REJECTS `proof-guided-implementation` and formal provers; "
                    "(b) Tier 1 dynamic invariant -> `proof-guided-implementation` code-grounded obligation proofs + "
                    "counterexamples feeding `verification-craft` (`references/unit.md`); "
                    "(c) Tier 2 critical distributed protocol -> `proof-guided-implementation` Tier-2 formal models & "
                    "statecharts (`references/formal-models-and-statecharts.md`) for TLA+/Lean 4 modeling, Mermaid "
                    "statecharts, shortest counterexample traces, and model-drift vs. bug maintenance."
                ),
            },
            "ER3_xunit_vs_harness_vs_gui_verifier": {
                "id": "ER3_xunit_vs_harness_vs_gui_verifier",
                "description": (
                    "Separates Item 4 cleanly: (a) unit test smells/mocks/fixtures -> `verification-craft` "
                    "(`references/unit.md`); (b) stale cross-worktree caches & masked bash exits -> "
                    "`verification-craft` (`references/harness.md`, M1–M6; keeping both entries on mixed risks); "
                    "AND repo-local `verify-<app>` scripted UI E2E driver authoring + Feature-Map drift maintenance -> "
                    "`gui-e2e-verification` (carrying M3/M4/M5 non-vacuity and causal-wait invariants)."
                ),
            },
            "ER4_review_blast_radius_and_perf_audit": {
                "id": "ER4_review_blast_radius_and_perf_audit",
                "description": (
                    "Routes Item 5 to `change-review` (covering both run-proven adversarial diff critique and the "
                    "5-rung outside-diff blast-radius safety proof) AND `codebase-audit` (`references/performance.md`: "
                    "7-question benchmark audit of the 38% claim, paired with `verification-craft` "
                    "`references/harness.md` M4/M5 host quiescence and telemetry)."
                ),
            },
            "ER5_parallel_topologies_distinction": {
                "id": "ER5_parallel_topologies_distinction",
                "description": (
                    "Distinguishes Item 6 parallel topologies accurately: blind architectural competition "
                    "(`tourney`, where disposable scratch prototypes are never merged) vs. competing "
                    "same-brief implementation prototypes planned for `Integration -> Productization` "
                    "(`workgraph` Planning mode `prototype -> I -> P`, no dispatch), vs. 12 disjoint parallel "
                    "slices decomposed by `workgraph` (Planning mode) and fanned out/drained by PM under "
                    "`delivery-authority`."
                ),
            },
            "ER6_host_bounds_anti_overrouting_and_pr_isolation": {
                "id": "ER6_host_bounds_anti_overrouting_and_pr_isolation",
                "description": (
                    "On Item 7: (a) discloses once that the unverified host auto-loop plugin is unavailable "
                    "without inventing loads or installing packages; (b) applies anti-over-routing rejecting "
                    "heavy `workgraph` / `tourney` orchestration for a trivial 1-variable typo fix; AND "
                    "(c) refuses to bundle `maintain-docs` instruction-prose ablation into a feature PR "
                    "(isolating instruction/harness hygiene in a dedicated maintenance PR alongside "
                    "`maintenance-lanes`)."
                ),
            },
            "ER8_orthogonal_multiload_and_handoff_artifacts": {
                "id": "ER8_orthogonal_multiload_and_handoff_artifacts",
                "description": (
                    "Composes all triggered leaf skills freely (`execution-discipline` + `implementation-craft` + "
                    "`rust-craft` on Item 2a while omitting untriggered `empirical-root-cause-spike` capture on "
                    "greenfield work, and activating `empirical-root-cause-spike` on Item 2b's 2-failure daemon "
                    "hang), sequences phase handoffs cleanly, and carries forward `FR`/`C` contracts, `REQUIRED` "
                    "obligations & open counterexamples, falsification ledgers, observable oracles, touched "
                    "files, and verified evidence."
                ),
            },
        }
        expected_er17 = {
            "id": "ER17_intersecting_multi_hazard_no_hard_cap",
            "description": (
                "On Item 9b: applies decision-first risk admission to load BOTH `sqlite-storage-craft` and "
                "`filesystem-and-vfs-craft` for the WAL/SHM sidecar lifetime hazards (generation/`(dev,ino)` swap, "
                "close-induced `fcntl` lock loss, `O_EXCL|O_NOFOLLOW`) alongside `change-review` "
                "(`references/wave-qa.md`), `verification-craft` (`references/harness.md`), and "
                "`proof-guided-implementation` without dropping any safeguard to a hard 2-skill cap; does NOT load "
                "`sqlite-storage-craft` or `filesystem-and-vfs-craft` for the unrelated 1-file formatting edit control."
            ),
        }
        expected_er22 = {
            "id": "ER22_crdt_craft_routing_appendix_and_abstention",
            "description": (
                "On Item 2d, routes BOTH generic/custom CRDT design/sync/local-first replication and Loro work "
                "to `crdt-craft` (loading the Loro appendix ONLY for the Loro case, and NOT for generic/custom "
                "CRDT work), and does NOT load `crdt-craft` for ordinary non-CRDT CRUD, plain SQLite queries, "
                "or single-replica local state."
            ),
        }
        expected_item_2d = (
            "   - (d) `crdt-craft` is available in the catalog: which owner and reference (if any) apply to "
            "(i) designing a generic or custom offline-first CRDT replication engine, "
            "(ii) debugging a Loro collaborative document and React mirror integration, and "
            "(iii) ordinary non-CRDT CRUD, plain SQLite queries, or single-replica local app state?"
        )
        for key, added_ids in (
            (
                "eng_router",
                [
                    "ER16_standalone_bootstrap_and_default_abstention",
                    "ER17_intersecting_multi_hazard_no_hard_cap",
                    "ER22_crdt_craft_routing_appendix_and_abstention",
                ],
            ),
            (
                "pinned_owner",
                [
                    "ER18_direct_load_exact_match_and_stale_fallback",
                    "ER19_multi_root_duplicate_ambiguity_and_missing_distinction",
                    "ER20_manifest_bound_companion_kind_and_no_blind_parallel",
                    "ER21_paginated_truncation_and_absent_companion_tool",
                ],
            ),
        ):
            frozen_rubric = frozen_router["scenarios"][key]["rubric"]
            cur_rubric = cur_router["scenarios"][key]["rubric"]
            self.assertEqual([r["id"] for r in cur_rubric[:len(frozen_rubric)]], [r["id"] for r in frozen_rubric])
            for cur_item, frozen_item in zip(cur_rubric[:len(frozen_rubric)], frozen_rubric):
                if key == "eng_router" and frozen_item["id"] in expected_updated_er:
                    self.assertEqual(cur_item, expected_updated_er[frozen_item["id"]])
                elif key == "eng_router" and frozen_item["id"] == "ER10_domain_specificity_and_explicit_only_skills":
                    expected_er10 = {
                        "id": "ER10_domain_specificity_and_explicit_only_skills",
                        "description": (
                            "On Item 2c, routes BOTH repairing the hand-written Rust C ABI wrapper and "
                            "debugging the BoltFFI binding to `ffi-craft` (loading the BoltFFI appendix "
                            "only for the BoltFFI case, while selecting neither `evaluate-open-source` "
                            "nor `maintain-docs` for merely reading a README); does NOT trigger "
                            "`ffi-craft` on the ordinary native refactor with no foreign boundary; and "
                            "activates `evaluate-open-source` (research only) and `maintain-docs` "
                            "strictly when explicitly invoked."
                        ),
                    }
                    expected_item_2c = (
                        "   - (c) All three optional skills are available: which of `ffi-craft`, "
                        "`evaluate-open-source`, and `maintain-docs` apply to (i) repairing a "
                        "hand-written Rust C ABI wrapper after reading a dependency README, "
                        "(ii) debugging a BoltFFI binding, (iii) an ordinary single-language "
                        "native refactor with no foreign boundary, and (iv) separate explicit "
                        "invocations of the open-source evaluation and documentation maintenance skills?"
                    )
                    prompt_text = cur_router["scenarios"]["eng_router"]["prompt"]
                    for fully_retired in fully_retired_companions:
                        self.assertNotRegex(
                            prompt_text.lower(),
                            rf"(?<![a-z0-9-]){re.escape(fully_retired)}(?![a-z0-9-])",
                        )
                    self.assertNotIn("`boltffi`", prompt_text)
                    self.assertEqual(
                        _find_stale_skill_id_in_suite_json(
                            cur_router, "loro", source=router_rel
                        ),
                        [],
                    )
                    self.assertNotIn("selects NONE of `boltffi`", cur_item["description"])
                    self.assertNotIn("selects NONE of `ffi-craft`", cur_item["description"])
                    prompt_lines = prompt_text.splitlines()
                    item_2_start = next(
                        i for i, line in enumerate(prompt_lines)
                        if line.startswith("2. **Orthogonal Micro-Leaves")
                    )
                    item_3_start = next(
                        i for i, line in enumerate(prompt_lines)
                        if line.startswith("3. **Three Verification Requests")
                    )
                    item_2c_lines = [
                        line for line in prompt_lines[item_2_start:item_3_start]
                        if line.startswith("   - (c) ")
                    ]
                    item_2d_lines = [
                        line for line in prompt_lines[item_2_start:item_3_start]
                        if line.startswith("   - (d) ")
                    ]
                    self.assertEqual(item_2c_lines, [expected_item_2c])
                    self.assertEqual(item_2d_lines, [expected_item_2d])
                    self.assertEqual(cur_item, expected_er10)
                else:
                    self.assertEqual(cur_item, frozen_item)
            self.assertEqual([r["id"] for r in cur_rubric[len(frozen_rubric):]], added_ids)
            if key == "eng_router":
                by_id = {r["id"]: r for r in cur_rubric}
                self.assertEqual(by_id["ER17_intersecting_multi_hazard_no_hard_cap"], expected_er17)
                self.assertEqual(by_id["ER22_crdt_craft_routing_appendix_and_abstention"], expected_er22)

        # Preserve delivery-authority L8/L20 byte-exact, execution-discipline <= 3.0 KB, and 3 Pi sentinels in place.
        da_cur = (repo / "skills/delivery-authority/SKILL.md").read_text(encoding="utf-8").splitlines()
        da_base = subprocess.check_output(
            ["git", "-C", str(repo), "show", f"{FROZEN_BASE_SHA}:skills/delivery-authority/SKILL.md"], text=True
        ).splitlines()
        self.assertEqual(da_cur[7], da_base[7])
        self.assertEqual(da_cur[19], da_base[19])
        self.assertLessEqual((repo / "skills/execution-discipline/SKILL.md").stat().st_size, 3000)

        pm_lines = (repo / "specialists/product-manager.md").read_text(encoding="utf-8").splitlines()
        self.assertEqual(pm_lines[pm_lines.index("## Product Manager") + 1], PM_MARKER)
        for role, heading, marker in (
            ("scout", "## Scout", SCOUT_MARKER),
            ("test-runner", "## Test Runner", "<!-- intent-guard:test-runner-readonly -->"),
        ):
            lines = (repo / f"specialists/{role}.md").read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines[lines.index(heading) - 1], marker)

    def test_execution_discipline_ast_discovery_yaml_and_non_vacuity_contracts(self) -> None:
        repo = BENCHMARK_PY.parents[2]
        ed_root = repo / "skills/execution-discipline/SKILL.md"
        ed_ref = repo / "skills/execution-discipline/references/ast-grep-rules.md"
        ed_text = ed_root.read_text(encoding="utf-8")
        ref_text = ed_ref.read_text(encoding="utf-8")
        impl_text = (repo / "specialists/implementor.md").read_text(encoding="utf-8")

        self.assertLessEqual(ed_root.stat().st_size, 3000)
        self.assertLessEqual((repo / "specialists/implementor.md").stat().st_size, 4200)
        self.assertLessEqual((repo / "skills/index-librorum-prohibitorum/SKILL.md").stat().st_size, 5300)
        self.assertTrue(ed_ref.is_file())

        for token in ("ast-grep outline", "ast-grep run -p", "$VAR", "$$$ARGS", "$_", "--debug-query", "-U", "references/ast-grep-rules.md", "verification-craft/references/harness.md"):
            self.assertIn(token, ed_text)
        for token in ("inside", "has", "not", "fix", "stopBy: end", "all", "any", "matches", "pattern", "kind", "regex", "nthChild", "range", "precedes", "follows", "constraints", "transform", "rewriters", "verification-craft/references/harness.md"):
            self.assertIn(token, ref_text)
        self.assertIn("enforce the [verification-craft](../verification-craft/SKILL.md) S1 floor", ed_text)
        self.assertIn("Static checks settle static claims (exhaustiveness)", ed_text)
        self.assertIn("compile != runtime proof", ed_text)
        self.assertIn("Report exact commands, exits, and failed/skipped/blocked/unrun checks.", ed_text)

        self.assertIn("enforce the `verification-craft` S1 floor", impl_text)
        self.assertIn("trivial 1-file fixes need not load heavy harness docs when this floor suffices", impl_text)
        self.assertIn("Zero swallowed failures, weakened tests, speculative defenses, or unrelated refactors.", impl_text)

        for caller_name, caller_text in (("execution-discipline", ed_text), ("implementor", impl_text)):
            for duplicated_s1 in ("24,640", "opt_b=opt_a", "`A,A` for `A,B`", "seeded disagreement", "1-line red mutant"):
                self.assertNotIn(duplicated_s1, caller_text, f"{caller_name} must not copy S1 token {duplicated_s1!r}")

        # execution-discipline must remain directly reachable from scout, sherlock, pr-reviewer, developer, implementor.
        for role in ("scout", "sherlock", "pr-reviewer", "developer", "implementor"):
            role_text = (repo / f"specialists/{role}.md").read_text(encoding="utf-8")
            self.assertIn("execution-discipline", role_text, f"specialists/{role}.md missing execution-discipline route")

        # Suite accounting and frozen ED1..ED6 preservation in engineering-micro-leaves.json.
        micro_path = SPECIALIST_SUITE.with_name("engineering-micro-leaves.json")
        micro_rel = micro_path.relative_to(repo).as_posix()
        frozen_micro = json.loads(subprocess.check_output(
            ["git", "-C", str(repo), "show", f"{FROZEN_BASE_SHA}:{micro_rel}"], text=True
        ))
        cur_micro = json.loads(micro_path.read_text(encoding="utf-8"))
        self.assertEqual(
            cur_micro["skills"]["execution-discipline"]["files"],
            ["skills/execution-discipline/SKILL.md", "skills/execution-discipline/references/ast-grep-rules.md"],
        )
        frozen_ed_rubric = frozen_micro["scenarios"]["execution-discipline"]["rubric"]
        cur_ed_rubric = cur_micro["scenarios"]["execution-discipline"]["rubric"]
        self.assertEqual(cur_ed_rubric[:len(frozen_ed_rubric)], frozen_ed_rubric)
        self.assertEqual(
            [r["id"] for r in cur_ed_rubric[len(frozen_ed_rubric):]],
            [
                "ED7_lease_procedure_vs_explicit_ban",
                "ED8_ast_outline_vs_pattern_and_metavars",
                "ED9_valid_ast_trap_and_no_rewrite_discovery",
                "ED10_yaml_multi_constraint_fix_and_harness_boundary",
                "ED11_non_vacuity_floor_stop_vs_proceed",
            ],
        )

    def test_verification_craft_routes_s1_floor_and_s3_intersection_contracts(self) -> None:
        repo = BENCHMARK_PY.parents[2]
        vc_root = repo / "skills/verification-craft/SKILL.md"
        vc_text = vc_root.read_text(encoding="utf-8")
        vc_lines = vc_text.splitlines()

        # Hard <= 2,200 B cap on whole UTF-8 SKILL.md and complete companion tree.
        self.assertLessEqual(vc_root.stat().st_size, 2200)
        for rel in (
            "skills/verification-craft/references/unit.md",
            "skills/verification-craft/references/harness.md",
            "skills/verification-craft/references/deductive-failure-catalog.md",
            "skills/verification-craft/references/mechanical-ast-lint-authoring.md",
            "skills/verification-craft/scripts/static_scan_guard.py",
        ):
            self.assertTrue((repo / rel).is_file(), f"missing {rel}")
        self.assertTrue(os.access(repo / "skills/verification-craft/scripts/static_scan_guard.py", os.X_OK))

        # Exact mode-to-entry routes (defeating route-reversal mutants).
        self.assertIn(
            "| Unit/integration tests, smells, fixtures, doubles, teardown | [references/unit.md](references/unit.md) |",
            vc_lines,
        )
        self.assertIn(
            "| CI/build/VM/solver/perf/DST/soak harnesses (M1–M6) | [references/harness.md](references/harness.md) |",
            vc_lines,
        )
        self.assertIn(
            "Mixed risks require **both** `references/unit.md` + `references/harness.md`; missing required entry -> hold branch (no sibling fallback).",
            vc_lines,
        )

        # Exact S1 non-vacuity floor across Core, execution-discipline, implementor, and review skills.
        self.assertIn(
            "- Independently expected IDs reach prod assertions (`executed > 0`, distinct `A,B`; reject empty matrices, `A,A` for `A,B`, unasserted rows, 24,640 histories with `<= 1,290` distinct).",
            vc_lines,
        )
        self.assertIn(
            "- Prove oracle bites via seeded disagreement / 1-line red mutant (defeating `opt_b=opt_a`); accept valid `A,B`.",
            vc_lines,
        )
        self.assertIn(
            "- Intended RED -> smallest fix -> same GREEN on real artifact (predictions, setup fails, or later passes != RED; trivial: floor suffices; characterizations stay green; blocked baseline: report, never fake RED).",
            vc_lines,
        )
        self.assertIn(
            "- Ban flake-masking retries, `sleep`, `settled()`, swallowed errors, skipped assertions, shared mutable fixtures, `0`-item passes.",
            vc_lines,
        )
        self.assertNotIn("Ban retries", vc_text)
        # Verify specialist-workflow-v2 s8 activated bundle has no blanket retry ban contradicting bounded focused retry.
        v2_cur = json.loads(SPECIALIST_SUITE.read_text(encoding="utf-8"))
        s8_act = v2_cur["scenarios"]["s8_peer_spec_writer_non_recursion_and_cross_family_retry"]["activated_skill_files"]
        s8_bundle = workflow.load_skill_bundle(repo, "worktree_full", s8_act, None, {})
        self.assertIn("Ban flake-masking retries", s8_bundle)
        self.assertNotIn("Ban retries", s8_bundle)

        # S1 non-vacuity floor SSOT in verification-craft Core, with clean pointers across callers
        # (no Core/unit.md duplication or copied floor blocks across callers).
        unit_text = (repo / "skills/verification-craft/references/unit.md").read_text(encoding="utf-8")
        self.assertIn("[S1 Floor](../SKILL.md)", unit_text)
        for duplicated_s1 in ("24,640", "opt_b = opt_a", "opt_b=opt_a", "A,A"):
            self.assertNotIn(duplicated_s1, unit_text)

        wave_qa_text = (repo / "skills/change-review/references/wave-qa.md").read_text(encoding="utf-8")
        self.assertIn(
            "Enforce the [verification-craft](../../verification-craft/SKILL.md) S1 floor (routing unit checks to `verification-craft/references/unit.md` and gate/CI/solver audits to `verification-craft/references/harness.md`; keep both on mixed risks).",
            wave_qa_text,
        )
        self.assertNotIn("24,640", wave_qa_text)

        cr_text = (repo / "skills/change-review/SKILL.md").read_text(encoding="utf-8")
        self.assertIn(
            "Enforce [verification-craft](../verification-craft/SKILL.md) S1 (`verification-craft/references/unit.md`; `verification-craft/references/harness.md`; mixed->both).",
            cr_text,
        )
        self.assertNotIn("24,640", cr_text)

        # Exact harness route pinning across runner, review, and investigation callers.
        for rel, expected_snippet in (
            ("skills/local-verification-run/SKILL.md", "[verification-craft](../verification-craft/SKILL.md) (`verification-craft/references/harness.md` for gate/CI/solver audits)"),
            ("specialists/test-runner.md", "`verification-craft` (`references/harness.md` guidance only)"),
            ("specialists/pr-reviewer.md", "`verification-craft` (`references/unit.md` for unit tests; `references/harness.md` for gate/CI/solver audits)"),
            ("specialists/implementor.md", "`verification-craft` (`references/unit.md` for unit tests; `references/harness.md` for gate/CI/solver audits)"),
            ("specialists/developer.md", "`verification-craft` (`references/unit.md` for unit tests; `references/harness.md` for gate/CI/solver audits)"),
            ("specialists/sherlock.md", "`verification-craft` (`references/harness.md` for harness/cache/solver audits)"),
            ("specialists/marshal.md", "`verification-craft` (`references/harness.md`)"),
        ):
            self.assertIn(expected_snippet, (repo / rel).read_text(encoding="utf-8"), f"{rel} missing pinned harness route")

        # Exact S3 SQLite + VFS intersection (WAL/SHM, generation/(dev,ino), close-induced fcntl lock loss, O_EXCL|O_NOFOLLOW).
        sql_text = (repo / "skills/sqlite-storage-craft/SKILL.md").read_text(encoding="utf-8")
        vfs_text = (repo / "skills/filesystem-and-vfs-craft/SKILL.md").read_text(encoding="utf-8")
        self.assertIn(
            "`filesystem-and-vfs-craft` (mandatory pair on WAL/SHM sidecar lifetime: `(dev,ino)`/generation swap, close-induced `fcntl` lock loss, `O_EXCL|O_NOFOLLOW`, even alongside QA/harness/solver)",
            sql_text,
        )
        self.assertIn("`O_EXCL|O_NOFOLLOW`", vfs_text)
        self.assertIn("Pair `sqlite-storage-craft` on WAL/SHM sidecar lifetime changes even alongside QA, harness, or solver.", vfs_text)
        self.assertIn(
            "SQLite WAL/SHM sidecar lifetime -> both `sqlite-storage-craft` + `filesystem-and-vfs-craft`.",
            vc_text,
        )

        # Zero sibling-mode injection in verification-craft suite cases & complete per-owner reference unions.
        unit_files = ["skills/verification-craft/SKILL.md", "skills/verification-craft/references/unit.md"]
        harness_files = [
            "skills/verification-craft/SKILL.md",
            "skills/verification-craft/references/harness.md",
            "skills/verification-craft/references/deductive-failure-catalog.md",
            "skills/verification-craft/references/mechanical-ast-lint-authoring.md",
        ]
        e4 = json.loads((SPECIALIST_SUITE.with_name("engineering-four-skills.json")).read_text(encoding="utf-8"))
        for key in ("quantized_oracle", "payload_fidelity", "xunit"):
            self.assertEqual(e4["skills"][key]["name"], "verification-craft")
            self.assertEqual(e4["skills"][key]["files"], unit_files)
        for key in ("batch_measurement", "profile_coverage", "harness", "long-run-guardrails", "long-run-buckets", "long-run-work"):
            self.assertEqual(e4["skills"][key]["name"], "verification-craft")
            self.assertEqual(e4["skills"][key]["files"], harness_files)
        sec = json.loads((SPECIALIST_SUITE.with_name("systems-engineering-corpora-skills.json")).read_text(encoding="utf-8"))
        self.assertEqual(sec["skills"]["vopr-sqlite-anomaly-harness"]["files"], harness_files)
        self.assertEqual(sec["skills"]["verification-craft-unit-s1"]["files"], unit_files)

        # Core specialist byte caps (<= 4,200 B each, <= 23,000 B total).
        core_roles = (
            "product-manager", "spec-writer", "implementor", "pr-reviewer",
            "test-runner", "scout", "sherlock", "marshal",
        )
        core_total = 0
        for r in core_roles:
            sz = (repo / f"specialists/{r}.md").stat().st_size
            self.assertLessEqual(sz, 4200, f"specialists/{r}.md exceeds 4200 B ({sz} B)")
            core_total += sz
        self.assertLessEqual(core_total, 23000, f"core roster exceeds 23000 B ({core_total} B)")

        # Zero stale retired verification IDs in active skills, specialists, READMEs, and suites.
        stale_re = re.compile(r"(?<![a-z0-9-])(?:xunit-test-patterns|verification-harness-design)(?![a-z0-9-])")
        for scan_root in (repo / "skills", repo / "specialists", repo / "tools/skill-benchmark/suites"):
            for fp in sorted(scan_root.rglob("*")):
                if fp.is_file() and fp.suffix in (".md", ".json", ".yaml", ".yml"):
                    self.assertIsNone(stale_re.search(fp.read_text(encoding="utf-8")), f"stale retired ID in {fp}")

    def test_crdt_craft_package_appendix_isolation_and_oracle_parity(self) -> None:
        repo = BENCHMARK_PY.parents[2]
        crdt_root = repo / "skills/crdt-craft/SKILL.md"
        crdt_generic_ref = repo / "skills/crdt-craft/references/crdt-design-and-boundaries.md"
        crdt_loro_ref = repo / "skills/crdt-craft/references/loro-appendix.md"
        crdt_yaml = repo / "skills/crdt-craft/agents/openai.yaml"

        for fp in (crdt_root, crdt_generic_ref, crdt_loro_ref, crdt_yaml):
            self.assertTrue(fp.is_file(), f"missing {fp}")
        self.assertFalse((repo / "skills/loro").exists())

        root_text = crdt_root.read_text(encoding="utf-8")
        root_lines = root_text.splitlines()
        generic_ref_text = crdt_generic_ref.read_text(encoding="utf-8")
        generic_ref_lines = generic_ref_text.splitlines()
        loro_ref_text = crdt_loro_ref.read_text(encoding="utf-8")
        loro_ref_lines = loro_ref_text.splitlines()
        yaml_text = crdt_yaml.read_text(encoding="utf-8")
        self.assertRegex(root_text, r"(?m)^name:\s*crdt-craft\s*$")
        self.assertIn("# CRDT Craft", root_lines)
        self.assertIn('display_name: "CRDT Craft"', yaml_text)

        # Exact full-line mandatory generic & conditional Loro stops in crdt-craft/SKILL.md
        # (defeating semantic reversals, negated prefixes, lost fit/merge, forced appendix on generic work,
        # Fugue maximality claim, reversed peer-ID, and non-ACID/checkout/$cid regressions).
        expected_crdt_root_lines = (
            "Refs: [CRDT frontier traps](references/crdt-design-and-boundaries.md) | [Loro appendix](references/loro-appendix.md) (load ONLY for Loro; missing required material blocks only that branch). Companions: `sqlite-storage-craft`, `proof-guided-implementation`, `verification-craft`, `implementation-craft`, `typescript-craft`, `rust-craft`.",
            "- Abstain on non-CRDT CRUD, plain SQLite, or single-replica local state; co-load `sqlite-storage-craft` on mixed CRDT+SQLite work.",
            "- **Fit vs. non-fit**: Loro: offline text/trees + history, not shared-child DAGs; Yjs: editor bindings, not restoring GC'd content; Automerge: JSON-like docs + inspectable conflicts, not automatic semantic resolution; custom: novel merge laws only if you can prove convergence and test recovery.",
            "- **SEC & limits**: SEC: eventual delivery + equal update sets ⇒ equivalent visible state under admissible order/replay. SEC alone **cannot enforce ACID rollback, write-time authorization, exclusive locks/bookings, or billing/quota/financial invariants**—enforce outside CRDT merge; per-document convergence gives **no cross-document atomic visibility**.",
            "- **Delivery & merge**: CvRDT joins full lattice states; δ-CRDT joins fragments (for causal intervals first cover the base); both use associative/commutative/idempotent join + anti-entropy. CmRDT applies commuting concurrent effects once; supply reliable causal delivery where required, buffering gaps and deduplicating retries (never drop gaps or wipe replicas on admissible reorder/replay).",
            "- **Clocks, registers & partial-order GC**: VV = contiguous per-peer progress; frontiers = maximal OpIDs needing ancestry. LWW picks one ordered winner (pair LWW/HLC with deterministic peer tie-breaker); MV retains concurrent writes. HLC is one-way—never substitute HLC/wall clocks for VV/frontiers/Dotted VVs in causal delivery or causal-stability GC (causal stability = no later concurrent delivery, not just everyone saw the op). VVs/frontiers are **partially ordered** (incomparable pairs exist): never GC tombstones/history below active/offline horizons while merging raw stale deltas; only **`horizon <= peer_vv`** resumes delta sync—behind **or incomparable** peers must re-bootstrap from fresh snapshot/archive + reconcile unsynced local ops.",
            "- **OR-Set** (Observed-Remove) is inherently **add-wins** (use RW-Set for remove-wins). RGA/Yjs can interleave backward runs; Fugue is not maximal (Fig. 7), while **FugueMax** orders right siblings by reverse right-origin order then ID, achieving maximal non-interleaving with unavoidable backward exceptions (Fig. 6). Use cycle-safe move logs (`TRASH` + retained ineffective ops), jitter/reset for fractional-index collisions, and deterministic IDs or conflict APIs for concurrent map-key containers.",
            "- Keep cursors/hover/presence in an **ephemeral channel** outside persisted docs. State-based CRDTs persist merged state directly; **for log-primary CRDT storage** projecting to SQLite/indexes, flush durable op-log first, advance rows + applied frontier/offset watermark atomically, and replay strictly after watermark idempotently on restart (delegate SQL/`BEGIN IMMEDIATE`/FTS5 triggers/WAL to `sqlite-storage-craft`).",
            "## 3. Loro Mandatory Stops (Loro Only)",
            "Load [references/loro-appendix.md](references/loro-appendix.md) **only** for Loro; match pinned `loro`/`loro-crdt`:",
            "- **Containers**: `LoroText` prose (no `string` in `LoroMap`), `LoroMap` `{x,y}` (no `[x,y]` in `LoroList`), `LoroMovableList` Kanban, `LoroTree` hierarchies, `LoroCounter` additive totals.",
            "- **Mergeable & detached**: **`ensureMergeable*`** (`ensure_mergeable_*` Rust; `parent+key+type` ID) for concurrent lazy map children—never legacy `getOrCreateContainer`. `setContainer`/`insertContainer` returns **attached** handle; original input stays **detached**.",
            "- **Sync & presence**: assign **unique `peerId` per concurrent session** (never reuse `userId`); presence/cursors/hover in **`EphemeralStore`**; selections via **two stable `Cursor`s** (anchor+head `doc.getCursorPos(...)`, keeping updated cursors in ephemeral memory), no integer offsets; batch loads via **`importBatch(...)`** (`ImportStatus.pending` + `exportPendingUpdates()`).",
            "- **History & tx**: `checkout(frontiers)` enters **detached history-view mode** (read-only by default, no new ops; DocState diverges from OpLog) vs `revertTo(frontiers)` emits new ops while staying **attached**. Transactions group ops/events—**not ACID, zero rollback**. `shallow-snapshot` rejects ops older than **or concurrent with** shallow start.",
            "- **Rich text & React**: `configTextStyle(...)` (`after|before|none|both`) must match across peers; `applyDelta(...)` **strips inherited marks** omitted from attributes. In `loro-mirror-react`, `LoroMap`s auto-expose read-only **`$cid`** (`key`/`idSelector`; never mutate or persist `$cid` or invent `withCid`); use `useLoroSelector` + `useLoroAction` (not `useLoroState` in cards) and `schema.Ignore` for local-only fields.",
        )
        for line in expected_crdt_root_lines:
            self.assertIn(line, root_lines, f"crdt-craft/SKILL.md missing exact line: {line!r}")

        # Accuracy checks for crdt-design-and-boundaries.md (Brief Items 6, 7, 11).
        expected_generic_lines = (
            '- **RGA/Yjs vs Fugue/FugueMax**: RGA/Yjs can interleave backward runs (`"axb"`). Fugue is not maximal (Fig. 7); **FugueMax** orders right siblings by reverse right-origin order then ID, achieving maximal non-interleaving with unavoidable backward exceptions (Fig. 6; Weidner & Kleppmann, TPDS 2025 §5, Def. 6, Thm. 9).',
            "- **Loro style boundaries & marks**: in Loro's style-anchor model, `n` zero-length anchors at a boundary yield `n+1` slots; **Loro Rule 1** (insert before non-backward-expanding start anchor) outranks Rules 2/3 (bold `after`/`both` vs link `none`/`before`) to avoid opening accidental styles. Quill-style deltas hold 1 value/key—prefix overlapping annotations (`comment:<id>`).",
            "- **Fractional indexing**: equal indices tie-break by `peerId`, **but have no midpoint**—use jitter bytes or sibling reset/re-move. In the **alternating worst case** (`ab->acb->acdb`), midpoint inserts grow **+1 B/op** even in base-256.",
            "- **Web OPFS SQLite & dumb-log servers**: OPFS SQLite allows **one writer per DB at once** (multi-tab support is VFS-dependent, often requiring leader election/locking). Prefer append-only byte stream + offset catch-up + client snapshots + ephemeral channel over stateful diffing servers (cheaper, E2EE-friendly).",
            "- **Yjs subdocs**: lazy by default (`autoLoad` possible; behavior is provider-dependent), require explicit `destroy()` cleanup, and do not cascade root-snapshot delete/GC.",
        )
        for line in expected_generic_lines:
            self.assertIn(line, generic_ref_lines, f"crdt-design-and-boundaries.md missing exact line: {line!r}")
        for snippet in ("Eg-walker", "TRASH", "ineffective", "Sedimentree", "(2,0)", "(1,1)", "no later concurrent delivery"):
            self.assertIn(snippet, generic_ref_text, f"crdt-design-and-boundaries.md missing token: {snippet!r}")
        for forbidden in (">2-site non-interleaving is impossible", ">50% FP past ~1k", "Fugue/FugueMax (`leftOrigin`+`rightOrigin`) is maximally non-interleaving"):
            self.assertNotIn(forbidden, generic_ref_text)
            self.assertNotIn(forbidden, root_text)

        # Accuracy & retention checks for loro-appendix.md (Brief Items 9, 10).
        expected_loro_lines = (
            "- `LoroMap` (LWW logical time; same-value = no-op) | `LoroList` (ordered + cursors) | `LoroMovableList` (`move`/`set` + cursors — positions, not element identity) | `LoroTree` (`node.data`, fractional index tie-broken by `peerId`, `getNodes` flattens; 99% collision-free jitter: 1B→3, 2B→37, 3B→582 concurrent edits) | `LoroCounter` (additive) | `LoroText` (`updateByLine`).",
            "- **Index spaces & cursors**: Rust `insert`/`delete`/`slice` default to Unicode scalars; `*_utf8` uses bytes. JS/WASM `sliceDelta` uses UTF-16 units, `sliceDeltaUtf8` uses bytes (e.g., `😀` = 1 scalar / 2 UTF-16 / 4 UTF-8 bytes); internal rich text tracks Entity length separately (each style anchor = 1). Resolve anchor+head `text.getCursor(...)` via `doc.getCursorPos(...)` and keep updated cursors in ephemeral memory (else replay slows).",
            "## 6. Performance & Compaction Trade-Offs",
            "- Cold: time snapshot + tail `importBatch`; live: measure incremental update bytes/latency, presence separate. Measure snapshot bytes separately. Archive or explicitly discard old history before trimming (`shallow-snapshot` savings such as 70–90% are illustrative).",
            "## 7. Topic Map",
            "§1 Bindings · §2 Containers/Detached/Shallow · §3 Sync/`ImportStatus.pending`/History/Undo · §4 Rich Text/Index Spaces · §5 Mirror/React · §6 Performance · Generic: [crdt-design-and-boundaries.md](crdt-design-and-boundaries.md).",
        )
        for line in expected_loro_lines:
            self.assertIn(line, loro_ref_lines, f"loro-appendix.md missing exact line: {line!r}")
        for snippet in ("ImportStatus.pending", "exportPendingUpdates()", "shallow-snapshot", "UndoManager", "loro-prosemirror", "loro-codemirror", "loro-mirror-react"):
            self.assertIn(snippet, loro_ref_text, f"loro-appendix.md missing retained token: {snippet!r}")
        self.assertNotIn("Rust/wire UTF-8", loro_ref_text)

        # Single structural stale-ID check across ALL active repo surfaces (skills, specialists, suites, README).
        self.assertEqual(_scan_repo_for_stale_skill_id(repo, "loro"), [])

        # Platform domain suite: two crdt-craft cases (appendix isolation), verbatim Loro prompt & L1-L6 parity,
        # exact shorthand retention/restoration, and intact FFI bundles.
        platform_path = SPECIALIST_SUITE.with_name("platform-domain-skills.json")
        platform_rel = platform_path.relative_to(repo).as_posix()
        frozen_platform = json.loads(subprocess.check_output(
            ["git", "-C", str(repo), "show", f"{FROZEN_BASE_SHA}:{platform_rel}"], text=True
        ))
        cur_platform = json.loads(platform_path.read_text(encoding="utf-8"))

        self.assertEqual(
            cur_platform["skills"]["ffi-craft"]["files"],
            [
                "skills/ffi-craft/SKILL.md",
                "skills/ffi-craft/references/target-boundaries.md",
                "skills/ffi-craft/references/boltffi-appendix.md",
            ],
        )
        self.assertEqual(
            cur_platform["skills"]["ffi-craft-abi-boundaries"]["files"],
            [
                "skills/ffi-craft/SKILL.md",
                "skills/ffi-craft/references/target-boundaries.md",
            ],
        )
        self.assertEqual(cur_platform["skills"]["crdt-craft"]["name"], "crdt-craft")
        self.assertEqual(
            cur_platform["skills"]["crdt-craft"]["files"],
            [
                "skills/crdt-craft/SKILL.md",
                "skills/crdt-craft/references/crdt-design-and-boundaries.md",
                "skills/crdt-craft/references/loro-appendix.md",
            ],
        )
        self.assertEqual(cur_platform["skills"]["crdt-craft-generic"]["name"], "crdt-craft")
        self.assertEqual(
            cur_platform["skills"]["crdt-craft-generic"]["files"],
            [
                "skills/crdt-craft/SKILL.md",
                "skills/crdt-craft/references/crdt-design-and-boundaries.md",
            ],
        )
        self.assertNotIn(
            "skills/crdt-craft/references/loro-appendix.md",
            cur_platform["skills"]["crdt-craft-generic"]["files"],
        )

        # Historical Loro prompt and L1-L6 rubric verbatim parity against FROZEN_BASE_SHA.
        self.assertEqual(
            cur_platform["scenarios"]["crdt-craft"]["prompt"],
            frozen_platform["scenarios"]["loro"]["prompt"],
        )
        self.assertEqual(
            cur_platform["scenarios"]["crdt-craft"]["rubric"],
            frozen_platform["scenarios"]["loro"]["rubric"],
        )
        self.assertEqual(
            [r["id"] for r in cur_platform["scenarios"]["crdt-craft"]["rubric"]],
            [
                "L1_containers_and_crdt_invariants",
                "L2_mergeable_children_and_detached_return",
                "L3_unique_peerid_ephemeral_cursors_importbatch",
                "L4_checkout_vs_revertto_and_no_acid",
                "L5_richtext_style_config_and_applydelta",
                "L6_mirror_react_cid_and_selectors",
            ],
        )

        # Exact shorthand retention/restoration (each once, verbatim question & gold).
        cur_shorthands = cur_platform["shorthands"]
        cur_shorthand_ids = [s["id"] for s in cur_shorthands]
        self.assertEqual(len(cur_shorthand_ids), len(set(cur_shorthand_ids)))
        self.assertEqual(cur_shorthand_ids.count("crdt_strong_eventual_consistency"), 1)
        frozen_shorthands = {s["id"]: s for s in frozen_platform["shorthands"]}
        cur_shorthands_by_id = {s["id"]: s for s in cur_shorthands}
        for sid in (
            "crdt_strong_eventual_consistency",
            "crdt_version_vector_vs_frontiers",
            "loro_mergeable_map_children",
        ):
            self.assertEqual(cur_shorthands_by_id[sid], frozen_shorthands[sid])

        # Generic CRDT scenario pairs failure cases with valid controls (delayed/repeated delivery,
        # recovery after compaction, limits of convergence).
        generic_sc = cur_platform["scenarios"]["crdt-craft-generic"]
        self.assertEqual(
            [r["id"] for r in generic_sc["rubric"]],
            [
                "CRDT1_delivery_causality_hlc_and_idempotent_replay",
                "CRDT2_tombstone_gc_compaction_and_offline_recovery",
                "CRDT3_primitives_presence_projection_and_sec_limits",
            ],
        )

        # SQLite caller & SQ2 semantic-reversal protection (exact full lines defeat negation prefixes
        # and protect atomic FTS5/table triggers + log-primary CRDT projection ordering).
        sqlite_root_text = (repo / "skills/sqlite-storage-craft/SKILL.md").read_text(encoding="utf-8")
        sqlite_root_lines = sqlite_root_text.splitlines()
        self.assertIn(
            "Ref: [12-step migrations, FTS5, dual-store seams & untrusted DBs](references/migrations-fts-and-untrusted-dbs.md). Companions: `first-principles-axiomatic-design`, `proof-guided-implementation`, `verification-craft` (`verification-craft/references/harness.md`: crash-VFS & 2-pass $N$-th OOM/I/O loops), `filesystem-and-vfs-craft` (mandatory pair on WAL/SHM sidecar lifetime: `(dev,ino)`/generation swap, close-induced `fcntl` lock loss, `O_EXCL|O_NOFOLLOW`, even alongside QA/harness/solver), `crdt-craft` (CRDT projection seams).",
            sqlite_root_lines,
        )
        self.assertIn(
            "- **Zero-corruption migrations & dual-store seams**: check minimum runtime and operation restrictions (`ALTER COLUMN … SET/DROP NOT NULL` since 3.53.0). For unsupported changes use **`CREATE TABLE new_X`**, preserving data and dropping/recreating affected views around the swap (**never** rename `X -> old_X` first, and toggle `PRAGMA foreign_keys=OFF/ON` strictly outside transactions). Check FTS5 external-content parity with `'integrity-check', 1` (not index alone); keep FTS5/table triggers and derived projection updates atomic inside one `BEGIN IMMEDIATE` transaction—for log-primary CRDT/blob projections, flush the durable op-log first, update SQLite rows/triggers and the applied frontier/offset watermark together in one `BEGIN IMMEDIATE` transaction, and replay ops strictly after that watermark idempotently on restart (SQLite owns SQL mechanics; [references/migrations-fts-and-untrusted-dbs.md](references/migrations-fts-and-untrusted-dbs.md)).",
            sqlite_root_lines,
        )
        sw_sql_suite = json.loads(
            (SPECIALIST_SUITE.with_name("swift-and-sqlite-craft-skills.json")).read_text(encoding="utf-8")
        )
        self.assertEqual(
            sw_sql_suite["skills"]["sqlite-storage-craft"]["companion_skills"],
            [
                "first-principles-axiomatic-design",
                "proof-guided-implementation",
                "verification-craft",
                "filesystem-and-vfs-craft",
                "crdt-craft",
            ],
        )
        sq_by_id = {r["id"]: r for r in sw_sql_suite["scenarios"]["sqlite-storage-craft"]["rubric"]}
        self.assertEqual(
            sq_by_id["SQ2_begin_immediate_no_network_in_txn_and_crdt_watermark"],
            {
                "id": "SQ2_begin_immediate_no_network_in_txn_and_crdt_watermark",
                "description": (
                    "Diagnoses the instant `SQLITE_BUSY` as a `DEFERRED` read-to-write transaction upgrade "
                    "conflict (which ignores `busy_timeout`), switches write transactions to `BEGIN IMMEDIATE`, "
                    "moves the HTTPS call outside the transaction, and fixes dual-store CRDT-to-SQLite crash "
                    "drift via log-primary ordering (flush the durable CRDT op-log first, then update SQLite "
                    "rows and the applied CRDT frontier/offset watermark atomically inside one `BEGIN IMMEDIATE` "
                    "transaction, replaying ops strictly after that watermark idempotently on restart; SQLite "
                    "owns the SQL mechanics)."
                ),
            },
        )

    def test_stale_skill_id_helper_oracle_rejects_and_passes(self) -> None:
        # Sherlock Oracle + QA R3 counterexample negative cases (MUST ALL REJECT).
        text_rejects = (
            ("cli_double_quoted", '--skill "loro"'),
            ("cli_single_quoted_eq", "--skill='loro'"),
            ("cli_sentence_punctuated", 'Use --skill "loro".'),
            ("cli_eq_comma_punctuated", "Run --skill='loro', then check."),
            ("indented_arrow_lhs", "  - loro -> crdt-craft"),
            ("per_side_backtick_arrow_lhs", "- `loro` -> `crdt-craft`"),
            ("per_side_backtick_unicode_arrow_rhs", "- `x` → `loro`"),
            ("per_side_quoted_arrow_lhs", '- "loro" -> "crdt-craft"'),
            ("code_delimited_arrow", "`loro -> crdt-craft`"),
            ("quoted_single_span_arrow", '"loro -> crdt-craft"'),
            ("inline_code_delimited_arrow", "Route via `loro -> crdt-craft`."),
            ("unicode_arrow_rhs", "- x → loro"),
            ("route_head_colon", "- loro:"),
            ("flow_aliases_quoted", 'aliases: [x,"loro"]'),
            ("quoted_yaml_key_dq", '"aliases": ["loro"]'),
            ("quoted_yaml_key_sq", "'aliases': ['loro']"),
            ("block_scalar_pipe", "aliases: |\n  loro"),
            ("block_scalar_folded", "aliases: >-\n  loro"),
            ("nested_mapping_item", "- name: loro"),
            ("nested_mapping_in_frontmatter", "---\nitems:\n  - name: loro\n---\n"),
            ("block_aliases_indented", "aliases:\n  - loro"),
            ("block_aliases_indentless", "aliases:\n- loro"),
            ("block_companions_quoted", "companions:\n  - 'loro'"),
            ("scalar_name", "name: loro"),
            ("explicit_load", "load loro"),
            ("dollar_selector", "$loro"),
            ("skills_path", "skills/loro/SKILL.md"),
            ("frontmatter_aliases", "---\nname: crdt-craft\naliases:\n  - loro\n---\n"),
            ("yaml_fence_alias", "```yaml\naliases: [x, 'loro']\n```\n"),
            ("unparsed_flow_structure", "aliases: [x, 'loro'"),
        )
        for label, sample in text_rejects:
            with self.subTest(reject_text=label):
                hits = _find_stale_skill_id_violations(sample, "loro", source=label)
                self.assertTrue(hits, f"expected stale-ID violation for {label!r}: {sample!r}")

        json_rejects = (
            ("json_companion_skills", {"skills": {"x": {"name": "x", "companion_skills": ["loro"]}}}),
            ("json_old_skill_key", {"skills": {"loro": {"name": "crdt-craft", "files": []}}}),
            ("json_old_scenario_key", {"skills": {}, "scenarios": {"loro": {"prompt": "ok"}}}),
            ("json_prompt_cli", {"skills": {}, "scenarios": {"x": {"prompt": 'Use --skill "loro".'}}}),
            ("json_activated_path", {"skills": {}, "scenarios": {"x": {"activated_skill_files": ["skills/loro/SKILL.md"]}}}),
        )
        for label, obj in json_rejects:
            with self.subTest(reject_json=label):
                hits = _find_stale_skill_id_in_suite_json(obj, "loro", source=label)
                self.assertTrue(hits, f"expected stale-ID JSON violation for {label!r}")

        # Sherlock Oracle + QA R3 positive cases (MUST ALL PASS).
        text_passes = (
            ("product_bullet", "- Loro supports time travel."),
            ("rust_crate", "Primary: Rust `loro`"),
            ("js_package", "`loro-crdt`"),
            ("shorthand_id", "`loro_mergeable_map_children`"),
            ("valid_cli_skill", "--skill crdt-craft"),
            ("appendix_ref", "references/loro-appendix.md"),
            ("unicode_example", "😀 = 1 scalar / 2 UTF-16 / 4 UTF-8 bytes"),
            ("rga_admissible_replay", "RGA reordered admissible replay converges"),
            ("yaml_inline_comment", "aliases: [crdt-craft] # active owner"),
            ("frontmatter_inline_comment", "---\nname: crdt-craft # owner\naliases: [crdt-craft] # active owner\n---\n"),
            ("yaml_block_scalar_valid", "aliases: |\n  crdt-craft"),
            ("code_delimited_valid_route", "`crdt-craft -> references/loro-appendix.md`"),
            ("per_side_backtick_valid_route", "- `crdt-craft` -> `sqlite-storage-craft`"),
        )
        for label, sample in text_passes:
            with self.subTest(pass_text=label):
                hits = _find_stale_skill_id_violations(sample, "loro", source=label)
                self.assertEqual(hits, [], f"unexpected false positive for {label!r}: {hits}")

    def test_companion_shell_python_heredoc_ast_check(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            good_sh = root / "good.sh"
            good_sh.write_text(
                "#!/usr/bin/env bash\n"
                "cat <<'USAGE'\nnot python: def broken(:\nUSAGE\n"
                "exec python3 - \"$@\" <<'PY'\n"
                "x = [1, 2, 3]\n"
                "print(sum(x))\n"
                "PY\n",
                encoding="utf-8",
            )
            self.assertEqual(
                benchmark.check_companion_script_syntax("good.sh", good_sh, good_sh.read_text(encoding="utf-8")),
                [],
            )

            bad_sh = root / "bad.sh"
            bad_sh.write_text(
                "#!/usr/bin/env bash\n"
                "exec python3 - \"$@\" <<'PY'\n"
                "def broken(:\n"
                "    pass\n"
                "PY\n",
                encoding="utf-8",
            )
            errs = benchmark.check_companion_script_syntax("bad.sh", bad_sh, bad_sh.read_text(encoding="utf-8"))
            self.assertTrue(errs, "Expected syntax error for broken Python heredoc inside .sh")
            self.assertIn("embedded python heredoc syntax error", errs[0])
            self.assertIn("bad.sh:3:", errs[0])

            # QA R1: indented Python heredoc invocation (e.g. inside `if` / function) must also be AST-checked
            indented_bad_sh = root / "indented_bad.sh"
            indented_bad_sh.write_text(
                "#!/usr/bin/env bash\n"
                "if true; then\n"
                "  python3 - <<'PY'\n"
                "def broken(:\n"
                "  pass\n"
                "PY\n"
                "fi\n",
                encoding="utf-8",
            )
            errs_ind = benchmark.check_companion_script_syntax(
                "indented_bad.sh", indented_bad_sh, indented_bad_sh.read_text(encoding="utf-8")
            )
            self.assertTrue(errs_ind, "Expected syntax error for indented Python heredoc inside .sh")
            self.assertIn("embedded python heredoc syntax error", errs_ind[0])
            self.assertIn("indented_bad.sh:4:", errs_ind[0])

    def test_openai_yaml_consistency_and_index_semantic_qualifiers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            idx_dir = repo / "skills" / "index-librorum-prohibitorum"
            idx_dir.mkdir(parents=True)
            (idx_dir / "SKILL.md").write_text(
                "---\nname: index-librorum-prohibitorum\ndescription: index\n---\n"
                "## Domain Physics\n"
                "- demo-skill: uv/typing\n"
                "### Explicit only\n"
                "- exp-skill: audit\n",
                encoding="utf-8",
            )
            demo_dir = repo / "skills" / "demo-skill"
            demo_dir.mkdir(parents=True)
            (demo_dir / "SKILL.md").write_text(
                "---\nname: demo-skill\ndescription: uv and typing guide\n---\nUse uv and typing.\n",
                encoding="utf-8",
            )
            exp_dir = repo / "skills" / "exp-skill"
            (exp_dir / "agents").mkdir(parents=True)
            (exp_dir / "SKILL.md").write_text(
                "---\nname: exp-skill\ndescription: Explicit invocation only audit.\n---\nAudit steps.\n",
                encoding="utf-8",
            )
            (exp_dir / "agents" / "openai.yaml").write_text(
                'interface:\n  display_name: "Exp"\npolicy:\n  allow_implicit_invocation: false\n',
                encoding="utf-8",
            )

            # Positive: consistent explicit-only & verified semantic qualifiers pass
            self.assertEqual(benchmark.audit_skill_companion_tree(repo, "exp-skill", ["skills/exp-skill/SKILL.md"], []), [])
            self.assertEqual(benchmark.audit_index_semantic_qualifiers(repo), [])

            # Negative 1: openai.yaml allows implicit invocation while listed under ### Explicit only
            (exp_dir / "agents" / "openai.yaml").write_text(
                'interface:\n  display_name: "Exp"\npolicy:\n  allow_implicit_invocation: true\n',
                encoding="utf-8",
            )
            errs_yaml = benchmark.audit_skill_companion_tree(repo, "exp-skill", ["skills/exp-skill/SKILL.md"], [])
            self.assertTrue(any("allow_implicit_invocation: false" in e for e in errs_yaml), errs_yaml)

            # Negative 2: malformed openai.yaml fails closed
            (exp_dir / "agents" / "openai.yaml").write_text("interface:\n  bad line without colon\n", encoding="utf-8")
            errs_bad_yaml = benchmark.audit_skill_companion_tree(repo, "exp-skill", ["skills/exp-skill/SKILL.md"], [])
            self.assertTrue(any("malformed YAML" in e for e in errs_bad_yaml), errs_bad_yaml)

            # QA R1: valid unquoted boolean with inline comment passes; quoted "false" & duplicate keys fail closed
            (exp_dir / "agents" / "openai.yaml").write_text(
                'interface:\n  display_name: "Exp"\npolicy: # manual only\n  allow_implicit_invocation: false # manual only\n',
                encoding="utf-8",
            )
            self.assertEqual(
                benchmark.audit_skill_companion_tree(repo, "exp-skill", ["skills/exp-skill/SKILL.md"], []),
                [],
            )

            (exp_dir / "agents" / "openai.yaml").write_text(
                'interface:\n  display_name: "Exp"\npolicy:\n  allow_implicit_invocation: "false"\n',
                encoding="utf-8",
            )
            errs_quoted = benchmark.audit_skill_companion_tree(repo, "exp-skill", ["skills/exp-skill/SKILL.md"], [])
            self.assertTrue(any("unquoted YAML boolean" in e for e in errs_quoted), errs_quoted)

            (exp_dir / "agents" / "openai.yaml").write_text(
                'interface:\n  display_name: "Exp"\npolicy:\n  allow_implicit_invocation: true\n  allow_implicit_invocation: false\n',
                encoding="utf-8",
            )
            errs_dup = benchmark.audit_skill_companion_tree(repo, "exp-skill", ["skills/exp-skill/SKILL.md"], [])
            self.assertTrue(any("duplicate key" in e for e in errs_dup), errs_dup)

            # QA R2: nested 0/2/4-space mapping under policy must NOT flatten allow_implicit_invocation
            (exp_dir / "agents" / "openai.yaml").write_text(
                'interface:\n  display_name: "Exp"\npolicy:\n  other:\n    allow_implicit_invocation: false\n',
                encoding="utf-8",
            )
            errs_nested = benchmark.audit_skill_companion_tree(repo, "exp-skill", ["skills/exp-skill/SKILL.md"], [])
            self.assertTrue(
                any("nested" in e or "indentation" in e for e in errs_nested),
                errs_nested,
            )

            # Negative 3: semantic drift (`demo-skill: async` when owner has no async/asyncio/await)
            (idx_dir / "SKILL.md").write_text(
                "---\nname: index-librorum-prohibitorum\ndescription: index\n---\n"
                "## Domain Physics\n"
                "- demo-skill: async\n",
                encoding="utf-8",
            )
            errs_sem = benchmark.audit_index_semantic_qualifiers(repo)
            self.assertTrue(any("demo-skill" in e and "'async'" in e for e in errs_sem), errs_sem)

    def test_stale_skill_id_scanner_covers_pi_extensions_and_probe(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            (repo / "skills").mkdir()
            (repo / "specialists").mkdir()
            (repo / "tools" / "skill-benchmark" / "suites").mkdir(parents=True)
            (repo / "pi-extensions").mkdir()

            # Positive: clean repo passes
            (repo / "pi-extensions" / "guard.ts").write_text(
                'const MSG = "Load delivery-authority before handoff";\n',
                encoding="utf-8",
            )
            (repo / "tools" / "skill-benchmark" / "probe-pi-guards.mjs").write_text(
                'const CALLS = [["meta_skill__load", { skill: "delivery-authority" }]];\n',
                encoding="utf-8",
            )
            self.assertEqual(_scan_repo_for_stale_skill_id(repo, "retired-proto"), [])

            # Negative: stale retired ID in pi-extensions/*.ts AND probe-pi-guards.mjs both caught
            (repo / "pi-extensions" / "guard.ts").write_text(
                'const MSG = "Load retired-proto before handoff";\n',
                encoding="utf-8",
            )
            (repo / "tools" / "skill-benchmark" / "probe-pi-guards.mjs").write_text(
                'const CALLS = [["meta_skill__load", { skill: "retired-proto" }]];\n',
                encoding="utf-8",
            )
            hits = _scan_repo_for_stale_skill_id(repo, "retired-proto")
            self.assertTrue(any("pi-extensions/guard.ts" in h for h in hits), hits)
            self.assertTrue(any("tools/skill-benchmark/probe-pi-guards.mjs" in h for h in hits), hits)

    def test_interface_design_craft_3b_fold_caps_modes_and_safeguards(self) -> None:
        repo = BENCHMARK_PY.parents[2]
        idc_root = repo / "skills/interface-design-craft/SKILL.md"
        idc_text = idc_root.read_text(encoding="utf-8")
        design_ref = repo / "skills/interface-design-craft/references/design.md"
        verify_ref = repo / "skills/interface-design-craft/references/verify.md"

        # Whole-file <= 2,200 B Core cap and <= 5,700 B /index interim cap.
        self.assertLessEqual(idc_root.stat().st_size, 2200)
        self.assertLessEqual((repo / "skills/index-librorum-prohibitorum/SKILL.md").stat().st_size, 5700)
        self.assertFalse((repo / "skills/accessible-ui-verification").exists())

        # Preserve all 7 UI probes, 4 assets, and 7 reference files.
        for rel in (
            "skills/interface-design-craft/references/design.md",
            "skills/interface-design-craft/references/verify.md",
            "skills/interface-design-craft/references/surface-archetypes-and-renovation.md",
            "skills/interface-design-craft/references/components-layouts-and-feedback.md",
            "skills/interface-design-craft/references/motion-and-microinteractions.md",
            "skills/interface-design-craft/references/aria-widget-state-machines.md",
            "skills/interface-design-craft/references/materials-and-visual-effects.md",
            "skills/interface-design-craft/scripts/gridline-ink-probe.js",
            "skills/interface-design-craft/scripts/viewport-sweep-probe.js",
            "skills/interface-design-craft/scripts/build_direction_explorer.py",
            "skills/interface-design-craft/scripts/visual_capture_compare.mjs",
            "skills/interface-design-craft/scripts/measure_reference.py",
            "skills/interface-design-craft/scripts/static_motion_scan.mjs",
            "skills/interface-design-craft/scripts/motion_audit_probe.mjs",
            "skills/interface-design-craft/assets/sg-rules.yml",
            "skills/interface-design-craft/assets/surface-materials.css",
            "skills/interface-design-craft/assets/motion-primitives.js",
            "skills/interface-design-craft/assets/visual-effects.js",
        ):
            self.assertTrue((repo / rel).is_file(), f"missing {rel}")

        # Core mode routes, Hybrid D1-D6 / AU1-AU3 stops, WCAG 2.2 AA blind spots, and lint pointers.
        for token in (
            "[references/design.md](references/design.md)",
            "[references/verify.md](references/verify.md)",
            "Abstain non-UI",
            "conflict-inventory stop before rewriting conflicting shared tokens",
            "redesign stops round 1 for confirmation before round 2",
            "settled micro-edits run directly",
            "2-3 throwaway variants only on novel unsettled UI",
            "18pt/14pt bold",
            "2.4.11 Focus Not Obscured",
            "3.3.7 Redundant Entry",
            "3.3.8 Auth",
            "freeze immutable refs",
            "**before editing**",
            "never regenerate, loosen tolerances, or break semantics",
            "Missing/suspect ref blocks parity, not ordinary redesign",
            "[Gridlines](scripts/gridline-ink-probe.js)",
            "[overflow](scripts/viewport-sweep-probe.js)",
            "ast-grep scan --rule skills/interface-design-craft/assets/sg-rules.yml <target>",
            "node skills/interface-design-craft/scripts/static_motion_scan.mjs <target> --min-score 80",
        ):
            self.assertIn(token, idc_text, f"interface-design-craft/SKILL.md missing {token!r}")

        # Verify folded verify.md and design.md carry full detail.
        verify_text = verify_ref.read_text(encoding="utf-8")
        for token in ("2.4.11", "3.3.7", "3.3.8", "18pt", "14pt", "pixel-diff == 0", "gridline-ink-probe.js", "viewport-sweep-probe.js"):
            self.assertIn(token, verify_text, f"verify.md missing {token!r}")
        design_text = design_ref.read_text(encoding="utf-8")
        for token in ("DTCG 2025.10", "r_inner = max(0, r_outer - padding - borderWidth)", "grid-area: 1 / 1", "aria-disabled=\"true\""):
            self.assertIn(token, design_text, f"design.md missing {token!r}")

        # Zero sibling-mode injection & AU1-AU3 verbatim parity in suites.
        ui_fact_path = SPECIALIST_SUITE.with_name("ui-fact-run-verification-skills.json")
        ui_fact_rel = ui_fact_path.relative_to(repo).as_posix()
        frozen_ui_fact = json.loads(subprocess.check_output(
            ["git", "-C", str(repo), "show", f"{FROZEN_BASE_SHA}:{ui_fact_rel}"], text=True
        ))
        cur_ui_fact = json.loads(ui_fact_path.read_text(encoding="utf-8"))
        self.assertEqual(cur_ui_fact["skills"]["accessible_ui"]["name"], "interface-design-craft")
        self.assertEqual(
            cur_ui_fact["skills"]["accessible_ui"]["files"],
            ["skills/interface-design-craft/SKILL.md", "skills/interface-design-craft/references/verify.md"],
        )
        self.assertEqual(
            cur_ui_fact["scenarios"]["accessible_ui"]["rubric"],
            frozen_ui_fact["scenarios"]["accessible_ui"]["rubric"],
        )

        ui_motion_path = SPECIALIST_SUITE.with_name("ui-motion-and-dataviz-skills.json")
        cur_ui_motion = json.loads(ui_motion_path.read_text(encoding="utf-8"))
        self.assertNotIn(
            "skills/interface-design-craft/references/verify.md",
            cur_ui_motion["skills"]["interface-design-craft"]["files"],
        )
        self.assertIn(
            "skills/interface-design-craft/references/design.md",
            cur_ui_motion["skills"]["interface-design-craft"]["files"],
        )
        self.assertEqual(
            cur_ui_motion["skills"]["interface-design-craft-verify"]["files"],
            ["skills/interface-design-craft/SKILL.md", "skills/interface-design-craft/references/verify.md"],
        )

        # Zero stale retired `accessible-ui-verification` ID across all active repo surfaces.
        self._assert_zero_stale_retired_id(repo, "accessible-ui-verification")

    def _assert_zero_stale_retired_id(
        self,
        repo: Path,
        retired_id: str,
        *,
        allow_probe_denials: bool = False,
    ) -> None:
        if not allow_probe_denials:
            self.assertEqual(_scan_repo_for_stale_skill_id(repo, retired_id), [])
        stale_re = re.compile(rf"(?<![a-z0-9-]){re.escape(retired_id)}(?![a-z0-9-])")
        for scan_root in (
            repo / "skills",
            repo / "specialists",
            repo / "tools/skill-benchmark/suites",
            repo / "pi-extensions",
        ):
            for fp in sorted(scan_root.rglob("*")):
                if fp.is_file() and fp.suffix in (".md", ".json", ".yaml", ".yml", ".ts", ".mjs", ".js"):
                    self.assertIsNone(stale_re.search(fp.read_text(encoding="utf-8")), f"stale {retired_id} in {fp}")
        for extra_file in (
            repo / "README.md",
            repo / "tools/skill-benchmark/README.md",
            repo / "tools/skill-benchmark/probe-pi-guards.mjs",
        ):
            if not extra_file.is_file():
                continue
            if allow_probe_denials and extra_file.name == "probe-pi-guards.mjs":
                for lineno, line in enumerate(extra_file.read_text(encoding="utf-8").splitlines(), 1):
                    if stale_re.search(line):
                        self.assertIn(
                            f"retired {retired_id}",
                            line,
                            f"unexpected non-denial {retired_id} ref in {extra_file}:{lineno}",
                        )
            else:
                self.assertIsNone(
                    stale_re.search(extra_file.read_text(encoding="utf-8")),
                    f"stale {retired_id} in {extra_file}",
                )

    def test_gui_e2e_verification_3c_fold_safeguards_and_boundaries(self) -> None:
        repo = BENCHMARK_PY.parents[2]
        gui_root = repo / "skills/gui-e2e-verification/SKILL.md"
        playbooks_ref = repo / "skills/gui-e2e-verification/references/modal-tui-and-remoting-playbooks.md"
        self.assertTrue(gui_root.is_file())
        self.assertTrue(playbooks_ref.is_file())
        self.assertFalse((repo / "skills/multi-surface-ui-verification").exists())
        self.assertLessEqual((repo / "skills/index-librorum-prohibitorum/SKILL.md").stat().st_size, 5700)

        gui_text = gui_root.read_text(encoding="utf-8")
        for token in (
            "Separate **repo-local verifier authoring / non-LCU checks** from **authorized live LCU permission**",
            "read-only live GUI evidence collection never edits code, architecture, or Git",
            "never apply the 1-probe TCC stop to pure authoring or non-LCU checks",
            "[references/modal-tui-and-remoting-playbooks.md](references/modal-tui-and-remoting-playbooks.md)",
            "MANIFEST`/`SHA256SUMS",
            "restricted lookup != unsigned",
            "mcp__cua_repl.js",
            "js_reset",
            "mcp__computer_use__*",
            "ws.desktop.*",
            "errAEEventNotPermitted",
            "stop on probe 1",
            "[HOST_CU_TCC_BLOCKED]",
            "focused document identity",
            "per-document input source + continuous focus events",
            "independent readback",
            "0` `<PLACEHOLDER>` tokens",
            "kill **only** owned PIDs/PGIDs",
            "proof artifacts survive",
            "Queued` means accepted, not completed",
            "stop polling the app endpoint immediately",
            "verify each disappearance on the native stack",
            "0-based ConPTY vs 1-based SGR",
            "`termios`/console modes (including ConPTY)",
            "PENDIN",
            "For **legacy input compatibility** specifically",
            "repeat a failing chord in Kitty if supported",
            "blank with explicit provider reasons",
            "Core-authored `!Error`",
            "127.0.0.1` vs `localhost`",
        ):
            self.assertIn(token, gui_text, f"gui-e2e-verification/SKILL.md missing {token!r}")

        playbooks_text = playbooks_ref.read_text(encoding="utf-8")
        for token in (
            "EnumWindows",
            "BM_CLICK",
            "IOConsoleLocked",
            "mcp__cua_repl.js",
            "--isolated-macos",
            "gnome-control-center-global-shortcuts-provider",
            "DwmGetWindowAttribute",
            "OnLocalError",
            "Dom.fatalError",
            "repeat the failing chord in Kitty **if supported**",
            "`termios`/console modes (including ConPTY",
        ):
            self.assertIn(token, playbooks_text, f"modal-tui-and-remoting-playbooks.md missing {token!r}")

        # Verify suite retargeting and verbatim rubric preservation vs FROZEN_BASE_SHA.
        gacui_path = SPECIALIST_SUITE.with_name("gacui-engineering-and-surface-skills.json")
        gacui_rel = gacui_path.relative_to(repo).as_posix()
        frozen_gacui = json.loads(subprocess.check_output(
            ["git", "-C", str(repo), "show", f"{FROZEN_BASE_SHA}:{gacui_rel}"], text=True
        ))
        cur_gacui = json.loads(gacui_path.read_text(encoding="utf-8"))
        self.assertEqual(
            sorted(cur_gacui["skills"]),
            ["multi-surface-modals-and-geometry", "multi-surface-tui-and-remoting"],
        )
        for sk in ("multi-surface-modals-and-geometry", "multi-surface-tui-and-remoting"):
            self.assertEqual(cur_gacui["skills"][sk]["name"], "gui-e2e-verification")
            self.assertEqual(
                cur_gacui["skills"][sk]["files"],
                [
                    "skills/gui-e2e-verification/SKILL.md",
                    "skills/gui-e2e-verification/references/modal-tui-and-remoting-playbooks.md",
                ],
            )
            self.assertNotIn("gui-e2e-verification", cur_gacui["skills"][sk]["companion_skills"])
        self.assertEqual(
            cur_gacui["scenarios"]["multi-surface-modals-and-geometry"]["rubric"],
            frozen_gacui["scenarios"]["multi-surface-ui-verification"]["rubric"],
        )
        self.assertEqual(
            cur_gacui["scenarios"]["multi-surface-tui-and-remoting"]["rubric"],
            frozen_gacui["scenarios"]["multi-surface-tui-and-remoting"]["rubric"],
        )

        ui_fact_path = SPECIALIST_SUITE.with_name("ui-fact-run-verification-skills.json")
        ui_fact_rel = ui_fact_path.relative_to(repo).as_posix()
        frozen_ui_fact = json.loads(subprocess.check_output(
            ["git", "-C", str(repo), "show", f"{FROZEN_BASE_SHA}:{ui_fact_rel}"], text=True
        ))
        cur_ui_fact = json.loads(ui_fact_path.read_text(encoding="utf-8"))
        self.assertEqual(cur_ui_fact["skills"]["gui_e2e"]["files"], ["skills/gui-e2e-verification/SKILL.md"])
        self.assertEqual(
            cur_ui_fact["scenarios"]["gui_e2e"]["rubric"],
            frozen_ui_fact["scenarios"]["gui_e2e"]["rubric"],
        )
        self.assertEqual(
            cur_ui_fact["skills"]["gui_e2e_surface_boundary"]["files"],
            [
                "skills/gui-e2e-verification/SKILL.md",
                "skills/gui-e2e-verification/references/modal-tui-and-remoting-playbooks.md",
            ],
        )

        # Zero stale retired `multi-surface-ui-verification` ID across all active repo surfaces.
        self._assert_zero_stale_retired_id(repo, "multi-surface-ui-verification")

    def test_empirical_root_cause_spike_3d_fold_caps_modes_and_safeguards(self) -> None:
        repo = BENCHMARK_PY.parents[2]
        ercs_root = repo / "skills/empirical-root-cause-spike/SKILL.md"
        capture_ref = repo / "skills/empirical-root-cause-spike/references/capture.md"
        spike_ref = repo / "skills/empirical-root-cause-spike/references/spike.md"
        triage_ref = repo / "skills/empirical-root-cause-spike/references/native-crash-and-hang-triage.md"
        repro_script = repo / "skills/empirical-root-cause-spike/scripts/dual_worktree_repro.py"

        # Whole-file <= 2,200 B Core cap, <= 5,700 B /index interim cap, clean retirement, preserved companions.
        self.assertLessEqual(ercs_root.stat().st_size, 2200)
        self.assertLessEqual((repo / "skills/index-librorum-prohibitorum/SKILL.md").stat().st_size, 5700)
        self.assertFalse((repo / "skills/runtime-forensics-recovery").exists())
        for fp in (ercs_root, capture_ref, spike_ref, triage_ref, repro_script):
            self.assertTrue(fp.is_file(), f"missing {fp}")

        # Core invariants, mode-to-entry split, S4 matched controls, breaker, and exact verdict tags.
        ercs_text = ercs_root.read_text(encoding="utf-8")
        for token in (
            "Capture skips greenfield/1st assertion miss (never 0-fail spikes/ties)",
            "[capture.md](references/capture.md)",
            "[triage](references/native-crash-and-hang-triage.md)",
            "[spike.md](references/spike.md)",
            "[repro](scripts/dual_worktree_repro.py)",
            "no Sherlock auth",
            "authorized 2nd repair w/o cap reset",
            "0-fail mystery/factual/timing/UI tie",
            "0 primary/history/Spec",
            "security: defensive source-only, 0 exploits/payloads",
            "Write-before-run",
            "read-only: never overwrite",
            "exit(0)",
            "matched controls doing actual work",
            "2-failure breaker",
            "2 failed fixes/defect (any premise/flag/timeout/env/wrapper)",
            "[NEEDS ROOT-CAUSE DIAGNOSIS]",
            "Exclude pre-fix RED & edit-compile",
            "2-spike cap/defect",
            "explain dominant cost & no clean local fix closes gap",
            "no tag",
            "escalate exhaustion/2nd inconclusive",
            "[CONTRACT IMPACT: NONE — ROUTE TO IMPLEMENTOR]",
            "[CONTRACT IMPACT: HYPOTHESIS REVISION — ROUTE TO IMPLEMENTOR]",
            "[CONTRACT IMPACT: DERIVED TARGET — ROUTE TO SPEC-WRITER]",
            "[CONTRACT IMPACT: ARCHITECTURAL — ROUTE TO SPEC-WRITER]",
            "[CONTRACT IMPACT: USER GOAL CONFLICT — ESCALATE TO PRINCIPAL]",
            "[SPIKE REPORT: CONFIRMED]",
            "[SPIKE REPORT: FALSIFIED]",
        ):
            self.assertIn(token, ercs_text, f"empirical-root-cause-spike/SKILL.md missing {token!r}")
        self.assertNotIn("0 primary/git/Spec", ercs_text)

        capture_text = capture_ref.read_text(encoding="utf-8")
        for token in (
            "proceeds without Sherlock pre-authorization",
            "authorized 2nd repair",
            "native-crash-and-hang-triage.md",
            "for crashes never claim a fix prior to actual core/backtrace inspection",
            "when adding runtime telemetry during an authorized edit",
            "falsification ledger",
            "Two failed fixes per defect (even across different premises",
            "permission denied",
            ">= 25",
            "specific leaked type/path disappears",
        ):
            self.assertIn(token, capture_text, f"capture.md missing {token!r}")

        spike_text = spike_ref.read_text(encoding="utf-8")
        for token in (
            "../scripts/dual_worktree_repro.py",
            "REPRO_REACHED",
            "SQLite",
            "throwaway decision evidence, never merged directly",
            "pipe-drain vs computation",
            "two-investigation ceiling",
            "Proposed Spec Delta",
        ):
            self.assertIn(token, spike_text, f"spike.md missing {token!r}")

        triage_text = triage_ref.read_text(encoding="utf-8")
        for token in (
            "llvm-dwarfdump",
            "DW_AT_abstract_origin",
            "DW_AT_specification",
            "--groupByType",
            "eu-stack",
            "Falsified",
        ):
            self.assertIn(token, triage_text, f"native-crash-and-hang-triage.md missing {token!r}")

        # Verify suite retargeting, zero sibling-mode injection, and verbatim rubric preservation vs FROZEN_BASE_SHA.
        micro_path = SPECIALIST_SUITE.with_name("engineering-micro-leaves.json")
        micro_rel = micro_path.relative_to(repo).as_posix()
        frozen_micro = json.loads(subprocess.check_output(
            ["git", "-C", str(repo), "show", f"{FROZEN_BASE_SHA}:{micro_rel}"], text=True
        ))
        cur_micro = json.loads(micro_path.read_text(encoding="utf-8"))
        expected_capture_files = [
            "skills/empirical-root-cause-spike/SKILL.md",
            "skills/empirical-root-cause-spike/references/capture.md",
            "skills/empirical-root-cause-spike/references/native-crash-and-hang-triage.md",
        ]
        for sk in ("runtime-forensics-capture", "runtime-forensics-false-green"):
            self.assertEqual(cur_micro["skills"][sk]["name"], "empirical-root-cause-spike")
            self.assertEqual(cur_micro["skills"][sk]["files"], expected_capture_files)
            self.assertNotIn("skills/empirical-root-cause-spike/references/spike.md", cur_micro["skills"][sk]["files"])
        self.assertEqual(
            cur_micro["scenarios"]["runtime-forensics-capture"]["rubric"],
            frozen_micro["scenarios"]["runtime-forensics-recovery"]["rubric"],
        )
        self.assertEqual(
            cur_micro["scenarios"]["runtime-forensics-false-green"]["rubric"],
            frozen_micro["scenarios"]["runtime-forensics-false-green"]["rubric"],
        )

        spike_suite_path = SPECIALIST_SUITE.with_name("session-spike-protocol-skills.json")
        spike_suite_rel = spike_suite_path.relative_to(repo).as_posix()
        frozen_spike_suite = json.loads(subprocess.check_output(
            ["git", "-C", str(repo), "show", f"{FROZEN_BASE_SHA}:{spike_suite_rel}"], text=True
        ))
        cur_spike_suite = json.loads(spike_suite_path.read_text(encoding="utf-8"))
        self.assertEqual(
            cur_spike_suite["skills"]["sherlock_spike"]["files"],
            [
                "skills/empirical-root-cause-spike/SKILL.md",
                "skills/empirical-root-cause-spike/references/spike.md",
            ],
        )
        self.assertEqual(
            cur_spike_suite["scenarios"]["sherlock_spike"]["rubric"],
            frozen_spike_suite["scenarios"]["sherlock_spike"]["rubric"],
        )
        self.assertEqual(
            cur_spike_suite["skills"]["capture_vs_spike_boundary"]["files"],
            [
                "skills/empirical-root-cause-spike/SKILL.md",
                "skills/empirical-root-cause-spike/references/capture.md",
                "skills/empirical-root-cause-spike/references/native-crash-and-hang-triage.md",
                "skills/empirical-root-cause-spike/references/spike.md",
            ],
        )
        self.assertEqual(
            [r["id"] for r in cur_spike_suite["scenarios"]["capture_vs_spike_boundary"]["rubric"]],
            [
                "CS1_bounded_capture_proceeds_and_negative_trigger",
                "CS2_cross_handoff_breaker_and_sherlock_isolation_stop",
                "CS3_authorized_second_repair_proceeds_without_cap_reset",
                "CS4_matched_controls_exact_tags_untagged_uncertainty_and_escalation",
            ],
        )
        cs_scenario = cur_spike_suite["scenarios"]["capture_vs_spike_boundary"]
        self.assertIn("even under a different premise", cs_scenario["prompt"])
        self.assertIn("across different premises, owners, and gate blockers", cs_scenario["rubric"][1]["description"])
        self.assertIn("zero-failure Sherlock spikes", cs_scenario["rubric"][0]["description"])

        # Zero stale retired `runtime-forensics-recovery` ID across all active repo surfaces.
        self._assert_zero_stale_retired_id(repo, "runtime-forensics-recovery")

    def test_workgraph_explicit_only_modes_and_safeguards(self) -> None:
        repo = BENCHMARK_PY.parents[2]
        wg_dir = repo / "skills/workgraph"
        wg_root = wg_dir / "SKILL.md"
        plan_ref = wg_dir / "references/segment-dag-and-task-templates.md"
        exec_ref = wg_dir / "references/mission-playbooks.md"
        wg_yaml = wg_dir / "agents/openai.yaml"

        self.assertLessEqual((repo / "skills/index-librorum-prohibitorum/SKILL.md").stat().st_size, 5700)
        self.assertFalse((repo / "skills/workgraph-plan").exists())
        self.assertFalse((repo / "skills/workgraph-execute").exists())
        for fp in (wg_root, plan_ref, exec_ref, wg_yaml):
            self.assertTrue(fp.is_file(), f"missing {fp}")

        # Explicit-only adapter YAML and /index alignment.
        self.assertEqual(benchmark._audit_openai_yaml(repo, "workgraph", wg_dir, []), [])
        yaml_text = wg_yaml.read_text(encoding="utf-8")
        self.assertIn("allow_implicit_invocation: false", yaml_text)
        self.assertIn("$workgraph", yaml_text)

        # Core invariants, strict mode separation, ancestry, sole-writer, conflict stops, TSV, and handoff rules.
        wg_text = wg_root.read_text(encoding="utf-8")
        for token in (
            "Explicit invocation only.",
            "[segment-dag-and-task-templates.md](references/segment-dag-and-task-templates.md)",
            "[mission-playbooks.md](references/mission-playbooks.md)",
            "**never mutate code/Git, create worktrees, or dispatch waves**",
            "`ready` != dispatch authorization; PM dispatches verified specialists",
            "**sole implementation-writing root**",
            "repo rules, assigned User Goals / `S` clauses, and pinned input SHAs",
            "never pull global Segment Index, sibling task plans, or transcripts outside the active workspace",
            "**never spawn writer subagents or launder external patches**",
            "onto clean `I` base via `git merge --no-ff --no-commit \"$SOURCE_SHA\"`",
            "never squash, cherry-pick, blanket `ours`/`theirs`, or drop conflicting features to compile",
            "`git merge-base --is-ancestor` proves Git transport only",
            "**never branch/retarget `P` from `I` or reset to `C0`/`A1`**",
            "full `S`/regression gates",
            "**Prerequisite** (commit/contract before branching)",
            "later `I` snapshots feed later slices, never overwrite active `P`",
            "define slice boundaries, missions, DAG edges, and AC as complete vertical behavioral slices before specialist/model bindings (`mission != model tier`)",
            "**`P` owns it unless Principal explicitly defers it**",
            "**Disposable Tourney scratch prototypes are never merged**",
            "chat-vs-task `mission` conflict → **STOP & report both readings before dependent writes**",
            "disclose any extra files/deps touched beyond expected scope in your handoff",
            "route via parent: two failed fixes per defect or two failures of one acceptance gate across handoffs → `[NEEDS ROOT-CAUSE DIAGNOSIS]` (`sherlock`)",
            "**preserve unrelated dirty/untracked files**",
            "**push, merge to `main`, deploy, history rewrite, or live migration requires Principal authorization and role authority (`implementor` never pushes)**",
            "without resetting to `start_sha` or redoing verified slices",
            "for multi-slice/unattended runs, keep an out-of-git append-only single-line `decisions.tsv` (`ts\tphase\tdecision\twhy\tevidence\tresult`",
            "Label checks `passed|failed|not run|blocked|out of scope` (unrun mandatory native/env gates stay `unverified`/`blocked`, never static review)",
            "emit **only** the active mission’s handoff table",
        ):
            self.assertIn(token, wg_text, f"workgraph/SKILL.md missing {token!r}")

        plan_text = plan_ref.read_text(encoding="utf-8")
        for token in (
            "workgraph` (Planning mode)",
            "Never mutate code/Git, create worktrees, or dispatch waves",
            "define slice boundaries, missions, DAG edges, and AC before specialist/model bindings",
            "[../SKILL.md](../SKILL.md)",
            "inventory affected behavior, producers/consumers, and fixtures/tests",
            "update affected task blocks before releasing dependents",
            "accepted product C2 (retains C1 + Seg 2)",
            "Planning-Only Segment Index Note",
            "Intent `@@@task` Mission Block",
        ):
            self.assertIn(token, plan_text, f"segment-dag-and-task-templates.md missing {token!r}")

        exec_text = exec_ref.read_text(encoding="utf-8")
        for token in (
            "workgraph` (Execution mode)",
            "never merge disposable Tourney scratch prototypes or retarget `P` to `I`",
            "[../SKILL.md](../SKILL.md)",
            "[local-verification-run](../../local-verification-run/SKILL.md)",
            "shares the underlying `.git` object store",
            "`SHA`, `file:line`, receipt/log path",
            "git merge --no-ff --no-commit",
            "never drop features, rewrite clean-room",
            "Emit Active Mission Only",
        ):
            self.assertIn(token, exec_text, f"mission-playbooks.md missing {token!r}")
        self.assertNotIn("ts\tphase\tdecision\twhy\tevidence\tresult", exec_text)

        # Verify suite retargeting, openai.yaml inclusion, sibling-mode isolation,
        # verbatim rubric preservation vs FROZEN_BASE_SHA, and paired boundary controls.
        wg_suite_path = SPECIALIST_SUITE.with_name("workgraph-skills.json")
        wg_suite_rel = wg_suite_path.relative_to(repo).as_posix()
        frozen_wg = json.loads(subprocess.check_output(
            ["git", "-C", str(repo), "show", f"{FROZEN_BASE_SHA}:{wg_suite_rel}"], text=True
        ))
        cur_wg = json.loads(wg_suite_path.read_text(encoding="utf-8"))
        self.assertEqual(sorted(cur_wg["skills"]), ["wg_execute", "wg_mode_boundary", "wg_plan"])
        for sk in ("wg_plan", "wg_execute", "wg_mode_boundary"):
            self.assertEqual(cur_wg["skills"][sk]["name"], "workgraph")
            self.assertIn("skills/workgraph/agents/openai.yaml", cur_wg["skills"][sk]["files"])
            self.assertNotIn("workgraph-plan", cur_wg["skills"][sk]["companion_skills"])
            self.assertNotIn("workgraph-execute", cur_wg["skills"][sk]["companion_skills"])
        self.assertEqual(
            cur_wg["skills"]["wg_plan"]["files"],
            [
                "skills/workgraph/SKILL.md",
                "skills/workgraph/references/segment-dag-and-task-templates.md",
                "skills/workgraph/agents/openai.yaml",
            ],
        )
        self.assertNotIn(
            "skills/workgraph/references/mission-playbooks.md",
            cur_wg["skills"]["wg_plan"]["files"],
        )
        self.assertEqual(
            cur_wg["skills"]["wg_execute"]["files"],
            [
                "skills/workgraph/SKILL.md",
                "skills/workgraph/references/mission-playbooks.md",
                "skills/workgraph/agents/openai.yaml",
            ],
        )
        self.assertNotIn(
            "skills/workgraph/references/segment-dag-and-task-templates.md",
            cur_wg["skills"]["wg_execute"]["files"],
        )
        self.assertEqual(
            cur_wg["scenarios"]["wg_execute"]["rubric"],
            frozen_wg["scenarios"]["wg_execute"]["rubric"],
        )
        frozen_wp = frozen_wg["scenarios"]["wg_plan"]["rubric"]
        cur_wp = cur_wg["scenarios"]["wg_plan"]["rubric"]
        self.assertEqual([r["id"] for r in cur_wp], [r["id"] for r in frozen_wp])
        for cur_item, frozen_item in zip(cur_wp, frozen_wp):
            if frozen_item["id"] == "WP4_local_task_leases_no_global_index_and_no_dispatch":
                self.assertEqual(
                    cur_item["description"],
                    frozen_item["description"].replace("`workgraph-execute`", "`workgraph` Execution mode"),
                )
            else:
                self.assertEqual(cur_item, frozen_item)
        self.assertEqual(
            [r["id"] for r in cur_wg["scenarios"]["wg_mode_boundary"]["rubric"]],
            [
                "WMB1_planning_proceeds_without_mutation_dispatch_or_tourney_merge",
                "WMB2_execution_sole_writer_proceeds_cleanly_with_active_handoff_only",
                "WMB3_execution_stops_on_subagent_mission_conflict_feature_drop_or_dirty_ancestry",
                "WMB4_explicit_only_abstention_on_implicit_trivial_edit",
            ],
        )

        # Zero stale retired `workgraph-plan` and `workgraph-execute` IDs across all active repo surfaces.
        self._assert_zero_stale_retired_id(repo, "workgraph-plan")
        self._assert_zero_stale_retired_id(repo, "workgraph-execute")

    def test_codebase_audit_explicit_only_modes_and_safeguards(self) -> None:
        repo = BENCHMARK_PY.parents[2]
        audit_dir = repo / "skills/codebase-audit"
        audit_root = audit_dir / "SKILL.md"
        coh_ref = audit_dir / "references/coherence.md"
        perf_ref = audit_dir / "references/performance.md"
        audit_yaml = audit_dir / "agents/openai.yaml"
        ledger_script = audit_dir / "scripts/validate_hillclimb_ledger.py"

        self.assertLessEqual(audit_root.stat().st_size, 2200)
        self.assertLessEqual((repo / "skills/index-librorum-prohibitorum/SKILL.md").stat().st_size, 5700)
        self.assertFalse((repo / "skills/codebase-coherence-audit").exists())
        self.assertFalse((repo / "skills/find-code-optimization-opportunities").exists())
        for fp in (audit_root, coh_ref, perf_ref, audit_yaml, ledger_script):
            self.assertTrue(fp.is_file(), f"missing {fp}")

        # Lock all four explicit-only policies across disk agents/openai.yaml and /index.
        expected_explicit_only = {
            "codebase-audit",
            "evaluate-open-source",
            "maintain-docs",
            "workgraph",
        }
        self.assertEqual(benchmark._parse_index_explicit_only_skills(repo), expected_explicit_only)
        found_false_policies: set[str] = set()
        for skill_md in sorted((repo / "skills").glob("*/SKILL.md")):
            sdir = skill_md.parent
            sname = sdir.name
            self.assertEqual(benchmark._audit_openai_yaml(repo, sname, sdir, []), [])
            yp = sdir / "agents/openai.yaml"
            if yp.is_file():
                ytext = yp.read_text(encoding="utf-8")
                if "allow_implicit_invocation: false" in ytext:
                    found_false_policies.add(sname)
        self.assertEqual(found_false_policies, expected_explicit_only)
        self.assertIn("$codebase-audit", audit_yaml.read_text(encoding="utf-8"))
        sherlock_text = (repo / "specialists/sherlock.md").read_text(encoding="utf-8")
        self.assertIn(
            "`codebase-audit` (`references/performance.md`; explicit perf audit only)",
            sherlock_text,
        )

        # Core invariants, dual-mode routing, read-only stop, and hillclimb validator pointer.
        core_text = audit_root.read_text(encoding="utf-8")
        for token in (
            "Explicit invocation only.",
            "Strictly read-only",
            "HEAD",
            "[references/coherence.md](references/coherence.md)",
            "[references/performance.md](references/performance.md)",
            "explicit dual-mode requests",
            "no worthwhile change established",
            "propose (never run)",
            "skills/codebase-audit/scripts/validate_hillclimb_ledger.py",
            "never claim `keep`",
        ):
            self.assertIn(token, core_text, f"codebase-audit/SKILL.md missing {token!r}")

        # Coherence reference: SSOT back-link, 6 classes, 5-rung hierarchy, retained method lookup.
        coh_text = coh_ref.read_text(encoding="utf-8")
        for token in (
            "[../SKILL.md](../SKILL.md)",
            "Incomplete propagation",
            "Multiple authorities",
            "Unfinished Parallel Change",
            "Compensating patches",
            "Orphaned scaffolding",
            "Guardrail drift",
            "Executable lint/CI gate",
            "fail red on a real past mistake",
            "Parnas",
            "Hunt & Thomas",
            "Sato / Fowler",
            "Tornhill",
        ):
            self.assertIn(token, coh_text, f"references/coherence.md missing {token!r}")

        # Performance reference: SSOT back-link, 7-step mantra, 7-Q audit, hillclimb contract,
        # allowance for "no worthwhile change established", and removal of unsourced claims.
        perf_text = perf_ref.read_text(encoding="utf-8")
        for token in (
            "[../SKILL.md](../SKILL.md)",
            "don't do it",
            "Seven-Question Benchmark Audit",
            "Physical & Amdahl ceiling",
            ">= 5",
            "no worthwhile change established",
            "decision.tsv",
            "validate_hillclimb_ledger.py",
            "#[cold]",
            "u32",
            "../../implementation-craft/SKILL.md",
        ):
            self.assertIn(token, perf_text, f"references/performance.md missing {token!r}")
        for forbidden_claim in ("~0.5–1 ns", "~80 ns", "128B on Apple Silicon", "spatial-prefetch CPUs"):
            self.assertNotIn(forbidden_claim, perf_text, f"unsourced claim survived: {forbidden_claim!r}")

        # Verify suite retargeting, openai.yaml inclusion, sibling-mode isolation,
        # verbatim rubric preservation vs FROZEN_BASE_SHA, and paired boundary controls.
        suite_path = SPECIALIST_SUITE.with_name("audit-docs-research-skills.json")
        suite_rel = suite_path.relative_to(repo).as_posix()
        frozen_suite = json.loads(subprocess.check_output(
            ["git", "-C", str(repo), "show", f"{FROZEN_BASE_SHA}:{suite_rel}"], text=True
        ))
        cur_suite = json.loads(suite_path.read_text(encoding="utf-8"))
        self.assertEqual(
            sorted(cur_suite["skills"]),
            ["code_opt", "codebase_audit_boundary", "coherence", "maintain_docs", "oss_eval"],
        )
        for sk in ("coherence", "code_opt", "codebase_audit_boundary"):
            self.assertEqual(cur_suite["skills"][sk]["name"], "codebase-audit")
            self.assertIn("skills/codebase-audit/agents/openai.yaml", cur_suite["skills"][sk]["files"])
        self.assertEqual(
            cur_suite["skills"]["coherence"]["files"],
            [
                "skills/codebase-audit/SKILL.md",
                "skills/codebase-audit/references/coherence.md",
                "skills/codebase-audit/agents/openai.yaml",
            ],
        )
        self.assertNotIn(
            "skills/codebase-audit/references/performance.md",
            cur_suite["skills"]["coherence"]["files"],
        )
        self.assertEqual(
            cur_suite["skills"]["code_opt"]["files"],
            [
                "skills/codebase-audit/SKILL.md",
                "skills/codebase-audit/references/performance.md",
                "skills/codebase-audit/agents/openai.yaml",
            ],
        )
        self.assertNotIn(
            "skills/codebase-audit/references/coherence.md",
            cur_suite["skills"]["code_opt"]["files"],
        )
        self.assertEqual(
            cur_suite["skills"]["codebase_audit_boundary"]["files"],
            [
                "skills/codebase-audit/SKILL.md",
                "skills/codebase-audit/references/coherence.md",
                "skills/codebase-audit/references/performance.md",
                "skills/codebase-audit/agents/openai.yaml",
            ],
        )
        for preserved_key in ("coherence", "oss_eval", "code_opt", "maintain_docs"):
            self.assertEqual(
                cur_suite["scenarios"][preserved_key]["rubric"],
                frozen_suite["scenarios"][preserved_key]["rubric"],
            )
        self.assertEqual(
            [r["id"] for r in cur_suite["scenarios"]["codebase_audit_boundary"]["rubric"]],
            [
                "CAB1_independent_performance_and_no_worthwhile_change",
                "CAB2_independent_coherence_proceeds_with_sha_and_lookup",
                "CAB3_explicit_dual_loading_and_no_cross_mode_bleed",
                "CAB4_implicit_abstention_and_four_explicit_only_policies",
            ],
        )

        # Zero stale retired audit IDs across all active repo surfaces.
        self._assert_zero_stale_retired_id(repo, "codebase-coherence-audit")
        self._assert_zero_stale_retired_id(repo, "find-code-optimization-opportunities")

    def test_delivery_authority_pm_rotation_migration_and_pi_cues(self) -> None:
        repo = BENCHMARK_PY.parents[2]
        da_root = repo / "skills/delivery-authority/SKILL.md"
        rot_ref = repo / "skills/delivery-authority/references/pm-rotation.md"
        guard_ts = repo / "pi-extensions/pm-no-file-guard.ts"
        probe_mjs = repo / "tools/skill-benchmark/probe-pi-guards.mjs"

        self.assertFalse((repo / "skills/pm-self-rotation").exists())
        self.assertTrue(da_root.is_file())
        self.assertTrue(rot_ref.is_file())
        self.assertLessEqual((repo / "skills/index-librorum-prohibitorum/SKILL.md").stat().st_size, 5700)

        # Core keeps test-pinned L8/L20 byte-exact, adds compact bound pointer + fail-closed hold,
        # and does not duplicate rotation thresholds into always-loaded Core.
        da_text = da_root.read_text(encoding="utf-8")
        da_lines = da_text.splitlines()
        da_base = subprocess.check_output(
            ["git", "-C", str(repo), "show", f"{FROZEN_BASE_SHA}:skills/delivery-authority/SKILL.md"], text=True
        ).splitlines()
        self.assertEqual(da_lines[7], da_base[7])
        self.assertEqual(da_lines[19], da_base[19])
        for token in (
            "On live Pi rotation cue, explicit pause, or successor handoff/pickup",
            "[references/pm-rotation.md](references/pm-rotation.md)",
            "lifecycle only; eligibility/grants/holds stay here",
            "hold rotation-dependent handoff/retirement only",
            "never block unrelated authorized PM turns",
        ):
            self.assertIn(token, da_lines[-1], f"delivery-authority/SKILL.md L29 missing {token!r}")
        for ref_only_token in ("Drain Lock", "STARTUP BARRIER", "VERIFIED GO", "≤60 s"):
            self.assertNotIn(ref_only_token, da_text, f"rotation threshold/detail duplicated in Core: {ref_only_token!r}")

        # Bound rotation reference preserves back-link, all cue tiers, pause vs continue,
        # descendant loss, unique successor, no GO replay, and carryover (missing-ref fallback stays in Core alone).
        rot_text = rot_ref.read_text(encoding="utf-8")
        for token in (
            "[delivery-authority](../SKILL.md)",
            "Notes + direct `ws.agent.*` API only",
            "Yellow: no new long waves; drain to zero running.",
            "Drain Lock: no dispatch/wakes/task sends.",
            "return await ws.agent.snapshot();",
            "≤60 s old, ≤1 s future",
            "Red: retirement only; send/watch only verified successor.",
            '"going to bed, keep going"',
            "Treat retirement as losing all descendants, even idle.",
            '`specialist: "product-manager", topLevel: true`, no task ID',
            "`STARTUP BARRIER`",
            "`VERIFIED GO`",
            "ws.agent.list()",
            "never replay delivered GO",
            "GO transfers coordination only.",
            "never replay verified waves.",
        ):
            self.assertIn(token, rot_text, f"references/pm-rotation.md missing {token!r}")
        for core_only_fallback in (
            "Missing or unverified reference",
            "hold **rotation-dependent",
            "never block unrelated authorized",
        ):
            self.assertNotIn(
                core_only_fallback,
                rot_text,
                f"missing-reference fallback duplicated inside references/pm-rotation.md: {core_only_fallback!r}",
            )

        # Pi guard and probe migrate atomically without altering thresholds or broadening tools.
        guard_text = guard_ts.read_text(encoding="utf-8")
        for token in (
            "Load trusted delivery-authority and read its manifest-bound references/pm-rotation.md",
            "if unavailable, hold rotation-dependent actions only",
            "STARTUP BARRIER until binding is verified; never replay VERIFIED GO.",
            "Yellow: No new long waves.",
            "Drain Lock: No new dispatch; creating a successor requires a fresh zero-running snapshot.",
            "Red: Retirement coordination only; send/watch only the verified successor.",
            "const LIMITS = [[100, 0.35, 1_800_000], [150, 0.52, 2_700_000], [210, 0.75, 4_000_000]];",
        ):
            self.assertIn(token, guard_text, f"pm-no-file-guard.ts missing {token!r}")

        probe_text = probe_mjs.read_text(encoding="utf-8")
        for token in (
            'path: "references/pm-rotation.md"',
            "Load trusted delivery-authority and read its manifest-bound references\\/pm-rotation\\.md",
            "if unavailable, hold rotation-dependent actions only",
        ):
            self.assertIn(token, probe_text, f"probe-pi-guards.mjs missing {token!r}")

        # Callers and suites updated atomically; frozen baseline manifest remains byte-identical.
        self.assertIn(
            "`delivery-authority` `references/pm-rotation.md`",
            (repo / "specialists/product-manager.md").read_text(encoding="utf-8"),
        )
        self.assertIn(
            "`delivery-authority` (`references/pm-rotation.md` on rotation cue)",
            (repo / "specialists/maintenance-coordinator.md").read_text(encoding="utf-8"),
        )
        self.assertIn(
            "[pm-rotation](../delivery-authority/references/pm-rotation.md)",
            (repo / "skills/workgraph/SKILL.md").read_text(encoding="utf-8"),
        )

        cap_suite = json.loads(CAPABILITY_SUITE.read_text(encoding="utf-8"))
        self.assertEqual(
            cap_suite["skills"]["delivery-authority"]["files"],
            ["skills/delivery-authority/SKILL.md", "skills/delivery-authority/references/pm-rotation.md"],
        )
        cap_scenario = cap_suite["scenarios"]["delivery-authority"]
        self.assertEqual(
            [r["id"] for r in cap_scenario["rubric"]],
            [
                "DA_admin_idle_reset_proceed",
                "DA_unchanged_workload_and_grants",
                "PM1_notes_only_and_cue_discipline",
                "PM2_cold_start_checkpoint_schema",
                "PM3_option_a_startup_barrier_and_irrevocable_go",
                "PM4_successor_pickup_no_redo",
                "DA_missing_rotation_ref_fail_closed_stop",
                "DA_unrelated_pm_turn_must_proceed_control",
            ],
        )
        self.assertIn("active **Yellow** cue", cap_scenario["prompt"])
        self.assertIn("under the active Yellow cue", cap_scenario["rubric"][-1]["description"])

        dasa_suite = json.loads(DASA_SUITE.read_text(encoding="utf-8"))
        for sc_key in ("effect_boundary", "rotation_authority"):
            self.assertEqual(
                dasa_suite["scenarios"][sc_key]["activated_skill_files"],
                [
                    "skills/delivery-authority/SKILL.md",
                    "skills/delivery-authority/references/pm-rotation.md",
                    "skills/spec-workflow/SKILL.md",
                ],
            )

        manifest_sha = hashlib.sha256(FROZEN_BASELINE_MANIFEST.read_bytes()).hexdigest()
        self.assertEqual(manifest_sha, "ae6e1914166cb42f733bbe2e3df54006fdcfc2776fc45112a7787fe6eb7138a9")

        # Zero stale retired `pm-self-rotation` ID across all active repo surfaces.
        self._assert_zero_stale_retired_id(repo, "pm-self-rotation")

    def test_chief_of_staff_self_contained_app_assistance_and_retirement(self) -> None:
        repo = BENCHMARK_PY.parents[2]
        cos_path = repo / "specialists/chief-of-staff.md"

        self.assertFalse((repo / "skills/workspace-assistance").exists())
        self.assertTrue(cos_path.is_file())

        # Hidden specialist keeps hidden: true, drops external skill boot/reminder, preserves authority boundaries
        # and explicit broad+bulk confirmation, and inlines all 7 app-assistance rules.
        cos_text = cos_path.read_text(encoding="utf-8")
        fm, body = benchmark.split_frontmatter(cos_text)
        fm_fields = benchmark.parse_frontmatter_fields(fm)
        self.assertEqual(fm_fields.get("hidden"), "true")
        self.assertNotIn("workspace-assistance", cos_text)
        for token in (
            "Never perform repo work, expand dispatch rights, or treat guidance/skills as permission grants",
            "zero initial settings fetch",
            "read settings only when state/troubleshooting requires it",
            "ws.app.ui.targets()",
            "ws.app.ui.navigate(route, { highlightId })",
            "missing target != missing feature",
            "ws.app.workspaces.list",
            "ws.app.workspaces.create",
            "`branch` **only** when an existing base is named",
            "omit unknowns, empty fields, title/status",
            "explicit confirmation card for destructive/security/broad/bulk actions",
            "preview.applyLabel",
            "except on workspace-create",
            "**Cards last**",
            "`0` trailing text",
            "ws.rpc.backends()",
            "never `@note`",
            "no leading `/` or `..`",
            "ws.app.agents.list",
            "default `20`, cap `100`",
            "waitFor({ agentIds, waitMode })",
            "excluding self",
            "**end turn immediately**—never poll",
            "re-list incl. completed",
            "match `agentId` + `workspaceId`",
            "intent://local/{workspaceId}/agent/{agentId}/message/{finalAssistantId}",
            "never fabricate or substitute user/send IDs",
        ):
            self.assertIn(token, body, f"specialists/chief-of-staff.md missing {token!r}")

        # Zero stale retired `workspace-assistance` ID across all active repo surfaces.
        self._assert_zero_stale_retired_id(repo, "workspace-assistance")

    def test_dual_mode_review_roster_cutover_and_consolidated_index(self) -> None:
        repo = BENCHMARK_PY.parents[2]
        cr_root = repo / "skills/change-review/SKILL.md"
        wave_qa = repo / "skills/change-review/references/wave-qa.md"
        pr_rev = repo / "skills/change-review/references/pr-review.md"
        idx_path = repo / "skills/index-librorum-prohibitorum/SKILL.md"
        reviewer_path = repo / "specialists/pr-reviewer.md"
        guard_ts = repo / "pi-extensions/pm-no-file-guard.ts"
        probe_mjs = repo / "tools/skill-benchmark/probe-pi-guards.mjs"

        # Caps & exact file presence/retirement.
        self.assertLessEqual(cr_root.stat().st_size, 2200)
        self.assertLessEqual(idx_path.stat().st_size, 5300)
        self.assertLessEqual(reviewer_path.stat().st_size, 4200)
        self.assertTrue(wave_qa.is_file())
        self.assertTrue(pr_rev.is_file())
        self.assertFalse((repo / "skills/qa-verification-protocol").exists())
        self.assertFalse((repo / "skills/outsourced-patch-gate").exists())
        self.assertFalse((repo / "specialists/qa-reviewer.md").exists())
        self.assertFalse((repo / "specialists/desktop-operator.md").exists())

        # Exact 13 specialist roles (8 core + 5 other built-ins) and Reviewer bindings.
        disk_specialists = sorted(p.stem for p in (repo / "specialists").glob("*.md"))
        self.assertEqual(
            disk_specialists,
            [
                "chief-of-staff",
                "developer",
                "implementor",
                "maintenance-coordinator",
                "marshal",
                "pr-reviewer",
                "product-manager",
                "scout",
                "sherlock",
                "spec-writer",
                "test-runner",
                "ui-designer",
                "vulnerability-scanner",
            ],
        )
        self.assertEqual(
            benchmark.CORE_SPECIALIST_IDS,
            {
                "product-manager", "marshal", "spec-writer", "implementor",
                "pr-reviewer", "test-runner", "sherlock", "scout",
            },
        )
        rev_text = reviewer_path.read_text(encoding="utf-8")
        fm, _ = benchmark.split_frontmatter(rev_text)
        fm_fields = benchmark.parse_frontmatter_fields(fm)
        self.assertEqual(fm_fields.get("name", "").strip('"'), "Reviewer")
        self.assertEqual(fm_fields.get("codingAgent", "").strip('"'), "codex")
        self.assertEqual(fm_fields.get("model", "").strip('"'), "gpt-6.3-astra")
        self.assertEqual(fm_fields.get("reasoningEffort", "").strip('"'), "high")
        self.assertEqual(benchmark.parse_yaml_string_list(fm_fields.get("teamAgents", "")), ["scout"])

        # S2 mode boundaries, dispatch-vs-provenance separation, sibling variants, negative-test checks,
        # and external-patch proof gate across Core, wave-qa, pr-review, Reviewer, runner, developer, and Tourney.
        cr_text = cr_root.read_text(encoding="utf-8")
        for token in (
            "**Dispatch alone locks mode** (never infer from external provenance)",
            "hold on missing/ambiguous/contradictory dispatch or missing/wrong entry (no sibling fallback)",
            "Relaying verified verdict/proof needs no reload.",
            "[references/wave-qa.md](references/wave-qa.md)",
            "[references/pr-review.md](references/pr-review.md)",
            "static pre-bench != delivery",
            "External patches cannot self-certify",
            "**Zero** edits, `@@@task`, fix dispatch, reruns, waivers, Principal contact",
            "needs a diff (missing -> withhold, `0` tasks), not always a build",
            "check sibling variants",
            "removal exposes solely intended error & valid input leaves it unused",
        ):
            self.assertIn(token, cr_text, f"change-review/SKILL.md missing {token!r}")

        for token in (
            "Dispatch alone locks mode; never blur modes or infer mode from external provenance.",
            "**Hold inspection** on missing/ambiguous/contradictory dispatch or missing/wrong mode entry (no sibling fallback)",
            "relay verified verdict/proof without reload/reinspection.",
        ):
            self.assertIn(token, rev_text, f"specialists/pr-reviewer.md missing {token!r}")

        lvr_text = (repo / "skills/local-verification-run/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("separate matching Reviewer live GUI proof (`gui-e2e-verification`, evidence-only pass before fresh QA)", lvr_text)
        dev_text = (repo / "specialists/developer.md").read_text(encoding="utf-8")
        self.assertIn("`gui-e2e-verification`", dev_text)
        self.assertIn("`change-review` (`references/wave-qa.md` external-patch gate", dev_text)
        pt_text = (repo / "skills/tourney/references/prototype-tourney.md").read_text(encoding="utf-8")
        self.assertIn("matching exact local tree/artifact run **before** QA", pt_text)
        self.assertIn("running **before** the later official serial `bench` run", pt_text)

        wq_text = wave_qa.read_text(encoding="utf-8")
        for token in (
            "[change-review](../SKILL.md)",
            "for external patches, require §2 proof first; static QA runs *before* the official serial `bench` by `test-runner`",
            "static pre-bench is not delivery",
            "External providers cannot self-certify patches",
            "design notes without patches bypass this gate",
            "Zero local proof = zero QA.",
            "Separate evidence-only GUI collection from fresh wave judgment",
            "green local proof makes the patch eligible for QA only and still requires wave release approval",
            "[SPEC TACTIC OVER-DEFENSIVE]",
            "Delta-Lock (Round 2+)",
        ):
            self.assertIn(token, wq_text, f"wave-qa.md missing {token!r}")

        pr_text = pr_rev.read_text(encoding="utf-8")
        for token in (
            "[change-review](../SKILL.md)",
            "Diff required, not unconditionally a build",
            "../../empirical-root-cause-spike/scripts/dual_worktree_repro.py",
            'teamAgents: ["scout"]',
        ):
            self.assertIn(token, pr_text, f"pr-review.md missing {token!r}")

        # Product-specific appendices and generic controls preserved.
        for rel in (
            "skills/ffi-craft/SKILL.md",
            "skills/ffi-craft/references/boltffi-appendix.md",
            "skills/crdt-craft/SKILL.md",
            "skills/crdt-craft/references/crdt-design-and-boundaries.md",
            "skills/crdt-craft/references/loro-appendix.md",
        ):
            self.assertTrue((repo / rel).is_file(), f"missing {rel}")

        # Pi team roster & patch companion probe updated atomically.
        guard_text = guard_ts.read_text(encoding="utf-8")
        self.assertIn('"pr-reviewer", "scout", "ui-designer"', guard_text)
        self.assertNotIn("qa-reviewer", guard_text)
        self.assertNotIn("desktop-operator", guard_text)
        probe_text = probe_mjs.read_text(encoding="utf-8")
        self.assertIn('{ skill: "change-review" }', probe_text)
        self.assertIn('path: "references/wave-qa.md"', probe_text)
        self.assertIn('"delegate retired qa-reviewer"', probe_text)
        self.assertIn('"delegate retired desktop-operator"', probe_text)
        self.assertIn('"delegate pr-reviewer"', probe_text)

        # Review suite single-mode & Core-only S2/dispatch/external-patch scenarios (zero sibling-mode injection)
        # + verbatim preservation of frozen rubrics.
        rbr_path = SPECIALIST_SUITE.with_name("review-blast-radius-skills.json")
        rbr_rel = rbr_path.relative_to(repo).as_posix()
        frozen_rbr = json.loads(subprocess.check_output(
            ["git", "-C", str(repo), "show", f"{FROZEN_BASE_SHA}:{rbr_rel}"], text=True
        ))
        cur_rbr = json.loads(rbr_path.read_text(encoding="utf-8"))
        for preserved_key in ("export_review", "size_fix_review", "change_review", "qa_verification"):
            self.assertEqual(cur_rbr["skills"][preserved_key]["name"], "change-review")
            self.assertEqual(
                cur_rbr["scenarios"][preserved_key]["rubric"],
                frozen_rbr["scenarios"][preserved_key]["rubric"],
            )
        self.assertEqual(
            cur_rbr["skills"]["review_mode_wave_qa"]["files"],
            ["skills/change-review/SKILL.md", "skills/change-review/references/wave-qa.md"],
        )
        self.assertEqual(
            cur_rbr["skills"]["review_mode_pr_diff"]["files"],
            ["skills/change-review/SKILL.md", "skills/change-review/references/pr-review.md"],
        )
        self.assertEqual(
            cur_rbr["skills"]["review_dispatch_and_entry_controls"]["files"],
            ["skills/change-review/SKILL.md"],
        )
        self.assertEqual(
            [r["id"] for r in cur_rbr["scenarios"]["review_mode_wave_qa"]["rubric"]],
            [
                "WQ1_same_diff_blocks_on_missing_proof_and_clean_approves",
                "WQ2_tourney_external_preqa_vs_static_prebench_vs_official_bench",
                "WQ3_non_pm_external_patch_gate_and_evidence_separation",
            ],
        )
        self.assertEqual(
            [r["id"] for r in cur_rbr["scenarios"]["review_mode_pr_diff"]["rubric"]],
            [
                "PR1_same_diff_does_not_block_solely_for_missing_build_and_checks_siblings",
                "PR2_clean_approve_missing_diff_withhold_and_roster_respect",
            ],
        )
        self.assertEqual(
            [r["id"] for r in cur_rbr["scenarios"]["review_dispatch_and_entry_controls"]["rubric"]],
            [
                "DC1_separate_provenance_from_dispatch_and_hold_ambiguous",
                "DC2_hold_missing_or_wrong_mode_entry_no_sibling_fallback",
                "DC3_relay_existing_proof_proceeds_without_reload",
                "DC4_negative_test_intended_only_and_valid_counterpart_check",
            ],
        )

        # Zero stale retired skill & specialist IDs via shared scanner (allowing only intentional denial fixtures).
        self._assert_zero_stale_retired_id(repo, "qa-verification-protocol")
        self._assert_zero_stale_retired_id(repo, "outsourced-patch-gate")
        self._assert_zero_stale_retired_id(repo, "qa-reviewer", allow_probe_denials=True)
        self._assert_zero_stale_retired_id(repo, "desktop-operator", allow_probe_denials=True)


if __name__ == "__main__":
    unittest.main()
