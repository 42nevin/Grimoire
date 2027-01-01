#!/usr/bin/env python3
"""LLVM IR, Rust MIR, and CFG dominator verifier for secret zeroization audits.

Provides four mechanical subcommands using only the Python 3 standard library:
  1. `cfg`      — Build per-function basic-block control-flow graphs from LLVM IR (.ll)
                  and compute fixpoint dominators `Dom(n) = {n} U (intersect Dom(p))`
                  to verify whether secure wipe blocks dominate every reachable normal
                  and unwind exit (`DOMINATES_ALL_EXITS`, `NOT_DOMINATING_EXITS`,
                  `MISSING_SOURCE_ZEROIZE`, `NO_REACHABLE_EXITS`).
  2. `ir`       — Inspect SSA LLVM IR (.ll) functions for volatile vs non-volatile
                  zero-fill `llvm.memset` (`NON_VOLATILE_WIPE` eligible for Dead Store
                  Elimination), `store volatile`, secure wipe calls, unrolled zero-store
                  loops (`4+`), stack `alloca` retention (`STACK_RETENTION_CANDIDATE`),
                  and `phi` register promotion (`REGISTER_PROMOTION_CANDIDATE`).
  3. `diff-ir`  — Normalize and diff 2+ LLVM IR files across optimization levels
                  (e.g. `O0.ll O1.ll O2.ll`) to pinpoint the exact level where wipe calls
                  or volatile zero stores disappear (`PRESERVED`, `OPTIMIZED_AWAY_ZEROIZE`,
                  `MISSING_BASELINE_ZEROIZE`).
  4. `diff-mir` — Normalize and diff 2+ Rust MIR dumps (`O0.mir O2.mir`) to detect
                  elided `zeroize` calls, `write_volatile`, or `drop_in_place` glue
                  (`PRESERVED`, `OPTIMIZED_AWAY_ZEROIZE`, `MISSING_BASELINE_ZEROIZE`).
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
IR_ASSIGN_PREFIX_RE = re.compile(r"^(?:%[A-Za-z0-9_$.]+\s*=\s*)?")
IR_RESUME_RE = re.compile(r"^resume\b")
IR_CLEANUPRET_CALLER_RE = re.compile(r"^cleanupret\b.*\bunwind\s+to\s+caller\b")
IR_CLEANUPRET_LABEL_RE = re.compile(r"^cleanupret\b.*\bunwind\s+label\s+%([A-Za-z0-9_$.]+)")
IR_CATCHSWITCH_CALLER_RE = re.compile(r"^catchswitch\b.*\bunwind\s+to\s+caller\b")
IR_CATCHSWITCH_RE = re.compile(r"^catchswitch\b")
IR_MEMSET_CALL_RE = re.compile(r"@_?memset\s*\((.+)\)")
IR_DEALLOC_OR_LIFETIME_RE = re.compile(r"@(?:llvm\.lifetime\.end|free|_?free|__rust_dealloc)\b")

MIR_FN_START_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:const\s+)?(?:unsafe\s+)?(?:async\s+)?fn\s+"
)


@dataclass
class BasicBlock:
    name: str
    instructions: list[str] = field(default_factory=list)
    succs: list[str] = field(default_factory=list)
    is_return: bool = False
    is_unwind_exit: bool = False
    has_secure_wipe: bool = False
    has_nonvolatile_wipe: bool = False


@dataclass
class IrFunction:
    name: str
    entry: str
    blocks: dict[str, BasicBlock]
    alloca_count: int = 0
    phi_count: int = 0
    secure_wipe_count: int = 0
    volatile_store_count: int = 0
    nonvolatile_wipe_count: int = 0
    nonvolatile_init_count: int = 0
    unrolled_nonvolatile_zero_runs: int = 0
    wipe_marker_count: int = 0


def _extract_balanced_parens(text: str, open_paren_idx: int) -> str | None:
    """Return substring inside balanced `(...)` starting at `open_paren_idx`, or None."""
    if open_paren_idx < 0 or open_paren_idx >= len(text) or text[open_paren_idx] != "(":
        return None
    depth = 0
    for idx in range(open_paren_idx, len(text)):
        ch = text[idx]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[open_paren_idx + 1 : idx]
    return None


def _extract_call_args(line: str, pattern: re.Pattern[str]) -> list[str] | None:
    m = pattern.search(line)
    if not m:
        return None
    open_idx = line.find("(", m.start())
    inner = _extract_balanced_parens(line, open_idx)
    if inner is None:
        return None
    return _split_top_level_args(inner)


def _split_top_level_args(args_str: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    for ch in args_str:
        if ch in "([{<":
            depth += 1
        elif ch in ")]}>":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if buf:
        parts.append("".join(buf).strip())
    return parts


def _extract_ir_ptr_var(arg_expr: str) -> str | None:
    m = re.search(r"(%[A-Za-z0-9_$.]+)", arg_expr)
    return m.group(1) if m else None


def _is_zero_fill_arg(arg_expr: str) -> bool:
    return bool(
        re.search(
            r"\b(?:i8|i32|i64)\s+(?:(?:noundef|signext|zeroext|inreg|range\([^)]*\))\s+)*(?:0|zeroinitializer)\b",
            arg_expr,
        )
    )


def _classify_ir_wipe_line(line: str) -> tuple[bool, bool]:
    """Return `(is_secure_wipe, is_nonvolatile_wipe)` for one LLVM IR instruction."""
    if IR_STORE_VOLATILE_RE.search(line):
        return True, False
    memset_args = _extract_call_args(line, IR_MEMSET_RE)
    if memset_args is not None:
        # Only zero-fill memsets are secret wipes; non-zero fills are never secret zeroization.
        is_zero = len(memset_args) >= 2 and _is_zero_fill_arg(memset_args[1])
        if not is_zero:
            return False, False
        # LLVM 6 (5 args) and LLVM 7+ (4 args): final parameter is `i1 <isvolatile>`.
        if len(memset_args) >= 4 and re.match(
            r"^i1\s+(?:(?:noundef|zeroext)\s+)?true\b", memset_args[-1]
        ):
            return True, False
        return False, True
    if "call" in line or "invoke" in line:
        if WIPE_SYMBOL_RE.search(line):
            return True, False
        c_memset_args = _extract_call_args(line, IR_MEMSET_CALL_RE)
        if c_memset_args is not None:
            is_zero = len(c_memset_args) >= 2 and _is_zero_fill_arg(c_memset_args[1])
            return False, is_zero
    return False, False


def _nonvolatile_wipe_target(line: str) -> str | None:
    """Extract target SSA pointer operand for a non-volatile zero-fill memset, if any."""
    memset_args = _extract_call_args(line, IR_MEMSET_RE)
    if memset_args:
        return _extract_ir_ptr_var(memset_args[0])
    c_memset_args = _extract_call_args(line, IR_MEMSET_CALL_RE)
    if c_memset_args:
        return _extract_ir_ptr_var(c_memset_args[0])
    return None


def _is_pointer_reused_after(ptr_var: str, remaining_insns: Sequence[str]) -> bool:
    """True if `ptr_var` is meaningfully used later (initialization rather than dead-store wipe)."""
    ptr_re = re.compile(re.escape(ptr_var) + r"(?![A-Za-z0-9_$.])")
    for later in remaining_insns:
        if not ptr_re.search(later):
            continue
        if IR_DEALLOC_OR_LIFETIME_RE.search(later):
            continue
        return True
    return False


def _classify_ir_instruction(ins: str, remaining_insns: Sequence[str]) -> str:
    """Classify one IR instruction into `secure`, `terminal_nonvolatile`, `reused_init`, or `neither`."""
    sec_w, nonvol_w = _classify_ir_wipe_line(ins)
    if sec_w:
        return "secure"
    if nonvol_w:
        target_ptr = _nonvolatile_wipe_target(ins)
        if target_ptr and _is_pointer_reused_after(target_ptr, remaining_insns):
            return "reused_init"
        return "terminal_nonvolatile"
    return "neither"


def _analyze_ir_function(fn: IrFunction) -> None:
    """Classify every instruction once with block + remaining-function context and populate shared facts."""
    flat_insns: list[str] = [ins for blk in fn.blocks.values() for ins in blk.instructions]
    flat_offset = 0
    alloca_count = 0
    phi_count = 0
    secure_wipe_count = 0
    volatile_store_count = 0
    nonvolatile_wipe_count = 0
    nonvolatile_init_count = 0
    unrolled_zero_runs = 0

    for blk in fn.blocks.values():
        blk.has_secure_wipe = False
        blk.has_nonvolatile_wipe = False
        zero_streak = 0
        zero_streak_ptrs: set[str] = set()
        for idx_in_blk, ins in enumerate(blk.instructions):
            remaining = flat_insns[flat_offset + idx_in_blk + 1 :]
            if IR_ALLOCA_RE.match(ins):
                alloca_count += 1
            if IR_PHI_RE.match(ins):
                phi_count += 1
            kind = _classify_ir_instruction(ins, remaining)
            if kind == "secure":
                blk.has_secure_wipe = True
                secure_wipe_count += 1
                if IR_STORE_VOLATILE_RE.search(ins):
                    volatile_store_count += 1
                    zero_streak = 0
                    zero_streak_ptrs.clear()
                    continue
            elif kind == "terminal_nonvolatile":
                blk.has_nonvolatile_wipe = True
                nonvolatile_wipe_count += 1
            elif kind == "reused_init":
                nonvolatile_init_count += 1

            if IR_STORE_ZERO_RE.search(ins):
                zero_streak += 1
                store_parts = ins.split(",", 1)
                if len(store_parts) == 2:
                    ptr_var = _extract_ir_ptr_var(store_parts[1])
                    if ptr_var:
                        zero_streak_ptrs.add(ptr_var)
                if zero_streak == 4:
                    reused = bool(zero_streak_ptrs) and all(
                        _is_pointer_reused_after(p, remaining) for p in zero_streak_ptrs
                    )
                    if not reused:
                        unrolled_zero_runs += 1
                        blk.has_nonvolatile_wipe = True
            else:
                zero_streak = 0
                zero_streak_ptrs.clear()
        flat_offset += len(blk.instructions)

    fn.alloca_count = alloca_count
    fn.phi_count = phi_count
    fn.secure_wipe_count = secure_wipe_count
    fn.volatile_store_count = volatile_store_count
    fn.nonvolatile_wipe_count = nonvolatile_wipe_count
    fn.nonvolatile_init_count = nonvolatile_init_count
    fn.unrolled_nonvolatile_zero_runs = unrolled_zero_runs
    fn.wipe_marker_count = secure_wipe_count + nonvolatile_wipe_count + unrolled_zero_runs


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

        for b in blocks.values():
            if not b.instructions:
                continue
            term = b.instructions[-1]
            term_op = IR_ASSIGN_PREFIX_RE.sub("", term, count=1)
            # Multi-line switch terminators span several lines; inspect trailing instructions too.
            tail_joined = " ".join(b.instructions[-min(len(b.instructions), 12) :])
            if re.match(r"^ret\b", term_op):
                b.is_return = True
            elif IR_RESUME_RE.match(term_op) or IR_CLEANUPRET_CALLER_RE.match(term_op):
                b.is_unwind_exit = True
            elif m_cret := IR_CLEANUPRET_LABEL_RE.match(term_op):
                b.succs = [m_cret.group(1)]
            elif IR_CATCHSWITCH_RE.match(term_op):
                if IR_CATCHSWITCH_CALLER_RE.match(term_op):
                    b.is_unwind_exit = True
                b.succs = list(dict.fromkeys(IR_SWITCH_TARGET_RE.findall(term_op)))
            elif m_cond := IR_BR_COND_RE.search(term_op):
                b.succs = [m_cond.group(1), m_cond.group(2)]
            elif m_un := IR_BR_UNCOND_RE.search(term_op):
                b.succs = [m_un.group(1)]
            elif "switch " in tail_joined:
                b.succs = list(dict.fromkeys(IR_SWITCH_TARGET_RE.findall(tail_joined)))
            for ins in b.instructions:
                if m_inv := IR_INVOKE_RE.search(ins):
                    for target in (m_inv.group(1), m_inv.group(2)):
                        if target not in b.succs:
                            b.succs.append(target)

        if block_order:
            fn = IrFunction(name=fn_name, entry=block_order[0], blocks=blocks)
            _analyze_ir_function(fn)
            functions.append(fn)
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


def _evaluate_cfg_functions(fns: Sequence[IrFunction]) -> tuple[bool, list[dict[str, Any]]]:
    """Run CFG exit-dominance analysis across parsed IR functions; returns `(all_passed, results)`."""
    results: list[dict[str, Any]] = []
    any_failure = False
    for fn in fns:
        reachable, dom, preds = compute_dominators(fn)
        return_blocks = sorted(b for b in reachable if fn.blocks[b].is_return)
        unwind_exit_blocks = sorted(b for b in reachable if fn.blocks[b].is_unwind_exit)
        exit_blocks = sorted(set(return_blocks) | set(unwind_exit_blocks))
        wipe_blocks = {b for b in reachable if fn.blocks[b].has_secure_wipe}
        nonvol_blocks = sorted(b for b in reachable if fn.blocks[b].has_nonvolatile_wipe)

        unwiped_returns = [
            rb
            for rb in return_blocks
            if not _wipe_dominates_block(rb, fn, wipe_blocks, preds, reachable)
        ]
        unwiped_exits = [
            eb
            for eb in exit_blocks
            if not _wipe_dominates_block(eb, fn, wipe_blocks, preds, reachable)
        ]
        if not wipe_blocks:
            verdict = "MISSING_SOURCE_ZEROIZE"
            any_failure = True
        elif not exit_blocks:
            verdict = "NO_REACHABLE_EXITS"
            any_failure = True
        elif unwiped_exits:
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
                "unwind_exit_blocks": unwind_exit_blocks,
                "exit_blocks": exit_blocks,
                "secure_wipe_blocks": sorted(wipe_blocks),
                "nonvolatile_wipe_blocks": nonvol_blocks,
                "unwiped_return_blocks": unwiped_returns,
                "unwiped_exit_blocks": unwiped_exits,
                "entry_dominators_sample": {b: sorted(dom[b]) for b in exit_blocks},
            }
        )
    return (not any_failure), results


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

    all_passed, results = _evaluate_cfg_functions(fns)
    any_failure = not all_passed

    payload = {"passed": not any_failure, "file": str(ir_path), "functions": results}
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        for r in results:
            print(
                f"[{r['verdict']}] {r['function']}: "
                f"blocks={r['reachable_blocks']} exits={r['exit_blocks']} "
                f"secure_wipes={r['secure_wipe_blocks']} unwiped_exits={r['unwiped_exit_blocks']}"
            )
            if r["nonvolatile_wipe_blocks"]:
                print(
                    f"  WARN: non-volatile zero-fill memset in blocks {r['nonvolatile_wipe_blocks']} "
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
        flags: list[str] = []
        if fn.nonvolatile_wipe_count > 0 or fn.unrolled_nonvolatile_zero_runs > 0:
            flags.append("NON_VOLATILE_WIPE")
        if fn.alloca_count > 0 and fn.secure_wipe_count == 0:
            flags.append("STACK_RETENTION_CANDIDATE")
        if fn.phi_count > 0 and fn.alloca_count == 0 and fn.secure_wipe_count == 0:
            flags.append("REGISTER_PROMOTION_CANDIDATE")
        if "NON_VOLATILE_WIPE" in flags:
            any_issue = True

        summaries.append(
            {
                "function": fn.name,
                "flags": flags,
                "alloca_count": fn.alloca_count,
                "phi_count": fn.phi_count,
                "secure_wipe_count": fn.secure_wipe_count,
                "volatile_store_count": fn.volatile_store_count,
                "nonvolatile_wipe_count": fn.nonvolatile_wipe_count,
                "nonvolatile_init_count": fn.nonvolatile_init_count,
                "unrolled_nonvolatile_zero_runs": fn.unrolled_nonvolatile_zero_runs,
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


def _normalize_ir_lines(
    text: str, *, func_filter: str | None
) -> tuple[list[str], int, int, dict[str, dict[str, Any]]]:
    """Normalize LLVM IR for cross-opt comparison.

    Returns `(norm_lines, total_wipe_count, secure_wipe_count, per_fn_info)`.
    """
    fns = parse_llvm_ir_functions(text, func_filter)
    norm_lines: list[str] = []
    wipe_count = 0
    secure_wipe_count = 0
    for fn in fns:
        wipe_count += fn.wipe_marker_count
        secure_wipe_count += fn.secure_wipe_count
        norm_lines.append(f"define @{fn.name} {{")
        for bname, blk in fn.blocks.items():
            norm_lines.append(f"{bname}:")
            for ins in blk.instructions:
                cleaned = re.sub(r",\s*!(?:dbg|tbaa|alias\.scope|noalias)\s+![0-9]+", "", ins)
                cleaned = re.sub(r"\s+#[0-9]+\b", "", cleaned).strip()
                norm_lines.append(f"  {cleaned}")
        norm_lines.append("}")
    _, cfg_results = _evaluate_cfg_functions(fns)
    per_fn_info: dict[str, dict[str, Any]] = {}
    for fn, r in zip(fns, cfg_results):
        per_fn_info[fn.name] = {
            "verdict": r["verdict"],
            "wipe_markers": fn.wipe_marker_count,
            "secure_wipe_markers": fn.secure_wipe_count,
        }
    return norm_lines, wipe_count, secure_wipe_count, per_fn_info


MIR_WIPE_CALL_RE = re.compile(
    r"(?:zeroize|write_volatile|volatile_set_memory|explicit_bzero|memset_s|drop_in_place)\b[^;]*\(",
    re.IGNORECASE,
)


def _strip_mir_comments_and_strings(line: str) -> str:
    """Strip `//` line comments and double-quoted string literals for accurate brace counting."""
    out: list[str] = []
    in_str = False
    escaped = False
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == "/" and i + 1 < n and line[i + 1] == "/":
            break
        if ch == '"':
            in_str = True
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _extract_mir_fn_name(header: str) -> str | None:
    """Extract MIR function name from a header containing `fn <name>(...) ... {`."""
    m = MIR_FN_START_RE.match(header)
    if not m:
        return None
    rest = header[m.end() :]
    # Find the parameter-list '(' outside angle brackets `<...>`.
    angle_depth = 0
    paren_idx = -1
    for idx, ch in enumerate(rest):
        if ch == "<":
            angle_depth += 1
        elif ch == ">" and angle_depth > 0:
            angle_depth -= 1
        elif ch == "(" and angle_depth == 0:
            paren_idx = idx
            break
    if paren_idx <= 0:
        return None
    name = rest[:paren_idx].strip()
    return name or None


def _normalize_mir_lines(text: str, *, func_filter: str | None) -> tuple[list[str], int, int, list[str]]:
    """Normalize Rust MIR dump and return `(lines, wipe_markers, drop_glue_markers, parse_errors)`."""
    fn_re = re.compile(func_filter) if func_filter else None
    lines = text.splitlines()
    norm: list[str] = []
    wipe_count = 0
    drop_count = 0
    parse_errors: list[str] = []
    keep = True
    depth = 0
    pending_header: list[str] = []

    for line_no, raw in enumerate(lines, start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("//"):
            continue
        code_for_braces = _strip_mir_comments_and_strings(raw)
        brace_delta = code_for_braces.count("{") - code_for_braces.count("}")

        if depth == 0:
            if pending_header:
                pending_header.append(stripped)
                joined = " ".join(pending_header)
                if "{" in code_for_braces:
                    fn_name = _extract_mir_fn_name(joined)
                    pending_header = []
                    if not fn_name:
                        parse_errors.append(f"line {line_no}: unmatched MIR fn header: {joined[:120]}")
                        continue
                    keep = bool(not fn_re or fn_re.search(fn_name))
                    depth = brace_delta
                    if keep:
                        norm.append(f"fn {fn_name} {{")
                elif stripped.endswith(";"):
                    pending_header = []
                continue

            if MIR_FN_START_RE.match(raw):
                if "{" in code_for_braces:
                    fn_name = _extract_mir_fn_name(raw)
                    if not fn_name:
                        parse_errors.append(f"line {line_no}: unmatched MIR fn header: {stripped[:120]}")
                        continue
                    keep = bool(not fn_re or fn_re.search(fn_name))
                    depth = brace_delta
                    if keep:
                        norm.append(f"fn {fn_name} {{")
                elif not stripped.endswith(";"):
                    pending_header = [stripped]
                continue
        else:
            depth += brace_delta
            if depth < 0:
                parse_errors.append(f"line {line_no}: unbalanced closing brace in MIR")
                depth = 0
                continue
            if not keep:
                continue
            cleaned = re.split(r"\s*//", stripped, maxsplit=1)[0].strip()
            if not cleaned:
                continue
            norm.append(f"  {cleaned}" if cleaned != "}" else "}")
            # Strip string literals before matching wipe/drop calls so `const "zeroize"` is never counted.
            code_no_strings = code_for_braces.strip()
            if MIR_WIPE_CALL_RE.search(code_no_strings):
                if "drop_in_place" in code_no_strings:
                    drop_count += 1
                else:
                    wipe_count += 1
            elif code_no_strings.startswith("drop("):
                drop_count += 1

    if pending_header:
        parse_errors.append(f"unterminated MIR fn header: {' '.join(pending_header)[:120]}")
    if depth != 0:
        parse_errors.append(f"unclosed MIR function body (remaining brace depth {depth})")
    return norm, wipe_count, drop_count, parse_errors


def _run_multi_level_diff(
    paths: Sequence[str], *, mode: str, func_filter: str | None, emit_json: bool
) -> int:
    if len(paths) < 2:
        print("error: provide at least 2 files ordered from lower to higher optimization", file=sys.stderr)
        return 2

    stages: list[dict[str, Any]] = []
    norm_by_stage: list[list[str]] = []

    per_fn_by_stage: list[dict[str, dict[str, Any]]] = []

    for raw_p in paths:
        p = Path(raw_p)
        if not p.is_file():
            print(f"error: file not found: {p}", file=sys.stderr)
            return 1
        content = p.read_text(encoding="utf-8", errors="replace")
        if mode == "ir":
            norm_lines, wipe_cnt, sec_wipe_cnt, per_fn = _normalize_ir_lines(
                content, func_filter=func_filter
            )
            drop_cnt = 0
        else:
            norm_lines, wipe_cnt, drop_cnt, parse_errors = _normalize_mir_lines(
                content, func_filter=func_filter
            )
            sec_wipe_cnt = wipe_cnt
            per_fn = {}
            if parse_errors:
                msg = f"MIR parse errors in {p}: {'; '.join(parse_errors)}"
                print(
                    json.dumps({"passed": False, "error": msg, "parse_errors": parse_errors})
                    if emit_json
                    else f"error: {msg}",
                    file=sys.stderr,
                )
                return 1
        if not norm_lines:
            msg = f"0 functions matched in {p}"
            print(json.dumps({"passed": False, "error": msg}) if emit_json else f"error: {msg}", file=sys.stderr)
            return 1
        stage_rec: dict[str, Any] = {
            "file": str(p),
            "line_count": len(norm_lines),
            "wipe_markers": wipe_cnt,
            "secure_wipe_markers": sec_wipe_cnt,
            "drop_markers": drop_cnt,
        }
        stages.append(stage_rec)
        norm_by_stage.append(norm_lines)
        per_fn_by_stage.append(per_fn)

    base_wipes = stages[0]["wipe_markers"]
    base_secure = stages[0]["secure_wipe_markers"]
    base_drops = stages[0]["drop_markers"]
    baseline_wipe_fns = sorted(
        fname for fname, info in per_fn_by_stage[0].items() if info["wipe_markers"] > 0
    ) if mode == "ir" else []
    has_baseline_evidence = (
        bool(baseline_wipe_fns) if mode == "ir" else (base_wipes > 0 or base_drops > 0)
    )

    if mode == "ir":
        # Scope CFG exit-dominance checks ONLY to baseline wipe-bearing functions so
        # unrelated non-secret helpers (e.g. `sum`) in the same module do not false-fail.
        for st, pf in zip(stages, per_fn_by_stage):
            cfg_fails: list[str] = []
            for fname in baseline_wipe_fns:
                info = pf.get(fname)
                if info is None:
                    cfg_fails.append(f"{fname}:MISSING_FUNCTION")
                elif info["verdict"] != "DOMINATES_ALL_EXITS":
                    cfg_fails.append(f"{fname}:{info['verdict']}")
            st["cfg_passed"] = len(cfg_fails) == 0
            st["cfg_failures"] = cfg_fails

    first_elided_stage: str | None = None
    cfg_regression_stage: str | None = None
    if has_baseline_evidence:
        for idx, st in enumerate(stages[1:], start=1):
            if mode == "ir":
                pf = per_fn_by_stage[idx]
                elided = False
                for fname in baseline_wipe_fns:
                    base_info = per_fn_by_stage[0][fname]
                    cur_info = pf.get(fname)
                    if cur_info is None:
                        elided = True
                        break
                    if cur_info["wipe_markers"] < base_info["wipe_markers"]:
                        elided = True
                        break
                    if base_info["secure_wipe_markers"] > 0 and cur_info["secure_wipe_markers"] < base_info["secure_wipe_markers"]:
                        elided = True
                        break
                if elided:
                    first_elided_stage = st["file"]
                    break
            else:
                if base_wipes > 0 and st["wipe_markers"] < base_wipes:
                    first_elided_stage = st["file"]
                    break
                if base_drops > 0 and st["drop_markers"] < base_drops and st["wipe_markers"] <= base_wipes:
                    first_elided_stage = st["file"]
                    break
    if mode == "ir" and has_baseline_evidence:
        for st in stages:
            if not st.get("cfg_passed", True):
                cfg_regression_stage = st["file"]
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

    if not has_baseline_evidence:
        verdict = "MISSING_BASELINE_ZEROIZE"
        passed = False
    elif first_elided_stage:
        verdict = "OPTIMIZED_AWAY_ZEROIZE"
        passed = False
    elif cfg_regression_stage:
        verdict = "NOT_DOMINATING_EXITS"
        passed = False
    else:
        verdict = "PRESERVED"
        passed = True

    if emit_json:
        print(
            json.dumps(
                {
                    "passed": passed,
                    "verdict": verdict,
                    "first_elided_stage": first_elided_stage,
                    "cfg_regression_stage": cfg_regression_stage,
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
            extra = f" drops={st['drop_markers']}" if mode == "mir" else f" secure={st['secure_wipe_markers']} cfg_ok={st['cfg_passed']}"
            print(f"  {st['file']}: lines={st['line_count']} wipes={st['wipe_markers']}{extra}")
        if not has_baseline_evidence:
            print(
                f"ALERT: baseline {stages[0]['file']} has 0 zeroization markers; "
                "cannot verify preservation"
            )
        elif first_elided_stage:
            print(f"ALERT: zeroization markers decreased, lost volatility, or vanished at {first_elided_stage}")
        elif cfg_regression_stage:
            print(f"ALERT: CFG exit-dominance check failed at {cfg_regression_stage}")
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
