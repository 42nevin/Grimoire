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


def sample():
    now = int(time.time())
    return dict(workspace="demo", note="sample", round="one", owner="lead", operator="tester",
                attempt="a", window="window-1", session="s1", worktree="/work/jobs/demo",
                mode="verified", line="Use named intent-bridge MCP tools (direct or Magpie Hub, no run_code) to claim and follow handoff sample in /work/jobs/demo. No repo writes.",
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

    def test_magpie_namespaced_tools_do_not_require_run_code(self):
        c = self.d["client"]
        c.update(direct=["mcp__magpie__intent_bridge__"+name for name in c["direct"]])
        self.assertEqual(launch.client_status(c,"s1")["status"], "ready")
        self.stage()
        self.assertEqual(self.run_step("spend")["action"], "click-once")

    def test_no_union_across_multiple_partial_surfaces(self):
        c = self.d["client"]
        c["direct"] = ["read_handoff", "claim_handoff", "intent_bridge__read_notes", "intent_bridge__settle_handoff"]
        self.blocked()

    def test_hub_with_named_tools_and_broker_uses_only_names(self):
        c = self.d["client"]
        c.update(direct=["run_code"]+["intent-bridge__"+name for name in c["direct"]])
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

    @unittest.skipUnless(shutil.which("zsh"), "requires zsh")
    def test_resolve_from_zsh_without_lcu_on_path(self):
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
        proc = subprocess.run([shutil.which("zsh"),"-fc",'exec "$1" "$2" resolve --skill "$3"', "test",
                               sys.executable, launch.__file__, str(alias)], capture_output=True,
                              text=True, env={"HOME":str(root),"PATH":"/bin:/usr/bin"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), {"root":str(root.resolve()),"lcu":str(exe.resolve())})
