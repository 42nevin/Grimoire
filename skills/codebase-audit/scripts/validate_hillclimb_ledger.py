#!/usr/bin/env python3
"""Zero-dependency stdlib validator for out-of-tree hillclimb `decision.tsv` ledgers.

Read-only contract verifier (never executes benchmarks, edits files, or installs hooks).
Note: a ledger shape/arithmetic check is NOT proof of causal validity, statistical noise,
or benchmark trustworthiness.

Contract enforced (fail-closed):
  - Pre-header metadata lines (`# key: value`) strictly before the TSV header; duplicate,
    unknown, malformed, or CLI-conflicting metadata keys fail.
  - Required non-empty stop predicate (`# stop_predicate: ...` or `--stop-predicate`).
  - Exact unpadded 9-column tab-separated header (`id..note`) and RFC 4180 multiline-safe TSV rows.
  - Bounded decimal-text -> exact `Fraction` unit-safe arithmetic (no float rounding or
    absolute/relative tolerances on raw deltas or baseline chaining; finite range & nonzero
    underflow guards before expansion; `%` rounding permitted only at displayed precision).
  - Exact baseline chaining (`before == retained`), advancing `retained` ONLY on a valid `keep`.
  - Strict noise floor (`|d| > min_delta`, default 0) and declared direction checks.
  - Strict structured ASCII-digit `tests` grammar (rejects empty clauses, `pass (0/0)`,
    `pass (2 errors)`, and handles arbitrary-length counts without unbounded `int()`).
  - Clause-boundary single-hypothesis & reserved adverse status checks.
  - Whole-note normalized revert attestation grammar on `revert` and `inconclusive` rows.
  - Bound harness hash verification whenever `--harness-file` or `--expected-harness-sha256` is supplied.

Exit codes:
  0 — PASS (ledger satisfies all hillclimb contract invariants)
  1 — FAIL (one or more hillclimb contract violations)
  2 — Missing, unreadable, symlink, or structurally malformed input ledger / invalid CLI arguments
"""

from __future__ import annotations

import argparse
import csv
from decimal import Decimal, DecimalException
from fractions import Fraction
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

EXPECTED_HEADER = (
    "id",
    "hypothesis",
    "change",
    "before",
    "after",
    "delta",
    "tests",
    "verdict",
    "note",
)
ALLOWED_VERDICTS = frozenset({"keep", "revert", "inconclusive"})
ALLOWED_DIRECTIONS = frozenset({"lower-is-better", "higher-is-better"})
ALLOWED_META_KEYS = frozenset(
    {
        "stop_predicate",
        "harness_sha256",
        "direction",
        "iteration_floor",
        "max_attempts",
        "min_delta",
        "target_delta",
    }
)

HEX_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
META_LINE_RE = re.compile(r"^#\s*([a-zA-Z0-9_-]+)\s*[:=]\s*(.*)$")
DECIMAL_TEXT_RE = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$")
POS_INT_TEXT_RE = re.compile(r"^[0-9]+$")

# Bounded finite range matching IEEE-754 finite magnitude while preserving exact Fraction math.
MAX_DECIMAL_TEXT_LEN = 256
MIN_NONZERO_EXP = -300
MAX_FINITE_EXP = 308
MAX_FINITE_FRAC = Fraction(Decimal("1.7976931348623157e308"))

TESTS_STRUCT_RE = re.compile(
    r"^(pass(?:ed)?|green|fail(?:ed|ure)?|red|error|err|timeout|broken|skip(?:ped)?|not[\s_-]?run|unrun)"
    r"(?:\s*\(([^()]*)\))?$",
    re.IGNORECASE,
)
TESTS_PASS_STATUSES = frozenset({"pass", "passed", "green"})
TESTS_RATIO_RE = re.compile(r"^([0-9]+)\s*/\s*([0-9]+)(?:\s+(?:tests?|passed|ok|checks?))?$", re.IGNORECASE)
TESTS_PASS_COUNT_RE = re.compile(r"^([0-9]+)\s+(?:pass(?:ed)?|ok|green)$", re.IGNORECASE)
TESTS_ZERO_FAULT_RE = re.compile(
    r"^([0-9]+)\s+(?:fail(?:ed|ures?)?|errors?|errs?|skipped|timeouts?|broken)$",
    re.IGNORECASE,
)

ACTION_VERB = (
    r"(?:enable|disable|add|remove|delete|replace|switch|change|swap|hoist|inline|outline|"
    r"cache|batch|shard|pack|freeze|rewrite|refactor|tune|update|move|split|merge|"
    r"preallocate|avoid|skip|drop|allocate|convert|eliminate|vectorize|unroll|memoize|"
    r"deduplicate|coalesce|pool|pin|align)"
)

NUMBERED_PAREN_LIST_RE = re.compile(
    r"(?:^|[\s;,])\(\s*1\s*\)\s+\S.*?(?:[\s;,])\(\s*2\s*\)\s+\S",
    re.DOTALL,
)
NUMBERED_RIGHT_PAREN_LIST_RE = re.compile(
    r"(?:^|[\s;,])1\)\s+\S.*?(?:[\s;,])2\)\s+\S",
    re.DOTALL,
)
BATCHED_TWEAKS_RE = re.compile(
    r"\b(?:batch(?:ed|ing)?|bundle[ds]?|stack(?:ed|ing)?)\s+(?:[0-9]+\s+)?(?:tweaks?|changes?|hypotheses|optimizations?|edits?)\b",
    re.IGNORECASE,
)
MULTI_COUNT_TWEAKS_RE = re.compile(
    r"\b(?:[2-9]|[0-9]{2,})\s+(?:tweaks?|changes?|hypotheses|optimizations?|edits?)\b",
    re.IGNORECASE,
)
CHAINED_ALSO_RE = re.compile(r"\b(?:and\s+also|plus\s+also)\b", re.IGNORECASE)
JOINED_ACTION_CLAUSES_RE = re.compile(
    rf"\b{ACTION_VERB}\b[^.;\n]+?\s+(?:and|\+)\s+{ACTION_VERB}\b",
    re.IGNORECASE,
)

