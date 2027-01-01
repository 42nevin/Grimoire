#!/usr/bin/env python3
"""Static-analysis non-vacuity and SARIF 2.1.0 severity/fingerprint guard.

Prevents silent false-green static-analysis runs across CodeQL, Semgrep, and SARIF
consumers using only the Python 3 standard library:
  1. `codeql-db`         — Fail unless a CodeQL database finalized cleanly, recorded
                           positive baseline LoC, archived >0 non-toolchain project
                           source files in `src.zip`, and stayed within the extractor
                           error-ratio ceiling (exit 1: nothing to analyze; exit 3:
                           error ratio exceeded; exit 4: diagnostics schema drift).
  2. `codeql-suite`      — Run `codeql resolve queries` on a `.qls` suite or query path
                           and fail closed if 0 `.ql` queries resolve.
  3. `semgrep-oversized` — Scan a target tree for source files exceeding Semgrep's
                           `--max-target-bytes` (default 1,000,000 B) silent-skip cap.
  4. `sarif-summary`     - Parse 1+ SARIF 2.1.0 files resolving effective rule severity
                           per SARIF 2.1.0 3.27.7/3.27.10 (`result.level` -> invocation
                           overrides -> rule `defaultConfiguration` via `ruleId`,
                           `ruleIndex`, or `result.rule` -> `"warning"`), honoring
                           SARIF 3.35.3 (`status == "accepted"` suppressions only).
  5. `sarif-merge`       - Merge 1+ SARIF files while rejecting failed scan outputs,
                           deduplicating on full normalized POSIX paths (never basenames),
                           and optionally cross-checking one-directional Semgrep JSON parity.
  6. `sarif-diff`        - Compare baseline vs current SARIF by `(rule_id, full_posix_uri,
                           start_line, start_col)` and exit non-zero on new warning/error
                           findings or severity escalations to warning/error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Sequence
from urllib.parse import unquote

EXIT_NOTHING_TO_ANALYZE = 1
# Exit code 2 is reserved by argparse for CLI usage errors.
EXIT_ERROR_RATIO_EXCEEDED = 3
EXIT_DIAGNOSTICS_SCHEMA_DRIFT = 4

NON_PROJECT_ARCHIVE_PREFIXES = (
    "Applications/",
    "Library/",
    "Program Files/",
    "System/",
    "nix/store/",
    "opt/",
    "usr/",
)

SKIP_SCAN_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        "target",
        "dist",
        "build",
        ".venv",
        "venv",
        "__pycache__",
        ".next",
        "DerivedData",
    }
)

DEFAULT_SOURCE_EXTENSIONS = frozenset(
    {
        ".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp",
        ".rs", ".go", ".py", ".js", ".jsx", ".mjs", ".cjs",
        ".ts", ".tsx", ".java", ".kt", ".swift", ".rb", ".php",
        ".cs", ".scala", ".sh", ".yaml", ".yml", ".tf",
    }
)

SOURCE_LOCATION_PREFIX_RE = re.compile(r"^sourceLocationPrefix:\s*(.+?)\s*$", re.MULTILINE)
FINALISED_RE = re.compile(r"^finalised:\s*(\S+)\s*$", re.MULTILINE)
SARIF_DEFAULT_LEVEL = "warning"


class ScanGuardError(Exception):
    def __init__(self, message: str, exit_code: int = EXIT_NOTHING_TO_ANALYZE) -> None:
        super().__init__(message)
        self.exit_code = exit_code


# --------------------------------------------------------- CodeQL DB & Suite


def _read_codeql_yml(db_dir: Path) -> tuple[bool, str | None]:
    yml_path = db_dir / "codeql-database.yml"
    if not yml_path.is_file():
        raise ScanGuardError(f"missing {yml_path} (not a CodeQL database directory)")
    try:
        text = yml_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ScanGuardError(f"cannot read {yml_path}: {exc}") from exc

    m_fin = FINALISED_RE.search(text)
    finalised = bool(m_fin and m_fin.group(1).strip().lower() == "true")

    m_src = SOURCE_LOCATION_PREFIX_RE.search(text)
    src_prefix: str | None = None
    if m_src:
        cleaned = m_src.group(1).strip().strip("'\"").replace("\\", "/").strip("/")
        if cleaned:
            src_prefix = f"{cleaned}/"
    return finalised, src_prefix


def _read_baseline_loc(db_dir: Path) -> tuple[int, dict[str, int]]:
    info_path = db_dir / "baseline-info.json"
    if not info_path.is_file():
        raise ScanGuardError(
            f"missing {info_path} (`codeql database create` did not finalize cleanly)"
        )
    try:
        data = json.loads(info_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ScanGuardError(f"invalid JSON in {info_path}: {exc}") from exc

    langs = data.get("languages")
    if not isinstance(langs, dict) or not langs:
        raise ScanGuardError(f"{info_path} lists 0 extracted languages")

    per_lang: dict[str, int] = {}
    total = 0
    for lang, meta in sorted(langs.items()):
        if not isinstance(meta, dict):
            raise ScanGuardError(f"{info_path}: malformed language entry for {lang!r}")
        try:
            loc = int(meta.get("linesOfCode", 0))
        except (TypeError, ValueError) as exc:
            raise ScanGuardError(f"{info_path}: non-integer linesOfCode for {lang!r}") from exc
        per_lang[lang] = loc
        total += loc
    return total, per_lang


def _count_src_zip_files(db_dir: Path, src_prefix: str | None) -> tuple[int, int]:
    src_zip = db_dir / "src.zip"
    if not src_zip.is_file():
        raise ScanGuardError(f"missing {src_zip} (no source files archived by CodeQL)")
    try:
        with zipfile.ZipFile(src_zip, "r") as zf:
            entries = [
                zi.filename.lstrip("/")
                for zi in zf.infolist()
                if not zi.is_dir() and zi.filename.strip("/")
            ]
    except (OSError, zipfile.BadZipFile) as exc:
        raise ScanGuardError(f"corrupt or unreadable {src_zip}: {exc}") from exc

    total_archived = len(entries)
    if src_prefix:
        # macOS `/var` / `/tmp` symlink resolution can prefix `private/` inside src.zip.
        alt_prefix = f"private/{src_prefix}" if not src_prefix.startswith("private/") else src_prefix.removeprefix("private/")
        project_files = [
            e for e in entries if e.startswith(src_prefix) or e.startswith(alt_prefix)
        ]
    else:
        project_files = [
            e
            for e in entries
            if not any(
                e.startswith(pref) or e.startswith(f"private/{pref}")
                for pref in NON_PROJECT_ARCHIVE_PREFIXES
            )
        ]
    return total_archived, len(project_files)


def _iter_json_records(path: Path) -> list[dict[str, Any]]:
    try:
        raw = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as exc:
        raise ScanGuardError(
            f"cannot read diagnostic file {path}: {exc}", EXIT_DIAGNOSTICS_SCHEMA_DRIFT
        ) from exc
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return [parsed]
        if isinstance(parsed, list) and all(isinstance(x, dict) for x in parsed):
            return parsed
        raise ScanGuardError(
            f"unexpected JSON root type in {path}", EXIT_DIAGNOSTICS_SCHEMA_DRIFT
        )
    except json.JSONDecodeError:
        records: list[dict[str, Any]] = []
        for line_no, line in enumerate(raw.splitlines(), start=1):
            ln = line.strip()
            if not ln:
                continue
            try:
                obj = json.loads(ln)
            except json.JSONDecodeError as exc:
                raise ScanGuardError(
                    f"malformed diagnostic JSON/JSONL at {path}:{line_no}: {exc}",
                    EXIT_DIAGNOSTICS_SCHEMA_DRIFT,
                ) from exc
            if not isinstance(obj, dict):
                raise ScanGuardError(
                    f"non-object diagnostic record at {path}:{line_no}",
                    EXIT_DIAGNOSTICS_SCHEMA_DRIFT,
                )
            records.append(obj)
        return records


def _count_extractor_errors(db_dir: Path) -> tuple[int, int]:
    diag_root = db_dir / "diagnostic" / "extractors"
    if not diag_root.is_dir():
        return 0, 0
    total_records = 0
    error_records = 0
    for fp in sorted(diag_root.rglob("*")):
        if not fp.is_file() or ".json" not in fp.name:
            continue
        for rec in _iter_json_records(fp):
            if "severity" not in rec and "status" not in rec and "markdownMessage" not in rec and "plaintextMessage" not in rec:
                raise ScanGuardError(
                    f"unrecognized CodeQL diagnostic record keys in {fp}: {sorted(rec.keys())}",
                    EXIT_DIAGNOSTICS_SCHEMA_DRIFT,
                )
            total_records += 1
            sev = str(rec.get("severity", "")).lower()
            if sev in {"error", "fatal"}:
                error_records += 1
    return total_records, error_records


def cmd_codeql_db(args: argparse.Namespace) -> int:
    db_dir = Path(args.database)
    try:
        if not db_dir.is_dir():
            raise ScanGuardError(f"database directory not found: {db_dir}")
        finalised, src_prefix = _read_codeql_yml(db_dir)
        if not finalised:
            raise ScanGuardError(
                f"{db_dir}/codeql-database.yml is not finalised (interrupted or failed creation)"
            )
        baseline_loc, per_lang = _read_baseline_loc(db_dir)
        if baseline_loc <= 0:
            raise ScanGuardError(
                f"CodeQL database {db_dir} recorded 0 baseline lines of code (vacuous build)"
            )
        total_archived, project_files = _count_src_zip_files(db_dir, src_prefix)
        if project_files <= 0:
            raise ScanGuardError(
                f"CodeQL database {db_dir} archived 0 project source files "
                f"({total_archived} toolchain-only files in src.zip)"
            )
        diag_records, extractor_errors = _count_extractor_errors(db_dir)
        error_ratio = (extractor_errors / project_files) * 100.0
        if error_ratio > args.max_error_ratio:
            raise ScanGuardError(
                f"extractor error ratio {error_ratio:.1f}% ({extractor_errors} errors across "
                f"{project_files} project files) exceeds --max-error-ratio {args.max_error_ratio:.1f}%",
                EXIT_ERROR_RATIO_EXCEEDED,
            )

        report = {
            "passed": True,
            "database": str(db_dir),
            "finalised": finalised,
            "source_location_prefix": src_prefix,
            "baseline_loc": baseline_loc,
            "languages": per_lang,
            "archived_files_total": total_archived,
            "project_files": project_files,
            "diagnostic_records": diag_records,
            "extractor_errors": extractor_errors,
            "error_ratio_pct": round(error_ratio, 2),
            "max_error_ratio_pct": args.max_error_ratio,
        }
        if args.json:
            print(json.dumps(report, indent=2, sort_keys=True))
        else:
            print(
                f"CODEQL_DB_QUALITY: PASS (project_files={project_files}, "
                f"baseline_loc={baseline_loc}, error_ratio={error_ratio:.2f}%)"
            )
        return 0
    except ScanGuardError as exc:
        if args.json:
            print(
                json.dumps(
                    {"passed": False, "exit_code": exc.exit_code, "error": str(exc)},
                    indent=2,
                    sort_keys=True,
                )
            )
        else:
            print(f"CODEQL_DB_QUALITY: FAIL (exit {exc.exit_code}) - {exc}", file=sys.stderr)
        return exc.exit_code


def cmd_codeql_suite(args: argparse.Namespace) -> int:
    codeql_bin = shutil.which(args.codeql_bin)
    if not codeql_bin:
        msg = f"codeql binary not found: {args.codeql_bin}"
        print(json.dumps({"passed": False, "error": msg}) if args.json else f"error: {msg}", file=sys.stderr)
        return 1
    proc = subprocess.run(
        [codeql_bin, "resolve", "queries", "--format=json", args.suite],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout).strip() or f"exit {proc.returncode}"
        print(json.dumps({"passed": False, "error": msg}) if args.json else f"error: {msg}", file=sys.stderr)
        return 1
    try:
        queries = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        msg = f"invalid JSON from codeql resolve queries: {exc}"
        print(json.dumps({"passed": False, "error": msg}) if args.json else f"error: {msg}", file=sys.stderr)
        return 1
    ql_list = [q for q in queries if isinstance(q, str) and q.endswith(".ql")] if isinstance(queries, list) else []
    if not ql_list:
        msg = f"suite {args.suite!r} resolved 0 .ql queries (vacuous CodeQL suite)"
        print(json.dumps({"passed": False, "error": msg}) if args.json else f"error: {msg}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps({"passed": True, "suite": args.suite, "query_count": len(ql_list), "queries": ql_list}, indent=2))
    else:
        print(f"CODEQL_SUITE: PASS ({len(ql_list)} .ql queries resolved)")
    return 0


# --------------------------------------------------------- Semgrep Oversized


def cmd_semgrep_oversized(args: argparse.Namespace) -> int:
    root = Path(args.target_dir)
    if not root.exists():
        print(f"error: target path not found: {root}", file=sys.stderr)
        return 1
    exts = (
        {e.strip().lower() if e.strip().startswith(".") else f".{e.strip().lower()}" for e in args.ext.split(",") if e.strip()}
        if args.ext
        else set(DEFAULT_SOURCE_EXTENSIONS)
    )

    inspected = 0
    oversized: list[dict[str, Any]] = []

    def check_file(fp: Path, base: Path) -> None:
        nonlocal inspected
        if fp.is_symlink() or not fp.is_file():
            return
        if exts and fp.suffix.lower() not in exts:
            return
        inspected += 1
        sz = fp.stat().st_size
        if sz > args.max_target_bytes:
            rel = fp.relative_to(base).as_posix() if fp != base else fp.name
            oversized.append({"path": rel, "bytes": sz})

    if root.is_file():
        check_file(root, root.parent)
    else:
        for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_SCAN_DIRS)
            dp = Path(dirpath)
            for fn in sorted(filenames):
                check_file(dp / fn, root)

    if inspected == 0:
        msg = f"0 candidate source files inspected under {root}"
        print(json.dumps({"passed": False, "error": msg}) if args.json else f"error: {msg}", file=sys.stderr)
        return 1

    passed = not (args.fail_on_oversized and oversized)
    payload = {
        "passed": passed,
        "target": str(root),
        "inspected_files": inspected,
        "max_target_bytes": args.max_target_bytes,
        "oversized_count": len(oversized),
        "oversized_files": oversized,
    }
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(
            f"SEMGREP_OVERSIZED_AUDIT: inspected={inspected}, "
            f"oversized={len(oversized)} (threshold={args.max_target_bytes} B)"
        )
        for item in oversized:
            print(f"  SILENT_SKIP_RISK: {item['path']} ({item['bytes']} B)")
    return 0 if passed else 1


# --------------------------------------------------------- SARIF 2.1.0


@dataclass(frozen=True)
class SarifFinding:
    rule_id: str
    level: str
    uri: str
    start_line: int
    start_col: int
    message: str
    tool_name: str

    @property
    def dedup_key(self) -> tuple[str, str, int, int, str]:
        msg_hash = hashlib.sha256(self.message.encode("utf-8")).hexdigest()[:16]
        return (self.rule_id, self.uri, self.start_line, self.start_col, msg_hash)

    @property
    def location_key(self) -> tuple[str, str, int, int]:
        return (self.rule_id, self.uri, self.start_line, self.start_col)


def normalize_sarif_uri(uri: str | None) -> str:
    """Normalize SARIF artifact URI to a full forward-slash POSIX path (never basename)."""
    if not uri:
        return "<unknown>"
    cleaned = uri.strip()
    if cleaned.startswith("file:///"):
        cleaned = cleaned[7:]
    elif cleaned.startswith("file://"):
        cleaned = cleaned[7:]
    cleaned = unquote(cleaned).replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    norm = PurePosixPath(cleaned).as_posix()
    return norm if norm else "<unknown>"


_SARIF_LEVEL_RANK: dict[str, int] = {"none": 0, "note": 1, "warning": 2, "error": 3}


def _is_result_suppressed(result: dict[str, Any]) -> bool:
    """Return True iff result has an accepted suppression per SARIF 2.1.0 section 3.35.3."""
    suppressions = result.get("suppressions")
    if not isinstance(suppressions, list) or not suppressions:
        return False
    return any(
        isinstance(sup, dict) and sup.get("status") == "accepted"
        for sup in suppressions
    )


def _parse_sarif_region_int(reg: Any, key: str, path: Path) -> int:
    if not isinstance(reg, dict) or key not in reg or reg[key] is None:
        return 0
    val = reg[key]
    if isinstance(val, bool) or not isinstance(val, int) or val < 0:
        raise ScanGuardError(
            f"{path}: malformed SARIF region.{key}={val!r} (expected non-negative integer)",
            EXIT_DIAGNOSTICS_SCHEMA_DRIFT,
        )
    return val


def _resolve_tool_component(
    run: dict[str, Any], tc_ref: dict[str, Any] | None
) -> tuple[tuple[str, int | None], list[Any]]:
    """Return `(component_key, rules_list)` for a SARIF toolComponentReference (default: driver)."""
    tool = run.get("tool") if isinstance(run.get("tool"), dict) else {}
    driver = tool.get("driver") if isinstance(tool.get("driver"), dict) else {}
    extensions = tool.get("extensions") if isinstance(tool.get("extensions"), list) else []
    driver_rules = driver.get("rules") if isinstance(driver.get("rules"), list) else []

    if isinstance(tc_ref, dict):
        tc_idx = tc_ref.get("index")
        if isinstance(tc_idx, int) and not isinstance(tc_idx, bool) and 0 <= tc_idx < len(extensions):
            ext = extensions[tc_idx]
            ext_rules = ext.get("rules") if isinstance(ext, dict) and isinstance(ext.get("rules"), list) else []
            return (("extension", tc_idx), ext_rules)
        tc_name = tc_ref.get("name")
        tc_guid = tc_ref.get("guid")
        if tc_name or tc_guid:
            if (tc_name and driver.get("name") == tc_name) or (tc_guid and driver.get("guid") == tc_guid):
                return (("driver", None), driver_rules)
            for idx, ext in enumerate(extensions):
                if not isinstance(ext, dict):
                    continue
                if (tc_name and ext.get("name") == tc_name) or (tc_guid and ext.get("guid") == tc_guid):
                    ext_rules = ext.get("rules") if isinstance(ext.get("rules"), list) else []
                    return (("extension", idx), ext_rules)
            # Named/GUID component not found in run -> distinct key so it never aliases driver rules.
            return (("unknown", None), [])
    return (("driver", None), driver_rules)


def _resolve_descriptor_ref(
    ref: dict[str, Any], run: dict[str, Any]
) -> tuple[tuple[str, int | None], int | None, str | None, dict[str, Any] | None]:
    """Resolve a SARIF reportingDescriptorReference to `(component_key, index, id, rule_dict)`."""
    tc_ref = ref.get("toolComponent") if isinstance(ref.get("toolComponent"), dict) else None
    comp_key, comp_rules = _resolve_tool_component(run, tc_ref)
    ref_idx = ref.get("index")
    ref_id = ref.get("id") if isinstance(ref.get("id"), str) and ref.get("id") else None

    if isinstance(ref_idx, int) and not isinstance(ref_idx, bool) and 0 <= ref_idx < len(comp_rules):
        cand = comp_rules[ref_idx]
        if isinstance(cand, dict):
            cid = cand.get("id") if isinstance(cand.get("id"), str) and cand.get("id") else ref_id
            return (comp_key, ref_idx, cid, cand)
    if ref_id is not None:
        for i, r in enumerate(comp_rules):
            if isinstance(r, dict) and r.get("id") == ref_id:
                return (comp_key, i, ref_id, r)
    idx_out = ref_idx if isinstance(ref_idx, int) and not isinstance(ref_idx, bool) else None
    return (comp_key, idx_out, ref_id, None)


def _resolve_result_rule_identity(
    result: dict[str, Any], run: dict[str, Any]
) -> tuple[tuple[str, int | None], int | None, str, dict[str, Any] | None]:
    """Resolve a SARIF result's owning `(component_key, rule_index, rule_id, rule_dict)`."""
    tool = run.get("tool") if isinstance(run.get("tool"), dict) else {}
    driver = tool.get("driver") if isinstance(tool.get("driver"), dict) else {}
    extensions = tool.get("extensions") if isinstance(tool.get("extensions"), list) else []

    rule_ref = result.get("rule") if isinstance(result.get("rule"), dict) else None
    if rule_ref is not None:
        comp_key, idx, rid, rdict = _resolve_descriptor_ref(rule_ref, run)
        if rdict is not None or rule_ref.get("toolComponent") is not None:
            eff_id = (
                result.get("ruleId")
                if isinstance(result.get("ruleId"), str) and result.get("ruleId")
                else (rid or "unknown-rule")
            )
            return (comp_key, idx, eff_id, rdict)

    driver_rules = driver.get("rules") if isinstance(driver.get("rules"), list) else []
    res_idx = result.get("ruleIndex")
    if isinstance(res_idx, int) and not isinstance(res_idx, bool) and 0 <= res_idx < len(driver_rules):
        cand = driver_rules[res_idx]
        if isinstance(cand, dict):
            eff_id = (
                result.get("ruleId")
                if isinstance(result.get("ruleId"), str) and result.get("ruleId")
                else (cand.get("id") if isinstance(cand.get("id"), str) and cand.get("id") else "unknown-rule")
            )
            return (("driver", None), res_idx, eff_id, cand)

    raw_rule_id = (
        result.get("ruleId")
        if isinstance(result.get("ruleId"), str) and result.get("ruleId")
        else (rule_ref.get("id") if rule_ref and isinstance(rule_ref.get("id"), str) and rule_ref.get("id") else None)
    )
    if raw_rule_id:
        for i, r in enumerate(driver_rules):
            if isinstance(r, dict) and r.get("id") == raw_rule_id:
                return (("driver", None), i, raw_rule_id, r)
        for ext_idx, ext in enumerate(extensions):
            if not isinstance(ext, dict):
                continue
            ext_rules = ext.get("rules") if isinstance(ext.get("rules"), list) else []
            for i, r in enumerate(ext_rules):
                if isinstance(r, dict) and r.get("id") == raw_rule_id:
                    return (("extension", ext_idx), i, raw_rule_id, r)
        return (("driver", None), res_idx if isinstance(res_idx, int) and not isinstance(res_idx, bool) else None, raw_rule_id, None)

    return (("driver", None), res_idx if isinstance(res_idx, int) and not isinstance(res_idx, bool) else None, "unknown-rule", None)


