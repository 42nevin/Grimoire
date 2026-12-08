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
                    'roleReminder: "Offload to magpie/group/example and run ./scripts/custom_gate.sh."\n'
                    'teamAgents: ["nonexistent-agent"]\n'
                    '---\n\n'
                    '## Leaky\n'
                    'Check /Users/alice/work and ../records/2026/01-01/.\n'
                    'Use gpt-9.9-example here; 示例文本.\n'
                ),
            )
            proc = run_cli("audit-specialists", "--repo", str(repo))
            self.assertNotEqual(proc.returncode, 0)
            out = proc.stdout
            self.assertIn("SPECIALISTS_HYGIENE_AUDIT: FAIL", out)
            self.assertIn("nonexistent-agent", out)
            self.assertIn("magpie/group/example", out)
            self.assertIn("custom_gate.sh", out)
            self.assertIn("/Users/alice/", out)
            self.assertIn("../records/", out)
            self.assertIn("gpt-9.9-example", out)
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
