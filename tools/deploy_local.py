#!/usr/bin/env python3
"""Fail-closed local development & deployment CLI for Grimoire (Option A).

Keeps a local Grimoire checkout (typically `main`) as the Single Source of Truth:
  - Runs offline benchmark hygiene & specialists audits before deploying.
    Exact counts require both the tiktoken package and local encoding data.
  - Verifies `meta_skill` (`ms`) indexes `<repo>/skills` directly and detects stale
    duplicate Grimoire copies in sibling `ms` global skill paths.
  - Syncs `<repo>/specialists/*.md` <-> `~/.intent/specialists/` (with drift checks
    and pull-back support).
  - Reports optional Pi extensions and installed drift without syncing or installing them.
  - Refreshes the local `ms` index via `ms index --force`.

Usage:
  python3 tools/deploy_local.py deploy [--dry-run] [--dedup-stale] [--prune]
  python3 tools/deploy_local.py check
  python3 tools/deploy_local.py pull-specialists [--dry-run]
"""

from __future__ import annotations

import argparse
import ast
from importlib.util import find_spec
import re
import shutil
import subprocess
import sys
from pathlib import Path


def discover_repo_root(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    here = Path(__file__).resolve()
    for p in [here.parent, *here.parents]:
        if (p / "skills").is_dir() and (p / "specialists").is_dir():
            return p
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


def run_specialist_audit(repo: Path) -> str | None:
    bench = repo / "tools" / "skill-benchmark" / "benchmark.py"
    if not bench.is_file():
        return f"Missing benchmark CLI: {bench}"
    hint = ""
    if find_spec("tiktoken") is not None:
        python = [sys.executable]
    elif (uv := shutil.which("uv")) is not None:
        python = [uv, "run", "--offline", "--no-project", "--with", "tiktoken", "python"]
        hint = "\nIf the tiktoken package is not cached, prepare it via uv run --with tiktoken before deploying offline."
    else:
        return "audit-specialists requires exact tiktoken counts; install tiktoken or use uv run --with tiktoken."
    proc = subprocess.run(
        [*python, str(bench), "audit-specialists", "--repo", str(repo)],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        diagnostic = "\n".join(s.strip() for s in (proc.stdout, proc.stderr) if s.strip())
        if "SPECIALISTS_HYGIENE_AUDIT:" in proc.stdout:
            hint = ""
        return f"audit-specialists failed (exit {proc.returncode}):\n{diagnostic}{hint}"
    return None


def run_repo_audits(repo: Path) -> tuple[bool, list[str]]:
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
            )
            if proc.returncode != 0:
                errors.append(f"{subcmd} failed for {suite.name}:\n{proc.stdout.strip() or proc.stderr.strip()}")

    specialist_error = run_specialist_audit(repo)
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


def cmd_check(args: argparse.Namespace) -> int:
    repo = discover_repo_root(args.repo)
    target_dir = Path(args.specialists_dir).expanduser().resolve()
    ms_cfg = Path(args.ms_config).expanduser().resolve()
    issues: list[str] = []

    specialist_error = run_specialist_audit(repo)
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

    print(f"Repo:            {repo}")
    print(f"Specialists dir: {target_dir} (synced={len(diff['unchanged'])}, missing={len(diff['missing'])}, drifted={len(diff['modified'])}, extra={len(diff['extra'])})")
    print(f"Specialist audit (budgets, hygiene, Pi guard sentinel parity): {'FAIL' if specialist_error else 'PASS'}")
    issues.extend(report_pi_extensions(repo, args.pi_extensions_dir))
    print(f"ms config:       {ms_cfg} (global_paths={len(ms_globals)})")
    if issues:
        print(f"DEPLOY_CHECK: FAIL ({len(issues)} issue(s))")
        for item in issues:
            print(f"  - {item}")
        return 1
    print("DEPLOY_CHECK: PASS (0 issues)")
    return 0


def cmd_deploy(args: argparse.Namespace) -> int:
    repo = discover_repo_root(args.repo)
    target_dir = Path(args.specialists_dir).expanduser().resolve()
    ms_cfg = Path(args.ms_config).expanduser().resolve()
    dry = bool(args.dry_run)

    # 1. Fail-closed offline audit gate
    if not args.skip_audit:
        ok, errs = run_repo_audits(repo)
        if not ok:
            print("AUDIT FAILED — aborting local deploy (0 target files modified):")
            for err in errs:
                print(f"  - {err}")
            return 1
        print("AUDIT GATE: PASS")

    if dry:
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
            help="Compare installed Pi extensions here (default: ~/.pi/agent/extensions); never write there.",
        )

    pd = sub.add_parser("deploy", help="Run audits, sync specialists, optionally deduplicate stale copies, and refresh ms index.")
    add_common(pd)
    add_pi_extensions_dir(pd)
    pd.add_argument("--skip-audit", action="store_true", help="Skip offline benchmark/specialists audit gate.")
    pd.add_argument("--prune", action="store_true", help="Remove extra .md files in target specialists dir not in repo.")
    pd.add_argument("--dedup-stale", action="store_true", help="Remove stale duplicate Grimoire skill dirs in sibling ms global paths.")
    pd.add_argument("--skip-ms-index", action="store_true", help="Skip running `ms index --force`.")
    pd.add_argument("--dry-run", action="store_true", help="Print planned actions without writing or deleting files.")
    pd.set_defaults(func=cmd_deploy)

    pc = sub.add_parser("check", help="Check specialist audits, specialists sync, Pi extension drift, and ms config.")
    add_common(pc)
    add_pi_extensions_dir(pc)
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
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