# Whole-note normalized revert attestation grammar (strictly anchored; no arbitrary prefix/suffix/conflict).
REVERT_WHOLE_NOTE_RE = re.compile(
    r"^(?:(?:within noise spread|below noise floor);\s+)?"
    r"(?:revert=true|reverted=true|full revert(?: applied)?|reverted(?: cleanly)?|rolled back|"
    r"(?:revert_commit|git_revert)=[0-9a-f]{7,40})$",
    re.IGNORECASE,
)
INCOMPLETE_REVERT_RE = re.compile(
    r"\b(?:partial(?:ly)?\s+revert(?:ed)?|not\s+reverted|not\s+rolled\s+back|unreverted|"
    r"still\s+applied|left\s+dirty|kept\s+(?:anyway|changes?)|skipped\s+revert|"
    r"without\s+revert|revert(?:ed)?\s*=\s*false)\b",
    re.IGNORECASE,
)

# Reserved adverse status & harness-edit checks (evaluated per clause, guarding negations & topic nouns).
HARNESS_EDIT_ACTION_RE = re.compile(
    r"\b(?:mutat(?:ed|ing)|modif(?:ied|ying)|updat(?:ed|ing)|edit(?:ed|ing)|chang(?:ed|ing))"
    r"\s+(?:the\s+)?(?:harness|bench(?:\.[a-zA-Z0-9_]+)?)\b",
    re.IGNORECASE,
)
NEGATION_PREFIX_RE = re.compile(
    r"(?:^|[\s,;:(\[])(?:no|not|never|zero|0|without|non-?|did\s+not|didn't|do\s+not|don't|outside|above|exceeds|beyond)\s*$",
    re.IGNORECASE,
)
KEEP_NOISE_OR_INCONCLUSIVE_RE = re.compile(
    r"\b(?:inconclusive|within\s+noise(?:\s+spread)?|below\s+noise\s+floor|no\s+measurable\s+difference)\b",
    re.IGNORECASE,
)
KEEP_ADVERSE_PERF_RE = re.compile(
    r"\b(slower|regressed|regressions?)\b(?!\s+(?:tests?|suite|checks?|gates?|harness|guards?)\b)",
    re.IGNORECASE,
)
KEEP_REVERT_MARKER_RE = re.compile(
    r"(?:^|[\s,;])(?:revert(?:ed)?=true|full\s+revert(?:\s+applied)?|rolled\s+back|"
    r"(?:revert_commit|git_revert)=[0-9a-f]{7,40}|reverted(?:\s+cleanly)?)(?=$|[\s,;])",
    re.IGNORECASE,
)


class MalformedInputError(Exception):
    """Raised when the ledger file or CLI inputs are missing or structurally malformed."""


class _LineTrackingIter:
    """Line iterator for csv.reader that records exact 1-based starting line numbers."""

    def __init__(self, lines: list[str], start_line: int) -> None:
        self._lines = lines
        self._start_line = start_line
        self._idx = 0

    @property
    def next_line_no(self) -> int:
        return self._start_line + self._idx

    def __iter__(self) -> _LineTrackingIter:
        return self

    def __next__(self) -> str:
        if self._idx >= len(self._lines):
            raise StopIteration
        line = self._lines[self._idx]
        self._idx += 1
        return line


def _norm_ascii_digits(s: str) -> str:
    stripped = s.lstrip("0")
    return stripped if stripped else "0"


def _parse_pos_int_text(raw: str) -> tuple[int | None, str | None]:
    text = raw.strip()
    if not text or not POS_INT_TEXT_RE.match(text):
        return (None, "syntax")
    norm = _norm_ascii_digits(text)
    if norm == "0":
        return (None, "range")
    if len(norm) > 18:
        return (None, "overflow")
    return (int(norm), None)


def _parse_exact_decimal(raw: str) -> tuple[Decimal | None, Fraction | None, str | None]:
    """Parse decimal text into exact (Decimal, Fraction) with bounded range/underflow checks.

    Returns (dec, frac, err_kind) where err_kind is None, 'syntax', or 'overflow'.
    """
    text = raw.strip()
    if not text:
        return (None, None, "syntax")
    if not DECIMAL_TEXT_RE.match(text):
        return (None, None, "syntax")
    if len(text) > MAX_DECIMAL_TEXT_LEN:
        return (None, None, "overflow")
    try:
        dec = Decimal(text)
    except DecimalException:
        return (None, None, "syntax")
    if not dec.is_finite():
        return (None, None, "syntax")
    if dec.is_zero():
        return (Decimal("0"), Fraction(0), None)

    adj = dec.adjusted()
    if adj < MIN_NONZERO_EXP or adj > MAX_FINITE_EXP:
        return (None, None, "overflow")
    try:
        frac = Fraction(dec)
    except (ValueError, OverflowError, DecimalException):
        return (None, None, "overflow")
    if abs(frac) > MAX_FINITE_FRAC:
        return (None, None, "overflow")
    return (dec, frac, None)


def _parse_delta_text(raw: str) -> tuple[Decimal | None, Fraction | None, bool, str | None]:
    """Parse raw numeric or percentage delta text into (dec, frac, is_pct, err_kind)."""
    text = raw.strip()
    if not text:
        return (None, None, False, "syntax")
    is_pct = text.endswith("%")
    num_text = text[:-1] if is_pct else text
    if is_pct and (not num_text or num_text != num_text.strip()):
        return (None, None, True, "syntax")
    dec, frac, err = _parse_exact_decimal(num_text)
    return (dec, frac, is_pct, err)


