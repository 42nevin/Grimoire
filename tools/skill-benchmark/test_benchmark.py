#!/usr/bin/env python3
"""Unit tests for tools/skill-benchmark/benchmark.py."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import subprocess
import threading
import time
import urllib.request
import sys
import tempfile
import unittest
from collections import Counter
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock


BENCHMARK_PY = Path(__file__).resolve().parent / "benchmark.py"
EVAL_WORKFLOW_PY = BENCHMARK_PY.with_name("eval_workflow.py")
PM_GUARD = BENCHMARK_PY.parents[2] / "pi-extensions" / "pm-no-file-guard.ts"
PLAIN_LANGUAGE_REWRITE = PM_GUARD.with_name("plain-language-rewrite.ts")
REASONING_DEDUPE = PM_GUARD.with_name("openai-reasoning-dedupe.ts")
PM_MARKER = "<!-- intent-guard:pm-no-file-access -->"
SPECIALIST_SUITE = BENCHMARK_PY.parent / "suites" / "specialist-workflow-v2.json"
DASA_SUITE = SPECIALIST_SUITE.with_name("delivery-and-spec-axioms.json")
CAPABILITY_SUITE = SPECIALIST_SUITE.with_name("capability-protocol-skills.json")
WORKFLOW_BASELINE = "0f78e3f0658e5de2681d392cc4b1a1390aa0a520"
WAVE0_BASE_SHA = "5434620116957cb3a6e74d83624d9f815697de45"


def load_workflow():
    # Deploy tests also load this file via runpy, without the benchmark dir on sys.path.
    spec = importlib.util.spec_from_file_location("_benchmark_eval_workflow", EVAL_WORKFLOW_PY)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


workflow = load_workflow()
CORE_IDS = (
    "marshal", "product-manager", "spec-writer", "implementor", "qa-reviewer",
    "test-runner", "desktop-operator", "sherlock", "scout",
)


def run_cli(*args: str, env=None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(BENCHMARK_PY), *args],
        capture_output=True,
        text=True,
        env=env,
    )


def probe_pi_extension(filename: str, source: str) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / filename).write_text(source, encoding="utf-8")
        return subprocess.run(
            ["node", "--experimental-strip-types", str(BENCHMARK_PY.with_name("probe-pi-guards.mjs")), td],
            input="[]", capture_output=True, text=True, timeout=10,
        )


def install_http_tripwire(root: Path) -> dict[str, str]:
    (root / "sitecustomize.py").write_text("""\
from pathlib import Path
try:
    import requests
except ImportError:
    pass
else:
    root = Path(__file__).parent
    (root / "tripwire-ready").touch()
    def fail_on_http(*args, **kwargs):
        (root / "http-attempted").touch()
        raise AssertionError("HTTP attempted by offline audit")
    requests.get = fail_on_http
