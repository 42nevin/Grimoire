#!/usr/bin/env python3
"""Offline unit and CLI tests for skills/defensive-code-assessment/scripts/."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
DEF_SCRIPTS = REPO_ROOT / "skills" / "defensive-code-assessment" / "scripts"
ZEROIZE_PATH = DEF_SCRIPTS / "zeroize_ir_audit.py"
CT_ASM_PATH = DEF_SCRIPTS / "ct_asm_analyzer.py"


def _load_mod(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class ZeroizeIrAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mod = _load_mod("zeroize_ir_audit", ZEROIZE_PATH)

    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(ZEROIZE_PATH), *args],
            capture_output=True,
            text=True,
        )

    def test_cfg_dominates_all_exits_positive(self) -> None:
        ir = """
define i32 @wipe_ok(ptr %buf, i1 %flag) {
entry:
  br i1 %flag, label %early, label %late
early:
  call void @explicit_bzero(ptr %buf, i64 32)
  ret i32 1
late:
  call void @llvm.memset.p0.i64(ptr %buf, i8 0, i64 32, i1 true)
  ret i32 0
}
"""
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "ok.ll"
            p.write_text(ir, encoding="utf-8")
            proc = self._run_cli("cfg", str(p), "--json")
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            data = json.loads(proc.stdout)
            self.assertTrue(data["passed"])
            self.assertEqual(data["functions"][0]["verdict"], "DOMINATES_ALL_EXITS")

    def test_cfg_fails_when_no_reachable_exits(self) -> None:
        ir = """
define void @no_ret(ptr %buf) {
entry:
  call void @explicit_bzero(ptr %buf, i64 32)
  unreachable
}
"""
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "noret.ll"
            p.write_text(ir, encoding="utf-8")
            proc = self._run_cli("cfg", str(p), "--json")
            self.assertNotEqual(proc.returncode, 0)
            data = json.loads(proc.stdout)
            self.assertFalse(data["passed"])
            self.assertEqual(data["functions"][0]["verdict"], "NO_REACHABLE_EXITS")

    def test_cfg_fails_on_unwiped_unwind_exit(self) -> None:
        ir = """
define void @unwind_leak(ptr %buf) personality ptr @__gxx_personality_v0 {
entry:
  invoke void @might_throw(ptr %buf) to label %ok unwind label %lpad
ok:
  call void @explicit_bzero(ptr %buf, i64 32)
  ret void
lpad:
  %lp = landingpad { ptr, i32 } cleanup
  resume { ptr, i32 } %lp
}
"""
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "unwind.ll"
            p.write_text(ir, encoding="utf-8")
            proc = self._run_cli("cfg", str(p), "--json")
            self.assertNotEqual(proc.returncode, 0)
            data = json.loads(proc.stdout)
            self.assertFalse(data["passed"])
            fn = data["functions"][0]
            self.assertEqual(fn["verdict"], "NOT_DOMINATING_EXITS")
            self.assertIn("lpad", fn["unwind_exit_blocks"])
            self.assertIn("lpad", fn["unwiped_exit_blocks"])

    def test_cfg_passes_when_unwind_exit_also_wiped(self) -> None:
        ir = """
define void @unwind_wiped(ptr %buf) personality ptr @__gxx_personality_v0 {
entry:
  invoke void @might_throw(ptr %buf) to label %ok unwind label %lpad
ok:
  call void @explicit_bzero(ptr %buf, i64 32)
  ret void
lpad:
  %lp = landingpad { ptr, i32 } cleanup
  call void @explicit_bzero(ptr %buf, i64 32)
  resume { ptr, i32 } %lp
}
"""
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "unwind_ok.ll"
            p.write_text(ir, encoding="utf-8")
            proc = self._run_cli("cfg", str(p), "--json")
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            data = json.loads(proc.stdout)
            self.assertTrue(data["passed"])
            self.assertEqual(data["functions"][0]["verdict"], "DOMINATES_ALL_EXITS")

    def test_ir_nonvolatile_wipe_tightened_vs_unrelated_memset(self) -> None:
        ir_init_and_nonzero = """