def _find_sarif_rule(result: dict[str, Any], run: dict[str, Any]) -> dict[str, Any] | None:
    """Resolve reportingDescriptor via result.rule (SARIF 3.27.7), ruleIndex, or ruleId."""
    return _resolve_result_rule_identity(result, run)[3]


def _resolve_rule_id(result: dict[str, Any], run: dict[str, Any], rule: dict[str, Any] | None = None) -> str:
    return _resolve_result_rule_identity(result, run)[2]


def _find_invocation_override_level(
    run: dict[str, Any],
    res_comp_key: tuple[str, int | None],
    res_index: int | None,
    rule_id: str,
) -> str | None:
    invocations = run.get("invocations")
    if not isinstance(invocations, list):
        return None
    for inv in invocations:
        if not isinstance(inv, dict):
            continue
        for ov in inv.get("ruleConfigurationOverrides") or []:
            if not isinstance(ov, dict):
                continue
            desc = ov.get("descriptor") if isinstance(ov.get("descriptor"), dict) else {}
            cfg = ov.get("configuration") if isinstance(ov.get("configuration"), dict) else {}
            ov_level = cfg.get("level")
            if not isinstance(ov_level, str) or not ov_level:
                continue
            ov_comp_key, ov_idx, ov_id, _ov_rule = _resolve_descriptor_ref(desc, run)
            if ov_comp_key != res_comp_key:
                continue
            id_match = ov_id is not None and ov_id == rule_id
            idx_match = ov_idx is not None and res_index is not None and ov_idx == res_index
            if id_match or idx_match:
                return ov_level.lower()
    return None