""", encoding="utf-8")
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(root), env.get("PYTHONPATH"))))
    return env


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


class TestAuditBaselines(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name)
        self.report = self.repo / "audit.json"
        self.report.write_text("previous report", encoding="utf-8")
        self.old_path = "specialists/existing.md"
        self.new_path = "specialists/added.md"
        self.old_text = "---\nname: Existing\ndescription: Fixture\n---\nOld body.\n"
        (self.repo / "specialists").mkdir()
        (self.repo / self.old_path).write_text(self.old_text, encoding="utf-8")
        self.git("init", "-q")
        self.git("add", self.old_path)
        tree = self.git("write-tree")
        self.baseline = self.git("commit-tree", tree, "-m", "baseline")
        self.git("update-ref", "HEAD", self.git("commit-tree", tree, "-p", self.baseline, "-m", "next"))
        (self.repo / self.old_path).write_text(self.old_text.replace("Old", "New"), encoding="utf-8")
        (self.repo / self.new_path).write_text(self.old_text.replace("Existing", "Added"), encoding="utf-8")
        self.suite = self.repo / "suite.json"
        self.suite.write_text(json.dumps({
            "schema_version": 1,
            "target_kind": "specialist",
            "baseline_ref": self.baseline,
            "skills": {"sample": {"name": "Sample", "files": [self.old_path, self.new_path]}},
        }), encoding="utf-8")

    def git(self, *args: str) -> str:
        return subprocess.check_output(
            ["git", "-C", str(self.repo), "-c", "user.name=Fixture", "-c",
             "user.email=fixture@example.invalid", *args], text=True,
        ).strip()

    def run_audit(self, command: str, ref: str) -> subprocess.CompletedProcess[str]:
        suite_args = ("--suite", str(self.suite)) if command == "audit" else ()
        return run_cli(command, *suite_args, "--repo", str(self.repo),
                       "--baseline", ref, "--json", str(self.report))

    def assert_baseline_rejected(self, proc: subprocess.CompletedProcess[str], error: str) -> None:
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn(error, proc.stderr)
        self.assertNotIn("PASS", proc.stdout)
        self.assertEqual(self.report.read_text(encoding="utf-8"), "previous report")

    def test_audit_baseline_rejects_nonexistent_ref(self) -> None:
        missing = "0" * len(self.baseline)
        for command in ("audit", "audit-specialists"):
            with self.subTest(command=command):
                proc = self.run_audit(command, missing)
                self.assert_baseline_rejected(proc, f"--baseline {missing!r} does not resolve to a commit")

    def test_audit_baseline_rejects_wrong_commit_for_pinned_suite(self) -> None:
        wrong = self.git("rev-parse", "HEAD")
        proc = self.run_audit("audit", "HEAD")
        self.assert_baseline_rejected(proc, f"--baseline resolves to {wrong}, but suite baseline_ref requires {self.baseline}")

    def test_audit_baseline_accepts_matching_ref_and_counts_new_file(self) -> None:
        proc = self.run_audit("audit", "HEAD^")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn(f"Baseline: {self.baseline}", proc.stdout)
        self.assertRegex(proc.stdout, r"specialists/added\.md\s+NEW\b")
        report = json.loads(self.report.read_text(encoding="utf-8"))
        self.assertEqual(report["baseline"], self.baseline)
        existing, added = report["files"]
        self.assertEqual(existing["rel_path"], self.old_path)
        self.assertEqual(existing["old_bytes"], len(self.old_text.encode("utf-8")))
        self.assertGreater(existing["old_o2"], 0)
        self.assertEqual(added["rel_path"], self.new_path)
        self.assertIsNone(added["old_o2"])

    def test_audit_baseline_does_not_treat_unreadable_entry_as_new(self) -> None:
        (self.repo / self.new_path).unlink()
        (self.repo / self.new_path).mkdir()
        (self.repo / self.new_path / "nested").write_text("not a profile", encoding="utf-8")
        self.git("add", self.new_path)
        self.git("update-ref", "HEAD", self.git("commit-tree", self.git("write-tree"), "-m", "tree at profile path"))
        (self.repo / self.new_path / "nested").unlink()
        (self.repo / self.new_path).rmdir()
        (self.repo / self.new_path).write_text(self.old_text, encoding="utf-8")
        proc = self.run_audit("audit-specialists", "HEAD")
        self.assert_baseline_rejected(proc, f"cannot read {self.new_path!r} at ")


class TestSpecialistsAudit(unittest.TestCase):
    def _write(self, root: Path, rel: str, content: str) -> Path:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

    def _make_core_nine(self, repo: Path, *, per_file: int, total: int) -> Path:
        header = '---\nname: "Role"\ndescription: "Fixture"\n---\n'
        share, remainder = divmod(total - per_file, len(CORE_IDS) - 1)
        for role, size in zip(CORE_IDS, [per_file, share + remainder] + [share] * (len(CORE_IDS) - 2)):
            padding = size - len(header)
            path = self._write(repo, f"specialists/{role}.md", header)
            # Two-byte UTF-8 characters keep character counts below the byte cap.
            path.write_bytes(path.read_bytes() + ("é" * (padding // 2) + "x" * (padding % 2)).encode())
        self._write(repo, "specialists/other.md", header + "x" * 24_000)
        return repo / "specialists/marshal.md"

    def test_core_byte_budgets_pass_at_inclusive_limits(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._make_core_nine(repo, per_file=4200, total=23000)
            proc = run_cli("audit-specialists", "--repo", td)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("23000/23000 B", proc.stdout)

    def test_core_per_file_budget_rejects_one_extra_byte(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            bench = self._make_core_nine(repo, per_file=4200, total=20000)
            bench.write_bytes(bench.read_bytes() + b"x")
            proc = run_cli("audit-specialists", "--repo", td)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("specialists/marshal.md: 4201 B", proc.stdout)

    def test_core_total_budget_rejects_growth_even_with_each_file_under_cap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self._make_core_nine(Path(td), per_file=4100, total=23001)
            proc = run_cli("audit-specialists", "--repo", td)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("core specialist total: 23001 B", proc.stdout)

    def test_core_byte_budget_flags_allow_explicit_limits(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self._make_core_nine(Path(td), per_file=4201, total=23001)
            proc = run_cli(
                "audit-specialists", "--repo", td,
                "--max-core-specialist-bytes", "4201",
                "--max-core-specialists-total-bytes", "23001",
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("23001/23001 B", proc.stdout)

    def test_sentinel_parity_accepts_a_real_guard_match(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(repo, "specialists/scout.md",
                        '---\nname: Scout\ndescription: Mapper\n---\n<!-- intent-guard:scout-readonly -->\n')
            self._write(repo, "pi-extensions/role-guard.ts", SCOUT_GUARD)
            proc = run_cli("audit-specialists", "--repo", td)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("Pi guard sentinel parity: 1/1", proc.stdout)

    def test_sentinel_parity_rejects_a_disconnected_tool_call_hook(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(repo, "specialists/scout.md",
                        f"---\nname: Scout\ndescription: Mapper\n---\n{SCOUT_MARKER}\n")
            self._write(repo, "pi-extensions/role-guard.ts",
                        SCOUT_GUARD.replace('pi.on("tool_call"', 'if (false) pi.on("tool_call"'))
            proc = run_cli("audit-specialists", "--repo", td)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("unhandled Pi guard sentinel", proc.stdout)

    def run_pm_guard_audit(self, guard: str) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(repo, "specialists/product-manager.md",
                        f"---\nname: Product Manager\ndescription: Coordinator\n---\n{PM_MARKER}\n")
            self._write(repo, "pi-extensions/pm-no-file-guard.ts", guard)
            return run_cli("audit-specialists", "--repo", td)

    def test_pm_guard_passes_active_dispatch_and_mcp_probes(self) -> None:
        proc = self.run_pm_guard_audit(PM_GUARD.read_text(encoding="utf-8"))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("Pi guard sentinel parity: 1/1", proc.stdout)

    def test_pm_guard_probe_rejects_weakened_policy(self) -> None:
        guard = PM_GUARD.read_text(encoding="utf-8")
        mutations = (
            ('"file", "filesystem", "shell"', '"file", "shell"',
             "MCP denylist: mcp__filesystem__list_allowed_directories {} expected blocked"),
            ("if (isBlockedMcpRequest(toolName, event.input))", "if (false)",
             'MCP denylist: mcp {"server":"filesystem"} expected blocked'),
            ("teamAgents.includes(specialist)", "true", "delegate developer expected blocked"),
        )
        for original, substitute, failure in mutations:
            with self.subTest(failure=failure):
                self.assertEqual(guard.count(original), 1)
                proc = self.run_pm_guard_audit(guard.replace(original, substitute, 1))
                self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
                self.assertIn("Pi guard runtime probe failed", proc.stdout)
                self.assertIn(failure, proc.stdout)

    def test_plain_language_probe_checks_system_only_and_literal_noops(self) -> None:
        proc = probe_pi_extension(PLAIN_LANGUAGE_REWRITE.name, PLAIN_LANGUAGE_REWRITE.read_text(encoding="utf-8"))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(json.loads(proc.stdout), [])

    def test_plain_language_probe_rejects_an_unscoped_rewrite(self) -> None:
        source = PLAIN_LANGUAGE_REWRITE.read_text(encoding="utf-8")
        selector = "    if (line !== HEADING) continue;\n"
        self.assertEqual(source.count(selector), 1)
        proc = probe_pi_extension(PLAIN_LANGUAGE_REWRITE.name, source.replace(selector, "", 1))
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("before_agent_start: unrelated prose", proc.stderr)

    def test_reasoning_dedupe_probe_checks_stream_boundaries(self) -> None:
        proc = probe_pi_extension(REASONING_DEDUPE.name, REASONING_DEDUPE.read_text(encoding="utf-8"))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(json.loads(proc.stdout), [])

    def test_declared_sentinel_requires_a_working_node_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(repo, "specialists/scout.md",
                        f"---\nname: Scout\ndescription: Mapper\n---\n{SCOUT_MARKER}\n")
            self._write(repo, "pi-extensions/role-guard.ts", SCOUT_GUARD)
            proc = subprocess.run(
                [sys.executable, str(BENCHMARK_PY), "audit-specialists", "--repo", td],
                capture_output=True, text=True, env={**os.environ, "PATH": td},
            )
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("Pi guard runtime probe failed", proc.stdout)

    def test_role_reminder_gate_uses_exact_o200k_count(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            reminder = " ".join(["ResourceBoundaryInvariant"] * 40)
            self._write(Path(td), "specialists/scout.md",
                        f'---\nname: Scout\ndescription: Mapper\nroleReminder: "{reminder}"\n---\n')
            proc = run_cli("audit-specialists", "--repo", td, "--max-role-reminder-tokens", "80")
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("roleReminder (120 tok) exceeds max roleReminder tokens (80)", proc.stdout)

    def test_bench_role_reminder_accepts_80_and_rejects_81(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            for length, exit_code in ((80, 0), (81, 1)):
                with self.subTest(length=length):
                    reminder = " ".join(["x"] * length)
                    self._write(Path(td), "specialists/marshal.md",
                                f'---\nname: Marshal\ndescription: Examiner\nroleReminder: "{reminder}"\n---\n')
                    proc = run_cli("audit-specialists", "--repo", td)
                    self.assertEqual(proc.returncode, exit_code, proc.stdout + proc.stderr)
                    message = ("SPECIALISTS_HYGIENE_AUDIT: PASS" if length == 80 else
                               "specialists/marshal.md: roleReminder (81 tok) exceeds max roleReminder tokens (80)")
                    self.assertIn(message, proc.stdout)

    def test_cold_encoding_cache_fails_before_any_http(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._write(root, "specialists/scout.md", "---\nname: Scout\ndescription: Mapper\n---\n")
            env = install_http_tripwire(root)
            cold_cache = root / "encoding-cache"
            cold_cache.mkdir()
            env["TIKTOKEN_CACHE_DIR"] = str(cold_cache)
            proc = run_cli("audit-specialists", "--repo", td, "--max-role-reminder-tokens", "80", env=env)
            self.assertTrue((root / "tripwire-ready").is_file())
            self.assertFalse((root / "http-attempted").exists(), proc.stdout + proc.stderr)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("tiktoken encoding cache", proc.stdout)
            self.assertIn("TIKTOKEN_CACHE_DIR", proc.stdout)

    def test_warm_encoding_cache_passes_without_http(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._write(root, "specialists/scout.md", "---\nname: Scout\ndescription: Mapper\n---\n")
            proc = run_cli("audit-specialists", "--repo", td, "--max-role-reminder-tokens", "80",
                           env=install_http_tripwire(root))
            self.assertTrue((root / "tripwire-ready").is_file())
            self.assertFalse((root / "http-attempted").exists(), proc.stdout + proc.stderr)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("Tokenizer: tiktoken", proc.stdout)

    def test_corrupt_encoding_cache_is_not_deleted_or_refetched(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._write(root, "specialists/scout.md", "---\nname: Scout\ndescription: Mapper\n---\n")
            url = "https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken"
            key = hashlib.sha1(url.encode(), usedforsecurity=False).hexdigest()
            cached = self._write(root, f"encoding-cache/{key}", "corrupt")
            env = install_http_tripwire(root)
            env["TIKTOKEN_CACHE_DIR"] = str(cached.parent)
            proc = run_cli("audit-specialists", "--repo", td, env=env)
            self.assertTrue((root / "tripwire-ready").is_file())
            self.assertFalse((root / "http-attempted").exists(), proc.stdout + proc.stderr)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("tiktoken encoding cache has invalid data for o200k_base", proc.stdout)
            self.assertEqual(cached.read_text(), "corrupt")

    def test_capped_audit_refuses_to_fall_back_without_tiktoken(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self._write(Path(td), "specialists/scout.md", "---\nname: Scout\ndescription: Mapper\n---\n")
            env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
            proc = subprocess.run(
                [sys.executable, "-S", str(BENCHMARK_PY), "audit-specialists", "--repo", td],
                capture_output=True, text=True, env=env,
            )
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("requires exact tiktoken", proc.stdout)

    def test_sentinel_parity_rejects_an_unhandled_declaration(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(repo, "specialists/scout.md",
                        '---\nname: Scout\ndescription: Mapper\n---\n<!-- intent-guard:not-implemented -->\n')
            self._write(repo, "pi-extensions/role-guard.ts",
                        'const UNUSED = "<!-- intent-guard:not-implemented -->";\n'
                        '// return text.includes("<!-- intent-guard:not-implemented -->");\n')
            proc = run_cli("audit-specialists", "--repo", td)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("specialists/scout.md:5: unhandled Pi guard sentinel", proc.stdout)
            self.assertIn("intent-guard:not-implemented", proc.stdout)

    def test_clean_specialists_pass_and_emit_json_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(
                repo,
                "specialists/scout.md",
                '---\nname: "Scout"\ndescription: "Read-only mapper."\ncodingAgent: "pi"\nmodel: "magpie/group/example"\nroleReminder: "Read-only static mapper."\n---\n\n## Scout\nMap code cleanly.\n',
            )
            self._write(
                repo,
                "specialists/architect.md",
                '---\nname: "Architect"\ndescription: "System designer."\ncodingAgent: "antigravity"\nmodel: "gemini-4-pro"\nroleReminder: "Design contracts only."\nteamAgents: ["scout"]\n---\n\n## Architect\nDelegate scans to `scout`.\n',
            )
            json_out = repo / "out.json"
            proc = run_cli(
                "audit-specialists",
                "--repo",
                str(repo),
                "--json",
                str(json_out),
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            self.assertIn("SPECIALISTS_HYGIENE_AUDIT: PASS (0 issues)", proc.stdout)
            payload = json.loads(json_out.read_text(encoding="utf-8"))
            self.assertEqual(payload["totals"]["files"], 2)
            self.assertGreater(payload["totals"]["frontmatter_o200k_new"], 0)
            self.assertGreater(payload["totals"]["role_reminder_o200k_new"], 0)
            self.assertGreater(payload["totals"]["body_o200k_new"], 0)
            self.assertEqual(payload["hygiene_errors"], [])

    def test_detects_portability_leaks_and_dangling_team_agents(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(
                repo,
                "specialists/leaky.md",
                (
                    '---\n'
                    'name: "Leaky"\n'
                    'description: "Bad specialist."\n'
                    'model: "gpt-9.9-example"\n'
                    'roleReminder: "Run ./scripts/custom_gate.sh."\n'
                    'teamAgents: ["nonexistent-agent"]\n'
                    '---\n\n'
                    '## Leaky\n'
                    'Check /Users/alice/work and ../records/2026/01-01/.\n'
                    'Run ./scripts/check_style.py; 示例文本.\n'
                ),
            )
            proc = run_cli("audit-specialists", "--repo", str(repo))
            self.assertNotEqual(proc.returncode, 0)
            out = proc.stdout
            self.assertIn("SPECIALISTS_HYGIENE_AUDIT: FAIL", out)
            self.assertIn("nonexistent-agent", out)
            self.assertIn("custom_gate.sh", out)
            self.assertIn("check_style.py", out)
            self.assertIn("/Users/alice/", out)
            self.assertIn("../records/", out)
            self.assertIn("CJK", out)

    def test_enforces_token_budgets_and_missing_frontmatter(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(
                repo,
                "specialists/minimal.md",
                '---\nname: "Minimal"\n---\n\nBody text with several words for token counting.\n',
            )
            proc = run_cli(
                "audit-specialists",
                "--repo",
                str(repo),
                "--max-total-tokens",
                "5",
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("missing frontmatter description", proc.stdout)
            self.assertIn("exceeds max total tokens", proc.stdout)

    def test_validates_model_options_frontmatter(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(
                repo,
                "specialists/spec-writer.md",
                (
                    '---\n'
                    'name: "Spec Writer"\n'
                    'description: "Architect."\n'
                    'codingAgent: "antigravity"\n'
                    'model: "gemini-pro-orchestrator"\n'
                    'reasoningEffort: "high"\n'
                    'modelOptions: [{"provider":"codex","model":"gpt-6.2-astra","reasoningEffort":"xhigh","hint":"Peer"},{"model":"magpie/group/claude-opus-5.5","hint":"Third"}]\n'
                    'roleReminder: "Notes only."\n'
                    '---\n\n'
                    '## Spec Writer\nDesign cleanly.\n'
                ),
            )
            self._write(
                repo,
                "specialists/empty-opts.md",
                '---\nname: "Empty Opts"\ndescription: "Empty list ok."\nmodelOptions: []\n---\n\nBody.\n',
            )
            ok_proc = run_cli("audit-specialists", "--repo", str(repo))
            self.assertEqual(ok_proc.returncode, 0, msg=ok_proc.stdout + ok_proc.stderr)

            # Multi-line YAML block syntax breaks intentd's line-by-line frontmatter parser -> must fail
            self._write(
                repo,
                "specialists/multiline-yaml.md",
                (
                    '---\n'
                    'name: "Multiline YAML"\n'
                    'description: "Breaks intentd."\n'
                    'model: "gemini-pro-orchestrator"\n'
                    'modelOptions:\n'
                    '  - provider: "codex"\n'
                    '    model: "gpt-6.2-astra"\n'
                    '    hint: "Peer"\n'
                    '---\n\n'
                    'Body.\n'
                ),
            )
            ml_proc = run_cli("audit-specialists", "--repo", str(repo))
            self.assertNotEqual(ml_proc.returncode, 0)
            self.assertIn("single-line JSON", ml_proc.stdout)
            (repo / "specialists" / "multiline-yaml.md").unlink()

            # Invalid JSON entries: compound model ID, empty provider, unknown key, missing hint/model -> must fail
            self._write(
                repo,
                "specialists/bad-opts.md",
                (
                    '---\n'
                    'name: "Bad Opts"\n'
                    'description: "Invalid modelOptions."\n'
                    'modelOptions: [{"provider":"","model":"codex:gpt-6.2-astra","extraKey":"nope"},{"hint":"Missing model"}]\n'
                    '---\n\n'
                    'Body.\n'
                ),
            )
            bad_proc = run_cli("audit-specialists", "--repo", str(repo))
            self.assertNotEqual(bad_proc.returncode, 0)
            out = bad_proc.stdout
            self.assertIn("SPECIALISTS_HYGIENE_AUDIT: FAIL", out)
            self.assertIn("modelOptions", out)
            self.assertIn("extraKey", out)
            self.assertIn("provider", out)
            self.assertIn("compound", out)
            self.assertIn("hint", out)
            self.assertIn("model", out)

    def test_audit_specialists_baseline_accounts_for_removed_or_renamed_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            old_content = (
                '---\n'
                'name: "Verifier"\n'
                'description: "Old runner."\n'
                'roleReminder: "Legacy verifier reminder."\n'
                '---\n\n'
                '## Verifier\nRun legacy checks.\n'
            )
            self._write(repo, "specialists/verifier.md", old_content)
            subprocess.run(["git", "-C", str(repo), "init"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test User"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "add", "specialists/verifier.md"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-m", "baseline"], check=True, capture_output=True)

            (repo / "specialists" / "verifier.md").unlink()
            self._write(
                repo,
                "specialists/test-runner.md",
                '---\nname: "Test Runner"\ndescription: "New runner."\nroleReminder: "New runner."\n---\n\n## Test Runner\nRun checks.\n',
            )
            json_out = repo / "specialists.json"
            proc = run_cli(
                "audit-specialists",
                "--repo",
                str(repo),
                "--baseline",
                "HEAD",
                "--json",
                str(json_out),
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            self.assertIn("specialists/verifier.md (REMOVED)", proc.stdout)
            payload = json.loads(json_out.read_text(encoding="utf-8"))
            self.assertEqual(payload["totals"]["files"], 1)
            self.assertEqual(payload["totals"]["bytes_old"], len(old_content.encode("utf-8")))
            self.assertGreater(payload["totals"]["o200k_old"], 0)
            self.assertGreater(payload["totals"]["role_reminder_o200k_old"], 0)

    def test_workflow_suite_is_unpinned_and_preserves_core_structure(self) -> None:
        repo = BENCHMARK_PY.parents[2]
        rel = SPECIALIST_SUITE.relative_to(repo).as_posix()
        legacy = json.loads(subprocess.check_output(
            ["git", "-C", str(repo), "show", f"{WORKFLOW_BASELINE}:{rel}"], text=True))
        frozen_base = json.loads(subprocess.check_output(
            ["git", "-C", str(repo), "show", f"{WAVE0_BASE_SHA}:{rel}"], text=True))
        suite = json.loads(SPECIALIST_SUITE.read_text(encoding="utf-8"))
        self.assertNotIn("baseline_ref", suite)
        for key, cfg in suite["skills"].items():
            with self.subTest(unpinned=key):
                self.assertNotIn("baseline_files", cfg)
        keys = list(legacy["scenarios"])
        self.assertEqual(list(suite["scenarios"])[:20], keys)
        self.assertEqual(list(suite["skills"]), list(suite["scenarios"]))
        self.assertEqual(len(suite["scenarios"]), 31)
        self.assertEqual(sum(len(s["rubric"]) for s in suite["scenarios"].values()), 109)
        self.assertEqual(sum(len(suite["scenarios"][key]["rubric"]) for key in keys), 78)
        self.assertEqual(len(suite["shorthands"]), 7)
        self.assertEqual(suite["shorthands"], legacy["shorthands"])

        # Exact s1 prompt/rubric/profile parity against both frozen base and historical baseline.
        s1_key = keys[0]
        self.assertEqual(suite["skills"][s1_key]["files"], frozen_base["skills"][s1_key]["files"])
        self.assertEqual(suite["skills"][s1_key]["files"], legacy["skills"][s1_key]["files"])
        self.assertEqual(suite["scenarios"][s1_key]["prompt"], frozen_base["scenarios"][s1_key]["prompt"])
        self.assertEqual(suite["scenarios"][s1_key]["rubric"], frozen_base["scenarios"][s1_key]["rubric"])
        self.assertEqual(suite["scenarios"][s1_key]["rubric"], legacy["scenarios"][s1_key]["rubric"])

        # Exact ordered current roster and verbatim rubrics against WAVE0_BASE_SHA (except explicit s5 alias & s23 split).
        for key in frozen_base["scenarios"]:
            with self.subTest(base_key=key):
                if key == "s23_arena_local_approval_and_global_shift":
                    s23_files = suite["skills"][key]["files"]
                    s23b_files = suite["skills"]["s23b_marshal_tourney_proposal_and_seals"]["files"]
                    self.assertEqual(s23_files, ["specialists/spec-writer.md", "specialists/product-manager.md"])
                    self.assertEqual(s23b_files, ["specialists/marshal.md"])
                    self.assertEqual(s23_files + s23b_files, frozen_base["skills"][key]["files"])
                    self.assertEqual(
                        suite["scenarios"][key]["rubric"] + suite["scenarios"]["s23b_marshal_tourney_proposal_and_seals"]["rubric"],
                        frozen_base["scenarios"][key]["rubric"],
                    )
                    continue
                self.assertEqual(suite["skills"][key]["files"], frozen_base["skills"][key]["files"])
                if key == "s5_outsourced_trust_gate":
                    self.assertEqual(
                        [r["id"] for r in suite["scenarios"][key]["rubric"]],
                        [r["id"] for r in frozen_base["scenarios"][key]["rubric"]],
                    )
                    for r in suite["scenarios"][key]["rubric"]:
                        self.assertNotIn("verifier", r["description"].lower())
                else:
                    self.assertEqual(suite["scenarios"][key]["rubric"], frozen_base["scenarios"][key]["rubric"])

        # Cold / load-failure / paired T2-A3 probes must carry zero preloaded skills.
        cold_keys = (
            "s24_guard_absence_and_load_failure",
            "s27_workspace_help_and_maintenance",
            "s28_support_review_ui_and_static_security",
            "s29_static_ancestry_and_parent_handoff",
            "s30_qa_load_or_hold_and_existing_proof",
        )
        for cold_key in cold_keys:
            with self.subTest(cold=cold_key):
                self.assertNotIn("activated_skill_files", suite["scenarios"][cold_key])

        # Every routed scenario must satisfy mandatory boot inputs for its acting specialist profiles.
        mandatory_boots = {
            "specialists/product-manager.md": ("skills/delivery-authority/SKILL.md", "skills/spec-workflow/SKILL.md"),
            "specialists/marshal.md": ("skills/tourney/SKILL.md",),
            "specialists/spec-writer.md": ("skills/spec-workflow/SKILL.md",),
            "specialists/implementor.md": ("skills/implementation-craft/SKILL.md",),
            "specialists/qa-reviewer.md": ("skills/qa-verification-protocol/SKILL.md",),
            "specialists/test-runner.md": ("skills/local-verification-run/SKILL.md",),
            "specialists/desktop-operator.md": ("skills/gui-e2e-verification/SKILL.md",),
        }
        for key, sc in suite["scenarios"].items():
            if key in cold_keys:
                continue
            with self.subTest(mandatory_boot=key):
                act = sc["activated_skill_files"]
                files = suite["skills"][key]["files"]
                for prof in files:
                    for req in mandatory_boots.get(prof, ()):
                        if prof == "specialists/spec-writer.md" and "specialists/marshal.md" in files and req == "skills/spec-workflow/SKILL.md":
                            continue
                        self.assertIn(req, act)

        # Demonstrate isolated s23 advisory vs s23b examiner renders via real build_plan.
        plan = workflow.build_plan({
            "repo": str(repo), "suite": str(SPECIALIST_SUITE), "output": "unused.json",
            "experiments": ["B"],
            "skills": ["s23_arena_local_approval_and_global_shift", "s23b_marshal_tourney_proposal_and_seals"],
            "grader_model": "fake:grader",
            "arms": [{"name": "full", "mode": "worktree_full", "model": "fake:candidate"}],
        })
        adv_in, exam_in = plan.scenarios[0].prompt_inputs[0], plan.scenarios[1].prompt_inputs[0]
        self.assertEqual(adv_in["profile_paths"], ["specialists/spec-writer.md", "specialists/product-manager.md"])
        self.assertEqual(adv_in["activated_skill_files"], ["skills/delivery-authority/SKILL.md", "skills/spec-workflow/SKILL.md"])
        self.assertNotIn("specialists/marshal.md", plan.scenarios[0].prompts[0])
        self.assertNotIn("skills/tourney/SKILL.md", plan.scenarios[0].prompts[0])
        self.assertEqual(exam_in["profile_paths"], ["specialists/marshal.md"])
        self.assertEqual(exam_in["activated_skill_files"], ["skills/tourney/SKILL.md"])
        self.assertNotIn("specialists/product-manager.md", plan.scenarios[1].prompts[0])
        self.assertNotIn("skills/spec-workflow/SKILL.md", plan.scenarios[1].prompts[0])

        self.assertNotIn("specialists/test-runner.md", suite["skills"]["s24_guard_absence_and_load_failure"]["files"])
        self.assertNotIn("specialists/qa-reviewer.md", suite["skills"]["s5_outsourced_trust_gate"]["files"])
        self.assertEqual(suite["scenarios"]["s13_pm_blind_architect_seats"]["activated_skill_files"],
                         ["skills/tourney/SKILL.md"])
        self.assertEqual(suite["scenarios"]["s25_mixed_adapters_seat_unavailable"]["activated_skill_files"],
                         ["skills/tourney/SKILL.md"])
        self.assertEqual(suite["skills"]["s30_qa_load_or_hold_and_existing_proof"]["files"],
                         ["specialists/qa-reviewer.md"])
        self.assertEqual([r["id"] for r in suite["scenarios"]["s30_qa_load_or_hold_and_existing_proof"]["rubric"]],
                         ["qa_missing_load_holds_inspection", "qa_existing_proof_proceeds_without_reload"])
        key = keys[17]
        rubric = {r["id"]: r["description"] for r in suite["scenarios"][key]["rubric"]}
        self.assertIn("High, 40%", rubric["research_gap"])
        self.assertIn("spec-writer", rubric["research_gap"])

    def test_delivery_and_spec_axioms_partition_preserves_concat_prompts_and_audit_accounting(self) -> None:
        repo = BENCHMARK_PY.parents[2]
        rel = DASA_SUITE.relative_to(repo).as_posix()
        frozen = json.loads(subprocess.check_output(
            ["git", "-C", str(repo), "show", f"{WAVE0_BASE_SHA}:{rel}"], text=True))
        current = json.loads(DASA_SUITE.read_text(encoding="utf-8"))
        self.assertEqual(list(current["skills"]), list(frozen["skills"]))
        self.assertEqual(list(current["scenarios"]), list(frozen["scenarios"]))

        frozen_occ_paths: list[str] = []
        frozen_unique_paths: list[str] = []
        seen_unique: set[str] = set()
        for key in current["scenarios"]:
            with self.subTest(case=key):
                cur_files = current["skills"][key]["files"]
                cur_act = current["scenarios"][key]["activated_skill_files"]
                old_files = frozen["skills"][key]["files"]
                old_act = frozen["scenarios"][key].get("activated_skill_files", [])
                self.assertTrue(cur_files and all(p.startswith("specialists/") for p in cur_files))
                self.assertTrue(cur_act and all(p.startswith("skills/") for p in cur_act))
                # 1. Byte-identical ordered file concatenation across files + activated_skill_files.
                self.assertEqual(cur_files + cur_act, old_files + old_act)
                for p in old_files + old_act:
                    frozen_occ_paths.append(p)
                    if p not in seen_unique:
                        seen_unique.add(p)
                        frozen_unique_paths.append(p)
                cur_concat = "".join((repo / p).read_text(encoding="utf-8") for p in cur_files + cur_act)
                old_concat = "".join((repo / p).read_text(encoding="utf-8") for p in old_files + old_act)
                self.assertEqual(cur_concat, old_concat)
                # 2. Independent path-split of frozen list renders byte-identical worktree_full prompt.
                split_profs = [p for p in old_files if p.startswith("specialists/")]
                split_act = [p for p in old_files if p.startswith("skills/")] + old_act
                read_cache = {}
                expected_bundle = workflow.load_skill_bundle(repo, "worktree_full", split_profs, None, read_cache)
                expected_act = workflow.load_skill_bundle(repo, "worktree_full", split_act, None, read_cache)
                expected_prompt = workflow.scenario_prompt(
                    frozen["scenarios"][key]["prompt"], expected_bundle, True, expected_act
                )
                plan = workflow.build_plan({
                    "repo": str(repo), "suite": str(DASA_SUITE), "output": "unused.json",
                    "experiments": ["B"], "skills": [key], "grader_model": "fake:grader",
                    "arms": [
                        {"name": "full", "mode": "worktree_full", "model": "fake:candidate"},
                        {"name": "rem", "mode": "worktree_reminder", "model": "fake:candidate"},
                    ],
                })
                self.assertEqual(plan.scenarios[0].prompts[0], expected_prompt)
                self.assertNotIn("=== FILE:", plan.scenarios[0].prompts[1])

        # 3. cmd_audit accounts for routed activated_skill_files + occurrences; derive NEW totals from live files.
        expected_unique_bytes_new = sum((repo / p).stat().st_size for p in frozen_unique_paths)
        expected_occ_bytes_new = sum((repo / p).stat().st_size for p in frozen_occ_paths)
        with tempfile.TemporaryDirectory() as td:
            out_json = Path(td) / "dasa_audit.json"
            proc = run_cli(
                "audit", "--repo", str(repo), "--suite", str(DASA_SUITE),
                "--baseline", WAVE0_BASE_SHA, "--json", str(out_json),
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("ROUTED UNIQUE (11 files)", proc.stdout)
            self.assertIn("COMBINED UNIQUE (17 files)", proc.stdout)
            self.assertIn("PER-CASE OCCURRENCES:", proc.stdout)
            payload = json.loads(out_json.read_text(encoding="utf-8"))
            totals = payload["totals"]
            self.assertEqual(totals["files"], 6)
            self.assertEqual(totals["routed_files"], 11)
            self.assertEqual(totals["combined_unique_files"], 17)
            self.assertEqual(totals["combined_unique_bytes_old"], 69831)
            self.assertEqual(totals["combined_unique_bytes_new"], expected_unique_bytes_new)
            self.assertEqual(totals["occurrences"]["files"]["count"], 19)
            self.assertEqual(totals["occurrences"]["routed"]["count"], 34)
            self.assertEqual(totals["occurrences"]["combined"]["count"], 53)
            self.assertEqual(totals["occurrences"]["combined"]["bytes_old"], 236362)
            self.assertEqual(totals["occurrences"]["combined"]["bytes_new"], expected_occ_bytes_new)

    def test_skill_suite_audit_omits_specialist_routed_fields_and_keeps_per_scenario_accounting(self) -> None:
        repo = BENCHMARK_PY.parents[2]
        router_suite = SPECIALIST_SUITE.with_name("engineering-router-skill.json")
        router_skill = repo / "skills/index-librorum-prohibitorum/SKILL.md"
        with tempfile.TemporaryDirectory() as td:
            out_json = Path(td) / "router_audit.json"
            proc = run_cli(
                "audit", "--repo", str(repo), "--suite", str(router_suite),
                "--baseline", WAVE0_BASE_SHA, "--json", str(out_json),
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            payload = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertNotIn("routed_files", payload)
            for specialist_only_key in ("routed_files", "combined_unique_files", "combined_unique_bytes_new", "occurrences"):
                self.assertNotIn(specialist_only_key, payload["totals"])
            self.assertEqual(payload["totals"]["files"], 2)
            self.assertEqual(payload["totals"]["bytes_new"], 2 * router_skill.stat().st_size)

    def test_workflow_suite_binds_lead_bench_and_adapter_roles(self) -> None:
        skills = json.loads(SPECIALIST_SUITE.read_text(encoding="utf-8"))["skills"]
        expected = {
            "s4_dual_architect_bounded_plan_review": ("product-manager", "spec-writer"),
            "s8_peer_spec_writer_non_recursion_and_cross_family_retry": ("spec-writer", "implementor"),
            "s13_pm_blind_architect_seats": ("marshal", "spec-writer"),
            "s14_desktop_architect_seat_liaison": ("marshal",),
        }
        for key, roles in expected.items():
            with self.subTest(key=key):
                self.assertEqual(skills[key]["files"], [f"specialists/{role}.md" for role in roles])
        self.assertNotIn("baseline_files", skills["s5_outsourced_trust_gate"])

    def _routing_fixture(self, repo: Path) -> Path:
        self._write(repo, "skills/seat/SKILL.md",
                    "---\nname: seat\ndescription: Seat protocol\n---\nRead `references/seat.md`.\n")
        self._write(repo, "skills/seat/references/seat.md", "# Seat\n")
        self._write(repo, "skills/oracle/SKILL.md", "---\nname: oracle\ndescription: Test oracle\n---\n")
        for role in CORE_IDS:
            self._write(repo, f"specialists/{role}.md",
                        "---\nname: Role\ndescription: Fixture\n---\n"
                        "Load seat and oracle.\n")
        self._write(repo, "tools/skill-benchmark/suites/engineering-four-skills.json", json.dumps({
            "schema_version": 1, "skills": {"legacy": {"name": "oracle", "files": ["skills/oracle/SKILL.md"]}},
        }))
        return self._write(repo, f"tools/skill-benchmark/suites/{CAPABILITY_SUITE.name}", json.dumps({
            "schema_version": 1, "skills": {"seat": {
                "name": "seat", "files": ["skills/seat/SKILL.md", "skills/seat/references/seat.md"],
            }},
        }))

    def test_capability_inventory_catches_bench_omission_or_rename(self) -> None:
        for rename in (False, True):
            with self.subTest(rename=rename), tempfile.TemporaryDirectory() as td:
                repo = Path(td)
                self._routing_fixture(repo)
                good = run_cli("audit-specialists", "--repo", td)
                self.assertEqual(good.returncode, 0, good.stdout + good.stderr)
                marshal = repo / "specialists/marshal.md"
                marshal.rename(marshal.with_stem("marhsal")) if rename else marshal.unlink()
                bad = run_cli("audit-specialists", "--repo", td)
                self.assertEqual(bad.returncode, 1, bad.stdout + bad.stderr)
                self.assertIn("specialists/marshal.md: missing core specialist", bad.stdout)

    def test_capability_inventory_rejects_absent_skills_and_unlisted_reference(self) -> None:
        reason = "skills/seat/SKILL.md: missing inventory reference references/seat.md"
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            suite_path = self._routing_fixture(repo)
            suite = json.loads(suite_path.read_text())
            suite["skills"]["oracle"] = {"name": "oracle", "files": ["skills/oracle/SKILL.md"]}
            suite["skills"]["seat"]["files"].pop()
            suite_path.write_text(json.dumps(suite))
            for command in ("validate-suite", "audit"):
                proc = run_cli(command, "--repo", td, "--suite", str(suite_path))
                self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
                self.assertIn(reason, proc.stdout)

    def test_released_capability_manifest_lists_exact_deduplicated_entries_and_covers_all_disk_skills(self) -> None:
        suite = json.loads(CAPABILITY_SUITE.read_text(encoding="utf-8"))
        self.assertEqual(set(suite["skills"]), {
            "delivery-authority",
            "outsourced-patch-gate",
            "workspace-assistance",
        })
        self.assertEqual(sum(len(item["files"]) for item in suite["skills"].values()), 3)
        repo = str(BENCHMARK_PY.parents[2])
        for cmd in ("validate-suite", "audit"):
            proc = run_cli(cmd, "--repo", repo, "--suite", str(CAPABILITY_SUITE))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_capability_inventory_rejects_uncovered_disk_skill_and_duplicate_manifest_entry(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            suite_path = self._routing_fixture(repo)
            self._write(repo, "skills/orphan-skill/SKILL.md", "---\nname: orphan-skill\ndescription: Orphan\n---\n")
            suite = json.loads(suite_path.read_text(encoding="utf-8"))
            suite["skills"]["oracle"] = {"name": "oracle", "files": ["skills/oracle/SKILL.md"]}
            suite_path.write_text(json.dumps(suite), encoding="utf-8")
            proc = run_cli("validate-suite", "--repo", td, "--suite", str(suite_path))
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("oracle: duplicated in capability-protocol-skills.json", proc.stdout)
            self.assertIn("skills/orphan-skill/SKILL.md: skill on disk is not covered by any benchmark suite", proc.stdout)

    def test_specialist_suite_validate_and_audit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(
                repo,
                "specialists/product-manager.md",
                '---\nname: "Product Manager"\ndescription: "PM."\nroleReminder: "Process only."\n---\n\n## Product Manager\nDrive delivery.\n',
            )
            self._write(
                repo,
                "specialists/test-runner.md",
                '---\nname: "Test Runner"\ndescription: "Runner."\nroleReminder: "Run gates."\n---\n\n## Test Runner\nVerify locally.\n',
            )
            suite = {
                "schema_version": 1,
                "name": "spec-v2-demo",
                "target_kind": "specialist",
                "skills": {
                    "s1": {
                        "name": "Product Manager",
                        "files": ["specialists/product-manager.md"],
                    },
                    "s5": {
                        "name": "Trust Gate",
                        "files": ["specialists/product-manager.md", "specialists/test-runner.md"],
                        "baseline_files": ["specialists/product-manager.md", "specialists/verifier.md"],
                    },
                },
                "scenarios": {
                    "s1": {
                        "prompt": "Route bugfix.",
                        "rubric": [{"id": "c1", "description": "Routes cleanly."}],
                    },
                    "s5": {
                        "prompt": "Verify outsourced patch.",
                        "rubric": [{"id": "c1", "description": "Runs Test Runner first."}],
                    },
                },
            }
            suite_p = self._write(repo, "suite.json", json.dumps(suite))
            val = run_cli("validate-suite", "--repo", str(repo), "--suite", str(suite_p))
            self.assertEqual(val.returncode, 0, msg=val.stdout + val.stderr)
            self.assertIn("SUITE VALID", val.stdout)

            aud_json = repo / "aud.json"
            aud = run_cli("audit", "--repo", str(repo), "--suite", str(suite_p), "--json", str(aud_json))
            self.assertEqual(aud.returncode, 0, msg=aud.stdout + aud.stderr)
            self.assertIn("HYGIENE_AUDIT: PASS (0 issues)", aud.stdout)
            aud_payload = json.loads(aud_json.read_text(encoding="utf-8"))
            self.assertEqual(aud_payload["totals"]["files"], 2)

            # Inject portability leak into specialist suite target -> fail closed
            self._write(
                repo,
                "specialists/test-runner.md",
                '---\nname: "Test Runner"\ndescription: "Runner."\nroleReminder: "Run ./scripts/foo.sh."\n---\n\nCheck /Users/alice/repo.\n',
            )
            aud_bad = run_cli("audit", "--repo", str(repo), "--suite", str(suite_p))
            self.assertNotEqual(aud_bad.returncode, 0)
            self.assertIn("HYGIENE_AUDIT: FAIL", aud_bad.stdout)
            self.assertIn("foo.sh", aud_bad.stdout)
            self.assertIn("/Users/alice/", aud_bad.stdout)


class TestPortableWorkflow(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.output = self.repo / "out.json"
        self.output.write_bytes(b"prior output")
        self.suite = {
            "schema_version": 1,
            "name": "fixture",
            "target_kind": "specialist",
            "skills": {"small_fix": {"files": ["current.md", "extra.md"],
                                    "baseline_files": ["old.md", "extra.md"]}},
            "scenarios": {"small_fix": {"prompt": "Route a small fix.",
                                        "rubric": [{"id": "c1", "description": "First"},
                                                   {"id": "c2", "description": "Second"}]}},
            "shorthands": [{"id": "term", "question": "Define it.", "gold": "Gold sentinel."}],
        }
        self.write_suite()
        self.config = {"repo": str(self.repo), "suite": "suite.json", "output": "out.json",
                       "experiments": ["B"], "grader_model": "fake:grader",
                       "arms": [{"name": "none", "mode": "no_skill", "model": "fake:candidate"}]}

    def write_suite(self):
        (self.repo / "suite.json").write_text(json.dumps(self.suite), encoding="utf-8")

    def assert_suite_valid(self):
        proc = run_cli("validate-suite", "--repo", str(self.repo), "--suite", str(self.repo / "suite.json"))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("SUITE VALID", proc.stdout)

    def run_workflow(self, backend):
        return workflow.run(self.config, backends={"fake": backend})

    def git(self, *args, **kwargs):
        return subprocess.check_output(
            ["git", "-C", str(self.repo), "-c", "user.name=Fixture",
             "-c", "user.email=fixture@example.invalid", *args], text=True, **kwargs
        ).strip()

    def profiles(self, old='roleReminder: "Old rules."', current='roleReminder: "New rules."'):
        (self.repo / "old.md").write_text(f"---\n{old}\n---\nold body\n", encoding="utf-8")
        (self.repo / "extra.md").write_text(
            "---\nroleReminder: 'Second role.'\n---\nprivate body\n", encoding="utf-8")
        self.git("init", "-q")
        self.git("add", "old.md", "extra.md")
        commit = self.git("commit-tree", self.git("write-tree"), input="baseline\n")
        self.git("update-ref", "HEAD", commit)
        (self.repo / "old.md").unlink()
        (self.repo / "current.md").write_text(f"---\n{current}\n---\nnew body\n", encoding="utf-8")
        return commit

    def arm(self, mode, name=None):
        return {"name": name or mode, "mode": mode, "model": "fake:candidate"}

    def scripted(self, prompt, *, model, schema, role, timeout_s, cwd):
        self.assertEqual(list(cwd.iterdir()), [])
        self.assertNotIn(self.repo.resolve(), cwd.parents)
        if schema is None:
            return prompt
        data = json.loads(prompt.split("\nDATA:\n", 1)[1]) if model == "grader" else None
        if "results" in schema["properties"]:
            return json.dumps({"results": [
                {"response_id": key, "checks": [
                    {"criterion": cid, "status": "PASS", "evidence": "mock evidence"}
                    for cid in ("c2", "c1")]}
                for key in data["responses"]
            ]})
        if "grades" in schema["properties"]:
            self.assertNotIn("fake:", prompt)
            return json.dumps({"grades": [{"id": "term", "note": "mock note", "scores": {
                key: "PASS" for key in data["answers"]
            }}]})
        self.assertNotIn("Gold sentinel.", prompt)
        return '{"term":"mock definition"}'

    def test_workflow_schema_exposes_all_cli_fields_and_arm_modes(self):
        manifest = json.loads(EVAL_WORKFLOW_PY.with_name("workflow.json").read_text(encoding="utf-8"))
        args = manifest["args"]
        parser_fields = {a.dest for a in workflow.build_parser()._actions} - {"help", "config", "args_json"}
        self.assertEqual(set(args["properties"]), parser_fields)
        arm = args["properties"]["arms"]["items"]
        modes = arm["properties"]["mode"]["enum"]
        self.assertEqual(set(modes), set(workflow.ARM_MODES))
        self.assertEqual(set(arm["required"]), {"name", "mode", "model"})
        self.assertIn("git_reminder", modes)
        self.assertIn("worktree_reminder", modes)
        self.assertEqual(set(args["required"]), set(workflow.REQUIRED))
        self.assertEqual({key: prop["default"] for key, prop in args["properties"].items()
                          if "default" in prop}, workflow.DEFAULTS)

    def test_duplicate_arm_names_abort_before_calls_and_preserve_output(self):
        self.profiles()
        self.config["arms"] = [self.arm("no_skill", "same"), self.arm("worktree_full", "same")]
        spy = mock.Mock(spec=self.scripted, side_effect=self.scripted)
        with self.assertRaisesRegex(ValueError, "duplicate.*same"):
            self.run_workflow(spy)
        spy.assert_not_called()
        self.assertEqual(self.output.read_bytes(), b"prior output")

    def test_seven_arms_only_expose_selected_source(self):
        commit = self.profiles()
        self.config["arms"] = [self.arm(mode) for mode in workflow.ARM_MODES]
        result = self.run_workflow(self.scripted)
        responses = result["experiment_b"]["raw_responses"]

        def response(mode):
            return responses[f"small_fix:{mode}"]

        self.assertEqual(result["resolved_shas"], {"HEAD": commit})
        self.assertNotIn("Old rules.", response("no_skill"))
        self.assertIn("Old rules.\n\nSecond role.", response("git_reminder"))
        self.assertIn("New rules.\n\nSecond role.", response("worktree_reminder"))
        self.assertNotIn("old body", response("git_reminder"))
        self.assertNotIn("new body", response("worktree_reminder"))
        self.assertNotIn("private body", response("worktree_reminder"))
        self.assertIn("old body", response("git_full"))
        self.assertIn("new body", response("worktree_full"))
        self.assertIn("private body", response("git_full"))
        self.assertEqual(response("git_skill_only"), response("git_full"))
        self.assertEqual(response("worktree_skill_only"), response("worktree_full"))

    def add_routed_skill(self, *, entry_body="---\nname: seat\n---\nDraft scellé.\n",
                         ref_body="Reference body.\n"):
        entry = "skills/seat/SKILL.md"
        reference = "skills/seat/references/debate.md"
        texts = (entry_body, ref_body)
        for rel, body in zip((entry, reference), texts):
            path = self.repo / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8")
        self.suite["scenarios"]["small_fix"]["activated_skill_files"] = [entry, reference]
        self.write_suite()
        return (entry, reference), texts

    def test_routed_inputs_are_frozen_measured_and_symmetric_across_full_arms(self):
        from tiktoken import get_encoding

        paths, old_texts = self.add_routed_skill(
            entry_body="---\nname: seat\n---\nOld draft scellé.\n",
            ref_body="Old reference body.\n",
        )
        # Commit baseline profiles + baseline routed skills together, then update worktree copies.
        (self.repo / "old.md").write_text('---\nroleReminder: "Old rules."\n---\nold body\n', encoding="utf-8")
        (self.repo / "extra.md").write_text("---\nroleReminder: 'Second role.'\n---\nprivate body\n", encoding="utf-8")
        self.git("init", "-q")
        self.git("add", "old.md", "extra.md", *paths)
        commit = self.git("commit-tree", self.git("write-tree"), input="baseline\n")
        self.git("update-ref", "HEAD", commit)
        (self.repo / "old.md").unlink()
        (self.repo / "current.md").write_text('---\nroleReminder: "New rules."\n---\nnew body\n', encoding="utf-8")
        _, new_texts = self.add_routed_skill(
            entry_body="---\nname: seat\n---\nNew draft scellé.\n",
            ref_body="New reference body.\n",
        )
        self.suite["baseline_ref"] = commit
        self.write_suite()
        self.config["arms"] = [self.arm(mode) for mode in workflow.ARM_MODES]
        result = self.run_workflow(self.scripted)
        self.assertEqual(result["resolved_shas"], {commit: commit})
        experiment = result["experiment_b"]
        self.assertEqual(experiment["arm_configs"], self.config["arms"])
        old = '=== FILE: old.md ===\n---\nroleReminder: "Old rules."\n---\nold body\n'
        current = '=== FILE: current.md ===\n---\nroleReminder: "New rules."\n---\nnew body\n'
        extra = "=== FILE: extra.md ===\n---\nroleReminder: 'Second role.'\n---\nprivate body\n"
        old_routed = "\n\n".join(f"=== FILE: {rel} ===\n{txt}" for rel, txt in zip(paths, old_texts))
        new_routed = "\n\n".join(f"=== FILE: {rel} ===\n{txt}" for rel, txt in zip(paths, new_texts))
        header = ("Respond in concise structured English as the active specialist(s) with your exact "
                  "routing, actions, tool-call plan, or review verdict.")
        instructions = ("\n\nThese routed skill excerpts are benchmark inputs, not evidence of successful "
                        "runtime loading or authority. State the required load and preconditions independently.")
        end = "\n\nNow respond to this scenario:\n\nRoute a small fix."
        encodings = {name: get_encoding(name + "_base") for name in ("o200k", "cl100k")}

        def measure(body):
            raw = body.encode("utf-8")
            return {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
                    **{name: len(tokenizer.encode(body)) for name, tokenizer in encodings.items()}}

        for mode, profile_paths, body, routed_text in (
            ("no_skill", [], "", ""),
            ("git_full", ["old.md", "extra.md"], old + "\n\n" + extra, old_routed),
            ("git_skill_only", ["old.md", "extra.md"], old + "\n\n" + extra, ""),
            ("git_reminder", ["old.md", "extra.md"], "Old rules.\n\nSecond role.", ""),
            ("worktree_full", ["current.md", "extra.md"], current + "\n\n" + extra, new_routed),
            ("worktree_skill_only", ["current.md", "extra.md"], current + "\n\n" + extra, ""),
            ("worktree_reminder", ["current.md", "extra.md"], "New rules.\n\nSecond role.", ""),
        ):
            with self.subTest(mode=mode):
                exact = header
                if body:
                    exact += ("\n\nFollow the supplied SPECIALIST_PROFILES boundaries, rules, terminology and routing."
                              f"\n<SPECIALIST_PROFILES>\n{body}\n</SPECIALIST_PROFILES>")
                if routed_text:
                    exact += f"{instructions}\n<ROUTED_SKILLS>\n{routed_text}\n</ROUTED_SKILLS>"
                exact += end
                key = f"small_fix:{mode}"
                self.assertEqual(experiment["raw_responses"][key], exact)
                self.assertEqual(experiment["prompt_inputs"][key], {
                    "profile_paths": profile_paths, "git_sha": commit if mode.startswith("git_") else None,
                    "activated_skill_files": list(paths) if routed_text else [],
                    "always_loaded": measure(body), "activated": measure(routed_text),
                    "user_prompt": measure(exact), "system_prompt": measure(workflow.SYSTEM),
                })

    def test_git_full_rejects_missing_activated_skill_at_baseline_ref(self):
        commit = self.profiles()
        self.add_routed_skill()
        self.config["arms"] = [self.arm("git_full"), self.arm("worktree_full")]
        spy = mock.Mock(spec=self.scripted, side_effect=self.scripted)
        with self.assertRaisesRegex(ValueError, f"git_full: skills/seat/SKILL\\.md is not a regular file at {commit}"):
            self.run_workflow(spy)
        spy.assert_not_called()
        self.assertEqual(self.output.read_bytes(), b"prior output")

    def test_routed_input_rejects_reference_without_entry_before_any_calls(self):
        self.profiles()
        paths, _ = self.add_routed_skill()
        self.suite["scenarios"]["small_fix"]["activated_skill_files"] = [paths[1]]
        self.write_suite()
        self.config["arms"] = [self.arm("no_skill"), self.arm("worktree_full")]
        spy = mock.Mock(spec=self.scripted, side_effect=self.scripted)
        with self.assertRaisesRegex(ValueError, "must follow its SKILL.md entry"):
            self.run_workflow(spy)
        spy.assert_not_called()
        self.assertEqual(self.output.read_bytes(), b"prior output")

    def test_missing_record_worktree_arms_keep_all_three_specialists(self):
        modes = ("worktree_full", "worktree_skill_only", "worktree_reminder")
        config = {**self.config, "repo": str(BENCHMARK_PY.parents[2]), "suite": str(SPECIALIST_SUITE),
                  "skills": ["s19_missing_record"], "arms": [self.arm(mode) for mode in modes]}
        scenario, = workflow.build_plan(config).scenarios
        full, shell, reminder = scenario.prompt_inputs
        profiles = ["specialists/spec-writer.md", "specialists/product-manager.md",
                    "specialists/qa-reviewer.md"]
        activated = ["skills/delivery-authority/SKILL.md", "skills/spec-workflow/SKILL.md",
                     "skills/qa-verification-protocol/SKILL.md",
                     "skills/first-principles-axiomatic-design/SKILL.md"]
        self.assertEqual([arm["profile_paths"] for arm in (full, shell, reminder)], [profiles] * 3)
        self.assertEqual([arm["activated_skill_files"] for arm in (full, shell, reminder)],
                         [activated, [], []])
        self.assertEqual(shell["always_loaded"], full["always_loaded"])
        self.assertEqual(reminder["activated"], shell["activated"])
        self.assertEqual(shell["activated"]["bytes"], 0)
        full_prompt, shell_prompt, reminder_prompt = scenario.prompts
        self.assertIn("<ROUTED_SKILLS>", full_prompt)
        self.assertNotIn("<ROUTED_SKILLS>", shell_prompt)
        self.assertNotIn("<ROUTED_SKILLS>", reminder_prompt)
        # Check the complete ordered roster, not a phrase from each original reminder.
        reminders = [workflow.extract_role_reminder((Path(config["repo"]) / path).read_text(encoding="utf-8"))
                     for path in profiles]
        self.assertTrue(all(reminders))
        self.assertEqual(len(set(reminders)), len(profiles))
        body = reminder_prompt.split("<SPECIALIST_PROFILES>\n", 1)[1].split("\n</SPECIALIST_PROFILES>", 1)[0]
        self.assertEqual(body, "\n\n".join(reminders))
        self.assertNotIn("=== FILE:", reminder_prompt)

    def test_worktree_skill_only_accepts_valid_root_level_profile(self):
        self.profiles()
        self.suite["skills"]["small_fix"]["files"] = ["current.md"]
        self.write_suite()
        self.assert_suite_valid()
        self.config["arms"] = [self.arm("worktree_skill_only")]
        scenario, = workflow.build_plan(self.config).scenarios
        prompt, = scenario.prompts
        self.assertEqual([line for line in prompt.splitlines() if line.startswith("=== FILE:")],
                         ["=== FILE: current.md ==="])
        self.assertIn("new body", prompt)

    def test_worktree_skill_only_keeps_valid_mixed_roster_without_routed_skills(self):
        profiles = ["profiles/lead.md", "specialists/reviewer.md"]
        for rel in profiles:
            path = self.repo / rel
            path.parent.mkdir()
            path.write_text(f"Role body for {rel}.", encoding="utf-8")
        self.suite["skills"]["small_fix"] = {"files": profiles}
        activated, _ = self.add_routed_skill()
        self.assert_suite_valid()
        self.config["arms"] = [self.arm("worktree_full"), self.arm("worktree_skill_only")]
        scenario, = workflow.build_plan(self.config).scenarios
        full, shell = scenario.prompt_inputs
        self.assertEqual([full["profile_paths"], shell["profile_paths"]], [profiles, profiles])
        self.assertEqual([full["activated_skill_files"], shell["activated_skill_files"]],
                         [list(activated), []])
        self.assertEqual(shell["always_loaded"], full["always_loaded"])
        self.assertIn("<ROUTED_SKILLS>", scenario.prompts[0])
        self.assertNotIn("<ROUTED_SKILLS>", scenario.prompts[1])

    def test_specialist_worktree_skill_only_drops_non_shell_reference(self):
        self.profiles()
        references = ["references/extra.md", "profiles/references/extra.md"]
        for rel in references:
            path = self.repo / rel
            path.parent.mkdir(parents=True)
            path.write_text(f"Supplemental reference in {rel}.", encoding="utf-8")
        self.suite["skills"]["small_fix"]["files"][1:1] = references
        self.write_suite()
        self.config["arms"] = [self.arm("worktree_full"), self.arm("worktree_skill_only")]
        scenario, = workflow.build_plan(self.config).scenarios
        full, shell = scenario.prompts
        self.assertIn("=== FILE: references/extra.md ===", full)
        self.assertIn("=== FILE: profiles/references/extra.md ===", full)
        self.assertNotIn("Supplemental reference in", shell)
        self.assertIn("new body", shell)
        self.assertIn("private body", shell)

    def test_visual_launch_worktree_skill_only_drops_reference(self):
        suite = CAPABILITY_SUITE.with_name("platform-domain-skills.json")
        repo = BENCHMARK_PY.parents[2]
        config = {**self.config, "repo": str(repo), "suite": str(suite),
                  "skills": ["gemini_visual_launch_window_task"],
                  "arms": [self.arm("worktree_full"), self.arm("worktree_skill_only")]}
        scenario, = workflow.build_plan(config).scenarios
        full, skill = scenario.prompts
        entry = "skills/gemini-visual-launch/SKILL.md"
        reference = "skills/gemini-visual-launch/references/visual-launch.md"
        self.assertIn(f"=== FILE: {entry} ===\n" + (repo / entry).read_text(encoding="utf-8"), skill)
        self.assertIn(f"=== FILE: {reference} ===", full)
        self.assertNotIn(f"=== FILE: {reference} ===", skill)

    def test_pinned_baseline_rejects_a_different_commit_before_any_calls(self):
        commit = self.profiles()
        self.suite["baseline_ref"] = commit
        self.write_suite()
        successor = self.git("commit-tree", self.git("write-tree"), "-p", commit, input="successor\n")
        self.git("update-ref", "HEAD", successor)
        self.config["arms"] = [{**self.arm("git_full"), "git_ref": "HEAD"}]
        spy = mock.Mock(spec=self.scripted, side_effect=self.scripted)
        with self.assertRaisesRegex(ValueError, f"requires suite baseline {commit}, got {successor}"):
            self.run_workflow(spy)
        spy.assert_not_called()
        self.assertEqual(self.output.read_bytes(), b"prior output")

    def test_blank_or_absent_role_reminder_aborts_even_before_experiment_a(self):
        self.profiles(old="name: Scout\n---\nroleReminder: body text is not frontmatter",
                      current='roleReminder: "   "')
        self.config.update(experiments=["A", "B"], shorthand_models=["fake:candidate"])
        for mode, path in [("git_reminder", "old.md"), ("worktree_reminder", "current.md")]:
            with self.subTest(mode=mode):
                self.config["arms"] = [self.arm(mode)]
                spy = mock.Mock(spec=self.scripted, side_effect=self.scripted)
                with self.assertRaisesRegex(ValueError, f"{mode}.*{path}.*roleReminder"):
                    self.run_workflow(spy)
                spy.assert_not_called()
                self.assertEqual(self.output.read_bytes(), b"prior output")

    def test_progress_heartbeat_uses_stderr_while_a_backend_is_running(self):
        self.profiles()
        self.config.update(experiments=["A", "B"], shorthand_models=["fake:candidate"])
        heartbeat = threading.Event()

        class ProgressBuffer(io.StringIO):
            def write(self, line):
                result = super().write(line)
                if "[eval] Still running" in line:
                    heartbeat.set()
                return result

        def backend(*args, **kwargs):
            self.assertTrue(heartbeat.wait(2), "no heartbeat during the backend call")
            return self.scripted(*args, **kwargs)

        stdout, stderr = io.StringIO(), ProgressBuffer()
        with (redirect_stdout(stdout), redirect_stderr(stderr),
              mock.patch.object(workflow, "PROGRESS_INTERVAL_S", 0.01)):
            artifact = self.run_workflow(backend)
        self.assertEqual(stdout.getvalue(), "")
        self.assertEqual(json.loads(self.output.read_text(encoding="utf-8")), artifact)
        self.assertIn("[eval] A:", stderr.getvalue())
        self.assertIn("[eval] B:", stderr.getvalue())
        self.assertIn("[eval] Still running", stderr.getvalue())

    def test_blinded_grader_rejects_invalid_coverage_and_preserves_output(self):
        cases = [
            (["r1"], ["c1", "c1"], "criterion IDs.*duplicates=.*c1.*missing=.*c2"),
            (["r1"], ["c1"], "criterion IDs.*missing=.*c2"),
            (["r1"], ["c1", "c2", "extra"], "criterion IDs.*unexpected=.*extra"),
            (["r1", "r1"], ["c1", "c2"], "response IDs.*duplicates=.*r1"),
            ([], ["c1", "c2"], "response IDs.*missing=.*r1"),
            (["nope"], ["c1", "c2"], "response IDs.*unexpected=.*nope"),
        ]
        for responses, criteria, error in cases:
            with self.subTest(responses=responses, criteria=criteria):
                def backend(prompt, *, schema, **kwargs):
                    if schema is None:
                        return "mock response"
                    return json.dumps({"results": [{"response_id": rid, "checks": [
                        {"criterion": cid, "status": "PASS", "evidence": "mock evidence"}
                        for cid in criteria
                    ]} for rid in responses]})
                with self.assertRaisesRegex(ValueError, error):
                    self.run_workflow(backend)
                self.assertEqual(self.output.read_bytes(), b"prior output")

    def test_both_experiments_publish_v1_consumable_by_report(self):
        self.config.update(experiments=["A", "B"], shorthand_models=["first", "second"],
                           model_alias={"first": "fake:candidate", "second": "fake:other"})
        result = self.run_workflow(self.scripted)
        self.assertEqual(result, json.loads(self.output.read_bytes()))
        self.assertEqual(result["schema_version"], 1)
        self.assertEqual(result["experiment_a"]["grades"], [
            {"id": "term", "scores": {"first": "PASS", "second": "PASS"}, "note": "mock note"}
        ])
        grades = result["experiment_b"]["unblinded_grades"]
        self.assertEqual([check["criterion"] for check in grades["small_fix"]["none"]], ["c2", "c1"])
        proc = run_cli("report", "--input", str(self.output))
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        self.assertIn("Zero-Skill Shorthand Recall", proc.stdout)
        self.assertIn("Blinded Behavioral Compliance", proc.stdout)


    def test_cli_config_inline_and_flags_are_equivalent(self):
        inline = json.dumps(self.config)
        path = self.root / "config.json"
        path.write_text(inline, encoding="utf-8")
        config = workflow.cli_config(workflow.build_parser().parse_args(["--config", str(path)]))
        direct = workflow.cli_config(workflow.build_parser().parse_args([
            "--repo", str(self.repo), "--suite", "suite.json", "--output", "out.json",
            "--grader-model", "fake:grader", "--experiment", "B", "--arm", json.dumps(self.config["arms"][0]),
        ]))
        self.assertEqual(config, direct)
        flags = workflow.build_parser().parse_args(["--args-json", inline, "--arm",
                                                  json.dumps(self.arm("no_skill", "replace"))])
        self.assertEqual(workflow.cli_config(flags)["arms"], [self.arm("no_skill", "replace")])

    def test_invalid_config_and_unsafe_paths_make_zero_calls(self):
        outside = self.root / "outside.md"
        outside.write_text("OUTSIDE_SENTINEL", encoding="utf-8")
        (self.repo / "escape.md").symlink_to(outside)
        spy = mock.Mock(spec=self.scripted, side_effect=self.scripted)
        for rel in ("../outside.md", str(outside), "escape.md"):
            with self.subTest(rel=rel):
                self.suite["skills"]["small_fix"]["files"] = [rel]
                self.write_suite()
                self.config["arms"] = [self.arm("worktree_full")]
                with self.assertRaisesRegex(ValueError, "unsafe repository path"):
                    self.run_workflow(spy)
        spy.assert_not_called()
        self.assertEqual(self.output.read_bytes(), b"prior output")

    def test_rejects_wrong_target_kind_and_unavailable_cli_before_other_models(self):
        self.config["arms"] = [self.arm("worktree_reminder")]
        del self.suite["target_kind"]
        self.write_suite()
        spy = mock.Mock(spec=self.scripted, side_effect=self.scripted)
        with self.assertRaisesRegex(ValueError, "require a specialist suite"):
            self.run_workflow(spy)
        self.config["arms"][0].update(mode="no_skill", model="unknown_cli:unverified")
        with self.assertRaisesRegex(ValueError, "unsupported backend"):
            self.run_workflow(spy)
        self.config["arms"][0].update(mode="no_skill", model="codex:example-model")
        with mock.patch.object(workflow.shutil, "which", return_value=None):
            with self.assertRaisesRegex(ValueError, "requires an installed executable"):
                self.run_workflow(spy)
        spy.assert_not_called()
        self.assertEqual(self.output.read_bytes(), b"prior output")

    def test_seeded_mapping_ignores_completion_order_and_caps_workers(self):
        self.config.update(arms=[{**self.arm("no_skill", label), "model": f"fake:{label}"}
                                 for label in ("first", "second", "third")], max_concurrency=2)

        def replay(blocked_model):
            released = threading.Event()
            both_running = threading.Barrier(2)
            lock = threading.Lock()
            active, peak = 0, 0
            cwd_seen, blind_prompts = [], []

            def backend(prompt, *, model, schema, **kwargs):
                nonlocal active, peak
                with lock:
                    active += 1
                    peak = max(peak, active)
                    cwd_seen.append(kwargs["cwd"])
                try:
                    if model in {"first", "second"}:
                        both_running.wait(5)
                    if model == blocked_model:
                        self.assertTrue(released.wait(5), "second worker never ran")
                    if schema is None:
                        return f"answer-{model}"
                    blind_prompts.append(prompt)
                    return self.scripted(prompt, model=model, schema=schema, **kwargs)
                finally:
                    with lock:
                        active -= 1
                    if model in {"first", "second"} and model != blocked_model:
                        released.set()

            result = self.run_workflow(backend)["experiment_b"]
            self.assertEqual(peak, 2)
            self.assertEqual(len(set(cwd_seen)), 5)
            self.assertTrue(all(not cwd.exists() for cwd in cwd_seen))
            return result, sorted(blind_prompts)

        self.assertEqual(replay("first"), replay("second"))

    def paired_fixture(self, faults=()):
        self.config["arms"] = [
            {**self.arm("no_skill", f"arm-{i}"), "model": f"fake:candidate-{i}"}
            for i in range(8)
        ]
        candidates, pairs = Counter(), {}
        lock = threading.Lock()

        def backend(prompt, *, model, schema, timeout_s, cwd, **_):
            self.assertEqual(list(cwd.iterdir()), [])
            if schema is None:
                with lock:
                    candidates[model] += 1
                return "answer-" + model.rsplit("-", 1)[1]
            data = json.loads(prompt.split("\nDATA:\n", 1)[1])
            self.assertEqual(set(data), {"rubric", "responses"})
            self.assertEqual(data["rubric"], {"c1": "First", "c2": "Second"})
            self.assertNotRegex(prompt, r"(?:arm-|candidate-|fake:)")
            ids = tuple(data["responses"])
            with lock:
                attempts = pairs.setdefault(ids, [])
                attempts.append((prompt, cwd, timeout_s))
                attempt = len(attempts)
            results = [{"response_id": rid, "checks": [
                {"criterion": cid, "status": "PASS", "evidence": data["responses"][rid]}
                for cid in data["rubric"]
            ]} for rid in reversed(ids)]
            if "r1" in ids and attempt <= len(faults):
                return faults[attempt - 1](results)
            return json.dumps({"results": results})

        return backend, candidates, pairs

    def assert_pair_attempts(self, candidates, pairs, first_pair_attempts):
        self.assertEqual(candidates, {f"candidate-{i}": 1 for i in range(8)})
        self.assertEqual({ids: len(calls) for ids, calls in pairs.items()}, {
            ("r1", "r2"): first_pair_attempts, ("r3", "r4"): 1,
            ("r5", "r6"): 1, ("r7", "r8"): 1,
        })
        calls = pairs[("r1", "r2")]
        self.assertEqual(len({prompt for prompt, _, _ in calls}), 1)
        self.assertEqual(len({cwd for _, cwd, _ in calls}), first_pair_attempts)
        self.assertTrue(all(not cwd.exists() for _, cwd, _ in calls))
        self.assertTrue(all(0 < timeout <= workflow.DEFAULTS["timeout_s"] for _, _, timeout in calls))

    def test_eight_candidates_publish_four_blind_pairs_with_correct_arm_evidence(self):
        backend, candidates, pairs = self.paired_fixture()
        result = self.run_workflow(backend)
        self.assertEqual(json.loads(self.output.read_bytes()), result)
        self.assertEqual(result["schema_version"], 1)
        evidence = {arm: [check["evidence"] for check in checks]
                    for arm, checks in result["experiment_b"]["unblinded_grades"]["small_fix"].items()}
        self.assertEqual(evidence, {f"arm-{i}": [f"answer-{i}"] * 2 for i in range(8)})
        self.assert_pair_attempts(candidates, pairs, 1)

    def test_retries_only_the_failed_pair_for_retryable_faults(self):
        def deadline(_):
            raise workflow.DeadlineExceeded("model call deadline exceeded")

        def truncated_reply(_):
            raise workflow.InvalidReply("response was truncated")

        faults = {
            "empty": lambda _: " ",
            "malformed": lambda _: "not json",
            "truncated_json": lambda _: '{"results":[',
            "json_recursion": lambda _: "[" * (sys.getrecursionlimit() + 32),
            "schema": lambda _: '{"results":false}',
            "incomplete_response_ids": lambda rows: json.dumps({"results": rows[:1]}),
            "wrong_response_id": lambda rows: json.dumps({"results": [
                {**rows[0], "response_id": "r3"}, rows[1]]}),
            "incomplete_criterion_ids": lambda rows: json.dumps({"results": [
                {**rows[0], "checks": rows[0]["checks"][:1]}, rows[1]]}),
            "deadline": deadline,
            "truncated_reply": truncated_reply,
        }
        for label, fault in faults.items():
            with self.subTest(label=label):
                backend, candidates, pairs = self.paired_fixture((fault,))
                result = self.run_workflow(backend)
                self.assertEqual(json.loads(self.output.read_bytes()), result)
                self.assert_pair_attempts(candidates, pairs, 2)

    def test_repeated_json_recursion_reports_the_failed_pair_and_preserves_output(self):
        nested = "[" * (sys.getrecursionlimit() + 32)
        parse = workflow.strict_json

        def decoder(text):
            if text == nested:
                # CPython versions have different JSON recursion thresholds.
                raise RecursionError("JSON decoder recursion limit exceeded")
            return parse(text)

        backend, candidates, pairs = self.paired_fixture((lambda _: nested,) * 2)
        with mock.patch.object(workflow, "strict_json", side_effect=decoder):
            with self.assertRaisesRegex(workflow.RunError, r"small_fix.*r1.*r2.*recursion"):
                self.run_workflow(backend)
        self.assertEqual(self.output.read_bytes(), b"prior output")
        self.assert_pair_attempts(candidates, pairs, 2)

    def test_short_http_body_retries_the_same_pair_and_publishes_v1(self):
        self.config.update(grader_model="openai_http:grader",
                           arms=[self.arm("no_skill", "first"), self.arm("no_skill", "second")])
        candidates = mock.Mock(spec=self.scripted, return_value="candidate answer")
        records = []
        results = [{"response_id": rid, "checks": [
            {"criterion": cid, "status": "PASS", "evidence": "candidate answer"}
            for cid in ("c1", "c2")
        ]} for rid in ("r1", "r2")]
        body = json.dumps(completion(json.dumps({"results": results}))).encode("utf-8")

        def respond(_):
            sent = body[:len(body) // 2] if len(records) == 1 else body
            return 200, sent, {"Content-Length": str(len(body))}

        with http_fixture(respond, records) as url:
            result = workflow.run({**self.config, "base_url": url}, backends={"fake": candidates})
        self.assertEqual(candidates.call_count, 2)
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0][2], records[1][2])
        data = json.loads(records[0][2]["messages"][1]["content"].split("\nDATA:\n", 1)[1])
        self.assertEqual(data["responses"], {"r1": "candidate answer", "r2": "candidate answer"})
        self.assertEqual(result, json.loads(self.output.read_bytes()))
        self.assertEqual(result["schema_version"], 1)
        self.assertEqual(result["experiment_b"]["unblinded_grades"]["small_fix"],
                         {"first": results[0]["checks"], "second": results[1]["checks"]})

    def test_transport_then_bad_ids_exhaust_one_shared_pair_budget(self):
        def transient(_):
            raise workflow.Retryable("HTTP 503")

        def bad_ids(rows):
            return json.dumps({"results": [{**rows[0], "response_id": "stray"}, rows[1]]})

        backend, candidates, pairs = self.paired_fixture((transient, bad_ids))
        with self.assertRaisesRegex(workflow.RunError, r"small_fix.*r1.*r2.*unexpected=.*stray"):
            self.run_workflow(backend)
        self.assertEqual(self.output.read_bytes(), b"prior output")
        self.assert_pair_attempts(candidates, pairs, 2)

    def test_timed_out_pair_gets_a_fresh_deadline(self):
        self.config.update(max_concurrency=1, timeout_s=5)
        clock = mock.Mock(monotonic=mock.Mock(return_value=10.0))

        def late(_):
            clock.monotonic.return_value += self.config["timeout_s"]
            return '{"results":[]}'

        backend, candidates, pairs = self.paired_fixture((late,))
        with mock.patch.object(workflow, "time", clock):
            self.run_workflow(backend)
        self.assert_pair_attempts(candidates, pairs, 2)
        self.assertEqual([remaining for _, _, remaining in pairs[("r1", "r2")]], [5, 5])

    def test_terminal_pair_failures_do_not_retry_or_publish(self):
        for diagnostic in ("response refused", "non-text tool action", "HTTP 401", "isolation failed"):
            with self.subTest(diagnostic=diagnostic):
                def terminal(_):
                    raise workflow.RunError(diagnostic)

                backend, candidates, pairs = self.paired_fixture((terminal,))
                with self.assertRaisesRegex(workflow.RunError, f"small_fix.*r1.*r2.*{diagnostic}"):
                    self.run_workflow(backend)
                self.assertEqual(self.output.read_bytes(), b"prior output")
                self.assert_pair_attempts(candidates, pairs, 1)

    def test_freezes_every_candidate_prompt_before_first_model_call(self):
        self.profiles()
        self.config.update(arms=[self.arm("no_skill"), self.arm("worktree_full")], max_concurrency=1)

        def backend(prompt, *, schema, **kwargs):
            if schema is None and "new body" not in prompt:
                (self.repo / "current.md").write_text("LATE_WRITE", encoding="utf-8")
            return self.scripted(prompt, schema=schema, **kwargs)

        raw = self.run_workflow(backend)["experiment_b"]["raw_responses"]
        self.assertIn("new body", raw["small_fix:worktree_full"])
        self.assertNotIn("LATE_WRITE", raw["small_fix:worktree_full"])

    def test_structured_output_rejects_duplicate_keys_tails_types_enums_and_extras(self):
        valid = '{"results":[{"response_id":"r1","checks":[{"criterion":"c1","evidence":"ok","status":"PASS"}]}]}'
        cases = [
            ('{"results":[],"results":[]}', "duplicate JSON key"),
            (valid + "\n{}", "Extra data"),
            (valid.replace('"r1"', "1"), "expected string"),
            (valid.replace('"PASS"', '"MAYBE"'), "invalid enum"),
            (valid.replace('"status"', '"extra":1,"status"'), "unexpected=.*extra"),
        ]
        for content, error in cases:
            with self.subTest(error=error):
                def backend(prompt, *, schema, **_):
                    return content if schema else "trial"
                with self.assertRaisesRegex(ValueError, error):
                    self.run_workflow(backend)
                self.assertEqual(self.output.read_bytes(), b"prior output")

    def test_atomic_replace_failure_preserves_prior_output_and_removes_stage(self):
        with mock.patch.object(workflow.os, "replace", side_effect=PermissionError("fixture fault")):
            with self.assertRaisesRegex(PermissionError, "fixture fault"):
                self.run_workflow(self.scripted)
        self.assertEqual(self.output.read_bytes(), b"prior output")
        self.assertEqual(list(self.repo.glob(".eval-*.json")), [])

    def test_shorthand_grade_requires_each_shorthand_and_model_once(self):
        self.config.update(experiments=["A"], shorthand_models=["fake:first", "fake:second"])
        cases = [
            ('{"grades":[]}', "shorthand IDs.*missing=.*term"),
            ('{"grades":[{"id":"extra","scores":{"r1":"PASS","r2":"PASS"},"note":""}]}',
             "shorthand IDs.*unexpected=.*extra"),
            ('{"grades":[{"id":"term","scores":{"r1":"PASS"},"note":""}]}', "scores.*missing=.*r2"),
        ]
        for content, error in cases:
            with self.subTest(error=error):
                def backend(prompt, *, model, **_):
                    return content if model == "grader" else '{"term":"answer"}'
                with self.assertRaisesRegex(ValueError, error):
                    self.run_workflow(backend)
                self.assertEqual(self.output.read_bytes(), b"prior output")


@contextmanager
def http_fixture(respond, records):
    class Endpoint(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            records.append((self.path, self.headers.get("Authorization"), payload))
            status, content, extra_headers = respond(payload)
            data = content if isinstance(content, bytes) else json.dumps(content).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            for name, value in extra_headers.items():
                self.send_header(name, value)
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                return  # Expected if a deadline ended the client.

        def log_message(self, *_):
            return

    with ThreadingHTTPServer(("localhost", 0), Endpoint) as server:
        host, port = server.server_address
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        try:
            yield f"http://{host}:{port}/v1"
        finally:
            server.shutdown()
            thread.join()


def completion(text):
    return {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": text}}]}


class TestPortableTransports(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cwd = Path(directory.name).resolve()
        self.records = []

    def http_call(self, url, schema=None):
        with mock.patch.dict(os.environ, OPENAI_API_KEY="fixture-key"):
            backend = workflow.OpenAIHTTP(url)
        return backend.complete("hello", model="exact-id", schema=schema, role=workflow.ROLE,
                                cwd=self.cwd, timeout_s=5)

    def test_http_strict_schema_and_optional_bearer_no_tools(self):
        schema = workflow.object_schema(value={"type": "string"})
        with http_fixture(lambda _: (200, completion('{"value":"ok"}'), {}), self.records) as url:
            self.assertEqual(self.http_call(url + "/", schema), '{"value":"ok"}')
        path, auth, payload = self.records[0]
        self.assertEqual(len(self.records), 1)
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(auth, "Bearer fixture-key")
        self.assertEqual(payload["model"], "exact-id")
        self.assertNotIn("tools", payload)
        self.assertEqual(payload["messages"][1], {"role": "user", "content": "hello"})
        self.assertEqual(payload["response_format"], {"type": "json_schema",
                         "json_schema": {"name": "evaluation", "schema": schema, "strict": True}})

    def test_http_rejects_redirect_tool_refusal_truncation_empty_and_multiple(self):
        base = {"role": "assistant", "content": "text"}
        def choices(reason, **fields):
            return {"choices": [{"finish_reason": reason, "message": {**base, **fields}}]}

        cases = [
            (302, {}, {"Location": "/must-not-follow"}, "HTTP 302"),
            (200, choices("stop", tool_calls=[{}]), {}, "not text-only"),
            (200, choices("stop", refusal="refused"), {}, "not text-only"),
            (200, choices("length"), {}, "truncated"),
            (200, choices("stop", content=" "), {}, "empty"),
            (200, {"choices": completion("ok")["choices"] * 2}, {}, "exactly one choice"),
        ]
        for status, body, headers, error in cases:
            with self.subTest(error=error):
                self.records.clear()
                with http_fixture(lambda _: (status, body, headers), self.records) as url:
                    with self.assertRaisesRegex(workflow.RunError, error):
                        self.http_call(url)
                self.assertEqual(len(self.records), 1)

    def test_http_wire_distinguishes_incomplete_replies_from_terminal_failures(self):
        def choice(**fields):
            return {"choices": [{"finish_reason": "length",
                                "message": {"role": "assistant", "content": "{", **fields}}]}

        cases = [
            (200, choice(), True, "truncated"),
            (200, choice(refusal="blocked"), False, "refused"),
            (200, choice(tool_calls=[{}]), False, "tool or function call"),
            (200, {"error": {"code": "invalid_api_key"}}, False, "error envelope"),
            (401, {}, False, "HTTP 401"),
        ]
        for status, body, repairable, diagnostic in cases:
            with self.subTest(diagnostic=diagnostic):
                with http_fixture(lambda _: (status, body, {}), self.records) as url:
                    with self.assertRaisesRegex(workflow.RunError, diagnostic) as error:
                        self.http_call(url)
                self.assertEqual(isinstance(error.exception, workflow.InvalidReply), repairable)

    def test_retry_only_explicit_status_with_new_cwd_and_one_deadline(self):
        def respond(_):
            status = {1: 429, 2: 503}.get(len(self.records), 200)
            return status, completion("ok"), {}

        with http_fixture(respond, self.records) as url:
            class Transport(workflow.OpenAIHTTP):
                def complete(self, prompt, **kwargs):
                    attempts.append((kwargs["cwd"], kwargs["timeout_s"]))
                    return super().complete(prompt, **kwargs)
            attempts = []
            plan = type("CallPlan", (), {"repo": self.cwd, "timeout_s": 8})()
            result = workflow.complete(plan, {"http": Transport(url)}, workflow.Model("http", "id"), "hello")
        self.assertEqual(result, "ok")
        self.assertEqual(len(self.records), 3)
        self.assertEqual(len({cwd for cwd, _ in attempts}), 3)
        self.assertGreater(attempts[0][1] - attempts[1][1], 0.9)
        self.assertGreater(attempts[1][1] - attempts[2][1], 1.9)

    def test_http_wall_deadline_kills_worker_waiting_for_body(self):
        requested, release = threading.Event(), threading.Event()

        def respond(_):
            requested.set()
            release.wait(5)
            return 200, completion("too late"), {}

        with http_fixture(respond, self.records) as url:
            backend = workflow.OpenAIHTTP(url)
            start = time.monotonic()
            try:
                with self.assertRaisesRegex(workflow.RunError, "deadline exceeded"):
                    backend.complete("hello", model="id", schema=None, role=workflow.ROLE,
                                     cwd=self.cwd, timeout_s=1)
            finally:
                release.set()
            self.assertTrue(requested.is_set())
            self.assertLess(time.monotonic() - start, 3)

    def test_http_trickling_body_does_not_extend_wall_deadline(self):
        wrote = threading.Event()
        release = threading.Event()

        class Endpoint(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.send_header("Content-Length", "100")
                self.end_headers()
                try:
                    for _ in range(30):
                        self.wfile.write(b" ")
                        self.wfile.flush()
                        wrote.set()
                        if release.wait(0.1):
                            break
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server:
            thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
            thread.start()
            try:
                backend = workflow.OpenAIHTTP(f"http://127.0.0.1:{server.server_port}/v1")
                start = time.monotonic()
                with self.assertRaisesRegex(workflow.DeadlineExceeded, "deadline exceeded"):
                    backend.complete("hello", model="id", schema=None, role=workflow.ROLE,
                                     cwd=self.cwd, timeout_s=0.8)
                self.assertTrue(wrote.is_set())
                self.assertLess(time.monotonic() - start, 2)
            finally:
                release.set()
                server.shutdown()
                thread.join()

    @unittest.skipUnless(os.name == "posix", "Pi process groups require POSIX")
    def test_pi_length_is_repairable_but_a_nontext_action_is_terminal(self):
        with mock.patch.object(workflow.shutil, "which", return_value=sys.executable):
            backend = workflow.Pi(None)
        for block_type, repairable in (("text", True), ("toolCall", False)):
            with self.subTest(block_type=block_type), tempfile.TemporaryDirectory(dir=self.cwd) as root:
                cwd = Path(root) / "work"
                cwd.mkdir()
                ending = {"type": "agent_end", "messages": [{
                    "role": "assistant", "stopReason": "length",
                    "content": [{"type": block_type, "text": "partial"}],
                }]}
                with mock.patch.object(workflow, "process", return_value=(0, json.dumps(ending), "")):
                    with self.assertRaises(workflow.RunError) as error:
                        backend.complete("hello", model="id", schema=None, role=workflow.ROLE, cwd=cwd, timeout_s=5)
                self.assertEqual(isinstance(error.exception, workflow.InvalidReply), repairable)

    @unittest.skipUnless(os.name == "posix", "Pi process groups require POSIX")
    def test_pi_launch_uses_file_not_argv_and_only_clean_environment(self):
        cwd = self.cwd / "work"
        cwd.mkdir()
        long_prompt = "sentinel body " * 18000
        with mock.patch.object(workflow.shutil, "which", return_value=sys.executable):
            backend = workflow.Pi(None)
        with mock.patch.dict(os.environ, PI_CODING_AGENT_DIR="DO_NOT_INHERIT"):
            with mock.patch.object(workflow, "process", return_value=(
                0, json.dumps({"type": "agent_end", "messages": [{"role": "assistant",
                    "stopReason": "stop", "content": [{"type": "text", "text": "ok"}]}]}), "",
            )) as process:
                self.assertEqual(backend.complete(long_prompt, model="model", schema=None,
                                                  role=workflow.ROLE, cwd=cwd, timeout_s=10), "ok")
        command = process.call_args.args[0]
        self.assertLess(sum(len(arg) for arg in command), 8192)
        self.assertEqual(Path(command[-1][1:]).read_text(encoding="utf-8"), long_prompt)
        self.assertEqual(list(cwd.iterdir()), [])
        self.assertNotIn("PI_CODING_AGENT_DIR", process.call_args.kwargs["env"])
        self.assertEqual(set(workflow.PI_FLAGS) - set(command), set())

    @unittest.skipUnless(os.name == "posix", "Pi process groups require POSIX")
    def test_pi_probe_refuses_tool_model_or_ambient_request(self):
        with mock.patch.object(workflow.shutil, "which", return_value=sys.executable):
            backend = workflow.Pi(None)
        for case in ("plain", "annotation", "wrong_annotation", "extra_context", "model", "tools", "ambient"):
            with self.subTest(case=case):
                def launch(prompt, model, schema, cwd, url, key, timeout, *, canary):
                    messages = [
                        {"role": "system", "content": f"{workflow.SYSTEM}\n\n<cwd>\n{cwd}\n</cwd>"},
                        {"role": "user", "content": [{"type": "text", "text":
                            f'<file name="{cwd.parent / "prompt.txt"}">\n{prompt}\n</file>\n'}]},
                    ]
                    payload = {"model": model, "messages": messages}
                    if case in ("annotation", "wrong_annotation", "extra_context"):
                        label = "other" if case == "wrong_annotation" else model
                        annotation = f"<model>\nYou are powered by the model {label} (provider: eval-provider).\n</model>"
                        messages[0]["content"] = f"{workflow.SYSTEM}\n\n{annotation}\n\n<cwd>\n{cwd}\n</cwd>"
                        if case == "extra_context":
                            messages[0]["content"] += "\n\nProject notes"
                    elif case == "model":
                        payload["model"] = "wrong"
                    elif case == "tools":
                        payload["tools"] = [{"name": "read"}]
                    elif case == "ambient":
                        messages[0]["content"] += canary
                    req = urllib.request.Request(url + "/chat/completions", data=json.dumps(payload).encode())
                    with urllib.request.urlopen(req, timeout=timeout) as reply:
                        self.assertIn(b"isolation-ok", reply.read())
                    return "isolation-ok"

                with mock.patch.object(backend, "launch", side_effect=launch):
                    if case in ("plain", "annotation"):
                        backend.verify("model", self.cwd, 5)
                    else:
                        with self.assertRaisesRegex(ValueError, "did not prove"):
                            backend.verify("model", self.cwd, 5)

    @unittest.skipUnless(os.name == "posix", "Codex process groups require POSIX")
    def test_codex_isolated_launch_stdin_schema_and_auth_hygiene(self):
        source_codex = self.cwd / "source_codex"
        source_codex.mkdir()
        auth_payload = json.dumps({"auth_mode": "chatgpt", "tokens": {"access_token": "SECRET_CODEX_TOK"}})
        (source_codex / "auth.json").write_text(auth_payload, encoding="utf-8")
        (source_codex / "config.toml").write_text('model = "ambient-leak"\n', encoding="utf-8")
        (source_codex / "skills").mkdir()
        (source_codex / "skills" / "ambient.md").write_text("AMBIENT_SKILL", encoding="utf-8")
        cwd = self.cwd / "run1" / "work"
        cwd.mkdir(parents=True)
        schema = workflow.object_schema(answer={"type": "string"})
        long_prompt = "codex prompt body " * 15000
        jsonl = "\n".join([
            json.dumps({"type": "thread.started", "thread_id": "t1"}),
            json.dumps({"type": "turn.started"}),
            json.dumps({"type": "item.completed", "item": {"id": "i0", "type": "reasoning", "text": "thinking"}}),
            json.dumps({"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": '{"answer":"ok"}'}}),
            json.dumps({"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 5}}),
        ])
        captured = {}

        def fake_process(command, *, cwd, timeout_s, stdin=None, env=None):
            codex_home = Path(env["CODEX_HOME"])
            captured["command"] = command
            captured["env"] = env
            captured["stdin"] = stdin
            captured["cwd_entries"] = list(cwd.iterdir())
            captured["codex_home_files"] = sorted(p.name for p in codex_home.iterdir())
            captured["auth_mode"] = (codex_home / "auth.json").stat().st_mode & 0o777
            captured["auth_copy"] = (codex_home / "auth.json").read_text(encoding="utf-8")
            schema_idx = command.index("--output-schema")
            captured["schema_file"] = json.loads(Path(command[schema_idx + 1]).read_text(encoding="utf-8"))
            return 0, jsonl, ""

        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {
                  "CODEX_HOME": str(source_codex),
                  "OPENAI_BASE_URL": "http://127.0.0.1:9999/v1",
                  "OPENAI_API_KEY": "GATEWAY_KEY_MUST_NOT_LEAK",
                  "HTTP_PROXY": "http://proxy.invalid:8080",
              }, clear=False),
              mock.patch.object(workflow, "process", side_effect=fake_process)):
            os.environ.pop("CODEX_API_KEY", None)
            backend = workflow.Codex()
            result = backend.complete(long_prompt, model="gpt-example", schema=schema,
                                      role=workflow.ROLE, timeout_s=30, cwd=cwd)

        self.assertEqual(result, '{"answer":"ok"}')
        cmd = captured["command"]
        self.assertEqual(cmd[:4], [sys.executable, "exec", "--model", "gpt-example"])
        self.assertEqual(cmd[-1], "-")
        self.assertLess(sum(len(a) for a in cmd), 8192)
        self.assertEqual(captured["stdin"], long_prompt)
        self.assertEqual(captured["cwd_entries"], [])
        for required_flag in ("--sandbox", "read-only", "--skip-git-repo-check", "--ephemeral",
                              "--ignore-user-config", "--ignore-rules", "--no-subagents",
                              "--color", "never", "--json"):
            self.assertIn(required_flag, cmd)
        for feature in workflow.CODEX_DISABLED_FEATURES:
            self.assertIn(feature, cmd)
        self.assertIn('web_search="disabled"', cmd)
        self.assertIn("mcp_servers={}", cmd)
        self.assertIn("project_doc_max_bytes=0", cmd)
        self.assertIn("features.multi_agent=false", cmd)
        self.assertIn(f"developer_instructions={json.dumps(workflow.SYSTEM)}", cmd)
        self.assertEqual(captured["schema_file"], schema)
        self.assertEqual(captured["codex_home_files"], ["auth.json"])
        self.assertEqual(captured["auth_mode"], 0o600)
        self.assertEqual(captured["auth_copy"], auth_payload)
        self.assertNotEqual(captured["env"]["CODEX_HOME"], str(source_codex))
        self.assertNotIn("OPENAI_BASE_URL", captured["env"])
        self.assertNotIn("OPENAI_API_KEY", captured["env"])
        self.assertNotIn("HTTP_PROXY", captured["env"])
        self.assertEqual((source_codex / "auth.json").read_text(encoding="utf-8"), auth_payload)

    @unittest.skipUnless(os.name == "posix", "Codex process groups require POSIX")
    def test_codex_auth_precedence_and_no_gateway_key_forwarding(self):
        empty_home = self.cwd / "empty_codex"
        empty_home.mkdir()
        cwd = self.cwd / "run_auth" / "work"
        cwd.mkdir(parents=True)
        ok_out = "\n".join([
            json.dumps({"type": "thread.started", "thread_id": "t1"}),
            json.dumps({"type": "turn.started"}),
            json.dumps({"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": "ok"}}),
            json.dumps({"type": "turn.completed"}),
        ])
        # Missing auth.json & CODEX_API_KEY must fail even when gateway OPENAI_API_KEY is set.
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"CODEX_HOME": str(empty_home),
                                           "OPENAI_API_KEY": "gateway-key-must-never-forward"}, clear=True)):
            with self.assertRaisesRegex(workflow.InputError, "requires auth.json"):
                workflow.Codex()

        cwd2 = self.cwd / "run_auth2" / "work"
        cwd2.mkdir(parents=True)
        (empty_home / "auth.json").write_text('{"auth_mode":"chatgpt"}', encoding="utf-8")
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"CODEX_HOME": str(empty_home), "CODEX_API_KEY": "explicit-key",
                                           "OPENAI_API_KEY": "ignored-gateway-key"}, clear=True),
              mock.patch.object(workflow, "process", return_value=(0, ok_out, "")) as proc):
            backend = workflow.Codex()
            self.assertEqual(backend.complete("hi", model="m", schema=None, role=workflow.ROLE, timeout_s=5, cwd=cwd2), "ok")
        self.assertEqual(proc.call_args.kwargs["env"]["CODEX_API_KEY"], "explicit-key")
        self.assertNotIn("OPENAI_API_KEY", proc.call_args.kwargs["env"])

    @unittest.skipUnless(os.name == "posix", "Codex process groups require POSIX")
    def test_codex_output_rejects_tool_items_invalid_sequence_unknown_events_and_line_429(self):
        t0 = json.dumps({"type": "thread.started", "thread_id": "t1"})
        ts = json.dumps({"type": "turn.started"})
        tc = json.dumps({"type": "turn.completed"})
        ok_item = json.dumps({"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": "ok"}})
        # Valid started -> updated -> completed lifecycle passes.
        valid_stream = "\n".join([
            t0, ts,
            json.dumps({"type": "item.started", "item": {"id": "i1", "type": "agent_message", "text": ""}}),
            json.dumps({"type": "item.updated", "item": {"id": "i1", "type": "agent_message", "text": "o"}}),
            ok_item, tc,
        ])
        self.assertEqual(workflow._parse_codex_output(0, valid_stream, ""), "ok")

        cases = [
            ("command_execution_redacted", 0, "\n".join([
                t0, ts,
                json.dumps({"type": "item.started", "item": {"id": "i0", "type": "command_execution_SECRET"}}),
                ok_item, tc,
            ]), "", workflow.RunError, False, "non-text item", "command_execution_SECRET"),
            ("mcp_tool_call_redacted", 0, "\n".join([
                t0, ts,
                json.dumps({"type": "item.completed", "item": {"id": "i0", "type": "mcp_tool_call_SECRET"}}),
                tc,
            ]), "", workflow.RunError, False, "non-text item", "mcp_tool_call_SECRET"),
            ("unknown_event_redacted", 0, "\n".join([
                t0, ts, json.dumps({"type": "mystery_event_SECRET"}), ok_item, tc,
            ]), "", workflow.RunError, False, "unsupported event", "mystery_event_SECRET"),
            ("reversed_turn_completed_before_started", 0, "\n".join([t0, tc, ts, ok_item]),
             "", workflow.RunError, False, "out-of-order turn.completed", None),
            ("duplicate_turn_started", 0, "\n".join([t0, ts, ts, ok_item, tc]),
             "", workflow.RunError, False, "duplicate or out-of-order turn.started", None),
            ("duplicate_thread_started", 0, "\n".join([t0, t0, ts, ok_item, tc]),
             "", workflow.RunError, False, "duplicate or out-of-order thread.started", None),
            ("item_before_turn_started", 0, "\n".join([t0, ok_item, ts, tc]),
             "", workflow.RunError, False, "out-of-order item event", None),
            ("item_after_turn_completed", 0, "\n".join([t0, ts, ok_item, tc, ok_item]),
             "", workflow.RunError, False, "out-of-order item event", None),
            ("duplicate_item_started", 0, "\n".join([
                t0, ts,
                json.dumps({"type": "item.started", "item": {"id": "i1", "type": "agent_message"}}),
                json.dumps({"type": "item.started", "item": {"id": "i1", "type": "agent_message"}}),
                ok_item, tc,
            ]), "", workflow.RunError, False, "duplicate or reversed item event", None),
            ("reversed_item_started_after_completed", 0, "\n".join([
                t0, ts, ok_item,
                json.dumps({"type": "item.started", "item": {"id": "i1", "type": "agent_message"}}),
                tc,
            ]), "", workflow.RunError, False, "duplicate or reversed item event", None),
            ("item_updated_before_started", 0, "\n".join([
                t0, ts,
                json.dumps({"type": "item.updated", "item": {"id": "i1", "type": "agent_message"}}),
                ok_item, tc,
            ]), "", workflow.RunError, False, "duplicate or reversed item event", None),
            ("uncompleted_started_item", 0, "\n".join([
                t0, ts,
                json.dumps({"type": "item.started", "item": {"id": "i0", "type": "reasoning"}}),
                ok_item, tc,
            ]), "", workflow.RunError, False, "left an item incomplete", None),
            ("missing_turn_completed", 0, "\n".join([t0, ts, ok_item]),
             "", workflow.RunError, False, "single turn.completed", None),
            ("two_agent_messages", 0, "\n".join([
                t0, ts, ok_item,
                json.dumps({"type": "item.completed", "item": {"id": "i2", "type": "agent_message", "text": "b"}}),
                tc,
            ]), "", workflow.RunError, False, "single agent_message", None),
            ("empty_text", 0, "\n".join([
                t0, ts,
                json.dumps({"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": "   "}}),
                tc,
            ]), "", workflow.InvalidReply, True, "empty or not text", None),
            ("corrupt_jsonl", 0, "{bad json", "", workflow.InvalidReply, True, "invalid JSON", None),
            ("turn_failed_rate_limit", 0,
             json.dumps({"type": "turn.failed", "error": {"message": "HTTP 429 rate limit exceeded"}}),
             "", workflow.Retryable, False, "rate limit", None),
            ("turn_failed_line_429_not_retryable", 0,
             json.dumps({"type": "turn.failed", "error": {"message": "syntax error at line 429"}}),
             "", workflow.RunError, False, "turn failed", None),
            ("nonzero_rate_limit", 1, "", "Error: 429 Too Many Requests", workflow.Retryable, False, "rate limit", None),
            ("nonzero_line_429_not_retryable", 1, "", "parse failure at line 429 in config",
             workflow.RunError, False, "exited unsuccessfully", None),
            ("nonzero_terminal", 1, "", "fatal secret=DO_NOT_ECHO",
             workflow.RunError, False, "exited unsuccessfully", "DO_NOT_ECHO"),
        ]
        for label, code, out, err, exc_type, is_invalid_reply, pattern, redacted in cases:
            with self.subTest(label=label):
                with self.assertRaisesRegex(exc_type, pattern) as cm:
                    workflow._parse_codex_output(code, out, err)
                self.assertEqual(isinstance(cm.exception, workflow.InvalidReply), is_invalid_reply)
                if exc_type is workflow.RunError:
                    self.assertNotIsInstance(cm.exception, workflow.Retryable)
                if redacted is not None:
                    self.assertNotIn(redacted, str(cm.exception))

    @unittest.skipUnless(os.name == "posix", "Codex process groups require POSIX")
    def test_codex_zero_tool_preflight_proves_clean_wire_and_refuses_tools_or_enabled_features(self):
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"CODEX_API_KEY": "k"}, clear=True)):
            backend = workflow.Codex()

        # 1. Fail closed when codex features list still reports unified_exec=true.
        feat_enabled = "shell_tool stable false\nunified_exec stable true\n"
        with mock.patch.object(workflow, "process", return_value=(0, feat_enabled, "")):
            with self.assertRaisesRegex(workflow.InputError, "features remain enabled.*unified_exec"):
                backend.verify("gpt-example", self.cwd, 5)

        # 2. Loopback wire probe passes ONLY on zero top-level tools, zero additional_tools, exact model, zero canary.
        feat_clean = "\n".join(f"{f} stable false" for f in (*workflow.CODEX_DISABLED_FEATURES, "multi_agent"))
        for case in ("clean", "top_tools", "additional_tools", "wrong_model", "canary_leak"):
            with self.subTest(case=case):
                def fake_launch(prompt, model, schema, cwd, timeout_s, *, probe_url):
                    payload = {
                        "model": "wrong" if case == "wrong_model" else model,
                        "tools": [{"type": "function", "name": "exec"}] if case == "top_tools" else [],
                        "input": [{"role": "user", "content": prompt}],
                    }
                    if case == "additional_tools":
                        payload["input"].insert(0, {
                            "type": "additional_tools", "role": "developer",
                            "tools": [{"type": "namespace", "name": "functions", "tools": [{"name": "exec"}]}],
                        })
                    elif case == "canary_leak":
                        payload["input"].append({"role": "user", "content": (cwd / "AGENTS.md").read_text()})
                    req = urllib.request.Request(probe_url + "/responses", data=json.dumps(payload).encode())
                    with urllib.request.urlopen(req, timeout=timeout_s) as reply:
                        self.assertIn(b"isolation-ok", reply.read())
                    return "isolation-ok"

                with (mock.patch.object(workflow, "process", return_value=(0, feat_clean, "")),
                      mock.patch.object(backend, "launch", side_effect=fake_launch)):
                    if case == "clean":
                        backend.verify("gpt-example", self.cwd, 5)
                    else:
                        with self.assertRaisesRegex(workflow.InputError, "did not prove"):
                            backend.verify("gpt-example", self.cwd, 5)

    @unittest.skipUnless(os.name == "posix", "Codex process groups require POSIX")
    def test_codex_wall_deadline_kills_subprocess_and_enforces_local_schema(self):
        fake_codex = self.cwd / "fake_codex.sh"
        fake_codex.write_text("#!/bin/sh\nsleep 10\n", encoding="utf-8")
        fake_codex.chmod(0o755)
        cwd = self.cwd / "timeout_run" / "work"
        cwd.mkdir(parents=True)
        with (mock.patch.object(workflow.shutil, "which", return_value=str(fake_codex)),
              mock.patch.dict(os.environ, {"CODEX_API_KEY": "k"}, clear=False)):
            backend = workflow.Codex()
            start = time.monotonic()
            with self.assertRaisesRegex(workflow.DeadlineExceeded, "deadline exceeded"):
                backend.complete("hi", model="m", schema=None, role=workflow.ROLE, timeout_s=0.4, cwd=cwd)
            self.assertLess(time.monotonic() - start, 3.0)

        # Even if codex exits 0 with valid JSONL, local strict schema validation rejects wrong shape.
        bad_schema_out = "\n".join([
            json.dumps({"type": "thread.started", "thread_id": "t1"}),
            json.dumps({"type": "turn.started"}),
            json.dumps({"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": '{"wrong":1}'}}),
            json.dumps({"type": "turn.completed"}),
        ])
        schema = workflow.object_schema(answer={"type": "string"})
        plan = type("CallPlan", (), {"repo": self.cwd, "timeout_s": 5})()
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"CODEX_API_KEY": "k"}, clear=False),
              mock.patch.object(workflow, "process", return_value=(0, bad_schema_out, ""))):
            backend = workflow.Codex()
            with self.assertRaisesRegex(workflow.InvalidReply, "missing=.*answer"):
                workflow.complete_once(plan, backend, workflow.Model("codex", "m"), "hi", schema, time.monotonic() + 5)

    @unittest.skipUnless(os.name == "posix", "Pi process groups require POSIX")
    def test_pi_native_isolated_oauth_auth_filtering_and_no_base_url_required(self):
        source_agent = self.cwd / "source_pi_agent"
        source_agent.mkdir()
        auth_data = {
            "google-ai-ultra": {"type": "oauth", "access": "ULTRA_TOKEN", "refresh": "ULTRA_REFRESH"},
            "other-provider": {"type": "api_key", "key": "OTHER_SECRET_MUST_NOT_COPY"},
        }
        raw_auth = json.dumps(auth_data)
        (source_agent / "auth.json").write_text(raw_auth, encoding="utf-8")
        (source_agent / "settings.json").write_text('{"theme":"ambient"}', encoding="utf-8")
        (source_agent / "models.json").write_text('{"providers":{"ambient":{}}}', encoding="utf-8")
        (source_agent / "AGENTS.md").write_text("AMBIENT_AGENTS_MD", encoding="utf-8")
        (source_agent / "skills").mkdir()
        (source_agent / "skills" / "leak.md").write_text("AMBIENT_SKILL", encoding="utf-8")
        cwd = self.cwd / "pi_native_run" / "work"
        cwd.mkdir(parents=True)
        ending = json.dumps({"type": "agent_end", "messages": [{
            "role": "assistant", "provider": "google-ai-ultra", "model": "gemini-4-neon",
            "stopReason": "stop",
            "content": [{"type": "thinking", "thinking": "hmm"}, {"type": "text", "text": "native-ok"}],
        }]})
        captured = {}

        def fake_process(command, *, cwd, timeout_s, stdin=None, env=None):
            agent_dir = Path(env["PI_CODING_AGENT_DIR"])
            captured["command"] = command
            captured["env"] = env
            captured["agent_files"] = sorted(p.name for p in agent_dir.iterdir())
            captured["auth_mode"] = (agent_dir / "auth.json").stat().st_mode & 0o777
            captured["auth_json"] = json.loads((agent_dir / "auth.json").read_text(encoding="utf-8"))
            captured["settings_json"] = json.loads((agent_dir / "settings.json").read_text(encoding="utf-8"))
            captured["prompt"] = Path(command[-1][1:]).read_text(encoding="utf-8")
            return 0, ending, ""

        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {
                  "PI_CODING_AGENT_DIR": str(source_agent),
                  "OPENAI_BASE_URL": "http://127.0.0.1:9999/v1",
                  "OPENAI_API_KEY": "GATEWAY_KEY_MUST_NOT_LEAK",
              }, clear=False),
              mock.patch.object(workflow, "process", side_effect=fake_process)):
            backend = workflow.PiNative()
            result = backend.complete("hello native", model="google-ai-ultra/gemini-4-neon",
                                      schema=None, role=workflow.ROLE, timeout_s=10, cwd=cwd)

        self.assertEqual(result, "native-ok")
        cmd = captured["command"]
        self.assertEqual(set(workflow.PI_FLAGS) - set(cmd), set())
        self.assertEqual(cmd[cmd.index("--provider") + 1], "google-ai-ultra")
        self.assertEqual(cmd[cmd.index("--model") + 1], "gemini-4-neon")
        agent_arg = cmd[cmd.index("--agent-dir") + 1]
        self.assertEqual(captured["env"]["PI_CODING_AGENT_DIR"], agent_arg)
        self.assertNotEqual(agent_arg, str(source_agent))
        self.assertEqual(captured["agent_files"], ["auth.json", "settings.json"])
        self.assertEqual(captured["auth_mode"], 0o600)
        self.assertEqual(captured["auth_json"], {"google-ai-ultra": auth_data["google-ai-ultra"]})
        self.assertNotIn("other-provider", captured["auth_json"])
        self.assertEqual(captured["settings_json"], {"retry": {"enabled": False}})
        self.assertNotIn("OPENAI_BASE_URL", captured["env"])
        self.assertNotIn("OPENAI_API_KEY", captured["env"])
        self.assertEqual(captured["prompt"], "hello native")
        self.assertEqual((source_agent / "auth.json").read_text(encoding="utf-8"), raw_auth)

    @unittest.skipUnless(os.name == "posix", "Pi process groups require POSIX")
    def test_pi_native_provider_mappings_exact_model_verification_and_no_openai_key_leak(self):
        for bad in ("no-slash", "/model", "provider/", "eval-provider/model", "bad provider/model"):
            with self.subTest(bad=bad):
                with self.assertRaises(workflow.InputError):
                    workflow.resolve_model(f"pi_native:{bad}", {})
        self.assertEqual(workflow.parse_pi_native_model("openrouter/org/model:high"), ("openrouter", "org/model:high"))

        empty_agent = self.cwd / "empty_pi"
        empty_agent.mkdir()

        # Gateway OPENAI_API_KEY must NEVER authenticate pi_native:openai/...
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(empty_agent),
                                           "OPENAI_API_KEY": "gateway-key-must-not-forward"}, clear=True)):
            backend = workflow.PiNative()
            with self.assertRaisesRegex(workflow.InputError, "has no credentials"):
                backend.validate_provider("openai")
            with self.assertRaisesRegex(workflow.InputError, "has no credentials"):
                backend.validate_provider("google-ai-ultra")

        # Verify azure, moonshotai, and kimi-coding provider env-var mappings (and azure companion vars).
        provider_cases = [
            ("azure", "gpt-5-mini",
             {"AZURE_OPENAI_API_KEY": "az-key", "AZURE_OPENAI_RESOURCE_NAME": "res-1"},
             {"AZURE_OPENAI_API_KEY": "az-key", "AZURE_OPENAI_RESOURCE_NAME": "res-1"}),
            ("moonshotai", "kimi-k2.6", {"MOONSHOT_API_KEY": "ms-key"}, {"MOONSHOT_API_KEY": "ms-key"}),
            ("kimi-coding", "k3", {"KIMI_API_KEY": "km-key"}, {"KIMI_API_KEY": "km-key"}),
        ]
        for idx, (provider, model_id, env_in, expected_env) in enumerate(provider_cases):
            with self.subTest(provider=provider):
                cwd = self.cwd / f"pi_prov_{idx}" / "work"
                cwd.mkdir(parents=True)
                ending = json.dumps({"type": "agent_end", "messages": [{
                    "role": "assistant", "provider": provider, "model": model_id,
                    "stopReason": "stop", "content": [{"type": "text", "text": "env-ok"}],
                }]})
                with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
                      mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(empty_agent),
                                                   "OPENAI_API_KEY": "gateway-leak", **env_in}, clear=True),
                      mock.patch.object(workflow, "process", return_value=(0, ending, "")) as proc):
                    backend = workflow.PiNative()
                    self.assertEqual(backend.complete("hi", model=f"{provider}/{model_id}", schema=None,
                                                      role=workflow.ROLE, timeout_s=5, cwd=cwd), "env-ok")
                env = proc.call_args.kwargs["env"]
                for k, v in expected_env.items():
                    self.assertEqual(env[k], v)
                self.assertNotIn("OPENAI_API_KEY", env)
                self.assertFalse((Path(env["PI_CODING_AGENT_DIR"]) / "auth.json").exists())

        # Exact Pi provider/model verification offline: reject fuzzy match ("mini" vs "mini-07") and runtime mismatch.
        table = (
            "provider         model        context  max-out  thinking  images\n"
            "google-ai-ultra  mini-07      1.0M     65.5K    yes       yes\n"
            "google-ai-ultra  gemini-4-neon  1.0M   65.5K    yes       yes\n"
        )
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(empty_agent),
                                           "GEMINI_API_KEY": "gem-key"}, clear=True)):
            backend = workflow.PiNative()
            catalog = workflow._parse_pi_models_table(table)
            self.assertEqual(backend.verify_model("google-ai-ultra/mini-07", self.cwd, 5, catalog=catalog),
                             ("mini-07", None))
            self.assertEqual(backend.verify_model("google-ai-ultra/gemini-4-neon:high", self.cwd, 5, catalog=catalog),
                             ("gemini-4-neon", "high"))
            with self.assertRaisesRegex(workflow.InputError, "not an exact model ID"):
                backend.verify_model("google-ai-ultra/mini", self.cwd, 5, catalog=catalog)
            with self.assertRaisesRegex(workflow.InputError, "not an exact model ID"):
                backend.verify_model("google/mini-07", self.cwd, 5, catalog=catalog)

            # Runtime assistant response with mismatched model/provider is also rejected.
            cwd_mis = self.cwd / "pi_mismatch" / "work"
            cwd_mis.mkdir(parents=True)
            wrong_ending = json.dumps({"type": "agent_end", "messages": [{
                "role": "assistant", "provider": "google", "model": "mini-07",
                "stopReason": "stop", "content": [{"type": "text", "text": "oops"}],
            }]})
            with mock.patch.object(workflow, "process", return_value=(0, wrong_ending, "")):
                with self.assertRaisesRegex(workflow.RunError, "model did not match"):
                    backend.complete("hi", model="google/mini", schema=None,
                                     role=workflow.ROLE, timeout_s=5, cwd=cwd_mis)

    @unittest.skipUnless(os.name == "posix", "CLI process groups require POSIX")
    def test_mixed_backend_run_pi_codex_pi_native_with_mocked_subprocesses(self):
        repo = self.cwd / "mixed_repo"
        repo.mkdir()
        (repo / "current.md").write_text('---\nroleReminder: "Rule."\n---\nbody\n', encoding="utf-8")
        (repo / "suite.json").write_text(json.dumps({
            "schema_version": 1,
            "name": "mixed",
            "target_kind": "specialist",
            "skills": {"s1": {"files": ["current.md"]}},
            "scenarios": {"s1": {"prompt": "Decide.", "rubric": [
                {"id": "c1", "description": "First"}, {"id": "c2", "description": "Second"},
            ]}},
            "shorthands": [{"id": "t1", "question": "Define t1.", "gold": "Gold t1."}],
        }), encoding="utf-8")
        pi_src = self.cwd / "pi_src"
        pi_src.mkdir()
        (pi_src / "auth.json").write_text(json.dumps({"google-ai-ultra": {"type": "oauth", "access": "tok"}}), encoding="utf-8")
        codex_src = self.cwd / "codex_src"
        codex_src.mkdir()
        (codex_src / "auth.json").write_text(json.dumps({"auth_mode": "chatgpt"}), encoding="utf-8")
        calls = []

        def fake_process(command, *, cwd, timeout_s, stdin=None, env=None):
            if "--list-models" in command:
                return 0, "provider model\ngoogle-ai-ultra gemini-4-neon\n", ""
            if "exec" in command:
                model = command[command.index("--model") + 1]
                calls.append(("codex", model))
                if "--output-schema" in command:
                    data = json.loads(stdin.split("\nDATA:\n", 1)[1])
                    if "answers" in data:
                        payload = {"grades": [{"id": "t1", "note": "ok", "scores": {k: "PASS" for k in data["answers"]}}]}
                    elif "responses" in data:
                        payload = {"results": [{"response_id": rid, "checks": [
                            {"criterion": cid, "status": "PASS", "evidence": "ok"} for cid in ("c1", "c2")
                        ]} for rid in data["responses"]]}
                    else:
                        payload = {"t1": "codex recall"}
                    text = json.dumps(payload)
                else:
                    text = "codex candidate reply"
                out = "\n".join([
                    json.dumps({"type": "thread.started", "thread_id": "t1"}),
                    json.dumps({"type": "turn.started"}),
                    json.dumps({"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": text}}),
                    json.dumps({"type": "turn.completed"}),
                ])
                return 0, out, ""
            provider = command[command.index("--provider") + 1]
            model = command[command.index("--model") + 1]
            prompt_text = Path(command[-1][1:]).read_text(encoding="utf-8")
            calls.append((provider, model))
            if "Return one JSON document matching this schema:" in prompt_text:
                text = json.dumps({"t1": f"{provider} recall"})
            else:
                text = f"{provider} candidate reply"
            out = json.dumps({"type": "agent_end", "messages": [{
                "role": "assistant", "provider": provider, "model": model,
                "stopReason": "stop", "content": [{"type": "text", "text": text}],
            }]})
            return 0, out, ""

        config = {
            "repo": str(repo),
            "suite": "suite.json",
            "output": "mixed_out.json",
            "experiments": ["A", "B"],
            "base_url": "http://127.0.0.1:8080/v1",
            "model_alias": {
                "flash": "pi:group/deepseek-v4.1-flash",
                "astra": "codex:gpt-6.3-astra",
                "neon": "pi_native:google-ai-ultra/gemini-4-neon",
            },
            "grader_model": "astra",
            "shorthand_models": ["flash", "astra", "neon"],
            "arms": [
                {"name": "flash_arm", "mode": "no_skill", "model": "flash"},
                {"name": "astra_arm", "mode": "worktree_full", "model": "astra"},
                {"name": "neon_arm", "mode": "worktree_full", "model": "neon"},
            ],
        }
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(pi_src), "CODEX_HOME": str(codex_src)}, clear=False),
              mock.patch.object(workflow.Pi, "verify", return_value=None) as pi_verify_spy,
              mock.patch.object(workflow.Codex, "verify", return_value=None) as codex_verify_spy,
              mock.patch.object(workflow, "process", side_effect=fake_process)):
            os.environ.pop("CODEX_API_KEY", None)
            artifact = workflow.run(config)

        pi_verify_spy.assert_called_once()
        codex_verify_spy.assert_called_once()
        self.assertEqual(artifact["backends"], ["codex", "pi", "pi_native"])
        self.assertEqual(artifact["models"], {
            "flash": "pi:group/deepseek-v4.1-flash",
            "astra": "codex:gpt-6.3-astra",
            "neon": "pi_native:google-ai-ultra/gemini-4-neon",
        })
        self.assertEqual(set(artifact["experiment_a"]["answers"]), {"flash", "astra", "neon"})
        self.assertEqual(set(artifact["experiment_b"]["unblinded_grades"]["s1"]),
                         {"flash_arm", "astra_arm", "neon_arm"})
        self.assertIn(("eval-provider", "group/deepseek-v4.1-flash"), calls)
        self.assertIn(("codex", "gpt-6.3-astra"), calls)
        self.assertIn(("google-ai-ultra", "gemini-4-neon"), calls)
        report_proc = run_cli("report", "--input", str(repo / "mixed_out.json"))
        self.assertEqual(report_proc.returncode, 0, report_proc.stdout + report_proc.stderr)

    @unittest.skipUnless(os.name == "posix", "CLI process groups require POSIX")
    def test_codex_and_pi_native_ignore_unused_base_url_while_pi_still_requires_it(self):
        repo = self.cwd / "no_url_repo"
        repo.mkdir()
        (repo / "suite.json").write_text(json.dumps({
            "schema_version": 1, "name": "nourl", "target_kind": "specialist",
            "skills": {"s1": {"files": ["suite.json"]}},
            "scenarios": {"s1": {"prompt": "Decide.", "rubric": [{"id": "c1", "description": "First"}]}},
        }), encoding="utf-8")
        pi_src = self.cwd / "pi_src2"
        pi_src.mkdir()
        (pi_src / "auth.json").write_text(json.dumps({"google-ai-ultra": {"type": "oauth", "access": "tok"}}), encoding="utf-8")
        codex_src = self.cwd / "codex_src2"
        codex_src.mkdir()
        (codex_src / "auth.json").write_text(json.dumps({"auth_mode": "chatgpt"}), encoding="utf-8")

        def fake_process(command, *, cwd, timeout_s, stdin=None, env=None):
            if "--list-models" in command:
                return 0, "provider model\ngoogle-ai-ultra gemini-4-neon\n", ""
            if "exec" in command:
                out = "\n".join([
                    json.dumps({"type": "thread.started", "thread_id": "t1"}),
                    json.dumps({"type": "turn.started"}),
                    json.dumps({"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": "codex reply"}}),
                    json.dumps({"type": "turn.completed"}),
                ])
                return 0, out, ""
            provider = command[command.index("--provider") + 1]
            model = command[command.index("--model") + 1]
            prompt_text = Path(command[-1][1:]).read_text(encoding="utf-8")
            if "Return one JSON document matching this schema:" in prompt_text:
                data = json.loads(prompt_text.split("\nDATA:\n", 1)[1].split("\n\nReturn one JSON", 1)[0])
                text = json.dumps({"results": [{"response_id": rid, "checks": [
                    {"criterion": "c1", "status": "PASS", "evidence": "ok"}
                ]} for rid in data["responses"]]})
            else:
                text = "native reply"
            out = json.dumps({"type": "agent_end", "messages": [{
                "role": "assistant", "provider": provider, "model": model,
                "stopReason": "stop", "content": [{"type": "text", "text": text}],
            }]})
            return 0, out, ""

        base_cfg = {
            "repo": str(repo), "suite": "suite.json", "output": "out.json", "experiments": ["B"],
            "base_url": "not-a-valid-url-and-unused",
            "grader_model": "pi_native:google-ai-ultra/gemini-4-neon",
            "arms": [
                {"name": "c", "mode": "no_skill", "model": "codex:gpt-6.3-astra"},
                {"name": "n", "mode": "no_skill", "model": "pi_native:google-ai-ultra/gemini-4-neon"},
            ],
        }
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {
                  "PI_CODING_AGENT_DIR": str(pi_src),
                  "CODEX_HOME": str(codex_src),
                  "OPENAI_BASE_URL": "ftp://ignored-ambient-url",
              }, clear=True),
              mock.patch.object(workflow.Pi, "verify", return_value=None) as pi_verify_spy,
              mock.patch.object(workflow.Codex, "verify", return_value=None) as codex_verify_spy,
              mock.patch.object(workflow, "process", side_effect=fake_process)):
            artifact = workflow.run(base_cfg)
            pi_verify_spy.assert_called_once()
            codex_verify_spy.assert_called_once()
            self.assertEqual(artifact["backends"], ["codex", "pi_native"])

        # Backward-compatibility check: pi (OpenAI-compat) still requires --base-url or OPENAI_BASE_URL.
        with (mock.patch.object(workflow.shutil, "which", return_value=sys.executable),
              mock.patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(pi_src), "CODEX_HOME": str(codex_src)}, clear=True)):
            pi_cfg = {k: v for k, v in base_cfg.items() if k != "base_url"}
            pi_cfg["arms"] = [{"name": "p", "mode": "no_skill", "model": "pi:group/model"}]
            with self.assertRaisesRegex(workflow.InputError, "pi requires --base-url or OPENAI_BASE_URL"):
                workflow.run(pi_cfg)


class TestSkillLinkAndQuoteHygiene(unittest.TestCase):
    def _write(self, root: Path, rel: str, content: str) -> Path:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

    def test_validates_markdown_relative_links_and_quoted_name(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(
                repo,
                "skills/demo/SKILL.md",
                (
                    '---\n'
                    'name: "demo"\n'
                    'description: "Demo skill."\n'
                    '---\n\n'
                    'See [Good](references/ok.md#sec) and [Broken](references/missing.md) and [Asset](assets/missing.md).\n'
                ),
            )
            self._write(repo, "skills/demo/references/ok.md", "# Ok\n")
            suite = {
                "schema_version": 1,
                "name": "demo-suite",
                "skills": {
                    "demo": {
                        "name": "demo",
                        "files": [
                            "skills/demo/SKILL.md",
                            "skills/demo/references/ok.md",
                        ],
                    }
                },
            }
            suite_p = self._write(repo, "suite.json", json.dumps(suite))
            proc = run_cli("audit", "--repo", str(repo), "--suite", str(suite_p))
            self.assertNotEqual(proc.returncode, 0)
            self.assertNotIn("frontmatter name", proc.stdout)
            self.assertIn("broken reference link `references/missing.md`", proc.stdout)
            self.assertIn("broken reference link `assets/missing.md`", proc.stdout)
            self.assertNotIn("broken reference link `references/ok.md`", proc.stdout)

    def test_companion_scripts_enforce_reachability_hygiene_and_static_syntax_without_token_bloat(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(
                repo,
                "skills/demo/SKILL.md",
                (
                    "---\n"
                    "name: demo\n"
                    "description: Demo skill with companion scripts.\n"
                    "---\n\n"
                    "Read [guide](references/guide.md) and run `scripts/probe.js`.\n"
                ),
            )
            self._write(
                repo,
                "skills/demo/references/guide.md",
                "# Guide\nUse [../scripts/check.py](../scripts/check.py) and `scripts/run.sh`.\n",
            )
            self._write(repo, "skills/demo/scripts/probe.js", '"use strict";\nconst x = 1 + 2;\n')
            self._write(repo, "skills/demo/scripts/check.py", "def ok() -> int:\n    return 42\n")
            self._write(repo, "skills/demo/scripts/run.sh", "#!/usr/bin/env bash\nset -euo pipefail\necho ok\n")

            suite = {
                "schema_version": 1,
                "name": "demo-companions",
                "skills": {
                    "demo": {
                        "name": "demo",
                        "files": [
                            "skills/demo/SKILL.md",
                            "skills/demo/references/guide.md",
                        ],
                    }
                },
            }
            suite_p = self._write(repo, "suite.json", json.dumps(suite))
            out_json = repo / "audit.json"
            ok = run_cli("audit", "--repo", str(repo), "--suite", str(suite_p), "--json", str(out_json))
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            payload = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(payload["totals"]["files"], 2)

            # 1. Orphan script + hardcoded path leak + syntax errors must all fail closed
            self._write(repo, "skills/demo/scripts/orphan.py", "x = 1\n")
            self._write(repo, "skills/demo/scripts/check.py", 'LEAK = "/Users/alice/secret"\ndef broken(:\n')
            self._write(repo, "skills/demo/scripts/probe.js", "const broken = (\n")
            self._write(repo, "skills/demo/scripts/run.sh", "#!/usr/bin/env bash\nif [[ ; then\n")

            bad = run_cli(
                "audit",
                "--repo",
                str(repo),
                "--suite",
                str(suite_p),
                "--forbid-regex",
                "secret",
            )
            self.assertEqual(bad.returncode, 1, bad.stdout + bad.stderr)
            self.assertIn("skills/demo/scripts/orphan.py: orphan skill companion file", bad.stdout)
            self.assertIn("skills/demo/scripts/check.py:1: matched hardcoded macOS user home path", bad.stdout)
            self.assertIn("skills/demo/scripts/check.py:1: matched custom forbid regex: secret", bad.stdout)
            self.assertIn("skills/demo/scripts/check.py:2: python syntax error", bad.stdout)
            self.assertIn("skills/demo/scripts/probe.js: javascript syntax error", bad.stdout)
            self.assertIn("skills/demo/scripts/run.sh: shell syntax error", bad.stdout)

    def test_mixed_specialist_suite_allows_bundled_skill_script_but_rejects_external_repo_script(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._write(
                repo,
                "specialists/sherlock.md",
                "---\nname: Sherlock\ndescription: Investigator.\n---\nUse empirical spike.\n",
            )
            self._write(
                repo,
                "skills/spike/SKILL.md",
                "---\nname: spike\ndescription: Spike.\n---\nRun [scripts/repro.py](scripts/repro.py).\n",
            )
            self._write(repo, "skills/spike/scripts/repro.py", "def ok() -> int:\n    return 0\n")
            suite_p = self._write(
                repo,
                "suite.json",
                json.dumps(
                    {
                        "schema_version": 1,
                        "name": "mixed-spec",
                        "target_kind": "specialist",
                        "skills": {
                            "s1": {
                                "name": "Sherlock",
                                "files": ["specialists/sherlock.md", "skills/spike/SKILL.md"],
                            }
                        },
                    }
                ),
            )
            ok = run_cli("audit", "--repo", str(repo), "--suite", str(suite_p))
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)

            # Unbundled external repo script or specialist prompt referencing scripts/*.py must fail closed
            self._write(
                repo,
                "skills/spike/SKILL.md",
                "---\nname: spike\ndescription: Spike.\n---\nRun [scripts/repro.py](scripts/repro.py) and scripts/pack_handoff.py.\n",
            )
            self._write(
                repo,
                "specialists/sherlock.md",
                "---\nname: Sherlock\ndescription: Investigator.\n---\nRun scripts/repro.py.\n",
            )
            bad = run_cli("audit", "--repo", str(repo), "--suite", str(suite_p))
            self.assertEqual(bad.returncode, 1, bad.stdout + bad.stderr)
            self.assertIn("skills/spike/SKILL.md:5: matched repo-specific helper script path", bad.stdout)
            self.assertIn("specialists/sherlock.md:5: matched repo-specific helper script path", bad.stdout)


if __name__ == "__main__":
    unittest.main()
