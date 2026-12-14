#!/usr/bin/env python3
"""Audit apple-workflow upstream contracts against remote HEAD and installed plugins."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any


CONTRACTS_PATH = (
    Path(__file__).resolve().parent.parent / "references" / "upstream-contracts.md"
)


def parse_upstream_inventory(text: str) -> list[dict[str, str]]:
    """Parse the Upstream inventory markdown table."""
    rows: list[dict[str, str]] = []
    in_section = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            in_section = stripped == "## Upstream inventory"
            continue
        if not in_section or not stripped.startswith("|"):
            continue
        cells = [c.strip().strip("`") for c in stripped.strip("|").split("|")]
        if len(cells) != 6 or cells[0] in ("Plugin", "---"):
            continue
        if all(set(c) <= {"-", ":"} for c in cells):
            continue
        rows.append(
            {
                "plugin": cells[0],
                "repo": cells[1],
                "subpath": cells[2],
                "branch": cells[3],
                "last_audited": cells[4],
                "last_audited_commit": cells[5],
            }
        )
    return rows


def parse_section_skill_groups(
    text: str, plugin_name: str
) -> tuple[list[str], list[str]]:
    """Extract (routed, ignored) skill names under a ### `<plugin_name>` section."""
    routed: list[str] = []
    ignored: list[str] = []
    in_section = False
    bucket: str | None = None
    heading = f"### `{plugin_name}`"
    prefix = f"{plugin_name}:"

    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("### ") or stripped.startswith("## "):
            in_section = stripped == heading
            bucket = None
            continue
        if not in_section:
            continue
        if stripped.startswith("- **Routed skill IDs**"):
            bucket = "routed"
            continue
        if stripped.startswith("- **Intentionally ignored"):
            bucket = "ignored"
            continue
        if stripped.startswith("- **"):
            bucket = None
            continue
        if bucket is None:
            continue

        match = re.match(r"^-\s+`([a-z0-9:-]+)`$", stripped)
        if not match:
            continue
        skill = match.group(1)
        if skill.startswith(prefix):
            skill = skill[len(prefix) :]
        if bucket == "routed":
            routed.append(skill)
        else:
            ignored.append(skill)

    return sorted(set(routed)), sorted(set(ignored))


