#!/usr/bin/env python3
"""Offline verification helpers for Tourney manifests, blinding leaks, and paired telemetry."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from typing import Any

LEAK_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("agent_id", re.compile(r"\bagent-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)),
    ("seat_label", re.compile(r"\bseat[-_\s]?[1-9]\b", re.I)),
    (
        "model_or_vendor",
        re.compile(
            r"\b(?:openai|anthropic|google|codex|claude|gemini|opus|sonnet|haiku|gpt-\d|astra|neon|carbon|fable|puck|antigravity|magpie)\b",
            re.I,
        ),
    ),
    ("adapter_hint", re.compile(r"\b(?:intent-bridge|gemini-handoff|gemini\.app|lcu|spec-bench)\b", re.I)),
]


# Exempt only the matched noun in a known domain phrase, never the whole
# line, another identity on it, or an explicit roster/--forbid match.
DOMAIN_TERM = re.compile(
    r"\b(?:carbon(?=\s+emissions?\b)|neon(?=\s+colou?r\s+palette\b)|"
    r"opus(?=\s+(?:audio|codec)\b)|(?<=audio with )opus)\b", re.I,
)
ATTRIBUTION = re.compile(r"\b(?:by|author|model|seat|agent|vendor|generated|written|drafted|via)\b[\W_]*$", re.I)


class UsageError(Exception):
    pass


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def safe_rel_path(root: Path, raw: str) -> tuple[str, Path]:
    root_real = root.resolve(strict=True)
    candidate = (root_real / raw).resolve(strict=False)
    try:
        rel = candidate.relative_to(root_real).as_posix()
    except ValueError as exc:
        raise UsageError(f"path escapes root: {raw}") from exc
    if not rel or rel == ".":
        raise UsageError(f"path must be a file under root: {raw}")
    return rel, candidate


def aggregate_digest(entries: list[dict[str, Any]]) -> str:
    lines = "".join(f"{item['sha256']}  {item['path']}\n" for item in entries)
    return sha256_bytes(lines.encode("utf-8"))


def cmd_seal(args: argparse.Namespace) -> int:
    root = Path(args.root)
    if args.verify:
        manifest_path = Path(args.verify)
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        if data.get("schema_version") != 1 or not isinstance(data.get("entries"), list):
            raise UsageError("invalid seal manifest schema")
        errors: list[str] = []
        entries = data["entries"]
        for entry in entries:
            rel = entry.get("path")
            if not isinstance(rel, str):
                errors.append("manifest entry missing path")
                continue
            _, target = safe_rel_path(root, rel)
            if not target.is_file():
                errors.append(f"{rel}: missing file")
                continue
            raw = target.read_bytes()
            if len(raw) != entry.get("bytes"):
                errors.append(f"{rel}: byte length {len(raw)} != expected {entry.get('bytes')}")
            digest = sha256_bytes(raw)
            if digest != entry.get("sha256"):
                errors.append(f"{rel}: sha256 {digest} != expected {entry.get('sha256')}")
        expected_agg = aggregate_digest(entries)
        if data.get("aggregate_sha256") != expected_agg:
            errors.append("aggregate_sha256 mismatch")
        result = {"ok": not errors, "entries_checked": len(entries), "errors": errors}
        print(json.dumps(result))
        return 0 if result["ok"] else 1

    if not args.files:
        raise UsageError("seal requires one or more file paths or --verify")
    seen: set[str] = set()
    entries = []
    for raw_path in args.files:
        rel, target = safe_rel_path(root, raw_path)
        if rel in seen:
            raise UsageError(f"duplicate file in seal list: {rel}")
        if not target.is_file():
            raise UsageError(f"file not found: {rel}")
        seen.add(rel)
        raw = target.read_bytes()
        lines = raw.count(b"\n") + (1 if raw and not raw.endswith(b"\n") else 0)
        entries.append({"path": rel, "bytes": len(raw), "lines": lines, "sha256": sha256_bytes(raw)})
    entries.sort(key=lambda item: item["path"])
    manifest = {
        "schema_version": 1,
        "entries": entries,
        "aggregate_sha256": aggregate_digest(entries),
    }
    encoded = json.dumps(manifest, indent=2) + "\n"
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(encoded, encoding="utf-8")
    print(encoded, end="")
    return 0


def cmd_check_leaks(args: argparse.Namespace) -> int:
    rules = list(LEAK_RULES)
    for pat in args.forbid:
        try:
            rules.append(("custom", re.compile(pat, re.I)))
        except re.error as exc:
            raise UsageError(f"invalid --forbid regex {pat!r}: {exc}") from exc

    sources: list[tuple[str, str]] = []
    if args.files:
        for file_arg in args.files:
            p = Path(file_arg)
            if not p.is_file():
                raise UsageError(f"file not found: {file_arg}")
            sources.append((file_arg, p.read_text(encoding="utf-8")))
    else:
        sources.append(("<stdin>", sys.stdin.read()))

    leaks: list[dict[str, Any]] = []
    review: list[dict[str, Any]] = []
    for name, text in sources:
        for line_no, line in enumerate(text.splitlines(), 1):
            for rule_name, rx in rules:
                for match in rx.finditer(line):
                    findings = leaks
                    if rule_name == "model_or_vendor" and match[0].lower() in {"carbon", "neon", "opus"}:
                        if not ATTRIBUTION.search(line[:match.start()]):
                            if DOMAIN_TERM.match(line, match.start()):
                                continue
                            findings = review
                    findings.append({
                        "file": name,
                        "line": line_no,
                        "rule": rule_name,
                        "match": match.group(0),
                    })
    result = {"ok": not (leaks or review), "files_checked": len(sources), "leaks": leaks, "review": review}
    print(json.dumps(result))
    return 0 if result["ok"] else 1


def is_finite_nonneg(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def nearest_rank(values: list[float], quantile: float) -> float:
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(quantile * len(ordered)) - 1))
    return ordered[idx]


def cmd_check_paired(args: argparse.Namespace) -> int:
    raw = Path(args.input).read_text(encoding="utf-8") if args.input else sys.stdin.read()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise UsageError(f"invalid JSON: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("windows"), list) or not payload["windows"]:
        raise UsageError("expected JSON object with non-empty 'windows' array")

    tol = args.tolerance
    if not is_finite_nonneg(tol):
        raise UsageError("--tolerance must be finite and >= 0")

    errors: list[str] = []
    total_samples = 0
    for win_idx, win in enumerate(payload["windows"]):
        if not isinstance(win, dict):
            raise UsageError(f"window[{win_idx}] must be an object")
        name = str(win.get("name", f"window[{win_idx}]"))
        samples = win.get("samples")
        if not isinstance(samples, list) or not samples:
            errors.append(f"{name}: missing or empty samples array")
            continue
        expected = win.get("expected_samples")
        if expected is not None:
            if type(expected) is not int or expected <= 0:
                raise UsageError(f"{name}: expected_samples must be a positive int")
            if len(samples) != expected:
                errors.append(f"{name}: sample count {len(samples)} != expected {expected} (no outlier filtering)")

        totals: list[float] = []
        residuals: list[float] = []
        seen_indices: set[int] = set()
        for s_idx, sample in enumerate(samples):
            total_samples += 1
            if not isinstance(sample, dict):
                errors.append(f"{name}[{s_idx}]: sample must be an object")
                continue
            if "index" in sample:
                idx_val = sample["index"]
                if type(idx_val) is not int or idx_val < 0 or idx_val in seen_indices:
                    errors.append(f"{name}[{s_idx}]: invalid or duplicate sample index {idx_val!r}")
                else:
                    seen_indices.add(idx_val)
            total = sample.get("total")
            stages = sample.get("sub_stages")
            if not is_finite_nonneg(total):
                errors.append(f"{name}[{s_idx}]: invalid total {total!r}")
                continue
            if not isinstance(stages, list) or not stages or not all(is_finite_nonneg(v) for v in stages):
                errors.append(f"{name}[{s_idx}]: invalid sub_stages")
                continue
            stage_sum = sum(stages)
            if abs(stage_sum - total) > tol:
                errors.append(f"{name}[{s_idx}]: sub_stages sum {stage_sum} != total {total} (tol={tol})")
            totals.append(float(total))
            if "observation" in sample:
                obs = sample["observation"]
                if not is_finite_nonneg(obs) or obs > total + tol:
                    errors.append(f"{name}[{s_idx}]: observation {obs!r} outside [0, total={total}]")
                else:
                    residuals.append(float(total) - float(obs))

        if totals and "reported_quantile" in win:
            q = win.get("quantile", 0.95)
            if not (isinstance(q, (int, float)) and not isinstance(q, bool) and 0 < q <= 1):
                raise UsageError(f"{name}: quantile must be in (0, 1]")
            rep_q = win["reported_quantile"]
            if not is_finite_nonneg(rep_q):
                errors.append(f"{name}: invalid reported_quantile {rep_q!r}")
            else:
                calc_q = nearest_rank(totals, float(q))
                if abs(float(rep_q) - calc_q) > tol:
                    errors.append(f"{name}: reported_quantile {rep_q} != nearest_rank({q}) {calc_q}")

        if "reported_residual_quantile" in win:
            q = win.get("quantile", 0.95)
            if len(residuals) != len(totals) or not residuals:
                errors.append(f"{name}: reported_residual_quantile requires valid observation on every sample")
            else:
                rep_r = win["reported_residual_quantile"]
                if not is_finite_nonneg(rep_r):
                    errors.append(f"{name}: invalid reported_residual_quantile {rep_r!r}")
                else:
                    calc_r = nearest_rank(residuals, float(q))
                    if abs(float(rep_r) - calc_r) > tol:
                        errors.append(
                            f"{name}: reported_residual_quantile {rep_r} != paired residual rank({q}) {calc_r}"
                        )

    result = {
        "ok": not errors,
        "windows_checked": len(payload["windows"]),
        "samples_checked": total_samples,
        "errors": errors,
    }
    print(json.dumps(result))
    return 0 if result["ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_seal = sub.add_parser("seal", help="Generate or verify an immutable SHA-256 manifest.")
    p_seal.add_argument("--root", default=".", help="Base directory for manifest relative paths.")
    p_seal.add_argument("--out", help="Write generated manifest JSON to path.")
    p_seal.add_argument("--verify", help="Verify files against an existing manifest JSON.")
    p_seal.add_argument("files", nargs="*", help="Files relative to --root to seal.")

    p_leaks = sub.add_parser("check-leaks", help="Scan blinded artifacts for vendor/model/seat/agent leaks.")
    p_leaks.add_argument("--forbid", action="append", default=[], help="Extra case-insensitive regex to forbid.")
    p_leaks.add_argument("files", nargs="*", help="Files to scan (reads stdin if omitted).")

    p_paired = sub.add_parser("check-paired", help="Verify raw uncompacted paired sub-stage telemetry conservation.")
    p_paired.add_argument("--input", help="Path to telemetry JSON (reads stdin if omitted).")
    p_paired.add_argument("--tolerance", type=float, default=0.0, help="Numeric tolerance for float sums/ranks.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.cmd == "seal":
            return cmd_seal(args)
        if args.cmd == "check-leaks":
            return cmd_check_leaks(args)
        if args.cmd == "check-paired":
            return cmd_check_paired(args)
        raise UsageError(f"unknown subcommand: {args.cmd}")
    except UsageError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
