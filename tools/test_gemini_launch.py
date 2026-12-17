"""Synthetic evidence only. No GUI, daemon, model, or network."""
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

if __package__:
    from tools import gemini_launch as launch
else:
    import gemini_launch as launch


def listed_client():
    return dict(app="Gemini.app", session="s1", route="hub", status="active", version=2,
                direct=["list_mcp", "execute_mcp"],
                list_mcp=dict(session="s1", server="magpie", ok=True, tools=[
                    "intent-bridge__read_handoff", "intent-bridge__claim_handoff",
                    "intent-bridge__read_notes", "intent-bridge__settle_handoff", "run_code"]))


def on_demand_client(server="magpie"):
    client = listed_client()
    client["server"] = server
    prefix = server + ":" if server.startswith("custom_local_mcp__") else ""
    client["direct"] = [prefix + "find_tools", prefix + "call_tool", prefix + "run_code"]
    client["find_tools"] = dict(client.pop("list_mcp"), server=server)
    return client


def hub_registration(server="magpie-hub"):
    prefix = server + ":" if server.startswith("custom_local_mcp__") else ""
    return dict(app="Gemini.app", route="hub", status="enabled", server=server, bridge="intent-bridge",
                handles=[prefix + "find_tools", prefix + "call_tool"])


def sample():
    now = int(time.time())
    return dict(workspace="demo", note="sample", round="one", owner="lead", operator="tester",
                attempt="a", window="window-1", session="s1", worktree="/work/jobs/demo",
                mode="verified", line=(
                    "On magpie use named MCP tools: read_handoff, claim_handoff, read_notes, settle_handoff. "
                    "Read, verify owner and folder, claim once and follow handoff sample in /work/jobs/demo. "
                    "Read planned noteIds batches sequentially on that claim; block on missing IDs, truncation or client omissions. "
                    "Stop on missing tools, denial or failed claim. No run_code, CLI, shell or repo writes."),
                eligible=True, briefApproved=True, ownerActive=True, serverPassed=True,
                grant=dict(issuer="principal", hostPolicy="bounded-lcu", app="Gemini.app",
                           operator="tester", window="window-1", scope="one-send", start=now-2, expires=now+90),
                client=dict(app="Gemini.app", session="s1", route="hub", status="active",
                            version=2, direct=["read_handoff","claim_handoff","read_notes","settle_handoff"]),
                ui=dict(window="window-1", task=True, composer="", modal=False, takeover=False,
                        settings="current", taskModel="example", chatEffort="high",
                        healthy=True, completeMenu=True, allFiles="absent", approved=["/work/jobs"],
                        checked=["/work/jobs"], listed=["/work/jobs"], enabled=True))