def check_remote_heads(inventory: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Query remote git HEAD commits via `git ls-remote`."""
    results: list[dict[str, Any]] = []
    cache: dict[tuple[str, str], tuple[int, str, str]] = {}

    for entry in inventory:
        ref = f"refs/heads/{entry['branch']}"
        cache_key = (entry["repo"], ref)
        if cache_key not in cache:
            try:
                proc = subprocess.run(
                    ["git", "ls-remote", entry["repo"], ref],
                    capture_output=True,
                    text=True,
                    timeout=20,
                    check=False,
                )
                cache[cache_key] = (proc.returncode, proc.stdout, proc.stderr)
            except OSError as exc:
                cache[cache_key] = (-1, "", f"failed to invoke git: {exc}")

        returncode, stdout, stderr = cache[cache_key]
        if returncode != 0 or not stdout.strip():
            err = stderr.strip() or f"no ref {ref} returned"
            results.append(
                {
                    "plugin": entry["plugin"],
                    "status": "error",
                    "detail": err,
                }
            )
            continue

        remote_sha = stdout.strip().split()[0]
        recorded = entry["last_audited_commit"]
        if recorded == "unverified":
            status = "unverified"
        elif remote_sha.startswith(recorded):
            status = "up-to-date"
        else:
            status = "drifted"

        results.append(
            {
                "plugin": entry["plugin"],
                "status": status,
                "recorded_commit": recorded,
                "remote_head": remote_sha,
            }
        )
    return results


def audit_skill_collection(
    plugin_name: str,
    root: Path,
    routed_skills: list[str],
    ignored_skills: list[str],
    require_mcp: bool = False,
) -> dict[str, Any]:
    """Verify a multi-skill plugin directory against routed and ignored skill IDs."""
    issues: list[str] = []
    if not root.is_dir():
        return {
            "plugin": plugin_name,
            "ok": False,
            "issues": [f"directory not found: {root}"],
        }

    skills_root = root / "skills" if (root / "skills").is_dir() else root
    discovered = sorted(
        p.parent.name for p in skills_root.glob("*/SKILL.md") if p.is_file()
    )

    known = set(routed_skills) | set(ignored_skills)
    missing = sorted(set(routed_skills) - set(discovered))
    extra = sorted(set(discovered) - known)

    for name in missing:
        issues.append(f"missing routed skill: {plugin_name}:{name}")

    if require_mcp and (root / "skills").is_dir() and not (root / ".mcp.json").is_file():
        issues.append("missing .mcp.json (expected XcodeBuildMCP configuration)")

    return {
        "plugin": plugin_name,
        "ok": not issues,
        "issues": issues,
        "unrouted_upstream_skills": extra,
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Audit apple-workflow upstream contracts against remote HEAD and installed plugins."
    )
    parser.add_argument(
        "--check-remote",
        action="store_true",
        help="Check upstream GitHub HEAD commits via git ls-remote.",
    )
    parser.add_argument(
        "--build-macos-apps-dir",
        type=Path,
        help="Path to the installed build-macos-apps plugin (or skills) directory.",
    )
    parser.add_argument(
        "--build-ios-apps-dir",
        type=Path,
        help="Path to the installed build-ios-apps plugin (or skills) directory.",
    )
    parser.add_argument(
        "--xcode-build-opt-dir",
        type=Path,
        help="Path to the installed Xcode-Build-Optimization-Agent-Skill repo (or skills) directory.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero on remote drift or unverified commits in addition to contract failures.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Print results as JSON.",
    )
    args = parser.parse_args(argv)

    if not any(
        [
            args.check_remote,
            args.build_macos_apps_dir,
            args.build_ios_apps_dir,
            args.xcode_build_opt_dir,
        ]
    ):
        parser.print_help()
        return 2

    contracts_text = CONTRACTS_PATH.read_text(encoding="utf-8")
    inventory = parse_upstream_inventory(contracts_text)
    macos_routed, macos_ignored = parse_section_skill_groups(
        contracts_text, "build-macos-apps"
    )
    ios_routed, ios_ignored = parse_section_skill_groups(
        contracts_text, "build-ios-apps"
    )
    xcode_opt_routed, xcode_opt_ignored = parse_section_skill_groups(
        contracts_text, "xcode-build-optimization"
    )

    report: dict[str, Any] = {}
    has_failure = False

    if args.check_remote:
        remote = check_remote_heads(inventory)
        report["remote"] = remote
        for item in remote:
            if item["status"] == "error":
                has_failure = True
            elif args.strict and item["status"] in ("drifted", "unverified"):
                has_failure = True

    local_results: list[dict[str, Any]] = []
    if args.build_macos_apps_dir:
        res = audit_skill_collection(
            "build-macos-apps",
            args.build_macos_apps_dir,
            macos_routed,
            macos_ignored,
        )
        local_results.append(res)
        if not res["ok"]:
            has_failure = True

    if args.build_ios_apps_dir:
        res = audit_skill_collection(
            "build-ios-apps",
            args.build_ios_apps_dir,
            ios_routed,
            ios_ignored,
            require_mcp=True,
        )
        local_results.append(res)
        if not res["ok"]:
            has_failure = True

    if args.xcode_build_opt_dir:
        res = audit_skill_collection(
            "xcode-build-optimization",
            args.xcode_build_opt_dir,
            xcode_opt_routed,
            xcode_opt_ignored,
        )
        local_results.append(res)
        if not res["ok"]:
            has_failure = True

    if local_results:
        report["local"] = local_results

    if args.as_json:
        print(json.dumps(report, indent=2))
    else:
        if "remote" in report:
            print("Remote HEAD check:")
            for item in report["remote"]:
                if item["status"] == "error":
                    print(f"  [ERROR] {item['plugin']}: {item['detail']}")
                else:
                    print(
                        f"  [{item['status'].upper()}] {item['plugin']}: "
                        f"recorded={item['recorded_commit']} remote={item['remote_head'][:12]}"
                    )
        if "local" in report:
            print("Local contract check:")
            for item in report["local"]:
                badge = "OK" if item["ok"] else "FAIL"
                print(f"  [{badge}] {item['plugin']}")
                for issue in item["issues"]:
                    print(f"    - {issue}")
                for extra in item.get("unrouted_upstream_skills", []):
                    print(f"    - [NEW UPSTREAM] {item['plugin']}:{extra}")

    return 1 if has_failure else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
