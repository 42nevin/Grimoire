#!/usr/bin/env python3
"""Offline SARIF 2.1.0 & CodeQL/Semgrep guard tests for static_scan_guard.py."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "skills" / "verification-craft" / "scripts" / "static_scan_guard.py"


def _sarif(runs: list) -> dict:
    return {"version": "2.1.0", "runs": runs}


class StaticScanGuardTests(unittest.TestCase):
    def _run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT_PATH), *args],
            capture_output=True,
            text=True,
        )

    def test_sg1_only_accepted_suppressions_suppress(self) -> None:
        doc = _sarif(
            [
                {
                    "tool": {"driver": {"name": "codeql", "rules": []}},
                    "results": [
                        {
                            "ruleId": "R-ACCEPTED",
                            "level": "error",
                            "message": {"text": "suppressed"},
                            "suppressions": [{"kind": "external", "status": "accepted"}],
                            "locations": [{"physicalLocation": {"artifactLocation": {"uri": "a.py"}, "region": {"startLine": 1}}}],
                        },
                        {
                            "ruleId": "R-REJECTED",
                            "level": "error",
                            "message": {"text": "still active"},
                            "suppressions": [{"kind": "external", "status": "rejected"}],
                            "locations": [{"physicalLocation": {"artifactLocation": {"uri": "a.py"}, "region": {"startLine": 2}}}],
                        },
                        {
                            "ruleId": "R-REVIEW",
                            "level": "error",
                            "message": {"text": "under review"},
                            "suppressions": [{"kind": "external", "status": "underReview"}],
                            "locations": [{"physicalLocation": {"artifactLocation": {"uri": "a.py"}, "region": {"startLine": 3}}}],
                        },
                    ],
                }
            ]
        )
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "s.sarif"
            p.write_text(json.dumps(doc), encoding="utf-8")
            proc = self._run("sarif-summary", str(p), "--fail-on", "error", "--json")
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            self.assertFalse(payload["passed"])
            self.assertEqual(payload["by_level"]["error"], 2)
            self.assertNotIn("R-ACCEPTED", payload["top_rules"])
            self.assertIn("R-REJECTED", payload["top_rules"])
            self.assertIn("R-REVIEW", payload["top_rules"])

            # Accepted-only SARIF passes cleanly
            doc_ok = _sarif(
                [
                    {
                        "tool": {"driver": {"name": "codeql", "rules": []}},
                        "results": [doc["runs"][0]["results"][0]],
                    }
                ]
            )
            p_ok = Path(td) / "ok.sarif"
            p_ok.write_text(json.dumps(doc_ok), encoding="utf-8")
            proc_ok = self._run("sarif-summary", str(p_ok), "--fail-on", "error", "--json")
            self.assertEqual(proc_ok.returncode, 0)
            self.assertTrue(json.loads(proc_ok.stdout)["passed"])

    def test_sg2_resolves_result_rule_reference_and_invocation_override(self) -> None:
        doc = _sarif(
            [
                {
                    "tool": {
                        "driver": {
                            "name": "scanner",
                            "rules": [
                                {"id": "RX-ERR", "defaultConfiguration": {"level": "error"}},
                                {"id": "RX-OVR", "defaultConfiguration": {"level": "note"}},
                            ],
                        }
                    },
                    "invocations": [
                        {
                            "executionSuccessful": True,
                            "ruleConfigurationOverrides": [
                                {"descriptor": {"id": "RX-OVR"}, "configuration": {"level": "error"}}
                            ],
                        }
                    ],
                    "results": [
                        {
                            "rule": {"id": "RX-ERR", "index": 0},
                            "message": {"text": "via result.rule"},
                            "locations": [{"physicalLocation": {"artifactLocation": {"uri": "src/x.c"}, "region": {"startLine": 10}}}],
                        },
                        {
                            "rule": {"id": "RX-OVR", "index": 1},
                            "message": {"text": "via invocation override"},
                            "locations": [{"physicalLocation": {"artifactLocation": {"uri": "src/x.c"}, "region": {"startLine": 20}}}],
                        },
                    ],
                }
            ]
        )
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "rule_ref.sarif"
            p.write_text(json.dumps(doc), encoding="utf-8")
            proc = self._run("sarif-summary", str(p), "--fail-on", "error", "--json")
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            self.assertFalse(payload["passed"])
            self.assertEqual(payload["by_level"]["error"], 2)
            self.assertEqual(payload["top_rules"], {"RX-ERR": 1, "RX-OVR": 1})

    def test_sg3_rejects_vacuous_null_runs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "null_run.sarif"
            p.write_text(json.dumps(_sarif([None])), encoding="utf-8")
            proc = self._run("sarif-summary", str(p), "--json")
            self.assertEqual(proc.returncode, 4)
            payload = json.loads(proc.stderr)
            self.assertFalse(payload["passed"])

    def test_sg4_malformed_start_line_returns_schema_drift_exit_4(self) -> None:
        doc = _sarif(
            [
                {
                    "tool": {"driver": {"name": "s", "rules": []}},
                    "results": [
                        {
                            "ruleId": "R1",
                            "level": "error",
                            "message": {"text": "bad region"},
                            "locations": [
                                {"physicalLocation": {"artifactLocation": {"uri": "a.py"}, "region": {"startLine": "abc"}}}
                            ],
                        }
                    ],
                }
            ]
        )
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bad_line.sarif"
            p.write_text(json.dumps(doc), encoding="utf-8")
            proc = self._run("sarif-summary", str(p), "--json")
            self.assertEqual(proc.returncode, 4)
            payload = json.loads(proc.stderr)
            self.assertFalse(payload["passed"])
            self.assertIn("startLine", payload["error"])

    def test_sg5_sarif_diff_detects_severity_escalation_and_passes_unchanged(self) -> None:
        base = _sarif(
            [
                {
                    "tool": {"driver": {"name": "s", "rules": []}},
                    "results": [
                        {
                            "ruleId": "R1",
                            "level": "note",
                            "message": {"text": "same spot"},
                            "locations": [{"physicalLocation": {"artifactLocation": {"uri": "a.py"}, "region": {"startLine": 5, "startColumn": 1}}}],
                        }
                    ],
                }
            ]
        )
        escalated = _sarif(
            [
                {
                    "tool": {"driver": {"name": "s", "rules": []}},
                    "results": [
                        {
                            "ruleId": "R1",
                            "level": "error",
                            "message": {"text": "same spot escalated"},
                            "locations": [{"physicalLocation": {"artifactLocation": {"uri": "a.py"}, "region": {"startLine": 5, "startColumn": 1}}}],
                        }
                    ],
                }
            ]
        )
        with tempfile.TemporaryDirectory() as td:
            b = Path(td) / "base.sarif"
            c = Path(td) / "cur.sarif"
            b.write_text(json.dumps(base), encoding="utf-8")
            c.write_text(json.dumps(escalated), encoding="utf-8")

            # Negative: note -> error escalation fails diff
            proc_bad = self._run("sarif-diff", "--baseline", str(b), "--current", str(c), "--json")
            self.assertEqual(proc_bad.returncode, 1)
            payload = json.loads(proc_bad.stdout)
            self.assertFalse(payload["passed"])
            self.assertEqual(payload["escalated_count"], 1)
            self.assertEqual(payload["escalated"][0]["from_level"], "note")
            self.assertEqual(payload["escalated"][0]["to_level"], "error")

            # Positive: unchanged baseline vs baseline passes
            proc_ok = self._run("sarif-diff", "--baseline", str(b), "--current", str(b), "--json")
            self.assertEqual(proc_ok.returncode, 0)
            self.assertTrue(json.loads(proc_ok.stdout)["passed"])

    def test_sarif_merge_consistent_with_suppressions_and_rejects_all_failed(self) -> None:
        doc = _sarif(
            [
                {
                    "tool": {"driver": {"name": "semgrep", "rules": []}},
                    "results": [
                        {
                            "ruleId": "R-ACC",
                            "level": "error",
                            "message": {"text": "accepted"},
                            "suppressions": [{"kind": "inSource", "status": "accepted"}],
                            "locations": [{"physicalLocation": {"artifactLocation": {"uri": "a.py"}, "region": {"startLine": 1}}}],
                        },
                        {
                            "ruleId": "R-REJ",
                            "level": "error",
                            "message": {"text": "rejected"},
                            "suppressions": [{"kind": "external", "status": "rejected"}],
                            "locations": [{"physicalLocation": {"artifactLocation": {"uri": "a.py"}, "region": {"startLine": 2}}}],
                        },
                    ],
                }
            ]
        )
        with tempfile.TemporaryDirectory() as td:
            inp = Path(td) / "in.sarif"
            out = Path(td) / "merged.sarif"
            inp.write_text(json.dumps(doc), encoding="utf-8")

            proc = self._run("sarif-merge", str(inp), "-o", str(out))
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            merged = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual([r["ruleId"] for r in merged["runs"][0]["results"]], ["R-REJ"])

            # All inputs marked failed must fail closed
            proc_fail = self._run("sarif-merge", str(inp), "--failed-scan", str(inp), "-o", str(out))
            self.assertNotEqual(proc_fail.returncode, 0)

    def test_qa_r1_component_scoped_overrides_and_ruleid_index_override(self) -> None:
        # Case A: extension E[0] default error must NOT be downgraded by driver D[0] note override.
        # Case B: result with ruleId="D" (no ruleIndex) MUST receive driver descriptor index=0 error override.
        doc_ext = _sarif(
            [
                {
                    "tool": {
                        "driver": {"name": "drv", "rules": [{"id": "D", "defaultConfiguration": {"level": "warning"}}]},
                        "extensions": [
                            {"name": "ext", "rules": [{"id": "E", "defaultConfiguration": {"level": "error"}}]}
                        ],
                    },
                    "invocations": [
                        {
                            "executionSuccessful": True,
                            "ruleConfigurationOverrides": [
                                {"descriptor": {"index": 0}, "configuration": {"level": "note"}}
                            ],
                        }
                    ],
                    "results": [
                        {
                            "rule": {"index": 0, "toolComponent": {"index": 0}},
                            "message": {"text": "extension rule E[0]"},
                            "locations": [{"physicalLocation": {"artifactLocation": {"uri": "a.c"}, "region": {"startLine": 1}}}],
                        }
                    ],
                }
            ]
        )
        doc_drv_idx_override = _sarif(
            [
                {
                    "tool": {
                        "driver": {"name": "drv", "rules": [{"id": "D", "defaultConfiguration": {"level": "warning"}}]},
                    },
                    "invocations": [
                        {
                            "executionSuccessful": True,
                            "ruleConfigurationOverrides": [
                                {"descriptor": {"index": 0}, "configuration": {"level": "error"}}
                            ],
                        }
                    ],
                    "results": [
                        {
                            "ruleId": "D",
                            "message": {"text": "driver rule D by id"},
                            "locations": [{"physicalLocation": {"artifactLocation": {"uri": "a.c"}, "region": {"startLine": 2}}}],
                        }
                    ],
                }
            ]
        )
        with tempfile.TemporaryDirectory() as td:
            p_ext = Path(td) / "ext.sarif"
            p_ext.write_text(json.dumps(doc_ext), encoding="utf-8")
            proc_ext = self._run("sarif-summary", str(p_ext), "--fail-on", "error", "--json")
            self.assertEqual(proc_ext.returncode, 1)
            self.assertEqual(json.loads(proc_ext.stdout)["by_level"]["error"], 1)

            p_drv = Path(td) / "drv.sarif"
            p_drv.write_text(json.dumps(doc_drv_idx_override), encoding="utf-8")
            proc_drv = self._run("sarif-summary", str(p_drv), "--fail-on", "error", "--json")
            self.assertEqual(proc_drv.returncode, 1)
            self.assertEqual(json.loads(proc_drv.stdout)["by_level"]["error"], 1)

    def test_qa_r1_sarif_diff_strongest_severity_is_order_independent(self) -> None:
        base = _sarif(
            [
                {
                    "tool": {"driver": {"name": "s", "rules": []}},
                    "results": [
                        {
                            "ruleId": "R1",
                            "level": "note",
                            "message": {"text": "m"},
                            "locations": [{"physicalLocation": {"artifactLocation": {"uri": "a.py"}, "region": {"startLine": 5, "startColumn": 1}}}],
                        }
                    ],
                }
            ]
        )
        err_item = {
            "ruleId": "R1",
            "level": "error",
            "message": {"text": "m-err"},
            "locations": [{"physicalLocation": {"artifactLocation": {"uri": "a.py"}, "region": {"startLine": 5, "startColumn": 1}}}],
        }
        note_item = {
            "ruleId": "R1",
            "level": "note",
            "message": {"text": "m-note"},
            "locations": [{"physicalLocation": {"artifactLocation": {"uri": "a.py"}, "region": {"startLine": 5, "startColumn": 1}}}],
        }
        with tempfile.TemporaryDirectory() as td:
            b = Path(td) / "base.sarif"
            b.write_text(json.dumps(base), encoding="utf-8")
            for label, order in (("error_then_note", [err_item, note_item]), ("note_then_error", [note_item, err_item])):
                cur = _sarif([{"tool": {"driver": {"name": "s", "rules": []}}, "results": order}])
                c = Path(td) / f"{label}.sarif"
                c.write_text(json.dumps(cur), encoding="utf-8")
                proc = self._run("sarif-diff", "--baseline", str(b), "--current", str(c), "--json")
                self.assertEqual(proc.returncode, 1, msg=f"Failed order-independence for {label}: {proc.stdout}")
                payload = json.loads(proc.stdout)
                self.assertEqual(payload["escalated_count"], 1)
                self.assertEqual(payload["escalated"][0]["to_level"], "error")


if __name__ == "__main__":
    unittest.main()