define i32 @init_and_use() {
entry:
  %buf = alloca [64 x i8]
  call void @llvm.memset.p0.i64(ptr %buf, i8 0, i64 64, i1 false)
  %res = call i32 @process(ptr %buf)
  call void @llvm.memset.p0.i64(ptr %buf, i8 65, i64 64, i1 false)
  call void @explicit_bzero(ptr %buf, i64 64)
  ret i32 %res
}
"""
        ir_dead_nonvol_wipe = """
define void @bad_wipe(ptr %secret) {
entry:
  call void @llvm.memset.p0.i64(ptr %secret, i8 0, i64 32, i1 false)
  ret void
}
"""
        with tempfile.TemporaryDirectory() as td:
            p_ok = Path(td) / "init.ll"
            p_ok.write_text(ir_init_and_nonzero, encoding="utf-8")
            proc_ok = self._run_cli("ir", str(p_ok), "--json")
            self.assertEqual(proc_ok.returncode, 0, msg=proc_ok.stderr)
            data_ok = json.loads(proc_ok.stdout)
            self.assertTrue(data_ok["passed"])
            self.assertEqual(data_ok["functions"][0]["flags"], [])
            self.assertEqual(data_ok["functions"][0]["nonvolatile_init_count"], 1)

            p_bad = Path(td) / "bad.ll"
            p_bad.write_text(ir_dead_nonvol_wipe, encoding="utf-8")
            proc_bad = self._run_cli("ir", str(p_bad), "--json")
            self.assertNotEqual(proc_bad.returncode, 0)
            data_bad = json.loads(proc_bad.stdout)
            self.assertFalse(data_bad["passed"])
            self.assertIn("NON_VOLATILE_WIPE", data_bad["functions"][0]["flags"])

    def test_diff_ir_fails_on_zero_baseline_wipes_and_elision(self) -> None:
        ir_no_wipe = """
define void @empty_fn(ptr %p) {
entry:
  ret void
}
"""
        ir_with_wipe = """
define void @key_fn(ptr %p) {
entry:
  call void @explicit_bzero(ptr %p, i64 32)
  ret void
}
"""
        ir_elided = """
define void @key_fn(ptr %p) {
entry:
  ret void
}
"""
        with tempfile.TemporaryDirectory() as td:
            a = Path(td) / "a.ll"
            b = Path(td) / "b.ll"
            a.write_text(ir_no_wipe, encoding="utf-8")
            b.write_text(ir_no_wipe, encoding="utf-8")
            proc_zero = self._run_cli("diff-ir", str(a), str(b), "--json")
            self.assertNotEqual(proc_zero.returncode, 0)
            data_zero = json.loads(proc_zero.stdout)
            self.assertFalse(data_zero["passed"])
            self.assertEqual(data_zero["verdict"], "MISSING_BASELINE_ZEROIZE")

            o0 = Path(td) / "o0.ll"
            o2 = Path(td) / "o2.ll"
            o0.write_text(ir_with_wipe, encoding="utf-8")
            o2.write_text(ir_elided, encoding="utf-8")
            proc_elided = self._run_cli("diff-ir", str(o0), str(o2), "--json")
            self.assertNotEqual(proc_elided.returncode, 0)
            data_elided = json.loads(proc_elided.stdout)
            self.assertEqual(data_elided["verdict"], "OPTIMIZED_AWAY_ZEROIZE")

            # Positive: preserved across O0 -> O2
            o2_ok = Path(td) / "o2_ok.ll"
            o2_ok.write_text(ir_with_wipe, encoding="utf-8")
            proc_ok = self._run_cli("diff-ir", str(o0), str(o2_ok), "--json")
            self.assertEqual(proc_ok.returncode, 0)
            self.assertEqual(json.loads(proc_ok.stdout)["verdict"], "PRESERVED")

    def test_diff_mir_parses_arrays_pointers_never_and_braces_in_comments(self) -> None:
        mir_o0 = """
fn wipe_key(_1: &mut [u8; 32], _2: *const u8) -> ! {
    bb0: {
        // comment with fake brace { should not break depth
        _3 = const "literal { brace";
        _4 = core::ptr::write_volatile::<u8>(_2, const 0_u8) -> [return: bb1, unwind continue];
    }
    bb1: {
        drop(_1) -> [return: bb2, unwind continue];
    }
    bb2: {
        drop(_1) -> [return: bb3, unwind continue];
    }
}
"""
        mir_o2_partial_drop = """