def _has_top_level_semicolon_clause(text: str) -> bool:
    """Return True iff ';' separates non-empty clauses outside (), [], {} delimiters."""
    depth = 0
    for idx, ch in enumerate(text):
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            if depth > 0:
                depth -= 1
        elif ch == ";" and depth == 0:
            if text[idx + 1 :].strip():
                return True
    return False


def _detect_multi_hypothesis(text: str) -> str | None:
    if _has_top_level_semicolon_clause(text):
        return "semicolon-separated multi-change attempt"
    if NUMBERED_PAREN_LIST_RE.search(text) or NUMBERED_RIGHT_PAREN_LIST_RE.search(text):
        return "numbered multi-change attempt"
    if BATCHED_TWEAKS_RE.search(text):
        return "batched/bundled multi-tweak attempt"
    if MULTI_COUNT_TWEAKS_RE.search(text):
        return "multiple tweaks/hypotheses in one attempt"
    if CHAINED_ALSO_RE.search(text):
        return "chained multi-change attempt"
    if JOINED_ACTION_CLAUSES_RE.search(text):
        return "multiple change actions joined in one attempt"
    return None


def _has_affirmative_harness_edit(text: str) -> bool:
    for clause in re.split(r"[;\n]+", text):
        cl = " ".join(clause.split())
        if not cl:
            continue
        for m in HARNESS_EDIT_ACTION_RE.finditer(cl):
            prefix = cl[: m.start()]
            if not NEGATION_PREFIX_RE.search(prefix):
                return True
    return False


def _keep_note_contradicts(note: str) -> bool:
    for clause in re.split(r"[;\n]+", note):
        cl = " ".join(clause.split())
        if not cl:
            continue
        for m in KEEP_NOISE_OR_INCONCLUSIVE_RE.finditer(cl):
            prefix = cl[: m.start()]
            if not NEGATION_PREFIX_RE.search(prefix):
                return True
        for m in KEEP_ADVERSE_PERF_RE.finditer(cl):
            prefix = cl[: m.start()]
            if not NEGATION_PREFIX_RE.search(prefix):
                return True
        for m in KEEP_REVERT_MARKER_RE.finditer(cl):
            prefix = cl[: m.start()]
            if not NEGATION_PREFIX_RE.search(prefix):
                return True
    return False


def _classify_tests(raw: str) -> tuple[str, str]:
    """Return (state, reason) where state in {'pass', 'fail', 'vacuous', 'invalid', 'empty'}."""
    text = raw.strip()
    if not text:
        return ("empty", "tests column is empty")
    m = TESTS_STRUCT_RE.match(text)
    if not m:
        return ("invalid", f"tests column {raw!r} does not match structured status/count grammar")
    status = m.group(1).lower()
    detail = m.group(2)
    if status not in TESTS_PASS_STATUSES:
        return ("fail", f"non-passing test status {status!r}")
    if detail is None:
        return ("pass", "")
    detail_stripped = detail.strip()
    if not detail_stripped:
        return ("invalid", f"empty parenthesized detail in tests column {raw!r}")

    # Reject empty clauses such as `pass (10 passed,, 0 failed)` or trailing commas.
    raw_clauses = re.split(r"[,;]", detail_stripped)
    clauses: list[str] = []
    for raw_clause in raw_clauses:
        stripped_clause = raw_clause.strip()
        if not stripped_clause:
            return ("invalid", f"empty clause in tests detail {raw!r}")
        clauses.append(stripped_clause)

    for clause in clauses:
        rm = TESTS_RATIO_RE.match(clause)
        if rm:
            num_norm = _norm_ascii_digits(rm.group(1))
            denom_norm = _norm_ascii_digits(rm.group(2))
            if denom_norm == "0":
                return ("vacuous", f"zero total tests executed ({clause!r})")
            if num_norm != denom_norm:
                return ("fail", f"incomplete test ratio ({clause!r})")
            continue
        pm = TESTS_PASS_COUNT_RE.match(clause)
        if pm:
            if _norm_ascii_digits(pm.group(1)) == "0":
                return ("vacuous", f"zero passed tests ({clause!r})")
            continue
        zm = TESTS_ZERO_FAULT_RE.match(clause)
        if zm:
            if _norm_ascii_digits(zm.group(1)) != "0":
                return ("fail", f"non-zero test faults ({clause!r})")
            continue
        return ("invalid", f"unrecognized tests detail clause {clause!r}")

    return ("pass", "")


def _hash_file_sha256(path: Path) -> str:
    if path.is_symlink():
        raise MalformedInputError(f"harness file must not be a symlink: {path}")
    if not path.is_file():
        raise MalformedInputError(f"harness file not found: {path}")
    h = hashlib.sha256()
    try:
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
    except OSError as exc:
        raise MalformedInputError(f"cannot read harness file {path}: {exc}") from exc
    return h.hexdigest().lower()


