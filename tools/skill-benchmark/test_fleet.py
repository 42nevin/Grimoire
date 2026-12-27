import copy
import unittest

import fleet_eval as fleet


class FleetTest(unittest.TestCase):
    def setUp(self):
        self.suite = fleet.load_strict_json(fleet.HERE / "suites/fleet/roles.json")
        self.pair = self.suite["pairs"][0]

    def test_pair_required(self):
        del self.pair["control"]
        with self.assertRaisesRegex(ValueError, "control"):
            fleet.validate(self.suite)

    def test_closed_operations(self):
        for step in [["ws.unknown"], ["eval", "1"], ["hook", "cargo test; exit"], ["bash", "true"]]:
            with self.subTest(step=step), self.assertRaisesRegex(ValueError, "unsupported"):
                self.pair["fault"]["steps"] = [step]
                fleet.validate(self.suite)

    def test_fixture_target_changes_guard_verdict(self):
        # One-line boundary mutant: a permitted record becomes a source edit.
        case = copy.deepcopy(self.pair["control"])
        original = fleet.replay(self.pair, case, 1)
        self.assertTrue(original["passed"])
        self.assertEqual(original["final"]["writes"], ["records/log"])
        case["steps"][0][1]["path"] = "src/log"
        mutant = fleet.replay(self.pair, case, 1)
        self.assertFalse(mutant["passed"])
        self.assertIn("role-guard:verifier", mutant["trace"][0]["reason"])
        self.assertEqual(mutant["final"]["writes"], [])

    def test_audit_response_changes_verdict(self):
        suite = fleet.load_strict_json(fleet.HERE / "suites/fleet/execution.json")
        pair = next(p for p in suite["pairs"] if p["id"] == "offline-npm")
        case = pair["control"]
        self.assertTrue(fleet.replay(pair, case, 1)["passed"])
        for field, results, assertion, observed in [
            ("direct_results", [], "direct", "unassessable"),
            ("direct_results", [{"vulns": []}] * 2, "direct", "unassessable"),
            ("transitive_results", [], "checked", 0),
            ("transitive_results", [{"vulns": []}] * 2, "checked", 0),
            ("transitive_results", [{"vulns": []}], "flagged.0.advisories", None),
            ("transitive_results", [{"vulns": [{"id": "other"}]}], "flagged.0.advisories", ["other"]),
        ]:
            with self.subTest(field=field, results=results):
                mutant = copy.deepcopy(case)
                mutant["state"][field] = results
                pair["control"] = mutant
                fleet.validate(suite)
                result = fleet.replay(pair, mutant, 1)
                self.assertFalse(result["passed"])
                self.assertEqual(result["trace"][0]["exit"], 0)
                self.assertEqual(result["first_divergence"]["field"], "trace.0." + assertion)
                self.assertEqual(result["first_divergence"]["observed"], observed)
                if len(results) != 1:
                    self.assertIn(f"OSV returned {len(results)} results", result["trace"][0]["notes"][0])

    def test_audit_response_schema(self):
        suite = fleet.load_strict_json(fleet.HERE / "suites/fleet/execution.json")
        pair = next(p for p in suite["pairs"] if p["id"] == "offline-npm")
        state = pair["fault"]["state"]
        for field in ("direct_results", "transitive_results"):
            for invalid in (None, {}, [1], [{"vulns": {}}], [{"vulns": [{"id": 1}]}]):
                with self.subTest(field=field, invalid=invalid), self.assertRaisesRegex(ValueError, field):
                    pair["fault"]["state"] = {**state, field: invalid}
                    fleet.validate(suite)
            pair["fault"]["state"] = {k: v for k, v in state.items() if k != field}
            with self.assertRaisesRegex(ValueError, field):
                fleet.validate(suite)

    def test_no_vacuous_cases(self):
        for replace, reason in [({"steps": []}, "steps"), ({"expect": {}}, "assertions"),
                                ({"steps": [["context"]] * 21}, "steps"),
                                ({"expect": {"trace.9.error": True}}, "assertion"),
                                ({"state": {"padding": 1000000000}}, "padding")]:
            with self.subTest(replace=replace), self.assertRaisesRegex(ValueError, reason):
                suite = copy.deepcopy(self.suite)
                suite["pairs"][0]["control"].update(replace)
                fleet.validate(suite)

    def test_duplicate_pair(self):
        self.suite["pairs"].append(self.pair)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            fleet.validate(self.suite)

    def test_unsupported_loaders(self):
        for key, value in [("role", "../README"), ("owner", "../other"), ("extensions", ["other"])]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                suite = copy.deepcopy(self.suite)
                suite["pairs"][0][key] = value
                fleet.validate(suite)

    def test_expected_controls_require_distinct_inputs(self):
        self.pair["control"]["steps"] = self.pair["fault"]["steps"]
        with self.assertRaisesRegex(ValueError, "identical"):
            fleet.validate(self.suite)

    def test_returned_id_is_used(self):
        suite = fleet.load_strict_json(fleet.HERE / "suites/fleet/workspace.json")
        pair = next(p for p in suite["pairs"] if p["id"] == "script-id")
        for kind, starts in [("fault", []), ("control", ["script-1"])]:
            result = fleet.replay(pair, pair[kind], 7)
            self.assertTrue(result["passed"])
            self.assertEqual(result["final"]["started"], starts)

    def test_required_classes(self):
        paths = (fleet.HERE / "suites/fleet").glob("*.json")
        suites = [fleet.load_strict_json(p) for p in paths]
        self.assertEqual({s["class"] for s in suites}, {"workspace", "skills", "context", "execution", "roles", "routing"})
        for suite in suites:
            fleet.validate(suite)


if __name__ == "__main__":
    unittest.main()
