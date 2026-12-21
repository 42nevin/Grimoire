#!/usr/bin/env python3
"""Xcode build-speed & Swift compilation diagnostics CLI (`benchmark`, `typecheck`, `spm-pins`).

Subcommands:
  benchmark   Measure clean, cached-clean (`COMPILATION_CACHE_ENABLE_CACHING`), and incremental/zero-change builds
              with `-showBuildTimingSummary` category aggregation and JSON artifact emission.
  typecheck   Run a diagnostic build with `-Xfrontend -warn-long-function-bodies` and
              `-warn-long-expression-type-checking` (plus optional `-debug-time-compilation`).
  spm-pins    Scan `project.pbxproj` for branch-pinned `XCRemoteSwiftPackageReference` dependencies.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


_TASK_COUNT_RE = re.compile(r"^(.+?)\s*\((\d+)\s+tasks?\)$")
_TYPECHECK_RE = re.compile(
    r"^(?P<file>.+?):(?P<line>\d+):(?P<col>\d+): warning: "
    r"(?P<kind>instance method|global function|getter|type-check|expression) "
    r"'?(?P<name>[^']*?)'?\s+took\s+(?P<ms>\d+)ms\s+to\s+type-check"
)
_EXPRESSION_RE = re.compile(
    r"^(?P<file>.+?):(?P<line>\d+):(?P<col>\d+): warning: "
    r"expression took\s+(?P<ms>\d+)ms\s+to\s+type-check"
)
_FILE_TIME_RE = re.compile(r"^\s*(?P<seconds>\d+(?:\.\d+)?)\s+seconds\s+.*\s+compiling\s+(?P<file>\S+)")
_PKG_REF_RE = re.compile(
    r"(/\*\s*XCRemoteSwiftPackageReference\s+\"(?P<name>[^\"]+)\"\s*\*/\s*=\s*\{[^}]*?"
    r"repositoryURL\s*=\s*\"(?P<url>[^\"]+)\"[^}]*?"
    r"requirement\s*=\s*\{(?P<req>[^}]*)\})",
    re.DOTALL,
)
_KIND_RE = re.compile(r"kind\s*=\s*(\w+)\s*;")
_BRANCH_RE = re.compile(r"branch\s*=\s*\"?([A-Za-z0-9_./-]+)\"?\s*;")


def _add_common_xcode_args(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--workspace", help="Path to .xcworkspace")
    group.add_argument("--project", help="Path to .xcodeproj")
    parser.add_argument("--scheme", required=True, help="Xcode scheme to build")
    parser.add_argument("--configuration", default="Debug", help="Build configuration (default: Debug)")
    parser.add_argument("--destination", help="xcodebuild -destination selector")
    parser.add_argument("--derived-data-path", help="DerivedData directory override")
    parser.add_argument("--output-dir", default=".build-benchmark", help="Artifact output directory")
    parser.add_argument(
        "--extra-arg",
        action="append",
        default=[],
        help="Extra xcodebuild argument (repeatable)",
    )


def _command_base(args: argparse.Namespace) -> list[str]:
    cmd = ["xcodebuild"]
    if args.workspace:
        cmd.extend(["-workspace", args.workspace])
    if args.project:
        cmd.extend(["-project", args.project])
    cmd.extend(["-scheme", args.scheme, "-configuration", args.configuration])
    if args.destination:
        cmd.extend(["-destination", args.destination])
    if args.derived_data_path:
        cmd.extend(["-derivedDataPath", args.derived_data_path])
    cmd.extend(args.extra_arg)
    return cmd


def _shell_join(parts: list[str]) -> str:
    return " ".join(subprocess.list2cmdline([part]) for part in parts)


def _run_command(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True)


def parse_timing_summary(output: str) -> list[dict[str, Any]]:
    categories: dict[str, float] = {}
    task_counts: dict[str, int] = {}
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        for suffix in (" seconds", " second", " sec"):
            if not line.endswith(suffix):
                continue
            trimmed = line[: -len(suffix)]
            if "|" in trimmed:
                name_part, _, seconds_text = trimmed.rpartition("|")
            else:
                name_part, _, seconds_text = trimmed.rpartition(" ")
            try:
                seconds = float(seconds_text.strip())
            except ValueError:
                continue
            cleaned_name = name_part.replace("  ", " ").strip(" -:")
            if len(cleaned_name) < 3:
                continue
            m_count = _TASK_COUNT_RE.match(cleaned_name)
            if m_count:
                base_name, count = m_count.group(1).strip(), int(m_count.group(2))
            else:
                base_name, count = cleaned_name, None
            categories[base_name] = categories.get(base_name, 0.0) + seconds
            if count is not None:
                task_counts[base_name] = task_counts.get(base_name, 0) + count
            break

    result: list[dict[str, Any]] = []
    for name, seconds in sorted(categories.items(), key=lambda item: item[1], reverse=True):
        entry: dict[str, Any] = {"name": name, "seconds": round(seconds, 3)}
        if name in task_counts:
            entry["task_count"] = task_counts[name]
        result.append(entry)
    return result


def _stats_for(runs: list[dict[str, Any]]) -> dict[str, float | int]:
    durations = [float(r["duration_seconds"]) for r in runs if r.get("success")]
    if not durations:
        return {
            "count": 0,
            "min_seconds": 0.0,
            "max_seconds": 0.0,
            "median_seconds": 0.0,
            "average_seconds": 0.0,
        }
    return {
        "count": len(durations),
        "min_seconds": round(min(durations), 3),
        "max_seconds": round(max(durations), 3),
        "median_seconds": round(statistics.median(durations), 3),
        "average_seconds": round(statistics.fmean(durations), 3),
    }


def _detect_compilation_caching(base_cmd: list[str]) -> bool:
    res = _run_command([*base_cmd, "-showBuildSettings"])
    if res.returncode != 0:
        return False
    for line in res.stdout.splitlines():
        stripped = line.strip()
        if stripped.startswith("COMPILATION_CACHE_ENABLE_CACHING") and "=" in stripped:
            return stripped.split("=", 1)[1].strip() == "YES"
    return False


def _measure_build(
    base_cmd: list[str],
    artifact_stem: str,
    output_dir: Path,
    build_type: str,
    run_index: int,
) -> dict[str, Any]:
    build_cmd = [*base_cmd, "build", "-showBuildTimingSummary"]
    started = time.perf_counter()
    res = _run_command(build_cmd)
    elapsed = round(time.perf_counter() - started, 3)
    combined = res.stdout + res.stderr
    log_path = output_dir / f"{artifact_stem}-{build_type}-{run_index}.log"
    log_path.write_text(combined, encoding="utf-8")
    return {
        "id": f"{build_type}-{run_index}",
        "build_type": build_type,
        "duration_seconds": elapsed,
        "success": res.returncode == 0,
        "exit_code": res.returncode,
        "command": _shell_join(build_cmd),
        "raw_log_path": str(log_path),
        "timing_summary_categories": parse_timing_summary(combined),
    }


def cmd_benchmark(args: argparse.Namespace) -> int:
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    artifact_stem = f"{timestamp}-{args.scheme.replace(' ', '-').lower()}"
    base_cmd = _command_base(args)

    if not args.skip_warmup:
        for step in (["build"], ["clean"], ["build"]):
            proc = _run_command([*base_cmd, *step])
            if proc.returncode != 0:
                sys.stderr.write(proc.stdout + proc.stderr)
                return proc.returncode

    runs: dict[str, list[dict[str, Any]]] = {"clean": [], "incremental": []}
    for idx in range(1, args.repeats + 1):
        clean_res = _run_command([*base_cmd, "clean"])
        (output_dir / f"{artifact_stem}-clean-prep-{idx}.log").write_text(
            clean_res.stdout + clean_res.stderr, encoding="utf-8"
        )
        if clean_res.returncode != 0:
            sys.stderr.write(clean_res.stdout + clean_res.stderr)
            return clean_res.returncode
        runs["clean"].append(_measure_build(base_cmd, artifact_stem, output_dir, "clean", idx))

    should_cached_clean = not args.no_cached_clean and _detect_compilation_caching(base_cmd)
    dd_path: Path | None = None
    owns_temp_dd = False
    cached_cmd = list(base_cmd)
    if should_cached_clean:
        if args.derived_data_path:
            dd_path = Path(args.derived_data_path)
        else:
            dd_path = Path(tempfile.mkdtemp(prefix="xcode-bench-dd-"))
            owns_temp_dd = True
            cached_cmd.extend(["-derivedDataPath", str(dd_path)])
        warmup = _run_command([*cached_cmd, "build"])
        if warmup.returncode != 0:
            sys.stderr.write("Warning: cached-clean warmup failed; skipping cached-clean runs.\n")
            should_cached_clean = False
            if owns_temp_dd and dd_path is not None:
                shutil.rmtree(dd_path, ignore_errors=True)

    if should_cached_clean and dd_path is not None:
        runs["cached_clean"] = []
        for idx in range(1, args.repeats + 1):
            shutil.rmtree(dd_path, ignore_errors=True)
            runs["cached_clean"].append(_measure_build(cached_cmd, artifact_stem, output_dir, "cached-clean", idx))
        if owns_temp_dd:
            shutil.rmtree(dd_path, ignore_errors=True)

    touch_path: Path | None = None
    if args.touch_file:
        touch_path = Path(args.touch_file)
        if not touch_path.exists():
            sys.stderr.write(f"--touch-file path does not exist: {touch_path}\n")
            return 1
        inc_label = "incremental"
    else:
        inc_label = "zero-change"

    for idx in range(1, args.repeats + 1):
        if touch_path is not None:
            touch_path.touch()
        runs["incremental"].append(_measure_build(base_cmd, artifact_stem, output_dir, inc_label, idx))

    summary: dict[str, Any] = {
        "clean": _stats_for(runs["clean"]),
        "incremental": _stats_for(runs["incremental"]),
    }
    if "cached_clean" in runs:
        summary["cached_clean"] = _stats_for(runs["cached_clean"])

    ver_res = _run_command(["xcodebuild", "-version"])
    xcode_ver = ver_res.stdout.strip() if ver_res.returncode == 0 else "unknown"

    artifact = {
        "schema_version": "1.2.0" if "cached_clean" in runs else "1.1.0",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "build": {
            "entrypoint": "workspace" if args.workspace else "project",
            "path": args.workspace or args.project,
            "scheme": args.scheme,
            "configuration": args.configuration,
            "destination": args.destination or "",
            "derived_data_path": args.derived_data_path or "",
            "command": _shell_join(base_cmd),
        },
        "environment": {
            "host": platform.node(),
            "macos_version": platform.platform(),
            "xcode_version": xcode_ver,
            "cwd": os.getcwd(),
        },
        "runs": runs,
        "summary": summary,
        "notes": [f"touch-file: {args.touch_file}"] if args.touch_file else [],
    }
    artifact_path = output_dir / f"{artifact_stem}.json"
    artifact_path.write_text(json.dumps(artifact, indent=2) + "\n", encoding="utf-8")

    print(f"Saved benchmark artifact: {artifact_path}")
    print(f"Clean median: {summary['clean']['median_seconds']}s")
    if "cached_clean" in summary:
        print(f"Cached clean median: {summary['cached_clean']['median_seconds']}s")
    title = "Incremental" if args.touch_file else "Zero-change"
    print(f"{title} median: {summary['incremental']['median_seconds']}s")
    return 0


def parse_typecheck_diagnostics(output: str) -> list[dict[str, Any]]:
    warnings: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for raw_line in output.splitlines():
        line = raw_line.strip()
        m_tc = _TYPECHECK_RE.match(line)
        if m_tc:
            key = (m_tc.group("file"), m_tc.group("line"), m_tc.group("col"), "function-body")
            if key not in seen:
                seen.add(key)
                warnings.append(
                    {
                        "file": m_tc.group("file"),
                        "line": int(m_tc.group("line")),
                        "column": int(m_tc.group("col")),
                        "duration_ms": int(m_tc.group("ms")),
                        "kind": "function-body",
                        "name": m_tc.group("name"),
                    }
                )
            continue
        m_expr = _EXPRESSION_RE.match(line)
        if m_expr:
            key = (m_expr.group("file"), m_expr.group("line"), m_expr.group("col"), "expression")
            if key not in seen:
                seen.add(key)
                warnings.append(
                    {
                        "file": m_expr.group("file"),
                        "line": int(m_expr.group("line")),
                        "column": int(m_expr.group("col")),
                        "duration_ms": int(m_expr.group("ms")),
                        "kind": "expression",
                        "name": "",
                    }
                )
    warnings.sort(key=lambda w: w["duration_ms"], reverse=True)
    return warnings


def parse_file_timings(output: str) -> list[dict[str, Any]]:
    timings: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw_line in output.splitlines():
        m_ft = _FILE_TIME_RE.match(raw_line.strip())
        if m_ft:
            filepath = m_ft.group("file")
            if filepath not in seen:
                seen.add(filepath)
                timings.append({"file": filepath, "duration_seconds": float(m_ft.group("seconds"))})
    timings.sort(key=lambda t: t["duration_seconds"], reverse=True)
    return timings


def cmd_typecheck(args: argparse.Namespace) -> int:
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    artifact_stem = f"{timestamp}-{args.scheme.replace(' ', '-').lower()}"
    base_cmd = _command_base(args)

    if not args.skip_clean:
        clean = _run_command([*base_cmd, "clean"])
        if clean.returncode != 0:
            sys.stderr.write(clean.stdout + clean.stderr)
            return clean.returncode

    threshold = str(args.threshold)
    swift_flags = (
        f"$(inherited) -Xfrontend -warn-long-function-bodies={threshold} "
        f"-Xfrontend -warn-long-expression-type-checking={threshold}"
    )
    if args.per_file_timing:
        swift_flags += " -Xfrontend -debug-time-compilation"

    stats_dir: Path | None = None
    if args.stats_output:
        stats_dir = output_dir / f"{artifact_stem}-stats"
        stats_dir.mkdir(parents=True, exist_ok=True)
        swift_flags += f" -Xfrontend -stats-output-dir -Xfrontend {stats_dir}"

    build_cmd = [*base_cmd, "build", "-showBuildTimingSummary", f"OTHER_SWIFT_FLAGS={swift_flags}"]
    started = time.perf_counter()
    res = _run_command(build_cmd)
    elapsed = round(time.perf_counter() - started, 3)

    combined = res.stdout + res.stderr
    log_path = output_dir / f"{artifact_stem}-diagnostics.log"
    log_path.write_text(combined, encoding="utf-8")

    warnings = parse_typecheck_diagnostics(combined)
    file_timings = parse_file_timings(combined) if args.per_file_timing else None

    artifact: dict[str, Any] = {
        "schema_version": "1.0.0",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "type": "compilation-diagnostics",
        "build": {
            "entrypoint": "workspace" if args.workspace else "project",
            "path": args.workspace or args.project,
            "scheme": args.scheme,
            "configuration": args.configuration,
            "destination": args.destination or "",
        },
        "threshold_ms": args.threshold,
        "build_duration_seconds": elapsed,
        "build_success": res.returncode == 0,
        "raw_log_path": str(log_path),
        "warnings": warnings,
        "summary": {
            "total_warnings": len(warnings),
            "function_body_warnings": sum(1 for w in warnings if w["kind"] == "function-body"),
            "expression_warnings": sum(1 for w in warnings if w["kind"] == "expression"),
            "slowest_ms": warnings[0]["duration_ms"] if warnings else 0,
        },
    }
    if file_timings is not None:
        artifact["per_file_timings"] = file_timings
    if stats_dir is not None:
        artifact["stats_dir"] = str(stats_dir)

    artifact_path = output_dir / f"{artifact_stem}-diagnostics.json"
    artifact_path.write_text(json.dumps(artifact, indent=2) + "\n", encoding="utf-8")

    print(f"Saved diagnostics artifact: {artifact_path}")
    print(f"Build {'succeeded' if res.returncode == 0 else 'failed'} in {elapsed}s")
    print(f"Found {len(warnings)} type-check warning(s) above {threshold}ms\n")
    for w in warnings[:20]:
        loc = f"{w['file']}:{w['line']}:{w['column']}"
        label = w["name"] or "(expression)"
        print(f"{w['duration_ms']:>8}ms  {w['kind']:<15}  {loc}  {label}")
    if file_timings:
        print("\nTop per-file compile times:")
        for t in file_timings[:20]:
            print(f"{t['duration_seconds']:>10.3f}s  {t['file']}")
    return 0 if res.returncode == 0 else res.returncode


def find_branch_pins(pbxproj: str) -> list[dict[str, str]]:
    pins: list[dict[str, str]] = []
    for match in _PKG_REF_RE.finditer(pbxproj):
        req = match.group("req")
        kind_m = _KIND_RE.search(req)
        if not kind_m or kind_m.group(1) != "branch":
            continue
        branch_m = _BRANCH_RE.search(req)
        pins.append(
            {
                "name": match.group("name"),
                "url": match.group("url"),
                "branch": branch_m.group(1) if branch_m else "unknown",
            }
        )
    return pins


def _check_remote_tags(url: str) -> list[str]:
    try:
        res = subprocess.run(["git", "ls-remote", "--tags", url], capture_output=True, text=True, timeout=15)
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return []
    if res.returncode != 0:
        return []
    tags: list[str] = []
    for line in res.stdout.strip().splitlines():
        ref = line.split("\t")[-1] if "\t" in line else ""
        if ref.startswith("refs/tags/") and not ref.endswith("^{}"):
            tags.append(ref.removeprefix("refs/tags/"))
    return tags


def cmd_spm_pins(args: argparse.Namespace) -> int:
    proj = Path(args.project)
    pbxproj_path = proj if proj.name == "project.pbxproj" else proj / "project.pbxproj"
    if not pbxproj_path.is_file():
        sys.stderr.write(f"Not found: {pbxproj_path}\n")
        return 1

    pins = find_branch_pins(pbxproj_path.read_text(encoding="utf-8"))
    if not pins:
        if args.json:
            print("[]")
        else:
            print("No branch-pinned SPM dependencies found.")
        return 0

    results: list[dict[str, Any]] = []
    for pin in pins:
        tags = [] if args.offline else _check_remote_tags(pin["url"])
        results.append(
            {
                "name": pin["name"],
                "url": pin["url"],
                "branch": pin["branch"],
                "tags_checked": not args.offline,
                "tags_available": len(tags) > 0,
                "latest_tags": tags[-5:] if tags else [],
            }
        )

    if args.json:
        print(json.dumps(results, indent=2))
    else:
        for r in results:
            if args.offline:
                status = "branch-pinned (offline: tag lookup skipped)"
            else:
                status = "tags available" if r["tags_available"] else "no tags (pin to exact revision)"
            latest = f" (latest: {', '.join(r['latest_tags'])})" if r["latest_tags"] else ""
            print(f"  {r['name']}: branch={r['branch']} -> {status}{latest}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Xcode build benchmark, type-check & SPM pin diagnostics.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    pb = sub.add_parser("benchmark", help="Benchmark clean, cached-clean, and incremental/zero-change builds.")
    _add_common_xcode_args(pb)
    pb.add_argument("--repeats", type=int, default=3, help="Measured runs per build mode (default: 3)")
    pb.add_argument("--skip-warmup", action="store_true", help="Skip initial validation warmup")
    pb.add_argument("--touch-file", help="Source file to touch before each incremental rebuild")
    pb.add_argument("--no-cached-clean", action="store_true", help="Skip isolated DerivedData cached-clean runs")
    pb.set_defaults(func=cmd_benchmark)

    pt = sub.add_parser("typecheck", help="Run -Xfrontend slow type-check & per-file compilation diagnostics.")
    _add_common_xcode_args(pt)
    pt.add_argument("--threshold", type=int, default=100, help="Warning threshold in ms (default: 100)")
    pt.add_argument("--skip-clean", action="store_true", help="Skip clean before diagnostic build")
    pt.add_argument("--per-file-timing", action="store_true", help="Enable -Xfrontend -debug-time-compilation")
    pt.add_argument("--stats-output", action="store_true", help="Enable -Xfrontend -stats-output-dir")
    pt.set_defaults(func=cmd_typecheck)

    ps = sub.add_parser("spm-pins", help="Find branch-pinned XCRemoteSwiftPackageReference entries in project.pbxproj.")
    ps.add_argument("--project", required=True, help="Path to .xcodeproj or project.pbxproj")
    ps.add_argument("--offline", action="store_true", help="Skip remote `git ls-remote --tags` lookup")
    ps.add_argument("--json", action="store_true", help="Emit JSON array")
    ps.set_defaults(func=cmd_spm_pins)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
