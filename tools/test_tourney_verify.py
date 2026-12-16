"""Unit tests for tools/tourney_verify.py."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parent / "tourney_verify.py"


def run_tool(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(SCRIPT), *args],
        input=stdin,
        text=True,
        capture_output=True,
        check=False,
    )


class TestTourneyVerify(unittest.TestCase):
    def test_seal_creates_deterministic_manifest_and_detects_tampering(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.md").write_text("draft alpha\n", encoding="utf-8")
            (root / "sub").mkdir()
            (root / "sub/b.md").write_text("draft beta\nline 2\n", encoding="utf-8")
            manifest = root / "SEAL-MANIFEST.json"

            sealed = run_tool("seal", "--root", str(root), "--out", str(manifest), "sub/b.md", "a.md")
            self.assertEqual(sealed.returncode, 0, sealed.stdout + sealed.stderr)
            data = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(data["schema_version"], 1)
            self.assertEqual([e["path"] for e in data["entries"]], ["a.md", "sub/b.md"])
            self.assertEqual(data["entries"][1]["lines"], 2)

            ok = run_tool("seal", "--root", str(root), "--verify", str(manifest))
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            self.assertTrue(json.loads(ok.stdout)["ok"])

            # Mutating one byte must fail verification.
            (root / "a.md").write_text("draft alpha!\n", encoding="utf-8")
            bad = run_tool("seal", "--root", str(root), "--verify", str(manifest))
            self.assertEqual(bad.returncode, 1, bad.stdout + bad.stderr)
            payload = json.loads(bad.stdout)
            self.assertFalse(payload["ok"])
            self.assertTrue(any("a.md" in err for err in payload["errors"]))

    def test_seal_rejects_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "arena"
            root.mkdir()
            (Path(td) / "secret.md").write_text("outside\n", encoding="utf-8")
            proc = run_tool("seal", "--root", str(root), "../secret.md")
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertIn("escapes root", json.loads(proc.stderr)["error"])

    def test_check_leaks_passes_clean_text_and_flags_identities_and_custom_terms(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            clean = root / "peer-draft-845d211a.md"
            clean.write_text("# Peer Candidate Draft 845d211a\nUses WAL frames and BLAKE3.\n", encoding="utf-8")
            ok = run_tool("check-leaks", str(clean))
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            self.assertEqual(json.loads(ok.stdout)["leaks"], [])

            dirty = root / "salvage.md"
            dirty.write_text(
                "Seat 2 (claude-opus-5.5) ran via intent-bridge as agent-8bab3ec7-600e-4ff4-aa5f-f23cedf4ac09.\n"
                "SecretProjectX note.\n",
                encoding="utf-8",
            )
            bad = run_tool("check-leaks", "--forbid", r"SecretProjectX", str(dirty))
            self.assertEqual(bad.returncode, 1, bad.stdout + bad.stderr)
            leaks = json.loads(bad.stdout)["leaks"]
            rules = {item["rule"] for item in leaks}
            self.assertTrue({"seat_label", "model_or_vendor", "adapter_hint", "agent_id", "custom"} <= rules, rules)

    def test_check_paired_verifies_conservation_exact_rank_and_catches_marginal_subtraction(self) -> None:
        # 41 samples where p95 is sorted[38] (ceil(0.95 * 41) - 1 == 38).
        samples = []
        for i in range(41):
            obs = 100 + i * 10
            extra = 500 if i < 38 else 50  # Inverse correlation so T_p95 - obs_p95 != paired (T - obs)_p95
            total = obs + extra
            samples.append({"index": i, "total": total, "sub_stages": [obs, extra], "observation": obs})
        sorted_totals = sorted(s["total"] for s in samples)
        sorted_residuals = sorted(s["total"] - s["observation"] for s in samples)
        t_p95 = sorted_totals[38]
        obs_p95 = sorted(s["observation"] for s in samples)[38]
        paired_res_p95 = sorted_residuals[38]
        self.assertNotEqual(t_p95 - obs_p95, paired_res_p95)

        good_payload = {
            "windows": [{
                "name": "arm_f_5k",
                "expected_samples": 41,
                "quantile": 0.95,
                "reported_quantile": t_p95,
                "reported_residual_quantile": paired_res_p95,
                "samples": samples,
            }],
        }
        ok = run_tool("check-paired", stdin=json.dumps(good_payload))
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        self.assertTrue(json.loads(ok.stdout)["ok"])

        # Mutant 1: marginal quantile subtraction instead of paired residual.
        bad_marginal = json.loads(json.dumps(good_payload))
        bad_marginal["windows"][0]["reported_residual_quantile"] = t_p95 - obs_p95
        res1 = run_tool("check-paired", stdin=json.dumps(bad_marginal))
        self.assertEqual(res1.returncode, 1, res1.stdout + res1.stderr)
        self.assertTrue(any("residual" in e for e in json.loads(res1.stdout)["errors"]))

        # Mutant 2: dropped outlier sample (40 instead of expected 41).
        bad_drop = json.loads(json.dumps(good_payload))
        bad_drop["windows"][0]["samples"].pop()
        res2 = run_tool("check-paired", stdin=json.dumps(bad_drop))
        self.assertEqual(res2.returncode, 1, res2.stdout + res2.stderr)
        self.assertTrue(any("expected 41" in e for e in json.loads(res2.stdout)["errors"]))

        # Mutant 3: sub-stage sum breaks conservation.
        bad_sum = json.loads(json.dumps(good_payload))
        bad_sum["windows"][0]["samples"][0]["sub_stages"][0] += 1
        res3 = run_tool("check-paired", stdin=json.dumps(bad_sum))
        self.assertEqual(res3.returncode, 1, res3.stdout + res3.stderr)
        self.assertTrue(any("sub_stages sum" in e for e in json.loads(res3.stdout)["errors"]))


if __name__ == "__main__":
    unittest.main()