fn wipe_key(_1: &mut [u8; 32], _2: *const u8) -> ! {
    bb0: {
        _4 = core::ptr::write_volatile::<u8>(_2, const 0_u8) -> [return: bb1, unwind continue];
    }
    bb1: {
        drop(_1) -> [return: bb2, unwind continue];
    }
}
"""
        with tempfile.TemporaryDirectory() as td:
            p0 = Path(td) / "o0.mir"
            p2_same = Path(td) / "o2_same.mir"
            p2_drop = Path(td) / "o2_drop.mir"
            p0.write_text(mir_o0, encoding="utf-8")
            p2_same.write_text(mir_o0, encoding="utf-8")
            p2_drop.write_text(mir_o2_partial_drop, encoding="utf-8")

            # Positive: array/ptr/never header parses cleanly and preserves wipes + drops
            proc_ok = self._run_cli("diff-mir", str(p0), str(p2_same), "--json")
            self.assertEqual(proc_ok.returncode, 0, msg=proc_ok.stderr)
            d_ok = json.loads(proc_ok.stdout)
            self.assertEqual(d_ok["verdict"], "PRESERVED")
            self.assertEqual(d_ok["stages"][0]["wipe_markers"], 1)
            self.assertEqual(d_ok["stages"][0]["drop_markers"], 2)

            # Negative: partial drop_count reduction (2 -> 1) is detected as OPTIMIZED_AWAY_ZEROIZE
            proc_bad = self._run_cli("diff-mir", str(p0), str(p2_drop), "--json")
            self.assertNotEqual(proc_bad.returncode, 0)
            self.assertEqual(json.loads(proc_bad.stdout)["verdict"], "OPTIMIZED_AWAY_ZEROIZE")

    def test_qa_r1_assigned_catchswitch_unwind_exit_detected(self) -> None:
        ir = """
define void @win_unwind(ptr %buf) personality ptr @__CxxFrameHandler3 {
entry:
  invoke void @might_throw(ptr %buf) to label %ok unwind label %csblk
ok:
  call void @explicit_bzero(ptr %buf, i64 32)
  ret void
csblk:
  %cs = catchswitch within none [label %catch] unwind to caller
catch:
  %cp = catchpad within %cs [ptr null, i32 64, ptr null]
  call void @explicit_bzero(ptr %buf, i64 32)
  catchret from %cp to label %ok
}
"""
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "cs.ll"
            p.write_text(ir, encoding="utf-8")
            proc = self._run_cli("cfg", str(p), "--json")
            self.assertNotEqual(proc.returncode, 0)
            data = json.loads(proc.stdout)
            self.assertFalse(data["passed"])
            fn = data["functions"][0]
            self.assertEqual(fn["verdict"], "NOT_DOMINATING_EXITS")
            self.assertIn("csblk", fn["unwind_exit_blocks"])
            self.assertIn("csblk", fn["unwiped_exit_blocks"])

    def test_qa_r1_noundef_memset_flagged_and_nonzero_volatile_rejected(self) -> None:
        ir_noundef = """
define void @c_memset_wipe(ptr %buf) {
entry:
  call ptr @memset(ptr noundef %buf, i32 noundef 0, i64 noundef 32)
  ret void
}
"""
        ir_nonzero_vol = """
define void @nonzero_fill(ptr %buf) {
entry:
  call void @llvm.memset.p0.i64(ptr %buf, i8 65, i64 32, i1 true)
  ret void
}
"""
        with tempfile.TemporaryDirectory() as td:
            p1 = Path(td) / "noundef.ll"
            p1.write_text(ir_noundef, encoding="utf-8")
            proc1 = self._run_cli("ir", str(p1), "--json")
            self.assertNotEqual(proc1.returncode, 0)
            self.assertIn("NON_VOLATILE_WIPE", json.loads(proc1.stdout)["functions"][0]["flags"])

            p2 = Path(td) / "nonzero_vol.ll"
            p2.write_text(ir_nonzero_vol, encoding="utf-8")
            proc2 = self._run_cli("cfg", str(p2), "--json")
            self.assertNotEqual(proc2.returncode, 0)
            self.assertEqual(json.loads(proc2.stdout)["functions"][0]["verdict"], "MISSING_SOURCE_ZEROIZE")

    def test_qa_r1_diff_ir_catches_cfg_loss_and_volatile_downgrade_and_diff_mir_ignores_strings(self) -> None:
        ir_o0 = """