def _load_tsv(
    path: Path,
) -> tuple[
    dict[str, list[tuple[int, str]]],
    list[tuple[int, str]],
    list[tuple[int, list[str]]],
]:
    if path.is_symlink():
        raise MalformedInputError(f"ledger path must not be a symlink: {path}")
    if not path.is_file():
        raise MalformedInputError(f"ledger file not found: {path}")
    try:
        raw_text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise MalformedInputError(f"cannot read ledger {path}: {exc}") from exc
    if not raw_text.strip():
        raise MalformedInputError(f"ledger file is empty: {path}")

    raw_lines = raw_text.splitlines(keepends=True)
    metadata: dict[str, list[tuple[int, str]]] = {}
    bad_meta_lines: list[tuple[int, str]] = []

    # Phase 1: ONLY contiguous leading `# key: value` lines before the header are metadata.
    table_start_idx = 0
    for idx, raw_line in enumerate(raw_lines):
        line_no = idx + 1
        stripped = raw_line.strip()
        if not stripped:
            table_start_idx = idx + 1
            continue
        if raw_line.startswith("#"):
            m = META_LINE_RE.match(raw_line.rstrip("\r\n"))
            if m:
                key = m.group(1).strip().lower().replace("-", "_")
                metadata.setdefault(key, []).append((line_no, m.group(2).strip()))
            else:
                bad_meta_lines.append((line_no, raw_line.rstrip("\r\n")))
            table_start_idx = idx + 1
            continue
        table_start_idx = idx
        break
    else:
        raise MalformedInputError(f"ledger has no header or data rows: {path}")

    table_lines = raw_lines[table_start_idx:]
    if not table_lines:
        raise MalformedInputError(f"ledger has no header or data rows: {path}")

    # Phase 2: Full RFC 4180 multiline-safe TSV parsing from header through EOF.
    # Lines starting with `#` after the header are NEVER skipped as comments.
    tracker = _LineTrackingIter(table_lines, start_line=table_start_idx + 1)
    reader = csv.reader(tracker, delimiter="\t", strict=True)
    parsed_rows: list[tuple[int, list[str]]] = []
    while True:
        row_start_line = tracker.next_line_no
        try:
            row = next(reader)
        except StopIteration:
            break
        except csv.Error as exc:
            raise MalformedInputError(f"{path}:{row_start_line}: malformed TSV row: {exc}") from exc
        if not row:
            continue
        parsed_rows.append((row_start_line, row))

    if not parsed_rows:
        raise MalformedInputError(f"ledger has no header or data rows: {path}")

    return metadata, bad_meta_lines, parsed_rows


