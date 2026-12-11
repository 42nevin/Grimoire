#!/usr/bin/env python3
"""Unit tests for tools/sync_upstream.py and deploy_local.py upstream lock gates."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import sync_upstream as su  # noqa: E402

SYNC_PY = TOOLS_DIR / "sync_upstream.py"
DEPLOY_PY = TOOLS_DIR / "deploy_local.py"


def run_sync_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SYNC_PY), *args],
        capture_output=True,
        text=True,
    )


class TestSyncUpstream(unittest.TestCase):
    def _write(self, root: Path, rel: str, content: str | bytes) -> Path:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content, encoding="utf-8")
        return p

    def _init_upstream_git_repo(self, root: Path, extra_files: dict[str, str | bytes] | None = None) -> tuple[Path, str]:
        remote = root / "upstream-cursor-plugins"
        self._write(remote, "pstack/LICENSE", "MIT License\n")
        self._write(remote, "pstack/README.md", "# pstack\n")
        self._write(
            remote,
            "pstack/skills/blast-radius/SKILL.md",
            "---\nname: blast-radius\ndescription: Outside-diff proof\n---\n# Blast radius\n",
        )
        self._write(
            remote,
            "pstack/skills/principle-boundary-discipline/SKILL.md",
            "---\nname: principle-boundary-discipline\ndescription: Parse at boundary\n---\n# Boundary\n",
        )
        self._write(
            remote,
            "pstack/skills/poteto-mode/playbooks/prototype.md",
            "### Prototype\nThrowaway empirical instrument.\n",
        )
        self._write(
            remote,
            "pstack/agents/comment-sicko.md",
            "---\nname: comment-sicko\ndescription: Comment auditor\n---\n# Comment Sicko\n",
        )
        self._write(remote, "pstack/assets/banner.png", b"\x89PNG\r\n\x1a\n\x00binary")
        self._write(remote, "pstack/automations/benny.json", '{"bot": true}\n')
        self._write(remote, "pstack/docs/guide/images/design.jpg", b"\xff\xd8\xff\x00jpeg")
        self._write(remote, "pstack/skills/statechart/scripts/test/corpus/dump.out", "huge solver dump\n")
        self._write(remote, "salesforce/.cursor-plugin/plugin.json", '{"name": "salesforce"}\n')
        if extra_files:
            for rel, val in extra_files.items():
                self._write(remote, rel, val)

        env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=remote, env=env, check=True)
        subprocess.run(["git", "add", "."], cwd=remote, env=env, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "init upstream"], cwd=remote, env=env, check=True)
        sha = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=remote, env=env, capture_output=True, text=True, check=True
        ).stdout.strip()
        return remote, sha

    def _make_grimoire_repo(self, root: Path) -> Path:
        repo = root / "grimoire"
        self._write(repo, "skills/change-review/SKILL.md", "---\nname: change-review\ndescription: Review\n---\n# Change Review\n")
        self._write(repo, "skills/empirical-root-cause-spike/SKILL.md", "---\nname: empirical-root-cause-spike\ndescription: Spike\n---\n# Spike\n")
        self._write(repo, "specialists/scout.md", '---\nname: "Scout"\ndescription: "Mapper"\n---\n## Scout\n')
        return repo

    def _write_valid_mapping(self, repo: Path, upstream_id: str = "cursor-plugins") -> None:
        up_dir = repo / "upstreams" / upstream_id
        lock = su.load_strict_json(up_dir / "lock.json")
        units = su.discover_trackable_units(lock["files"])
        payload_units = {}
        for uid, u in units.items():
            if u.kind == "principle":
                payload_units[uid] = {
                    "kind": u.kind,
                    "upstream_path": u.rel_path,
                    "reviewed_sha256": u.sha256,
                    "disposition": "planned_new_skill",
                    "priority": "P0",
                    "grimoire_targets": ["skills/change-review/SKILL.md"],
                    "planned_targets": ["skills/implementation-craft/SKILL.md"],
                    "rationale": "Distill boundary parsing into implementation-craft.",
                }
            else:
                payload_units[uid] = {
                    "kind": u.kind,
                    "upstream_path": u.rel_path,
                    "reviewed_sha256": u.sha256,
                    "disposition": "distill_pending",
                    "priority": "P1",
                    "grimoire_targets": ["skills/change-review/SKILL.md"],
                    "rationale": f"Distill {uid} rules into change-review.",
                }
        mapping = {
            "schema_version": 1,
            "upstream_id": upstream_id,
            "pinned_sha": lock["pinned_sha"],
            "units": payload_units,
        }
        (up_dir / "mapping.json").write_text(json.dumps(mapping, indent=2) + "\n", encoding="utf-8")

    def test_sparse_sync_excludes_unrelated_and_locks_readonly_0444(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            remote, sha = self._init_upstream_git_repo(root)
            repo = self._make_grimoire_repo(root)

            proc = run_sync_cli(
                "sync",
                "--repo", str(repo),
                "--source-url", str(remote),
                "--ref", "main",
                "--allow-untriaged",
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            up_dir = repo / "upstreams/cursor-plugins"
            self.assertTrue((up_dir / "lock.json").is_file())
            self.assertFalse((repo / "upstreams/cursor-plugins/salesforce").exists())
            self.assertFalse((up_dir / "pstack/assets").exists())
            self.assertFalse((up_dir / "pstack/automations").exists())
            self.assertFalse((up_dir / "pstack/docs/guide/images").exists())
            self.assertFalse((up_dir / "pstack/skills/statechart/scripts/test").exists())

            mirrored_skill = up_dir / "pstack/skills/blast-radius/SKILL.md"
            self.assertTrue(mirrored_skill.is_file())
            self.assertEqual(stat.S_IMODE(mirrored_skill.stat().st_mode), 0o444)

            lock = json.loads((up_dir / "lock.json").read_text(encoding="utf-8"))
            self.assertEqual(lock["pinned_sha"], sha)

            verify_untriaged = run_sync_cli("verify", "--repo", str(repo))
            self.assertEqual(verify_untriaged.returncode, 1)
            self.assertIn("missing triage mapping file", verify_untriaged.stdout)

            self._write_valid_mapping(repo)
            verify_ok = run_sync_cli("verify", "--repo", str(repo))
            self.assertEqual(verify_ok.returncode, 0, verify_ok.stdout + verify_ok.stderr)
            self.assertIn("UPSTREAM_VERIFY: PASS", verify_ok.stdout)

            out_md = root / "LEDGER.md"
            rep = run_sync_cli("report", "--repo", str(repo), "--output", str(out_md))
            self.assertEqual(rep.returncode, 0, rep.stdout + rep.stderr)
            self.assertIn("blast-radius", out_md.read_text(encoding="utf-8"))

    def test_verify_detects_tampered_deleted_extra_and_symlink_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            remote, _ = self._init_upstream_git_repo(root)
            repo = self._make_grimoire_repo(root)
            run_sync_cli("sync", "--repo", str(repo), "--source-url", str(remote), "--allow-untriaged")
            self._write_valid_mapping(repo)
            up_dir = repo / "upstreams/cursor-plugins"
            target = up_dir / "pstack/skills/blast-radius/SKILL.md"
            orig_bytes = target.read_bytes()

            target.chmod(0o644)
            target.write_bytes(orig_bytes + b"\n")
            res1 = su.verify_repo_upstreams(repo, require_present=True)
            self.assertTrue(any("READONLY_LOCK_TAMPERED" in e for e in res1), res1)

            target.write_bytes(orig_bytes)
            target.chmod(0o444)
            self.assertEqual(su.verify_repo_upstreams(repo, require_present=True), [])

            rogue = self._write(up_dir, "pstack/skills/rogue.md", "untracked edit\n")
            res2 = su.verify_repo_upstreams(repo, require_present=True)
            self.assertTrue(any("READONLY_LOCK_EXTRA" in e for e in res2), res2)
            rogue.unlink()

            target.chmod(0o644)
            target.unlink()
            res3 = su.verify_repo_upstreams(repo, require_present=True)
            self.assertTrue(any("READONLY_LOCK_MISSING" in e for e in res3), res3)

            outside = self._write(root, "outside.md", "secret\n")
            target.symlink_to(outside)
            res4 = su.verify_repo_upstreams(repo, require_present=True)
            self.assertTrue(any("symlink forbidden" in e for e in res4), res4)

    def test_sync_rejects_trojan_source_and_unicode_tag_smuggling(self) -> None:
        for label, bad_payload in (
            ("bidi_override", "---\nname: bad\n---\nSafe \u202ehidden\n"),
            ("tag_smuggling", "---\nname: bad\n---\nSafe \U000e0041\U000e0042\n"),
            ("zero_width_space", "---\nname: bad\n---\nSafe\u200bword\n"),
        ):
            with self.subTest(label=label), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                remote, _ = self._init_upstream_git_repo(
                    root, extra_files={"pstack/skills/injected/SKILL.md": bad_payload}
                )
                repo = self._make_grimoire_repo(root)
                proc = run_sync_cli(
                    "sync", "--repo", str(repo), "--source-url", str(remote), "--allow-untriaged"
                )
                self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
                self.assertIn("untrusted text hygiene failure", proc.stdout)
                self.assertFalse((repo / "upstreams/cursor-plugins/lock.json").exists())

    def test_bump_triggers_needs_re_triage_and_untriaged_unit_until_reviewed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            remote, _ = self._init_upstream_git_repo(root)
            repo = self._make_grimoire_repo(root)
            run_sync_cli("sync", "--repo", str(repo), "--source-url", str(remote), "--allow-untriaged")
            self._write_valid_mapping(repo)
            self.assertEqual(su.verify_repo_upstreams(repo, require_present=True), [])

            self._write(
                remote,
                "pstack/skills/blast-radius/SKILL.md",
                "---\nname: blast-radius\ndescription: Updated upstream v2\n---\n# Blast radius v2\n",
            )
            self._write(
                remote,
                "pstack/skills/brand-new/SKILL.md",
                "---\nname: brand-new\ndescription: Brand new skill\n---\n# Brand new\n",
            )
            env = {
                **os.environ,
                "GIT_AUTHOR_NAME": "Test",
                "GIT_AUTHOR_EMAIL": "test@example.com",
                "GIT_COMMITTER_NAME": "Test",
                "GIT_COMMITTER_EMAIL": "test@example.com",
            }
            subprocess.run(["git", "add", "."], cwd=remote, env=env, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "upstream v2"], cwd=remote, env=env, check=True)

            bump = run_sync_cli(
                "--bump", "--repo", str(repo), "--source-url", str(remote), "--allow-untriaged"
            )
            self.assertEqual(bump.returncode, 0, bump.stdout + bump.stderr)

            issues = su.verify_repo_upstreams(repo, require_present=True)
            joined = "\n".join(issues)
            self.assertIn("pinned_sha", joined)
            self.assertIn("UNTRIAGED_UPSTREAM_UNIT skill:brand-new", joined)
            self.assertIn("NEEDS_RE_TRIAGE skill:blast-radius", joined)

    def test_skills_directory_isolation_breach_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = self._make_grimoire_repo(Path(td))
            self._write(repo, "skills/pstack/SKILL.md", "raw upstream leak\n")
            issues = su.verify_repo_upstreams(repo)
            self.assertTrue(any("isolation breach" in e for e in issues), issues)

    def test_deploy_local_check_and_deploy_enforce_upstream_readonly_lock(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            remote, _ = self._init_upstream_git_repo(root)
            repo = self._make_grimoire_repo(root)
            real_bench = TOOLS_DIR / "skill-benchmark" / "benchmark.py"
            self._write(repo, "tools/skill-benchmark/benchmark.py", real_bench.read_text(encoding="utf-8"))
            shutil.copy2(real_bench.with_name("probe-pi-guards.mjs"), repo / "tools/skill-benchmark")
            self._write(
                repo,
                "tools/skill-benchmark/suites/review.json",
                json.dumps({
                    "schema_version": 1,
                    "name": "review",
                    "skills": {
                        "change-review": {"name": "change-review", "files": ["skills/change-review/SKILL.md"]},
                        "empirical-root-cause-spike": {
                            "name": "empirical-root-cause-spike",
                            "files": ["skills/empirical-root-cause-spike/SKILL.md"],
                        },
                    },
                }),
            )
            run_sync_cli("sync", "--repo", str(repo), "--source-url", str(remote), "--allow-untriaged")
            self._write_valid_mapping(repo)

            spec_target = root / "intent-specialists"
            spec_target.mkdir()
            ms_cfg = self._write(root, "ms.toml", f'[skill_paths]\nglobal = ["{repo / "skills"}"]\n')

            mirrored = repo / "upstreams/cursor-plugins/pstack/skills/blast-radius/SKILL.md"
            orig = mirrored.read_bytes()
            mirrored.chmod(0o644)
            mirrored.write_bytes(orig + b"# unauthorized local edit\n")

            bad_deploy = subprocess.run(
                [
                    sys.executable, str(DEPLOY_PY), "deploy",
                    "--repo", str(repo),
                    "--specialists-dir", str(spec_target),
                    "--ms-config", str(ms_cfg),
                    "--skip-ms-index",
                ],
                capture_output=True, text=True,
            )
            self.assertEqual(bad_deploy.returncode, 1, bad_deploy.stdout + bad_deploy.stderr)
            self.assertIn("UPSTREAM LOCK FAILED", bad_deploy.stdout)
            self.assertIn("READONLY_LOCK_TAMPERED", bad_deploy.stdout)
            self.assertFalse((spec_target / "scout.md").exists())

            mirrored.write_bytes(orig)
            mirrored.chmod(0o444)

            ok_deploy = subprocess.run(
                [
                    sys.executable, str(DEPLOY_PY), "deploy",
                    "--repo", str(repo),
                    "--specialists-dir", str(spec_target),
                    "--ms-config", str(ms_cfg),
                    "--pi-extensions-dir", str(root / "pi-ext"),
                    "--skip-ms-index",
                ],
                capture_output=True, text=True,
            )
            self.assertEqual(ok_deploy.returncode, 0, ok_deploy.stdout + ok_deploy.stderr)
            self.assertTrue((spec_target / "scout.md").is_file())

            ok_check = subprocess.run(
                [
                    sys.executable, str(DEPLOY_PY), "check",
                    "--repo", str(repo),
                    "--specialists-dir", str(spec_target),
                    "--ms-config", str(ms_cfg),
                    "--pi-extensions-dir", str(root / "pi-ext"),
                    "--require-upstreams",
                ],
                capture_output=True, text=True,
            )
            self.assertEqual(ok_check.returncode, 0, ok_check.stdout + ok_check.stderr)
            self.assertIn("Upstreams lock:  PASS", ok_check.stdout)
            self.assertIn("DEPLOY_CHECK: PASS", ok_check.stdout)


if __name__ == "__main__":
    unittest.main()