define i32 @wipe_both(ptr %buf, i1 %flag) {
entry:
  call void @llvm.memset.p0.i64(ptr %buf, i8 0, i64 32, i1 true)
  br i1 %flag, label %r1, label %r2
r1:
  ret i32 1
r2:
  ret i32 2
}
"""
        ir_o2_moved = """
define i32 @wipe_both(ptr %buf, i1 %flag) {
entry:
  br i1 %flag, label %r1, label %r2
r1:
  call void @llvm.memset.p0.i64(ptr %buf, i8 0, i64 32, i1 true)
  ret i32 1
r2:
  ret i32 2
}
"""
        ir_o2_nonvol = """
define i32 @wipe_both(ptr %buf, i1 %flag) {
entry:
  call void @llvm.memset.p0.i64(ptr %buf, i8 0, i64 32, i1 false)
  br i1 %flag, label %r1, label %r2
r1:
  ret i32 1
r2:
  ret i32 2
}
"""
        mir_string_only = """
fn fake_wipe() -> () {
    bb0: {
        _1 = const "zeroize";
        return;
    }
}
"""
        with tempfile.TemporaryDirectory() as td:
            p0 = Path(td) / "o0.ll"
            pm = Path(td) / "o2_moved.ll"
            pn = Path(td) / "o2_nonvol.ll"
            p0.write_text(ir_o0, encoding="utf-8")
            pm.write_text(ir_o2_moved, encoding="utf-8")
            pn.write_text(ir_o2_nonvol, encoding="utf-8")

            proc_moved = self._run_cli("diff-ir", str(p0), str(pm), "--json")
            self.assertNotEqual(proc_moved.returncode, 0)
            self.assertFalse(json.loads(proc_moved.stdout)["passed"])

            proc_nonvol = self._run_cli("diff-ir", str(p0), str(pn), "--json")
            self.assertNotEqual(proc_nonvol.returncode, 0)
            self.assertEqual(json.loads(proc_nonvol.stdout)["verdict"], "OPTIMIZED_AWAY_ZEROIZE")

            m0 = Path(td) / "m0.mir"
            m2 = Path(td) / "m2.mir"
            m0.write_text(mir_string_only, encoding="utf-8")
            m2.write_text(mir_string_only, encoding="utf-8")
            proc_mir = self._run_cli("diff-mir", str(m0), str(m2), "--json")
            self.assertNotEqual(proc_mir.returncode, 0)
            self.assertEqual(json.loads(proc_mir.stdout)["verdict"], "MISSING_BASELINE_ZEROIZE")

    def test_qa_r2_diff_ir_scopes_cfg_check_to_wipe_bearing_functions_only(self) -> None:
        ir_mixed = """
define i32 @sum(i32 %a, i32 %b) {
entry:
  %r = add i32 %a, %b
  ret i32 %r
}

define void @wipe_key(ptr %buf) {
entry:
  call void @explicit_bzero(ptr %buf, i64 32)
  ret void
}
"""
        ir_mixed_broken = """
define i32 @sum(i32 %a, i32 %b) {
entry:
  %r = add i32 %a, %b
  ret i32 %r
}

define void @wipe_key(ptr %buf, i1 %flag) {
entry:
  br i1 %flag, label %ok, label %skip
ok:
  call void @explicit_bzero(ptr %buf, i64 32)
  ret void
skip:
  ret void
}
"""
        with tempfile.TemporaryDirectory() as td:
            p_ok = Path(td) / "mixed_ok.ll"
            p_bad = Path(td) / "mixed_bad.ll"
            p_ok.write_text(ir_mixed, encoding="utf-8")
            p_bad.write_text(ir_mixed_broken, encoding="utf-8")

            # Positive: unrelated `sum` helper in same module must NOT fail diff-ir
            proc_ok = self._run_cli("diff-ir", str(p_ok), str(p_ok), "--json")
            self.assertEqual(proc_ok.returncode, 0, msg=proc_ok.stdout + proc_ok.stderr)
            data_ok = json.loads(proc_ok.stdout)
            self.assertTrue(data_ok["passed"])
            self.assertEqual(data_ok["verdict"], "PRESERVED")

            # Negative: moving wipe in wipe_key off one exit still fails NOT_DOMINATING_EXITS
            proc_bad = self._run_cli("diff-ir", str(p_ok), str(p_bad), "--json")
            self.assertNotEqual(proc_bad.returncode, 0)
            data_bad = json.loads(proc_bad.stdout)
            self.assertFalse(data_bad["passed"])
            self.assertEqual(data_bad["verdict"], "NOT_DOMINATING_EXITS")

    def test_r4_reused_llvm_and_c_init_classified_once_across_ir_cfg_and_diff(self) -> None:
        ir_mixed_inits = """
