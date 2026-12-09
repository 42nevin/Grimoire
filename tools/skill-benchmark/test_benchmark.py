#!/usr/bin/env python3
"""Unit tests for tools/skill-benchmark/benchmark.py."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BENCHMARK_PY = Path(__file__).resolve().parent / "benchmark.py"


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(BENCHMARK_PY), *args],
        capture_output=True,
        text=True,
    )


class TestSpecialistsAudit(unittest.TestCase):
    def _write(self, root: Path, rel: str, content: str) -> Path:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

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


if __name__ == "__main__":
    unittest.main()