def resolve_sarif_level(result: dict[str, Any], run: dict[str, Any]) -> str:
    """Resolve effective severity per SARIF 2.1.0 section 3.27.10."""
    kind = result.get("kind") or "fail"
    if kind != "fail":
        return "none"
    explicit = result.get("level")
    if isinstance(explicit, str) and explicit:
        return explicit.lower()
    res_comp_key, res_index, rule_id, rule = _resolve_result_rule_identity(result, run)
    override_level = _find_invocation_override_level(run, res_comp_key, res_index, rule_id)
    if override_level:
        return override_level
    if rule:
        default_cfg = rule.get("defaultConfiguration")
        if isinstance(default_cfg, dict):
            rule_level = default_cfg.get("level")
            if isinstance(rule_level, str) and rule_level:
                return rule_level.lower()
    return SARIF_DEFAULT_LEVEL


def parse_sarif_document(path: Path) -> tuple[dict[str, Any], list[SarifFinding]]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ScanGuardError(f"cannot parse SARIF {path}: {exc}") from exc
    if not isinstance(doc, dict) or doc.get("version") != "2.1.0":
        raise ScanGuardError(f"{path}: expected SARIF version '2.1.0', got {doc.get('version') if isinstance(doc, dict) else type(doc).__name__!r}")
    runs = doc.get("runs")
    if not isinstance(runs, list) or not runs:
        raise ScanGuardError(f"{path}: SARIF document contains 0 runs (vacuous SARIF)")

    findings: list[SarifFinding] = []
    for run_idx, run in enumerate(runs):
        if not isinstance(run, dict):
            raise ScanGuardError(
                f"{path}: runs[{run_idx}] must be a JSON object, got {type(run).__name__}",
                EXIT_DIAGNOSTICS_SCHEMA_DRIFT,
            )
        driver = (run.get("tool") or {}).get("driver") or {}
        tool_name = str(driver.get("name") or "unknown-tool")
        results = run.get("results")
        if not isinstance(results, list):
            raise ScanGuardError(f"{path}: run for {tool_name!r} has missing/non-list 'results'")
        for res_idx, res in enumerate(results):
            if not isinstance(res, dict):
                raise ScanGuardError(
                    f"{path}: runs[{run_idx}].results[{res_idx}] must be a JSON object",
                    EXIT_DIAGNOSTICS_SCHEMA_DRIFT,
                )
            if _is_result_suppressed(res):
                continue
            rule = _find_sarif_rule(res, run)
            level = resolve_sarif_level(res, run)
            rule_id = _resolve_rule_id(res, run, rule)
            msg_obj = res.get("message")
            msg = str(msg_obj.get("text") if isinstance(msg_obj, dict) else (msg_obj or ""))

            locs = res.get("locations")
            phys = (locs[0].get("physicalLocation") if isinstance(locs, list) and locs and isinstance(locs[0], dict) else None) or {}
            art = phys.get("artifactLocation") if isinstance(phys, dict) else None
            reg = phys.get("region") if isinstance(phys, dict) else None
            uri = normalize_sarif_uri(art.get("uri") if isinstance(art, dict) else None)
            start_line = _parse_sarif_region_int(reg, "startLine", path)
            start_col = _parse_sarif_region_int(reg, "startColumn", path)

            findings.append(
                SarifFinding(
                    rule_id=rule_id,
                    level=level,
                    uri=uri,
                    start_line=start_line,
                    start_col=start_col,
                    message=msg,
                    tool_name=tool_name,
                )
            )
    return doc, findings