define i32 @helper_llvm_init() {
entry:
  %buf = alloca [32 x i8]
  call void @llvm.memset.p0.i64(ptr %buf, i8 0, i64 32, i1 false)
  %res = call i32 @use_buf(ptr %buf)
  ret i32 %res
}

define i32 @helper_c_init() {
entry:
  %buf = alloca [32 x i8]
  call ptr @memset(ptr noundef %buf, i32 noundef 0, i64 noundef 32)
  %res = call i32 @use_buf(ptr %buf)
  ret i32 %res
}

define void @wipe_key(ptr %secret) {
entry:
  call void @explicit_bzero(ptr %secret, i64 32)
  ret void
}
"""
        ir_inits_only = """
define i32 @helper_llvm_init() {
entry:
  %buf = alloca [32 x i8]
  call void @llvm.memset.p0.i64(ptr %buf, i8 0, i64 32, i1 false)
  %res = call i32 @use_buf(ptr %buf)
  ret i32 %res
}

define i32 @helper_c_init() {
entry:
  %buf = alloca [32 x i8]
  call ptr @memset(ptr noundef %buf, i32 noundef 0, i64 noundef 32)
  %res = call i32 @use_buf(ptr %buf)
  ret i32 %res
}
"""
        ir_no_reuse_terminal = """
define void @dead_llvm_wipe() {
entry:
  %buf = alloca [32 x i8]
  call void @llvm.memset.p0.i64(ptr %buf, i8 0, i64 32, i1 false)
  call void @llvm.lifetime.end.p0(i64 32, ptr %buf)
  ret void
}

define void @dead_c_wipe(ptr %buf) {
entry:
  call ptr @memset(ptr noundef %buf, i32 noundef 0, i64 noundef 32)
  call void @free(ptr %buf)
  ret void
}
"""
        ir_fn_lost = """
