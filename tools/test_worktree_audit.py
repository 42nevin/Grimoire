#!/usr/bin/env python3
"""Offline git-fixture tests for skills/maintenance-lanes/scripts/worktree_audit.sh."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "skills" / "maintenance-lanes" / "scripts" / "worktree_audit.sh"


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


class WorktreeAuditTests(unittest.TestCase):
    def test_remote_reports_behind_ahead_diverged_and_same_tip_accurately(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "main-repo"
            repo.mkdir()
            _git(repo, "init", "-b", "main")
            (repo / "a.txt").write_text("base\n", encoding="utf-8")
            (repo / ".gitignore").write_text("*.tmp\n", encoding="utf-8")
            _git(repo, "add", "a.txt", ".gitignore")
            _git(repo, "commit", "-m", "initial")
            base_sha = _git(repo, "rev-parse", "HEAD")
            _git(repo, "update-ref", "refs/remotes/origin/main", base_sha)

            # 1. behind-only branch: local tracking ref origin/behind-br is 1 commit ahead of local behind-br
            wt_behind = root / "wt-behind"
            _git(repo, "worktree", "add", "-b", "behind-br", str(wt_behind), base_sha)
            (wt_behind / "rem.txt").write_text("remote-only\n", encoding="utf-8")
            _git(wt_behind, "add", "rem.txt")
            _git(wt_behind, "commit", "-m", "remote commit")
            behind_remote_sha = _git(wt_behind, "rev-parse", "HEAD")
            _git(repo, "update-ref", "refs/remotes/origin/behind-br", behind_remote_sha)
            _git(wt_behind, "reset", "--hard", base_sha)

            # 2. ahead-only branch: local ahead-br is 1 commit ahead of origin/ahead-br
            wt_ahead = root / "wt-ahead"
            _git(repo, "worktree", "add", "-b", "ahead-br", str(wt_ahead), base_sha)
            _git(repo, "update-ref", "refs/remotes/origin/ahead-br", base_sha)
            (wt_ahead / "loc.txt").write_text("local-only\n", encoding="utf-8")
            _git(wt_ahead, "add", "loc.txt")
            _git(wt_ahead, "commit", "-m", "local commit")

            # 3. diverged branch: local +1, origin +1, plus dirty scratch & ignored files + locked
            wt_div = root / "wt-diverged"
            _git(repo, "worktree", "add", "-b", "div-br", str(wt_div), base_sha)
            (wt_div / "r.txt").write_text("r\n", encoding="utf-8")
            _git(wt_div, "add", "r.txt")
            _git(wt_div, "commit", "-m", "remote side")
            div_remote_sha = _git(wt_div, "rev-parse", "HEAD")
            _git(repo, "update-ref", "refs/remotes/origin/div-br", div_remote_sha)
            _git(wt_div, "reset", "--hard", base_sha)
            (wt_div / "l.txt").write_text("l\n", encoding="utf-8")
            _git(wt_div, "add", "l.txt")
            _git(wt_div, "commit", "-m", "local side")
            (wt_div / "untracked.txt").write_text("scratch\n", encoding="utf-8")
            (wt_div / "junk.tmp").write_text("ignored\n", encoding="utf-8")
            _git(repo, "worktree", "lock", str(wt_div))

            # 4. same-tip clean ancestor branch
            wt_same = root / "wt-same"
            _git(repo, "worktree", "add", "-b", "same-br", str(wt_same), base_sha)
            _git(repo, "update-ref", "refs/remotes/origin/same-br", base_sha)

            proc = subprocess.run(
                ["bash", str(SCRIPT_PATH), str(repo)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            lines = [ln for ln in proc.stdout.splitlines() if not ln.startswith("#")]
            header = lines[0].split("\t")
            rows = {}
            for ln in lines[1:]:
                cols = dict(zip(header, ln.split("\t")))
                rows[cols["BRANCH"]] = cols

            # Negative regression check: behind-br MUST report behind:1, NOT ahead:0!
            self.assertEqual(rows["behind-br"]["REMOTE"], "behind:1")
            self.assertEqual(rows["behind-br"]["ANCESTOR"], "yes")
            self.assertEqual(rows["behind-br"]["DIRTY"], "clean")

            # Positive checks for ahead, diverged, same-tip, dirty, locked, liveness
            self.assertEqual(rows["ahead-br"]["REMOTE"], "ahead:1")
            self.assertEqual(rows["ahead-br"]["ANCESTOR"], "no")

            self.assertEqual(rows["div-br"]["REMOTE"], "diverged:+1,-1")
            self.assertEqual(rows["div-br"]["LOCKED"], "yes")
            self.assertIn("scratch:1", rows["div-br"]["DIRTY"])
            self.assertIn("ignored:1", rows["div-br"]["DIRTY"])
            self.assertEqual(rows["div-br"]["LIVENESS"], "unknown")

            self.assertEqual(rows["same-br"]["REMOTE"], "same-tip")
            self.assertEqual(rows["same-br"]["ANCESTOR"], "yes")
            self.assertEqual(rows["same-br"]["LOCKED"], "no")


if __name__ == "__main__":
    unittest.main()