def cmd_sarif_summary(args: argparse.Namespace) -> int:
    all_findings: list[SarifFinding] = []
    try:
        for raw_p in args.sarif_files:
            _, fnds = parse_sarif_document(Path(raw_p))
            all_findings.extend(fnds)
    except ScanGuardError as exc:
        print(json.dumps({"passed": False, "error": str(exc)}) if args.json else f"error: {exc}", file=sys.stderr)
        return exc.exit_code

    by_level: dict[str, int] = {"error": 0, "warning": 0, "note": 0, "none": 0}
    by_rule: dict[str, int] = {}
    for f in all_findings:
        by_level[f.level] = by_level.get(f.level, 0) + 1
        if f.level != "none":
            by_rule[f.rule_id] = by_rule.get(f.rule_id, 0) + 1

    failed_gate = False
    if args.fail_on == "error" and by_level.get("error", 0) > 0:
        failed_gate = True
    elif args.fail_on == "warning" and (by_level.get("error", 0) + by_level.get("warning", 0)) > 0:
        failed_gate = True

    payload = {
        "passed": not failed_gate,
        "files_parsed": len(args.sarif_files),
        "total_findings": sum(v for k, v in by_level.items() if k != "none"),
        "by_level": by_level,
        "top_rules": dict(sorted(by_rule.items(), key=lambda kv: (-kv[1], kv[0]))[:25]),
    }
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(
            f"SARIF_SUMMARY ({len(args.sarif_files)} file(s)): "
            f"error={by_level.get('error', 0)}, warning={by_level.get('warning', 0)}, "
            f"note={by_level.get('note', 0)}"
        )
    return 1 if failed_gate else 0


