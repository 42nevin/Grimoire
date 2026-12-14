#!/usr/bin/env python3
"""Unit tests for tools/sync_upstream.py and deploy_local.py upstream lock gates."""

from __future__ import annotations

import argparse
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

    def _init_gacui_git_repo(self, root: Path) -> tuple[Path, str]:
        remote = root / "upstream-gacui"
        self._write(remote, "Source/GacUI.cpp", "// C++ source outside .github\n")
        self._write(remote, ".github/copilot-instructions.md", "# General Instruction\nCrash early.\n")
        self._write(remote, ".github/prompts/investigate.prompt.md", "# Investigate\nWrite proposal before run.\n")
        self._write(remote, ".github/Guidelines/Running-ComputerUse.md", "# Computer Use\nOut-of-process modal unblock.\n")
        self._write(remote, ".github/Jobs/DebugTuiControlTestSop.md", "# TUI SOP\nLegacy terminal first.\n")
        self._write(remote, ".github/Jobs/job.rpXPlat.prompt.md", "# Cross-Platform\nCartesian test matrix card.\n")
        self._write(remote, ".github/KnowledgeBase/Index.md", "# KB Index\n")
        self._write(remote, ".github/KnowledgeBase/Learning.md", "# !!!LEARNING!!!\n- Verify generated artifacts [35]\n")
        self._write(remote, ".github/KnowledgeBase/KB_GacUI_Design_PointInput.md", "# Point Input\n")
        self._write(remote, ".github/KnowledgeBase/manual/coding-agent/project-md.md", "# Project.md\n")
        self._write(remote, ".github/KnowledgeBase/manual/gacui/coding-agent/automation-service.md", "# AutomationService\n")
        self._write(remote, ".github/KnowledgeBase/manual/unittest/gacui_frame.md", "# Snapshots and Frames\n")
        self._write(remote, ".github/Learning/Learning_Coding.md", "# !!!LEARNING!!!\n")
        self._write(remote, ".github/Scripts/copilotExecute.ps1", "param([string]$Mode)\n")
        self._write(remote, ".github/Ubuntu/build.sh", "#!/usr/bin/env bash\n")
        self._write(remote, ".github/TaskLogs/ThemeRefreshRequests.csv", "col1,col2\n1,2\n")

        env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }
        subprocess.run(["git", "init", "-q", "-b", "master"], cwd=remote, env=env, check=True)
        subprocess.run(["git", "add", "."], cwd=remote, env=env, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "init gacui upstream"], cwd=remote, env=env, check=True)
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

    def test_github_tree_url_normalization_and_gacui_preset(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = self._make_grimoire_repo(Path(td))
            args = argparse.Namespace(
                upstream=None,
                source_url="https://github.com/vczh-libraries/GacUI/tree/master/.github",
                ref=None,
                sparse_root=[],
                exclude_prefix=[],
                exclude_ext=[],
            )
            uid, url, ref, roots, ex_pref, _ = su.resolve_sync_parameters(repo, args)
            self.assertEqual(uid, "gacui")
            self.assertEqual(url, "https://github.com/vczh-libraries/GacUI.git")
            self.assertEqual(ref, "master")
            self.assertEqual(roots, (".github",))
            self.assertEqual(ex_pref, (".github/TaskLogs/",))

    def test_gacui_dot_github_sparse_sync_discovery_bump_and_report(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            gac_remote, sha = self._init_gacui_git_repo(root)
            repo = self._make_grimoire_repo(root)

            proc = run_sync_cli(
                "sync",
                "--repo", str(repo),
                "--upstream", "gacui",
                "--source-url", str(gac_remote),
                "--allow-untriaged",
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            up_dir = repo / "upstreams/gacui"
            self.assertTrue((up_dir / "lock.json").is_file())
            self.assertFalse((up_dir / "Source").exists())
            self.assertFalse((up_dir / ".github/TaskLogs").exists())

            instr = up_dir / ".github/copilot-instructions.md"
            self.assertTrue(instr.is_file())
            self.assertEqual(stat.S_IMODE(instr.stat().st_mode), 0o444)

            lock = su.load_strict_json(up_dir / "lock.json")
            self.assertEqual(lock["pinned_sha"], sha)
            self.assertEqual(lock["tracked_ref"], "master")
            self.assertEqual(lock["sparse_roots"], [".github"])

            units = su.discover_trackable_units(lock["files"])
            expected_uids = {
                "instruction:copilot-instructions",
                "prompt:investigate",
                "guideline:Running-ComputerUse",
                "job:DebugTuiControlTestSop",
                "job:job.rpXPlat",
                "guide:KnowledgeBase_Index",
                "learning:KnowledgeBase_Learning",
                "guide:coding-agent-project-md",
                "guide:gacui-coding-agent-automation-service",
                "guide:unittest-gacui_frame",
                "learning:Learning_Coding",
                "helper:copilotExecute",
                "helper:ubuntu-build",
            }
            self.assertEqual(set(units.keys()), expected_uids)

            self._write_valid_mapping(repo, upstream_id="gacui")
            verify_ok = run_sync_cli("verify", "--repo", str(repo))
            self.assertEqual(verify_ok.returncode, 0, verify_ok.stdout + verify_ok.stderr)

            out_md = root / "GACUI_LEDGER.md"
            rep = run_sync_cli("report", "--repo", str(repo), "--upstream", "gacui", "--output", str(out_md))
            self.assertEqual(rep.returncode, 0, rep.stdout + rep.stderr)
            md_text = out_md.read_text(encoding="utf-8")
            self.assertIn("Root Instructions", md_text)
            self.assertIn("Workflow Prompts", md_text)
            self.assertIn("Frequency-Ranked Learning Ledgers", md_text)

            # Lock-aware --bump --upstream gacui reuses locked source_url/ref/sparse_roots
            self._write(gac_remote, ".github/prompts/ask.prompt.md", "# Analysis\nRead-only.\n")
            env = {
                **os.environ,
                "GIT_AUTHOR_NAME": "Test",
                "GIT_AUTHOR_EMAIL": "test@example.com",
                "GIT_COMMITTER_NAME": "Test",
                "GIT_COMMITTER_EMAIL": "test@example.com",
            }
            subprocess.run(["git", "add", "."], cwd=gac_remote, env=env, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "add ask prompt"], cwd=gac_remote, env=env, check=True)

            bump = run_sync_cli("--bump", "--repo", str(repo), "--upstream", "gacui", "--allow-untriaged")
            self.assertEqual(bump.returncode, 0, bump.stdout + bump.stderr)
            issues = su.verify_repo_upstreams(repo, require_present=True)
            self.assertTrue(any("UNTRIAGED_UPSTREAM_UNIT prompt:ask" in e for e in issues), issues)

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
        for leak_dir in ("pstack", "gacui"):
            with self.subTest(leak_dir=leak_dir), tempfile.TemporaryDirectory() as td:
                repo = self._make_grimoire_repo(Path(td))
                self._write(repo, f"skills/{leak_dir}/SKILL.md", "raw upstream leak\n")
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

    def test_prune_mirror_and_on_demand_pinned_rematerialization(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            remote, sha = self._init_upstream_git_repo(root)
            repo = self._make_grimoire_repo(root)

            sync_proc = run_sync_cli("sync", "--repo", str(repo), "--source-url", str(remote), "--allow-untriaged")
            self.assertEqual(sync_proc.returncode, 0, sync_proc.stdout + sync_proc.stderr)
            self._write_valid_mapping(repo)
            up_dir = repo / "upstreams/cursor-plugins"
            self.assertTrue((up_dir / "pstack/skills/blast-radius/SKILL.md").is_file())

            prune = run_sync_cli("prune-mirror", "--repo", str(repo))
            self.assertEqual(prune.returncode, 0, prune.stdout + prune.stderr)
            self.assertFalse((up_dir / "pstack").exists())
            lock = su.load_strict_json(up_dir / "lock.json")
            self.assertIs(lock["materialized"], False)
            self.assertEqual(su.verify_repo_upstreams(repo, require_present=True), [])

            # Stray directory under unmaterialized lock fails closed
            self._write(up_dir, "pstack/rogue.md", "stray\n")
            stray_issues = su.verify_repo_upstreams(repo, require_present=True)
            self.assertTrue(any("READONLY_LOCK_EXTRA" in e for e in stray_issues), stray_issues)
            shutil.rmtree(up_dir / "pstack")

            # Advance remote HEAD; --pinned re-materializes the exact locked SHA, not remote HEAD
            self._write(remote, "pstack/skills/brand-new/SKILL.md", "---\nname: brand-new\n---\n")
            env = {
                **os.environ,
                "GIT_AUTHOR_NAME": "Test",
                "GIT_AUTHOR_EMAIL": "test@example.com",
                "GIT_COMMITTER_NAME": "Test",
                "GIT_COMMITTER_EMAIL": "test@example.com",
            }
            subprocess.run(["git", "add", "."], cwd=remote, env=env, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "advance remote"], cwd=remote, env=env, check=True)

            remat = run_sync_cli("sync", "--repo", str(repo), "--pinned")
            self.assertEqual(remat.returncode, 0, remat.stdout + remat.stderr)
            self.assertTrue((up_dir / "pstack/skills/blast-radius/SKILL.md").is_file())
            self.assertFalse((up_dir / "pstack/skills/brand-new").exists())
            remat_lock = su.load_strict_json(up_dir / "lock.json")
            self.assertEqual(remat_lock["pinned_sha"], sha)
            self.assertNotIn("materialized", remat_lock)
            self.assertEqual(su.verify_repo_upstreams(repo, require_present=True), [])


if __name__ == "__main__":
    unittest.main()
