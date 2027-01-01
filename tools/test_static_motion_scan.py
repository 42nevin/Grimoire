#!/usr/bin/env python3
"""Paired positive/negative offline CLI tests for skills/interface-design-craft/scripts/static_motion_scan.mjs."""

from __future__ import annotations

from collections import Counter
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCANNER = REPO_ROOT / "skills" / "interface-design-craft" / "scripts" / "static_motion_scan.mjs"
NODE_BIN = shutil.which("node")


def _run_scan(target: Path, *extra_args: str) -> subprocess.CompletedProcess:
    assert NODE_BIN is not None
    return subprocess.run(
        [NODE_BIN, str(SCANNER), str(target), *extra_args],
        capture_output=True,
        text=True,
    )


@unittest.skipIf(NODE_BIN is None, "node CLI not on PATH")
class StaticMotionScanOfflineTests(unittest.TestCase):
    def test_positive_violations_emit_expected_rules_and_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Case 1: transition: all + :hover animating width + literal scale(0) + missing reduced-motion
            (root / "bad_motion.css").write_text(
                ".btn {\n"
                "  transition: all 0.3s ease;\n"
                "  width: 120px;\n"
                "}\n"
                ".btn:hover {\n"
                "  width: 180px;\n"
                "}\n"
                "@keyframes popIn {\n"
                "  0% { transform: scale(0); opacity: 0; }\n"
                "  100% { transform: scale(1); opacity: 1; }\n"
                "}\n",
                encoding="utf-8",
            )
            proc = _run_scan(root, "--json", "--strict")
            self.assertEqual(proc.returncode, 1, msg=proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            rules = {f["rule"] for f in payload["findings"]}
            self.assertIn("transition-all", rules)
            self.assertIn("layout-animation", rules)
            self.assertIn("scale-from-zero", rules)
            self.assertIn("no-reduced-motion", rules)

            # Default bare invocation fails closed when score drops below default 80.
            (root / "overlay.jsx").write_text(
                "export function View({ isOpen }) {\n"
                "  return <div>{isOpen && <Modal>hi</Modal>}</div>;\n"
                "}\n",
                encoding="utf-8",
            )
            proc_default = _run_scan(root, "--json")
            payload_default = json.loads(proc_default.stdout)
            self.assertLess(payload_default["score"], 80)
            self.assertEqual(proc_default.returncode, 1, msg=proc_default.stdout + proc_default.stderr)

            # Explicit --min-score 0 remains backward-compatible for report-only callers.
            proc_report = _run_scan(root, "--json", "--min-score", "0")
            self.assertEqual(proc_report.returncode, 0, msg=proc_report.stdout + proc_report.stderr)

    def test_reduced_motion_scale_one_and_blanket_wipe_violations(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "reduced_traps.css").write_text(
                ".card {\n"
                "  transition: transform 180ms ease-out, opacity 120ms ease-out;\n"
                "}\n"
                ".card:hover {\n"
                "  transform: scale(1);\n"
                "}\n"
                "@media (prefers-reduced-motion: reduce) {\n"
                "  .card { transform: scale(1); }\n"
                "  .btn:active { scale: 1; }\n"
                "  * { animation-duration: 0.01ms !important; transition-duration: 0.01ms !important; }\n"
                "}\n",
                encoding="utf-8",
            )
            proc = _run_scan(root, "--json", "--strict")
            self.assertEqual(proc.returncode, 1, msg=proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            rules = [f["rule"] for f in payload["findings"]]
            self.assertIn("reduced-motion-scale-leak", rules)
            self.assertIn("reduced-motion-blanket-wipe", rules)
            self.assertNotIn("no-reduced-motion", rules)
            # Only rules inside prefers-reduced-motion: reduce fire reduced-motion-scale-leak (lines 8 and 9, not 5).
            scale_leak_lines = sorted(
                f["line"] for f in payload["findings"] if f["rule"] == "reduced-motion-scale-leak"
            )
            self.assertEqual(scale_leak_lines, [8, 9])

    def test_qa_r1_f1_media_query_distinction_comments_and_in_media_motion_checks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # 1a: no-preference scale(1) must NOT trigger reduced-motion-scale-leak (with or without reduce block)
            f_nopref = root / "nopref_scale1.css"
            f_nopref.write_text(
                "@media (prefers-reduced-motion: no-preference) {\n"
                "  .a { transform: scale(1); transition: transform 150ms ease-out; }\n"
                "}\n"
                "@media (prefers-reduced-motion: reduce) {\n"
                "  .a { transform: none; scale: none; transition: opacity 120ms ease-out; }\n"
                "}\n",
                encoding="utf-8",
            )
            p_nopref = _run_scan(f_nopref, "--strict", "--json")
            self.assertEqual(p_nopref.returncode, 0, msg=p_nopref.stdout + p_nopref.stderr)
            self.assertEqual(json.loads(p_nopref.stdout)["findings"], [])

            f_nopref_only = root / "nopref_only.css"
            f_nopref_only.write_text(
                "@media (prefers-reduced-motion: no-preference) { .a { transform: scale(1); } }\n",
                encoding="utf-8",
            )
            p_nopref_only = _run_scan(f_nopref_only, "--strict", "--json")
            self.assertEqual(p_nopref_only.returncode, 0, msg=p_nopref_only.stdout + p_nopref_only.stderr)
            self.assertEqual(json.loads(p_nopref_only.stdout)["findings"], [])

            # 1b: transition: all + :hover width inside BOTH no-preference and reduce must flag transition-all + layout-animation
            for label, media in (("nopref_bad", "no-preference"), ("reduce_bad", "reduce")):
                fp = root / f"{label}.css"
                fp.write_text(
                    f"@media (prefers-reduced-motion: {media}) {{\n"
                    "  .btn { transition: all .3s; width: 80px; }\n"
                    "  .btn:hover { width: 100px; }\n"
                    "}\n",
                    encoding="utf-8",
                )
                proc = _run_scan(fp, "--strict", "--json")
                self.assertEqual(proc.returncode, 1, msg=f"{label}: {proc.stdout}")
                rules = {f["rule"] for f in json.loads(proc.stdout)["findings"]}
                self.assertIn("transition-all", rules, msg=label)
                self.assertIn("layout-animation", rules, msg=label)

            # 1c: scale(0) inside prefers-reduced-motion: reduce must fail with scale-from-zero
            f_red_zero = root / "reduce_scale0.css"
            f_red_zero.write_text(
                "@media (prefers-reduced-motion: reduce) { .btn { transition: transform 150ms; transform: scale(0); } }\n",
                encoding="utf-8",
            )
            p_red_zero = _run_scan(f_red_zero, "--strict", "--json")
            self.assertEqual(p_red_zero.returncode, 1, msg=p_red_zero.stdout)
            self.assertIn("scale-from-zero", {f["rule"] for f in json.loads(p_red_zero.stdout)["findings"]})

            # 1d: comment mentioning prefers-reduced-motion must NOT suppress no-reduced-motion
            f_comment = root / "comment_only.css"
            f_comment.write_text(
                "/* prefers-reduced-motion */\n"
                ".btn { transition: transform .3s; }\n",
                encoding="utf-8",
            )
            p_comment = _run_scan(f_comment, "--strict", "--json")
            self.assertEqual(p_comment.returncode, 1, msg=p_comment.stdout)
            self.assertIn("no-reduced-motion", {f["rule"] for f in json.loads(p_comment.stdout)["findings"]})

    def test_qa_r1_f2_wipe_duration_units_and_leading_dot_decimals(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Leading-dot .01ms !important AND 0.01ms !important must BOTH fail with reduced-motion-blanket-wipe
            for label, decl in (("leading_dot", ".01ms !important"), ("zero_dot", "0.01ms !important")):
                fp = root / f"bad_{label}.css"
                fp.write_text(
                    f"@media (prefers-reduced-motion: reduce) {{ * {{ animation-duration: {decl}; }} }}\n",
                    encoding="utf-8",
                )
                proc = _run_scan(fp, "--strict", "--json")
                self.assertEqual(proc.returncode, 1, msg=f"{label}: {proc.stdout}")
                self.assertIn("reduced-motion-blanket-wipe", {f["rule"] for f in json.loads(proc.stdout)["findings"]})

            # Scoped 0.01s (10ms) and 10ms opacity transitions in reduce must BOTH pass clean
            for label, dur in (("sec_10ms", "0.01s"), ("ms_10ms", "10ms")):
                fp = root / f"ok_{label}.css"
                fp.write_text(
                    f"@media (prefers-reduced-motion: reduce) {{ .a {{ transition-property: opacity; transition-duration: {dur}; }} }}\n",
                    encoding="utf-8",
                )
                proc = _run_scan(fp, "--strict", "--json")
                self.assertEqual(proc.returncode, 0, msg=f"{label}: {proc.stdout}")
                self.assertEqual(json.loads(proc.stdout)["findings"], [])

    def test_qa_r1_f3_extra_positional_targets_exit_2_and_empty_dir_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bad_css = root / "bad.css"
            ok_css = root / "ok.css"
            bad_css.write_text(".a { transition: all 0.3s; }\n", encoding="utf-8")
            ok_css.write_text(".a { opacity: 1; }\n", encoding="utf-8")

            # Extra positional targets in either order must fail closed with usage exit 2
            assert NODE_BIN is not None
            for args in (
                ("--strict", "--json", str(bad_css), str(ok_css)),
                ("--strict", "--json", str(ok_css), str(bad_css)),
            ):
                proc = subprocess.run([NODE_BIN, str(SCANNER), *args], capture_output=True, text=True)
                self.assertEqual(proc.returncode, 2, msg=f"Expected exit 2 for {args}: {proc.stdout} {proc.stderr}")

            # Empty directory must report unavailable coverage (not score=100 clean exit 0)
            empty_dir = root / "empty"
            empty_dir.mkdir()
            for flags in (("--strict", "--json"), ("--json",)):
                proc_empty = _run_scan(empty_dir, *flags)
                self.assertEqual(proc_empty.returncode, 1, msg=f"flags={flags}: {proc_empty.stdout}")
                payload = json.loads(proc_empty.stdout)
                self.assertFalse(payload["coverage_available"])
                self.assertEqual(payload["scanned_files"], 0)
                self.assertEqual(payload["score"], 0)
                self.assertIn("no-scannable-files", {f["rule"] for f in payload["findings"]})

    def test_qa_r2_g1_keyframes_in_media_and_not_negated_reduced_motion(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # 1A: @keyframes inside prefers-reduced-motion: no-preference passes vs unguarded twin fails
            kf_guarded = root / "kf_guarded.css"
            kf_guarded.write_text(
                "@media (prefers-reduced-motion: no-preference) {\n"
                "  @keyframes fade { from { opacity: 0; } to { opacity: 1; } }\n"
                "  .a { animation: fade 120ms; }\n"
                "}\n",
                encoding="utf-8",
            )
            p_ok = _run_scan(kf_guarded, "--strict", "--json")
            self.assertEqual(p_ok.returncode, 0, msg=p_ok.stdout + p_ok.stderr)
            self.assertEqual(json.loads(p_ok.stdout)["findings"], [])

            kf_unguarded = root / "kf_unguarded.css"
            kf_unguarded.write_text(
                "@keyframes fade { from { opacity: 0; } to { opacity: 1; } }\n"
                ".a { animation: fade 120ms; }\n",
                encoding="utf-8",
            )
            p_bad = _run_scan(kf_unguarded, "--strict", "--json")
            self.assertEqual(p_bad.returncode, 1, msg=p_bad.stdout)
            self.assertIn("no-reduced-motion", {f["rule"] for f in json.loads(p_bad.stdout)["findings"]})

            # 1B: `not (prefers-reduced-motion: reduce)` passes vs `not (prefers-reduced-motion: no-preference)` fails
            not_reduce = root / "not_reduce.css"
            not_reduce.write_text(
                "@media not (prefers-reduced-motion: reduce) { .btn { transform: scale(1); } }\n",
                encoding="utf-8",
            )
            p_not_red = _run_scan(not_reduce, "--strict", "--json")
            self.assertEqual(p_not_red.returncode, 0, msg=p_not_red.stdout + p_not_red.stderr)
            self.assertEqual(json.loads(p_not_red.stdout)["findings"], [])

            not_nopref = root / "not_nopref.css"
            not_nopref.write_text(
                "@media not (prefers-reduced-motion: no-preference) { .btn { transform: scale(1); } }\n",
                encoding="utf-8",
            )
            p_not_np = _run_scan(not_nopref, "--strict", "--json")
            self.assertEqual(p_not_np.returncode, 1, msg=p_not_np.stdout)
            self.assertIn("reduced-motion-scale-leak", {f["rule"] for f in json.loads(p_not_np.stdout)["findings"]})

    def test_qa_r4_g1_mode_mask_and_live_reduce_targeting(self) -> None:
        r_q = "(prefers-reduced-motion: reduce)"
        n_q = "(prefers-reduced-motion: no-preference)"
        h_q = "(hover: hover)"

        def wrap(scope_name: str, body: str) -> str:
            if scope_name == "A":
                return body
            if scope_name == "R":
                return f"@media {r_q} {{ {body} }}"
            if scope_name == "N":
                return f"@media {n_q} {{ {body} }}"
            if scope_name == "H":
                return f"@media {h_q} {{ {body} }}"
            if scope_name == "bool":
                return f"@media (prefers-reduced-motion) {{ {body} }}"
            if scope_name == "!R":
                return f"@media not {r_q} {{ {body} }}"
            if scope_name == "!N":
                return f"@media not {n_q} {{ {body} }}"
            if scope_name == "N,H":
                return f"@media {n_q}, {h_q} {{ {body} }}"
            if scope_name == "H,N":
                return f"@media {h_q}, {n_q} {{ {body} }}"
            if scope_name == "!R,H":
                return f"@media not {r_q}, {h_q} {{ {body} }}"
            if scope_name == "R,H":
                return f"@media {r_q}, {h_q} {{ {body} }}"
            if scope_name == "!N,H":
                return f"@media not {n_q}, {h_q} {{ {body} }}"
            if scope_name == "R,N":
                return f"@media {r_q}, {n_q} {{ {body} }}"
            if scope_name == "split_N+H":
                return f"@media {n_q} {{ {body} }}\n@media {h_q} {{ {body} }}"
            if scope_name == "(N,H)/N":
                return f"@media {n_q}, {h_q} {{ @media {n_q} {{ {body} }} }}"
            if scope_name == "(N,H)/R":
                return f"@media {n_q}, {h_q} {{ @media {r_q} {{ {body} }} }}"
            if scope_name == "(R,H)/N":
                return f"@media {r_q}, {h_q} {{ @media {n_q} {{ {body} }} }}"
            if scope_name == "N/R":
                return f"@media {n_q} {{ @media {r_q} {{ {body} }} }}"
            if scope_name == "R/N":
                return f"@media {r_q} {{ @media {n_q} {{ {body} }} }}"
            raise AssertionError(f"Unknown scope {scope_name}")

        def scan_css(css: str) -> tuple[int, dict]:
            with tempfile.TemporaryDirectory() as td:
                fp = Path(td) / "case.css"
                fp.write_text(css + "\n", encoding="utf-8")
                proc = _run_scan(fp, "--strict", "--json")
                return proc.returncode, json.loads(proc.stdout)

        # Part 1: Exposure & tautology checks for M, bare @keyframes, and animation individually.
        motion_snippets = (
            ("transition", ".btn { transition: transform 150ms; }"),
            ("keyframes", "@keyframes f { from { opacity: 0; } to { opacity: 1; } }"),
            ("animation", ".btn { animation: f 120ms; }"),
        )
        for kind, snippet in motion_snippets:
            for scope in ("N,H", "H,N", "!R,H", "split_N+H", "R,N"):
                rc, payload = scan_css(wrap(scope, snippet))
                counts = Counter(f["rule"] for f in payload["findings"])
                self.assertEqual(rc, 1, msg=f"{kind} {scope}: {payload}")
                self.assertEqual(payload["score"], 96, msg=f"{kind} {scope}: {payload}")
                self.assertEqual(counts, Counter({"no-reduced-motion": 1}), msg=f"{kind} {scope}: {payload}")

            for scope in ("N", "!R", "(N,H)/N"):
                rc, payload = scan_css(wrap(scope, snippet))
                self.assertEqual(rc, 0, msg=f"{kind} {scope}: {payload}")
                self.assertEqual(payload["score"], 100, msg=f"{kind} {scope}: {payload}")
                self.assertEqual(payload["findings"], [], msg=f"{kind} {scope}: {payload}")

        # Part 2: Live R-targeting vs bare exposure / empty intersections with prefixed outer M.
        outer_m = ".btn { transition: transform 150ms; }\n"
        probe_p = ".btn { scale: 1; } * { animation-duration: .01ms!important; }"
        probe_d = ".btn { transform: none; }"

        for scope in ("R", "!N", "bool", "R,H", "!N,H", "(N,H)/R"):
            rc_p, pay_p = scan_css(outer_m + wrap(scope, probe_p))
            self.assertEqual(rc_p, 1, msg=f"P {scope}: {pay_p}")
            self.assertEqual(
                Counter(f["rule"] for f in pay_p["findings"]),
                Counter({"reduced-motion-scale-leak": 1, "reduced-motion-blanket-wipe": 1}),
                msg=f"P {scope}: {pay_p}",
            )
            rc_d, pay_d = scan_css(outer_m + wrap(scope, probe_d))
            self.assertEqual(rc_d, 0, msg=f"D {scope}: {pay_d}")
            self.assertEqual(pay_d["score"], 100, msg=f"D {scope}: {pay_d}")
            self.assertEqual(pay_d["findings"], [], msg=f"D {scope}: {pay_d}")

        for scope in ("H", "N,H", "!R", "N/R", "R/N", "(R,H)/N"):
            for label, body in (("P", probe_p), ("D", probe_d)):
                rc, payload = scan_css(outer_m + wrap(scope, body))
                self.assertEqual(rc, 1, msg=f"{label} {scope}: {payload}")
                self.assertEqual(payload["score"], 96, msg=f"{label} {scope}: {payload}")
                self.assertEqual(
                    Counter(f["rule"] for f in payload["findings"]),
                    Counter({"no-reduced-motion": 1}),
                    msg=f"{label} {scope}: {payload}",
                )

        # Empty intersections must also suppress common checks (scale-from-zero, transition-all).
        rc_dead, pay_dead = scan_css(
            "@media (prefers-reduced-motion: no-preference) {\n"
            "  @media (prefers-reduced-motion: reduce) {\n"
            "    .btn { transition: all 0.3s; transform: scale(0); }\n"
            "  }\n"
            "}\n"
        )
        self.assertEqual(rc_dead, 0, msg=pay_dead)
        self.assertEqual(pay_dead["findings"], [], msg=pay_dead)

    def test_qa_r2_g2_unconditional_base_in_compatible_media_vs_mutually_exclusive_scopes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Unconditional base + @media (hover: hover) + reduce override must emit BOTH transition-all and layout-animation
            wrapped = root / "hover_wrapped.css"
            wrapped.write_text(
                ".btn { transition: all .3s; width: 80px; }\n"
                "@media (hover: hover) { .btn:hover { width: 100px; } }\n"
                "@media (prefers-reduced-motion: reduce) { .btn { transition: opacity 120ms; } }\n",
                encoding="utf-8",
            )
            p_wrap = _run_scan(wrapped, "--strict", "--json")
            self.assertEqual(p_wrap.returncode, 1, msg=p_wrap.stdout)
            wrap_rules = {f["rule"] for f in json.loads(p_wrap.stdout)["findings"]}
            self.assertIn("transition-all", wrap_rules)
            self.assertIn("layout-animation", wrap_rules)

            # Mutually exclusive scopes (no-preference vs reduce) must remain isolated
            mutex = root / "mutex_scopes.css"
            mutex.write_text(
                "@media (prefers-reduced-motion: no-preference) { .card { transition: transform 180ms; } .card:hover { transform: translateY(-2px); } }\n"
                "@media (prefers-reduced-motion: reduce) { .card { transition: opacity 120ms; } }\n",
                encoding="utf-8",
            )
            p_mutex = _run_scan(mutex, "--strict", "--json")
            self.assertEqual(p_mutex.returncode, 0, msg=p_mutex.stdout + p_mutex.stderr)
            self.assertEqual(json.loads(p_mutex.stdout)["findings"], [])

    def test_qa_r4_g2_per_mode_winning_transition_resolution(self) -> None:
        r_q = "(prefers-reduced-motion: reduce)"
        n_q = "(prefers-reduced-motion: no-preference)"
        h_q = "(hover: hover)"

        def wrap(scope: str, body: str) -> str:
            if scope == "A":
                return body
            if scope == "R":
                return f"@media {r_q} {{ {body} }}"
            if scope == "N":
                return f"@media {n_q} {{ {body} }}"
            if scope == "H":
                return f"@media {h_q} {{ {body} }}"
            if scope == "N,H":
                return f"@media {n_q}, {h_q} {{ {body} }}"
            if scope == "R,H":
                return f"@media {r_q}, {h_q} {{ {body} }}"
            if scope == "N/R":
                return f"@media {n_q} {{ @media {r_q} {{ {body} }} }}"
            raise AssertionError(f"Unknown scope {scope}")

        def scan_counts(css: str) -> tuple[int, int, Counter]:
            with tempfile.TemporaryDirectory() as td:
                fp = Path(td) / "case.css"
                fp.write_text(css + "\n", encoding="utf-8")
                proc = _run_scan(fp, "--strict", "--json")
                payload = json.loads(proc.stdout)
                return proc.returncode, payload["score"], Counter(f["rule"] for f in payload["findings"])

        t_rule = ".btn { transition: all .3s; width: 80px; }"
        l_rule = ".btn:hover { width: 100px; }"
        o_rule = ".btn { transition: opacity 120ms; }"

        # Full 3x3 matrix (T row -> L col in order A, R, N).
        expected_matrix = {
            ("A", "A"): 1, ("A", "R"): 1, ("A", "N"): 1,
            ("R", "A"): 1, ("R", "R"): 1, ("R", "N"): 0,
            ("N", "A"): 1, ("N", "R"): 0, ("N", "N"): 1,
        }
        for (t_scope, l_scope), want_layout in expected_matrix.items():
            rc, score, counts = scan_counts(f"{wrap(t_scope, t_rule)}\n{wrap(l_scope, l_rule)}")
            self.assertEqual(rc, 1, msg=f"{t_scope}->{l_scope}: {counts}")
            self.assertEqual(counts["transition-all"], 1, msg=f"{t_scope}->{l_scope}: {counts}")
            self.assertEqual(counts["layout-animation"], want_layout, msg=f"{t_scope}->{l_scope}: {counts}")
            if (t_scope, l_scope) in {("A", "R"), ("N", "A")}:
                self.assertEqual(score, 92, msg=f"{t_scope}->{l_scope}: score={score}, counts={counts}")

        # Compound and empty-intersection matrix extensions.
        for label, t_scope, l_scope, want_layout in (
            ("(N,H)->R", "N,H", "R", 1),
            ("N->(R,H)", "N", "R,H", 1),
            ("A->N/R", "A", "N/R", 0),
        ):
            rc, _, counts = scan_counts(f"{wrap(t_scope, t_rule)}\n{wrap(l_scope, l_rule)}")
            self.assertEqual(rc, 1, msg=f"{label}: {counts}")
            self.assertEqual(counts["transition-all"], 1, msg=f"{label}: {counts}")
            self.assertEqual(counts["layout-animation"], want_layout, msg=f"{label}: {counts}")

        # Override precedence controls.
        override_cases = (
            ("A:T + R:O + R:L -> no layout", f"{t_rule}\n{wrap('R', o_rule)}\n{wrap('R', l_rule)}", 0),
            ("A:T + R:O + A:L -> N survives", f"{t_rule}\n{wrap('R', o_rule)}\n{l_rule}", 1),
            ("A:T + R:O + H:L -> N survives", f"{t_rule}\n{wrap('R', o_rule)}\n{wrap('H', l_rule)}", 1),
            ("A:T + R:O + N:O + A:L -> both overridden", f"{t_rule}\n{wrap('R', o_rule)}\n{wrap('N', o_rule)}\n{l_rule}", 0),
            ("N:T + N:O + N:L -> overridden", f"{wrap('N', t_rule)}\n{wrap('N', o_rule)}\n{wrap('N', l_rule)}", 0),
            ("A:T + N:transition:none + N:L -> overridden", f"{t_rule}\n{wrap('N', '.btn { transition: none; }')}\n{wrap('N', l_rule)}", 0),
            ("A:T + N:transition-property:opacity + N:L -> overridden", f"{t_rule}\n{wrap('N', '.btn { transition-property: opacity; }')}\n{wrap('N', l_rule)}", 0),
            ("A:T + N:transition-duration:120ms + N:L -> does not replace property", f"{t_rule}\n{wrap('N', '.btn { transition-duration: 120ms; }')}\n{wrap('N', l_rule)}", 1),
            ("N:O before A:T + N:L -> later A:T wins", f"{wrap('N', o_rule)}\n{t_rule}\n{wrap('N', l_rule)}", 1),
            ("!important A:T vs normal N:O + N:L -> !important wins", f".btn {{ transition: all .3s !important; width: 80px; }}\n{wrap('N', o_rule)}\n{wrap('N', l_rule)}", 1),
        )
        for label, css, want_layout in override_cases:
            rc, _, counts = scan_counts(css)
            self.assertEqual(rc, 1, msg=f"{label}: {counts}")
            self.assertEqual(counts["transition-all"], 1, msg=f"{label}: {counts}")
            self.assertEqual(counts["layout-animation"], want_layout, msg=f"{label}: {counts}")

    def test_qa_r5_g1_negation_de_morgan_and_double_negation_equivalence(self) -> None:
        outer_m = ".btn { transition: transform 150ms; }\n"
        probe_d = ".btn { transform: none; }"
        probe_p = ".btn { scale: 1; } * { animation-duration: .01ms!important; }"

        def scan_css(css: str) -> tuple[int, int, Counter]:
            with tempfile.TemporaryDirectory() as td:
                fp = Path(td) / "case.css"
                fp.write_text(css + "\n", encoding="utf-8")
                proc = _run_scan(fp, "--strict", "--json")
                payload = json.loads(proc.stdout)
                return proc.returncode, payload["score"], Counter(f["rule"] for f in payload["findings"])

        # Equivalent R-targeted pairs (De Morgan & double negation) must match exact scores & rules.
        equiv_r_queries = (
            ("not_(N_and_H)", "@media not ((prefers-reduced-motion:no-preference) and (hover:hover))"),
            ("R_or_not_H", "@media (prefers-reduced-motion:reduce) or (not (hover:hover))"),
            ("R_or_H", "@media (prefers-reduced-motion:reduce) or (hover:hover)"),
            ("double_not_R_or_H", "@media not (not ((prefers-reduced-motion:reduce) or (hover:hover)))"),
        )
        for label, media_q in equiv_r_queries:
            rc_d, score_d, counts_d = scan_css(f"{outer_m}{media_q} {{ {probe_d} }}")
            self.assertEqual((rc_d, score_d, counts_d), (0, 100, Counter()), msg=f"D {label}")

            rc_p, score_p, counts_p = scan_css(f"{outer_m}{media_q} {{ {probe_p} }}")
            self.assertEqual(
                (rc_p, score_p, counts_p),
                (1, 92, Counter({"reduced-motion-scale-leak": 1, "reduced-motion-blanket-wipe": 1})),
                msg=f"P {label}",
            )

        # Non-R-targeted negated queries must NOT claim a reduce guard or emit S/W.
        non_r_queries = (
            ("not_H", "@media not (hover:hover)"),
            ("not_R_and_H", "@media not ((prefers-reduced-motion:reduce) and (hover:hover))"),
            ("not_contradiction_tautology", "@media not ((prefers-reduced-motion:reduce) and (prefers-reduced-motion:no-preference))"),
        )
        for label, media_q in non_r_queries:
            for kind, body in (("D", probe_d), ("P", probe_p)):
                rc, score, counts = scan_css(f"{outer_m}{media_q} {{ {body} }}")
                self.assertEqual(
                    (rc, score, counts),
                    (1, 96, Counter({"no-reduced-motion": 1})),
                    msg=f"{kind} {label}",
                )

    def test_qa_r5_g2_state_qualifier_subset_matching(self) -> None:
        def scan_np(inner_css: str) -> tuple[int, int, Counter]:
            with tempfile.TemporaryDirectory() as td:
                fp = Path(td) / "case.css"
                fp.write_text(
                    f"@media (prefers-reduced-motion: no-preference) {{\n{inner_css}\n}}\n",
                    encoding="utf-8",
                )
                proc = _run_scan(fp, "--strict", "--json")
                payload = json.loads(proc.stdout)
                return proc.returncode, payload["score"], Counter(f["rule"] for f in payload["findings"])

        base = ".btn { transition: all .3s; width: 80px; }"
        cases = (
            (
                "focus_reset_does_not_suppress_unfocused_hover",
                f"{base}\n.btn:focus {{ transition: none; }}\n.btn:hover {{ width: 100px; }}",
                92,
                Counter({"transition-all": 1, "layout-animation": 1}),
            ),
            (
                "hover_focus_reset_does_not_suppress_unfocused_hover",
                f"{base}\n.btn:hover:focus {{ transition: none; }}\n.btn:hover {{ width: 100px; }}",
                92,
                Counter({"transition-all": 1, "layout-animation": 1}),
            ),
            (
                "focus_visible_reset_does_not_suppress_unfocused_hover",
                f"{base}\n.btn:focus-visible {{ transition: none; }}\n.btn:hover {{ width: 100px; }}",
                92,
                Counter({"transition-all": 1, "layout-animation": 1}),
            ),
            (
                "hover_reset_suppresses_hover",
                f"{base}\n.btn:hover {{ transition: none; }}\n.btn:hover {{ width: 100px; }}",
                96,
                Counter({"transition-all": 1}),
            ),
            (
                "focus_reset_suppresses_focus",
                f"{base}\n.btn:focus {{ transition: none; }}\n.btn:focus {{ width: 100px; }}",
                96,
                Counter({"transition-all": 1}),
            ),
            (
                "focus_mutation_without_reset_triggers_layout_animation",
                f"{base}\n.btn:focus {{ width: 100px; }}",
                92,
                Counter({"transition-all": 1, "layout-animation": 1}),
            ),
            (
                "focus_reset_applies_to_superset_hover_focus_mutation",
                f"{base}\n.btn:focus {{ transition: none; }}\n.btn:hover:focus {{ width: 100px; }}",
                96,
                Counter({"transition-all": 1}),
            ),
        )
        for label, inner_css, want_score, want_counts in cases:
            rc, score, counts = scan_np(inner_css)
            self.assertEqual((rc, score, counts), (1, want_score, want_counts), msg=label)

    def test_qa_r6_g1_screen_combined_nested_split_parity_and_non_r_controls(self) -> None:
        outer_m = ".btn { transition: transform 150ms; }\n"
        other_guard = "@media (prefers-reduced-motion: reduce) { .other { transform: none; } }\n"
        probe_p = ".btn { scale: 1; } * { animation-duration: .01ms!important; }"
        probe_d = ".btn { transform: none; }"

        def scan_css(css: str) -> tuple[int, int, Counter]:
            with tempfile.TemporaryDirectory() as td:
                fp = Path(td) / "case.css"
                fp.write_text(css + "\n", encoding="utf-8")
                proc = _run_scan(fp, "--strict", "--json")
                payload = json.loads(proc.stdout)
                return proc.returncode, payload["score"], Counter(f["rule"] for f in payload["findings"])

        def wrap_forms(body: str) -> tuple[tuple[str, str], ...]:
            return (
                (
                    "combined_screen_R_or_H",
                    f"@media screen and (prefers-reduced-motion: reduce), screen and (hover: hover) {{ {body} }}",
                ),
                (
                    "nested_screen_R_or_H",
                    f"@media screen {{ @media (prefers-reduced-motion: reduce), (hover: hover) {{ {body} }} }}",
                ),
                (
                    "split_screen_R_and_H",
                    f"@media screen and (prefers-reduced-motion: reduce) {{ {body} }}\n"
                    f"@media screen and (hover: hover) {{ {body} }}",
                ),
            )

        # (a) outer M + independent .other guard + bad body P -> S + W (92/1) across all 3 forms.
        for label, block in wrap_forms(probe_p):
            self.assertEqual(
                scan_css(outer_m + other_guard + block),
                (1, 92, Counter({"reduced-motion-scale-leak": 1, "reduced-motion-blanket-wipe": 1})),
                msg=f"(a) {label}",
            )

        # (b) outer M without .other guard + bad body P -> S + W (92/1) across all 3 forms.
        for label, block in wrap_forms(probe_p):
            self.assertEqual(
                scan_css(outer_m + block),
                (1, 92, Counter({"reduced-motion-scale-leak": 1, "reduced-motion-blanket-wipe": 1})),
                msg=f"(b) {label}",
            )

        # (c) outer M without .other guard + clean guard body D -> clean (100/0) across all 3 forms.
        for label, block in wrap_forms(probe_d):
            self.assertEqual(
                scan_css(outer_m + block),
                (0, 100, Counter()),
                msg=f"(c) {label}",
            )

        # Non-R-targeted screen controls must emit no-reduced-motion only (96/1) with either P or D.
        non_r_blocks = (
            ("screen_and_H", lambda b: f"@media screen and (hover: hover) {{ {b} }}"),
            (
                "screen_tautology_R_N",
                lambda b: f"@media screen {{ @media (prefers-reduced-motion: reduce), (prefers-reduced-motion: no-preference) {{ {b} }} }}",
            ),
        )
        for label, builder in non_r_blocks:
            for kind, body in (("P", probe_p), ("D", probe_d)):
                self.assertEqual(
                    scan_css(outer_m + builder(body)),
                    (1, 96, Counter({"no-reduced-motion": 1})),
                    msg=f"non-R {kind} {label}",
                )

    def test_qa_r2_g3_direct_file_extension_admission_and_case_normalization(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # 3A: non-UI notes.txt (direct file and directory) must BOTH fail closed as unavailable coverage
            txt_dir = root / "txt_only"
            txt_dir.mkdir()
            txt_file = txt_dir / "notes.txt"
            txt_file.write_text("plain notes\n", encoding="utf-8")
            for label, target in (("dir", txt_dir), ("direct_file", txt_file)):
                proc = _run_scan(target, "--strict", "--json")
                self.assertEqual(proc.returncode, 1, msg=f"{label}: {proc.stdout}")
                payload = json.loads(proc.stdout)
                self.assertFalse(payload["coverage_available"], msg=label)
                self.assertEqual(payload["scanned_files"], 0, msg=label)
                self.assertEqual(payload["score"], 0, msg=label)
                self.assertIn("no-scannable-files", {f["rule"] for f in payload["findings"]}, msg=label)

            # 3B: uppercase style.CSS (direct file and directory) must BOTH emit all 3 findings and exit 1
            css_dir = root / "upper_css"
            css_dir.mkdir()
            css_file = css_dir / "style.CSS"
            css_file.write_text(".btn { transition: all .3s; width: 80px; } .btn:hover { width: 100px; }\n", encoding="utf-8")
            for label, target in (("dir", css_dir), ("direct_file", css_file)):
                proc = _run_scan(target, "--strict", "--json")
                self.assertEqual(proc.returncode, 1, msg=f"{label}: {proc.stdout}")
                payload = json.loads(proc.stdout)
                self.assertTrue(payload["coverage_available"], msg=label)
                self.assertEqual(payload["scanned_files"], 1, msg=label)
                self.assertEqual(
                    {f["rule"] for f in payload["findings"]},
                    {"transition-all", "layout-animation", "no-reduced-motion"},
                    msg=label,
                )

    def test_negative_clean_compositor_and_reduced_motion_passes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "clean.css").write_text(
                ".card {\n"
                "  transition: transform 180ms cubic-bezier(0.22, 1, 0.36, 1), opacity 120ms ease-out;\n"
                "  transform: scale(1);\n"
                "}\n"
                ".card:hover {\n"
                "  transform: translateY(-2px);\n"
                "}\n"
                ".progress-bar {\n"
                "  transform: scaleX(0);\n"
                "  transition: transform 150ms ease-out;\n"
                "}\n"
                "@media (prefers-reduced-motion: reduce) {\n"
                "  .card {\n"
                "    transform: none;\n"
                "    scale: none;\n"
                "    transition: opacity 120ms ease-out;\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            proc = _run_scan(root, "--json", "--min-score", "80", "--strict")
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertTrue(payload["coverage_available"])
            self.assertEqual(payload["score"], 100)
            self.assertEqual(payload["findings"], [])

    def test_invalid_cli_arguments_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "ok.css").write_text(".a { opacity: 1; }\n", encoding="utf-8")
            for args in (("--min-score", "not-a-number"), ("--min-score", "150"), ("--unknown-flag",)):
                proc = _run_scan(root, *args)
                self.assertEqual(proc.returncode, 2, msg=f"Expected exit 2 for {args}: {proc.stderr}")


if __name__ == "__main__":
    unittest.main()
