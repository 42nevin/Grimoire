#!/usr/bin/env python3
"""Unit tests for tools/deploy_local.py."""

from __future__ import annotations

import os
import fcntl
import io
import json
import runpy
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

if __package__:
    from tools import deploy_local as deploy
else:
    import deploy_local as deploy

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
        shutil.copy2(real_bench.parents[1] / "_common.py", repo / "tools")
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

    def test_parse_ms_global_paths_handles_toml_literal_strings_and_comments(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p1 = root / "dir#one"
            p2 = root / "dir-two"
            cfg = self._write(
                root,
                "config.toml",
                f"""
[other]
global = ["/ignored"]

[skill_paths] # comment
global = [
  '{p1}', # literal string containing # inside quotes
  "{p2}",
]
""",
            )
            self.assertEqual(deploy.parse_ms_global_paths(cfg), [p1.resolve(), p2.resolve()])

    def test_preserve_local_models_keeps_model_routing_while_syncing_prompt_updates(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo, spec_target, _, ms_cfg = self._make_fake_repo(root)
            ms_cfg.write_text(f'[skill_paths]\nglobal = ["{repo / "skills"}"]\n', encoding="utf-8")
            self._write(
                repo,
                "specialists/scout.md",
                '---\nname: "Scout"\ndescription: "Mapper v2"\ncodingAgent: "codex"\nmodel: "gpt-6.3-astra"\n---\n\n## Scout\nUpdated repo body.\n',
            )
            self._write(
                spec_target,
                "scout.md",
                '---\nname: "Scout"\ndescription: "Mapper v1"\ncodingAgent: "pi"\nmodel: "magpie/group/puck"\nreasoningEffort: "medium"\n---\n\n## Scout\nOld local body.\n',
            )
            shutil.copy2(repo / "specialists/test-runner.md", spec_target / "test-runner.md")

            # Prompt body & description drifted -> check fails before deploy even with --preserve-local-models
            pre_chk = run_cli(
                "check",
                "--preserve-local-models",
                "--repo",
                str(repo),
                "--specialists-dir",
                str(spec_target),
                "--ms-config",
                str(ms_cfg),
                "--pi-extensions-dir",
                str(root / "pi"),
            )
            self.assertEqual(pre_chk.returncode, 1, pre_chk.stdout + pre_chk.stderr)
            self.assertIn("DRIFTED", pre_chk.stdout)

            dep = run_cli(
                "deploy",
                "--preserve-local-models",
                "--skip-ms-index",
                "--repo",
                str(repo),
                "--specialists-dir",
                str(spec_target),
                "--ms-config",
                str(ms_cfg),
                "--pi-extensions-dir",
                str(root / "pi"),
            )
            self.assertEqual(dep.returncode, 0, dep.stdout + dep.stderr)
            merged = (spec_target / "scout.md").read_text(encoding="utf-8")
            self.assertIn('description: "Mapper v2"', merged)
            self.assertIn("Updated repo body.", merged)
            self.assertIn('codingAgent: "pi"', merged)
            self.assertIn('model: "magpie/group/puck"', merged)
            self.assertIn('reasoningEffort: "medium"', merged)

            # With --preserve-local-models, check passes; without it, check flags model drift
            ok_chk = run_cli(
                "check",
                "--preserve-local-models",
                "--repo",
                str(repo),
                "--specialists-dir",
                str(spec_target),
                "--ms-config",
                str(ms_cfg),
                "--pi-extensions-dir",
                str(root / "pi"),
            )
            self.assertEqual(ok_chk.returncode, 0, ok_chk.stdout + ok_chk.stderr)

            strict_chk = run_cli(
                "check",
                "--repo",
                str(repo),
                "--specialists-dir",
                str(spec_target),
                "--ms-config",
                str(ms_cfg),
                "--pi-extensions-dir",
                str(root / "pi"),
            )
            self.assertEqual(strict_chk.returncode, 1, strict_chk.stdout + strict_chk.stderr)
            self.assertIn("DRIFTED", strict_chk.stdout)

    def test_preserve_local_models_replaces_multiline_model_options_as_one_field(self) -> None:
        repo = "---\nmodelOptions:\n  - model: repo\nroleReminder: Keep it.\n---\nRepo prompt.\n"
        local = "---\nmodelOptions:\n  - model: local\n    hint: Local choice.\n---\nLocal prompt.\n"

        self.assertEqual(
            deploy.merge_preserved_specialist_models(repo, local),
            "---\nmodelOptions:\n  - model: local\n    hint: Local choice.\nroleReminder: Keep it.\n---\nRepo prompt.\n",
        )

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

    def test_bridge_dry_run_and_check_isolate_real_read_only_children(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            repo, target, _, ms_cfg = self._make_fake_repo(root)
            host = root / "disposable-host"
            host.mkdir()
            cache = os.environ.get("TIKTOKEN_CACHE_DIR") or os.environ.get("DATA_GYM_CACHE_DIR")
            cache = str(Path(cache).resolve() if cache else Path(tempfile.gettempdir()) / "data-gym-cache")
            self.assertTrue(Path(cache).is_dir(), "test requires warm audit encodings")
            probe = self._write(root, "observe.py", """\
import os
import runpy
import sys
def audit(event, args):
    if ((event == "open" and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC))
            or event in {"os.remove", "os.rmdir", "os.mkdir", "os.rename"}):
        os.write(2, b"unexpected child write\\n")
        os._exit(97)
sys.addaudithook(audit)
for key in ("PYTHONPATH", "NODE_OPTIONS", "NODE_COMPILE_CACHE", "NPM_CONFIG_NODE_OPTIONS", "UNRELATED_SECRET"):
    assert key not in os.environ, key
for key in ("TMPDIR", "TMP", "TEMP", "HOME", "XDG_CACHE_HOME", "NPM_CONFIG_CACHE"):
    assert os.environ[key].startswith(os.devnull), key
assert os.environ["PYTHONDONTWRITEBYTECODE"] == "1"
os.write(2, b"read-only child observed\\n")
action = sys.argv[1]
sys.argv = sys.argv[2:]
if action == "python":
    runpy.run_path(sys.argv[0], run_name="__main__")
else:
    assert "--version" in sys.argv
    print({"node": "v22.4.0", "npm": "10.9.0"}[action])
""")
            bin_dir = root / "bin"
            for tool in ("python", "node", "npm"):
                command = " ".join(map(shlex.quote, (sys.executable, str(probe), tool)))
                self._write(bin_dir, tool, f'#!/bin/sh\nexec {command} "$@"\n').chmod(0o700)
            self._write(host, ".config/intent-bridge/config.json", json.dumps({
                "schemaVersion": 1, "workspaceScope": {"mode": "unrestricted"},
                "intentdBin": str(bin_dir / "node"),
            })).chmod(0o600)
            package = repo / "mcps/intent-bridge"
            for manifest in deploy.BRIDGE_MANIFESTS:
                self._write(package, manifest, "{}")
            self._write(package, "tsconfig.json", '{"files":["src/index.ts"]}')
            self._write(package, "src/index.ts", "export {};")
            ms_cfg.write_text(f'[skill_paths]\nglobal = ["{repo / "skills"}"]\n')
            for source in (repo / "specialists").glob("*.md"):
                shutil.copy2(source, target)
            base_args = ["--intent-bridge", "--repo", str(repo), "--specialists-dir", str(target),
                         "--ms-config", str(ms_cfg)]
            for location in (host, repo):
                for command, extra, expected in (("deploy", ["--dry-run", "--skip-ms-index"], 0),
                                                 ("check", [], 1)):
                    with self.subTest(location=location.name, command=command):
                        env = {**os.environ, "TMPDIR": str(location), "TMP": str(location),
                               "TEMP": str(location), "HOME": str(host), "PYTHONPATH": str(location),
                               "NODE_OPTIONS": "--require=bad-preload", "NODE_COMPILE_CACHE": str(location),
                               "NPM_CONFIG_NODE_OPTIONS": "--require=bad-preload",
                               "NPM_CONFIG_CACHE": str(location), "XDG_CACHE_HOME": str(location),
                               "UNRELATED_SECRET": "not passed", "TIKTOKEN_CACHE_DIR": cache,
                               "PATH": str(bin_dir) + os.pathsep + os.environ["PATH"]}
                        run = subprocess.run
                        results = []

                        def observe_run(*args, **kwargs):
                            result = run(*args, **kwargs)
                            results.append(result)
                            return result

                        argv = ["deploy_local.py", command, *base_args, *extra]
                        with patch.object(sys, "executable", str(bin_dir / "python")), \
                                patch.object(sys, "argv", argv), patch.dict(os.environ, env, clear=True), \
                                patch.object(subprocess, "run", side_effect=observe_run) as spy, \
                                redirect_stdout(io.StringIO()) as out:
                            status = deploy.main()
                        self.assertEqual(status, expected, out.getvalue())
                        self.assertEqual(spy.call_count, 3)
                        for result in results:
                            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                            self.assertIn("read-only child observed", result.stderr)
                        for call in spy.call_args_list:
                            self.assertIn("NODE_DISABLE_COMPILE_CACHE", call.kwargs["env"])
                            self.assertNotIn("UNRELATED_SECRET", call.kwargs["env"])
                        diagnostic = "plan only" if command == "deploy" else "build receipt"
                        self.assertIn(diagnostic, out.getvalue())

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

    def test_sync_pi_extensions_installs_missing_and_replaces_drifted_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            args, tracked = self._pi_extension_fixture(root, PLAIN_LANGUAGE_REWRITE.with_name("gemini-url-preserve.ts"))
            guard = self._write(root, "pi-extensions/role-guard.ts", "old guard")
            unrelated = self._write(root, "pi-extensions/unrelated.ts", "local extension")

            proc = run_cli("deploy", "--sync-pi-extensions", "--skip-ms-index", *args)

            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual((guard.parent / tracked.name).read_bytes(), tracked.read_bytes())
            self.assertEqual(guard.read_text(encoding="utf-8"), SCOUT_GUARD)
            self.assertEqual(unrelated.read_text(encoding="utf-8"), "local extension")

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
            self.assertIn("before_agent_start: exact block", proc.stdout)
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

    def test_staged_thirteen_role_sync_repairs_stale_missing_and_prunes_retired_entries(self) -> None:
        role_ids = (
            "chief-of-staff", "developer", "implementor",
            "maintenance-coordinator", "pr-reviewer", "product-manager",
            "marshal", "scout", "sherlock", "spec-writer", "test-runner",
            "ui-designer", "vulnerability-scanner",
        )
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            repo, spec_target, _, ms_cfg = self._make_fake_repo(root)
            ms_cfg.write_text(f'[skill_paths]\nglobal = ["{repo / "skills"}"]\n', encoding="utf-8")
            for role in role_ids:
                name = role.replace("-", " ").title()
                self._write(repo, f"specialists/{role}.md", f"---\nname: {name}\ndescription: Staged role\n---\n")
            expected = {p.name: p.read_bytes() for p in (repo / "specialists").glob("*.md")}
            before = {name: data for name, data in expected.items() if name != "marshal.md"}
            before["spec-writer.md"] = b"previous spec writer\n"
            retired_extras = {
                "qa-reviewer.md": b"retired qa\n",
                "desktop-operator.md": b"retired desktop\n",
            }
            for name, data in {**before, **retired_extras}.items():
                (spec_target / name).write_bytes(data)

            def installed():
                return {p.name: p.read_bytes() for p in spec_target.glob("*.md")}

            args = ("--repo", str(repo), "--specialists-dir", str(spec_target), "--ms-config", str(ms_cfg),
                    "--pi-extensions-dir", str(root / "pi-extensions"))
            check = run_cli("check", *args)
            self.assertEqual(check.returncode, 1, check.stdout + check.stderr)
            self.assertIn("synced=11, missing=1, drifted=1, extra=2", check.stdout)
            self.assertIn(f"specialists: MISSING in {spec_target}: marshal.md", check.stdout)
            self.assertIn(f"specialists: DRIFTED vs {spec_target}: spec-writer.md", check.stdout)
            self.assertEqual(installed(), {**before, **retired_extras})

            dry = run_cli("deploy", *args, "--skip-ms-index", "--dry-run")
            self.assertEqual(dry.returncode, 0, dry.stdout + dry.stderr)
            self.assertIn("created=1, updated=1, unchanged=11, extra_preserved=2", dry.stdout)
            self.assertEqual(installed(), {**before, **retired_extras})

            sync = run_cli("deploy", *args, "--skip-ms-index")
            self.assertEqual(sync.returncode, 0, sync.stdout + sync.stderr)
            self.assertEqual(installed(), {**expected, **retired_extras})
            check = run_cli("check", *args)
            self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
            self.assertIn("synced=13, missing=0, drifted=0, extra=2", check.stdout)

            pruned = run_cli("deploy", *args, "--skip-ms-index", "--prune")
            self.assertEqual(pruned.returncode, 0, pruned.stdout + pruned.stderr)
            self.assertIn("created=0, updated=0, unchanged=13, extra_preserved=0", pruned.stdout)
            self.assertEqual(installed(), expected)
            check_pruned = run_cli("check", *args)
            self.assertEqual(check_pruned.returncode, 0, check_pruned.stdout + check_pruned.stderr)
            self.assertIn("synced=13, missing=0, drifted=0, extra=0", check_pruned.stdout)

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


class TestIntentBridge(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        home = self.root / "home"
        self.repo = self.root / "repo with spaces"
        self.package = self.repo / "mcps/intent-bridge"
        self.entry = self.package / "dist/index.js"
        self.policy = home / ".config/intent-bridge/config.json"
        self.node = self.write(self.root / "bin with spaces/node", "#!/bin/sh\nexit 0\n", 0o700)
        self.write(self.package / "src/index.ts", "export {};")
        self.write(self.package / "package.json", "{}")
        self.write(self.package / "tsconfig.json", '{"files":["src/index.ts"]}')
        self.lock = self.package / "package-lock.json"
        self.write(self.lock, json.dumps({"lockfileVersion": 3, "packages": {
            "": {}, "node_modules/test-dep": {"version": "1.2.3"},
        }}))
        self.config = {"schemaVersion": 1, "workspaceScope": {"mode": "unrestricted"},
                       "intentdBin": str(self.node)}
        self.set_policy()
        self.target = self.root / "specialists"
        self.ms = self.write(self.root / "ms.toml", f'[skill_paths]\nglobal = ["{self.repo / "skills"}"]\n')
        self.calls = []
        self.failure = None
        self.node_version = "22.4.0"
        self.platform = "darwin"
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(Path, "home", return_value=home))
        stack.enter_context(patch.dict(os.environ, {"PATH": str(self.node.parent)}, clear=True))
        self.npm = self.write(self.node.with_name("npm"), "#!/bin/sh\nexit 0\n", 0o700)
        self.real_run = subprocess.run
        stack.enter_context(patch.object(deploy.subprocess, "run", side_effect=self.command))
        stack.enter_context(patch.object(deploy, "run_specialist_audit", return_value=None))
        stack.enter_context(patch.object(deploy, "run_repo_audits", return_value=(True, [])))
        self.install_stdio_fixture()

    def write(self, path, data, mode=0o600):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode() if isinstance(data, str) else data)
        path.chmod(mode)
        return path

    def set_policy(self):
        self.write(self.policy, json.dumps(self.config))

    def command(self, args, **kwargs):
        if args[0] == str(self.node):
            return subprocess.CompletedProcess(args, 0, f"v{self.node_version}\n", "")
        self.assertEqual(args[0], str(self.npm))
        self.assertEqual(kwargs["cwd"], self.package)
        if "--version" in args:
            return subprocess.CompletedProcess(args, 0, "10.9.0\n", "")
        action = args[1]
        self.calls.append(action)
        if action == self.failure:
            raise subprocess.CalledProcessError(1, args, "secret process output", "secret error")
        if action == "ci":
            self.assertIn("--include=dev", args)
            self.write(self.package / "node_modules/test-dep/package.json", '{"version":"1.2.3"}')
            self.write(self.package / "node_modules/test-dep/index.js", "export {};")
        else:
            self.assertEqual(args[1:3], ["run", "build"])
            self.write(self.entry, "#!/usr/bin/env node\n", 0o700)
        return subprocess.CompletedProcess(args, 0, "", "")

    def cli(self, command, *options):
        args = [command, "--repo", str(self.repo), "--specialists-dir", str(self.target),
                "--ms-config", str(self.ms), "--pi-extensions-dir", str(self.root / "pi"), *options]
        with patch.object(sys, "argv", ["deploy_local.py", *args]), \
                patch.object(sys, "platform", self.platform), redirect_stdout(io.StringIO()) as out:
            status = deploy.main()
        return status, out.getvalue()

    def install_stdio_fixture(self, fault=""):
        server = self.write(self.root / "stdio fixture.py", f"""\
import fcntl
import json
import os
import signal
import sys
import time
from pathlib import Path
if sys.argv[1:] == ["--version"]:
    print({f"v{self.node_version}"!r})
    sys.exit(0)
assert sys.argv[1:] == [{str(self.entry)!r}]
assert os.environ["HOME"] == {str(Path.home())!r}
assert "NODE_OPTIONS" not in os.environ
assert "TIKTOKEN_CACHE_DIR" not in os.environ
fault = {fault!r}
if fault == "boot":
    print("private child diagnostic", file=sys.stderr)
    sys.exit(23)

def request(method):
    message = json.loads(sys.stdin.readline())
    assert message["jsonrpc"] == "2.0" and message["method"] == method
    return message

def reply(message, result):
    print(json.dumps({{"jsonrpc": "2.0", "id": message["id"], "result": result}}), flush=True)

def start_helper(inherit_stdout):
    read, write = os.pipe()
    if os.fork() == 0:
        os.close(read)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        if not inherit_stdout:
            with open(os.devnull, "wb") as sink:
                os.dup2(sink.fileno(), 1)
        with open({str(self.root / (fault + ".lock"))!r}, "wb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            Path({str(self.root / (fault + ".pgid"))!r}).write_text(str(os.getpgrp()))
            os.write(write, b"1")
            os.close(write)
            until = time.monotonic() + 15
            while time.monotonic() < until and not Path({str(self.root / (fault + ".release"))!r}).exists():
                time.sleep(0.01)
        os._exit(0)
    os.close(write)
    assert os.read(read, 1) == b"1"
    os.close(read)

init = request("initialize")
if fault == "boot_helper":
    start_helper(inherit_stdout=True)
    os._exit(23)
if fault == "timeout":
    time.sleep(30)
if fault == "malformed":
    print("{{!", flush=True)
    sys.stdin.read()
    sys.exit(2)
reply(init, {{"protocolVersion": init["params"]["protocolVersion"],
              "serverInfo": {{"name": "intent-bridge", "version": "1"}}, "capabilities": {{"tools": {{}}}}}})
assert "id" not in request("notifications/initialized")
listed = request("tools/list")
names = ["read_handoff", "claim_handoff", "settle_handoff", "read_note", "read_notes", "append_note"]
if fault == "missing_read":
    names.remove("read_handoff")
if fault == "missing":
    names.remove("append_note")
if fault == "missing_batch":
    names.remove("read_notes")
reply(listed, {{"tools": [{{"name": name, "inputSchema": {{"type": "object"}}}} for name in names]}})
assert sys.stdin.read() == ""
if fault == "after_handshake_helper":
    start_helper(inherit_stdout=False)
""")
        command = " ".join(map(shlex.quote, (sys.executable, "-I", "-S", "-B", str(server))))
        self.write(self.node, f'#!/bin/sh\nexec {command} "$@"\n', 0o700)

    def test_stdio_probe_closes_and_reaps_the_child_for_both_check_modes(self):
        self.assertEqual(self.cli("deploy", "--intent-bridge", "--skip-ms-index")[0], 0)
        original_spawn = subprocess.Popen
        for flag in ("--intent-bridge-only", "--intent-bridge"):
            with self.subTest(flag=flag):
                children = []

                def capture(*args, **kwargs):
                    child = original_spawn(*args, **kwargs)
                    children.append(child)
                    return child

                with patch.object(subprocess, "Popen", side_effect=capture):
                    status, output = self.cli("check", flag)
                self.assertEqual(status, 0, output)
                self.assertIn("INTENT_BRIDGE: stdio v2 tools verified", output)
                self.assertEqual(len(children), 1)
                self.assertEqual(children[0].returncode, 0)
                self.assertTrue(children[0].stdin.closed and children[0].stdout.closed)

    def test_stdio_probe_fails_closed_and_reaps_the_child(self):
        self.assertEqual(self.cli("deploy", "--intent-bridge", "--skip-ms-index")[0], 0)
        original_spawn = subprocess.Popen
        for fault, diagnostic in (("boot", "stdio bridge stopped"), ("timeout", "stdio probe timed out"),
                                  ("malformed", "invalid stdio JSON-RPC response"),
                                  ("missing", "missing required v2 tools: append_note"),
                                  ("missing_read", "missing required v2 tools: read_handoff"),
                                  ("missing_batch", "missing required v2 tools: read_notes")):
            with self.subTest(fault=fault):
                self.install_stdio_fixture(fault)
                children = []

                def capture(*args, **kwargs):
                    child = original_spawn(*args, **kwargs)
                    children.append(child)
                    return child

                with ExitStack() as stack:
                    stack.enter_context(patch.object(subprocess, "Popen", side_effect=capture))
                    if fault == "timeout":
                        stack.enter_context(patch.object(deploy, "BRIDGE_PROBE_TIMEOUT_S", 0.5))
                        stack.enter_context(patch.object(os, "killpg", side_effect=PermissionError("private")))
                    status, output = self.cli("check", "--intent-bridge-only")
                if fault == "timeout":
                    self.assertIn("process-group signalling failed", output)
                    self.assertEqual(children[0].returncode, -9)
                self.assertEqual(status, 1, output)
                self.assertIn(diagnostic, output)
                self.assertNotIn("private child diagnostic", output)
                self.assertNotIn("Intent Bridge stdio command:", output)
                self.assertEqual(len(children), 1)
                self.assertIsNotNone(children[0].returncode)
                self.assertTrue(children[0].stdin.closed and children[0].stdout.closed)

    def test_stdio_probe_tears_down_lingering_same_group_helpers_before_return(self):
        self.assertEqual(self.cli("deploy", "--intent-bridge", "--skip-ms-index")[0], 0)
        spawn = subprocess.Popen
        for fault, expected in (("after_handshake_helper", 0), ("boot_helper", 1)):
            with self.subTest(fault=fault):
                release = self.root / (fault + ".release")
                release.unlink(missing_ok=True)
                self.install_stdio_fixture(fault)
                children = []
                group_calls = []
                killpg = os.killpg

                def capture(*args, **kwargs):
                    child = spawn(*args, **kwargs)
                    children.append(child)
                    return child

                def signal_group(pgid, sig):
                    self.assertEqual(pgid, children[0].pid)
                    self.assertIsNone(children[0].returncode, "group check after launcher reap")
                    group_calls.append(sig)
                    return killpg(pgid, sig)

                try:
                    with patch.object(subprocess, "Popen", side_effect=capture), \
                            patch.object(os, "killpg", side_effect=signal_group), \
                            patch.object(deploy, "BRIDGE_PROBE_TIMEOUT_S", 2):
                        status, output = self.cli("check", "--intent-bridge-only")
                    self.assertEqual(len(children), 1)
                    self.assertIn(0, group_calls)
                    self.assertIn(deploy.signal.SIGTERM, group_calls)
                    self.assertIn(deploy.signal.SIGKILL, group_calls)
                    self.assertEqual((self.root / (fault + ".pgid")).read_text(), str(children[0].pid))
                    with (self.root / (fault + ".lock")).open("rb") as lock:
                        # Only a dead fixture helper can release this lock before the release marker.
                        try:
                            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        except BlockingIOError:
                            self.fail(f"helper lock busy at return (exit {status}): {output}")
                    self.assertEqual(status, expected, output)
                    self.assertEqual(children[0].returncode, 23 if expected else 0)
                    if expected:
                        self.assertIn("stdio probe timed out", output)
                        self.assertNotIn("Intent Bridge stdio command:", output)
                    else:
                        self.assertIn("stdio v2 tools verified", output)
                finally:
                    release.touch()

    def assert_darwin_enumerated_helper_is_pending(self):
        leader, helper = 123, 124
        groups = iter(((leader, helper), (leader, helper), (leader,), (leader,)))
        lib = Mock(spec=["proc_listpgrppids"])

        def list_group(pgid, members, size):
            self.assertEqual(pgid, leader)
            ids = next(groups)
            for offset, pid in enumerate(ids):
                members[offset] = pid
            return len(ids)

        lib.proc_listpgrppids.side_effect = list_group
        with patch.object(deploy.ctypes, "CDLL", return_value=lib), \
                patch.object(deploy, "darwin_bridge_launcher_exited", return_value=True) as exit_seen:
            self.assertTrue(deploy.darwin_bridge_group_pending(leader))
            self.assertTrue(deploy.darwin_bridge_group_pending(leader))
            exit_seen.assert_not_called()
            self.assertFalse(deploy.darwin_bridge_group_pending(leader))
            exit_seen.assert_called_once_with(leader)

    def test_stdio_probe_preserves_eof_when_group_signal_races_child_exit(self):
        self.assert_darwin_enumerated_helper_is_pending()
        self.assertEqual(self.cli("deploy", "--intent-bridge", "--skip-ms-index")[0], 0)
        child = Mock(pid=123, stdin=io.BytesIO(), stdout=io.BytesIO())
        child.wait.return_value = 23
        reader = Mock()
        with patch.object(subprocess, "Popen", return_value=child), \
                patch.object(deploy.selectors, "DefaultSelector", return_value=reader), \
                patch.object(deploy, "exchange_bridge_stdio", side_effect=deploy.BridgeError("stdio bridge stopped before replying")), \
                patch.object(deploy, "bridge_group_has_live_members", side_effect=[True, False]), \
                patch.object(os, "killpg", side_effect=PermissionError("private")) as signal_group, \
                patch.object(os, "kill") as kill_child:
            status, output = self.cli("check", "--intent-bridge-only")
        self.assertEqual(status, 1, output)
        self.assertIn("stdio bridge stopped before replying", output)
        self.assertNotIn("could not be confirmed", output)
        self.assertNotIn("Intent Bridge stdio command:", output)
        signal_group.assert_called_once()
        child.poll.assert_not_called()
        kill_child.assert_not_called()
        child.wait.assert_called_once_with(timeout=deploy.BRIDGE_PROBE_REAP_TIMEOUT_S)
        self.assertTrue(child.stdin.closed and child.stdout.closed)
        reader.close.assert_called_once()

    def test_stdio_probe_scopes_setup_errors_and_closes_created_selector(self):
        self.assertEqual(self.cli("deploy", "--intent-bridge", "--skip-ms-index")[0], 0)
        for failure in ("selector", "spawn"):
            with self.subTest(failure=failure):
                reader = Mock()
                with patch.object(deploy.selectors, "DefaultSelector", return_value=reader,
                                  side_effect=OSError("private") if failure == "selector" else None), \
                        patch.object(subprocess, "Popen", side_effect=OSError("private")) as spawn:
                    status, output = self.cli("check", "--intent-bridge-only")
                self.assertEqual(status, 1, output)
                self.assertIn("stdio probe could not start", output)
                self.assertNotIn("private", output)
                self.assertNotIn("Intent Bridge stdio command:", output)
                self.assertEqual(spawn.call_count, int(failure == "spawn"))
                self.assertEqual(reader.close.call_count, int(failure == "spawn"))

    def test_stdio_probe_reports_unconfirmed_reap_and_closes_other_streams(self):
        for observation in (True, OSError("private inspection error")):
            with self.subTest(observation=observation), \
                    patch.object(deploy, "BRIDGE_PROBE_GROUP_TIMEOUT_S", 0), \
                    patch.object(deploy, "bridge_group_has_live_members",
                                 side_effect=observation if isinstance(observation, OSError) else None,
                                 return_value=observation), \
                    patch.object(os, "killpg") as signal_group:
                self.assertEqual(deploy.stop_bridge_group(123, graceful=False),
                                 ["stdio process-group shutdown could not be confirmed"])
                self.assertEqual([call.args[1] for call in signal_group.call_args_list],
                                 [deploy.signal.SIGTERM, deploy.signal.SIGKILL])

        self.assertEqual(self.cli("deploy", "--intent-bridge", "--skip-ms-index")[0], 0)
        stdin = Mock(closed=False)
        stdin.close.side_effect = OSError("private")
        child = Mock(pid=123, stdin=stdin, stdout=io.BytesIO())
        child.poll.return_value = None
        child.wait.side_effect = subprocess.TimeoutExpired("private", 1)
        reader = Mock()
        reader.close.side_effect = OSError("private")
        with patch.object(subprocess, "Popen", return_value=child), \
                patch.object(deploy.selectors, "DefaultSelector", return_value=reader), \
                patch.object(deploy, "exchange_bridge_stdio", side_effect=deploy.BridgeError("first scoped error")), \
                patch.object(deploy, "bridge_group_has_live_members", return_value=False):
            status, output = self.cli("check", "--intent-bridge-only")
        self.assertEqual(status, 1, output)
        self.assertIn("first scoped error; stdio child reap could not be confirmed; "
                      "stdio child input could not be closed; stdio selector could not be closed", output)
        self.assertNotIn("private", output)
        self.assertNotIn("Intent Bridge stdio command:", output)
        child.wait.assert_called_once_with(timeout=deploy.BRIDGE_PROBE_REAP_TIMEOUT_S)
        self.assertTrue(child.stdout.closed)
        stdin.close.assert_called_once()
        reader.close.assert_called_once()

    def test_bridge_only_works_from_foreign_cwd_without_site_packages_or_other_tools(self):
        self.platform = sys.platform
        self.assertEqual(self.cli("deploy", "--intent-bridge", "--skip-ms-index")[0], 0)
        self.write(self.npm, '#!/bin/sh\n[ "$1" = "--version" ] || exit 99\nprintf "%s\\n" 10.9.0\n', 0o700)
        script = self.write(self.repo / "tools/deploy_local.py", DEPLOY_PY.read_bytes())
        self.assertFalse((self.repo / "skills").exists())
        self.assertFalse((self.repo / "specialists").exists())
        foreign = self.root / "foreign"
        foreign.mkdir()

        def snapshot():
            return {path.relative_to(self.root): (path.stat().st_mode, path.read_bytes() if path.is_file() else None)
                    for path in self.root.rglob("*")}

        before = snapshot()
        proc = self.real_run(
            [sys.executable, "-I", "-S", "-B", str(script), "check", "--intent-bridge-only"],
            cwd=foreign, env={"HOME": str(Path.home()), "PATH": str(self.node.parent)},
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("INTENT_BRIDGE_CHECK: PASS (0 issues)", proc.stdout)
        self.assertIn(f'"{self.node}" "{self.entry}"', proc.stdout.splitlines())
        self.assertEqual(proc.stderr, "")
        self.assertEqual(snapshot(), before)

    def test_bridge_only_takes_precedence_and_skips_other_checks_and_writes(self):
        self.assertEqual(self.cli("deploy", "--intent-bridge", "--skip-ms-index")[0], 0)
        self.calls.clear()
        forbidden = ("discover_repo_root", "default_ms_config_path", "find_spec",
                     "run_specialist_audit", "run_repo_audits",
                     "compare_specialists", "parse_ms_global_paths", "find_stale_duplicates",
                     "report_pi_extensions", "require_or_sync_pi_extensions")
        with ExitStack() as stack:
            for name in forbidden:
                stack.enter_context(patch.object(deploy, name, side_effect=AssertionError(name)))
            for owner, name in ((Path, "mkdir"), (Path, "unlink"), (Path, "replace"),
                                (shutil, "copy2"), (deploy.tempfile, "TemporaryDirectory")):
                stack.enter_context(patch.object(owner, name, side_effect=AssertionError(name)))
            for options in (("--intent-bridge-only",), ("--intent-bridge", "--intent-bridge-only")):
                with self.subTest(options=options):
                    status, output = self.cli("check", *options)
                    self.assertEqual(status, 0, output)
                    self.assertIn("INTENT_BRIDGE_CHECK: PASS (0 issues)", output)
        self.assertEqual(self.calls, [])

    def test_bridge_only_rejects_bad_policy_or_build_without_repair(self):
        self.assertEqual(self.cli("deploy", "--intent-bridge", "--skip-ms-index")[0], 0)
        self.calls.clear()
        receipt = self.entry.with_name(deploy.BRIDGE_RECEIPT)
        saved = receipt.read_bytes()
        for failure, mutate, restore, diagnostic in (
                ("policy mode", lambda: self.policy.chmod(0o640), lambda: self.policy.chmod(0o600), "regular 0600"),
                ("receipt missing", receipt.unlink, lambda: self.write(receipt, saved), "build receipt"),
                ("receipt stale", lambda: self.write(receipt, "{}"), lambda: self.write(receipt, saved), "stale build"),
                ("entry not executable", lambda: self.entry.chmod(0o600), lambda: self.entry.chmod(0o700), "build receipt")):
            with self.subTest(failure=failure):
                mutate()
                try:
                    status, output = self.cli("check", "--intent-bridge-only")
                    self.assertEqual(status, 1, output)
                    self.assertIn(diagnostic, output)
                    self.assertNotIn("Intent Bridge stdio command:", output)
                    self.assertEqual(self.calls, [])
                finally:
                    restore()

    def test_bridge_only_flag_is_rejected_by_mutating_commands(self):
        for command, options in (("deploy", ()), ("deploy", ("--intent-bridge",)), ("pull-specialists", ())):
            with self.subTest(command=command, options=options):
                with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
                    self.cli(command, *options, "--intent-bridge-only")
                self.assertEqual(exc.exception.code, 2)
        self.assertEqual(self.calls, [])
        self.assertFalse(self.target.exists())

    def test_opt_out_and_non_darwin(self):
        self.platform = "linux"
        self.assertEqual(self.cli("check")[0], 0)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.cli("deploy", "--intent-bridge")[0], 0)
        status, output = self.cli("check", "--intent-bridge")
        self.assertEqual(status, 0)
        self.assertIn("Intent Bridge stdio command:", output)

    def test_first_build_then_noop(self):
        self.assertEqual(self.cli("deploy", "--intent-bridge")[0], 0)
        self.assertEqual(self.cli("deploy", "--intent-bridge")[0], 0)
        self.assertEqual(self.calls, ["ci", "run"])
        self.assertTrue(self.entry.is_file())

    def test_prints_one_paste_ready_command_with_quoted_absolute_paths(self):
        expected = f'"{self.node}" "{self.entry}"'
        for command, flags in (("deploy", ["--dry-run"]), ("deploy", []), ("check", [])):
            with self.subTest(command=command, flags=flags):
                status, output = self.cli(command, "--intent-bridge", *flags)
                self.assertEqual(status, 0, output)
                self.assertEqual(output.splitlines().count(expected), 1)
                self.assertIn("Intent Bridge stdio command:", output)
                self.assertNotIn("connector matches", output)

    def test_opt_in_root_comes_from_script_or_explicit_repo_not_caller(self):
        script = self.repo / "tools" / "deploy_local.py"
        (self.repo / "skills").mkdir()
        (self.repo / "specialists").mkdir()
        with patch.object(deploy, "__file__", str(script)), patch.object(Path, "cwd") as cwd:
            self.assertEqual(deploy.discover_repo_root(None, allow_cwd=False), self.repo)
            self.assertEqual(deploy.discover_repo_root(str(self.repo), allow_cwd=False), self.repo)
        cwd.assert_not_called()
        with patch.object(deploy, "__file__", str(self.root / "copied.py")), \
                patch.object(Path, "cwd", return_value=self.repo):
            with self.assertRaises(deploy.BridgeError):
                deploy.discover_repo_root(None, allow_cwd=False)
            self.assertEqual(deploy.discover_repo_root(None), self.repo)

    def test_illegal_flag_combinations_exit_two(self):
        for command, flags in [("pull-specialists", ["--intent-bridge"])]:
            with self.subTest(command=command), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
                self.cli(command, *flags)
            self.assertEqual(exc.exception.code, 2)
        self.assertEqual(self.calls, [])

    def seal_bridge(self):
        status, output = self.cli("deploy", "--intent-bridge", "--skip-ms-index")
        self.assertEqual(status, 0, output)
        self.calls.clear()
        return self.entry.with_name(deploy.BRIDGE_RECEIPT)

    def failed_preflight(self):
        status, output = self.cli("check", "--intent-bridge-only")
        self.assertEqual(status, 1, output)
        self.assertNotIn("Intent Bridge stdio command:", output)
        self.assertNotIn(str(self.root), output)
        self.assertEqual(self.calls, [])
        return output

    def test_unrelated_neighbors_do_not_change_seal_or_trigger_rebuild(self):
        source = self.write(self.package / "src/unrelated.ts", "before")
        receipt = self.seal_bridge()
        original = receipt.read_bytes()
        source.unlink()
        finder = self.write(self.package / "node_modules/.DS_Store", "after")
        self.write(self.package / "node_modules/test-dep/local.js", "extra", 0o755)
        self.write(self.package / "dist/local.js", "extra", 0o755)
        self.write(self.package / "src/notes.txt", "extra")
        (self.package / "src/unrelated-link").symlink_to(self.root)
        status, output = self.cli("check", "--intent-bridge-only")
        self.assertEqual(status, 0, output)
        self.assertIn("stdio v2 tools verified", output)
        self.assertEqual(self.cli("deploy", "--intent-bridge", "--skip-ms-index")[0], 0)
        self.assertEqual(self.calls, [])
        self.assertEqual(receipt.read_bytes(), original)
        self.assertEqual(finder.read_text(), "after")

    def test_preflight_never_enumerates_neighboring_paths(self):
        self.seal_bridge()
        with patch.object(os, "scandir", side_effect=AssertionError("directory scan")), \
                patch.object(os, "listdir", side_effect=AssertionError("directory listing")):
            status, output = self.cli("check", "--intent-bridge-only")
        self.assertEqual(status, 0, output)
        self.assertIn("stdio v2 tools verified", output)

    def test_invalid_dependency_path_is_rejected_before_access(self):
        receipt = self.seal_bridge()
        saved = json.loads(receipt.read_bytes())
        saved["dependencies"]["../outside.js"] = "644:" + "a" * 64
        self.write(receipt, json.dumps(saved))
        self.assertIn("invalid path", self.failed_preflight())

    def test_neighbor_never_hides_a_mode_change_in_the_same_directory(self):
        self.seal_bridge()
        self.write(self.package / "node_modules/test-dep/.DS_Store", "cache")
        (self.package / "node_modules/test-dep/index.js").chmod(0o700)
        self.assertIn("changed node_modules/test-dep/index.js", self.failed_preflight())

    def test_preflight_names_real_drift_alongside_desktop_metadata(self):
        self.seal_bridge()
        self.write(self.package / "node_modules/.DS_Store", "cache")
        self.write(self.package / "src/index.ts", "secret")
        self.write(self.entry, "secret", 0o700)
        self.write(self.package / "node_modules/test-dep/index.js", "secret")
        self.write(self.lock, self.lock.read_text() + "\n")
        self.node_version = "22.5.0"
        output = self.failed_preflight()
        self.assertIn("changed src/index.ts", output)
        self.assertIn("changed dist/index.js", output)
        self.assertIn("changed node_modules/test-dep/index.js", output)
        self.assertIn("changed package-lock.json", output)
        self.assertIn("toolchain.node", output)
        self.assertNotIn("node_modules/.DS_Store", output)
        self.assertNotIn("secret", output)

    def test_declared_source_symlink_is_rejected_and_named(self):
        self.seal_bridge()
        source = self.package / "src/index.ts"
        source.unlink()
        source.symlink_to(self.entry)
        self.assertIn("src/index.ts", self.failed_preflight())

    def test_dependency_parent_symlink_is_rejected(self):
        self.seal_bridge()
        dep = self.package / "node_modules/test-dep"
        dep.rename(self.root / "elsewhere")
        dep.symlink_to(self.root / "elsewhere")
        self.assertIn("node_modules/test-dep", self.failed_preflight())

    def test_declared_source_and_output_cannot_be_omitted_from_receipt(self):
        receipt = self.seal_bridge()
        saved = json.loads(receipt.read_bytes())
        saved["inputs"]["src"].clear()
        saved["dist"].clear()
        self.write(receipt, json.dumps(saved))
        output = self.failed_preflight()
        self.assertIn("src/index.ts", output)
        self.assertIn("dist/index.js", output)

    def test_dropping_a_dependency_from_receipt_cannot_remove_it_from_scope(self):
        receipt = self.seal_bridge()
        saved = json.loads(receipt.read_bytes())
        del saved["dependencies"]["test-dep/index.js"]
        self.write(receipt, json.dumps(saved))
        self.write(self.package / "node_modules/test-dep/index.js", "changed")
        self.assertIn("dist/.deploy-receipt.json", self.failed_preflight())

    def test_preflight_names_missing_locked_manifest(self):
        self.seal_bridge()
        (self.package / "node_modules/test-dep/package.json").unlink()
        self.assertIn("node_modules/test-dep/package.json", self.failed_preflight())

    def test_preflight_names_missing_receipt(self):
        self.seal_bridge().unlink()
        self.assertIn("dist/.deploy-receipt.json", self.failed_preflight())

    def test_preflight_sanitizes_untrusted_names(self):
        receipt = self.seal_bridge()
        saved = json.loads(receipt.read_bytes())
        saved["dist"]["/private/secret"] = "secret"
        saved["dist"]["../secret"] = "secret"
        self.write(receipt, json.dumps(saved))
        self.write(self.package / "src/bad\n\x1b[31m.ts", "secret")
        output = self.failed_preflight()
        self.assertNotIn("secret", output)
        self.assertNotIn("bad\n", output)
        self.assertNotIn("\x1b", output)

    def test_missing_manifest_diagnostic_names_exact_file(self):
        self.seal_bridge()
        (self.package / "tsconfig.json").unlink()
        self.assertIn("missing tsconfig.json", self.failed_preflight())

    def test_preflight_summarizes_large_diffs(self):
        self.seal_bridge()
        self.write(self.package / "src/index.ts", "revision")
        self.write(self.package / "package.json", '{"revision":2}')
        self.write(self.lock, self.lock.read_text() + "\n")
        self.write(self.entry, "updated", 0o700)
        self.write(self.package / "node_modules/test-dep/index.js", "updated")
        self.node_version = "22.5.0"
        self.assertIn("1 more", self.failed_preflight())

    def test_source_lock_and_toolchain_changes_rebuild(self):
        self.assertEqual(self.cli("deploy", "--intent-bridge")[0], 0)
        for reason in ("source", "lock", "toolchain"):
            with self.subTest(reason=reason):
                if reason == "source":
                    self.write(self.package / "src/index.ts", "export const revision = 2;")
                elif reason == "lock":
                    self.write(self.lock, self.lock.read_text() + "\n")
                else:
                    self.node_version = "22.5.0"
                self.calls.clear()
                self.assertEqual(self.cli("check", "--intent-bridge")[0], 1)
                self.assertEqual(self.calls, [])
                self.assertEqual(self.cli("deploy", "--intent-bridge")[0], 0)
                self.assertEqual(self.calls, ["ci", "run"])

    def test_broken_artifacts_fail_check_and_rebuild(self):
        self.assertEqual(self.cli("deploy", "--intent-bridge")[0], 0)
        dependency = self.package / "node_modules/test-dep/index.js"
        receipt = self.entry.with_name(deploy.BRIDGE_RECEIPT)
        for mutate in (self.entry.unlink, lambda: self.write(self.entry, "tampered", 0o700),
                       lambda: self.entry.chmod(0o600), dependency.unlink, receipt.unlink):
            with self.subTest(mutate=mutate):
                mutate()
                self.calls.clear()
                self.assertEqual(self.cli("check", "--intent-bridge")[0], 1)
                self.assertEqual(self.calls, [])
                self.assertEqual(self.cli("deploy", "--intent-bridge")[0], 0)
                self.assertEqual(self.calls, ["ci", "run"])

    def test_regular_file_dist_is_rebuilt_but_symlink_is_not(self):
        dist = self.entry.parent
        self.write(dist, "stale regular file")
        status, _ = self.cli("check", "--intent-bridge")
        self.assertEqual(status, 1)
        self.assertEqual(dist.read_text(), "stale regular file")
        self.assertEqual(self.calls, [])
        status, output = self.cli("deploy", "--intent-bridge")
        self.assertEqual(status, 0, output)
        self.assertEqual(self.calls, ["ci", "run"])
        self.assertTrue(self.entry.with_name(deploy.BRIDGE_RECEIPT).is_file())
        saved = self.package / "saved-dist"
        dist.rename(saved)
        dist.symlink_to(saved)
        self.calls.clear()
        status, output = self.cli("deploy", "--intent-bridge")
        self.assertEqual(status, 1, output)
        self.assertIn("must not be symlinks", output)
        self.assertTrue(dist.is_symlink())
        self.assertTrue((saved / self.entry.name).is_file())
        self.assertEqual(self.calls, [])

    def test_failed_npm_leaves_no_receipt_and_does_not_sync(self):
        receipt = self.entry.with_name(deploy.BRIDGE_RECEIPT)
        for failure, calls in [("ci", ["ci"]), ("run", ["ci", "run"])]:
            with self.subTest(failure=failure):
                self.assertEqual(self.cli("deploy", "--intent-bridge")[0], 0)
                self.target.rmdir()
                self.calls.clear()
                self.failure = failure
                self.write(self.package / "src/index.ts", failure)
                status, output = self.cli("deploy", "--intent-bridge")
                self.assertEqual(status, 1)
                self.assertNotIn("secret", output)
                self.assertEqual(self.calls, calls)
                self.assertFalse(receipt.exists())
                self.assertFalse(self.target.exists())
                self.failure = None

    def test_old_node_fails_before_npm_build(self):
        self.node_version = "19.9.0"
        status, output = self.cli("deploy", "--intent-bridge")
        self.assertEqual(status, 1)
        self.assertIn("Node 20", output)
        self.assertEqual(self.calls, [])
        self.assertFalse(self.target.exists())

    def test_opted_in_deploy_cannot_bypass_failed_audit(self):
        with patch.object(deploy, "run_repo_audits", return_value=(False, ["blocked audit"])):
            status, output = self.cli("deploy", "--intent-bridge", "--skip-audit")
        self.assertEqual(status, 1)
        self.assertIn("blocked audit", output)
        self.assertEqual(self.calls, [])
        self.assertFalse(self.target.exists())

    def test_dry_run_does_not_execute_tools_or_write(self):
        with patch.object(deploy.subprocess, "run") as command, \
                patch.object(Path, "mkdir") as mkdir, patch.object(Path, "unlink") as unlink, \
                patch.object(deploy.tempfile, "TemporaryDirectory") as make_temp, \
                patch.object(deploy.shutil, "copy2") as copy:
            status, output = self.cli("deploy", "--intent-bridge", "--dry-run", "--prune", "--dedup-stale")
        self.assertEqual(status, 0)
        self.assertIn("plan only", output)
        for spy in (command, mkdir, unlink, make_temp, copy):
            spy.assert_not_called()
        self.assertFalse(self.target.exists())
        self.assertFalse(self.entry.exists())

    def test_allowlist_policy_is_valid(self):
        self.config["workspaceScope"] = {"mode": "allowlist", "workspaceIds": ["sample"]}
        self.set_policy()
        self.assertEqual(self.cli("deploy", "--intent-bridge")[0], 0)
        self.assertEqual(self.cli("check", "--intent-bridge")[0], 0)

    def test_policy_rejects_symlink_wrong_mode_and_non_regular_file(self):
        actual = self.policy.with_suffix(".real")
        self.policy.rename(actual)
        self.policy.symlink_to(actual)
        self.assert_bad_policy("regular 0600")
        self.policy.unlink()
        self.policy.mkdir()
        self.assert_bad_policy("regular 0600")
        self.policy.rmdir()
        actual.rename(self.policy)
        self.policy.chmod(0o640)
        self.assert_bad_policy("regular 0600")
        self.policy.chmod(0o4600)
        self.assert_bad_policy("regular 0600")

    def assert_bad_policy(self, diagnostic):
        for command in ("check", "deploy"):
            status, output = self.cli(command, "--intent-bridge")
            self.assertEqual(status, 1)
            self.assertIn(diagnostic, output)
            self.assertNotIn("secret", output)
        self.assertEqual(self.calls, [])
        self.assertFalse(self.target.exists())

    def test_malformed_policy_and_unknown_keys_fail_closed(self):
        scope = self.config["workspaceScope"]
        for policy in ("{secret", "null", {"schemaVersion": True, "workspaceScope": scope},
                       {**self.config, "secret": "unknown key"},
                       {**self.config, "leaseDir": "relative/secret"},
                       {**self.config, "workspaceScope": {"mode": "unrestricted", "workspaceIds": []}},
                       {**self.config, "workspaceScope": {"mode": "allowlist", "workspaceIds": [" secret"]}},
                       {**self.config, "workspaceScope": {"mode": "allowlist", "workspaceIds": ["secret\0"]}}):
            with self.subTest(policy=policy):
                self.write(self.policy, policy if policy == "{secret" else json.dumps(policy))
                self.assert_bad_policy("regular 0600")

    def test_policy_rejects_duplicate_properties_and_overwritten_non_json_constants(self):
        valid = json.dumps(self.config)
        for prefix in ('"schemaVersion":NaN,', '"schemaVersion":Infinity,',
                       '"schemaVersion":-Infinity,', '"schemaVersion":1,',
                       '"workspaceScope":{"mode":"allowlist","mode":"unrestricted"},'):
            with self.subTest(prefix=prefix):
                self.write(self.policy, "{" + prefix + valid[1:])
                with patch.object(subprocess, "run", wraps=subprocess.run) as run, \
                        patch.object(deploy.shutil, "copy2") as copy:
                    self.assert_bad_policy("regular 0600")
                run.assert_not_called()
                copy.assert_not_called()

    def test_bad_intentd_path_and_bin(self):
        self.config["intentdBin"] = "relative/secret"
        self.set_policy()
        self.assert_bad_policy("regular 0600")
        self.config["intentdBin"] = str(self.root / "missing-secret-bin")
        self.set_policy()
        self.assert_bad_policy("executable absolute intentdBin")
        self.config["intentdBin"] = str(self.write(self.root / "non-executable", "binary"))
        self.set_policy()
        self.assert_bad_policy("executable absolute intentdBin")

    def test_bundle_default_is_darwin_only(self):
        del self.config["intentdBin"]
        self.set_policy()
        with patch.object(deploy, "DEFAULT_INTENTD", str(self.node)):
            self.assertEqual(self.cli("deploy", "--intent-bridge", "--dry-run")[0], 0)
            self.platform = "linux"
            self.assert_bad_policy("executable absolute intentdBin")


class TestHeadlessExecDeploy(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir(mode=0o700)
        self.repo = self.root / "repo"
        self.crate = self.repo / "tools/headless-exec/rust"
        self.bin_dir = self.root / "target-bin"
        self.tool_bin = self.root / "tool-bin"
        self.tool_bin.mkdir(mode=0o700)
        self.cargo_log = self.root / "cargo-build.log"
        self.tool_state = self.root / "tool-state.json"

        self._write(self.repo, "skills/alpha/SKILL.md", "---\nname: alpha\ndescription: Alpha skill\n---\n\n# Alpha\n")
        self._write(self.repo, "specialists/scout.md", '---\nname: "Scout"\ndescription: "Mapper"\n---\n\n## Scout\nMap code.\n')
        self._write(self.crate, "Cargo.toml", (
            '[package]\nname = "headless-exec"\nversion = "0.1.0"\nedition = "2024"\n\n'
            '[[bin]]\nname = "headless-exec"\npath = "src/main.rs"\n'
        ))
        self._write(self.crate, "Cargo.lock", (
            'version = 4\n\n[[package]]\nname = "headless-exec"\nversion = "0.1.0"\n'
        ))
        self._write(self.crate, "src/main.rs", 'fn main() { println!("v1"); }\n')
        self._write(self.crate, "src/os/linux.rs", "// linux cfg\n")
        self._write(self.crate, "src/os/macos.rs", "// macos cfg\n")

        self.spec_target = self.root / "specialists"
        self.spec_target.mkdir()
        shutil.copy2(self.repo / "specialists/scout.md", self.spec_target / "scout.md")
        self.ms_cfg = self._write(self.root, "ms.toml", f'[skill_paths]\nglobal = ["{self.repo / "skills"}"]\n')
        self.pi_dir = self.root / "pi"

        self.state = {
            "rustc_version": "rustc 1.100.1 (20ddd0171 2026-11-25)",
            "llvm_version": "23.1.5",
            "host": "aarch64-apple-darwin",
            "cargo_version": "cargo 1.100.1 (3acc79c0c 2026-11-05)",
            "cc_version": "Apple clang version 21.0.0 (clang-2100.5.3.3)",
            "sdk_version": "27.3",
            "sdk_build": "26C57",
            "build_rc": 0,
            "smoke_fault": "",
            "build_counter": 0,
        }
        self._save_state()
        self._install_fake_toolchain()

        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(Path, "home", return_value=self.home))
        stack.enter_context(patch.object(deploy, "run_specialist_audit", return_value=None))
        stack.enter_context(patch.object(deploy, "run_repo_audits", return_value=(True, [])))
        stack.enter_context(patch.dict(os.environ, {
            "PATH": f"{self.tool_bin}:/usr/bin:/bin",
            "HOME": str(self.home),
            "TMPDIR": str(self.root),
        }, clear=True))

    def _write(self, root: Path, rel: str, content: str | bytes, mode: int = 0o644) -> Path:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)
        p.chmod(mode)
        return p

    def _save_state(self) -> None:
        self.tool_state.write_text(json.dumps(self.state), encoding="utf-8")

    def _install_fake_toolchain(self) -> None:
        driver = self._write(self.root, "fake_tools.py", f"""\
import hashlib, json, os, sys
from pathlib import Path

tool = sys.argv[1]
args = sys.argv[2:]
state_path = Path({str(self.tool_state)!r})
log_path = Path({str(self.cargo_log)!r})
state = json.loads(state_path.read_text(encoding="utf-8"))

if tool == "rustc":
    assert args == ["-vV"], args
    print(state["rustc_version"])
    print("host: " + state["host"])
    print("LLVM version: " + state["llvm_version"])
    sys.exit(0)

if tool == "cc":
    assert args == ["--version"], args
    print(state["cc_version"])
    sys.exit(0)

if tool == "xcrun":
    if "--show-sdk-version" in args:
        print(state["sdk_version"])
        sys.exit(0)
    if "--show-sdk-build-version" in args:
        print(state["sdk_build"])
        sys.exit(0)
    if "--show-sdk-path" in args:
        print("/fake/MacOSX.sdk")
        sys.exit(0)
    sys.exit(1)

if tool == "cargo":
    if args == ["--version"]:
        print(state["cargo_version"])
        sys.exit(0)
    assert args[0] == "build", args
    assert "--release" in args and "--locked" in args and "--offline" in args, args
    for forbidden in ("RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS", "RUSTC_WRAPPER", "CARGO_BUILD_RUSTFLAGS"):
        assert forbidden not in os.environ, f"leaked {{forbidden}}"
    target_dir = Path(args[args.index("--target-dir") + 1])
    manifest = Path(args[args.index("--manifest-path") + 1])
    crate_root = manifest.parent
    h = hashlib.sha256()
    for p in sorted(crate_root.rglob("*")):
        if p.is_file():
            h.update(p.relative_to(crate_root).as_posix().encode())
            h.update(p.read_bytes())
    h.update(state["rustc_version"].encode())
    h.update(state["cc_version"].encode())
    h.update(state["sdk_version"].encode())
    digest = h.hexdigest()[:16]
    state["build_counter"] += 1
    state_path.write_text(json.dumps(state), encoding="utf-8")
    with log_path.open("a", encoding="utf-8") as lf:
        lf.write(json.dumps({{"args": args, "digest": digest, "count": state["build_counter"]}}) + "\\n")
    if state["build_rc"] != 0:
        sys.exit(state["build_rc"])
    out_bin = target_dir / "release" / "headless-exec"
    out_bin.parent.mkdir(parents=True, exist_ok=True)
    smoke_fault = state["smoke_fault"]
    marker_line = ("# HEADLESS_" + "TEST_LEASE_STALL_MS\\n") if smoke_fault == "fault_marker" else ""
    base_json = json.dumps({{"schema_version": 1, "outcome": "completed", "exit_code": 0}}, separators=(",", ":"))
    pad_prefix = '{{"schema_version":1,"outcome":"completed","exit_code":0,"pad":"'
    pad_suffix = '"}}' + "\\n"
    fault_payloads = {{
        "absent": b"",
        "exact_512": (pad_prefix + "a" * (512 - len(pad_prefix) - len(pad_suffix)) + pad_suffix).encode("utf-8"),
        "oversized_513": (pad_prefix + "a" * (513 - len(pad_prefix) - len(pad_suffix)) + pad_suffix).encode("utf-8"),
        "oversized_large": b"x" * 131072,
        "truncated_no_lf": base_json.encode("utf-8"),
        "truncated_json": b'{{"schema_version":1,"outcome":"compl',
        "extra_trailing_line": (base_json + "\\n" + base_json + "\\n").encode("utf-8"),
        "extra_trailing_bytes": (base_json + "\\nextra").encode("utf-8"),
        "extra_trailing_space": (base_json + " \\n").encode("utf-8"),
        "invalid_utf8": b'{{"schema_version":1,"outcome":"completed","exit_code":0,"x":"\\xff"}}\\n',
        "duplicate_key": b'{{"schema_version":2,"schema_version":1,"outcome":"completed","exit_code":0}}\\n',
        "non_finite_nan": b'{{"schema_version":1,"outcome":"completed","exit_code":0,"elapsed_ms":NaN}}\\n',
        "non_finite_inf": b'{{"schema_version":1,"outcome":"completed","exit_code":0,"elapsed_ms":Infinity}}\\n',
        "overflow_float": b'{{"schema_version":1,"outcome":"completed","exit_code":0,"extra":1e999}}\\n',
        "overflow_nested_obj": b'{{"schema_version":1,"outcome":"completed","exit_code":0,"extra":{{"n":-1e999}}}}\\n',
        "overflow_nested_list": b'{{"schema_version":1,"outcome":"completed","exit_code":0,"extra":[1,[1e999]]}}\\n',
        "bool_schema_version": b'{{"schema_version":true,"outcome":"completed","exit_code":0}}\\n',
        "bool_exit_code": b'{{"schema_version":1,"outcome":"completed","exit_code":false}}\\n',
        "wrong_schema_version": b'{{"schema_version":2,"outcome":"completed","exit_code":0}}\\n',
        "wrong_outcome": b'{{"schema_version":1,"outcome":"wall_timeout","exit_code":0}}\\n',
        "wrong_exit_code": b'{{"schema_version":1,"outcome":"completed","exit_code":1}}\\n',
    }}
    forced_payload = fault_payloads.get(smoke_fault)
    script = (
        "#!" + {sys.executable!r} + "\\n"
        "# build_digest=" + digest + " counter=" + str(state["build_counter"]) + "\\n"
        + marker_line +
        "import json, os, subprocess, sys\\n"
        "from pathlib import Path\\n"
        "argv0 = Path(sys.argv[0]).name\\n"
        "args = sys.argv[1:]\\n"
        f"fault = {{smoke_fault!r}}\\n"
        f"forced_payload = {{forced_payload!r}}\\n"
        "if argv0 == 'headless-hook':\\n"
        "    if args == ['auto']:\\n"
        "        sys.stdin.read()\\n"
        "        sys.exit(0)\\n"
        "    if len(args) >= 2 and args[0] == 'rewrite':\\n"
        "        cmd = args[2] if len(args) >= 3 and args[1] == '--cmd' else ''\\n"
        "        if 'cargo test' in cmd:\\n"
        "            print('headless-run -- ' + cmd)\\n"
        "            sys.exit(0)\\n"
        "        sys.exit(1)\\n"
        "    sys.exit(2)\\n"
        "if argv0 == 'headless-run':\\n"
        "    if fault == 'run_fail': sys.exit(1)\\n"
        "    target_bin = os.environ.get('HEADLESS_EXEC_BIN') or str(Path(os.environ['HOME']) / '.local/bin/headless-exec')\\n"
        "    lease_dir = os.environ.get('HEADLESS_LEASE_DIR') or str(Path(os.environ['HOME']) / '.local/state/headless-exec/leases')\\n"
        "    Path(lease_dir).mkdir(mode=0o700, parents=True, exist_ok=True)\\n"
        "    if args and args[0] == '--': args = args[1:]\\n"
        "    sys.exit(subprocess.call([target_bin, '--', *args]))\\n"
        "if '--fixture-fd' in args:\\n"
        "    if fault == 'accept_fixture_fd':\\n"
        "        sys.exit(0)\\n"
        "    if fault == 'fault_fixture_fd':\\n"
        "        sys.stderr.write('[headless-exec] fixture error: invalid fixture handshake JSON: EOF while parsing a value at line 1 column 0\\\\n')\\n"
        "        sys.exit(2)\\n"
        "    if fault == 'malformed_fixture_fd_stderr':\\n"
        "        sys.stderr.write('[headless-exec] argument error: unrecognized arguments: --fixture-fd')\\n"
        "        sys.exit(2)\\n"
        "    if fault == 'fixture_fd_stdout':\\n"
        "        sys.stdout.write('unexpected stdout\\\\n')\\n"
        "        sys.stderr.write('[headless-exec] argument error: unrecognized arguments: --fixture-fd\\\\n')\\n"
        "        sys.exit(2)\\n"
        "    sys.stderr.write('[headless-exec] argument error: unrecognized arguments: --fixture-fd\\\\n')\\n"
        "    sys.exit(2)\\n"
        "if '--reap-stale-leases' in args:\\n"
        "    sys.exit(1 if fault == 'reap_fail' else 0)\\n"
        "if '--receipt' in args:\\n"
        "    sys.stderr.write('[headless-exec] argument error: unrecognized arguments: --receipt\\\\n')\\n"
        "    sys.exit(2)\\n"
        "receipt_fd = None\\n"
        "if '--receipt-fd' in args:\\n"
        "    idx = args.index('--receipt-fd')\\n"
        "    receipt_fd = int(args[idx + 1])\\n"
        "    if receipt_fd < 3:\\n"
        "        sys.exit(2)\\n"
        "cmd = args[args.index('--') + 1:] if '--' in args else []\\n"
        "rc = subprocess.call(cmd) if cmd else 0\\n"
        "if receipt_fd is not None:\\n"
        "    if forced_payload is not None:\\n"
        "        payload = forced_payload\\n"
        "    else:\\n"
        "        payload = (json.dumps({{'schema_version': 1, 'outcome': 'completed', 'exit_code': rc}}, separators=(',', ':')) + '\\\\n').encode('utf-8')\\n"
        "    if fault == 'nonzero_rc_valid_receipt':\\n"
        "        rc = 1\\n"
        "    try:\\n"
        "        view = memoryview(payload)\\n"
        "        off = 0\\n"
        "        while off < len(view):\\n"
        "            off += os.write(receipt_fd, view[off:])\\n"
        "    except BrokenPipeError:\\n"
        "        pass\\n"
        "    os.close(receipt_fd)\\n"
        "sys.exit(rc)\\n"
    )
    out_bin.write_text(script, encoding="utf-8")
    out_bin.chmod(0o755)
    sys.exit(0)
sys.exit(99)
""")
        for name in ("cargo", "rustc", "cc", "xcrun"):
            cmd = " ".join(map(shlex.quote, (sys.executable, "-B", str(driver), name)))
            self._write(self.tool_bin, name, f'#!/bin/sh\nexec {cmd} "$@"\n', mode=0o755)

    def _cargo_builds(self) -> list[dict]:
        if not self.cargo_log.is_file():
            return []
        return [json.loads(line) for line in self.cargo_log.read_text(encoding="utf-8").splitlines() if line.strip()]

    def _cli(self, command: str, *options: str) -> tuple[int, str]:
        args = [
            command,
            "--repo", str(self.repo),
            "--specialists-dir", str(self.spec_target),
            "--ms-config", str(self.ms_cfg),
            "--pi-extensions-dir", str(self.pi_dir),
            *options,
        ]
        with patch.object(sys, "argv", ["deploy_local.py", *args]), redirect_stdout(io.StringIO()) as out:
            rc = deploy.main()
        return rc, out.getvalue()

    def _snapshot(self, root: Path) -> dict[str, tuple[str, int, bytes | str]]:
        if not root.exists():
            return {}
        snap: dict[str, tuple[str, int, bytes | str]] = {}
        for p in sorted(root.rglob("*")):
            rel = p.relative_to(root).as_posix()
            st = p.lstat()
            mode = deploy.stat.S_IMODE(st.st_mode)
            if deploy.stat.S_ISLNK(st.st_mode):
                snap[rel] = ("link", mode, os.readlink(p))
            elif deploy.stat.S_ISDIR(st.st_mode):
                snap[rel] = ("dir", mode, b"")
            else:
                snap[rel] = ("file", mode, p.read_bytes())
        return snap

    def test_default_paths_never_invoke_cargo_or_rustc(self) -> None:
        tripwire = self.root / "tool-invoked"
        for name in ("cargo", "rustc"):
            self._write(self.tool_bin, name, f'#!/bin/sh\ntouch {shlex.quote(str(tripwire))}\nexit 99\n', mode=0o755)
        rc_d, out_d = self._cli("deploy", "--skip-ms-index")
        rc_c, out_c = self._cli("check")
        self.assertEqual(rc_d, 0, out_d)
        self.assertEqual(rc_c, 0, out_c)
        self.assertFalse(tripwire.exists())
        self.assertFalse(self.bin_dir.exists())

    def test_illegal_flag_combinations_and_audit_gates_enforced(self) -> None:
        rc, out = self._cli("deploy", "--headless-bin-dir", str(self.bin_dir), "--skip-audit", "--skip-ms-index")
        self.assertEqual(rc, 1, out)
        self.assertIn("remove --skip-audit", out)
        self.assertEqual(self._cargo_builds(), [])
        self.assertFalse(self.bin_dir.exists())

        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
            self._cli("check", "--intent-bridge-only", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(exc.exception.code, 2)

        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc2:
            self._cli("pull-specialists", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(exc2.exception.code, 2)

        with patch.object(deploy, "run_repo_audits", return_value=(False, ["blocked audit"])):
            rc2, out2 = self._cli("deploy", "--headless-bin-dir", str(self.bin_dir), "--skip-ms-index")
        self.assertEqual(rc2, 1, out2)
        self.assertIn("blocked audit", out2)
        self.assertEqual(self._cargo_builds(), [])
        self.assertFalse(self.bin_dir.exists())

    def test_opt_in_root_comes_from_script_or_explicit_repo_not_cwd(self) -> None:
        with patch.object(deploy, "__file__", str(self.root / "elsewhere.py")), \
                patch.object(Path, "cwd", return_value=self.repo), \
                patch.object(sys, "argv", ["deploy_local.py", "check", "--headless-bin-dir", str(self.bin_dir),
                                           "--specialists-dir", str(self.spec_target), "--ms-config", str(self.ms_cfg)]), \
                redirect_stdout(io.StringIO()) as out:
            rc = deploy.main()
        self.assertEqual(rc, 1, out.getvalue())
        self.assertIn("headless-exec: locate this script", out.getvalue())

    def test_dry_run_makes_zero_writes_and_lists_plan_and_conflicts(self) -> None:
        before = self._snapshot(self.bin_dir)
        rc, out = self._cli("deploy", "--dry-run", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(rc, 0, out)
        self.assertIn("plan only (dry-run)", out)
        self.assertEqual(self._snapshot(self.bin_dir), before)
        self.assertFalse(self.bin_dir.exists())
        self.assertEqual(self._cargo_builds(), [])

        # Install, then verify dry-run reports reuse without building or writing.
        self.assertEqual(self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))[0], 0)
        installed_snap = self._snapshot(self.bin_dir)
        builds_before = len(self._cargo_builds())
        rc2, out2 = self._cli("deploy", "--dry-run", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(rc2, 0, out2)
        self.assertIn("reuse verified installation", out2)
        self.assertEqual(len(self._cargo_builds()), builds_before)
        self.assertEqual(self._snapshot(self.bin_dir), installed_snap)

        # Modify source -> dry-run plans rebuild with zero writes.
        self._write(self.crate, "src/main.rs", 'fn main() { println!("v2"); }\n')
        rc3, out3 = self._cli("deploy", "--dry-run", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(rc3, 0, out3)
        self.assertIn("would rebuild and update", out3)
        self.assertIn("changed src/main.rs", out3)
        self.assertEqual(len(self._cargo_builds()), builds_before)
        self.assertEqual(self._snapshot(self.bin_dir), installed_snap)

    def test_failed_build_and_failed_smoke_leave_targets_untouched(self) -> None:
        self.state["build_rc"] = 101
        self._save_state()
        rc, out = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(rc, 1, out)
        self.assertIn("cargo build --release --locked --offline failed", out)
        self.assertFalse(self.bin_dir.exists())

        self.state["build_rc"] = 0
        for fixture_fault in (
            "accept_fixture_fd",
            "fault_fixture_fd",
            "malformed_fixture_fd_stderr",
            "fixture_fd_stdout",
        ):
            with self.subTest(clean_fixture_fault=fixture_fault):
                self.state["smoke_fault"] = fixture_fault
                self._save_state()
                rc2, out2 = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))
                self.assertEqual(rc2, 1, out2)
                self.assertIn("--fixture-fd", out2)
                self.assertFalse(self.bin_dir.exists())

        # Clean install succeeds, then failing rebuilds preserve prior managed install byte-for-byte.
        self.state["smoke_fault"] = ""
        self._save_state()
        self.assertEqual(self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))[0], 0)
        before = self._snapshot(self.bin_dir)
        self._write(self.crate, "src/main.rs", 'fn main() { println!("broken"); }\n')
        for update_fault in ("reap_fail", "fault_fixture_fd", "malformed_fixture_fd_stderr", "fixture_fd_stdout"):
            with self.subTest(update_fault=update_fault):
                self.state["smoke_fault"] = update_fault
                self._save_state()
                rc3, out3 = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))
                self.assertEqual(rc3, 1, out3)
                self.assertEqual(self._snapshot(self.bin_dir), before)

    def test_clean_install_usage_recheck_reuse_and_preserved_neighbors(self) -> None:
        neighbor = self._write(self.bin_dir, "custom-neighbor", "#!/bin/sh\necho keep\n", mode=0o755)
        rc, out = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(self._cargo_builds()), 1)

        bin_file = self.bin_dir / "headless-exec"
        receipt_file = self.bin_dir / deploy.HEADLESS_RECEIPT_NAME
        self.assertEqual(deploy.stat.S_IMODE(bin_file.lstat().st_mode), 0o755)
        self.assertEqual(deploy.stat.S_IMODE(receipt_file.lstat().st_mode), 0o600)
        self.assertEqual(os.readlink(self.bin_dir / "headless-run"), "headless-exec")
        self.assertEqual(os.readlink(self.bin_dir / "headless-hook"), "headless-exec")
        self.assertEqual(neighbor.read_text(encoding="utf-8"), "#!/bin/sh\necho keep\n")

        receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
        self.assertEqual(set(receipt.keys()), deploy.HEADLESS_RECEIPT_KEYS)
        self.assertEqual(receipt["schema"], 1)
        self.assertEqual(receipt["artifact"]["mode"], 493)
        self.assertEqual(receipt["artifact"]["sha256"], deploy.hashlib.sha256(bin_file.read_bytes()).hexdigest())
        self.assertEqual(receipt["aliases"], {"headless-run": "headless-exec", "headless-hook": "headless-exec"})
        self.assertIn("src/os/linux.rs", receipt["inputs"])
        self.assertIn("src/os/macos.rs", receipt["inputs"])

        # Real execution of staged binary & aliases in isolated HOME/PATH
        run_env = {
            "PATH": f"{self.bin_dir}:/usr/bin:/bin",
            "HOME": str(self.home),
            "HEADLESS_EXEC_BIN": str(bin_file),
            "HEADLESS_LEASE_DIR": str(self.root / "leases"),
        }
        true_bin = deploy._absolute_true_bin()
        self.assertEqual(subprocess.run([str(self.bin_dir / "headless-run"), "--", true_bin], env=run_env).returncode, 0)
        hook_proc = subprocess.run(
            [str(self.bin_dir / "headless-hook"), "rewrite", "--cmd", "cargo test"],
            env=run_env, capture_output=True, text=True,
        )
        self.assertEqual(hook_proc.returncode, 0)
        self.assertEqual(hook_proc.stdout.strip(), "headless-run -- cargo test")

        # Read-only check passes with zero builds, and second deploy is a no-op reuse.
        rc_c, out_c = self._cli("check", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(rc_c, 0, out_c)
        self.assertEqual(len(self._cargo_builds()), 1)

        rc_d2, out_d2 = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(rc_d2, 0, out_d2)
        self.assertIn("reused", out_d2)
        self.assertEqual(len(self._cargo_builds()), 1)

    def test_added_changed_removed_inactive_cfg_and_unaccounted_inputs(self) -> None:
        self.assertEqual(self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))[0], 0)

        # Inactive cfg file change invalidates check and triggers managed rebuild.
        inactive = "src/os/linux.rs" if sys.platform == "darwin" else "src/os/macos.rs"
        self._write(self.crate, inactive, "// modified inactive cfg\n")
        rc, out = self._cli("check", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(rc, 1, out)
        self.assertIn(f"changed {inactive}", out)
        self.assertEqual(len(self._cargo_builds()), 1)
        self.assertEqual(self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))[0], 0)
        self.assertEqual(len(self._cargo_builds()), 2)
        self.assertEqual(self._cli("check", "--headless-bin-dir", str(self.bin_dir))[0], 0)

        # Added source file
        added = self._write(self.crate, "src/extra.rs", "// new file\n")
        rc2, out2 = self._cli("check", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(rc2, 1, out2)
        self.assertIn("added src/extra.rs", out2)
        self.assertEqual(self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))[0], 0)
        self.assertEqual(self._cli("check", "--headless-bin-dir", str(self.bin_dir))[0], 0)

        # Removed source file
        added.unlink()
        rc3, out3 = self._cli("check", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(rc3, 1, out3)
        self.assertIn("removed src/extra.rs", out3)
        self.assertEqual(self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))[0], 0)
        self.assertEqual(self._cli("check", "--headless-bin-dir", str(self.bin_dir))[0], 0)

        # Unaccounted build-affecting input (build.rs / top-level tests/) is rejected before build.
        before = self._snapshot(self.bin_dir)
        builds_before = len(self._cargo_builds())
        build_rs = self._write(self.crate, "build.rs", "fn main() {}\n")
        try:
            rc4, out4 = self._cli("check", "--headless-bin-dir", str(self.bin_dir))
            self.assertEqual(rc4, 1, out4)
            self.assertIn("unaccounted build-affecting input", out4)
            rc5, out5 = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))
            self.assertEqual(rc5, 1, out5)
            self.assertEqual(len(self._cargo_builds()), builds_before)
            self.assertEqual(self._snapshot(self.bin_dir), before)
        finally:
            build_rs.unlink()

        tests_dir = self.crate / "tests"
        self._write(self.crate, "tests/extra.rs", "fn main() {}\n")
        try:
            rc6, out6 = self._cli("check", "--headless-bin-dir", str(self.bin_dir))
            self.assertEqual(rc6, 1, out6)
            self.assertIn("unaccounted build-affecting input", out6)
        finally:
            shutil.rmtree(tests_dir)

    def test_lock_compiler_flags_and_ambient_env_isolation(self) -> None:
        with patch.dict(os.environ, {"RUSTFLAGS": "-C opt-level=0", "RUSTC_WRAPPER": "/bin/false"}):
            self.assertEqual(self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))[0], 0)

        # Lock drift
        self._write(self.crate, "Cargo.lock", 'version = 4\n\n[[package]]\nname = "headless-exec"\nversion = "0.1.1"\n')
        rc, out = self._cli("check", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(rc, 1, out)
        self.assertIn("changed Cargo.lock", out)
        self.assertEqual(self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))[0], 0)

        # Compiler drift
        self.state["rustc_version"] = "rustc 1.101.0 (fffffffff 2026-12-01)"
        self._save_state()
        rc2, out2 = self._cli("check", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(rc2, 1, out2)
        self.assertIn("changed toolchain.rustc", out2)
        self.assertEqual(self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))[0], 0)
        self.assertEqual(self._cli("check", "--headless-bin-dir", str(self.bin_dir))[0], 0)

        # Flags drift
        with patch.object(deploy, "HEADLESS_CARGO_FLAGS", ("--release", "--locked", "--offline", "--quiet")):
            rc3, out3 = self._cli("check", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(rc3, 1, out3)
        self.assertIn("changed toolchain.flags", out3)

        # Non-Darwin SDK explicitly "none"
        linux_bin = self.root / "linux-bin"
        with patch.object(deploy.sys, "platform", "linux"):
            self.assertEqual(self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(linux_bin))[0], 0)
            linux_receipt = json.loads((linux_bin / deploy.HEADLESS_RECEIPT_NAME).read_text(encoding="utf-8"))
            self.assertEqual(linux_receipt["toolchain"]["sdk"], "none")
            self.assertEqual(self._cli("check", "--headless-bin-dir", str(linux_bin))[0], 0)

    def test_single_byte_damage_mode_and_alias_drift_fail_closed_with_neighbors_intact(self) -> None:
        neighbor = self._write(self.bin_dir, "neighbor.txt", "untouched neighbor\n", mode=0o644)
        self.assertEqual(self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))[0], 0)
        bin_file = self.bin_dir / "headless-exec"
        orig_bytes = bin_file.read_bytes()

        # Mutate a single installed byte -> read-only check nonzero, deploy refuses overwrite, neighbor unchanged.
        mutated = bytearray(orig_bytes)
        mutated[-1] ^= 0x01
        bin_file.write_bytes(bytes(mutated))
        bin_file.chmod(0o755)
        builds_before = len(self._cargo_builds())
        rc, out = self._cli("check", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(rc, 1, out)
        self.assertIn("raw SHA-256 mismatch", out)
        self.assertEqual(neighbor.read_text(encoding="utf-8"), "untouched neighbor\n")
        rc_d, out_d = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(rc_d, 1, out_d)
        self.assertEqual(len(self._cargo_builds()), builds_before)
        self.assertEqual(bin_file.read_bytes(), bytes(mutated))

        # Restore bytes, break mode
        bin_file.write_bytes(orig_bytes)
        bin_file.chmod(0o644)
        rc_m, out_m = self._cli("check", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(rc_m, 1, out_m)
        self.assertIn("wrong mode", out_m)
        bin_file.chmod(0o755)

        # Replace relative alias with absolute symlink pointing to same binary -> must fail!
        run_link = self.bin_dir / "headless-run"
        run_link.unlink()
        run_link.symlink_to(bin_file)
        rc_a, out_a = self._cli("check", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(rc_a, 1, out_a)
        self.assertIn("DRIFTED alias", out_a)
        rc_ad, _ = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(rc_ad, 1)
        run_link.unlink()
        run_link.symlink_to("headless-exec")

        # Receipt mode drift
        receipt_file = self.bin_dir / deploy.HEADLESS_RECEIPT_NAME
        receipt_file.chmod(0o644)
        rc_r, out_r = self._cli("check", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(rc_r, 1, out_r)
        self.assertIn("wrong mode", out_r)
        self.assertEqual(neighbor.read_text(encoding="utf-8"), "untouched neighbor\n")

    def test_symlink_escape_rejected(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        escaped = self.root / "escaped-bin"
        escaped.symlink_to(outside)
        for cmd in ("deploy", "check"):
            rc, out = self._cli(cmd, "--headless-bin-dir", str(escaped), *(["--skip-ms-index"] if cmd == "deploy" else []))
            self.assertEqual(rc, 1, out)
            self.assertIn("symlink-free", out)
        self.assertEqual(list(outside.iterdir()), [])

        nested = escaped / "sub"
        rc2, out2 = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(nested))
        self.assertEqual(rc2, 1, out2)
        self.assertEqual(list(outside.iterdir()), [])

        # Symlink inside crate src/
        bad_src = self.crate / "src/escape.rs"
        bad_src.symlink_to(self.crate / "src/main.rs")
        try:
            rc3, out3 = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))
            self.assertEqual(rc3, 1, out3)
            self.assertIn("non-regular source entry", out3)
        finally:
            bad_src.unlink()

    def test_unmanaged_w1_and_legacy_python_symlinks_stop_before_replacement(self) -> None:
        legacy_py = self._write(self.root, "legacy_headless_exec.py", "#!/usr/bin/env python3\n", mode=0o755)
        self.bin_dir.mkdir(parents=True)
        (self.bin_dir / "headless-exec").symlink_to(legacy_py)
        self._write(self.bin_dir, "headless-run", "#!/usr/bin/env bash\n# legacy W1 wrapper\n", mode=0o755)
        (self.bin_dir / "headless-hook").symlink_to(legacy_py)
        before = self._snapshot(self.bin_dir)

        for cmd, extra in (("check", ()), ("deploy", ("--dry-run", "--skip-ms-index")), ("deploy", ("--skip-ms-index",))):
            with self.subTest(cmd=cmd, extra=extra):
                rc, out = self._cli(cmd, *extra, "--headless-bin-dir", str(self.bin_dir))
                self.assertEqual(rc, 1, out)
                self.assertIn("unmanaged or interrupted target", out)
                self.assertIn("headless-run", out)
                self.assertEqual(self._cargo_builds(), [])
                self.assertEqual(self._snapshot(self.bin_dir), before)

    def test_malformed_receipt_fails_closed(self) -> None:
        self.assertEqual(self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))[0], 0)
        receipt_file = self.bin_dir / deploy.HEADLESS_RECEIPT_NAME
        valid = json.loads(receipt_file.read_text(encoding="utf-8"))
        raw_valid = receipt_file.read_bytes()

        bad_payloads = [
            b"{bad json",
            b'{"schema": 1, "schema": 1}',
            b'{"schema": NaN}',
            json.dumps({**valid, "schema": True}).encode("utf-8"),
            json.dumps({**valid, "extra": 1}).encode("utf-8"),
            json.dumps({**valid, "artifact": {**valid["artifact"], "mode": 0o644}}).encode("utf-8"),
            json.dumps({**valid, "aliases": {"headless-run": "/abs/headless-exec", "headless-hook": "headless-exec"}}).encode("utf-8"),
        ]
        for payload in bad_payloads:
            with self.subTest(payload=payload[:40]):
                receipt_file.write_bytes(payload)
                receipt_file.chmod(0o600)
                rc_c, _ = self._cli("check", "--headless-bin-dir", str(self.bin_dir))
                rc_d, _ = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))
                self.assertEqual(rc_c, 1)
                self.assertEqual(rc_d, 1)
        receipt_file.write_bytes(raw_valid)
        receipt_file.chmod(0o600)
        self.assertEqual(self._cli("check", "--headless-bin-dir", str(self.bin_dir))[0], 0)

    def test_interrupted_publish_detected_and_ordinary_failure_rolls_back(self) -> None:
        neighbor = self._write(self.bin_dir, "keep-me", "alive\n", mode=0o644)

        def full_dir_snapshot(root: Path) -> dict[str, tuple[str, int, int, bytes | str]]:
            snap: dict[str, tuple[str, int, int, bytes | str]] = {}
            for p in sorted(root.iterdir(), key=lambda x: x.name):
                st = p.lstat()
                mode = deploy.stat.S_IMODE(st.st_mode)
                if deploy.stat.S_ISLNK(st.st_mode):
                    snap[p.name] = ("link", st.st_uid, mode, os.readlink(p))
                else:
                    snap[p.name] = ("file", st.st_uid, mode, p.read_bytes())
            return snap

        clean_before = full_dir_snapshot(self.bin_dir)

        # (a) Ordinary failure mid-first-install (second alias symlink fails) -> clean rollback, neighbor kept.
        real_symlink = os.symlink
        calls = {"n": 0}

        def fail_second_symlink(src, dst, *args, **kwargs):
            if dst == "headless-hook" and kwargs.get("dir_fd") is not None:
                calls["n"] += 1
                raise OSError("simulated disk error on second alias")
            return real_symlink(src, dst, *args, **kwargs)

        with patch.object(os, "symlink", side_effect=fail_second_symlink):
            rc, out = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(rc, 1, out)
        self.assertEqual(calls["n"], 1)
        self.assertEqual(full_dir_snapshot(self.bin_dir), clean_before)
        self.assertEqual(sorted(p.name for p in self.bin_dir.iterdir()), ["keep-me"])
        self.assertEqual(neighbor.read_text(encoding="utf-8"), "alive\n")

        # Clean install now succeeds.
        self.assertEqual(self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))[0], 0)
        managed_before = full_dir_snapshot(self.bin_dir)
        orig_bin = (self.bin_dir / "headless-exec").read_bytes()
        orig_receipt = (self.bin_dir / deploy.HEADLESS_RECEIPT_NAME).read_bytes()

        # (b) Ordinary failure mid-update (receipt rename fails after binary replaced) -> restores prior set!
        self._write(self.crate, "src/main.rs", 'fn main() { println!("v2-fail-receipt"); }\n')
        real_replace = os.replace

        def fail_receipt_replace(src, dst, *args, **kwargs):
            if dst == deploy.HEADLESS_RECEIPT_NAME:
                raise OSError("simulated rename error on receipt")
            return real_replace(src, dst, *args, **kwargs)

        with patch.object(os, "replace", side_effect=fail_receipt_replace):
            rc2, out2 = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(rc2, 1, out2)
        self.assertEqual(full_dir_snapshot(self.bin_dir), managed_before)
        self.assertEqual((self.bin_dir / "headless-exec").read_bytes(), orig_bin)
        self.assertEqual((self.bin_dir / deploy.HEADLESS_RECEIPT_NAME).read_bytes(), orig_receipt)
        self.assertEqual(neighbor.read_text(encoding="utf-8"), "alive\n")
        self.assertFalse([p for p in self.bin_dir.iterdir() if p.name.startswith(deploy.HEADLESS_STAGE_PREFIX)])

        # (c) Leftover crash staging file is explicitly detected as interrupted publish.
        stage_file = self._write(self.bin_dir, f"{deploy.HEADLESS_STAGE_PREFIX}bin-crash", b"partial", mode=0o755)
        try:
            rc3, out3 = self._cli("check", "--headless-bin-dir", str(self.bin_dir))
            self.assertEqual(rc3, 1, out3)
            self.assertIn("interrupted publish staging file", out3)
            rc4, out4 = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))
            self.assertEqual(rc4, 1, out4)
        finally:
            stage_file.unlink()

    def test_dir_sync_eio_rolls_back_clean_and_noncanonical_managed_installs(self) -> None:
        import errno

        neighbor = self._write(self.bin_dir, "keep-me", "untouched\n", mode=0o644)

        def full_dir_snapshot(root: Path) -> dict[str, tuple[str, int, int, bytes | str]]:
            snap: dict[str, tuple[str, int, int, bytes | str]] = {}
            for p in sorted(root.iterdir(), key=lambda x: x.name):
                st = p.lstat()
                mode = deploy.stat.S_IMODE(st.st_mode)
                if deploy.stat.S_ISLNK(st.st_mode):
                    snap[p.name] = ("link", st.st_uid, mode, os.readlink(p))
                else:
                    snap[p.name] = ("file", st.st_uid, mode, p.read_bytes())
            return snap

        real_fsync = deploy._fsync_dir_fd
        clean_before = full_dir_snapshot(self.bin_dir)

        # Clean first install: single EIO at 2nd (pre-receipt) and 3rd (final post-receipt) dir sync.
        for fail_call in (2, 3):
            with self.subTest(clean_eio_at_sync=fail_call):
                state = {"calls": 0, "hit": False}

                def fail_once(dir_fd: int, target_call: int = fail_call, st: dict = state) -> None:
                    st["calls"] += 1
                    if st["calls"] == target_call:
                        st["hit"] = True
                        raise OSError(errno.EIO, f"simulated clean dir sync EIO #{target_call}")
                    return real_fsync(dir_fd)

                with patch.object(deploy, "_fsync_dir_fd", side_effect=fail_once):
                    rc, out = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))
                self.assertEqual(rc, 1, out)
                self.assertIn(f"simulated clean dir sync EIO #{fail_call}", out)
                self.assertNotIn("rollback incomplete", out)
                self.assertTrue(state["hit"], f"expected to reach dir sync #{fail_call}")
                self.assertGreater(state["calls"], fail_call, "rollback must execute durable dir sync")
                self.assertEqual(full_dir_snapshot(self.bin_dir), clean_before)
                self.assertFalse([p for p in self.bin_dir.iterdir() if p.name.startswith(deploy.HEADLESS_STAGE_PREFIX)])
                with deploy.headless_target_directory(self.bin_dir, create=False) as fd:
                    self.assertIsNotNone(fd)
                    self.assertEqual(deploy.inspect_headless_target(fd, self.bin_dir), ("clean", None, []))

        # Clean install succeeds once EIO clears.
        self.assertEqual(self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))[0], 0)

        # Rewrite valid receipt with noncanonical valid JSON formatting (unsorted keys, extra whitespace, no trailing LF).
        receipt_path = self.bin_dir / deploy.HEADLESS_RECEIPT_NAME
        parsed_v1 = json.loads(receipt_path.read_text(encoding="utf-8"))
        noncanonical_obj = {
            "toolchain": parsed_v1["toolchain"],
            "aliases": parsed_v1["aliases"],
            "artifact": parsed_v1["artifact"],
            "inputs": parsed_v1["inputs"],
            "schema": parsed_v1["schema"],
        }
        noncanonical_bytes = json.dumps(noncanonical_obj, sort_keys=False, separators=(" , ", " : ")).encode("utf-8")
        self.assertNotEqual(noncanonical_bytes, (json.dumps(parsed_v1, sort_keys=True, indent=2) + "\n").encode("utf-8"))
        receipt_path.write_bytes(noncanonical_bytes)
        receipt_path.chmod(deploy.HEADLESS_RECEIPT_MODE)
        self.assertEqual(self._cli("check", "--headless-bin-dir", str(self.bin_dir))[0], 0)

        managed_before = full_dir_snapshot(self.bin_dir)
        self._write(self.crate, "src/main.rs", 'fn main() { println!("v2-eio"); }\n')

        # Managed update: single EIO at 1st (post-bin) and 2nd (final post-receipt) dir sync.
        for fail_call in (1, 2):
            with self.subTest(update_eio_at_sync=fail_call):
                state = {"calls": 0, "hit": False}
                replace_dsts: list[str] = []
                real_replace = os.replace

                def fail_once_u(dir_fd: int, target_call: int = fail_call, st: dict = state) -> None:
                    st["calls"] += 1
                    if st["calls"] == target_call:
                        st["hit"] = True
                        raise OSError(errno.EIO, f"simulated update dir sync EIO #{target_call}")
                    return real_fsync(dir_fd)

                def track_replace(src, dst, *args, **kwargs):
                    if kwargs.get("dst_dir_fd") is not None:
                        replace_dsts.append(str(dst))
                    return real_replace(src, dst, *args, **kwargs)

                with patch.object(deploy, "_fsync_dir_fd", side_effect=fail_once_u), \
                        patch.object(os, "replace", side_effect=track_replace):
                    rc, out = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))
                self.assertEqual(rc, 1, out)
                self.assertIn(f"simulated update dir sync EIO #{fail_call}", out)
                self.assertNotIn("rollback incomplete", out)
                self.assertTrue(state["hit"], f"expected to reach update dir sync #{fail_call}")
                if fail_call == 2:
                    # Publish replaced bin then receipt; rollback must restore bin first and receipt LAST.
                    self.assertEqual(
                        replace_dsts,
                        [
                            deploy.HEADLESS_BIN_NAME,
                            deploy.HEADLESS_RECEIPT_NAME,
                            deploy.HEADLESS_BIN_NAME,
                            deploy.HEADLESS_RECEIPT_NAME,
                        ],
                    )
                self.assertEqual(full_dir_snapshot(self.bin_dir), managed_before)
                self.assertEqual(receipt_path.read_bytes(), noncanonical_bytes)
                self.assertEqual(neighbor.read_text(encoding="utf-8"), "untouched\n")
                self.assertFalse([p for p in self.bin_dir.iterdir() if p.name.startswith(deploy.HEADLESS_STAGE_PREFIX)])
                with deploy.headless_target_directory(self.bin_dir, create=False) as fd:
                    self.assertIsNotNone(fd)
                    st_after, saved_after, issues_after = deploy.inspect_headless_target(fd, self.bin_dir)
                    self.assertEqual((st_after, issues_after), ("managed", []))
                    self.assertEqual(saved_after, parsed_v1)
                    _, raw_after = deploy.read_headless_receipt_at(fd)
                    self.assertEqual(raw_after, noncanonical_bytes)

        # Managed update succeeds cleanly once EIO clears.
        self.assertEqual(self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))[0], 0)
        self.assertEqual(self._cli("check", "--headless-bin-dir", str(self.bin_dir))[0], 0)
        self.assertEqual(neighbor.read_text(encoding="utf-8"), "untouched\n")

    def test_intervening_drift_and_rollback_failure_stay_visible(self) -> None:
        import errno

        self._write(self.bin_dir, "keep-me", "alive\n", mode=0o644)
        self.assertEqual(self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))[0], 0)

        # (a) Intervening drift (external symlink placed at receipt right before final sync EIO)
        # must NOT follow link or overwrite drifted entry, must report rollback incomplete, and stay dirty.
        self._write(self.crate, "src/main.rs", 'fn main() { println!("v2-drift"); }\n')
        real_fsync = deploy._fsync_dir_fd
        outside_target = self._write(self.root, "outside-receipt.json", "DO NOT OVERWRITE\n", mode=0o600)
        calls = {"n": 0}

        def drift_then_eio(dir_fd: int) -> None:
            calls["n"] += 1
            if calls["n"] == 2:
                os.unlink(deploy.HEADLESS_RECEIPT_NAME, dir_fd=dir_fd)
                os.symlink(str(outside_target), deploy.HEADLESS_RECEIPT_NAME, dir_fd=dir_fd)
                raise OSError(errno.EIO, "final sync EIO after intervening drift")
            return real_fsync(dir_fd)

        with patch.object(deploy, "_fsync_dir_fd", side_effect=drift_then_eio):
            rc, out = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(rc, 1, out)
        self.assertIn("rollback incomplete", out)
        self.assertIn("intervening drift", out)
        self.assertEqual(outside_target.read_text(encoding="utf-8"), "DO NOT OVERWRITE\n")
        self.assertTrue((self.bin_dir / deploy.HEADLESS_RECEIPT_NAME).is_symlink())
        with deploy.headless_target_directory(self.bin_dir, create=False) as fd:
            self.assertIsNotNone(fd)
            state, _, issues = deploy.inspect_headless_target(fd, self.bin_dir)
            self.assertEqual(state, "dirty")
            self.assertTrue(issues)

        # (b) Intervening drift during clean install (external replacement of binary before final sync EIO)
        # must NOT remove the externally replaced file and must remain visibly dirty.
        drift_clean_dir = self.root / "drift-clean-bin"
        drift_clean_dir.mkdir(mode=0o755)
        calls_c = {"n": 0}

        def clean_drift_then_eio(dir_fd: int) -> None:
            calls_c["n"] += 1
            if calls_c["n"] == 3:
                ext_tmp = ".external-bin-tmp"
                fd_ext = os.open(ext_tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o755, dir_fd=dir_fd)
                try:
                    os.write(fd_ext, b"#!/bin/sh\necho external\n")
                finally:
                    os.close(fd_ext)
                os.replace(ext_tmp, deploy.HEADLESS_BIN_NAME, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
                raise OSError(errno.EIO, "clean final sync EIO after drift")
            return real_fsync(dir_fd)

        with patch.object(deploy, "_fsync_dir_fd", side_effect=clean_drift_then_eio):
            rc_c, out_c = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(drift_clean_dir))
        self.assertEqual(rc_c, 1, out_c)
        self.assertIn("rollback incomplete", out_c)
        self.assertIn("intervening drift", out_c)
        self.assertEqual((drift_clean_dir / deploy.HEADLESS_BIN_NAME).read_bytes(), b"#!/bin/sh\necho external\n")
        with deploy.headless_target_directory(drift_clean_dir, create=False) as fd:
            self.assertIsNotNone(fd)
            state_c, _, issues_c = deploy.inspect_headless_target(fd, drift_clean_dir)
            self.assertEqual(state_c, "dirty")
            self.assertTrue(issues_c)

        # (c) Persistent EIO during rollback dir sync on clean target must fail explicitly (no false success).
        clean_dir = self.root / "persistent-eio-bin"
        clean_dir.mkdir(mode=0o755)
        calls_b = {"n": 0}

        def persistent_eio(dir_fd: int) -> None:
            calls_b["n"] += 1
            if calls_b["n"] >= 3:
                raise OSError(errno.EIO, "persistent EIO")
            return real_fsync(dir_fd)

        with patch.object(deploy, "_fsync_dir_fd", side_effect=persistent_eio):
            rc_b, out_b = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(clean_dir))
        self.assertEqual(rc_b, 1, out_b)
        self.assertIn("rollback incomplete", out_b)
        self.assertIn("rollback directory sync failed", out_b)

    def test_check_never_writes_or_executes_untrusted_installation(self) -> None:
        self.assertEqual(self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))[0], 0)
        tripwire = self.root / "untrusted-executed"
        bin_file = self.bin_dir / "headless-exec"
        bin_file.write_text(f"#!/bin/sh\ntouch {shlex.quote(str(tripwire))}\nexit 0\n", encoding="utf-8")
        bin_file.chmod(0o755)
        before = self._snapshot(self.bin_dir)
        rc, out = self._cli("check", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(rc, 1, out)
        self.assertIn("raw SHA-256 mismatch", out)
        self.assertFalse(tripwire.exists())
        self.assertEqual(self._snapshot(self.bin_dir), before)

    def test_exclusive_lock_and_concurrent_identity_change_abort_before_write(self) -> None:
        self.bin_dir.mkdir(parents=True)
        lock_fd = os.open(self.bin_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            rc, out = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))
            self.assertEqual(rc, 1, out)
            self.assertIn("locked by another installer", out)
            self.assertEqual(list(self.bin_dir.iterdir()), [])
        finally:
            os.close(lock_fd)

        # Clean install succeeds once unlocked; verify pre-publish identity recheck rejects concurrent tamper.
        self.assertEqual(self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))[0], 0)
        saved = json.loads((self.bin_dir / deploy.HEADLESS_RECEIPT_NAME).read_text(encoding="utf-8"))
        tampered = (self.bin_dir / "headless-exec").read_bytes() + b"\n# tampered\n"
        (self.bin_dir / "headless-exec").write_bytes(tampered)
        (self.bin_dir / "headless-exec").chmod(0o755)
        dir_fd = os.open(self.bin_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            with self.assertRaises(deploy.HeadlessError) as ctx:
                deploy.publish_headless_install(dir_fd, self.bin_dir, "managed", saved, b"new-bytes", saved)
            self.assertIn("prior managed identity changed", str(ctx.exception))
            self.assertEqual((self.bin_dir / "headless-exec").read_bytes(), tampered)
        finally:
            os.close(dir_fd)

    def test_smoke_receipt_fd_pipe_validation_and_fault_marker_rejection(self) -> None:
        # Exact 512 B boundary receipt passes cleanly via private os.pipe() + --receipt-fd N.
        self.state["smoke_fault"] = "exact_512"
        self._save_state()
        rc_ok, out_ok = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))
        self.assertEqual(rc_ok, 0, out_ok)
        managed_before = self._snapshot(self.bin_dir)

        # Every malformed/contract-violating receipt and fault marker must fail before any destination mutation.
        rejected_faults = (
            ("absent", "empty/absent receipt"),
            ("oversized_513", "exceeds 512 bytes"),
            ("oversized_large", "exceeds 512 bytes"),
            ("truncated_no_lf", "trailing LF"),
            ("truncated_json", "trailing LF"),
            ("extra_trailing_line", "single compact JSON"),
            ("extra_trailing_bytes", "trailing LF"),
            ("extra_trailing_space", "single compact JSON"),
            ("invalid_utf8", "UTF-8"),
            ("duplicate_key", "invalid receipt JSON"),
            ("non_finite_nan", "invalid receipt JSON"),
            ("non_finite_inf", "invalid receipt JSON"),
            ("overflow_float", "invalid receipt JSON"),
            ("overflow_nested_obj", "invalid receipt JSON"),
            ("overflow_nested_list", "invalid receipt JSON"),
            ("bool_schema_version", "failed contract check"),
            ("bool_exit_code", "failed contract check"),
            ("wrong_schema_version", "failed contract check"),
            ("wrong_outcome", "failed contract check"),
            ("wrong_exit_code", "failed contract check"),
            ("nonzero_rc_valid_receipt", "exited 1"),
            ("fault_marker", "HEADLESS_TEST_"),
        )
        clean_target = self.root / "smoke-clean-target"
        self._write(self.crate, "src/main.rs", 'fn main() { println!("v2-smoke-matrix"); }\n')
        for fault, expected_diag in rejected_faults:
            with self.subTest(fault=fault):
                self.state["smoke_fault"] = fault
                self._save_state()
                rc_clean, out_clean = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(clean_target))
                self.assertEqual(rc_clean, 1, out_clean)
                self.assertIn(expected_diag, out_clean)
                self.assertFalse(clean_target.exists())

                rc_upd, out_upd = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(self.bin_dir))
                self.assertEqual(rc_upd, 1, out_upd)
                self.assertIn(expected_diag, out_upd)
                self.assertEqual(self._snapshot(self.bin_dir), managed_before)

    def test_stage_post_create_metadata_eio_ownership_and_swapped_replacement(self) -> None:
        import errno

        def dir_snapshot(root: Path) -> dict[str, tuple[str, int, int, bytes | str]]:
            snap: dict[str, tuple[str, int, int, bytes | str]] = {}
            for p in sorted(root.iterdir(), key=lambda x: x.name):
                st = p.lstat()
                mode = deploy.stat.S_IMODE(st.st_mode)
                if deploy.stat.S_ISLNK(st.st_mode):
                    snap[p.name] = ("link", st.st_uid, mode, os.readlink(p))
                else:
                    snap[p.name] = ("file", st.st_uid, mode, p.read_bytes())
            return snap

        # 1. Clean install: post-create fchmod EIO on bin_stage (call 1) and receipt_stage (call 2)
        # must cleanly unlink proven-owned staged files (via immediate fstat) without leaving residue.
        clean_dir = self.root / "stage-clean-eio"
        neighbor = self._write(clean_dir, "keep-me", "alive\n", mode=0o644)
        clean_before = dir_snapshot(clean_dir)
        real_fchmod = os.fchmod
        for fail_idx, label in ((1, "bin_stage"), (2, "receipt_stage")):
            with self.subTest(clean_fchmod_eio=label):
                calls = {"n": 0, "hit": False}

                def eio_fchmod(fd: int, mode: int, target: int = fail_idx, st: dict = calls) -> None:
                    st["calls"] = st["n"] = st["n"] + 1
                    if st["n"] == target:
                        st["hit"] = True
                        raise OSError(errno.EIO, f"simulated fchmod EIO on {label}")
                    return real_fchmod(fd, mode)

                with patch.object(os, "fchmod", side_effect=eio_fchmod):
                    rc, out = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(clean_dir))
                self.assertEqual(rc, 1, out)
                self.assertTrue(calls["hit"])
                self.assertNotIn("rollback incomplete", out)
                self.assertEqual(dir_snapshot(clean_dir), clean_before)
                self.assertEqual(neighbor.read_text(encoding="utf-8"), "alive\n")

        # 2. Clean install: post-create fstat EIO (unknown identity) on bin_stage and receipt_stage
        # must RETAIN and REPORT the unknown-identity stage rather than blind unlink; proven sibling cleaned.
        real_open = os.open
        real_fstat = os.fstat
        for fail_idx, label in ((1, "bin_stage"), (2, "receipt_stage")):
            with self.subTest(clean_fstat_eio=label):
                fstat_dir = self.root / f"stage-fstat-{label}"
                self._write(fstat_dir, "keep-me", "alive\n", mode=0o644)
                stage_fds: list[tuple[int, str]] = []
                hit = {"done": False}

                def track_open(path, flags, *args, **kwargs):
                    fd = real_open(path, flags, *args, **kwargs)
                    if isinstance(path, str) and path.startswith(deploy.HEADLESS_STAGE_PREFIX) and (flags & os.O_EXCL):
                        stage_fds.append((fd, path))
                    return fd

                def eio_fstat(fd: int, target: int = fail_idx) -> os.stat_result:
                    if not hit["done"] and len(stage_fds) == target and stage_fds[-1][0] == fd:
                        hit["done"] = True
                        raise OSError(errno.EIO, f"simulated fstat EIO on {label}")
                    return real_fstat(fd)

                with patch.object(os, "open", side_effect=track_open), patch.object(os, "fstat", side_effect=eio_fstat):
                    rc, out = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(fstat_dir))
                self.assertEqual(rc, 1, out)
                self.assertTrue(hit["done"])
                self.assertIn("rollback incomplete", out)
                self.assertIn("unknown identity", out)
                retained_name = stage_fds[fail_idx - 1][1]
                self.assertTrue((fstat_dir / retained_name).exists(), "unknown-identity stage must be retained")
                if fail_idx == 2:
                    bin_stage_name = stage_fds[0][1]
                    self.assertFalse((fstat_dir / bin_stage_name).exists(), "proven sibling stage must be cleaned")

        # 3. Swapped-in replacement before post-create metadata EIO on BOTH bin_stage and receipt_stage:
        # rollback must RETAIN and REPORT the foreign replacement (never blind unlink!) while cleaning proven sibling.
        for fail_idx, label in ((1, "bin_stage"), (2, "receipt_stage")):
            with self.subTest(swapped_replacement=label):
                swap_dir = self.root / f"stage-swap-{label}"
                self._write(swap_dir, "keep-me", "alive\n", mode=0o644)
                stage_fds = []
                hit = {"done": False}

                def track_open_swap(path, flags, *args, **kwargs):
                    fd = real_open(path, flags, *args, **kwargs)
                    if isinstance(path, str) and path.startswith(deploy.HEADLESS_STAGE_PREFIX) and (flags & os.O_EXCL):
                        stage_fds.append((fd, path))
                    return fd

                def swap_then_eio_fchmod(fd: int, mode: int, target: int = fail_idx) -> None:
                    if not hit["done"] and len(stage_fds) == target and stage_fds[-1][0] == fd:
                        hit["done"] = True
                        stage_name = stage_fds[-1][1]
                        foreign_tmp = swap_dir / ".foreign-swap-tmp"
                        foreign_tmp.write_bytes(b"FOREIGN-OWNER-DATA\n")
                        os.replace(foreign_tmp, swap_dir / stage_name)
                        raise OSError(errno.EIO, f"simulated post-swap fchmod EIO on {label}")
                    return real_fchmod(fd, mode)

                with patch.object(os, "open", side_effect=track_open_swap), \
                        patch.object(os, "fchmod", side_effect=swap_then_eio_fchmod):
                    rc, out = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(swap_dir))
                self.assertEqual(rc, 1, out)
                self.assertTrue(hit["done"])
                self.assertIn("rollback incomplete", out)
                self.assertIn("intervening drift", out)
                swapped_path = swap_dir / stage_fds[fail_idx - 1][1]
                self.assertTrue(swapped_path.is_file(), "swapped-in file must NOT be blindly unlinked")
                self.assertEqual(swapped_path.read_bytes(), b"FOREIGN-OWNER-DATA\n")
                if fail_idx == 2:
                    self.assertFalse((swap_dir / stage_fds[0][1]).exists(), "proven sibling stage must be cleaned")

        # 4. Managed-update rollback: clean recovery on primary stage EIO, and safe ownership handling
        # (cleanup vs swapped-in retention vs unknown identity) on restore stages during rollback.
        self.assertEqual(self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(clean_dir))[0], 0)
        managed_before = dir_snapshot(clean_dir)
        self._write(self.crate, "src/main.rs", 'fn main() { println!("v2-stage-managed"); }\n')

        # 4a. Managed update primary fchmod EIO on both files -> prior managed install untouched, zero stray stages.
        for fail_idx, label in ((1, "bin_stage"), (2, "receipt_stage")):
            with self.subTest(managed_primary_fchmod_eio=label):
                calls = {"n": 0, "hit": False}

                def eio_managed_fchmod(fd: int, mode: int, target: int = fail_idx, st: dict = calls) -> None:
                    st["n"] += 1
                    if st["n"] == target:
                        st["hit"] = True
                        raise OSError(errno.EIO, f"managed primary fchmod EIO on {label}")
                    return real_fchmod(fd, mode)

                with patch.object(os, "fchmod", side_effect=eio_managed_fchmod):
                    rc, out = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(clean_dir))
                self.assertEqual(rc, 1, out)
                self.assertTrue(calls["hit"])
                self.assertNotIn("rollback incomplete", out)
                self.assertEqual(dir_snapshot(clean_dir), managed_before)

        # 4b. Managed-update rollback restore stage: fchmod EIO with no swap cleans up restore stages;
        # fchmod EIO after swapping in a foreign file or fstat EIO (unknown identity) retains & reports (no blind unlink).
        real_fsync = deploy._fsync_dir_fd
        for mode_name in ("owned_cleanup", "swapped_retain", "unknown_fstat"):
            with self.subTest(managed_rollback_restore_stage=mode_name):
                rb_dir = self.root / f"stage-rb-{mode_name}"
                self._write(self.crate, "src/main.rs", 'fn main() { println!("v1-rb"); }\n')
                self.assertEqual(self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(rb_dir))[0], 0)
                self._write(self.crate, "src/main.rs", f'fn main() {{ println!("v2-rb-{mode_name}"); }}\n')

                fsync_calls = {"n": 0}
                restore_fds: list[tuple[int, str]] = []
                rb_hit = {"done": False}

                def fail_final_sync(dir_fd: int) -> None:
                    fsync_calls["n"] += 1
                    if fsync_calls["n"] == 2:
                        raise OSError(errno.EIO, "trigger managed rollback")
                    return real_fsync(dir_fd)

                def track_restore_open(path, flags, *args, **kwargs):
                    fd = real_open(path, flags, *args, **kwargs)
                    if isinstance(path, str) and path.startswith(f"{deploy.HEADLESS_STAGE_PREFIX}restore-") and (flags & os.O_EXCL):
                        restore_fds.append((fd, path))
                    return fd

                def fail_restore_receipt_fchmod(fd: int, mode: int, cur_mode: str = mode_name) -> None:
                    if cur_mode != "unknown_fstat" and not rb_hit["done"] and len(restore_fds) == 2 and restore_fds[-1][0] == fd:
                        rb_hit["done"] = True
                        if cur_mode == "swapped_retain":
                            foreign_tmp = rb_dir / ".foreign-rb-swap"
                            foreign_tmp.write_bytes(b"FOREIGN-RESTORE-SWAP\n")
                            os.replace(foreign_tmp, rb_dir / restore_fds[-1][1])
                        raise OSError(errno.EIO, "restore receipt fchmod EIO")
                    return real_fchmod(fd, mode)

                def fail_restore_receipt_fstat(fd: int, cur_mode: str = mode_name) -> os.stat_result:
                    if cur_mode == "unknown_fstat" and not rb_hit["done"] and len(restore_fds) == 2 and restore_fds[-1][0] == fd:
                        rb_hit["done"] = True
                        raise OSError(errno.EIO, "restore receipt fstat EIO")
                    return real_fstat(fd)

                with patch.object(deploy, "_fsync_dir_fd", side_effect=fail_final_sync), \
                        patch.object(os, "open", side_effect=track_restore_open), \
                        patch.object(os, "fchmod", side_effect=fail_restore_receipt_fchmod), \
                        patch.object(os, "fstat", side_effect=fail_restore_receipt_fstat):
                    rc, out = self._cli("deploy", "--skip-ms-index", "--headless-bin-dir", str(rb_dir))
                self.assertEqual(rc, 1, out)
                self.assertTrue(rb_hit["done"])
                self.assertIn("managed rollback failed", out)
                # Proven first restore stage (restore-bin) is always cleaned up.
                self.assertFalse((rb_dir / restore_fds[0][1]).exists())
                restore_receipt_path = rb_dir / restore_fds[1][1]
                if mode_name == "swapped_retain":
                    self.assertIn("intervening drift", out)
                    self.assertTrue(restore_receipt_path.is_file(), "swapped restore stage must be retained")
                    self.assertEqual(restore_receipt_path.read_bytes(), b"FOREIGN-RESTORE-SWAP\n")
                elif mode_name == "unknown_fstat":
                    self.assertIn("unknown identity", out)
                    self.assertTrue(restore_receipt_path.is_file(), "unknown-identity restore stage must be retained")
                else:
                    self.assertFalse(restore_receipt_path.exists(), "owned restore stage must be cleaned")


if __name__ == "__main__":
    unittest.main()
