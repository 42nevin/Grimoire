#!/usr/bin/env python3
"""Unit tests for tools/deploy_local.py."""

from __future__ import annotations

import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

DEPLOY_PY = Path(__file__).resolve().parent / "deploy_local.py"
PLAIN_LANGUAGE_REWRITE = DEPLOY_PY.parents[1] / "pi-extensions" / "plain-language-rewrite.ts"
REASONING_DEDUPE = PLAIN_LANGUAGE_REWRITE.with_name("openai-reasoning-dedupe.ts")
SCOUT_MARKER = "<!-- intent-guard:scout-readonly -->"
SCOUT_GUARD = f'''
function detect(text: string) {{
  return text.includes("{SCOUT_MARKER}");
}}
export default function guard(pi: any) {{
  let active = false;
  pi.on("before_agent_start", (event: any) => {{ active = detect(event.prompt); }});
  pi.on("tool_call", (event: any) => {{
    if (active && event.toolName === "edit") return {{ block: true }};
  }});
}}
'''


def run_cli(*args: str, env=None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(DEPLOY_PY), *args],
        capture_output=True,
        text=True,
        env=env,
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
        shutil.copy2(real_bench.with_name("probe-pi-guards.mjs"), repo / "tools" / "skill-benchmark")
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

    def _check_pi_guard_fixture(self, root: Path, local_guard: str, sentinel: str, *, tracked_guard=SCOUT_GUARD):
        repo, spec_target, _, ms_cfg = self._make_fake_repo(root)
        ms_cfg.write_text(f'[skill_paths]\nglobal = ["{repo / "skills"}"]\n', encoding="utf-8")
        specialist = '---\nname: "Scout"\ndescription: "Mapper"\n---\n' + sentinel + "\n"
        self._write(repo, "specialists/scout.md", specialist)
        for src in (repo / "specialists").glob("*.md"):
            shutil.copy2(src, spec_target)
        self._write(repo, "pi-extensions/role-guard.ts", tracked_guard)
        live = self._write(root, "pi-extensions/role-guard.ts", local_guard)
        self._write(root, "pi-extensions/unrelated.ts", "unmanaged extension")
        proc = run_cli("check", "--repo", str(repo), "--specialists-dir", str(spec_target),
                       "--ms-config", str(ms_cfg), "--pi-extensions-dir", str(live.parent))
        return proc, live

    def test_check_detects_unhandled_sentinel_even_when_the_guard_is_synced(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            guard = SCOUT_GUARD
            proc, live = self._check_pi_guard_fixture(Path(td), guard, "<!-- intent-guard:unknown -->")
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("unhandled Pi guard sentinel", proc.stdout)
            self.assertNotIn("DRIFTED", proc.stdout)
            self.assertEqual(live.read_text(), guard)

    def test_check_accepts_synced_guard_with_active_handler(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proc, _ = self._check_pi_guard_fixture(Path(td), SCOUT_GUARD, SCOUT_MARKER)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("DEPLOY_CHECK: PASS", proc.stdout)

    def test_check_rejects_disconnected_guard_even_when_files_match(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            guard = SCOUT_GUARD.replace('pi.on("tool_call"', 'if (false) pi.on("tool_call"')
            proc, live = self._check_pi_guard_fixture(Path(td), guard, SCOUT_MARKER, tracked_guard=guard)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("unhandled Pi guard sentinel", proc.stdout)
            self.assertNotIn("DRIFTED", proc.stdout)
            self.assertEqual(live.read_text(), guard)

    def test_deploy_dry_run_rejects_exact_role_reminder_breach(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo, spec_target, _, ms_cfg = self._make_fake_repo(Path(td))
            reminder = " ".join(["ResourceBoundaryInvariant"] * 40)
            self._write(repo, "specialists/scout.md",
                        f'---\nname: Scout\ndescription: Mapper\nroleReminder: "{reminder}"\n---\n')
            proc = run_cli("deploy", "--dry-run", "--repo", str(repo),
                           "--specialists-dir", str(spec_target), "--ms-config", str(ms_cfg))
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("roleReminder (120 tok) exceeds max roleReminder tokens (80)", proc.stdout)
            self.assertNotIn("[CREATE/DRY]", proc.stdout)
            self.assertFalse((spec_target / "scout.md").exists())

    def test_deploy_refuses_capped_gate_without_tiktoken_or_uv(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo, spec_target, _, ms_cfg = self._make_fake_repo(Path(td))
            proc = subprocess.run(
                [sys.executable, "-E", "-S", str(DEPLOY_PY), "deploy", "--dry-run",
                 "--repo", str(repo), "--specialists-dir", str(spec_target), "--ms-config", str(ms_cfg)],
                capture_output=True, text=True, env={**os.environ, "PATH": td},
            )
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("requires exact tiktoken", proc.stdout)
            self.assertNotIn("[CREATE/DRY]", proc.stdout)

    def _dry_run_with_http_tripwire(self, root: Path, *, cold_cache: bool):
        repo, spec_target, _, ms_cfg = self._make_fake_repo(root)
        bench_test = Path(__file__).resolve().parent / "skill-benchmark" / "test_benchmark.py"
        env = runpy.run_path(str(bench_test))["install_http_tripwire"](root)
        if cold_cache:
            cache = root / "encoding-cache"
            cache.mkdir()
            env["TIKTOKEN_CACHE_DIR"] = str(cache)
        proc = run_cli("deploy", "--dry-run", "--repo", str(repo),
                       "--specialists-dir", str(spec_target), "--ms-config", str(ms_cfg), env=env)
        self.assertTrue((root / "tripwire-ready").is_file())
        self.assertFalse((root / "http-attempted").exists(), proc.stdout + proc.stderr)
        self.assertFalse((spec_target / "scout.md").exists())
        return proc

    def test_deploy_cold_encoding_cache_fails_without_http(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proc = self._dry_run_with_http_tripwire(Path(td), cold_cache=True)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("tiktoken encoding cache", proc.stdout)
            self.assertIn("TIKTOKEN_CACHE_DIR", proc.stdout)

    def test_deploy_warm_encoding_cache_passes_without_http(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proc = self._dry_run_with_http_tripwire(Path(td), cold_cache=False)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("AUDIT GATE: PASS", proc.stdout)

    def test_check_reports_pi_guard_drift_without_overwriting_live_extension(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            guard = "local changes"
            proc, live = self._check_pi_guard_fixture(Path(td), guard, "<!-- intent-guard:scout-readonly -->")
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn(f"Pi extensions: DRIFTED vs {live.parent.resolve()}: role-guard.ts", proc.stdout)
            self.assertNotIn("unhandled Pi guard sentinel", proc.stdout)
            self.assertNotIn("unrelated.ts", proc.stdout)
            self.assertEqual(live.read_text(), guard)

    def _pi_extension_fixture(self, root: Path, source: Path) -> tuple[list[str], Path]:
        repo, spec_target, _, ms_cfg = self._make_fake_repo(root)
        ms_cfg.write_text(f'[skill_paths]\nglobal = ["{repo / "skills"}"]\n', encoding="utf-8")
        scout = repo / "specialists" / "scout.md"
        scout.write_text(scout.read_text(encoding="utf-8") + f"\n{SCOUT_MARKER}\n", encoding="utf-8")
        for specialist in (repo / "specialists").glob("*.md"):
            shutil.copy2(specialist, spec_target)
        self._write(repo, "pi-extensions/role-guard.ts", SCOUT_GUARD)
        tracked = self._write(repo, f"pi-extensions/{source.name}", source.read_text(encoding="utf-8"))
        return ["--repo", str(repo), "--specialists-dir", str(spec_target), "--ms-config", str(ms_cfg),
                "--pi-extensions-dir", str(root / "pi-extensions")], tracked

    def test_check_lists_uninstalled_plain_language_rewrite_as_optional(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            args, _ = self._pi_extension_fixture(Path(td), PLAIN_LANGUAGE_REWRITE)
            proc = run_cli("check", *args)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("NOT INSTALLED (optional): plain-language-rewrite.ts", proc.stdout)
            self.assertIn("DEPLOY_CHECK: PASS", proc.stdout)
            self.assertFalse((Path(td) / "pi-extensions").exists())

    def test_deploy_dry_run_reports_plain_language_rewrite_drift_without_writing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            args, tracked = self._pi_extension_fixture(root, PLAIN_LANGUAGE_REWRITE)
            live = self._write(root, f"pi-extensions/{tracked.name}", "old extension\n")
            proc = run_cli("deploy", "--dry-run", *args)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("AUDIT GATE: PASS", proc.stdout)
            self.assertIn(f"Pi extensions: DRIFTED vs {live.parent.resolve()}: {tracked.name}", proc.stdout)
            self.assertEqual(live.read_bytes(), b"old extension\n")

    def test_deploy_dry_run_rejects_a_disconnected_plain_language_rewrite(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            args, tracked = self._pi_extension_fixture(Path(td), PLAIN_LANGUAGE_REWRITE)
            tracked.write_text("export default function noop() {}\n", encoding="utf-8")
            proc = run_cli("deploy", "--dry-run", *args)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("input: exact block", proc.stdout)
            self.assertNotIn("AUDIT GATE: PASS", proc.stdout)

    def test_check_lists_uninstalled_reasoning_dedupe_as_optional(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            args, tracked = self._pi_extension_fixture(root, REASONING_DEDUPE)
            proc = run_cli("check", *args)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn(f"NOT INSTALLED (optional): {tracked.name}", proc.stdout)
            self.assertFalse((root / "pi-extensions").exists())

    def test_check_compares_synced_reasoning_dedupe(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            args, tracked = self._pi_extension_fixture(root, REASONING_DEDUPE)
            live = self._write(root, f"pi-extensions/{tracked.name}", tracked.read_text(encoding="utf-8"))
            proc = run_cli("check", *args)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn(f"Pi extensions:   {live.parent.resolve()} (1 installed file(s) compared)", proc.stdout)
            self.assertNotIn(f"NOT INSTALLED (optional): {tracked.name}", proc.stdout)

    def test_reasoning_dedupe_drift_fails_check_but_only_warns_on_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            args, tracked = self._pi_extension_fixture(root, REASONING_DEDUPE)
            live = self._write(root, f"pi-extensions/{tracked.name}", "old extension\n")
            drift = f"Pi extensions: DRIFTED vs {live.parent.resolve()}: {tracked.name}"
            check = run_cli("check", *args)
            self.assertEqual(check.returncode, 1, check.stdout + check.stderr)
            self.assertIn(drift, check.stdout)
            self.assertEqual(live.read_bytes(), b"old extension\n")
            dry = run_cli("deploy", "--dry-run", *args)
            self.assertEqual(dry.returncode, 0, dry.stdout + dry.stderr)
            self.assertIn(f"WARNING: {drift}", dry.stdout)
            self.assertEqual(live.read_bytes(), b"old extension\n")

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
