#!/usr/bin/env python3
"""Unit tests for tools/deploy_local.py."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

DEPLOY_PY = Path(__file__).resolve().parent / "deploy_local.py"


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(DEPLOY_PY), *args],
        capture_output=True,
        text=True,
    )


class TestDeployLocal(unittest.TestCase):
    def _write(self, root: Path, rel: str, content: str) -> Path:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

    def _make_fake_repo(self, root: Path) -> tuple[Path, Path, Path, Path]:
        repo = root / "repo"
        self._write(repo, "skills/alpha/SKILL.md", "---\nname: alpha\ndescription: Alpha skill\n---\n\n# Alpha\n")
        self._write(
            repo,
            "specialists/scout.md",
            '---\nname: "Scout"\ndescription: "Mapper"\n---\n\n## Scout\nMap code.\n',
        )
        self._write(
            repo,
            "specialists/test-runner.md",
            '---\nname: "Test Runner"\ndescription: "Runner"\n---\n\n## Test Runner\nRun gates.\n',
        )
        # Copy real benchmark.py so audit gate runs cleanly without mocking it away
        real_bench = Path(__file__).resolve().parent / "skill-benchmark" / "benchmark.py"
        self._write(repo, "tools/skill-benchmark/benchmark.py", real_bench.read_text(encoding="utf-8"))
        self._write(
            repo,
            "tools/skill-benchmark/suites/alpha.json",
            '{"schema_version": 1, "name": "alpha", "skills": {"alpha": {"name": "alpha", "files": ["skills/alpha/SKILL.md"]}}}',
        )
        spec_target = root / "intent-specialists"
        spec_target.mkdir(parents=True, exist_ok=True)
        ext_skills = root / "skills-manager-skills"
        ext_skills.mkdir(parents=True, exist_ok=True)
        ms_cfg = root / "ms-config.toml"
        return repo, spec_target, ext_skills, ms_cfg

    def test_check_detects_drift_missing_ms_path_and_stale_duplicate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo, spec_target, ext_skills, ms_cfg = self._make_fake_repo(root)
            self._write(ext_skills, "alpha/SKILL.md", "stale copy\n")
            ms_cfg.write_text(f'[skill_paths]\nglobal = ["{ext_skills}"]\n', encoding="utf-8")

            proc = run_cli(
                "check",
                "--repo",
                str(repo),
                "--specialists-dir",
                str(spec_target),
                "--ms-config",
                str(ms_cfg),
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("MISSING", proc.stdout)
            self.assertIn("ms config missing", proc.stdout)
            self.assertIn("stale duplicate", proc.stdout)

    def test_deploy_dry_run_makes_no_changes_and_real_deploy_syncs_and_dedups(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo, spec_target, ext_skills, ms_cfg = self._make_fake_repo(root)
            self._write(spec_target, "custom-local.md", "keep me\n")
            self._write(ext_skills, "alpha/SKILL.md", "stale copy\n")
            self._write(ext_skills, "third-party/SKILL.md", "external skill\n")
            ms_cfg.write_text(
                f'[skill_paths]\nglobal = ["{repo / "skills"}", "{ext_skills}"]\n',
                encoding="utf-8",
            )

            dry = run_cli(
                "deploy",
                "--repo",
                str(repo),
                "--specialists-dir",
                str(spec_target),
                "--ms-config",
                str(ms_cfg),
                "--dedup-stale",
                "--skip-ms-index",
                "--dry-run",
            )
            self.assertEqual(dry.returncode, 0, msg=dry.stdout + dry.stderr)
            self.assertFalse((spec_target / "scout.md").exists())
            self.assertTrue((ext_skills / "alpha").is_dir())

            live = run_cli(
                "deploy",
                "--repo",
                str(repo),
                "--specialists-dir",
                str(spec_target),
                "--ms-config",
                str(ms_cfg),
                "--dedup-stale",
                "--skip-ms-index",
            )
            self.assertEqual(live.returncode, 0, msg=live.stdout + live.stderr)
            self.assertEqual(
                (spec_target / "scout.md").read_text(encoding="utf-8"),
                (repo / "specialists" / "scout.md").read_text(encoding="utf-8"),
            )
            self.assertTrue((spec_target / "custom-local.md").is_file())
            self.assertFalse((ext_skills / "alpha").exists())
            self.assertTrue((ext_skills / "third-party" / "SKILL.md").is_file())

            chk = run_cli(
                "check",
                "--repo",
                str(repo),
                "--specialists-dir",
                str(spec_target),
                "--ms-config",
                str(ms_cfg),
            )
            self.assertEqual(chk.returncode, 0, msg=chk.stdout + chk.stderr)
            self.assertIn("DEPLOY_CHECK: PASS", chk.stdout)

    def test_deploy_fails_closed_when_audit_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo, spec_target, ext_skills, ms_cfg = self._make_fake_repo(root)
            # Inject a portability violation into specialists/scout.md
            self._write(
                repo,
                "specialists/scout.md",
                '---\nname: "Scout"\ndescription: "Leaky"\n---\n\nCheck /Users/alice/secret.\n',
            )
            ms_cfg.write_text(f'[skill_paths]\nglobal = ["{repo / "skills"}"]\n', encoding="utf-8")

            proc = run_cli(
                "deploy",
                "--repo",
                str(repo),
                "--specialists-dir",
                str(spec_target),
                "--ms-config",
                str(ms_cfg),
                "--skip-ms-index",
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("AUDIT FAILED", proc.stdout)
            self.assertFalse((spec_target / "scout.md").exists())

    def test_pull_specialists_copies_local_edits_back_and_audits(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo, spec_target, _, _ = self._make_fake_repo(root)
            updated = '---\nname: "Scout"\ndescription: "Updated mapper"\n---\n\n## Scout\nUpdated rule.\n'
            self._write(spec_target, "scout.md", updated)
            self._write(spec_target, "test-runner.md", (repo / "specialists" / "test-runner.md").read_text(encoding="utf-8"))

            proc = run_cli(
                "pull-specialists",
                "--repo",
                str(repo),
                "--specialists-dir",
                str(spec_target),
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            self.assertEqual((repo / "specialists" / "scout.md").read_text(encoding="utf-8"), updated)


if __name__ == "__main__":
    unittest.main()