class SyntheticLaunch(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "attempts.db"
        self.d = sample()

    def run_step(self, op, **changes):
        return launch.transition(self.db, op, dict(self.d, **changes))

    def stage(self):
        self.assertEqual(self.run_step("stage")["action"], "stage")
        self.d["ui"]["composer"] = self.d["line"]

    def blocked(self, op="stage", **changes):
        with self.assertRaises(launch.Hold):
            self.run_step(op, **changes)

    def two_stage(self, server="magpie-hub"):
        self.d.pop("client")
        self.d.update(mode="two-stage", twoStageApproved=True, registration=hub_registration(server))

    def run_cli(self, op, expected=0, **changes):
        proc = subprocess.run([sys.executable, "-B", "-I", launch.__file__, op],
                              input=json.dumps(dict(self.d, **changes)), text=True,
                              env={"HOME": str(self.db.parent)}, capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, expected, proc.stderr or proc.stdout)
        return json.loads(proc.stdout)

    def test_two_stage_hidden_task_is_not_ready_but_can_send_one_discovery_first_line(self):
        self.two_stage()
        self.assertEqual(self.run_cli("client", 1)["status"], "unknown")
        self.assertNotIn("line", self.run_cli("trigger", 1, mode="verified"))
        line = self.d["line"] = self.run_cli("trigger")["line"]
        self.assertTrue(line.isascii() and line.isprintable())
        self.assertLess(line.index("find_tools"), line.index("read_handoff"))
        self.assertLess(line.index("settle_handoff"), line.index("call_tool(name, arguments)"))
        for part in ("magpie-hub", "all four", "intent-bridge__read_handoff", "intent-bridge__claim_handoff",
                     "intent-bridge__read_notes", "intent-bridge__settle_handoff", "sample", "/work/jobs/demo",
                     "no retry", "claim once", "sequentially", "settle once", "No run_code"):
            self.assertIn(part, line)
        self.assertNotIn("list_mcp", line)
        self.run_cli("stage", 1, line=line.replace("find_tools", "run_code"))
        self.assertEqual(self.run_cli("stage"), {"action": "stage"})
        state = self.run_cli("status")
        binding = state["binding"]
        self.assertEqual((binding["mode"], binding["route"], binding["server"], binding["namespace"]),
                         ("two-stage", "hub", "magpie-hub", "intent-bridge__"))
        self.assertNotIn(line, json.dumps(state))
        self.d["ui"]["composer"] = line
        self.assertEqual(self.run_cli("spend"), {"action": "click-once"})
        self.assertEqual(self.run_cli("status")["stage"], "uncertain")
        self.run_cli("spend", 1)
        self.d["ui"]["composer"] = ""
        self.run_cli("stage", 1, mode="literal", literalApproved=True, attempt="retry")

    def test_two_stage_requires_approval_server_and_registered_on_demand_pair(self):
        self.two_stage()
        reg = self.d["registration"]
        for missing in ("twoStageApproved", "registration", "serverPassed"):
            with self.subTest(missing=missing), self.assertRaises(launch.Hold):
                launch.compile_trigger({k: v for k, v in self.d.items() if k != missing})
        for change in (dict(twoStageApproved=1), dict(serverPassed=False), dict(registration=None),
                       dict(mode="literal", literalApproved=True), dict(session=""),
                       dict(note="spec"), dict(worktree="/a\nb")):
            with self.subTest(change=change), self.assertRaises(launch.Hold):
                launch.compile_trigger(dict(self.d, **change))
        for change in (dict(app="other"), dict(route="stdio"), dict(status="disabled"),
                       dict(server="other"), dict(bridge="other"), dict(handles=["find_tools", "run_code"]),
                       dict(handles=["find_tools", "execute_mcp"]), dict(handles=["list_mcp", "execute_mcp"])):
            with self.subTest(change=change), self.assertRaises(launch.Hold):
                launch.compile_trigger(dict(self.d, registration=dict(reg, **change)))

    def test_two_stage_cannot_mask_existing_negative_or_cross_task_evidence(self):
        self.two_stage()
        client = on_demand_client("magpie-hub")
        listing = client.pop("find_tools")
        self.d["line"] = self.run_cli("trigger", client=client)["line"]
        self.assertEqual(self.run_cli("client", 1, client=client)["status"], "discovery-required")
        self.assertNotIn("next", self.run_cli("client", 1, client=dict(client, server="magpie")))
        for change in (dict(status="disconnected"), dict(status="not-registered"), dict(version=1),
                       dict(session="old"), dict(server="magpie"), dict(direct=["run_code"]),
                       dict(find_tools=dict(listing, ok=False)), dict(find_tools=dict(listing, tools=[]))):
            with self.subTest(change=change):
                self.blocked(client=dict(client, **change))
        self.d["client"] = client
        self.stage()
        self.blocked("spend", client=dict(client, status="disabled"))
        self.assertEqual(self.run_step("spend")["action"], "click-once")

    def test_two_stage_binds_local_connector_and_preserves_shared_spend_gates(self):
        server = "custom_local_mcp__magpie-hub-a1b2c3"
        self.two_stage(server)
        self.d["grant"]["scope"] = "standing"
        line = self.d["line"] = self.run_cli("trigger")["line"]
        self.assertIn(server + ":find_tools", line)
        self.assertIn(server + ":call_tool", line)
        self.blocked(ui=dict(self.d["ui"], composer="draft"))
        self.blocked(ui=dict(self.d["ui"], settings="pinned", requiredModel="example", requiredEffort="high"))
        self.stage()
        other = hub_registration("custom_local_mcp__magpie-hub-d4e5f6")
        other_line = self.run_cli("trigger", registration=other)["line"]
        self.blocked("spend", registration=other, line=other_line, ui=dict(self.d["ui"], composer=other_line))
        self.blocked("spend", registration=dict(other, server=server))
        self.blocked("spend", mode="literal", literalApproved=True)
        self.blocked("spend", session="other")
        self.blocked("spend", twoStageApproved=False)
        self.blocked("spend", grant={})
        self.blocked("spend", serverPassed=False)
        self.blocked("spend", ui=dict(self.d["ui"], allFiles="on"))
        self.assertFalse(self.run_step("status")["spent"])
        self.assertEqual(self.run_step("spend")["action"], "click-once")

    def test_two_stage_discovery_requires_one_matching_result_and_cannot_rearm(self):
        self.two_stage()
        self.d["line"] = self.run_cli("trigger")["line"]
        self.stage()
        self.run_step("spend")
        client = on_demand_client("magpie-hub")
        listing = client["find_tools"]
        self.assertEqual(self.run_cli("client", client=client)["status"], "ready")
        direct = dict(client, direct=listing["tools"])
        del direct["find_tools"]
        native = dict(direct, direct=["list_mcp", "execute_mcp"], list_mcp=listing)
        for invalid in (on_demand_client("magpie"), native, direct,
                        dict(client, find_tools=dict(listing, session="other")),
                        dict(client, find_tools=dict(listing, truncated=True)),
                        dict(client, find_tools=dict(listing, tools=listing["tools"][1:])),
                        dict(client, find_tools=dict(listing, tools=[n.replace("-", "_") for n in listing["tools"]])),
                        dict(client, find_tools=dict(listing, ok=False))):
            with self.subTest(client=invalid):
                status, _ = launch.task_evidence(dict(self.d, client=invalid))
                self.assertNotEqual(status["status"], "ready")
        self.blocked("spend")
        self.d["ui"]["composer"] = ""
        self.blocked("stage", attempt="second")

    def test_unknown_route_no_downgrade_but_explicit_literal_works(self):
        self.d.pop("client")
        self.blocked()
        self.d.update(mode="literal", line="Send only this.", serverPassed=False)
        self.blocked()
        self.d.update(literalApproved=True)
        self.stage()
        self.assertEqual(self.run_step("spend")["action"], "click-once")

    def test_client_bound_not_just_installed_or_visible_hub(self):
        for change, status in [
            ({"status":"disconnected"}, "disconnected"), ({"status":"disabled"}, "disabled"),
            ({"status":"not-registered"}, "not-registered"), ({"direct":None}, "unknown"),
            ({"version":1}, "wrong-version"), ({"session":"another"}, "unknown"),
            ({"direct": ["run_code"]}, "broker-only"),
            ({"direct": ["read_handoff","claim_handoff","read_note","settle_handoff"]}, "missing-tools"),
            ({"direct":[]}, "missing-tools"), ({"route":"stdio"}, "ready"), ({}, "ready")]:
            with self.subTest(change=change):
                c = dict(self.d["client"], **change)
                self.assertEqual(launch.client_status(c, "s1")["status"], status)

    def test_hub_broker_even_with_catalog_is_not_a_named_tool(self):
        c = self.d["client"]
        c.update(hubTools=["intent_bridge__"+name for name in c["direct"]], direct=["run_code"])
        self.blocked()

    def test_hub_pair_is_a_discovery_step_not_a_send_permit(self):
        client = on_demand_client()
        client["hubTools"] = client.pop("find_tools")["tools"]
        result = launch.client_status(client, "s1")
        self.assertEqual(result["status"], "discovery-required")
        self.assertEqual(result["next"], "find_tools")
        self.blocked(client=client)

    def test_hub_on_demand_uses_named_calls_without_gemini_native_discovery(self):
        client = on_demand_client("magpie-hub")
        result = launch.client_status(client, "s1")
        self.assertEqual(result["status"], "ready")
        self.assertEqual((result["discovery"], result["invoker"]), ("find_tools", "call_tool"))
        line = launch.verified_trigger(self.d, result)
        self.assertTrue(line.isascii() and line.isprintable())
        self.assertLess(line.index("find_tools"), line.index("call_tool"))
        self.assertIn("call_tool(name, arguments)", line)
        self.assertNotIn("list_mcp", line)
        self.assertNotIn("execute_mcp", line)
        self.assertIn("No run_code", line)

    def test_local_hub_trigger_and_one_spend_pin_the_connector_instance(self):
        server = "custom_local_mcp__magpie-hub-a1b2c3"
        self.d["client"] = on_demand_client(server)
        proc = subprocess.run([sys.executable, launch.__file__, "trigger"],
                              input=json.dumps(self.d), capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        line = self.d["line"] = json.loads(proc.stdout)["line"]
        self.assertIn(server + ":find_tools", line)
        self.assertIn(server + ":call_tool", line)
        self.assertIn("intent-bridge__read_handoff, intent-bridge__claim_handoff, "
                      "intent-bridge__read_notes, intent-bridge__settle_handoff", line)
        self.stage()
        self.blocked("spend", client=on_demand_client(server.replace("a1b2c3", "d4e5f6")))
        self.assertEqual(self.run_step("spend")["action"], "click-once")
        self.blocked("spend")

    def test_hub_pair_cannot_cross_connector_instances(self):
        client = on_demand_client("custom_local_mcp__magpie-hub-a1b2c3")
        client["direct"][1] = client["direct"][1].replace("a1b2c3", "d4e5f6")
        self.assertEqual(launch.client_status(client, "s1")["status"], "unknown")

    def test_hub_denial_cannot_fall_back_to_visible_names_or_native_discovery(self):
        client = on_demand_client()
        client["direct"].extend(self.d["client"]["direct"] + ["list_mcp", "execute_mcp"])
        client["find_tools"]["ok"] = False
        result = launch.client_status(client, "s1")
        self.assertEqual(result["status"], "discovery-failed")
        self.assertNotIn("next", result)
        self.blocked(client=client)

    def test_hub_result_cannot_borrow_a_name_from_direct_or_another_prefix(self):
        client = on_demand_client()
        client["direct"].append("intent-bridge__read_notes")
        client["find_tools"]["tools"][2] = "intent_bridge__read_notes"
        result = launch.client_status(client, "s1")
        self.assertEqual(result["status"], "missing-tools")
        self.assertEqual(result["missing"], ["read_notes"])

    def test_hub_finder_does_not_mix_with_native_discovery(self):
        client = on_demand_client()
        self.assertEqual(launch.client_status(client, "s1")["status"], "ready")
        client["direct"] += ["list_mcp", "execute_mcp"]
        self.assertEqual(launch.client_status(client, "s1")["invoker"], "call_tool")
        client["list_mcp"] = listed_client()["list_mcp"]
        self.assertEqual(launch.client_status(client, "s1")["status"], "unknown")

    def test_direct_names_need_no_probe_even_when_both_pairs_are_present(self):
        client = self.d["client"]
        client["direct"].extend(["list_mcp", "execute_mcp", "find_tools", "call_tool"])
        self.stage()
        self.assertEqual(self.run_step("spend")["action"], "click-once")

    def test_hub_listing_cannot_authorize_other_sessions_servers_or_executors(self):
        client = on_demand_client()
        listing = client["find_tools"]
        self.assert_no_trigger(dict(client, route="stdio", server="intent-bridge",
                                    find_tools=dict(listing, server="intent-bridge", tools=self.d["client"]["direct"])))
        self.assert_no_trigger(on_demand_client("other"))
        self.assert_no_trigger(dict(client, direct=["find_tools", "run_code"]))
        self.assert_no_trigger(dict(client, direct=["find_tools", "execute_mcp"]))
        self.assert_no_trigger(dict(client, find_tools=dict(listing, server="magpie-hub")))
        self.assert_no_trigger(dict(client, find_tools=dict(listing, session="old")))
        self.assert_no_trigger(dict(client, find_tools=dict(listing, ok=1)))
        self.assert_no_trigger(dict(client, find_tools=dict(listing, tools=None)))
        self.assert_no_trigger(dict(client, find_tools=dict(listing, tools=self.d["client"]["direct"])))

    def assert_no_trigger(self, client):
        with self.subTest(client=client), self.assertRaises(launch.Hold):
            launch.verified_trigger(self.d, launch.client_status(client, "s1"))

    def test_native_discovery_is_not_a_missing_registration_or_a_send_permit(self):
        client = listed_client()
        client["hubTools"] = client.pop("list_mcp")["tools"]
        result = launch.client_status(client, "s1")
        self.assertEqual(result["status"], "discovery-required")
        self.assertEqual(result["next"], "list_mcp")
        self.blocked(client=client)

    def test_client_prefixed_pair_is_not_mixed_with_bare_handles(self):
        client = dict(listed_client(), direct=["client:list_mcp", "client:execute_mcp"])
        result = launch.client_status(client, "s1")
        self.assertEqual(result["status"], "ready")
        line = launch.verified_trigger(self.d, result)
        self.assertIn("client:list_mcp", line)
        self.assertIn("client:execute_mcp", line)
        client["direct"] = ["client:list_mcp", "execute_mcp"]
        self.assertNotEqual(launch.client_status(client, "s1")["status"], "ready")

    def test_discovery_timeout_stops_without_asking_for_another_call(self):
        client = listed_client()
        client["list_mcp"].update(ok=False, reason="timeout")
        result = launch.client_status(client, "s1")
        self.assertEqual(result["status"], "discovery-failed")
        self.assertNotIn("next", result)
        with self.assertRaises(launch.Hold):
            launch.verified_trigger(self.d, result)

    def test_pending_discovery_does_not_guess_a_protocol_version(self):
        client = listed_client()
        del client["version"], client["list_mcp"]
        result = launch.client_status(client, "s1")
        self.assertEqual(result["status"], "discovery-required")
        self.assertNotIn("version", result)

    def test_untrusted_catalog_cannot_be_used_to_generate_a_trigger(self):
        client = listed_client()
        client["hubTools"] = client.pop("list_mcp")["tools"]
        proc = subprocess.run([sys.executable, launch.__file__, "trigger"],
                              input=json.dumps(dict(self.d, client=client)), capture_output=True, text=True)
        self.assertEqual(proc.returncode, 1)
        self.assertNotIn("line", json.loads(proc.stdout))

    def test_native_hub_roundtrip_pins_exact_exposed_names(self):
        self.d["client"] = listed_client()
        proc = subprocess.run([sys.executable, launch.__file__, "trigger"],
                              input=json.dumps(self.d), capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        line = json.loads(proc.stdout)["line"]
        self.assertTrue(line.isascii() and line.isprintable())
        self.assertLess(line.index("list_mcp"), line.index("execute_mcp"))
        self.assertIn("magpie", line)
        self.assertIn("intent-bridge__read_handoff", line)
        self.assertIn("intent-bridge__claim_handoff", line)
        self.assertIn("intent-bridge__read_notes", line)
        self.assertIn("intent-bridge__settle_handoff", line)
        self.assertIn("No run_code", line)
        self.d["line"] = line
        self.stage()
        self.assertEqual(self.run_step("spend")["action"], "click-once")

    def test_native_stdio_stays_on_its_own_server(self):
        client = listed_client()
        client["route"] = "stdio"
        client["list_mcp"].update(server="intent-bridge", tools=self.d["client"]["direct"])
        result = launch.client_status(client, "s1")
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["namespace"], "")
        self.assertEqual(result["invoker"], "execute_mcp")

    def test_native_listing_cannot_be_reused_across_server_session_or_denial(self):
        client = listed_client()
        for change in (dict(session="old"), dict(server="other"), dict(ok=False), dict(ok=1),
                       dict(tools=None), dict(tools=self.d["client"]["direct"]), dict(tools=["run_code"])):
            with self.subTest(change=change):
                observed = dict(client, list_mcp=dict(client["list_mcp"], **change))
                self.assertNotEqual(launch.client_status(observed, "s1")["status"], "ready")

    def test_native_listing_requires_native_executor_not_a_code_runner(self):
        client = dict(listed_client(), direct=["list_mcp", "run_code"])
        self.assertNotEqual(launch.client_status(client, "s1")["status"], "ready")

    def test_explicit_wrong_server_cannot_be_relabeled_as_magpie(self):
        client = dict(self.d["client"], server="other")
        self.assertNotEqual(launch.client_status(client, "s1")["status"], "ready")

    def test_trigger_never_converts_literal_delivery_into_a_claim_instruction(self):
        result = launch.client_status(listed_client(), "s1")
        with self.assertRaises(launch.Hold):
            launch.verified_trigger(dict(self.d, mode="literal", literalApproved=True), result)

    def test_trigger_rejects_substituted_note_and_multiline_path(self):
        result = launch.client_status(listed_client(), "s1")
        with self.assertRaises(launch.Hold):
            launch.verified_trigger(dict(self.d, note="spec"), result)
        with self.assertRaises(launch.Hold):
            launch.verified_trigger(dict(self.d, worktree="/work/jobs/demo\nother"), result)

    def test_partial_native_result_does_not_borrow_from_direct_or_an_alias(self):
        client = listed_client()
        client["direct"].append("intent-bridge__read_handoff")
        client["list_mcp"]["tools"][0] = "intent_bridge__read_handoff"
        result = launch.client_status(client, "s1")
        self.assertEqual(result["status"], "missing-tools")
        self.assertEqual(result["missing"], ["read_handoff"])

    def test_wrong_route_or_spelling_cannot_spend_a_reservation(self):
        client = listed_client()
        self.d["client"] = client
        self.d["line"] = launch.verified_trigger(self.d, launch.client_status(client, "s1"))
        self.blocked(line=self.d["line"].replace("intent-bridge__", "intent_bridge__"))
        self.stage()
        exposed = client["list_mcp"]["tools"]
        direct = dict(client, direct=exposed)
        del direct["list_mcp"]
        self.blocked("spend", client=direct)
        self.blocked("spend", client=dict(self.d["client"], route="stdio"))
        self.assertFalse(self.run_step("status")["spent"])

    def test_magpie_namespaced_tools_do_not_require_run_code(self):
        c = self.d["client"]
        c.update(direct=["mcp__magpie__intent_bridge__"+name for name in c["direct"]])
        self.assertEqual(launch.client_status(c,"s1")["status"], "ready")
        self.d["line"] = launch.verified_trigger(self.d, launch.client_status(c, "s1"))
        self.stage()
        self.assertEqual(self.run_step("spend")["action"], "click-once")

    def test_no_union_across_multiple_partial_surfaces(self):
        c = self.d["client"]
        c["direct"] = ["read_handoff", "claim_handoff", "intent_bridge__read_notes", "intent_bridge__settle_handoff"]
        self.blocked()

    def test_hub_with_named_tools_and_broker_uses_only_names(self):
        c = self.d["client"]
        c.update(direct=["run_code"]+["intent-bridge__"+name for name in c["direct"]])
        self.d["line"] = launch.verified_trigger(self.d, launch.client_status(c, "s1"))
        self.stage()
        self.assertEqual(self.run_step("status")["binding"]["namespace"], "intent-bridge__")

    def test_generic_runner_or_other_server_is_not_bridge_evidence(self):
        c = self.d["client"]
        c.update(hubTools=["other__"+name for name in c["direct"]], direct=["run_code"])
        self.blocked()
        c.update(hubTools=["intent_bridge__"+name for name in launch.BRIDGE_WORKER_TOOLS], route="stdio")
        self.blocked()

    def test_no_mid_attempt_switch_from_direct_to_broker(self):
        self.stage()
        c = self.d["client"]
        c.update(hubTools=["intent_bridge__"+name for name in c["direct"]], direct=["run_code"])
        self.blocked("spend")

    def test_no_credentials_or_unrelated_tools_in_diagnostic(self):
        client = dict(self.d["client"], direct=["secret"], credential="secret")
        status = launch.client_status(client, "s1")
        self.assertNotIn("secret", json.dumps(status))
        self.assertIn("read_handoff", status["missing"])

    def test_missing_binding_or_expired_consent(self):
        self.blocked(eligible=False)
        self.blocked(ownerActive=False)
        self.blocked(grant={})
        self.blocked(grant=dict(self.d["grant"], expires=1))
        self.blocked(grant=dict(self.d["grant"], hostPolicy="unsupported"))
        self.blocked(grant=dict(self.d["grant"], issuer="pm"))

    def test_standing_grant_skips_expiry_while_preserving_single_spend_and_safety(self):
        standing = dict(issuer="principal", hostPolicy="bounded-lcu", app="Gemini.app",
                        operator="tester", window="window-1", scope="standing")
        self.blocked(grant=dict(standing, issuer="pm"))
        self.d["grant"] = standing
        self.stage()
        status = self.run_step("status")
        self.assertEqual(status["binding"]["scope"], "standing")
        self.assertIsNone(status["binding"]["expires"])
        self.d["ui"]["composer"] = self.d["line"]
        self.assertEqual(self.run_step("spend")["action"], "click-once")
        self.blocked("spend")
        self.blocked("stage", attempt="b")

    def test_live_lease_required_on_lease_host(self):
        self.d["grant"].update(hostPolicy="lease")
        self.blocked()
        self.d["grant"].update(leaseActive=True, leaseId="test-lease")
        self.stage()

    def test_chat_effort_is_not_task_effort(self):
        self.d["ui"].update(settings="pinned", requiredModel="example", requiredEffort="high")
        self.blocked()
        self.d["ui"]["taskEffort"] = "high"
        self.stage()

    def test_current_settings_grant_accepts_unobservable_effort(self):
        self.stage()
        self.assertIsNone(self.run_step("status")["binding"]["taskEffort"])

    def test_checked_row_must_be_visible_and_preapproved(self):
        self.d["ui"]["listed"] = []
        self.blocked()

    def test_stopped_is_not_release_acknowledged(self):
        self.stage()
        stop = dict(origin=time.time_ns(), stage="stopped", evidence="grant-expired")
        self.assertTrue(self.run_step("event", **stop)["changed"])
        self.assertFalse(self.run_step("status")["releaseAcknowledged"])
        self.blocked("spend")

    def test_session_switch_consumes_no_click(self):
        self.stage()
        self.blocked("spend", client=dict(self.d["client"], session="s2"))
        self.assertFalse(self.run_step("status")["spent"])

    def test_second_operator_cannot_stage_or_spend(self):
        self.stage()
        self.blocked("stage", operator="manual", attempt="b")
        self.blocked("spend", operator="manual", grant=dict(self.d["grant"], operator="manual"))

    def test_unknown_approval_or_malformed_folder_is_not_a_list(self):
        self.d["ui"].update(approved="/work/jobs", checked="/work/jobs")
        self.blocked()

    def test_grant_does_not_extend_on_repeat(self):
        self.stage()
        self.d["grant"]["expires"] += 300
        self.blocked("spend")

    def test_draft_residue_requires_exact_prior_ownership_and_authority(self):
        self.d["ui"]["composer"] = "@"
        self.blocked()
        self.d["fragment"] = dict(operator="tester", window="window-1", session="s1", attempt="a",
                                  initialEmpty=True, unchanged=True, text="@", replacementApproved=True)
        self.d["ui"]["composer"] = "@user"
        self.blocked()
        self.d["ui"]["composer"] = "@"
        self.assertEqual(self.run_step("stage")["action"], "replace-fragment")

    def test_folder_preference_and_collision(self):
        ui = self.d["ui"]
        ui.update(checked=["/work/jobs/demo-copy"], listed=["/work/jobs","/work/jobs/demo","/work"],
                  approved=["/work/jobs","/work/jobs/demo","/work","/work/jobs/demo-copy"])
        self.assertEqual(launch.folder(ui,self.d["worktree"]), "/work/jobs/demo")
        ui["listed"].remove("/work/jobs/demo")
        self.assertEqual(launch.folder(ui,self.d["worktree"]), "/work/jobs")
        ui.update(listed=["/work/jobs/demo-copy"])
        self.blocked()

    def test_changed_ui_after_staging(self):
        self.stage()
        initial = self.d["ui"]
        for change in [dict(modal=True), dict(healthy=False), dict(window="other"), dict(composer="@"),
                       dict(composer=self.d["line"]+"\n"), dict(completeMenu=False), dict(allFiles="on"),
                       dict(allFiles="unknown"), dict(enabled=False), dict(takeover=True)]:
            with self.subTest(change=change):
                self.blocked("spend", ui=dict(initial, **change))

    def test_race_consumes_before_click_and_crash_cannot_rearm(self):
        self.stage()
        def click(_):
            try:
                return self.run_step("spend")["action"]
            except launch.Hold:
                return "hold"
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(click, range(2)), ["hold","click-once"])
        state = self.run_step("status")
        self.assertTrue(state["spent"])
        self.assertEqual(state["stage"], "uncertain")
        self.blocked("spend")
        self.blocked("stage", attempt="b", operator="manual", round="two")

    def test_stale_events_and_duplicate_updates_are_inert(self):
        self.stage()
        self.run_step("spend")
        now = time.time_ns()
        event = dict(origin=now, evidence="submitted-turn", stage="observed")
        self.assertTrue(self.run_step("event", **event)["changed"])
        self.assertFalse(self.run_step("event", **event)["changed"])
        self.assertFalse(self.run_step("event", origin=now-1, stage="ready")["changed"])
        self.assertFalse(self.run_step("event", attempt="old", origin=now+1, stage="ready")["changed"])
        self.assertEqual(self.run_step("status")["stage"], "observed")

    def test_manual_takeover_fences_other_operators(self):
        self.stage()
        self.run_step("takeover")
        self.blocked("spend")
        self.assertTrue(self.run_step("status")["spent"])

    def test_takeover_before_staging_fences_pending_operator(self):
        self.run_step("takeover")
        self.blocked()

    def test_lease_acknowledgement_is_correlated(self):
        self.d["grant"].update(hostPolicy="lease", leaseActive=True, leaseId="test")
        self.stage()
        self.run_step("event", stage="stopped", origin=time.time_ns())
        self.run_step("event", stage="released", origin=time.time_ns(), leaseId="other", evidence="host-ack")
        self.assertFalse(self.run_step("status")["releaseAcknowledged"])
        self.run_step("event", stage="released", origin=time.time_ns(), leaseId="test", evidence="host-ack")
        self.assertTrue(self.run_step("status")["releaseAcknowledged"])

    def test_rejected_preflight_can_resume_when_evidence_changes(self):
        self.blocked(serverPassed=False)
        self.stage()
        self.assertEqual(self.run_step("spend")["action"], "click-once")

    def test_literal_not_exempt_from_draft_protection(self):
        self.d.update(mode="literal", line="Literal", literalApproved=True)
        self.d["ui"].update(composer="user draft")
        self.blocked()

    def resolve_fixture(self):
        root = self.db.parent
        skill = root / "skills/gemini-visual-launch/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.touch()
        (root / "tools").mkdir()
        (root / "tools/deploy_local.py").touch()
        exe = root / ".local/share/lcu/current/bin/lcu"
        exe.parent.mkdir(parents=True)
        exe.touch(mode=0o700)
        alias = root / "alias"
        alias.symlink_to(skill)
        return root, alias, exe

    def test_resolve_in_isolated_python_ignores_cwd_deploy_local(self):
        root, alias, exe = self.resolve_fixture()
        proc = subprocess.run(
            [sys.executable, "-B", "-I", launch.__file__, "resolve", "--skill", alias, "--lcu", exe],
            cwd=root / "tools", capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), {"root": str(root.resolve()), "lcu": str(exe.resolve())})

    @unittest.skipUnless(shutil.which("zsh"), "requires zsh")
    def test_resolve_from_zsh_without_lcu_on_path(self):
        root, alias, exe = self.resolve_fixture()
        proc = subprocess.run([shutil.which("zsh"),"-fc",'exec "$1" "$2" resolve --skill "$3"', "test",
                               sys.executable, launch.__file__, str(alias)], capture_output=True,
                              text=True, env={"HOME":str(root),"PATH":"/bin:/usr/bin"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), {"root":str(root.resolve()),"lcu":str(exe.resolve())})