def validate_ledger(
    ledger_path: Path,
    *,
    direction: str | None = None,
    min_delta: str | Decimal | Fraction | int | None = None,
    iteration_floor: int | str | None = None,
    max_attempts: int | str | None = None,
    expected_harness_sha256: str | None = None,
    harness_file: Path | None = None,
    stop_predicate: str | None = None,
    require_stop_predicate: bool = True,
    strict_chain: bool = True,
) -> dict[str, Any]:
    if direction is not None and direction not in ALLOWED_DIRECTIONS:
        raise MalformedInputError(f"unsupported --direction {direction!r}")

    cli_min_delta_frac: Fraction | None = None
    if min_delta is not None:
        if isinstance(min_delta, bool):
            raise MalformedInputError("--min-delta must be a non-negative finite decimal")
        if isinstance(min_delta, Fraction):
            if min_delta < 0 or abs(min_delta) > MAX_FINITE_FRAC:
                raise MalformedInputError("--min-delta must be a non-negative finite number")
            cli_min_delta_frac = min_delta
        else:
            raw_md = str(min_delta)
            _, md_frac, md_err = _parse_exact_decimal(raw_md)
            if md_err is not None or md_frac is None or md_frac < 0:
                raise MalformedInputError(f"--min-delta must be a non-negative finite decimal, got {min_delta!r}")
            cli_min_delta_frac = md_frac

    cli_iteration_floor: int | None = None
    if iteration_floor is not None:
        if isinstance(iteration_floor, bool):
            raise MalformedInputError("--iteration-floor must be >= 1")
        if isinstance(iteration_floor, int):
            if iteration_floor < 1:
                raise MalformedInputError("--iteration-floor must be >= 1")
            cli_iteration_floor = iteration_floor
        else:
            val_if, err_if = _parse_pos_int_text(str(iteration_floor))
            if err_if is not None or val_if is None:
                raise MalformedInputError(f"--iteration-floor must be a positive integer, got {iteration_floor!r}")
            cli_iteration_floor = val_if

    cli_max_attempts: int | None = None
    if max_attempts is not None:
        if isinstance(max_attempts, bool):
            raise MalformedInputError("--max-attempts must be >= 1")
        if isinstance(max_attempts, int):
            if max_attempts < 1:
                raise MalformedInputError("--max-attempts must be >= 1")
            cli_max_attempts = max_attempts
        else:
            val_ma, err_ma = _parse_pos_int_text(str(max_attempts))
            if err_ma is not None or val_ma is None:
                raise MalformedInputError(f"--max-attempts must be a positive integer, got {max_attempts!r}")
            cli_max_attempts = val_ma

    if cli_iteration_floor is not None and cli_max_attempts is not None and cli_iteration_floor > cli_max_attempts:
        raise MalformedInputError("--iteration-floor cannot exceed --max-attempts")
    if expected_harness_sha256 is not None and not HEX_SHA256_RE.match(expected_harness_sha256.strip()):
        raise MalformedInputError("--expected-harness-sha256 must be a 64-character hex digest")

    metadata, bad_meta_lines, parsed_rows = _load_tsv(ledger_path)
    violations: list[dict[str, Any]] = []

    def add_violation(code: str, message: str, *, line: int | None = None, row_id: str | None = None) -> None:
        item: dict[str, Any] = {"code": code, "message": message}
        if line is not None:
            item["line"] = line
        if row_id is not None:
            item["id"] = row_id
        violations.append(item)

    for line_no, raw_meta in bad_meta_lines:
        add_violation(
            "invalid_metadata",
            f"malformed preamble comment (expected `# key: value`): {raw_meta!r}",
            line=line_no,
        )

    for meta_key, entries in metadata.items():
        if meta_key not in ALLOWED_META_KEYS:
            add_violation(
                "invalid_metadata",
                f"unknown preamble metadata key {meta_key!r}",
                line=entries[0][0],
            )
        if len(entries) > 1:
            add_violation(
                "duplicate_metadata",
                f"duplicate preamble metadata key {meta_key!r} (lines {[ln for ln, _ in entries]})",
                line=entries[1][0],
            )

    # Exact unpadded header check (no `.strip()` on header cells).
    header_line_no, header_cols = parsed_rows[0]
    header_tuple = tuple(header_cols)
    if header_tuple != EXPECTED_HEADER:
        missing = [c for c in EXPECTED_HEADER if c not in header_tuple]
        extra = [c for c in header_tuple if c not in EXPECTED_HEADER]
        detail_parts: list[str] = []
        if missing:
            detail_parts.append(f"missing columns {missing}")
        if extra:
            detail_parts.append(f"unexpected/padded columns {extra}")
        if not detail_parts:
            detail_parts.append(f"expected exact order {list(EXPECTED_HEADER)}, got {list(header_tuple)}")
        add_violation(
            "invalid_header",
            f"invalid TSV header ({'; '.join(detail_parts)})",
            line=header_line_no,
        )
        return {
            "passed": False,
            "ledger": str(ledger_path),
            "row_count": max(0, len(parsed_rows) - 1),
            "kept_count": 0,
            "reverted_count": 0,
            "inconclusive_count": 0,
            "violations": violations,
        }

    data_rows = parsed_rows[1:]
    if not data_rows:
        add_violation("empty_ledger_rows", "ledger must contain at least one attempt row", line=header_line_no)

    # Harness-freeze binding checks (fail-closed if harness file or expected hash is unbound).
    harness_meta = metadata.get("harness_sha256", [])
    seen_meta_hashes: list[str] = []
    for line_no, raw_hash in harness_meta:
        norm = raw_hash.strip().lower()
        if not HEX_SHA256_RE.match(norm):
            add_violation("invalid_harness_hash", f"metadata harness_sha256 is not valid 64-hex: {raw_hash!r}", line=line_no)
            continue
        seen_meta_hashes.append(norm)
    if len(set(seen_meta_hashes)) > 1:
        add_violation(
            "mutated_harness_hash",
            f"conflicting harness_sha256 metadata entries across ledger: {sorted(set(seen_meta_hashes))}",
            line=harness_meta[-1][0],
        )

    expected_hash_norm = expected_harness_sha256.strip().lower() if expected_harness_sha256 is not None else None
    actual_file_hash = _hash_file_sha256(harness_file) if harness_file is not None else None

    if expected_hash_norm is not None:
        if actual_file_hash is not None and actual_file_hash != expected_hash_norm:
            add_violation(
                "mutated_harness_hash",
                f"harness file digest {actual_file_hash} != expected {expected_hash_norm}",
            )
        if seen_meta_hashes and any(h != expected_hash_norm for h in seen_meta_hashes):
            add_violation(
                "mutated_harness_hash",
                f"ledger metadata harness_sha256 {seen_meta_hashes} != expected {expected_hash_norm}",
                line=harness_meta[0][0],
            )
        if actual_file_hash is None and not seen_meta_hashes:
            add_violation(
                "missing_harness_hash",
                "expected harness_sha256 provided, but neither --harness-file nor ledger # harness_sha256 metadata is present",
            )
    elif actual_file_hash is not None:
        if not seen_meta_hashes:
            add_violation(
                "unbound_harness_hash",
                "--harness-file provided without --expected-harness-sha256 or # harness_sha256 metadata to compare against",
            )
        elif any(h != actual_file_hash for h in seen_meta_hashes):
            add_violation(
                "mutated_harness_hash",
                f"harness file digest {actual_file_hash} != ledger metadata harness_sha256 {seen_meta_hashes[0]}",
                line=harness_meta[0][0],
            )

    # Stop-predicate check (required by default; CLI and metadata must not conflict).
    stop_meta = metadata.get("stop_predicate", [])
    meta_stop_vals: list[str] = []
    for line_no, val in stop_meta:
        if not val.strip():
            add_violation("missing_stop_predicate", "declared # stop_predicate metadata is empty", line=line_no)
        else:
            meta_stop_vals.append(val.strip())
    cli_stop = stop_predicate.strip() if stop_predicate is not None else ""
    if stop_predicate is not None and not cli_stop:
        add_violation("missing_stop_predicate", "--stop-predicate must be non-empty")
    if cli_stop and meta_stop_vals and any(v != cli_stop for v in meta_stop_vals):
        add_violation(
            "conflicting_metadata",
            f"--stop-predicate {cli_stop!r} conflicts with ledger # stop_predicate {meta_stop_vals[0]!r}",
            line=stop_meta[0][0],
        )
    resolved_stop = cli_stop or (meta_stop_vals[0] if meta_stop_vals else "")
    if require_stop_predicate and not resolved_stop:
        add_violation(
            "missing_stop_predicate",
            "hillclimb contract requires a non-empty stop predicate (--stop-predicate or preamble # stop_predicate: ...)",
        )

    # Validate ALL metadata contract parameters and reject CLI vs metadata conflicts.
    resolved_direction = direction
    if "direction" in metadata:
        dir_line, dir_raw = metadata["direction"][0]
        dir_norm = dir_raw.strip().lower()
        if dir_norm not in ALLOWED_DIRECTIONS:
            add_violation("invalid_metadata", f"metadata direction must be in {sorted(ALLOWED_DIRECTIONS)}, got {dir_raw!r}", line=dir_line)
        elif resolved_direction is not None and resolved_direction != dir_norm:
            add_violation("conflicting_metadata", f"--direction {resolved_direction!r} conflicts with metadata direction {dir_norm!r}", line=dir_line)
        elif resolved_direction is None:
            resolved_direction = dir_norm

    resolved_iteration_floor = cli_iteration_floor
    if "iteration_floor" in metadata:
        fl_line, fl_raw = metadata["iteration_floor"][0]
        fl_val, fl_err = _parse_pos_int_text(fl_raw)
        if fl_err is not None or fl_val is None:
            add_violation("invalid_metadata", f"metadata iteration_floor must be positive int, got {fl_raw!r}", line=fl_line)
        elif resolved_iteration_floor is not None and resolved_iteration_floor != fl_val:
            add_violation("conflicting_metadata", f"--iteration-floor {resolved_iteration_floor} conflicts with metadata iteration_floor {fl_val}", line=fl_line)
        elif resolved_iteration_floor is None:
            resolved_iteration_floor = fl_val

    resolved_max_attempts = cli_max_attempts
    if "max_attempts" in metadata:
        ma_line, ma_raw = metadata["max_attempts"][0]
        ma_val, ma_err = _parse_pos_int_text(ma_raw)
        if ma_err is not None or ma_val is None:
            add_violation("invalid_metadata", f"metadata max_attempts must be positive int, got {ma_raw!r}", line=ma_line)
        elif resolved_max_attempts is not None and resolved_max_attempts != ma_val:
            add_violation("conflicting_metadata", f"--max-attempts {resolved_max_attempts} conflicts with metadata max_attempts {ma_val}", line=ma_line)
        elif resolved_max_attempts is None:
            resolved_max_attempts = ma_val

    if (
        resolved_iteration_floor is not None
        and resolved_max_attempts is not None
        and resolved_iteration_floor > resolved_max_attempts
    ):
        add_violation(
            "invalid_metadata",
            f"resolved iteration_floor ({resolved_iteration_floor}) exceeds max_attempts ({resolved_max_attempts})",
        )

    resolved_min_delta = cli_min_delta_frac
    if "min_delta" in metadata:
        md_line, md_raw = metadata["min_delta"][0]
        _, parsed_md, md_err = _parse_exact_decimal(md_raw)
        if md_err is not None or parsed_md is None or parsed_md < 0:
            add_violation("invalid_metadata", f"metadata min_delta must be non-negative finite decimal, got {md_raw!r}", line=md_line)
        elif resolved_min_delta is not None and resolved_min_delta != parsed_md:
            add_violation("conflicting_metadata", f"--min-delta conflicts with metadata min_delta {md_raw!r}", line=md_line)
        elif resolved_min_delta is None:
            resolved_min_delta = parsed_md
    effective_min_delta = resolved_min_delta if resolved_min_delta is not None else Fraction(0)

    # Validate target_delta metadata (distinct from per-row min_delta noise floor).
    if "target_delta" in metadata:
        td_line, td_raw = metadata["target_delta"][0]
        _, td_frac, _, td_err = _parse_delta_text(td_raw)
        if td_err is not None or td_frac is None or td_frac == 0:
            add_violation(
                "invalid_metadata",
                f"metadata target_delta must be a finite non-zero decimal or percent, got {td_raw!r}",
                line=td_line,
            )

    if resolved_iteration_floor is not None and len(data_rows) < resolved_iteration_floor:
        add_violation(
            "below_iteration_floor",
            f"logged attempts ({len(data_rows)}) < iteration floor ({resolved_iteration_floor})",
        )
    if resolved_max_attempts is not None and len(data_rows) > resolved_max_attempts:
        add_violation(
            "exceeds_max_attempts",
            f"logged attempts ({len(data_rows)}) > max attempts ({resolved_max_attempts})",
        )

    seen_ids: set[str] = set()
    kept_count = 0
    reverted_count = 0
    inconclusive_count = 0
    retained: Fraction | None = None

    for line_no, cols in data_rows:
        if len(cols) != len(EXPECTED_HEADER):
            add_violation(
                "wrong_column_count",
                f"expected {len(EXPECTED_HEADER)} tab-separated columns, got {len(cols)}",
                line=line_no,
            )
            continue

        row_viol_start = len(violations)
        row = dict(zip(EXPECTED_HEADER, (c.strip() for c in cols)))
        rid = row["id"]
        if not rid:
            add_violation("empty_field", "column 'id' must be non-empty", line=line_no)
        elif rid in seen_ids:
            add_violation("duplicate_id", f"duplicate attempt id {rid!r}", line=line_no, row_id=rid)
        else:
            seen_ids.add(rid)

        for req_col in ("hypothesis", "change", "before", "after", "delta", "tests", "verdict", "note"):
            if not row[req_col]:
                add_violation(
                    "empty_field",
                    f"column {req_col!r} must be non-empty",
                    line=line_no,
                    row_id=rid or None,
                )

        # Clause-boundary single causal hypothesis per attempt.
        for field_name in ("hypothesis", "change"):
            multi_reason = _detect_multi_hypothesis(row[field_name])
            if multi_reason is not None:
                add_violation(
                    "multi_hypothesis_attempt",
                    f"column {field_name!r} violates 1-causal-hypothesis/attempt ({multi_reason}): {row[field_name]!r}",
                    line=line_no,
                    row_id=rid or None,
                )

        # Exact bounded Decimal -> Fraction numeric parsing, overflow guard, sign check, and delta consistency.
        _, before_frac, before_err = _parse_exact_decimal(row["before"]) if row["before"] else (None, None, None)
        _, after_frac, after_err = _parse_exact_decimal(row["after"]) if row["after"] else (None, None, None)
        delta_dec, delta_frac, is_pct, delta_err = (
            _parse_delta_text(row["delta"]) if row["delta"] else (None, None, False, None)
        )

        if row["before"] and before_err == "syntax":
            add_violation("non_numeric_metric", f"column 'before' is not a finite decimal: {row['before']!r}", line=line_no, row_id=rid or None)
        elif row["before"] and before_err == "overflow":
            add_violation("numeric_overflow", f"column 'before' outside finite range/underflow guard: {row['before']!r}", line=line_no, row_id=rid or None)

        if row["after"] and after_err == "syntax":
            add_violation("non_numeric_metric", f"column 'after' is not a finite decimal: {row['after']!r}", line=line_no, row_id=rid or None)
        elif row["after"] and after_err == "overflow":
            add_violation("numeric_overflow", f"column 'after' outside finite range/underflow guard: {row['after']!r}", line=line_no, row_id=rid or None)

        if row["delta"] and delta_err == "syntax":
            add_violation("non_numeric_delta", f"column 'delta' is not a finite decimal or percent: {row['delta']!r}", line=line_no, row_id=rid or None)
        elif row["delta"] and delta_err == "overflow":
            add_violation("numeric_overflow", f"column 'delta' outside finite range/underflow guard: {row['delta']!r}", line=line_no, row_id=rid or None)

        raw_diff: Fraction | None = None
        if before_frac is not None and after_frac is not None:
            diff_val = after_frac - before_frac
            if abs(diff_val) > MAX_FINITE_FRAC:
                add_violation(
                    "numeric_overflow",
                    f"after - before overflows finite range (before={row['before']}, after={row['after']})",
                    line=line_no,
                    row_id=rid or None,
                )
            else:
                raw_diff = diff_val

            if raw_diff is not None and delta_frac is not None and delta_dec is not None:
                if is_pct:
                    if before_frac == 0:
                        add_violation(
                            "inconsistent_delta",
                            "percentage delta is undefined when before == 0",
                            line=line_no,
                            row_id=rid or None,
                        )
                    else:
                        expected_pct = (raw_diff / before_frac) * 100
                        if abs(expected_pct) > MAX_FINITE_FRAC:
                            add_violation(
                                "numeric_overflow",
                                f"percentage delta overflows finite range (before={row['before']}, after={row['after']})",
                                line=line_no,
                                row_id=rid or None,
                            )
                        elif raw_diff != 0 and (delta_frac == 0 or (delta_frac > 0) != (expected_pct > 0)):
                            add_violation(
                                "inconsistent_delta",
                                f"percentage delta {row['delta']!r} has wrong sign or zero for non-zero change",
                                line=line_no,
                                row_id=rid or None,
                            )
                        elif raw_diff == 0 and delta_frac != 0:
                            add_violation(
                                "inconsistent_delta",
                                f"percentage delta {row['delta']!r} must be 0% when after == before",
                                line=line_no,
                                row_id=rid or None,
                            )
                        else:
                            # Permit rounding ONLY at displayed decimal precision (half-ULP, capped at integer %).
                            exp_val = delta_dec.as_tuple().exponent
                            disp_exp = exp_val if isinstance(exp_val, int) and exp_val < 0 else 0
                            half_ulp = Fraction(1, 2 * (10 ** (-disp_exp)))
                            if abs(delta_frac - expected_pct) > half_ulp:
                                add_violation(
                                    "inconsistent_delta",
                                    f"delta {row['delta']!r} inconsistent with before={row['before']} after={row['after']} at displayed precision",
                                    line=line_no,
                                    row_id=rid or None,
                                )
                else:
                    # Exact unit-safe raw delta equality (ZERO tolerance).
                    if delta_frac != raw_diff:
                        add_violation(
                            "inconsistent_delta",
                            f"delta {row['delta']!r} != exact after - before",
                            line=line_no,
                            row_id=rid or None,
                        )

        # Verdict enum and strict structured ASCII-digit tests-gate invariants.
        verdict = row["verdict"]
        tests_state, tests_reason = _classify_tests(row["tests"])
        if verdict and verdict not in ALLOWED_VERDICTS:
            add_violation(
                "invalid_verdict",
                f"verdict {verdict!r} not in allowed enum {sorted(ALLOWED_VERDICTS)}",
                line=line_no,
                row_id=rid or None,
            )
        if row["tests"]:
            if tests_state == "vacuous":
                add_violation("vacuous_tests", tests_reason, line=line_no, row_id=rid or None)
            elif tests_state == "invalid":
                add_violation("invalid_tests_format", tests_reason, line=line_no, row_id=rid or None)

        if _has_affirmative_harness_edit(row["note"]) or _has_affirmative_harness_edit(row["change"]):
            add_violation(
                "mutated_harness",
                "attempt records mid-loop harness/benchmark modification (harness must remain frozen)",
                line=line_no,
                row_id=rid or None,
            )

        if verdict == "keep":
            kept_count += 1
            if tests_state != "pass":
                add_violation(
                    "invalid_red_kept",
                    f"verdict 'keep' requires passing/green tests, got tests={row['tests']!r} ({tests_reason})",
                    line=line_no,
                    row_id=rid or None,
                )
            if _keep_note_contradicts(row["note"]):
                add_violation(
                    "keep_contradicts_note",
                    f"verdict 'keep' contradicts note {row['note']!r}",
                    line=line_no,
                    row_id=rid or None,
                )
            if raw_diff is not None:
                if raw_diff == 0:
                    add_violation(
                        "keep_without_improvement",
                        "verdict 'keep' has zero measured delta (must improve above noise)",
                        line=line_no,
                        row_id=rid or None,
                    )
                else:
                    if resolved_direction == "lower-is-better" and raw_diff > 0:
                        add_violation(
                            "keep_wrong_direction",
                            f"verdict 'keep' worsened metric under lower-is-better (before={row['before']}, after={row['after']})",
                            line=line_no,
                            row_id=rid or None,
                        )
                    elif resolved_direction == "higher-is-better" and raw_diff < 0:
                        add_violation(
                            "keep_wrong_direction",
                            f"verdict 'keep' worsened metric under higher-is-better (before={row['before']}, after={row['after']})",
                            line=line_no,
                            row_id=rid or None,
                        )
                    if abs(raw_diff) <= effective_min_delta:
                        add_violation(
                            "keep_below_noise_floor",
                            f"verdict 'keep' |delta| <= min_delta noise floor (strict |d| > min_delta required)",
                            line=line_no,
                            row_id=rid or None,
                        )
        elif verdict == "revert":
            reverted_count += 1
            norm_note = " ".join(row["note"].split())
            if INCOMPLETE_REVERT_RE.search(norm_note):
                add_violation(
                    "incomplete_revert",
                    f"reverted attempt must record a full revert, got note={row['note']!r}",
                    line=line_no,
                    row_id=rid or None,
                )
            elif not REVERT_WHOLE_NOTE_RE.match(norm_note):
                add_violation(
                    "missing_revert_attestation",
                    f"verdict 'revert' requires whole-note revert attestation (e.g. `revert=true` or accepted alias), got {row['note']!r}",
                    line=line_no,
                    row_id=rid or None,
                )
        elif verdict == "inconclusive":
            inconclusive_count += 1
            norm_note = " ".join(row["note"].split())
            if tests_state in ("fail", "vacuous", "invalid"):
                add_violation(
                    "red_attempt_not_reverted",
                    f"failed/invalid attempt (tests={row['tests']!r}) must be logged with verdict 'revert'",
                    line=line_no,
                    row_id=rid or None,
                )
            if INCOMPLETE_REVERT_RE.search(norm_note):
                add_violation(
                    "incomplete_revert",
                    f"inconclusive attempt must not retain un-reverted changes, got note={row['note']!r}",
                    line=line_no,
                    row_id=rid or None,
                )
            elif not REVERT_WHOLE_NOTE_RE.match(norm_note):
                add_violation(
                    "missing_revert_attestation",
                    f"verdict 'inconclusive' requires whole-note revert attestation (e.g. `revert=true` or accepted alias), got {row['note']!r}",
                    line=line_no,
                    row_id=rid or None,
                )

        # Exact unit-safe retained-baseline chaining (ZERO tolerance; advances ONLY on a completely valid keep).
        if strict_chain and before_frac is not None:
            if retained is None:
                retained = before_frac
            elif before_frac != retained:
                add_violation(
                    "broken_baseline_chain",
                    f"row before={row['before']} does not match exact retained baseline",
                    line=line_no,
                    row_id=rid or None,
                )
            if verdict == "keep" and after_frac is not None and len(violations) == row_viol_start:
                retained = after_frac

    return {
        "passed": len(violations) == 0,
        "ledger": str(ledger_path),
        "row_count": len(data_rows),
        "kept_count": kept_count,
        "reverted_count": reverted_count,
        "inconclusive_count": inconclusive_count,
        "violations": violations,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate an out-of-tree hillclimb decision.tsv ledger (read-only; never runs benchmarks)."
    )
    parser.add_argument("ledger", type=Path, help="Path to out-of-tree decision.tsv file")
    parser.add_argument(
        "--direction",
        choices=sorted(ALLOWED_DIRECTIONS),
        default=None,
        help="Required improvement direction for 'keep' rows",
    )
    parser.add_argument(
        "--min-delta",
        type=str,
        default=None,
        help="Exact decimal noise floor (same unit as before/after); kept rows require strict |after - before| > min_delta",
    )
    parser.add_argument(
        "--iteration-floor",
        type=str,
        default=None,
        help="Minimum number of logged hillclimb attempts required",
    )
    parser.add_argument(
        "--max-attempts",
        type=str,
        default=None,
        help="Maximum number of logged hillclimb attempts allowed",
    )
    parser.add_argument(
        "--expected-harness-sha256",
        type=str,
        default=None,
        help="Expected 64-hex SHA-256 digest of the frozen benchmark harness",
    )
    parser.add_argument(
        "--harness-file",
        type=Path,
        default=None,
        help="Path to the benchmark harness file to hash against expected/metadata SHA-256",
    )
    parser.add_argument(
        "--stop-predicate",
        type=str,
        default=None,
        help="Explicit stop predicate string for the hillclimb contract",
    )
    parser.add_argument(
        "--require-stop-predicate",
        action="store_true",
        default=True,
        help="Require a non-empty stop predicate (enforced by default)",
    )
    parser.add_argument(
        "--strict-chain",
        action="store_true",
        default=True,
        help="Require each attempt's 'before' metric to match the exact retained baseline (enforced by default)",
    )
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON output")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        result = validate_ledger(
            args.ledger,
            direction=args.direction,
            min_delta=args.min_delta,
            iteration_floor=args.iteration_floor,
            max_attempts=args.max_attempts,
            expected_harness_sha256=args.expected_harness_sha256,
            harness_file=args.harness_file,
            stop_predicate=args.stop_predicate,
            require_stop_predicate=args.require_stop_predicate,
            strict_chain=args.strict_chain,
        )
    except MalformedInputError as exc:
        if args.json:
            print(json.dumps({"passed": False, "error": str(exc)}, indent=2))
        else:
            print(f"ERROR (malformed/missing input): {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        status = "PASS" if result["passed"] else "FAIL"
        print(
            f"{status}: {result['ledger']} "
            f"(rows={result['row_count']}, keep={result['kept_count']}, "
            f"revert={result['reverted_count']}, inconclusive={result['inconclusive_count']})"
        )
        for v in result["violations"]:
            loc = f"line {v['line']}" if "line" in v else "contract"
            rid = f" [{v['id']}]" if "id" in v else ""
            print(f"  - [{v['code']}] ({loc}{rid}): {v['message']}")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
