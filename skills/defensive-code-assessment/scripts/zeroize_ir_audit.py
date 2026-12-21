#!/usr/bin/env python3
"""LLVM IR, Rust MIR, and CFG dominator verifier for secret zeroization audits.

Provides four mechanical subcommands using only the Python 3 standard library:
  1. `cfg`      — Build per-function basic-block control-flow graphs from LLVM IR (.ll)
                  and compute fixpoint dominators `Dom(n) = {n} U (intersect Dom(p))`
                  to verify whether secure wipe blocks dominate every reachable return
                  (`NOT_DOMINATING_EXITS`, `MISSING_SOURCE_ZEROIZE`).
  2. `ir`       — Inspect SSA LLVM IR (.ll) functions for volatile vs non-volatile
                  `llvm.memset` (`NON_VOLATILE_WIPE` eligible for Dead Store Elimination),
                  `store volatile`, secure wipe calls, unrolled zero-store loops (`4+`),
                  stack `alloca` retention, and `phi` register promotion.
  3. `diff-ir`  — Normalize and diff 2+ LLVM IR files across optimization levels
                  (e.g. `O0.ll O1.ll O2.ll`) to pinpoint the exact level where wipe calls
                  or volatile zero stores disappear (`OPTIMIZED_AWAY_ZEROIZE`).
  4. `diff-mir` — Normalize and diff 2+ Rust MIR dumps (`O0.mir O2.mir`) to detect
                  elided `zeroize` calls, `write_volatile`, or `drop_in_place` glue.
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

SECURE_WIPE_SYMBOLS = (
    "explicit_bzero",
    "memset_s",
    "OPENSSL_cleanse",
    "sodium_memzero",
    "SecureZeroMemory",
    "RtlSecureZeroMemory",
    "zeroize",
    "volatile_set_memory",
    "write_volatile",
)

WIPE_SYMBOL_RE = re.compile(
    r"(?:" + "|".join(re.escape(sym) for sym in SECURE_WIPE_SYMBOLS) + r")",
    re.IGNORECASE,
)

IR_DEFINE_RE = re.compile(r"^\s*define\b[^{]*@(\"[^\"]+\"|[A-Za-z0-9_$.]+)\s*\(([^)]*)\)[^{]*\{\s*$")
IR_LABEL_RE = re.compile(r"^([A-Za-z0-9_$.]+):\s*(?:;.*)?$")
IR_BR_UNCOND_RE = re.compile(r"\bbr\s+label\s+%([A-Za-z0-9_$.]+)")
IR_BR_COND_RE = re.compile(
    r"\bbr\s+i1\s+[^,]+,\s*label\s+%([A-Za-z0-9_$.]+),\s*label\s+%([A-Za-z0-9_$.]+)"
)
IR_SWITCH_TARGET_RE = re.compile(r"label\s+%([A-Za-z0-9_$.]+)")
IR_INVOKE_RE = re.compile(
    r"\bto\s+label\s+%([A-Za-z0-9_$.]+)\s+unwind\s+label\s+%([A-Za-z0-9_$.]+)"
)
IR_MEMSET_RE = re.compile(r"@llvm\.memset\.[^(]+\((.+)\)")
IR_STORE_VOLATILE_RE = re.compile(r"\bstore\s+volatile\b")
IR_STORE_ZERO_RE = re.compile(r"\bstore\b(?!\s+volatile)\s+\S+\s+(?:0|zeroinitializer)\s*,")
IR_ALLOCA_RE = re.compile(r"^\s*(%[A-Za-z0-9_$.]+)\s*=\s*alloca\b")
IR_PHI_RE = re.compile(r"^\s*(%[A-Za-z0-9_$.]+)\s*=\s*phi\b")

MIR_FN_RE = re.compile(r"^\s*fn\s+([A-Za-z0-9_:<>, $&'\"\[\]]+?)\s*\([^)]*\)\s*->[^{]+\{\s*$")


@dataclass
class BasicBlock:
    name: str
    instructions: list[str] = field(default_factory=list)
    succs: list[str] = field(default_factory=list)
    is_return: bool = False
    has_secure_wipe: bool = False
    has_nonvolatile_wipe: bool = False


@dataclass
class IrFunction:
    name: str
    entry: str
    blocks: dict[str, BasicBlock]


def _classify_ir_wipe_line(line: str) -> tuple[bool, bool]:
    """Return `(is_secure_wipe, is_nonvolatile_wipe)` for one LLVM IR instruction."""
    if IR_STORE_VOLATILE_RE.search(line):
        return True, False
    m_memset = IR_MEMSET_RE.search(line)
    if m_memset:
        args_str = m_memset.group(1)
        # LLVM 7+: final parameter is `i1 <isvolatile>` (`i1 true` vs `i1 false`).
        if re.search(r",\s*i1\s+true\b", args_str):
            return True, False
        return False, True
    if "call" in line or "invoke" in line:
        if WIPE_SYMBOL_RE.search(line):
            return True, False
        if re.search(r"@_?memset\b", line):
            return False, True
    return False, False


def parse_llvm_ir_functions(ir_text: str, func_filter: str | None = None) -> list[IrFunction]:
    fn_re = re.compile(func_filter) if func_filter else None
    functions: list[IrFunction] = []
    lines = ir_text.splitlines()
    idx = 0
    while idx < len(lines):
        m_def = IR_DEFINE_RE.match(lines[idx])
        if not m_def:
            idx += 1
            continue
        fn_name = m_def.group(1).strip('"')
        idx += 1
        body_lines: list[str] = []
        depth = 1
        while idx < len(lines) and depth > 0:
            ln = lines[idx]
            code_only = ln.split(";", 1)[0]
            depth += code_only.count("{") - code_only.count("}")
            if depth > 0:
                body_lines.append(ln)
            idx += 1

        if fn_re and not fn_re.search(fn_name):
            continue

        blocks: dict[str, BasicBlock] = {}
        block_order: list[str] = []
        current_block: BasicBlock | None = None

        for raw in body_lines:
            stripped = raw.strip()
            if not stripped or stripped.startswith(";"):
                continue
            m_lbl = IR_LABEL_RE.match(stripped)
            if m_lbl:
                bname = m_lbl.group(1)
                current_block = BasicBlock(name=bname)
                blocks[bname] = current_block
                block_order.append(bname)
                continue
            if current_block is None:
                current_block = BasicBlock(name="entry")
                blocks["entry"] = current_block
                block_order.append("entry")
            code = stripped.split(";", 1)[0].strip()
            current_block.instructions.append(code)
            sec_w, nonvol_w = _classify_ir_wipe_line(code)
            if sec_w:
                current_block.has_secure_wipe = True
            if nonvol_w:
                current_block.has_nonvolatile_wipe = True

        for b in blocks.values():
            if not b.instructions:
                continue
            term = b.instructions[-1]
            # Multi-line switch terminators span several lines; inspect trailing instructions too.
            tail_joined = " ".join(b.instructions[-min(len(b.instructions), 12) :])
            if re.match(r"^ret\b", term):
                b.is_return = True
            elif m_cond := IR_BR_COND_RE.search(term):
                b.succs = [m_cond.group(1), m_cond.group(2)]
            elif m_un := IR_BR_UNCOND_RE.search(term):
                b.succs = [m_un.group(1)]
            elif "switch " in tail_joined:
                b.succs = list(dict.fromkeys(IR_SWITCH_TARGET_RE.findall(tail_joined)))
            for ins in b.instructions:
                if m_inv := IR_INVOKE_RE.search(ins):
                    for target in (m_inv.group(1), m_inv.group(2)):
                        if target not in b.succs:
                            b.succs.append(target)

        if block_order:
            functions.append(IrFunction(name=fn_name, entry=block_order[0], blocks=blocks))
    return functions


def compute_dominators(fn: IrFunction) -> tuple[set[str], dict[str, set[str]], dict[str, list[str]]]:
    """Return `(reachable_blocks, dom_sets, preds)` via iterative fixpoint solver."""
    reachable: set[str] = set()
    stack = [fn.entry]
    while stack:
        cur = stack.pop()
        if cur in reachable or cur not in fn.blocks:
            continue
        reachable.add(cur)
        for nxt in fn.blocks[cur].succs:
            if nxt in fn.blocks and nxt not in reachable:
                stack.append(nxt)

    preds: dict[str, list[str]] = {b: [] for b in reachable}
    for b in reachable:
        for s in fn.blocks[b].succs:
            if s in reachable:
                preds[s].append(b)

    dom: dict[str, set[str]] = {
        b: ({fn.entry} if b == fn.entry else set(reachable)) for b in reachable
    }
    changed = True
    while changed:
        changed = False
        for b in sorted(reachable):
            if b == fn.entry:
                continue
            pred_sets = [dom[p] for p in preds[b]]
            new_dom = {b} | (set.intersection(*pred_sets) if pred_sets else set())
            if new_dom != dom[b]:
                dom[b] = new_dom
                changed = True
    return reachable, dom, preds


def _wipe_dominates_block(
    target: str,
    fn: IrFunction,
    wipe_blocks: set[str],
    preds: dict[str, list[str]],
    reachable: set[str],
) -> bool:
    """True iff every path from `fn.entry` to `target` passes through at least one `wipe_blocks` node."""
    if fn.entry in wipe_blocks or target in wipe_blocks:
        return True
    # BFS from entry avoiding wipe_blocks: if target is still reachable, an unwiped path exists.
    visited: set[str] = set()
    queue = [fn.entry]
    while queue:
        cur = queue.pop()
        if cur in visited or cur in wipe_blocks:
            continue
        if cur == target:
            return False
        visited.add(cur)
        for nxt in fn.blocks[cur].succs:
            if nxt in reachable and nxt not in visited:
                queue.append(nxt)
    return True


def cmd_cfg(args: argparse.Namespace) -> int:
    ir_path = Path(args.ir_file)
    if not ir_path.is_file():
        print(f"error: file not found: {ir_path}", file=sys.stderr)
        return 1
    fns = parse_llvm_ir_functions(ir_path.read_text(encoding="utf-8", errors="replace"), args.func)
    if not fns:
        msg = f"0 LLVM IR functions matched in {ir_path}"
        print(json.dumps({"passed": False, "error": msg}) if args.json else f"error: {msg}", file=sys.stderr)
        return 1

    results: list[dict[str, Any]] = []
    any_failure = False
    for fn in fns:
        reachable, dom, preds = compute_dominators(fn)
        return_blocks = sorted(b for b in reachable if fn.blocks[b].is_return)
        wipe_blocks = {b for b in reachable if fn.blocks[b].has_secure_wipe}
        nonvol_blocks = sorted(b for b in reachable if fn.blocks[b].has_nonvolatile_wipe)

        unwiped_returns = [
            rb
            for rb in return_blocks
            if not _wipe_dominates_block(rb, fn, wipe_blocks, preds, reachable)
        ]
        if not wipe_blocks:
            verdict = "MISSING_SOURCE_ZEROIZE"
            any_failure = True
        elif unwiped_returns:
            verdict = "NOT_DOMINATING_EXITS"
            any_failure = True
        else:
            verdict = "DOMINATES_ALL_EXITS"

        results.append(
            {
                "function": fn.name,
                "verdict": verdict,
                "reachable_blocks": len(reachable),
                "return_blocks": return_blocks,
                "secure_wipe_blocks": sorted(wipe_blocks),
                "nonvolatile_wipe_blocks": nonvol_blocks,
                "unwiped_return_blocks": unwiped_returns,
                "entry_dominators_sample": {b: sorted(dom[b]) for b in return_blocks},
            }
        )

    payload = {"passed": not any_failure, "file": str(ir_path), "functions": results}
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        for r in results:
            print(
                f"[{r['verdict']}] {r['function']}: "
                f"blocks={r['reachable_blocks']} returns={r['return_blocks']} "
                f"secure_wipes={r['secure_wipe_blocks']} unwiped_returns={r['unwiped_return_blocks']}"
            )
            if r["nonvolatile_wipe_blocks"]:
                print(
                    f"  WARN: non-volatile memset in blocks {r['nonvolatile_wipe_blocks']} "
                    f"(vulnerable to Dead Store Elimination)"
                )
    return 1 if any_failure else 0


def cmd_ir(args: argparse.Namespace) -> int:
    ir_path = Path(args.ir_file)
    if not ir_path.is_file():
        print(f"error: file not found: {ir_path}", file=sys.stderr)
        return 1
    fns = parse_llvm_ir_functions(ir_path.read_text(encoding="utf-8", errors="replace"), args.func)
    if not fns:
        msg = f"0 LLVM IR functions matched in {ir_path}"
        print(json.dumps({"passed": False, "error": msg}) if args.json else f"error: {msg}", file=sys.stderr)
        return 1

    summaries: list[dict[str, Any]] = []
    any_issue = False
    for fn in fns:
        secure_calls: list[str] = []
        volatile_stores = 0
        nonvolatile_wipes: list[str] = []
        allocas: list[str] = []
        phis: list[str] = []
        unrolled_zero_runs = 0

        for blk in fn.blocks.values():
            zero_streak = 0
            for ins in blk.instructions:
                if m_al := IR_ALLOCA_RE.match(ins):
                    allocas.append(m_al.group(1))
                if m_phi := IR_PHI_RE.match(ins):
                    phis.append(m_phi.group(1))
                if IR_STORE_VOLATILE_RE.search(ins):
                    volatile_stores += 1
                    zero_streak = 0
                    continue
                sec_w, nonvol_w = _classify_ir_wipe_line(ins)
                if sec_w:
                    secure_calls.append(ins)
                if nonvol_w:
                    nonvolatile_wipes.append(ins)
                if IR_STORE_ZERO_RE.search(ins):
                    zero_streak += 1
                    if zero_streak == 4:
                        unrolled_zero_runs += 1
                else:
                    zero_streak = 0

        flags: list[str] = []
        if nonvolatile_wipes or unrolled_zero_runs > 0:
            flags.append("NON_VOLATILE_WIPE")
        if allocas and not secure_calls and volatile_stores == 0:
            flags.append("STACK_RETENTION_CANDIDATE")
        if phis and not allocas and not secure_calls and volatile_stores == 0:
            flags.append("REGISTER_PROMOTION_CANDIDATE")
        if "NON_VOLATILE_WIPE" in flags:
            any_issue = True

        summaries.append(
            {
                "function": fn.name,
                "flags": flags,
                "alloca_count": len(allocas),
                "phi_count": len(phis),
                "secure_wipe_count": len(secure_calls) + volatile_stores,
                "volatile_store_count": volatile_stores,
                "nonvolatile_wipe_count": len(nonvolatile_wipes),
                "unrolled_nonvolatile_zero_runs": unrolled_zero_runs,
            }
        )

    payload = {"passed": not any_issue, "file": str(ir_path), "functions": summaries}
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        for s in summaries:
            flag_str = ",".join(s["flags"]) if s["flags"] else "CLEAN"
            print(
                f"[{flag_str}] {s['function']}: allocas={s['alloca_count']} "
                f"phis={s['phi_count']} secure_wipes={s['secure_wipe_count']} "
                f"nonvolatile_wipes={s['nonvolatile_wipe_count']} "
                f"unrolled_zero_runs={s['unrolled_nonvolatile_zero_runs']}"
            )
    return 1 if any_issue else 0


def _normalize_ir_lines(text: str, *, func_filter: str | None) -> tuple[list[str], int]:
    """Normalize LLVM IR for cross-opt comparison and count surviving zeroize operations."""
    fns = parse_llvm_ir_functions(text, func_filter)
    norm_lines: list[str] = []
    wipe_count = 0
    for fn in fns:
        norm_lines.append(f"define @{fn.name} {{")
        for bname, blk in fn.blocks.items():
            norm_lines.append(f"{bname}:")
            for ins in blk.instructions:
                cleaned = re.sub(r",\s*!(?:dbg|tbaa|alias\.scope|noalias)\s+![0-9]+", "", ins)
                cleaned = re.sub(r"\s+#[0-9]+\b", "", cleaned).strip()
                norm_lines.append(f"  {cleaned}")
                sec_w, nonvol_w = _classify_ir_wipe_line(cleaned)
                if sec_w or nonvol_w:
                    wipe_count += 1
        norm_lines.append("}")
    return norm_lines, wipe_count


MIR_WIPE_RE = re.compile(
    r"(?:zeroize|write_volatile|volatile_set_memory|explicit_bzero|memset_s|drop_in_place)",
    re.IGNORECASE,
)


def _normalize_mir_lines(text: str, *, func_filter: str | None) -> tuple[list[str], int, int]:
    """Normalize Rust MIR dump and return `(lines, wipe_markers, drop_glue_markers)`."""
    fn_re = re.compile(func_filter) if func_filter else None
    lines = text.splitlines()
    norm: list[str] = []
    wipe_count = 0
    drop_count = 0
    keep = True
    depth = 0

    for raw in lines:
        stripped = raw.strip()
        if not stripped or stripped.startswith("//"):
            continue
        if depth == 0:
            m_fn = MIR_FN_RE.match(raw)
            if m_fn:
                fn_name = m_fn.group(1).strip()
                keep = bool(not fn_re or fn_re.search(fn_name))
                depth = raw.count("{") - raw.count("}")
                if keep:
                    norm.append(f"fn {fn_name} {{")
                continue
        else:
            depth += raw.count("{") - raw.count("}")
            if not keep:
                continue
            cleaned = re.split(r"\s*//", stripped, maxsplit=1)[0].strip()
            if not cleaned:
                continue
            norm.append(f"  {cleaned}" if cleaned != "}" else "}")
            if MIR_WIPE_RE.search(cleaned):
                if "drop_in_place" in cleaned:
                    drop_count += 1
                else:
                    wipe_count += 1
            elif cleaned.startswith("drop("):
                drop_count += 1
    return norm, wipe_count, drop_count


def _run_multi_level_diff(
    paths: Sequence[str], *, mode: str, func_filter: str | None, emit_json: bool
) -> int:
    if len(paths) < 2:
        print("error: provide at least 2 files ordered from lower to higher optimization", file=sys.stderr)
        return 2

    stages: list[dict[str, Any]] = []
    norm_by_stage: list[list[str]] = []

    for raw_p in paths:
        p = Path(raw_p)
        if not p.is_file():
            print(f"error: file not found: {p}", file=sys.stderr)
            return 1
        content = p.read_text(encoding="utf-8", errors="replace")
        if mode == "ir":
            norm_lines, wipe_cnt = _normalize_ir_lines(content, func_filter=func_filter)
            drop_cnt = 0
        else:
            norm_lines, wipe_cnt, drop_cnt = _normalize_mir_lines(content, func_filter=func_filter)
        if not norm_lines:
            msg = f"0 functions matched in {p}"
            print(json.dumps({"passed": False, "error": msg}) if emit_json else f"error: {msg}", file=sys.stderr)
            return 1
        stages.append(
            {
                "file": str(p),
                "line_count": len(norm_lines),
                "wipe_markers": wipe_cnt,
                "drop_markers": drop_cnt,
            }
        )
        norm_by_stage.append(norm_lines)

    base_wipes = stages[0]["wipe_markers"]
    base_drops = stages[0]["drop_markers"]
    first_elided_stage: str | None = None
    for st in stages[1:]:
        if (base_wipes > 0 and st["wipe_markers"] < base_wipes) or (
            mode == "mir" and base_drops > 0 and st["drop_markers"] == 0 and st["wipe_markers"] == 0
        ):
            first_elided_stage = st["file"]
            break

    diffs: list[str] = []
    for i in range(len(stages) - 1):
        d = list(
            difflib.unified_diff(
                norm_by_stage[i],
                norm_by_stage[i + 1],
                fromfile=stages[i]["file"],
                tofile=stages[i + 1]["file"],
                lineterm="",
            )
        )
        if d:
            diffs.append("\n".join(d[:160]))

    verdict = "OPTIMIZED_AWAY_ZEROIZE" if first_elided_stage else "PRESERVED"
    passed = first_elided_stage is None

    if emit_json:
        print(
            json.dumps(
                {
                    "passed": passed,
                    "verdict": verdict,
                    "first_elided_stage": first_elided_stage,
                    "stages": stages,
                    "diff_excerpts": diffs,
                },
                indent=2,
                sort_keys=True,
            )
        )
    else:
        print(f"Verdict: {verdict}")
        for st in stages:
            extra = f" drops={st['drop_markers']}" if mode == "mir" else ""
            print(f"  {st['file']}: lines={st['line_count']} wipes={st['wipe_markers']}{extra}")
        if first_elided_stage:
            print(f"ALERT: zeroization markers decreased or vanished at {first_elided_stage}")
        if diffs:
            print("\n--- Unified Diff Excerpt ---")
            print("\n\n".join(diffs))
    return 0 if passed else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="CFG dominator and cross-optimization LLVM IR / Rust MIR zeroization verifier."
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    p_cfg = sub.add_parser("cfg", help="Verify wipe blocks dominate all function returns in LLVM IR (.ll)")
    p_cfg.add_argument("ir_file", help="Path to LLVM IR (.ll) file")
    p_cfg.add_argument("--func", "-f", help="Regex filter for function names")
    p_cfg.add_argument("--json", action="store_true", help="Emit JSON output")

    p_ir = sub.add_parser("ir", help="Audit SSA LLVM IR (.ll) for non-volatile wipes and stack/SSA retention")
    p_ir.add_argument("ir_file", help="Path to LLVM IR (.ll) file")
    p_ir.add_argument("--func", "-f", help="Regex filter for function names")
    p_ir.add_argument("--json", action="store_true", help="Emit JSON output")

    p_dir = sub.add_parser("diff-ir", help="Diff 2+ LLVM IR (.ll) files across optimization levels")
    p_dir.add_argument("files", nargs="+", help="Ordered .ll files (e.g. O0.ll O1.ll O2.ll)")
    p_dir.add_argument("--func", "-f", help="Regex filter for function names")
    p_dir.add_argument("--json", action="store_true", help="Emit JSON output")

    p_dmir = sub.add_parser("diff-mir", help="Diff 2+ Rust MIR (.mir) dumps across optimization levels")
    p_dmir.add_argument("files", nargs="+", help="Ordered .mir files (e.g. O0.mir O2.mir)")
    p_dmir.add_argument("--func", "-f", help="Regex filter for function names")
    p_dmir.add_argument("--json", action="store_true", help="Emit JSON output")

    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "cfg":
        return cmd_cfg(args)
    if args.cmd == "ir":
        return cmd_ir(args)
    if args.cmd == "diff-ir":
        return _run_multi_level_diff(args.files, mode="ir", func_filter=args.func, emit_json=args.json)
    if args.cmd == "diff-mir":
        return _run_multi_level_diff(args.files, mode="mir", func_filter=args.func, emit_json=args.json)
    return 2


if __name__ == "__main__":
    sys.exit(main())
