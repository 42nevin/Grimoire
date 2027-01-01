#!/usr/bin/env python3
"""Offline git-fixture tests for skills/empirical-root-cause-spike/scripts/dual_worktree_repro.py."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "skills" / "empirical-root-cause-spike" / "scripts" / "dual_worktree_repro.py"


def _load_mod():
    spec = importlib.util.spec_from_file_location("dual_worktree_repro", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["dual_worktree_repro"] = mod
    spec.loader.exec_module(mod)
    return mod


def _git(repo: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    }
    proc = subprocess.run(
        ["git", "-C", str(repo), "-c", "commit.gpgsign=false", *args],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    return proc.stdout.strip()


def _make_demo_repo(root: Path) -> tuple[Path, str, str]:
    repo = root / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    (repo / "buggy.py").write_text("VALUE = 0\n", encoding="utf-8")
    _git(repo, "add", "buggy.py")
    _git(repo, "commit", "-m", "base")
    base_sha = _git(repo, "rev-parse", "HEAD")

    (repo / "buggy.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", "buggy.py")
    _git(repo, "commit", "-m", "fix")
    patched_sha = _git(repo, "rev-parse", "HEAD")
    return repo, base_sha, patched_sha


class DualWorktreeReproTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mod = _load_mod()

    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT_PATH), *args],
            capture_output=True,
            text=True,
        )

    def test_b1_validate_plan_rejects_missing_pins_and_bad_timeout_cleanly(self) -> None:
        base_valid = {
            "schema_version": "1.0",
            "case_id": "case-1",
            "repository": ".",
            "base_ref": "HEAD~1",
            "expected_base_commit": "a" * 40,
            "patched_ref": "HEAD",
            "expected_patched_commit": "b" * 40,
            "expected_patch_sha256": "c" * 64,
            "changed_files": ["buggy.py"],
            "checks": [
                {"id": "01-control", "kind": "control", "argv": [sys.executable, "-c", "print('ok')"]},
                {"id": "02-repro", "kind": "repro", "argv": [sys.executable, "-c", "print('REPRO_REACHED')"]},
            ],
        }
        # Positive: complete plan passes
        norm = self.mod.validate_plan_dict(base_valid)
        self.assertEqual(norm["case_id"], "case-1")

        # Negatives: missing expected_patched_commit, expected_patch_sha256, changed_files
        for missing_key in ("expected_patched_commit", "expected_patch_sha256", "changed_files"):
            bad = dict(base_valid)
            bad.pop(missing_key)
            with tempfile.TemporaryDirectory() as td:
                p = Path(td) / "bad.plan.json"
                p.write_text(json.dumps(bad), encoding="utf-8")
                proc = self._run_cli("validate-plan", "--plan", str(p))
                self.assertEqual(proc.returncode, 64, msg=f"Expected exit 64 for missing {missing_key}")
                self.assertIn(missing_key, proc.stderr)
                self.assertNotIn("Traceback", proc.stderr)

        # Negative: non-int timeout_seconds and non-dict check entry exit 64 without traceback
        bad_timeout = json.loads(json.dumps(base_valid))
        bad_timeout["checks"][0]["timeout_seconds"] = "abc"
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bad_timeout.plan.json"
            p.write_text(json.dumps(bad_timeout), encoding="utf-8")
            proc = self._run_cli("validate-plan", "--plan", str(p))
            self.assertEqual(proc.returncode, 64)
            self.assertIn("timeout_seconds", proc.stderr)
            self.assertNotIn("Traceback", proc.stderr)

        bad_check = json.loads(json.dumps(base_valid))
        bad_check["checks"][0] = "not-a-dict"
        with self.assertRaises(self.mod.ReproPlanError):
            self.mod.validate_plan_dict(bad_check)

        # QA R1: behavior check with compare_stream: [] must exit 64 (not TypeError exit 1)
        bad_stream = json.loads(json.dumps(base_valid))
        bad_stream["checks"].append(
            {
                "id": "03-beh",
                "kind": "behavior",
                "argv": [sys.executable, "-c", "print('x')"],
                "compare_stream": [],
            }
        )
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bad_stream.plan.json"
            p.write_text(json.dumps(bad_stream), encoding="utf-8")
            proc = self._run_cli("validate-plan", "--plan", str(p))
            self.assertEqual(proc.returncode, 64)
            self.assertIn("compare_stream", proc.stderr)
            self.assertNotIn("Traceback", proc.stderr)

    def test_shell_string_and_credential_env_rejected(self) -> None:
        with self.assertRaises(self.mod.ReproPlanError):
            self.mod.reject_shell_string(["bash", "-c", "echo hi"], "test")
        with self.assertRaises(self.mod.ReproPlanError):
            self.mod.reject_shell_string(["/usr/bin/env", "-S", "python3 -c pass"], "test")
        with mock.patch.dict(os.environ, {"MY_SECRET_TOKEN": "xyz"}):
            with self.assertRaises(self.mod.ReproPlanError):
                self.mod.resolve_forwarded_env(["MY_SECRET_TOKEN"])

    def test_posix_guard_fails_closed_on_non_posix(self) -> None:
        with mock.patch.object(self.mod, "fcntl", None):
            with self.assertRaises(self.mod.ReproPlanError) as ctx:
                self.mod._require_posix()
            self.assertIn("POSIX", str(ctx.exception))

    def test_end_to_end_quick_repro_positive_and_missing_marker_negative(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo, base_sha, patched_sha = _make_demo_repo(root)

            # Positive: RED on base (with REPRO_REACHED on stdout) -> GREEN on patched
            out_ok = root / "out-ok"
            repro_argv = json.dumps(
                [
                    sys.executable,
                    "-c",
                    "import buggy, sys; print('REPRO_REACHED'); sys.exit(0 if buggy.VALUE == 1 else 1)",
                ]
            )
            proc = self._run_cli(
                "quick",
                "--repo",
                str(repo),
                "--base-ref",
                base_sha,
                "--patched-ref",
                patched_sha,
                "--repro-cmd",
                repro_argv,
                "--output",
                str(out_ok),
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)
            res = json.loads((out_ok / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(res["status"], "passed")

            # Negative: marker printed to stderr only -> incomplete (exit 10)
            out_stderr = root / "out-stderr"
            bad_marker_argv = json.dumps(
                [
                    sys.executable,
                    "-c",
                    "import buggy, sys; print('REPRO_REACHED', file=sys.stderr); sys.exit(0 if buggy.VALUE == 1 else 1)",
                ]
            )
            proc_bad = self._run_cli(
                "quick",
                "--repo",
                str(repo),
                "--base-ref",
                base_sha,
                "--patched-ref",
                patched_sha,
                "--repro-cmd",
                bad_marker_argv,
                "--output",
                str(out_stderr),
            )
            self.assertEqual(proc_bad.returncode, 10)
            res_bad = json.loads((out_stderr / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(res_bad["status"], "incomplete")

            # Verify zero lingering temporary worktrees remain registered
            wt_list = _git(repo, "worktree", "list", "--porcelain")
            self.assertEqual(wt_list.count("worktree "), 1)

    def test_b2_b3_lock_failure_cleans_up_worktree_and_leaves_output_clean_for_rerun(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo, base_sha, patched_sha = _make_demo_repo(root)
            patch_bytes, changed = self.mod.compute_ref_patch(repo, base_sha, patched_sha)
            plan = self.mod.validate_plan_dict(
                {
                    "schema_version": "1.0",
                    "case_id": "lock-fail",
                    "repository": str(repo),
                    "base_ref": base_sha,
                    "expected_base_commit": base_sha,
                    "patched_ref": patched_sha,
                    "expected_patched_commit": patched_sha,
                    "expected_patch_sha256": self.mod.sha256_bytes(patch_bytes),
                    "changed_files": changed,
                    "checks": [
                        {"id": "01-control", "kind": "control", "argv": [sys.executable, "-c", "print('ok')"]},
                        {
                            "id": "02-repro",
                            "kind": "repro",
                            "argv": [
                                sys.executable,
                                "-c",
                                "import buggy, sys; print('REPRO_REACHED'); sys.exit(0 if buggy.VALUE == 1 else 1)",
                            ],
                        },
                    ],
                }
            )
            out_dir = root / "evidence"
            real_run_git = self.mod.run_git

            def failing_lock(r: Path, *args: str) -> bytes:
                if len(args) >= 2 and args[0] == "worktree" and args[1] == "lock":
                    raise self.mod.ReproPlanError("injected worktree lock failure")
                return real_run_git(r, *args)

            with mock.patch.object(self.mod, "run_git", side_effect=failing_lock):
                with self.assertRaises(self.mod.ReproPlanError):
                    self.mod.execute_plan_dict(plan, plan_anchor_dir=root, output_dir=out_dir, allow_env=[])

            # B2: worktree registration must have been cleaned up (only primary checkout remains)
            wt_list = _git(repo, "worktree", "list", "--porcelain")
            self.assertEqual(wt_list.count("worktree "), 1, msg=f"Orphaned worktree found:\n{wt_list}")

            # B3: output_dir must NOT be left partially populated, so immediate rerun succeeds!
            self.assertFalse(out_dir.exists() and any(out_dir.iterdir()))
            code, res = self.mod.execute_plan_dict(plan, plan_anchor_dir=root, output_dir=out_dir, allow_env=[])
            self.assertEqual(code, 0)
            self.assertEqual(res["status"], "passed")

    def test_qa_r1_missing_cwd_cleans_staging_and_atomic_publish_failure_allows_retry(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo, base_sha, patched_sha = _make_demo_repo(root)
            patch_bytes, changed = self.mod.compute_ref_patch(repo, base_sha, patched_sha)
            plan_missing_cwd = self.mod.validate_plan_dict(
                {
                    "schema_version": "1.0",
                    "case_id": "missing-cwd",
                    "repository": str(repo),
                    "base_ref": base_sha,
                    "expected_base_commit": base_sha,
                    "patched_ref": patched_sha,
                    "expected_patched_commit": patched_sha,
                    "expected_patch_sha256": self.mod.sha256_bytes(patch_bytes),
                    "changed_files": changed,
                    "checks": [
                        {"id": "01-control", "kind": "control", "argv": [sys.executable, "-c", "print('ok')"]},
                        {
                            "id": "02-repro",
                            "kind": "repro",
                            "cwd": "does-not-exist",
                            "argv": [sys.executable, "-c", "print('REPRO_REACHED')"],
                        },
                    ],
                }
            )
            ev_parent = root / "runs"
            out_dir = ev_parent / "ev1"
            with self.assertRaises(self.mod.ReproPlanError):
                self.mod.execute_plan_dict(plan_missing_cwd, plan_anchor_dir=root, output_dir=out_dir, allow_env=[])
            # Zero leaked `.repro-out-*` staging dirs and clean output_dir
            leaked = list(ev_parent.glob(".repro-out-*"))
            self.assertEqual(leaked, [], f"Leaked staging dir(s): {leaked}")
            self.assertFalse(out_dir.exists() and any(out_dir.iterdir()))

            # Inject OSError on atomic os.replace publish: output_dir must stay empty so immediate retry succeeds!
            good_plan = json.loads(json.dumps(plan_missing_cwd))
            good_plan["checks"][1]["cwd"] = "."
            good_plan["checks"][1]["argv"] = [
                sys.executable,
                "-c",
                "import buggy, sys; print('REPRO_REACHED'); sys.exit(0 if buggy.VALUE == 1 else 1)",
            ]
            out_dir2 = ev_parent / "ev2"
            out_dir2.mkdir(parents=True)
            with mock.patch.object(self.mod.os, "replace", side_effect=OSError("injected publish failure")):
                with self.assertRaises(OSError):
                    self.mod.execute_plan_dict(good_plan, plan_anchor_dir=root, output_dir=out_dir2, allow_env=[])
            self.assertEqual(list(ev_parent.glob(".repro-out-*")), [])
            self.assertFalse(out_dir2.exists() and any(out_dir2.iterdir()))
            code, res = self.mod.execute_plan_dict(good_plan, plan_anchor_dir=root, output_dir=out_dir2, allow_env=[])
            self.assertEqual(code, 0)
            self.assertEqual(res["status"], "passed")

            # QA R2: OSError during mkdtemp(prefix="repro-snap-") after staging dir creation must NOT leak .repro-out-*
            out_dir3 = ev_parent / "ev3"
            real_mkdtemp = self.mod.tempfile.mkdtemp

            def fail_on_snap(*args, **kwargs):
                if kwargs.get("prefix") == "repro-snap-":
                    raise OSError("injected snap mkdtemp failure")
                return real_mkdtemp(*args, **kwargs)

            with mock.patch.object(self.mod.tempfile, "mkdtemp", side_effect=fail_on_snap):
                with self.assertRaises(OSError):
                    self.mod.execute_plan_dict(good_plan, plan_anchor_dir=root, output_dir=out_dir3, allow_env=[])
            self.assertEqual(list(ev_parent.glob(".repro-out-*")), [], "Staging dir leaked on repro-snap- mkdtemp failure")


if __name__ == "__main__":
    unittest.main()
