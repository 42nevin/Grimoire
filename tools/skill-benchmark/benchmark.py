#!/usr/bin/env python3
"""Offline CLI for empirical skill benchmarking: token budgets, hygiene, suite validation, and report rendering.

Usage:
  python3 tools/skill-benchmark/benchmark.py audit --suite tools/skill-benchmark/suites/engineering-four-skills.json [--baseline HEAD]
  uv run --with tiktoken python3 tools/skill-benchmark/benchmark.py audit --suite tools/skill-benchmark/suites/engineering-four-skills.json --baseline 57d7643
  python3 tools/skill-benchmark/benchmark.py validate-suite --suite tools/skill-benchmark/suites/engineering-four-skills.json
  python3 tools/skill-benchmark/benchmark.py report --input tools/skill-benchmark/results/latest.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
DEFAULT_PORTABILITY_PATTERNS = [
    (r"/Users/[A-Za-z0-9._-]+/", "hardcoded macOS user home path"),
    (r"/home/[A-Za-z0-9._-]+/", "hardcoded Linux user home path"),
    (r"[A-Za-z]:\\Users\\[A-Za-z0-9._-]+\\", "hardcoded Windows user home path"),
]


class Tokenizer:
    def __init__(self) -> None:
        self.mode = "regex_fallback"
        self._o2 = None
        self._cl = None
        try:
            import tiktoken  # type: ignore

            self._o2 = tiktoken.get_encoding("o200k_base")
            self._cl = tiktoken.get_encoding("cl100k_base")
            self.mode = "tiktoken"
        except Exception:
            pass

    def count(self, text: str) -> tuple[int, int]:
        if self._o2 is not None and self._cl is not None:
            return len(self._o2.encode(text)), len(self._cl.encode(text))
        approx = len(re.findall(r"[A-Za-z0-9_]+|[^\sA-Za-z0-9_]", text))
        return approx, approx


def split_frontmatter(text: str) -> tuple[str, str]:
    m = re.match(r"^---\n(.*?\n)---\n(.*)$", text, re.S)
    return (m.group(1), m.group(2)) if m else ("", text)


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


def git_read(repo: Path, ref: str, rel_path: str) -> str | None:
    proc = subprocess.run(
        ["git", "-C", str(repo), "show", f"{ref}:{rel_path}"],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return None
    return proc.stdout


def load_suite(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or "skills" not in data:
        raise ValueError(f"Invalid suite file (missing 'skills'): {path}")
    return data


def discover_repo_root(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit).resolve()
    here = Path(__file__).resolve()
    for p in [here.parent, *here.parents]:
        if (p / ".git").exists():
            return p
    return Path.cwd().resolve()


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

    skills = suite.get("skills", {})
    if not isinstance(skills, dict) or not skills:
        errors.append("'skills' must be a non-empty object")
    for key, cfg in skills.items():
        files = cfg.get("files", [])
        if not files or not files[0].endswith("SKILL.md"):
            errors.append(f"skill '{key}': first file must be SKILL.md")
        for rel in files:
            if not (repo / rel).is_file():
                errors.append(f"skill '{key}': missing file {rel}")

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
        rubric = sc.get("rubric", [])
        if not rubric:
            errors.append(f"scenario '{sk}' has empty rubric")
        seen_cids: set[str] = set()
        for r in rubric:
            cid = r.get("id", "")
            if not cid or cid in seen_cids or not r.get("description"):
                errors.append(f"scenario '{sk}': invalid or duplicate rubric item {cid!r}")
            seen_cids.add(cid)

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
    tok = Tokenizer()
    forbid = load_forbid_patterns(args.forbid_regex or [], args.forbid_file)

    metrics: list[FileMetric] = []
    hygiene_errors: list[str] = []
    cross_link_errors: list[str] = []

    for sk, cfg in suite["skills"].items():
        skill_name = cfg["name"]
        companions = cfg.get("companion_skills", [])
        for idx, rel in enumerate(cfg["files"]):
            abs_p = repo / rel
            if not abs_p.is_file():
                hygiene_errors.append(f"Missing file: {rel}")
                continue
            new_text = abs_p.read_text(encoding="utf-8")
            is_entry = rel.endswith("SKILL.md")
            n_o2, n_cl = tok.count(new_text)
            fm_new, _ = split_frontmatter(new_text) if is_entry else ("", new_text)
            fm_n_o2 = tok.count(fm_new)[0] if is_entry else 0

            fm_old_o2: int | None = None
            o_o2 = o_cl = o_b = o_l = None
            if args.baseline:
                old_text = git_read(repo, args.baseline, rel)
                if old_text is not None:
                    o_o2, o_cl = tok.count(old_text)
                    o_b = len(old_text.encode("utf-8"))
                    o_l = old_text.count("\n")
                    if is_entry:
                        fm_old, _ = split_frontmatter(old_text)
                        fm_old_o2 = tok.count(fm_old)[0]

            metrics.append(
                FileMetric(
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
            )

            # Frontmatter, relative reference links, and companion cross-links on SKILL.md
            if is_entry:
                fm_fields = parse_frontmatter_fields(fm_new)
                if fm_fields.get("name") != skill_name:
                    hygiene_errors.append(
                        f"{rel}: frontmatter name {fm_fields.get('name')!r} != expected {skill_name!r}"
                    )
                if not fm_fields.get("description"):
                    hygiene_errors.append(f"{rel}: missing frontmatter description")
                for ref_match in re.findall(r"`(references/[A-Za-z0-9_./-]+\.md)`", new_text):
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

    # Print table
    has_base = bool(args.baseline) and any(m.old_o2 is not None for m in metrics)
    print(f"Tokenizer: {tok.mode}" + (f" | Baseline: {args.baseline}" if has_base else ""))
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

    if has_base:
        print("-" * 136)
        print(
            f"{f'TOTAL ({len(metrics)} files)':<82} {tot_o_o2:>6} {tot_n_o2:>6} {fmt_pct(tot_n_o2, tot_o_o2):>7} "
            f"{tot_n_cl:>6} {tot_o_b:>7} {tot_n_b:>7} {tot_n_l:>5}"
        )
        print(f"{'  - Always-loaded frontmatter':<82} {fm_o:>6} {fm_n:>6} {fmt_pct(fm_n, fm_o):>7}")
        print(f"{'  - On-activation SKILL.md':<82} {sk_o:>6} {sk_n:>6} {fmt_pct(sk_n, sk_o):>7}")
        print(f"{'  - On-demand references/':<82} {ref_o:>6} {ref_n:>6} {fmt_pct(ref_n, ref_o):>7}")
    else:
        print("-" * 112)
        print(f"{f'TOTAL ({len(metrics)} files)':<82} {tot_n_o2:>6} {tot_n_cl:>6} {tot_n_b:>7} {tot_n_l:>5}")
        print(f"{'  - Always-loaded frontmatter':<82} {fm_n:>6}")
        print(f"{'  - On-activation SKILL.md':<82} {sk_n:>6}")
        print(f"{'  - On-demand references/':<82} {ref_n:>6}")

    print("\nHYGIENE_AUDIT:", "PASS (0 issues)" if not hygiene_errors else f"FAIL ({len(hygiene_errors)} issues)")
    for e in hygiene_errors:
        print(f"  - {e}")
    print("CROSS_LINK_AUDIT:", "PASS (all companion links present)" if not cross_link_errors else f"FAIL ({len(cross_link_errors)} issues)")
    for e in cross_link_errors:
        print(f"  - {e}")

    if args.json:
        payload = {
            "schema_version": SCHEMA_VERSION,
            "suite": suite.get("name"),
            "tokenizer": tok.mode,
            "baseline": args.baseline,
            "totals": {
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
            },
            "files": [m.__dict__ for m in metrics],
            "hygiene_errors": hygiene_errors,
            "cross_link_errors": cross_link_errors,
        }
        out_p = Path(args.json)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"Wrote JSON report: {out_p}")

    return 1 if (hygiene_errors or cross_link_errors) else 0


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
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
