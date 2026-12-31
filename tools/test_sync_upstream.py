#!/usr/bin/env python3
"""Unit tests for tools/sync_upstream.py and deploy_local.py upstream lock gates."""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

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

    def _init_tigerbeetle_git_repo(self, root: Path) -> tuple[Path, str]:
        remote = root / "upstream-tigerbeetle"
        self._write(remote, "src/vsr.zig", "// Zig source outside docs/\n")
        self._write(remote, "docs/TIGER_STYLE.md", "# TigerStyle\nAssert positive and negative space.\n")
        self._write(remote, "docs/internals/vopr.md", "# The VOPR\nDeterministic simulation testing.\n")
        self._write(remote, "docs/internals/ARCHITECTURE.md", "# Architecture\n")
        self._write(remote, "docs/operating/hardware.md", "# Excluded ops manual\n")
        self._write(remote, "docs/assets/logo.png", b"\x89PNG\r\n\x1a\n\x00binary")

        env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=remote, env=env, check=True)
        subprocess.run(["git", "add", "."], cwd=remote, env=env, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "init tigerbeetle upstream"], cwd=remote, env=env, check=True)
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
        (up_dir / "LEDGER.md").write_text(su.render_markdown_report(lock, mapping), encoding="utf-8")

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
                transport=None,
                include_file=[],
            )
            uid, url, ref, roots, ex_pref, _, transport, include_files = su.resolve_sync_parameters(repo, args)
            self.assertEqual(uid, "gacui")
            self.assertEqual(url, su.GACUI_SOURCE_URL)
            self.assertEqual(ref, "master")
            self.assertEqual(roots, (".github",))
            self.assertEqual(ex_pref, (".github/TaskLogs/",))
            self.assertEqual(transport, "git_sparse")
            self.assertEqual(include_files, ())

    def test_tigerbeetle_docs_sparse_sync_and_unit_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tb_remote, sha = self._init_tigerbeetle_git_repo(root)
            repo = self._make_grimoire_repo(root)

            proc = run_sync_cli(
                "sync",
                "--repo", str(repo),
                "--upstream", "tigerbeetle",
                "--source-url", str(tb_remote),
                "--allow-untriaged",
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            up_dir = repo / "upstreams/tigerbeetle"
            self.assertFalse((up_dir / "docs/operating").exists())
            self.assertFalse((up_dir / "docs/assets").exists())
            self.assertTrue((up_dir / "docs/TIGER_STYLE.md").is_file())
            self.assertEqual(stat.S_IMODE((up_dir / "docs/TIGER_STYLE.md").stat().st_mode), 0o444)

            lock = su.load_strict_json(up_dir / "lock.json")
            self.assertEqual(lock["pinned_sha"], sha)
            units = su.discover_trackable_units(lock["files"])
            self.assertEqual(
                set(units.keys()),
                {"guideline:TIGER_STYLE", "guide:internals-ARCHITECTURE", "guide:internals-vopr"},
            )
            self._write_valid_mapping(repo, upstream_id="tigerbeetle")
            self.assertEqual(su.verify_repo_upstreams(repo, require_present=True), [])

    def test_gitiles_and_http_static_transports_prune_and_pinned_rematerialization(self) -> None:
        sha_v1 = "1" * 40
        sha_v2 = "2" * 40
        state = {
            "head": sha_v1,
            "commits": {
                sha_v1: {
                    "time": "Mon Dec 14 18:22:10 2026 +0000",
                    "files": {
                        "docs/security/rule-of-2.md": b"# The Rule Of 2\nPick at most two.\n",
                        "docs/threading_and_tasks.md": b"# Threading and Tasks\nPrefer sequences.\n",
                    },
                },
                sha_v2: {
                    "time": "Tue Dec 15 09:00:00 2026 +0000",
                    "files": {
                        "docs/security/rule-of-2.md": b"# The Rule Of 2 v2\nUpdated.\n",
                        "docs/threading_and_tasks.md": b"# Threading and Tasks\nPrefer sequences.\n",
                    },
                },
            },
            "sqlite": {
                "testing.html": b"<html><body><h1>How SQLite Is Tested</h1><p>This page was last updated on 2026-04-21 10:28:59Z</p></body></html>\n",
                "assert.html": b"<html><body><h1>The Use Of assert()</h1><p>This page was last updated on 2026-10-01 12:14:56Z</p></body></html>\n",
            },
        }

        def fake_http_get(url: str, *, timeout: int = 60) -> tuple[bytes, dict[str, str]]:
            cr_prefix = su.CHROMIUM_SOURCE_URL + "/+/"
            sq_prefix = su.SQLITE_SOURCE_URL + "/"
            if url.startswith(cr_prefix):
                rest = url[len(cr_prefix):]
                path_part, _, query = rest.partition("?")
                if query == "format=JSON":
                    ref_key = state["head"] if path_part in ("refs/heads/main", "main") else path_part
                    c_info = state["commits"][ref_key]
                    payload = b")]}'\n" + json.dumps({
                        "commit": ref_key,
                        "committer": {"time": c_info["time"]},
                    }).encode("utf-8")
                    return payload, {}
                if query == "format=TEXT":
                    c_sha, _, rel_file = path_part.partition("/")
                    return base64.b64encode(state["commits"][c_sha]["files"][rel_file]), {}
            if url.startswith(sq_prefix):
                fname = url[len(sq_prefix):]
                return state["sqlite"][fname], {}
            raise su.UpstreamError(f"unexpected URL {url}")

        def run_inproc(*cli_args: str) -> tuple[int, str]:
            buf = io.StringIO()
            parsed = su.build_parser().parse_args(list(cli_args))
            with redirect_stdout(buf):
                rc = parsed.func(parsed)
            return rc, buf.getvalue()

        with patch.object(su, "_http_get_bytes", side_effect=fake_http_get), tempfile.TemporaryDirectory() as td:
            repo = self._make_grimoire_repo(Path(td))
            rc, out = run_inproc(
                "sync", "--repo", str(repo), "--upstream", "chromium",
                "--include-file", "docs/security/rule-of-2.md",
                "--include-file", "docs/threading_and_tasks.md",
                "--allow-untriaged",
            )
            self.assertEqual(rc, 0, out)
            cr_dir = repo / "upstreams/chromium"
            cr_lock = su.load_strict_json(cr_dir / "lock.json")
            self.assertEqual(cr_lock["pinned_sha"], sha_v1)
            self.assertEqual(cr_lock["transport"], "gitiles")
            self.assertEqual(
                set(su.discover_trackable_units(cr_lock["files"]).keys()),
                {"guideline:security-rule-of-2", "guideline:threading_and_tasks"},
            )
            self._write_valid_mapping(repo, upstream_id="chromium")
            self.assertEqual(su.verify_repo_upstreams(repo, require_present=True), [])

            rc_p, out_p = run_inproc("prune-mirror", "--repo", str(repo), "--upstream", "chromium")
            self.assertEqual(rc_p, 0, out_p)
            self.assertFalse((cr_dir / "docs").exists())

            state["head"] = sha_v2
            rc_r, out_r = run_inproc("sync", "--repo", str(repo), "--upstream", "chromium", "--pinned")
            self.assertEqual(rc_r, 0, out_r)
            self.assertIn("Pick at most two.", (cr_dir / "docs/security/rule-of-2.md").read_text(encoding="utf-8"))

            rc_sq, out_sq = run_inproc(
                "sync", "--repo", str(repo), "--upstream", "sqlite",
                "--include-file", "docs/testing.html",
                "--include-file", "docs/assert.html",
                "--allow-untriaged",
            )
            self.assertEqual(rc_sq, 0, out_sq)
            sq_dir = repo / "upstreams/sqlite"
            sq_lock = su.load_strict_json(sq_dir / "lock.json")
            self.assertEqual(sq_lock["transport"], "http_static")
            self.assertEqual(sq_lock["pinned_commit_date"], "2026-10-01T12:14:56+00:00")
            self.assertEqual(
                set(su.discover_trackable_units(sq_lock["files"]).keys()),
                {"guide:testing", "guideline:assert"},
            )
            self._write_valid_mapping(repo, upstream_id="sqlite")
            self.assertEqual(su.verify_repo_upstreams(repo, require_present=True), [])

            state["sqlite"]["testing.html"] += b"<!-- mutated -->\n"
            rc_d, out_d = run_inproc("sync", "--repo", str(repo), "--upstream", "sqlite", "--pinned")
            self.assertEqual(rc_d, 1)
            self.assertIn("drifted from requested pinned_sha", out_d)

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

    def test_rust_corpora_file_and_dir_sparse_roots_prune_and_unit_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = {
                **os.environ,
                "GIT_AUTHOR_NAME": "Test",
                "GIT_AUTHOR_EMAIL": "test@example.com",
                "GIT_COMMITTER_NAME": "Test",
                "GIT_COMMITTER_EMAIL": "test@example.com",
            }
            ra_remote = root / "upstream-rust-analyzer"
            self._write(ra_remote, "CLAUDE.md", "# CLAUDE\nAssert invariants.\n")
            self._write(ra_remote, "Cargo.toml", "[workspace]\n")
            self._write(ra_remote, "docs/book/src/contributing/architecture.md", "# Architecture\n")
            self._write(ra_remote, "docs/book/src/contributing/style.md", "# Style\n")
            self._write(ra_remote, "docs/book/src/contributing/testing.md", "# Testing\n")
            self._write(ra_remote, "crates/hir/src/lib.rs", "// excluded source\n")
            subprocess.run(["git", "init", "-q", "-b", "master"], cwd=ra_remote, env=env, check=True)
            subprocess.run(["git", "add", "."], cwd=ra_remote, env=env, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init ra"], cwd=ra_remote, env=env, check=True)

            br_remote = root / "upstream-beautifulrust"
            self._write(br_remote, "skills/rust-best-practices/SKILL.md", "---\nname: rust-best-practices\n---\n")
            self._write(br_remote, "skills/rust-best-practices/references/effective-rust.md", "# Effective Rust\n")
            self._write(br_remote, "skills/rust-best-practices/evals/case1.md", "excluded eval\n")
            self._write(br_remote, "lints/lints.toml", "[lints.clippy]\n")
            self._write(br_remote, "lints/check/src/lib.rs", "// excluded check crate\n")
            subprocess.run(["git", "init", "-q", "-b", "main"], cwd=br_remote, env=env, check=True)
            subprocess.run(["git", "add", "."], cwd=br_remote, env=env, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init br"], cwd=br_remote, env=env, check=True)

            tob_remote = root / "upstream-tob"
            self._write(tob_remote, "plugins/rust-review/skills/rust-review/SKILL.md", "---\nname: rust-review\n---\n")
            self._write(tob_remote, "plugins/rust-review/skills/rust-review/references/unsafe.md", "# Unsafe\u200b\n")
            self._write(tob_remote, "plugins/rust-review/prompts/clusters/unsafe-boundary.md", "# Cluster\n")
            self._write(tob_remote, "plugins/modern-python/skills/modern-python/SKILL.md", "---\nname: modern-python\n---\n")
            shim_dir = tob_remote / "plugins/modern-python/hooks/shims"
            shim_dir.mkdir(parents=True, exist_ok=True)
            (shim_dir / "pip3").symlink_to("uv-shim")
            self._write(tob_remote, "README.md", "# Excluded root doc\n")
            subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tob_remote, env=env, check=True)
            subprocess.run(["git", "add", "."], cwd=tob_remote, env=env, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init tob"], cwd=tob_remote, env=env, check=True)

            repo = self._make_grimoire_repo(root)
            for uid, remote in (
                ("rust-analyzer", ra_remote),
                ("beautifulrust", br_remote),
                ("trailofbits-skills", tob_remote),
            ):
                proc = run_sync_cli(
                    "sync", "--repo", str(repo), "--upstream", uid,
                    "--source-url", str(remote), "--allow-untriaged",
                )
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self._write_valid_mapping(repo, upstream_id=uid)

            ra_dir = repo / "upstreams/rust-analyzer"
            self.assertTrue((ra_dir / "CLAUDE.md").is_file())
            self.assertFalse((ra_dir / "Cargo.toml").exists())
            self.assertEqual(stat.S_IMODE((ra_dir / "CLAUDE.md").stat().st_mode), 0o444)
            ra_units = su.discover_trackable_units(su.load_strict_json(ra_dir / "lock.json")["files"])
            self.assertEqual(
                set(ra_units.keys()),
                {
                    "instruction:CLAUDE",
                    "guide:book-src-contributing-architecture",
                    "guideline:book-src-contributing-style",
                    "guide:book-src-contributing-testing",
                },
            )

            br_units = su.discover_trackable_units(
                su.load_strict_json(repo / "upstreams/beautifulrust/lock.json")["files"]
            )
            self.assertEqual(
                set(br_units.keys()),
                {
                    "skill:rust-best-practices",
                    "guide:rust-best-practices-effective-rust",
                    "guideline:lints-lints",
                },
            )

            tob_units = su.discover_trackable_units(
                su.load_strict_json(repo / "upstreams/trailofbits-skills/lock.json")["files"]
            )
            self.assertEqual(
                set(tob_units.keys()),
                {
                    "skill:rust-review",
                    "guide:rust-review-unsafe",
                    "prompt:cluster-unsafe-boundary",
                    "skill:modern-python",
                },
            )

            self.assertEqual(su.verify_repo_upstreams(repo, require_present=True), [])
            prune = run_sync_cli("prune-mirror", "--repo", str(repo))
            self.assertEqual(prune.returncode, 0, prune.stdout + prune.stderr)
            self.assertFalse((ra_dir / "CLAUDE.md").exists())
            self.assertFalse((ra_dir / "docs").exists())
            self.assertEqual(su.verify_repo_upstreams(repo, require_present=True), [])

            remat = run_sync_cli("sync", "--repo", str(repo), "--upstream", "rust-analyzer", "--pinned")
            self.assertEqual(remat.returncode, 0, remat.stdout + remat.stderr)
            self.assertTrue((ra_dir / "CLAUDE.md").is_file())
            self.assertEqual(su.verify_repo_upstreams(repo, require_present=True), [])

    def test_docc_tokio_standalone_refs_and_extensionless_docs_discovery(self) -> None:
        files = {
            "SKILL.md": {"sha256": "1" * 64, "bytes": 10},
            "command.md": {"sha256": "f" * 64, "bytes": 10},
            "references/build_settings.md": {"sha256": "2" * 64, "bytes": 10},
            "Guide.docc/MigrationGuide.md": {"sha256": "3" * 64, "bytes": 10},
            "Guide.docc/DataRaceSafety.md": {"sha256": "4" * 64, "bytes": 10},
            "Sources/Testing/Testing.docc/ParameterizedTesting.md": {"sha256": "5" * 64, "bytes": 10},
            "content/tokio/tutorial/select.md": {"sha256": "6" * 64, "bytes": 10},
            "content/tokio/topics/shutdown.md": {"sha256": "7" * 64, "bytes": 10},
            "docs/renderingng-architecture": {"sha256": "8" * 64, "bytes": 10},
            "docs/avoiding-fallback-in-distributed-systems": {"sha256": "9" * 64, "bytes": 10},
            "fast/hints.md": {"sha256": "a" * 64, "bytes": 10},
            "website/docs/cookies.md": {"sha256": "b" * 64, "bytes": 10},
            "libavcodec/avcodec.h": {"sha256": "c" * 64, "bytes": 10},
            "doc/examples/demux_decode.c": {"sha256": "d" * 64, "bytes": 10},
            "webgpu-best-practices/buffer-uploads.md": {"sha256": "e" * 64, "bytes": 10},
            "skills/animate/RECIPES.md": {"sha256": "0" * 64, "bytes": 10},
            "rules/anti-patterns.md": {"sha256": "1" * 63 + "a", "bytes": 10},
            "content/patterns/tabs/tabs-pattern.html": {"sha256": "1" * 63 + "b", "bytes": 10},
            "src/patterns/validation/index.md": {"sha256": "1" * 63 + "c", "bytes": 10},
        }
        units = su.discover_trackable_units(files)
        self.assertEqual(
            set(units.keys()),
            {
                "skill:root-skill",
                "guideline:command",
                "guide:ref-build_settings",
                "guide:MigrationGuide",
                "guide:DataRaceSafety",
                "guide:ParameterizedTesting",
                "guide:tutorial-select",
                "guide:topics-shutdown",
                "guide:renderingng-architecture",
                "guide:avoiding-fallback-in-distributed-systems",
                "guideline:fast-hints",
                "guide:watchman-cookies",
                "guideline:libavcodec-avcodec",
                "guide:example-demux_decode",
                "guide:webgpu-buffer-uploads",
                "guide:animate-RECIPES",
                "guideline:rule-anti-patterns",
                "guide:apg-tabs",
                "guide:govuk-validation",
            },
        )
        self.assertTrue(su.matches_excluded_prefix("content/patterns/tabs/examples/a.html", ("*/examples/",)))
        self.assertFalse(su.matches_excluded_prefix("content/patterns/tabs/tabs-pattern.html", ("*/examples/",)))
        escaped = su.sanitize_benign_format_bytes("RTL ‮ spec ⁦iso⁩".encode("utf-8"), escape_bidi_controls=True)
        su.scan_untrusted_bytes("docs/tr9", escaped)
        self.assertIn(b"<U+202E>", escaped)

    def test_static_snapshot_only_normalizes_the_known_render_footer(self) -> None:
        preset = su.UPSTREAM_PRESETS["paulgraham-simply"]
        page = preset.include_files[0]
        body = b"<html></html>\n"
        first = body + b"<!-- html107.prod.store.example Tue Dec 29 03:23:40 PST 2026 -->\n"
        later = body + b"<!-- html103.prod.store.example Tue Dec 29 03:31:43 PST 2026 -->\n"
        stable = body + b"<!-- html107.prod.store.example editorial note -->\n"

        def snapshot(data: bytes, source: str = preset.source_url, path: str = page) -> bytes:
            with patch.object(su, "_http_get_bytes", return_value=(data, {})):
                _, _, files = su.fetch_http_static_upstream(
                    source_url=source, ref=preset.tracked_ref, sparse_roots=preset.sparse_roots,
                    exclude_prefixes=(), include_files=(path,),
                    sanitize_benign_format_chars=preset.sanitize_benign_format_chars,
                )
            return files[path]

        self.assertEqual(snapshot(first), body)
        self.assertEqual(snapshot(later), body)
        self.assertEqual(snapshot(stable), stable)
        self.assertEqual(snapshot(first + body), first + body)
        self.assertEqual(snapshot(first, source="https://other.example"), first)
        self.assertEqual(snapshot(first, path="docs/other.html"), first)
        self.assertEqual(su.sanitize_benign_format_bytes(first), first)

    def test_skills_directory_isolation_breach_fails_closed(self) -> None:
        for leak_dir in ("pstack", *su.UPSTREAM_PRESETS.keys()):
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
            self._write(repo, "tools/_common.py", (TOOLS_DIR / "_common.py").read_text(encoding="utf-8"))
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

            self._write(up_dir, "pstack/rogue.md", "stray\n")
            stray_issues = su.verify_repo_upstreams(repo, require_present=True)
            self.assertTrue(any("READONLY_LOCK_EXTRA" in e for e in stray_issues), stray_issues)
            shutil.rmtree(up_dir / "pstack")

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

    def test_verify_fails_closed_on_missing_or_stale_ledger_and_report_regenerates(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            remote, _ = self._init_upstream_git_repo(root)
            repo = self._make_grimoire_repo(root)
            run_sync_cli("sync", "--repo", str(repo), "--source-url", str(remote), "--allow-untriaged")
            self._write_valid_mapping(repo)
            ledger = repo / "upstreams/cursor-plugins/LEDGER.md"
            self.assertTrue(ledger.is_file())
            self.assertEqual(su.verify_repo_upstreams(repo, require_present=True), [])

            ledger.write_text("# Stale ledger\n", encoding="utf-8")
            stale_issues = su.verify_repo_upstreams(repo, require_present=True)
            self.assertTrue(any("STALE_UPSTREAM_LEDGER" in e for e in stale_issues), stale_issues)

            ledger.unlink()
            missing_issues = su.verify_repo_upstreams(repo, require_present=True)
            self.assertTrue(any("missing distillation ledger" in e for e in missing_issues), missing_issues)

            rep = run_sync_cli("report", "--repo", str(repo), "--upstream", "cursor-plugins", "--output", str(ledger))
            self.assertEqual(rep.returncode, 0, rep.stdout + rep.stderr)
            self.assertEqual(su.verify_repo_upstreams(repo, require_present=True), [])

    def test_skill_companion_helpers_discovered_and_fail_closed_until_triaged(self) -> None:
        files = {
            "skills/gridlines/SKILL.md": {"sha256": "1" * 64, "bytes": 10},
            "skills/gridlines/probe.js": {"sha256": "2" * 64, "bytes": 10},
            "skills/gridlines/audit.mjs": {"sha256": "3" * 64, "bytes": 10},
            "skills/gridlines/agents/openai.yaml": {"sha256": "4" * 64, "bytes": 10},
            "skills/gridlines/package.json": {"sha256": "5" * 64, "bytes": 10},
            "skills/gridlines/test/probe.test.js": {"sha256": "6" * 64, "bytes": 10},
            "plugins/build-ios-apps/skills/ios-memgraph-leaks/SKILL.md": {"sha256": "7" * 64, "bytes": 10},
            "plugins/build-ios-apps/skills/ios-memgraph-leaks/scripts/capture_sim_memgraph.sh": {
                "sha256": "8" * 64,
                "bytes": 10,
            },
            "plugins/build-ios-apps/skills/ios-memgraph-leaks/scripts/test_capture.py": {
                "sha256": "9" * 64,
                "bytes": 10,
            },
            "plugins/constant-time-analysis/ct_analyzer/analyzer.py": {"sha256": "a" * 64, "bytes": 10},
            "plugins/constant-time-analysis/ct_analyzer/tests/test_analyzer.py": {"sha256": "b" * 64, "bytes": 10},
            "plugins/spec-to-code-compliance/skills/spec-to-code-compliance/resources/DIVERGENCE_RUBRIC.md": {
                "sha256": "c" * 64,
                "bytes": 10,
            },
            "plugins/differential-review/skills/differential-review/adversarial.md": {
                "sha256": "d" * 64,
                "bytes": 10,
            },
            "plugins/rust-review/prompts/general/union-ub-finder.md": {"sha256": "e" * 64, "bytes": 10},
            "plugins/gh-cli/hooks/setup-shims.sh": {"sha256": "f" * 64, "bytes": 10},
            "plugins/gh-cli/hooks/setup-shims.bats": {"sha256": "0" * 64, "bytes": 10},
            "pstack/skills/typescript-best-practices/references/patterns.md": {"sha256": "1" * 63 + "2", "bytes": 10},
            "pstack/skills/poteto-mode/worker.md": {"sha256": "1" * 63 + "3", "bytes": 10},
            "pstack/docs/guide/01-setup.md": {"sha256": "1" * 63 + "4", "bytes": 10},
            ".github/Ubuntu/vl/cmd/vbuild": {"sha256": "1" * 63 + "5", "bytes": 10},
            "scripts/measure_reference.py": {"sha256": "1" * 63 + "6", "bytes": 10},
            "assets/style-explorer.html": {"sha256": "1" * 63 + "7", "bytes": 10},
            "assets/fonts/instrument-serif/OFL.txt": {"sha256": "1" * 63 + "8", "bytes": 10},
            "skills/gridlines/VERSION": {"sha256": "1" * 63 + "b", "bytes": 10},
            "agent/lib/scan.mjs": {"sha256": "1" * 63 + "9", "bytes": 10},
            "agent/bin/transitions-agent.mjs": {"sha256": "1" * 63 + "a", "bytes": 10},
            "skills/productivity/writing-for-agents/SKILL.md": {"sha256": "1" * 63 + "c", "bytes": 10},
            "skills/productivity/writing-for-agents/SKILL-MECHANICS.md": {"sha256": "1" * 63 + "d", "bytes": 10},
            "skills/productivity/writing-for-agents/agents/openai.yaml": {"sha256": "1" * 63 + "e", "bytes": 10},
            "skills/kubai-design-tips/SKILL.md": {"sha256": "1" * 63 + "f", "bytes": 10},
            "skills/kubai-design-tips/catalog/components.md": {"sha256": "2" * 63 + "1", "bytes": 10},
        }
        units = su.discover_trackable_units(files)
        self.assertEqual(
            set(units.keys()),
            {
                "skill:gridlines",
                "helper:gridlines-probe.js",
                "helper:gridlines-audit.mjs",
                "skill:ios-memgraph-leaks",
                "helper:ios-memgraph-leaks-scripts-capture_sim_memgraph.sh",
                "helper:constant-time-analysis-ct_analyzer-analyzer.py",
                "guide:spec-to-code-compliance-resources-DIVERGENCE_RUBRIC",
                "guide:differential-review-adversarial",
                "prompt:general-union-ub-finder",
                "helper:gh-cli-hooks-setup-shims.sh",
                "guide:typescript-best-practices-patterns",
                "guide:poteto-mode-worker",
                "guide:pstack-guide-01-setup",
                "helper:ubuntu-vl-cmd-vbuild",
                "helper:root-scripts-measure_reference.py",
                "helper:root-assets-style-explorer.html",
                "helper:agent-lib-scan.mjs",
                "helper:agent-bin-transitions-agent.mjs",
                "skill:writing-for-agents",
                "guide:writing-for-agents-SKILL-MECHANICS",
                "skill:kubai-design-tips",
                "guide:kubai-design-tips-catalog-components",
            },
        )

    def test_ast_grep_agent_skill_preset_sparse_sync_and_unit_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = self._make_grimoire_repo(root)
            args = argparse.Namespace(
                upstream=None,
                source_url="https://github.com/ast-grep/agent-skill/tree/main/ast-grep/skills",
                ref=None,
                sparse_root=[],
                exclude_prefix=[],
                exclude_ext=[],
                transport=None,
                include_file=[],
            )
            uid, url, ref, roots, ex_pref, _, transport, include_files = su.resolve_sync_parameters(repo, args)
            self.assertEqual(uid, "ast-grep-agent-skill")
            self.assertEqual(url, su.AST_GREP_AGENT_SKILL_SOURCE_URL)
            self.assertEqual(ref, "main")
            self.assertEqual(roots, ("ast-grep/skills",))

            preset_args = argparse.Namespace(
                upstream="ast-grep-agent-skill",
                source_url=None,
                ref=None,
                sparse_root=[],
                exclude_prefix=[],
                exclude_ext=[],
                transport=None,
                include_file=[],
            )
            uid2, url2, ref2, roots2, ex_pref2, _, transport2, include_files2 = su.resolve_sync_parameters(repo, preset_args)
            self.assertEqual(uid2, "ast-grep-agent-skill")
            self.assertEqual(url2, su.AST_GREP_AGENT_SKILL_SOURCE_URL)
            self.assertEqual(ref2, "main")
            self.assertEqual(roots2, ("ast-grep/skills",))
            self.assertEqual(ex_pref2, ())
            self.assertEqual(transport2, "git_sparse")
            self.assertEqual(include_files2, ())

            remote = root / "upstream-ast-grep-agent-skill"
            self._write(remote, "README.md", "# excluded root readme\n")
            self._write(
                remote,
                "ast-grep/skills/ast-grep/SKILL.md",
                "---\nname: ast-grep\ndescription: Structural AST search\n---\n# ast-grep\n",
            )
            self._write(
                remote,
                "ast-grep/skills/ast-grep/references/rule_reference.md",
                "# Rule Reference\ninside / has / not / fix\n",
            )
            self._write(
                remote,
                "ast-grep/skills/ast-grep-outline/SKILL.md",
                "---\nname: ast-grep-outline\ndescription: Structural outline\n---\n# outline\n",
            )
            env = {
                **os.environ,
                "GIT_AUTHOR_NAME": "Test",
                "GIT_AUTHOR_EMAIL": "test@example.com",
                "GIT_COMMITTER_NAME": "Test",
                "GIT_COMMITTER_EMAIL": "test@example.com",
            }
            subprocess.run(["git", "init", "-q", "-b", "main"], cwd=remote, env=env, check=True)
            subprocess.run(["git", "add", "."], cwd=remote, env=env, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init ast-grep"], cwd=remote, env=env, check=True)
            sha = subprocess.run(
                ["git", "rev-parse", "HEAD"], cwd=remote, env=env, capture_output=True, text=True, check=True
            ).stdout.strip()

            proc = run_sync_cli(
                "sync",
                "--repo", str(repo),
                "--upstream", "ast-grep-agent-skill",
                "--source-url", str(remote),
                "--metadata-only",
                "--allow-untriaged",
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            up_dir = repo / "upstreams/ast-grep-agent-skill"
            lock = su.load_strict_json(up_dir / "lock.json")
            self.assertEqual(lock["pinned_sha"], sha)
            self.assertFalse(lock["materialized"])
            self.assertEqual(
                set(lock["files"].keys()),
                {
                    "ast-grep/skills/ast-grep/SKILL.md",
                    "ast-grep/skills/ast-grep/references/rule_reference.md",
                    "ast-grep/skills/ast-grep-outline/SKILL.md",
                },
            )
            units = su.discover_trackable_units(lock["files"])
            self.assertEqual(
                set(units.keys()),
                {"skill:ast-grep", "guide:ast-grep-rule_reference", "skill:ast-grep-outline"},
            )
            self._write_valid_mapping(repo, upstream_id="ast-grep-agent-skill")
            self.assertEqual(su.verify_repo_upstreams(repo, require_present=True), [])


if __name__ == "__main__":
    unittest.main()