def cmd_sarif_merge(args: argparse.Namespace) -> int:
    failed_set = {Path(p).resolve() for p in (args.failed_scan or [])}
    valid_inputs = [Path(p) for p in args.sarif_files if Path(p).resolve() not in failed_set]
    if not valid_inputs:
        msg = "0 non-failed SARIF inputs remain to merge (refusing vacuous 0-finding output)"
        print(f"error: {msg}", file=sys.stderr)
        return 1

    merged_rules_by_id: dict[str, dict[str, Any]] = {}
    merged_results: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str, int, int, str]] = set()
    tool_names: list[str] = []

    try:
        for inp in valid_inputs:
            doc, _ = parse_sarif_document(inp)
            for run in doc.get("runs") or []:
                if not isinstance(run, dict):
                    continue
                driver = (run.get("tool") or {}).get("driver") or {}
                tname = str(driver.get("name") or "scanner")
                if tname not in tool_names:
                    tool_names.append(tname)
                for r in driver.get("rules") or []:
                    if isinstance(r, dict) and r.get("id") and r["id"] not in merged_rules_by_id:
                        merged_rules_by_id[r["id"]] = r
                for res in run.get("results") or []:
                    if not isinstance(res, dict):
                        continue
                    if _is_result_suppressed(res):
                        continue
                    rule = _find_sarif_rule(res, run)
                    eff_level = resolve_sarif_level(res, run)
                    rule_id = _resolve_rule_id(res, run, rule)
                    locs = res.get("locations")
                    phys = (
                        locs[0].get("physicalLocation")
                        if isinstance(locs, list) and locs and isinstance(locs[0], dict)
                        else None
                    ) or {}
                    art = phys.get("artifactLocation") if isinstance(phys, dict) else None
                    reg = phys.get("region") if isinstance(phys, dict) else None
                    norm_uri = normalize_sarif_uri(art.get("uri") if isinstance(art, dict) else None)
                    sline = _parse_sarif_region_int(reg, "startLine", inp)
                    scol = _parse_sarif_region_int(reg, "startColumn", inp)
                    msg_obj = res.get("message")
                    msg_txt = str(msg_obj.get("text") if isinstance(msg_obj, dict) else (msg_obj or ""))
                    dkey = (
                        rule_id,
                        norm_uri,
                        sline,
                        scol,
                        hashlib.sha256(msg_txt.encode("utf-8")).hexdigest()[:16],
                    )
                    if dkey in seen_keys:
                        continue
                    seen_keys.add(dkey)
                    cloned = json.loads(json.dumps(res))
                    cloned["ruleId"] = rule_id
                    cloned["level"] = eff_level
                    cloned.pop("ruleIndex", None)
                    if isinstance(art, dict):
                        cloned["locations"][0]["physicalLocation"]["artifactLocation"]["uri"] = norm_uri
                    merged_results.append(cloned)
    except ScanGuardError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.exit_code

    if args.verify_semgrep_json:
        sg_path = Path(args.verify_semgrep_json)
        try:
            sg_doc = json.loads(sg_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            print(f"error: cannot read Semgrep JSON {sg_path}: {exc}", file=sys.stderr)
            return 1
        sg_triples = {
            (
                str(item.get("check_id") or ""),
                normalize_sarif_uri(item.get("path")),
                int((item.get("start") or {}).get("line") or 0),
            )
            for item in (sg_doc.get("results") or [])
            if isinstance(item, dict)
        }
        sarif_triples = {
            (
                r["ruleId"],
                normalize_sarif_uri(
                    (((r.get("locations") or [{}])[0].get("physicalLocation") or {}).get("artifactLocation") or {}).get("uri")
                ),
                int(
                    ((((r.get("locations") or [{}])[0].get("physicalLocation") or {}).get("region") or {}).get("startLine"))
                    or 0
                ),
            )
            for r in merged_results
        }
        missing_in_sarif = sorted(sg_triples - sarif_triples)
        if missing_in_sarif:
            print(
                f"error: {len(missing_in_sarif)} Semgrep JSON finding(s) missing from merged SARIF: "
                f"{missing_in_sarif[:5]}",
                file=sys.stderr,
            )
            return 1

    out_doc = {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "+".join(tool_names) if tool_names else "merged-static-scan",
                        "rules": [merged_rules_by_id[k] for k in sorted(merged_rules_by_id)],
                    }
                },
                "results": merged_results,
            }
        ],
    }
    out_path = Path(args.output)
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = out_path.with_suffix(out_path.suffix + ".tmp")
        tmp_path.write_text(json.dumps(out_doc, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_path, out_path)
    except OSError as exc:
        print(f"error: cannot write merged SARIF {out_path}: {exc}", file=sys.stderr)
        return 1
    print(f"SARIF_MERGE: wrote {out_path} ({len(merged_results)} deduplicated results across {len(valid_inputs)} input(s))")
    return 0


def _index_strongest_by_location(
    findings: Sequence[SarifFinding],
) -> dict[tuple[str, str, int, int], SarifFinding]:
    """Keep the highest-severity finding per location key, independent of input order."""
    indexed: dict[tuple[str, str, int, int], SarifFinding] = {}
    for f in findings:
        if f.level == "none":
            continue
        prev = indexed.get(f.location_key)
        if prev is None or _SARIF_LEVEL_RANK.get(f.level, 2) > _SARIF_LEVEL_RANK.get(prev.level, 2):
            indexed[f.location_key] = f
    return indexed


def cmd_sarif_diff(args: argparse.Namespace) -> int:
    try:
        _, base_findings = parse_sarif_document(Path(args.baseline))
        _, cur_findings = parse_sarif_document(Path(args.current))
    except ScanGuardError as exc:
        print(json.dumps({"passed": False, "error": str(exc)}) if args.json else f"error: {exc}", file=sys.stderr)
        return exc.exit_code

    base_keys = _index_strongest_by_location(base_findings)
    cur_keys = _index_strongest_by_location(cur_findings)

    added = [cur_keys[k] for k in sorted(set(cur_keys) - set(base_keys))]
    resolved = [base_keys[k] for k in sorted(set(base_keys) - set(cur_keys))]
    escalated: list[dict[str, Any]] = []
    for k in sorted(set(base_keys) & set(cur_keys)):
        bf = base_keys[k]
        cf = cur_keys[k]
        if _SARIF_LEVEL_RANK.get(cf.level, 2) > _SARIF_LEVEL_RANK.get(bf.level, 2):
            escalated.append(
                {
                    "rule_id": cf.rule_id,
                    "from_level": bf.level,
                    "to_level": cf.level,
                    "uri": cf.uri,
                    "start_line": cf.start_line,
                    "message": cf.message,
                }
            )

    blocking_added = [f for f in added if f.level in {"error", "warning"}]
    blocking_escalated = [e for e in escalated if e["to_level"] in {"error", "warning"}]
    blocking_count = len(blocking_added) + len(blocking_escalated)

    payload = {
        "passed": blocking_count == 0,
        "baseline_count": len(base_keys),
        "current_count": len(cur_keys),
        "added_count": len(added),
        "escalated_count": len(escalated),
        "resolved_count": len(resolved),
        "added": [
            {
                "rule_id": f.rule_id,
                "level": f.level,
                "uri": f.uri,
                "start_line": f.start_line,
                "message": f.message,
            }
            for f in added
        ],
        "escalated": escalated,
    }
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(
            f"SARIF_DIFF: baseline={len(base_keys)}, current={len(cur_keys)}, "
            f"added={len(added)}, escalated={len(escalated)} (blocking={blocking_count}), "
            f"resolved={len(resolved)}"
        )
        for f in added[:25]:
            print(f"  + [{f.level.upper()}] {f.rule_id} @ {f.uri}:{f.start_line}")
        for e in escalated[:25]:
            print(
                f"  ^ [{e['from_level'].upper()}->{e['to_level'].upper()}] "
                f"{e['rule_id']} @ {e['uri']}:{e['start_line']}"
            )
    return 0 if blocking_count == 0 else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Static-analysis database quality, oversized-file, and SARIF 2.1.0 guard."
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    p_db = sub.add_parser("codeql-db", help="Verify CodeQL database extraction non-vacuity and error ratio")
    p_db.add_argument("database", help="Path to CodeQL database directory")
    p_db.add_argument("--max-error-ratio", type=float, default=5.0, help="Max extractor error percentage (default: 5.0)")
    p_db.add_argument("--json", action="store_true")

    p_qs = sub.add_parser("codeql-suite", help="Verify a CodeQL .qls suite or query path resolves >= 1 .ql query")
    p_qs.add_argument("suite", help="Path or pack reference for `codeql resolve queries`")
    p_qs.add_argument("--codeql-bin", default="codeql", help="CodeQL CLI binary name or path")
    p_qs.add_argument("--json", action="store_true")

    p_sg = sub.add_parser("semgrep-oversized", help="Detect source files exceeding Semgrep's silent size skip ceiling")
    p_sg.add_argument("target_dir", help="Target directory or file to scan")
    p_sg.add_argument("--max-target-bytes", type=int, default=1_000_000, help="Byte threshold (default: 1000000)")
    p_sg.add_argument("--ext", help="Comma-separated file extensions override")
    p_sg.add_argument("--fail-on-oversized", action="store_true", help="Exit 1 when oversized files are present")
    p_sg.add_argument("--json", action="store_true")

    p_sum = sub.add_parser("sarif-summary", help="Summarize SARIF 2.1.0 findings with rule-inherited severity resolution")
    p_sum.add_argument("sarif_files", nargs="+", help="One or more .sarif files")
    p_sum.add_argument("--fail-on", choices=("none", "error", "warning"), default="none")
    p_sum.add_argument("--json", action="store_true")

    p_mrg = sub.add_parser("sarif-merge", help="Deduplicate and merge SARIF 2.1.0 files on full normalized POSIX paths")
    p_mrg.add_argument("sarif_files", nargs="+", help="Input .sarif files")
    p_mrg.add_argument("--output", "-o", required=True, help="Output merged .sarif path")
    p_mrg.add_argument("--failed-scan", action="append", default=[], help="Failed scan .sarif path to exclude")
    p_mrg.add_argument("--verify-semgrep-json", help="Cross-verify (ruleId, uri, startLine) parity with Semgrep JSON")

    p_dif = sub.add_parser("sarif-diff", help="Diff baseline vs current SARIF 2.1.0 findings")
    p_dif.add_argument("--baseline", required=True, help="Baseline .sarif file")
    p_dif.add_argument("--current", required=True, help="Current .sarif file")
    p_dif.add_argument("--json", action="store_true")

    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    dispatch = {
        "codeql-db": cmd_codeql_db,
        "codeql-suite": cmd_codeql_suite,
        "semgrep-oversized": cmd_semgrep_oversized,
        "sarif-summary": cmd_sarif_summary,
        "sarif-merge": cmd_sarif_merge,
        "sarif-diff": cmd_sarif_diff,
    }
    return dispatch[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