define i32 @helper_llvm_init() {
entry:
  %buf = alloca [32 x i8]
  call void @llvm.memset.p0.i64(ptr %buf, i8 0, i64 32, i1 false)
  %res = call i32 @use_buf(ptr %buf)
  ret i32 %res
}
"""
        with tempfile.TemporaryDirectory() as td:
            p_mixed = Path(td) / "mixed.ll"
            p_inits = Path(td) / "inits_only.ll"
            p_term = Path(td) / "terminal.ll"
            p_lost = Path(td) / "fn_lost.ll"
            p_mixed.write_text(ir_mixed_inits, encoding="utf-8")
            p_inits.write_text(ir_inits_only, encoding="utf-8")
            p_term.write_text(ir_no_reuse_terminal, encoding="utf-8")
            p_lost.write_text(ir_fn_lost, encoding="utf-8")

            # 1. Mixed LLVM/C init + dominated wipe self-diff -> PRESERVED, 1/1, no CFG failures
            proc_diff = self._run_cli("diff-ir", str(p_mixed), str(p_mixed), "--json")
            self.assertEqual(proc_diff.returncode, 0, msg=proc_diff.stdout + proc_diff.stderr)
            d_diff = json.loads(proc_diff.stdout)
            self.assertTrue(d_diff["passed"])
            self.assertEqual(d_diff["verdict"], "PRESERVED")
            for st in d_diff["stages"]:
                self.assertEqual(st["wipe_markers"], 1)
                self.assertEqual(st["secure_wipe_markers"], 1)
                self.assertEqual(st["cfg_failures"], [])

            # 2. Explicit cfg on helpers still requires a secure wipe, but nonvolatile_wipe_blocks is empty
            proc_cfg_helpers = self._run_cli("cfg", str(p_mixed), "--func", "helper_", "--json")
            self.assertNotEqual(proc_cfg_helpers.returncode, 0)
            d_cfg = json.loads(proc_cfg_helpers.stdout)
            self.assertEqual(len(d_cfg["functions"]), 2)
            for fn in d_cfg["functions"]:
                self.assertEqual(fn["verdict"], "MISSING_SOURCE_ZEROIZE")
                self.assertEqual(fn["nonvolatile_wipe_blocks"], [])

            # 3. Reused init alone -> diff-ir reports MISSING_BASELINE_ZEROIZE
            proc_only = self._run_cli("diff-ir", str(p_inits), str(p_inits), "--json")
            self.assertNotEqual(proc_only.returncode, 0)
            d_only = json.loads(proc_only.stdout)
            self.assertEqual(d_only["verdict"], "MISSING_BASELINE_ZEROIZE")
            self.assertEqual(d_only["stages"][0]["wipe_markers"], 0)

            # 4. Removing reuse (keeping lifetime.end / free exceptions) -> NON_VOLATILE_WIPE, not init
            proc_ir = self._run_cli("ir", str(p_term), "--json")
            self.assertNotEqual(proc_ir.returncode, 0)
            d_ir = json.loads(proc_ir.stdout)
            self.assertFalse(d_ir["passed"])
            for fn in d_ir["functions"]:
                self.assertIn("NON_VOLATILE_WIPE", fn["flags"])
                self.assertEqual(fn["nonvolatile_init_count"], 0)
                self.assertEqual(fn["nonvolatile_wipe_count"], 1)

            proc_cfg_term = self._run_cli("cfg", str(p_term), "--json")
            self.assertNotEqual(proc_cfg_term.returncode, 0)
            d_cfg_term = json.loads(proc_cfg_term.stdout)
            for fn in d_cfg_term["functions"]:
                self.assertEqual(fn["nonvolatile_wipe_blocks"], ["entry"])

            # 5. Losing the wipe-bearing function across stages -> OPTIMIZED_AWAY_ZEROIZE
            proc_lost = self._run_cli("diff-ir", str(p_mixed), str(p_lost), "--json")
            self.assertNotEqual(proc_lost.returncode, 0)
            self.assertEqual(json.loads(proc_lost.stdout)["verdict"], "OPTIMIZED_AWAY_ZEROIZE")


class CtAsmAnalyzerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mod = _load_mod("ct_asm_analyzer", CT_ASM_PATH)

    def test_classify_compiler_accepts_versioned_and_cross_binaries(self) -> None:
        self.assertEqual(self.mod._classify_compiler("clang-17"), ("clang", None))
        self.assertEqual(self.mod._classify_compiler("/usr/bin/clang++-18"), ("clang", None))
        self.assertEqual(self.mod._classify_compiler("aarch64-linux-gnu-gcc"), ("gcc", "aarch64-linux-gnu-"))
        self.assertEqual(self.mod._classify_compiler("aarch64-linux-gnu-gcc-13"), ("gcc", "aarch64-linux-gnu-"))
        self.assertEqual(self.mod._classify_compiler("arm-none-eabi-g++"), ("gcc", "arm-none-eabi-"))
        self.assertEqual(self.mod._classify_compiler("rustc"), ("rustc", None))
        self.assertEqual(self.mod._classify_compiler("go1.22"), ("go", None))
        with self.assertRaises(RuntimeError):
            self.mod._classify_compiler("tcc")

    def test_qa_r1_cross_gcc_prefix_arch_mismatch_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "ct.c"
            src.write_text("int f(int a) { return a ^ 1; }\n", encoding="utf-8")
            with mock.patch.object(self.mod.shutil, "which", return_value="/usr/bin/aarch64-linux-gnu-gcc"), \
                 mock.patch.object(self.mod, "detect_host_arch", return_value="arm64"):
                with self.assertRaises(RuntimeError) as ctx:
                    self.mod.compile_to_assembly(
                        src,
                        arch="x86_64",
                        compiler="aarch64-linux-gnu-gcc",
                        opt_level="O2",
                        extra_flags=[],
                    )
                self.assertIn("does not match requested --arch", str(ctx.exception))

    def test_cross_gcc_dispatches_for_non_host_arch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "ct.c"
            src.write_text("int f(int a) { return a ^ 1; }\n", encoding="utf-8")

            def fake_run(cmd, **_kwargs):
                # Write minimal assembly to the -o path
                out_idx = cmd.index("-o") + 1
                Path(cmd[out_idx]).write_text("f:\n  eor w0, w0, #1\n  ret\n", encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            with mock.patch.object(self.mod.shutil, "which", return_value="/usr/bin/aarch64-linux-gnu-gcc"), \
                 mock.patch.object(self.mod, "detect_host_arch", return_value="x86_64"), \
                 mock.patch.object(self.mod.subprocess, "run", side_effect=fake_run) as mocked_run:
                asm = self.mod.compile_to_assembly(
                    src,
                    arch="arm64",
                    compiler="aarch64-linux-gnu-gcc",
                    opt_level="O2",
                    extra_flags=[],
                )
            self.assertIn("eor w0, w0, #1", asm)
            called_cmd = mocked_run.call_args[0][0]
            self.assertEqual(called_cmd[0], "aarch64-linux-gnu-gcc")
            self.assertNotIn("-m32", called_cmd)

    def test_select_rust_target_has_no_dead_subprocess(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            libdir = Path(td) / "lib"
            libdir.mkdir()

            calls = []

            def fake_run(cmd, **_kwargs):
                calls.append(cmd)
                return subprocess.CompletedProcess(cmd, 0, stdout=str(libdir) + "\n", stderr="")

            with mock.patch.object(self.mod, "detect_host_arch", return_value="arm64"), \
                 mock.patch.object(self.mod.subprocess, "run", side_effect=fake_run):
                target = self.mod._select_rust_target("rustc", "x86_64")
            self.assertEqual(target, "x86_64-apple-darwin")
            # Exactly one subprocess call (no wasted pre-loop dead call)
            self.assertEqual(len(calls), 1)

    def test_go_library_builds_package_archive_without_test_files(self) -> None:
        import shutil as _shutil

        with tempfile.TemporaryDirectory() as td:
            mod_root = Path(td) / "mymod"
            pkg_dir = mod_root / "crypto"
            pkg_dir.mkdir(parents=True)
            (mod_root / "go.mod").write_text("module example.com/mymod\n\ngo 1.21\n", encoding="utf-8")
            (pkg_dir / "helper.go").write_text(
                "package crypto\nfunc helper(x uint64) uint64 { return x ^ 0xff }\n",
                encoding="utf-8",
            )
            src = pkg_dir / "sum.go"
            src.write_text(
                "package crypto\nfunc Sum(a, b uint64) uint64 { return helper(a) / b }\n",
                encoding="utf-8",
            )

            # Mock path verifies `go build -o <artifact> .` actually produces an artifact before objdump
            recorded_cwds = []

            def fake_run(cmd, **kwargs):
                if "cwd" in kwargs:
                    recorded_cwds.append(Path(kwargs["cwd"]).resolve())
                if cmd[:2] == ["go", "build"]:
                    out_path = Path(cmd[cmd.index("-o") + 1])
                    out_path.write_bytes(b"!<arch>\n")
                    return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
                if cmd[:3] == ["go", "tool", "objdump"]:
                    self.assertTrue(Path(cmd[3]).is_file(), "objdump called without produced archive")
                    out = f"TEXT example.com/mymod/crypto.Sum(SB) {src.resolve().as_posix()}\n  sum.go:2 0x10 9ac10840 UDIV R1, R2, R0\n"
                    return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")
                raise AssertionError(f"unexpected cmd: {cmd}")

            with mock.patch.object(self.mod.shutil, "which", return_value="/usr/local/bin/go"), \
                 mock.patch.object(self.mod.subprocess, "run", side_effect=fake_run):
                asm = self.mod.compile_to_assembly(
                    src,
                    arch="arm64",
                    compiler="go",
                    opt_level="O2",
                    extra_flags=[],
                )
            self.assertEqual(recorded_cwds[0], pkg_dir.resolve())
            self.assertIn("UDIV", asm)

            # If local `go` is available on host, run a real offline end-to-end check on the no-test library package
            # with isolated Go env (immune to unrelated host GOWORK / proxy / toolchain download settings).
            if _shutil.which("go"):
                import os as _os

                scratch_work = Path(td) / "unrelated.work"
                scratch_work.write_text("go 1.21\nuse ./nonexistent-dir\n", encoding="utf-8")
                go_env = {
                    **_os.environ,
                    "GOWORK": "off",
                    "GOTOOLCHAIN": "local",
                    "GOPROXY": "off",
                    "GOSUMDB": "off",
                }
                # Confirm offline Go toolchain can compile this fixture before asserting analyzer output
                probe = subprocess.run(
                    ["go", "build", "-o", str(Path(td) / "probe.a"), "."],
                    cwd=pkg_dir,
                    env={**go_env, "GOARCH": "arm64"},
                    capture_output=True,
                    text=True,
                )
                if probe.returncode != 0:
                    self.skipTest(f"offline Go toolchain unavailable: {probe.stderr.strip()}")
                proc = subprocess.run(
                    [sys.executable, str(CT_ASM_PATH), str(src), "--compiler", "go", "--arch", "arm64", "--json"],
                    capture_output=True,
                    text=True,
                    env=go_env,
                )
                self.assertEqual(proc.returncode, 1, msg=proc.stdout + proc.stderr)
                payload = json.loads(proc.stdout)
                self.assertIn("total_errors", payload, msg=f"Unexpected analyzer JSON error: {payload}")
                self.assertFalse(payload["passed"])
                self.assertGreaterEqual(payload["total_errors"], 1)

                # Control: standalone Go file outside go.mod ignores an unrelated parent GOWORK
                standalone_src = Path(td) / "standalone.go"
                standalone_src.write_text(
                    "package standalone\nfunc Div(a, b uint64) uint64 { return a / b }\n",
                    encoding="utf-8",
                )
                hostile_env = {
                    **_os.environ,
                    "GOWORK": str(scratch_work),
                    "GOTOOLCHAIN": "local",
                    "GOPROXY": "off",
                    "GOSUMDB": "off",
                }
                proc_standalone = subprocess.run(
                    [sys.executable, str(CT_ASM_PATH), str(standalone_src), "--compiler", "go", "--arch", "arm64", "--json"],
                    capture_output=True,
                    text=True,
                    env=hostile_env,
                )
                self.assertEqual(proc_standalone.returncode, 1, msg=proc_standalone.stdout + proc_standalone.stderr)
                payload_st = json.loads(proc_standalone.stdout)
                self.assertIn("total_errors", payload_st, msg=f"Unrelated GOWORK broke standalone Go build: {payload_st}")
                self.assertGreaterEqual(payload_st["total_errors"], 1)

    def test_parse_assembly_positive_negative_and_zero_instructions(self) -> None:
        clean_arm64 = "ct_eq:\n  eor w0, w0, #1\n  ret\n"
        rep_ok = self.mod.parse_and_analyze_assembly(
            clean_arm64,
            source_label="clean.s",
            arch="arm64",
            compiler_label="pre-generated-asm",
            opt_level="O2",
            include_warnings=False,
            function_filter=None,
        )
        self.assertTrue(rep_ok.passed)
        self.assertEqual(rep_ok.total_instructions, 2)

        bad_arm64 = "leak_div:\n  udiv x0, x1, x2\n  bl __udivdi3\n  ret\n"
        rep_bad = self.mod.parse_and_analyze_assembly(
            bad_arm64,
            source_label="bad.s",
            arch="arm64",
            compiler_label="pre-generated-asm",
            opt_level="O2",
            include_warnings=False,
            function_filter=None,
        )
        self.assertFalse(rep_bad.passed)
        self.assertEqual(rep_bad.error_count, 2)

        # Vacuous 0-instruction input fails closed
        rep_empty = self.mod.parse_and_analyze_assembly(
            "; comments only\n",
            source_label="empty.s",
            arch="x86_64",
            compiler_label="pre-generated-asm",
            opt_level="O2",
            include_warnings=False,
            function_filter=None,
        )
        self.assertFalse(rep_empty.passed)
        self.assertEqual(rep_empty.total_instructions, 0)

    def test_missing_compiler_returns_json_error_nonzero(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "foo.c"
            src.write_text("int f(int a){return a;}\n", encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(CT_ASM_PATH), str(src), "--compiler", "nonexistent-gcc-99", "--json"],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(proc.returncode, 0)
            payload = json.loads(proc.stdout)
            self.assertFalse(payload["passed"])
            self.assertIn("not found", payload["error"])


if __name__ == "__main__":
    unittest.main()
