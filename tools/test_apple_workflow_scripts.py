#!/usr/bin/env python3
"""Offline unit and CLI tests for skills/apple-workflow/scripts/."""

from __future__ import annotations

import importlib.util
import json
import os
import shlex
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
APPLE_SCRIPTS = REPO_ROOT / "skills" / "apple-workflow" / "scripts"
XCODE_DIAG_PATH = APPLE_SCRIPTS / "xcode_build_diagnostics.py"
COLLECT_DSYMS_PATH = APPLE_SCRIPTS / "collect_app_dsyms.sh"


def _load_xcode_diag():
    spec = importlib.util.spec_from_file_location("xcode_build_diagnostics", XCODE_DIAG_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write_executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


class XcodeBuildDiagnosticsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mod = _load_xcode_diag()

    def test_a_s1_shell_join_uses_posix_quoting(self) -> None:
        args = [
            "xcodebuild",
            "-workspace",
            "/Users/dev/My App/App $Name's.xcworkspace",
            "-scheme",
            "My Scheme",
        ]
        joined = self.mod._shell_join(args)
        self.assertEqual(shlex.split(joined), args)
        plain = ["xcodebuild", "-scheme", "Demo"]
        self.assertEqual(self.mod._shell_join(plain), "xcodebuild -scheme Demo")

    def test_a_s2_benchmark_never_deletes_user_derived_data_path(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            user_dd = root / "user-derived-data"
            user_dd.mkdir()
            sentinel = user_dd / "SENTINEL.txt"
            sentinel.write_text("do-not-delete", encoding="utf-8")
            seen_dd_log = root / "seen-dd.txt"

            _write_executable(
                bin_dir / "xcodebuild",
                f"""#!/usr/bin/env bash
set -eu
for ((i=1; i<=$#; i++)); do
  if [[ "${{!i}}" == "-derivedDataPath" ]]; then
    next=$((i+1))
    printf '%s\\n' "${{!next}}" >> "{seen_dd_log}"
  fi
done
if [[ "$*" == *"-showBuildSettings"* ]]; then
  echo "    COMPILATION_CACHE_ENABLE_CACHING = YES"
  exit 0
fi
if [[ "$*" == *"-version"* ]]; then
  echo "Xcode 16.0"
  exit 0
fi
echo "CompileSwiftSources (2 tasks) | 0.250 seconds"
exit 0
""",
            )

            out_dir = root / "out"
            env = dict(os.environ, PATH=f"{bin_dir}:{os.environ.get('PATH', '')}")
            proc = subprocess.run(
                [
                    sys.executable,
                    str(XCODE_DIAG_PATH),
                    "benchmark",
                    "--project",
                    str(root / "Demo.xcodeproj"),
                    "--scheme",
                    "Demo",
                    "--derived-data-path",
                    str(user_dd),
                    "--repeats",
                    "1",
                    "--skip-warmup",
                    "--output-dir",
                    str(out_dir),
                ],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertTrue(sentinel.is_file(), "User --derived-data-path sentinel was deleted!")
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "do-not-delete")

            seen_paths = [line.strip() for line in seen_dd_log.read_text(encoding="utf-8").splitlines() if line.strip()]
            temp_dds = [Path(p) for p in seen_paths if p != str(user_dd)]
            self.assertTrue(temp_dds, "Expected cached-clean to use an owned temporary DerivedData dir")
            for temp_dd in temp_dds:
                self.assertFalse(temp_dd.exists(), f"Owned temp DerivedData dir leaked: {temp_dd}")

    def test_a_s3_benchmark_exits_nonzero_when_measured_run_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            _write_executable(
                bin_dir / "xcodebuild",
                """#!/usr/bin/env bash
if [[ "$*" == *"-showBuildSettings"* ]]; then
  echo "    COMPILATION_CACHE_ENABLE_CACHING = NO"
  exit 0
fi
if [[ "$*" == *"clean"* ]]; then
  exit 0
fi
if [[ "$*" == *"-version"* ]]; then
  echo "Xcode 16.0"
  exit 0
fi
echo "error: build failed" >&2
exit 65
""",
            )
            out_dir = root / "out"
            env = dict(os.environ, PATH=f"{bin_dir}:{os.environ.get('PATH', '')}")
            proc = subprocess.run(
                [
                    sys.executable,
                    str(XCODE_DIAG_PATH),
                    "benchmark",
                    "--project",
                    str(root / "Demo.xcodeproj"),
                    "--scheme",
                    "Demo",
                    "--repeats",
                    "1",
                    "--skip-warmup",
                    "--no-cached-clean",
                    "--output-dir",
                    str(out_dir),
                ],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("Failed measured runs: 2", proc.stderr)
            artifacts = list(out_dir.glob("*.json"))
            self.assertEqual(len(artifacts), 1)
            payload = json.loads(artifacts[0].read_text(encoding="utf-8"))
            self.assertEqual(payload["failed_runs"], 2)
            self.assertEqual(payload["summary"]["clean"]["failed_count"], 1)

    def test_a_s4_remote_tags_tri_state_and_version_sort(self) -> None:
        pbx = """
/* XCRemoteSwiftPackageReference "PkgA" */ = {
    isa = XCRemoteSwiftPackageReference;
    repositoryURL = "https://example.invalid/a.git";
    requirement = {
        branch = main;
        kind = branch;
    };
};
/* XCRemoteSwiftPackageReference "PkgB" */ = {
    isa = XCRemoteSwiftPackageReference;
    repositoryURL = "https://example.invalid/b.git";
    requirement = {
        branch = main;
        kind = branch;
    };
};
/* XCRemoteSwiftPackageReference "PkgC" */ = {
    isa = XCRemoteSwiftPackageReference;
    repositoryURL = "https://example.invalid/c.git";
    requirement = {
        branch = main;
        kind = branch;
    };
};
"""
        with tempfile.TemporaryDirectory() as td:
            pbx_path = Path(td) / "project.pbxproj"
            pbx_path.write_text(pbx, encoding="utf-8")

            def fake_run(cmd, **_kwargs):
                url = cmd[-1]
                if url.endswith("/a.git"):
                    stdout = "\n".join(
                        [
                            "zzz\trefs/tags/nightly",
                            "yyy\trefs/tags/20270101",
                            "aaa\trefs/tags/v1.2.0",
                            "bbb\trefs/tags/v1.10.0",
                            "ccc\trefs/tags/v1.9.0",
                            "fff\trefs/tags/v1.2.0-rc.1",
                            "ggg\trefs/tags/v1.2.0-alpha",
                            "hhh\trefs/tags/v1.2.0-Beta",
                            "ddd\trefs/tags/v1.10.0^{}",
                            "eee\trefs/tags/v2.0.0",
                        ]
                    )
                    return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")
                if url.endswith("/b.git"):
                    return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
                return subprocess.CompletedProcess(cmd, 128, stdout="", stderr="fatal: network error")

            with mock.patch.object(self.mod.subprocess, "run", side_effect=fake_run):
                args = self.mod.build_parser().parse_args(["spm-pins", "--project", str(pbx_path), "--json"])
                from io import StringIO
                buf = StringIO()
                with mock.patch.object(sys, "stdout", buf):
                    rc = self.mod.cmd_spm_pins(args)
                self.assertEqual(rc, 0)
                rows = {row["name"]: row for row in json.loads(buf.getvalue())}

                self.assertTrue(rows["PkgA"]["tags_checked"])
                self.assertEqual(rows["PkgA"]["tag_status"], "available")
                self.assertTrue(rows["PkgA"]["tags_available"])
                self.assertTrue(rows["PkgA"]["semver_sample"])
                self.assertNotIn("latest_tags", rows["PkgA"])
                # Date-like "20270101" and "nightly" are excluded from SemVer sample;
                # prereleases sort case-sensitively ("Beta" < "alpha" < "rc.1") before stable v1.2.0.
                self.assertEqual(
                    rows["PkgA"]["sample_tags"],
                    ["v1.2.0-rc.1", "v1.2.0", "v1.9.0", "v1.10.0", "v2.0.0"],
                )
                self.assertLess(
                    self.mod._version_sort_key("v1.2.0-Beta"),
                    self.mod._version_sort_key("v1.2.0-alpha"),
                )
                self.assertLess(
                    self.mod._version_sort_key("20270101"),
                    self.mod._version_sort_key("v1.2.0"),
                )

                self.assertTrue(rows["PkgB"]["tags_checked"])
                self.assertEqual(rows["PkgB"]["tag_status"], "empty")
                self.assertFalse(rows["PkgB"]["tags_available"])

                self.assertFalse(rows["PkgC"]["tags_checked"])
                self.assertEqual(rows["PkgC"]["tag_status"], "unavailable")
                self.assertFalse(rows["PkgC"]["tags_available"])

            # Verify human-readable text distinguishes unavailable from empty
            with mock.patch.object(self.mod.subprocess, "run", side_effect=fake_run):
                args = self.mod.build_parser().parse_args(["spm-pins", "--project", str(pbx_path)])
                from io import StringIO
                buf = StringIO()
                with mock.patch.object(sys, "stdout", buf):
                    self.mod.cmd_spm_pins(args)
                out = buf.getvalue()
                self.assertIn("PkgA: branch=main -> tags available (sample:", out)
                self.assertNotIn("(latest:", out)
                self.assertIn("PkgB: branch=main -> no tags (pin to exact revision)", out)
                self.assertIn("PkgC: branch=main -> unable-to-check", out)

    def test_missing_xcodebuild_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            args = self.mod.build_parser().parse_args(
                ["benchmark", "--project", f"{td}/A.xcodeproj", "--scheme", "A", "--output-dir", f"{td}/out"]
            )
            with mock.patch.object(self.mod.shutil, "which", return_value=None):
                from io import StringIO
                err = StringIO()
                with mock.patch.object(sys, "stderr", err):
                    rc = self.mod.cmd_benchmark(args)
            self.assertNotEqual(rc, 0)
            self.assertIn("xcodebuild", err.getvalue())

    def test_parsers_positive_and_negative(self) -> None:
        timing_out = "CompileSwiftSources (4 tasks) | 1.250 seconds\nLd | 0.500 seconds\n"
        parsed = self.mod.parse_timing_summary(timing_out)
        self.assertEqual(parsed[0]["name"], "CompileSwiftSources")
        self.assertEqual(parsed[0]["task_count"], 4)
        self.assertEqual(self.mod.parse_timing_summary("unrelated line"), [])

        tc_out = (
            "/src/App.swift:12:4: warning: instance method 'render()' took 240ms to type-check\n"
            "/src/App.swift:44:8: warning: expression took 150ms to type-check\n"
        )
        warnings = self.mod.parse_typecheck_diagnostics(tc_out)
        self.assertEqual(len(warnings), 2)
        self.assertEqual(warnings[0]["duration_ms"], 240)
        self.assertEqual(warnings[1]["kind"], "expression")
        self.assertEqual(self.mod.parse_typecheck_diagnostics("clean build"), [])


class CollectAppDsymsTests(unittest.TestCase):
    def _make_stub_dwarfdump(self, bin_dir: Path) -> None:
        _write_executable(
            bin_dir / "dwarfdump",
            """#!/usr/bin/env bash
set -eu
target="$2"
if [[ -f "$target.uuid" ]]; then
  cat "$target.uuid"
elif [[ -f "$target/uuid.txt" ]]; then
  cat "$target/uuid.txt"
fi
""",
        )

    def test_a_s5_rerun_with_out_dir_inside_search_root_and_basename_collision(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            self._make_stub_dwarfdump(bin_dir)

            build_dir = root / "build"
            app = build_dir / "MyApp.app"
            (app / "Frameworks" / "Alpha.framework").mkdir(parents=True)
            (app / "Frameworks" / "Beta.framework").mkdir(parents=True)

            app_bin = app / "MyApp"
            app_bin.write_text("bin", encoding="utf-8")
            (app / "MyApp.uuid").write_text("UUID: 11111111-1111-1111-1111-111111111111 (arm64) MyApp\n", encoding="utf-8")

            alpha_bin = app / "Frameworks" / "Alpha.framework" / "Alpha"
            alpha_bin.write_text("alpha", encoding="utf-8")
            (alpha_bin.parent / "Alpha.uuid").write_text("UUID: 22222222-2222-2222-2222-222222222222 (arm64) Alpha\n", encoding="utf-8")

            beta_bin = app / "Frameworks" / "Beta.framework" / "Beta"
            beta_bin.write_text("beta", encoding="utf-8")
            (beta_bin.parent / "Beta.uuid").write_text("UUID: 33333333-3333-3333-3333-333333333333 (arm64) Beta\n", encoding="utf-8")

            # App dSYM + two frameworks whose dSYMs share the exact same basename Shared.framework.dSYM
            app_dsym = build_dir / "MyApp.app.dSYM"
            app_dsym.mkdir(parents=True)
            (app_dsym / "uuid.txt").write_text("UUID: 11111111-1111-1111-1111-111111111111 (arm64) MyApp\n", encoding="utf-8")
            (app_dsym / "payload").write_text("app-dsym", encoding="utf-8")

            dsym_a = build_dir / "dirA" / "Shared.framework.dSYM"
            dsym_a.mkdir(parents=True)
            (dsym_a / "uuid.txt").write_text("UUID: 22222222-2222-2222-2222-222222222222 (arm64) Alpha\n", encoding="utf-8")
            (dsym_a / "payload").write_text("alpha-dsym", encoding="utf-8")

            dsym_b = build_dir / "dirB" / "Shared.framework.dSYM"
            dsym_b.mkdir(parents=True)
            (dsym_b / "uuid.txt").write_text("UUID: 33333333-3333-3333-3333-333333333333 (arm64) Beta\n", encoding="utf-8")
            (dsym_b / "payload").write_text("beta-dsym", encoding="utf-8")

            # Put out_dir INSIDE build_dir (the search root!) and isolate HOME from host DerivedData
            out_dir = build_dir / "collected-dsyms"
            fake_home = root / "fake-home"
            fake_home.mkdir()
            env = {
                **os.environ,
                "HOME": str(fake_home),
                "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}",
            }
            cmd = [
                "bash",
                str(COLLECT_DSYMS_PATH),
                "--app",
                str(app),
                "--out-dir",
                str(out_dir),
                "--search-root",
                str(build_dir),
                "--require-all-frameworks",
            ]

            # Run 1
            proc1 = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=str(root))
            self.assertEqual(proc1.returncode, 0, msg=proc1.stderr)
            # Run 2 (idempotent rerun with out_dir inside search_root!)
            proc2 = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=str(root))
            self.assertEqual(proc2.returncode, 0, msg=proc2.stderr)

            # Verify out_dir was excluded from candidates_file
            candidates = (out_dir / "dsym-candidates.txt").read_text(encoding="utf-8").splitlines()
            out_real = str(out_dir.resolve())
            for cand in candidates:
                self.assertFalse(cand == out_real or cand.startswith(out_real + "/"), f"Leaked out_dir candidate: {cand}")

            # Verify both same-basename dSYMs were preserved without overwriting each other
            payloads = sorted(p.read_text(encoding="utf-8") for p in out_dir.rglob("payload"))
            self.assertEqual(payloads, ["alpha-dsym", "app-dsym", "beta-dsym"])

            # QA R1: Running a second invocation into the SAME out_dir for a different UUID with same basename
            # must preserve BOTH payloads on disk instead of overwriting the first build's dSYM.
            build_dir2 = root / "build2"
            app2 = build_dir2 / "MyApp.app"
            app2.mkdir(parents=True)
            (app2 / "MyApp").write_text("bin2", encoding="utf-8")
            (app2 / "MyApp.uuid").write_text(
                "UUID: 44444444-4444-4444-4444-444444444444 (arm64) MyApp\n", encoding="utf-8"
            )
            app2_dsym = build_dir2 / "MyApp.app.dSYM"
            app2_dsym.mkdir(parents=True)
            (app2_dsym / "uuid.txt").write_text(
                "UUID: 44444444-4444-4444-4444-444444444444 (arm64) MyApp\n", encoding="utf-8"
            )
            (app2_dsym / "payload").write_text("app-dsym-build2", encoding="utf-8")
            proc3 = subprocess.run(
                [
                    "bash",
                    str(COLLECT_DSYMS_PATH),
                    "--app",
                    str(app2),
                    "--out-dir",
                    str(out_dir),
                    "--search-root",
                    str(build_dir2),
                ],
                capture_output=True,
                text=True,
                env=env,
                cwd=str(root),
            )
            self.assertEqual(proc3.returncode, 0, msg=proc3.stderr)
            payloads_after = sorted(p.read_text(encoding="utf-8") for p in out_dir.rglob("payload"))
            self.assertEqual(payloads_after, ["alpha-dsym", "app-dsym", "app-dsym-build2", "beta-dsym"])

    def test_qa_r2_universal_vs_single_slice_subset_uuid_preserves_both_and_exact_rerun_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            self._make_stub_dwarfdump(bin_dir)
            fake_home = root / "fake-home"
            fake_home.mkdir()
            env = {**os.environ, "HOME": str(fake_home), "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}"}
            out_dir = root / "out-dsyms"

            # Run 1: universal binary + dSYM with UUIDs A + B
            uni_dir = root / "uni"
            uni_app = uni_dir / "Demo.app"
            uni_app.mkdir(parents=True)
            (uni_app / "Demo").write_text("uni-bin", encoding="utf-8")
            uni_uuids = (
                "UUID: AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA (arm64) Demo\n"
                "UUID: BBBBBBBB-BBBB-BBBB-BBBB-BBBBBBBBBBBB (x86_64) Demo\n"
            )
            (uni_app / "Demo.uuid").write_text(uni_uuids, encoding="utf-8")
            uni_dsym = uni_dir / "Demo.app.dSYM"
            uni_dsym.mkdir(parents=True)
            (uni_dsym / "uuid.txt").write_text(uni_uuids, encoding="utf-8")
            (uni_dsym / "payload").write_text("universal-A+B", encoding="utf-8")

            cmd_uni = [
                "bash", str(COLLECT_DSYMS_PATH),
                "--app", str(uni_app), "--out-dir", str(out_dir), "--search-root", str(uni_dir),
            ]
            p1 = subprocess.run(cmd_uni, capture_output=True, text=True, env=env, cwd=str(root))
            self.assertEqual(p1.returncode, 0, msg=p1.stderr)

            # Control: exact same universal A+B rerun is idempotent (no duplicate subdir created)
            p1_rerun = subprocess.run(cmd_uni, capture_output=True, text=True, env=env, cwd=str(root))
            self.assertEqual(p1_rerun.returncode, 0, msg=p1_rerun.stderr)
            self.assertEqual(
                [p.read_text(encoding="utf-8") for p in sorted(out_dir.rglob("payload"))],
                ["universal-A+B"],
            )

            # Run 2: single-slice arm64 build with UUID A only (strict subset of A+B!) -> MUST NOT overwrite A+B
            arm_dir = root / "arm"
            arm_app = arm_dir / "Demo.app"
            arm_app.mkdir(parents=True)
            (arm_app / "Demo").write_text("arm-bin", encoding="utf-8")
            arm_uuid = "UUID: AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA (arm64) Demo\n"
            (arm_app / "Demo.uuid").write_text(arm_uuid, encoding="utf-8")
            arm_dsym = arm_dir / "Demo.app.dSYM"
            arm_dsym.mkdir(parents=True)
            (arm_dsym / "uuid.txt").write_text(arm_uuid, encoding="utf-8")
            (arm_dsym / "payload").write_text("arm64-A-only", encoding="utf-8")

            p2 = subprocess.run(
                [
                    "bash", str(COLLECT_DSYMS_PATH),
                    "--app", str(arm_app), "--out-dir", str(out_dir), "--search-root", str(arm_dir),
                ],
                capture_output=True,
                text=True,
                env=env,
                cwd=str(root),
            )
            self.assertEqual(p2.returncode, 0, msg=p2.stderr)
            self.assertEqual(
                sorted(p.read_text(encoding="utf-8") for p in out_dir.rglob("payload")),
                ["arm64-A-only", "universal-A+B"],
            )

    def test_r4_source_identity_stability_shared_ab_order_and_gap_controls(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            self._make_stub_dwarfdump(bin_dir)
            fake_home = root / "fake-home"
            fake_home.mkdir()
            env = {**os.environ, "HOME": str(fake_home), "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}"}

            u_a = "UUID: AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA (arm64) X\n"
            u_b = "UUID: BBBBBBBB-BBBB-BBBB-BBBB-BBBBBBBBBBBB (x86_64) X\n"
            u_ab = u_a + u_b
            u_c = "UUID: CCCCCCCC-CCCC-CCCC-CCCC-CCCCCCCCCCCC (arm64) X\n"

            def _make_app_and_dsym(folder: Path, app_name: str, bin_uuids: str, dsym_uuids: str, payload: str, fw_uuids: str | None = None):
                app = folder / f"{app_name}.app"
                app.mkdir(parents=True)
                (app / app_name).write_text("b", encoding="utf-8")
                (app / f"{app_name}.uuid").write_text(bin_uuids, encoding="utf-8")
                if fw_uuids is not None:
                    fw = app / "Frameworks" / "Sub.framework"
                    fw.mkdir(parents=True)
                    (fw / "Sub").write_text("f", encoding="utf-8")
                    (fw / "Sub.uuid").write_text(fw_uuids, encoding="utf-8")
                dsym = folder / f"{app_name}.app.dSYM"
                dsym.mkdir(parents=True)
                (dsym / "uuid.txt").write_text(dsym_uuids, encoding="utf-8")
                (dsym / "payload").write_text(payload, encoding="utf-8")
                return app

            # 1. Hold B=A, S=AB x3 -> strictly one payload (no 1/2/3 growth)
            out1 = root / "out1"
            s1 = root / "s1"
            app1 = _make_app_and_dsym(s1, "Demo", u_a, u_ab, "universal-AB")
            for _ in range(3):
                p = subprocess.run(
                    ["bash", str(COLLECT_DSYMS_PATH), "--app", str(app1), "--out-dir", str(out1), "--search-root", str(s1)],
                    capture_output=True, text=True, env=env, cwd=str(s1),
                )
                self.assertEqual(p.returncode, 0, msg=p.stderr)
            self.assertEqual([x.read_text(encoding="utf-8") for x in out1.rglob("payload")], ["universal-AB"])

            # 2. App A + Framework B sharing universal S=AB -> strictly one copy
            out2 = root / "out2"
            s2 = root / "s2"
            app2 = _make_app_and_dsym(s2, "Demo", u_a, u_ab, "shared-AB", fw_uuids=u_b)
            p2 = subprocess.run(
                [
                    "bash", str(COLLECT_DSYMS_PATH),
                    "--app", str(app2), "--out-dir", str(out2), "--search-root", str(s2), "--require-all-frameworks",
                ],
                capture_output=True, text=True, env=env, cwd=str(s2),
            )
            self.assertEqual(p2.returncode, 0, msg=p2.stderr)
            self.assertEqual([x.read_text(encoding="utf-8") for x in out2.rglob("payload")], ["shared-AB"])

            # 3. A then AB (with B=A fixed!) and reverse AB then A, with isolated search roots -> both intact & reruns stable
            for order_label, first_spec, second_spec in (
                ("A_then_AB", (u_a, "slice-A"), (u_ab, "univ-AB")),
                ("AB_then_A", (u_ab, "univ-AB"), (u_a, "slice-A")),
            ):
                out_ord = root / f"out_{order_label}"
                d_first = root / f"{order_label}_1"
                d_second = root / f"{order_label}_2"
                a_first = _make_app_and_dsym(d_first, "Demo", u_a, first_spec[0], first_spec[1])
                a_second = _make_app_and_dsym(d_second, "Demo", u_a, second_spec[0], second_spec[1])
                for app_t, sr in ((a_first, d_first), (a_second, d_second), (a_second, d_second), (a_first, d_first)):
                    pr = subprocess.run(
                        ["bash", str(COLLECT_DSYMS_PATH), "--app", str(app_t), "--out-dir", str(out_ord), "--search-root", str(sr)],
                        capture_output=True, text=True, env=env, cwd=str(sr),
                    )
                    self.assertEqual(pr.returncode, 0, msg=pr.stderr)
                self.assertEqual(
                    sorted(x.read_text(encoding="utf-8") for x in out_ord.rglob("payload")),
                    ["slice-A", "univ-AB"],
                    msg=f"Failed stability for {order_label}",
                )

            # 4a. Occupied base (C) + reversed binary UUID order (AB -> BA) -> no growth
            out4a = root / "out4a"
            base_c4a = out4a / "Demo.app.dSYM"
            base_c4a.mkdir(parents=True)
            (base_c4a / "uuid.txt").write_text(u_c, encoding="utf-8")
            (base_c4a / "payload").write_text("base-C", encoding="utf-8")
            s4_ab = root / "s4_ab"
            s4_ba = root / "s4_ba"
            app4_ab = _make_app_and_dsym(s4_ab, "Demo", u_a + u_b, u_ab, "univ-AB")
            app4_ba = _make_app_and_dsym(s4_ba, "Demo", u_b + u_a, u_b + u_a, "univ-AB")
            for app_t, sr in ((app4_ab, s4_ab), (app4_ba, s4_ba), (app4_ab, s4_ab)):
                p4a = subprocess.run(
                    ["bash", str(COLLECT_DSYMS_PATH), "--app", str(app_t), "--out-dir", str(out4a), "--search-root", str(sr)],
                    capture_output=True, text=True, env=env, cwd=str(sr),
                )
                self.assertEqual(p4a.returncode, 0, msg=p4a.stderr)
            self.assertEqual(
                sorted(x.read_text(encoding="utf-8") for x in out4a.rglob("payload")),
                ["base-C", "univ-AB"],
            )

            # 4b. Occupied base (C) + suffix gap (existing AB stored under gap-slot-2) -> zero growth on rerun
            out4 = root / "out4"
            base_c = out4 / "Demo.app.dSYM"
            base_c.mkdir(parents=True)
            (base_c / "uuid.txt").write_text(u_c, encoding="utf-8")
            (base_c / "payload").write_text("base-C", encoding="utf-8")
            gap_ab = out4 / "custom-gap-2" / "Demo.app.dSYM"
            gap_ab.mkdir(parents=True)
            (gap_ab / "uuid.txt").write_text(u_ab, encoding="utf-8")
            (gap_ab / "payload").write_text("existing-AB-in-gap", encoding="utf-8")
            p4 = subprocess.run(
                ["bash", str(COLLECT_DSYMS_PATH), "--app", str(app1), "--out-dir", str(out4), "--search-root", str(s1)],
                capture_output=True, text=True, env=env, cwd=str(s1),
            )
            self.assertEqual(p4.returncode, 0, msg=p4.stderr)
            self.assertEqual(
                sorted(x.read_text(encoding="utf-8") for x in out4.rglob("payload")),
                ["base-C", "existing-AB-in-gap"],
            )

            # 5. B=AB with only S=A -> required match fails closed
            out5 = root / "out5"
            s5 = root / "s5"
            app5 = _make_app_and_dsym(s5, "Demo", u_ab, u_a, "only-A")
            p5 = subprocess.run(
                ["bash", str(COLLECT_DSYMS_PATH), "--app", str(app5), "--out-dir", str(out5), "--search-root", str(s5)],
                capture_output=True, text=True, env=env, cwd=str(s5),
            )
            self.assertNotEqual(p5.returncode, 0)
            self.assertIn("missing required dSYM", p5.stderr)

    def test_r5_partial_read_nonzero_dwarfdump_not_reused_or_copied(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            # Custom stub: emits uuid.txt (or <bin>.uuid) and exits 1 if sibling `fail_read` marker exists.
            stub = bin_dir / "dwarfdump"
            stub.write_text(
                "#!/bin/sh\n"
                "target=\"$2\"\n"
                "if [ -f \"$target/uuid.txt\" ]; then\n"
                "  cat \"$target/uuid.txt\"\n"
                "  if [ -f \"$target/fail_read\" ]; then exit 1; fi\n"
                "  exit 0\n"
                "fi\n"
                "if [ -f \"${target}.uuid\" ]; then\n"
                "  cat \"${target}.uuid\"\n"
                "  if [ -f \"${target}.fail_read\" ]; then exit 1; fi\n"
                "  exit 0\n"
                "fi\n"
                "exit 1\n",
                encoding="utf-8",
            )
            stub.chmod(0o755)
            fake_home = root / "fake-home"
            fake_home.mkdir()
            env = {**os.environ, "HOME": str(fake_home), "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}"}
            u_a = "UUID: AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA (arm64) Demo\n"

            # (a) Existing dest emits A then exits 1 + valid source S=A -> dest preserved, valid source copied to collision slot
            sa = root / "sa"
            app_a = sa / "Demo.app"
            app_a.mkdir(parents=True)
            (app_a / "Demo").write_text("bin", encoding="utf-8")
            (app_a / "Demo.uuid").write_text(u_a, encoding="utf-8")
            src_dsym_a = sa / "Demo.app.dSYM"
            src_dsym_a.mkdir()
            (src_dsym_a / "uuid.txt").write_text(u_a, encoding="utf-8")
            (src_dsym_a / "payload").write_text("valid-source-A", encoding="utf-8")

            out_a = root / "out_a"
            bad_dest = out_a / "Demo.app.dSYM"
            bad_dest.mkdir(parents=True)
            (bad_dest / "uuid.txt").write_text(u_a, encoding="utf-8")
            (bad_dest / "fail_read").write_text("1", encoding="utf-8")
            (bad_dest / "payload").write_text("corrupt-dest-A", encoding="utf-8")

            pa = subprocess.run(
                ["bash", str(COLLECT_DSYMS_PATH), "--app", str(app_a), "--out-dir", str(out_a), "--search-root", str(sa)],
                capture_output=True, text=True, env=env, cwd=str(sa),
            )
            self.assertEqual(pa.returncode, 0, msg=pa.stderr)
            self.assertEqual(
                sorted(p.read_text(encoding="utf-8") for p in out_a.rglob("payload")),
                ["corrupt-dest-A", "valid-source-A"],
            )

            # (b) Sole source emits A then exits 1 with no existing dest -> required match fails closed, no copy
            sb = root / "sb"
            app_b = sb / "Demo.app"
            app_b.mkdir(parents=True)
            (app_b / "Demo").write_text("bin", encoding="utf-8")
            (app_b / "Demo.uuid").write_text(u_a, encoding="utf-8")
            bad_src = sb / "Demo.app.dSYM"
            bad_src.mkdir()
            (bad_src / "uuid.txt").write_text(u_a, encoding="utf-8")
            (bad_src / "fail_read").write_text("1", encoding="utf-8")
            (bad_src / "payload").write_text("partial-src-A", encoding="utf-8")

            out_b = root / "out_b"
            pb = subprocess.run(
                ["bash", str(COLLECT_DSYMS_PATH), "--app", str(app_b), "--out-dir", str(out_b), "--search-root", str(sb)],
                capture_output=True, text=True, env=env, cwd=str(sb),
            )
            self.assertNotEqual(pb.returncode, 0)
            self.assertIn("missing required dSYM", pb.stderr)
            self.assertEqual(list(out_b.rglob("payload")) if out_b.exists() else [], [])

            # (c) Positive control: zero-exit dwarfdump with same stdout reuses existing dest (single payload)
            out_c = root / "out_c"
            good_dest = out_c / "Demo.app.dSYM"
            good_dest.mkdir(parents=True)
            (good_dest / "uuid.txt").write_text(u_a, encoding="utf-8")
            (good_dest / "payload").write_text("good-dest-A", encoding="utf-8")
            pc = subprocess.run(
                ["bash", str(COLLECT_DSYMS_PATH), "--app", str(app_a), "--out-dir", str(out_c), "--search-root", str(sa)],
                capture_output=True, text=True, env=env, cwd=str(sa),
            )
            self.assertEqual(pc.returncode, 0, msg=pc.stderr)
            self.assertEqual(
                [p.read_text(encoding="utf-8") for p in out_c.rglob("payload")],
                ["good-dest-A"],
            )

    def test_missing_dwarfdump_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            app = root / "MyApp.app"
            app.mkdir()
            (app / "MyApp").write_text("bin", encoding="utf-8")
            # Restricted PATH with coreutils/bash but without dwarfdump
            empty_bin = root / "empty-bin"
            empty_bin.mkdir()
            env = {"PATH": str(empty_bin), "HOME": str(root)}
            proc = subprocess.run(
                ["/bin/bash", str(COLLECT_DSYMS_PATH), "--app", str(app), "--out-dir", str(root / "out")],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("dwarfdump", proc.stderr)


if __name__ == "__main__":
    unittest.main()
