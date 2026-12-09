#!/usr/bin/env python3
"""Red-to-green tests for tools/headless-exec/headless_hook.py."""

from __future__ import annotations

import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

TOOL_DIR = Path(__file__).resolve().parent
if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))


class HeadlessHookTests(unittest.TestCase):
    def _mock_bins(self, *, rtk_present: bool = True, headless_present: bool = True):
        def fake_which(name: str, *_args: object, **_kwargs: object) -> str | None:
            if name == "headless-run":
                return "/usr/local/bin/headless-run" if headless_present else None
            if name == "rtk":
                return "/usr/local/bin/rtk" if rtk_present else None
            return None

        return fake_which

    def test_composes_with_rtk_idempotently_and_bumps_idle_for_buffered_rtk(self) -> None:
        import headless_hook as hh  # type: ignore[import-not-found]

        with (
            mock.patch.object(hh.shutil, "which", side_effect=self._mock_bins()),
            mock.patch.object(hh, "_rtk_rewrite", return_value="rtk cargo test -p foo"),
        ):
            self.assertEqual(
                hh.rewrite_command("cargo test -p foo"),
                "headless-run --idle-timeout 900 --wall-timeout 900 -- rtk cargo test -p foo",
            )
            self.assertEqual(
                hh.rewrite_command("rtk cargo test -p foo"),
                "headless-run --idle-timeout 900 --wall-timeout 900 -- rtk cargo test -p foo",
            )

    def test_preserves_cd_and_env_prefix_outside_headless_run(self) -> None:
        import headless_hook as hh  # type: ignore[import-not-found]

        with (
            mock.patch.object(hh.shutil, "which", side_effect=self._mock_bins()),
            mock.patch.object(hh, "_rtk_rewrite", return_value="rtk cargo test -- --nocapture"),
        ):
            out = hh.rewrite_command("cd /work/repo && CARGO_NET_OFFLINE=true cargo test -- --nocapture")
            self.assertEqual(
                out,
                "cd /work/repo && CARGO_NET_OFFLINE=true headless-run --idle-timeout 900 --wall-timeout 900 -- rtk cargo test -- --nocapture",
            )

    def test_streaming_commands_and_rtk_bypass_keep_default_idle_timeout(self) -> None:
        import headless_hook as hh  # type: ignore[import-not-found]

        cases = [
            ("python3 -m unittest discover -s tests -v", "headless-run -- python3 -m unittest discover -s tests -v"),
            ("pytest tests/", "headless-run -- pytest tests/"),
            ("npm test", "headless-run -- npm test"),
            ("rtk bypass cargo test -p foo", "headless-run -- rtk bypass cargo test -p foo"),
            ("rtk proxy cargo test -p foo", "headless-run -- rtk proxy cargo test -p foo"),
        ]
        with (
            mock.patch.object(hh.shutil, "which", side_effect=self._mock_bins()),
            mock.patch.object(hh, "_rtk_rewrite", return_value=None),
        ):
            for raw, expected in cases:
                with self.subTest(raw=raw):
                    self.assertEqual(hh.rewrite_command(raw), expected)

    def test_passthrough_for_wrapped_disabled_fast_help_and_compound_commands(self) -> None:
        import headless_hook as hh  # type: ignore[import-not-found]

        passthroughs = [
            "headless-run cargo test -p foo",
            "headless-exec -- cargo test -p foo",
            "HEADLESS_DISABLED=1 cargo test -p foo",
            "git status",
            "ls -la",
            "rg cargo test",
            "python3 -c 'print(\"cargo test\")'",
            "cargo test --help",
            "pytest --version",
            "cargo test | tee out.log",
            "cargo test && echo done",
            "cargo test > out.log",
            "cargo test $(echo p)",
            "cargo test `echo p`",
            "cargo test\necho done",
            "npm run dev",
        ]
        with (
            mock.patch.object(hh.shutil, "which", side_effect=self._mock_bins()),
            mock.patch.object(hh, "_rtk_rewrite", return_value="rtk cargo test"),
        ):
            for raw in passthroughs:
                with self.subTest(raw=raw):
                    self.assertIsNone(hh.rewrite_command(raw))

    def test_fails_open_when_headless_run_or_rtk_missing(self) -> None:
        import headless_hook as hh  # type: ignore[import-not-found]

        with mock.patch.object(hh.shutil, "which", side_effect=self._mock_bins(headless_present=False)):
            self.assertIsNone(hh.rewrite_command("cargo test -p foo"))

        with (
            mock.patch.object(hh.shutil, "which", side_effect=self._mock_bins(rtk_present=False)),
            mock.patch.object(hh, "_rtk_rewrite", side_effect=AssertionError("must not invoke rtk when absent")),
        ):
            self.assertEqual(hh.rewrite_command("cargo test -p foo"), "headless-run -- cargo test -p foo")

        with mock.patch.object(hh.shutil, "which", side_effect=self._mock_bins()), mock.patch.object(
            hh, "_rtk_rewrite", return_value=None
        ):
            self.assertEqual(hh.rewrite_command("cargo test -p foo"), "headless-run -- cargo test -p foo")

    def test_antigravity_adapter_contract(self) -> None:
        import headless_hook as hh  # type: ignore[import-not-found]

        with (
            mock.patch.object(hh.shutil, "which", side_effect=self._mock_bins()),
            mock.patch.object(hh, "_rtk_rewrite", return_value="rtk cargo test -p foo"),
        ):
            out = hh.handle_antigravity(
                json.dumps({"toolCall": {"name": "run_command", "args": {"CommandLine": "cargo test -p foo"}}})
            )
            payload = json.loads(out)
            self.assertEqual(payload["decision"], "allow")
            self.assertEqual(
                payload["overwrite"],
                {"CommandLine": "headless-run --idle-timeout 900 --wall-timeout 900 -- rtk cargo test -p foo"},
            )

            pass_out = hh.handle_antigravity(
                json.dumps({"toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}}})
            )
            self.assertEqual(json.loads(pass_out), {"decision": "allow"})

    def test_codex_adapter_and_rewrite_cli_contract(self) -> None:
        import headless_hook as hh  # type: ignore[import-not-found]

        with (
            mock.patch.object(hh.shutil, "which", side_effect=self._mock_bins()),
            mock.patch.object(hh, "_rtk_rewrite", return_value="rtk cargo test -p foo"),
        ):
            out = hh.handle_codex(
                json.dumps({"tool_name": "Bash", "tool_input": {"command": "cargo test -p foo"}})
            )
            payload = json.loads(out)
            self.assertEqual(
                payload["hookSpecificOutput"],
                {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "allow",
                    "permissionDecisionReason": "Wrapped batch command in headless-run",
                    "updatedInput": {
                        "command": "headless-run --idle-timeout 900 --wall-timeout 900 -- rtk cargo test -p foo"
                    },
                },
            )
            self.assertEqual(
                hh.handle_codex(json.dumps({"tool_name": "Bash", "tool_input": {"command": "git status"}})),
                "",
            )

            buf = io.StringIO()
            with mock.patch.object(sys, "stdin", io.StringIO("cargo test -p foo")), mock.patch.object(
                sys, "stdout", buf
            ):
                rc_rewritten = hh.main(["rewrite"])
            self.assertEqual(rc_rewritten, 0)
            self.assertEqual(
                buf.getvalue().strip(),
                "headless-run --idle-timeout 900 --wall-timeout 900 -- rtk cargo test -p foo",
            )

            buf2 = io.StringIO()
            with mock.patch.object(sys, "stdin", io.StringIO("git status")), mock.patch.object(sys, "stdout", buf2):
                rc_pass = hh.main(["rewrite"])
            self.assertEqual(rc_pass, 1)
            self.assertEqual(buf2.getvalue(), "")

    def test_auto_mode_detects_antigravity_codex_and_droid_payloads(self) -> None:
        import headless_hook as hh  # type: ignore[import-not-found]

        with (
            mock.patch.object(hh.shutil, "which", side_effect=self._mock_bins()),
            mock.patch.object(hh, "_rtk_rewrite", return_value="rtk cargo test -p foo"),
        ):
            agy_out = json.loads(
                hh.handle_auto(
                    json.dumps({"toolCall": {"name": "run_command", "args": {"CommandLine": "cargo test -p foo"}}})
                )
            )
            self.assertEqual(
                agy_out["overwrite"],
                {"CommandLine": "headless-run --idle-timeout 900 --wall-timeout 900 -- rtk cargo test -p foo"},
            )
            self.assertEqual(
                json.loads(
                    hh.handle_auto(
                        json.dumps({"toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}}})
                    )
                ),
                {"decision": "allow"},
            )

            codex_out = json.loads(
                hh.handle_auto(json.dumps({"tool_name": "Bash", "tool_input": {"command": "cargo test -p foo"}}))
            )
            self.assertEqual(
                codex_out["hookSpecificOutput"]["updatedInput"],
                {"command": "headless-run --idle-timeout 900 --wall-timeout 900 -- rtk cargo test -p foo"},
            )
            self.assertEqual(
                hh.handle_auto(json.dumps({"tool_name": "Bash", "tool_input": {"command": "git status"}})),
                "",
            )

            droid_out = json.loads(
                hh.handle_auto(json.dumps({"tool_name": "Execute", "tool_input": {"command": "cargo test -p foo"}}))
            )
            self.assertEqual(
                droid_out["hookSpecificOutput"]["updatedInput"],
                {"command": "headless-run --idle-timeout 900 --wall-timeout 900 -- rtk cargo test -p foo"},
            )
            self.assertEqual(
                hh.handle_auto(json.dumps({"tool_name": "Execute", "tool_input": {"command": "git status"}})),
                "",
            )

            self.assertEqual(hh.handle_auto("{not-valid-json"), "")

            buf = io.StringIO()
            stdin_payload = json.dumps({"tool_name": "Execute", "tool_input": {"command": "cargo test -p foo"}})
            with mock.patch.object(sys, "stdin", io.StringIO(stdin_payload)), mock.patch.object(sys, "stdout", buf):
                rc = hh.main(["auto"])
            self.assertEqual(rc, 0)
            self.assertEqual(
                json.loads(buf.getvalue())["hookSpecificOutput"]["permissionDecision"],
                "allow",
            )


if __name__ == "__main__":
    unittest.main()
