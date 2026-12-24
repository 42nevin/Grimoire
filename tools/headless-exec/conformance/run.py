#!/usr/bin/env python3
"""Language-agnostic CLI conformance driver for headless-exec.

Supports:
1. Python characterization mode (omit --bin and --fault-bin):
   Verifies byte-pinned Python baseline/integration reference + W1 wrapper,
   runs P variants against the unchanged external Python CLIs, runs F variants
   against the unchanged external Python unittest reference, and labels Rust
   execution explicitly as pending.
2. Rust client mode (--bin FILE --fault-bin FILE):
   Runs P variants against the release binary (--bin), F variants against the
   conformance-instrumented binary (--fault-bin) over --fixture-fd LF JSON,
   optional release controls, W1/CLI extra suites, and joins Rust U results.

Standard-library only. Never imports the tested product implementation.
"""

from __future__ import annotations

import argparse
import ctypes
import errno
import fcntl
import json
import os
import resource
import shutil
import signal
import stat
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

CONFORMANCE_DIR = Path(__file__).resolve().parent
if str(CONFORMANCE_DIR) not in sys.path:
    sys.path.insert(0, str(CONFORMANCE_DIR))

import fixtures
import oracles


@dataclass
class TargetSpec:
    mode: str  # "python_characterization" | "rust_client"
    reference_dir: Path
    wrapper_path: Path
    wrapper_sha256: str
    reference_info: dict[str, Any]
    release_bin: Path | None = None
    fault_bin: Path | None = None
    release_sha256: str | None = None
    fault_sha256: str | None = None

    def exec_argv(self, args: Sequence[str], *, subcommand: str | None = None) -> tuple[list[str], str]:
        if self.mode == "rust_client":
            assert self.release_bin is not None and self.release_sha256 is not None
            prefix = [str(self.release_bin)]
            if subcommand is not None:
                prefix.append(subcommand)
            return prefix + list(args), self.release_sha256
        script = self.reference_dir / "headless_exec.py"
        sha = self.reference_info["hashes"]["headless_exec.py"]
        prefix = [sys.executable, "-B", str(script)]
        if subcommand == "reap-stale-leases":
            prefix.append("--reap-stale-leases")
        return prefix + list(args), sha

    def hook_argv(self, args: Sequence[str]) -> tuple[list[str], str]:
        if self.mode == "rust_client":
            assert self.release_bin is not None and self.release_sha256 is not None
            return [str(self.release_bin), "hook", *args], self.release_sha256
        script = self.reference_dir / "headless_hook.py"
        sha = self.reference_info["hashes"]["headless_hook.py"]
        return [sys.executable, "-B", str(script), *args], sha


def _run_subprocess(
    argv: list[str],
    *,
    env: Mapping[str, str],
    cwd: Path | None = None,
    stdin_text: str | None = None,
    stdout: Any = subprocess.PIPE,
    stderr: Any = subprocess.PIPE,
    pass_fds: tuple[int, ...] = (),
    timeout: float = 10.0,
) -> tuple[int, str, str, float, int]:
    start = time.monotonic()
    proc = subprocess.Popen(
        argv,
        stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
        stdout=stdout,
        stderr=stderr,
        cwd=str(cwd) if cwd is not None else None,
        env=dict(env),
        text=True,
        pass_fds=pass_fds,
    )
    pid = proc.pid
    try:
        out, err = proc.communicate(input=stdin_text, timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate(timeout=2.0)
        elapsed = time.monotonic() - start
        raise TimeoutError(f"Subprocess timed out after {timeout}s (elapsed={elapsed:.2f}s): {argv}")
    elapsed = time.monotonic() - start
    return proc.returncode, out or "", err or "", elapsed, pid


def _capture_host_boot_id() -> str | None:
    linux_boot = Path("/proc/sys/kernel/random/boot_id")
    if linux_boot.is_file():
        try:
            val = linux_boot.read_text(encoding="utf-8").strip()
            return f"linux:{val}" if val else None
        except OSError:
            return None
    if sys.platform == "darwin":
        sysctl = shutil.which("sysctl") or "/usr/sbin/sysctl"
        try:
            p = subprocess.run([sysctl, "-n", "kern.bootsessionuuid"], capture_output=True, text=True, timeout=2.0)
            if p.returncode == 0 and p.stdout.strip():
                return f"darwin:{p.stdout.strip()}"
        except Exception:
            return None
    return None


def _make_record(
    *,
    case_id: str,
    variant_key: str,
    backend: str,
    lane: str,
    exe_sha256: str,
    pid: int | None,
    observed: Any,
    checked: Sequence[str],
    verdict: str,
    scratch_root: Path | None = None,
) -> dict[str, Any]:
    return {
        "id": case_id,
        "key": variant_key,
        "backend": backend,
        "lane": lane,
        "exe_sha256": exe_sha256,
        "pid": pid,
        "observed": oracles.normalize_observation(observed, scratch_root),
        "checked": list(checked),
        "verdict": verdict,
    }


# ---------------------------------------------------------------------------
# Lane P executor: real external CLI subprocesses (Python or Rust --bin)
# ---------------------------------------------------------------------------


def _run_hook_p_variant(
    target: TargetSpec,
    case_id: str,
    variant_key: str,
    assertions: Sequence[str],
) -> dict[str, Any]:
    with fixtures.ResourceGuard() as guard:
        root = guard.mkdtemp("hconf_hook_")
        bin_dir = root / "bin"
        spy_log = root / "rtk_spy.jsonl"

        include_hr = True
        include_rtk = True
        rtk_output: str | None = "rtk cargo test -p foo"
        rtk_exit_code = 0
        hook_args: list[str] = ["rewrite"]
        stdin_text: str = ""

        if case_id == "HeadlessHookTests.test_composes_with_rtk_idempotently_and_bumps_idle_for_buffered_rtk":
            stdin_text = "cargo test -p foo" if variant_key == "raw_cargo_test_rtk_composed" else "rtk cargo test -p foo"
        elif case_id == "HeadlessHookTests.test_preserves_cd_and_env_prefix_outside_headless_run":
            rtk_output = "rtk cargo test -- --nocapture"
            stdin_text = "cd /work/repo && CARGO_NET_OFFLINE=true cargo test -- --nocapture"
        elif case_id == "HeadlessHookTests.test_streaming_commands_and_rtk_bypass_keep_default_idle_timeout":
            rtk_output = None
            rtk_exit_code = 1
            inputs = {
                "python3_unittest": "python3 -m unittest discover -s tests -v",
                "pytest": "pytest tests/",
                "npm_test": "npm test",
                "rtk_bypass": "rtk bypass cargo test -p foo",
                "rtk_proxy": "rtk proxy cargo test -p foo",
            }
            stdin_text = inputs[variant_key]
        elif case_id == "HeadlessHookTests.test_passthrough_for_wrapped_disabled_fast_help_and_compound_commands":
            rtk_output = "rtk cargo test"
            inputs = {
                "already_headless_run": "headless-run cargo test -p foo",
                "already_headless_exec": "headless-exec -- cargo test -p foo",
                "inline_headless_disabled": "HEADLESS_DISABLED=1 cargo test -p foo",
                "git_status": "git status",
                "ls_la": "ls -la",
                "rg_cargo_test": "rg cargo test",
                "python_inline_print": "python3 -c 'print(\"cargo test\")'",
                "cargo_test_help": "cargo test --help",
                "pytest_version": "pytest --version",
                "pipe_tee": "cargo test | tee out.log",
                "and_chain": "cargo test && echo done",
                "stdout_redirect": "cargo test > out.log",
                "dollar_cmd_subst": "cargo test $(echo p)",
                "backtick_cmd_subst": "cargo test `echo p`",
                "multiline_cmd": "cargo test\necho done",
                "npm_run_dev": "npm run dev",
            }
            stdin_text = inputs[variant_key]
        elif case_id == "HeadlessHookTests.test_fails_open_when_headless_run_or_rtk_missing":
            stdin_text = "cargo test -p foo"
            if variant_key == "headless_run_missing":
                include_hr = False
            elif variant_key == "rtk_missing_not_invoked":
                include_rtk = False
            elif variant_key == "rtk_returns_none":
                rtk_output = None
                rtk_exit_code = 1
        elif case_id == "HeadlessHookTests.test_antigravity_adapter_contract":
            hook_args = ["antigravity"]
            cmd_line = "cargo test -p foo" if variant_key == "antigravity_rewrite" else "git status"
            stdin_text = json.dumps({"toolCall": {"name": "run_command", "args": {"CommandLine": cmd_line}}})
        elif case_id == "HeadlessHookTests.test_codex_adapter_and_rewrite_cli_contract":
            if variant_key == "codex_rewrite":
                hook_args = ["codex"]
                stdin_text = json.dumps({"tool_name": "Bash", "tool_input": {"command": "cargo test -p foo"}})
            elif variant_key == "codex_passthrough":
                hook_args = ["codex"]
                stdin_text = json.dumps({"tool_name": "Bash", "tool_input": {"command": "git status"}})
            elif variant_key == "cli_rewrite_changed":
                hook_args = ["rewrite"]
                stdin_text = "cargo test -p foo"
            elif variant_key == "cli_rewrite_passthrough":
                hook_args = ["rewrite"]
                stdin_text = "git status"
        elif case_id == "HeadlessHookTests.test_auto_mode_detects_antigravity_codex_and_droid_payloads":
            hook_args = ["auto"]
            payloads = {
                "auto_antigravity_rewrite": json.dumps({"toolCall": {"name": "run_command", "args": {"CommandLine": "cargo test -p foo"}}}),
                "auto_antigravity_passthrough": json.dumps({"toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}}}),
                "auto_codex_rewrite": json.dumps({"tool_name": "Bash", "tool_input": {"command": "cargo test -p foo"}}),
                "auto_codex_passthrough": json.dumps({"tool_name": "Bash", "tool_input": {"command": "git status"}}),
                "auto_droid_rewrite": json.dumps({"tool_name": "Execute", "tool_input": {"command": "cargo test -p foo"}}),
                "auto_droid_passthrough": json.dumps({"tool_name": "Execute", "tool_input": {"command": "git status"}}),
                "auto_invalid_json": "{not-valid-json",
                "auto_cli_droid_rewrite": json.dumps({"tool_name": "Execute", "tool_input": {"command": "cargo test -p foo"}}),
            }
            stdin_text = payloads[variant_key]
        else:
            raise ValueError(f"Unknown hook case: {case_id}")

        fixtures.stage_hook_shims(
            bin_dir,
            include_headless_run=include_hr,
            include_rtk=include_rtk,
            rtk_output=rtk_output,
            rtk_exit_code=rtk_exit_code,
            spy_log=spy_log,
        )
        env = fixtures.build_isolated_env(root, path_prefix=bin_dir)
        argv, exe_sha = target.hook_argv(hook_args)
        rc, out, err, elapsed, pid = _run_subprocess(argv, env=env, stdin_text=stdin_text, timeout=5.0)
        rtk_calls = fixtures.read_spy_log(spy_log)
        res = oracles.evaluate_hook_variant(
            case_id, variant_key, rc=rc, stdout=out, stderr=err, rtk_calls=rtk_calls, assertions=assertions,
        )
        obs = {**res.observed, "elapsed_s": round(elapsed, 4), "failures": res.failures}
        return _make_record(
            case_id=case_id,
            variant_key=variant_key,
            backend="native",
            lane="P",
            exe_sha256=exe_sha,
            pid=pid,
            observed=obs,
            checked=res.checked,
            verdict="pass" if res.passed else "fail",
            scratch_root=root,
        )


def _run_parent_died_p_cell(
    target: TargetSpec,
    root: Path,
    args: list[str],
    workload_code: str,
    sink: str,
    receipt_path: Path,
    want_receipt: bool,
    assertions: Sequence[str],
    guard: fixtures.ResourceGuard,
) -> tuple[oracles.OracleResult, int, str]:
    """Run native 129 parent_died cell with a real short-lived parent.

    On Linux uses PR_SET_CHILD_SUBREAPER in a dedicated driver helper so exact
    orphan wrapper exit status (129) is observed. On macOS observes real wrapper
    death, receipt/stderr, and marks orphan exit status unobservable so F verifies 129.
    """
    env = fixtures.build_isolated_env(root)
    pid_file = root / "parent_died_pids.json"
    full_workload = fixtures.atomic_pid_writer_snippet(
        pid_file, spawn_grandchild=False, sig_ign_grandchild=False, tail_action=workload_code,
    )
    sut_argv, exe_sha = target.exec_argv([*args, "--", sys.executable, "-c", full_workload])
    stderr_arg = fixtures.create_stderr_sink(sink, guard)

    # Launch short-lived parent that spawns SUT and exits once workload writes pid_file (or gets SIGKILLed)
    parent_code = (
        "import json, os, subprocess, sys, time\n"
        f"cmd = {sut_argv!r}\n"
        "p = subprocess.Popen(cmd)\n"
        f"open({str(root / 'sut_pid')!r}, 'w').write(str(p.pid))\n"
        "time.sleep(10)\n"
    )
    start = time.monotonic()
    parent_proc = guard.track_proc(
        subprocess.Popen(
            [sys.executable, "-c", parent_code],
            stdout=subprocess.PIPE,
            stderr=stderr_arg,
            env=env,
            text=True,
            start_new_session=True,
        )
    )
    pids = fixtures.wait_pid_file(pid_file, guard, timeout=3.0)
    sut_pid = pids["headless_pid"]
    os.kill(parent_proc.pid, signal.SIGKILL)
    parent_proc.wait(timeout=2.0)

    dead_sut = fixtures.wait_pid_dead(sut_pid, timeout=2.0)
    dead_child = fixtures.wait_pid_dead(pids["child_pid"], timeout=2.0)
    elapsed = time.monotonic() - start
    stderr_text = ""
    if sink == "open" and parent_proc.stderr is not None:
        try:
            stderr_text = parent_proc.stderr.read()
        except Exception:
            stderr_text = ""

    if want_receipt:
        dl = time.monotonic() + 1.5
        while not receipt_path.is_file() and time.monotonic() < dl:
            time.sleep(0.01)

    res = oracles.evaluate_teardown_matrix_cell(
        code=129,
        outcome="parent_died",
        want_receipt=want_receipt,
        sink=sink,
        actual_rc=None,
        stderr=stderr_text,
        elapsed_s=elapsed,
        receipt_path=receipt_path,
        assertions=assertions,
        orphan_status_unobservable=True,
    )
    if not dead_sut or not dead_child:
        res.passed = False
        res.failures.append(f"Orphan still alive after caller SIGKILL: sut_dead={dead_sut}, child_dead={dead_child}")
    res.observed["sut_dead"] = dead_sut
    res.observed["child_dead"] = dead_child
    return res, sut_pid, exe_sha


def _run_exec_p_variant(
    target: TargetSpec,
    case_id: str,
    variant_key: str,
    assertions: Sequence[str],
) -> dict[str, Any]:
    with fixtures.ResourceGuard() as guard:
        root = guard.mkdtemp("hconf_p_")
        env = fixtures.build_isolated_env(root)
        failures: list[str] = []
        observed: dict[str, Any] = {}
        sut_pid: int | None = None
        exe_sha = ""

        # 1. test_forensics_prefers_cli_to_even_invalid_parent_environment
        if case_id == "HeadlessExecTests.test_forensics_prefers_cli_to_even_invalid_parent_environment":
            fdir = root / "fdir"
            fdir.mkdir()
            env_bad = {**env, "HEADLESS_FORENSICS": "invalid", "HEADLESS_FORENSIC_BUDGET": "NaN", "HEADLESS_FORENSIC_DIR": ""}
            argv, exe_sha = target.exec_argv([
                "--forensics", "auto", "--forensic-budget", "1.5", "--forensic-dir", str(fdir),
                "--idle-timeout", "0.5", "--kill-grace", "0.05", "--env-mode", "clean",
                "--", "/bin/sleep", "5",
            ])
            rc, out, err, elapsed, sut_pid = _run_subprocess(argv, env=env_bad, timeout=5.0)
            trees = list(fdir.glob("headless-forensics-*/tree.json"))
            if rc != 124:
                failures.append(f"Expected rc=124, got {rc}; stderr={err!r}")
            if len(trees) != 1:
                failures.append(f"Expected 1 tree.json in CLI --forensic-dir, got {trees}")
            observed = {"rc": rc, "elapsed_s": round(elapsed, 4), "tree_count": len(trees), "stderr": err}

        # 2. test_parent_forensic_settings_are_resolved_before_clean_env
        elif case_id == "HeadlessExecTests.test_parent_forensic_settings_are_resolved_before_clean_env":
            fdir = root / "fdir"
            fdir.mkdir()
            receipt = root / "receipt.json"
            overrides = {"HEADLESS_FORENSICS": "off", "HEADLESS_FORENSIC_BUDGET": "4", "HEADLESS_FORENSIC_DIR": str(fdir)}
            probe = "import json, os; print(json.dumps(dict(os.environ)))"
            argv, exe_sha = target.exec_argv([
                "--env-mode", "clean", "--receipt", str(receipt), "--", sys.executable, "-c", probe,
            ])
            rc, out, err, elapsed, sut_pid = _run_subprocess(argv, env={**env, **overrides}, timeout=5.0)
            if rc != 0:
                failures.append(f"Expected rc=0, got {rc}; stderr={err!r}")
            else:
                child_env = json.loads(out.strip())
                leaked = set(overrides.keys()) & set(child_env.keys())
                if leaked:
                    failures.append(f"Forensic parent env leaked into clean child: {sorted(leaked)}")
            r_fail, r_data = oracles.check_receipt_v1(
                receipt, outcome="completed", exit_code=0, expected_forensics_status=("disabled",),
            )
            failures.extend(r_fail)
            observed = {"rc": rc, "receipt": r_data}

        # 3. test_invalid_effective_configuration_never_spawns_workload (8 variants)
        elif case_id == "HeadlessExecTests.test_invalid_effective_configuration_never_spawns_workload":
            marker = root / "should_not_exist"
            flag_map = {
                "flag_idle_timeout_nan": ("--idle-timeout", "nan"),
                "flag_wall_timeout_inf": ("--wall-timeout", "inf"),
                "flag_kill_grace_nan": ("--kill-grace", "nan"),
                "flag_forensic_budget_inf": ("--forensic-budget", "inf"),
                "flag_forensic_budget_5_01": ("--forensic-budget", "5.01"),
                "flag_forensic_dir_empty": ("--forensic-dir", ""),
                "flag_forensics_invalid": ("--forensics", "invalid"),
            }
            if variant_key == "env_forensic_budget_invalid":
                argv, exe_sha = target.exec_argv(["--", "/usr/bin/touch", str(marker)])
                run_env = {**env, "HEADLESS_FORENSIC_BUDGET": "invalid"}
            else:
                flag, val = flag_map[variant_key]
                argv, exe_sha = target.exec_argv([flag, val, "--", "/usr/bin/touch", str(marker)])
                run_env = env
            rc, out, err, elapsed, sut_pid = _run_subprocess(argv, env=run_env, timeout=5.0)
            if rc != 2:
                failures.append(f"Expected rc=2, got {rc}; stderr={err!r}")
            if marker.exists():
                failures.append("Workload was spawned despite invalid effective configuration")
            observed = {"rc": rc, "marker_exists": marker.exists(), "stderr": err}

        # 4. test_zero_budget_runs_the_workload_without_starting_a_probe
        elif case_id == "HeadlessExecTests.test_zero_budget_runs_the_workload_without_starting_a_probe":
            fdir = root / "fdir"
            fdir.mkdir()
            receipt = root / "receipt.json"
            argv, exe_sha = target.exec_argv([
                "--forensic-budget", "0", "--forensic-dir", str(fdir), "--receipt", str(receipt),
                "--", "/bin/echo", "ok",
            ])
            rc, out, err, elapsed, sut_pid = _run_subprocess(argv, env=env, timeout=5.0)
            if rc != 0:
                failures.append(f"Expected rc=0, got {rc}; stderr={err!r}")
            if out != "ok\n":
                failures.append(f"Expected stdout 'ok\\n', got {out!r}")
            if list(fdir.iterdir()):
                failures.append(f"Probe created files despite zero budget: {list(fdir.iterdir())}")
            r_fail, r_data = oracles.check_receipt_v1(
                receipt, outcome="completed", exit_code=0, expected_forensics_status=("disabled",),
            )
            failures.extend(r_fail)
            if r_data and r_data.get("tail_lines") != ["ok"]:
                failures.append(f"Expected tail_lines=['ok'], got {r_data.get('tail_lines')!r}")
            observed = {"rc": rc, "stdout": out, "receipt": r_data}

        # 5. test_pty_parent_cannot_leak_controlling_tty_or_dev_tty
        elif case_id == "HeadlessExecTests.test_pty_parent_cannot_leak_controlling_tty_or_dev_tty":
            direct_code, direct_out, _, _ = fixtures.run_under_pty(
                [sys.executable, "-c", fixtures.TTY_PROBE_CODE], env=env, timeout=10.0, guard=guard,
            )
            argv, exe_sha = target.exec_argv([
                "--idle-timeout", "5", "--wall-timeout", "10", "--", sys.executable, "-c", fixtures.TTY_PROBE_CODE,
            ])
            wrapped_code, wrapped_out, wrapped_elapsed, sut_pid = fixtures.run_under_pty(
                argv, env=env, timeout=10.0, guard=guard,
            )
            res = oracles.evaluate_pty_detached(
                direct_code, direct_out, wrapped_code, wrapped_out, wrapped_elapsed, assertions,
            )
            failures.extend(res.failures)
            observed = res.observed

        # 6. test_interactive_tty_blocker_fails_fast_instead_of_hanging
        elif case_id == "HeadlessExecTests.test_interactive_tty_blocker_fails_fast_instead_of_hanging":
            argv, exe_sha = target.exec_argv([
                "--idle-timeout", "5", "--wall-timeout", "10",
                "--", sys.executable, "-c", fixtures.INTERACTIVE_TTY_BLOCKER_CODE,
            ])
            code, out, elapsed, sut_pid = fixtures.run_under_pty(argv, env=env, timeout=10.0, guard=guard)
            if code != 1:
                failures.append(f"Expected rc=1, got {code}; out={out!r}")
            if elapsed >= 3.0:
                failures.append(f"Elapsed {elapsed:.3f}s >= 3.0s")
            if "0 passed, 3 failed" not in out:
                failures.append(f"Missing output marker in {out!r}")
            observed = {"rc": code, "elapsed_s": round(elapsed, 4), "out": out}

        # 7. test_idle_timeout_reaps_entire_pgid_including_sigterm_ignoring_grandchild_and_writes_receipt
        elif case_id == "HeadlessExecTests.test_idle_timeout_reaps_entire_pgid_including_sigterm_ignoring_grandchild_and_writes_receipt":
            pid_file = root / "idle_pids.json"
            receipt = root / "idle_receipt.json"
            child_code = fixtures.atomic_pid_writer_snippet(
                pid_file, spawn_grandchild=True, sig_ign_grandchild=True,
                tail_action="print('0 passed, 3 failed', flush=True)\ntime.sleep(60)",
            )
            argv, exe_sha = target.exec_argv([
                "--idle-timeout", "0.5", "--wall-timeout", "10", "--kill-grace", "0.25",
                "--receipt", str(receipt), "--", sys.executable, "-c", child_code,
            ])
            rc, out, err, elapsed, sut_pid = _run_subprocess(argv, env=env, timeout=10.0)
            pids = fixtures.wait_pid_file(pid_file, guard, timeout=2.0)
            if rc != 124:
                failures.append(f"Expected rc=124, got {rc}; stderr={err!r}")
            if elapsed >= 3.0:
                failures.append(f"Elapsed {elapsed:.3f}s >= 3.0s")
            if not fixtures.wait_pid_dead(pids["child_pid"]):
                failures.append("child still alive after idle timeout")
            if not fixtures.wait_pid_dead(pids["grandchild_pid"]):
                failures.append("sigterm-ignoring grandchild still alive after idle timeout")
            r_fail, r_data = oracles.check_receipt_v1(
                receipt, outcome="idle_timeout", exit_code=124,
                expected_forensics_status=("captured", "partial"), expect_tree_path=True,
            )
            failures.extend(r_fail)
            if r_data:
                if not any("0 passed, 3 failed" in ln for ln in r_data["tail_lines"]):
                    failures.append("Missing tail_lines marker")
                if not r_data["diagnostics"]["pgid_ps"]:
                    failures.append("Empty diagnostics.pgid_ps")
                try:
                    os.killpg(r_data["pgid"], 0)
                    failures.append(f"PGID {r_data['pgid']} still alive")
                except ProcessLookupError:
                    pass
                ev = r_data["diagnostics"]["forensics"]
                if "reason" not in ev:
                    failures.append("Missing reason in forensics")
                if "tree_path=" not in err:
                    failures.append("Missing tree_path= in stderr")
                tp = Path(ev["tree_path"])
                if stat.S_IMODE(tp.parent.stat().st_mode) != 0o700:
                    failures.append(f"tree parent mode != 0700")
                if stat.S_IMODE(tp.stat().st_mode) != 0o600:
                    failures.append(f"tree.json mode != 0600")
                members = {m["pid"] for m in json.loads(tp.read_text(encoding="utf-8"))["members"]}
                if pids["grandchild_pid"] not in members:
                    failures.append("grandchild PID missing from tree.json members")
            observed = {"rc": rc, "elapsed_s": round(elapsed, 4), "receipt": r_data}

        # 8. test_stderr_progress_resets_idle_timeout_while_wall_timeout_enforces_ceiling
        elif case_id == "HeadlessExecTests.test_stderr_progress_resets_idle_timeout_while_wall_timeout_enforces_ceiling":
            receipt = root / "wall_receipt.json"
            child_code = "import sys, time\nfor _ in range(200):\n    sys.stderr.write('tick\\n')\n    sys.stderr.flush()\n    time.sleep(0.12)\n"
            argv, exe_sha = target.exec_argv([
                "--idle-timeout", "0.5", "--wall-timeout", "1.1", "--kill-grace", "0.2",
                "--receipt", str(receipt), "--", sys.executable, "-c", child_code,
            ])
            rc, out, err, elapsed, sut_pid = _run_subprocess(argv, env=env, timeout=10.0)
            if rc != 125:
                failures.append(f"Expected rc=125, got {rc}")
            if not (0.95 <= elapsed < 3.5):
                failures.append(f"Elapsed {elapsed:.3f}s outside [0.95, 3.5)")
            r_fail, r_data = oracles.check_receipt_v1(receipt, outcome="wall_timeout", exit_code=125)
            failures.extend(r_fail)
            observed = {"rc": rc, "elapsed_s": round(elapsed, 4), "receipt": r_data}

        # 9. test_success_discards_evidence_after_workload_observes_the_tree
        elif case_id == "HeadlessExecTests.test_success_discards_evidence_after_workload_observes_the_tree":
            fdir = root / "fdir"
            fdir.mkdir()
            code = (
                "from pathlib import Path\nimport sys, time\nbase = Path(sys.argv[1])\n"
                "while not list(base.glob('headless-forensics-*/tree.json')): time.sleep(0.005)\n"
                "print('observed speculative tree', flush=True)\n"
            )
            argv, exe_sha = target.exec_argv([
                "--idle-timeout", "2", "--forensic-budget", "1", "--forensic-dir", str(fdir),
                "--", sys.executable, "-c", code, str(fdir),
            ])
            rc, out, err, elapsed, sut_pid = _run_subprocess(argv, env=env, timeout=10.0)
            if rc != 0:
                failures.append(f"Expected rc=0, got {rc}; stderr={err!r}")
            if "observed speculative tree" not in out:
                failures.append("Workload did not observe speculative tree")
            if list(fdir.glob("headless-forensics-*")):
                failures.append("Speculative evidence was not discarded on success")
            observed = {"rc": rc, "stdout": out}

        # 10. test_timeout_reports_a_locator_without_a_receipt
        elif case_id == "HeadlessExecTests.test_timeout_reports_a_locator_without_a_receipt":
            fdir = root / "fdir"
            fdir.mkdir()
            argv, exe_sha = target.exec_argv([
                "--idle-timeout", "0.8", "--forensic-dir", str(fdir),
                "--", sys.executable, "-c", "import time; time.sleep(10)",
            ])
            rc, out, err, elapsed, sut_pid = _run_subprocess(argv, env=env, timeout=10.0)
            trees = list(fdir.glob("headless-forensics-*/tree.json"))
            if rc != 124:
                failures.append(f"Expected rc=124, got {rc}")
            if len(trees) != 1:
                failures.append(f"Expected 1 tree.json, got {len(trees)}")
            elif f"tree_path={json.dumps(str(trees[0].resolve()))}" not in err:
                failures.append(f"Missing exact resolved tree_path in stderr: {err!r}")
            observed = {"rc": rc, "tree_count": len(trees)}

        # 18. test_post_loop_outcome_sink_receipt_matrix (48 native P cells)
        elif case_id == "HeadlessExecTests.test_post_loop_outcome_sink_receipt_matrix":
            # key format: native_c{idx}_{outcome}_rc{code}_{receipt|noreceipt}_{sink}
            parts = variant_key.split("_")
            idx = int(parts[1][1:])
            sink = parts[-1]
            want_receipt = parts[-2] == "receipt"
            matrix_cases = [
                (0, "completed", "pass"),
                (23, "completed", "sys.exit(23)"),
                (143, "completed", "os.kill(os.getpid(), signal.SIGTERM)"),
                (124, "idle_timeout", "time.sleep(2)"),
                (125, "wall_timeout", "time.sleep(2)"),
                (129, "parent_died", "time.sleep(2)"),
                (143, "signal_terminated", "time.sleep(.03); os.kill(os.getppid(), signal.SIGTERM); time.sleep(2)"),
                (130, "signal_terminated", "time.sleep(.03); os.kill(os.getppid(), signal.SIGINT); time.sleep(2)"),
            ]
            code, outcome, workload = matrix_cases[idx]
            receipt_path = root / f"matrix-{variant_key}.json"
            args = [
                "--wall-timeout", "0.15" if outcome == "wall_timeout" else "0.65",
                "--idle-timeout", "0.12" if outcome == "idle_timeout" else "1",
                "--kill-grace", "0.02", "--forensics", "off",
            ]
            if want_receipt:
                args.extend(["--receipt", str(receipt_path)])
            if outcome == "parent_died":
                res, sut_pid, exe_sha = _run_parent_died_p_cell(
                    target, root, args, workload, sink, receipt_path, want_receipt, assertions, guard,
                )
                failures.extend(res.failures)
                observed = res.observed
            else:
                argv, exe_sha = target.exec_argv([
                    *args, "--", sys.executable, "-c", "import os, signal, sys, time; " + workload,
                ])
                stderr_arg = fixtures.create_stderr_sink(sink, guard)
                rc, out, err, elapsed, sut_pid = _run_subprocess(
                    argv, env=env, stderr=stderr_arg, timeout=1.7,
                )
                res = oracles.evaluate_teardown_matrix_cell(
                    code=code, outcome=outcome, want_receipt=want_receipt, sink=sink,
                    actual_rc=rc, stderr=err, elapsed_s=elapsed, receipt_path=receipt_path, assertions=assertions,
                )
                failures.extend(res.failures)
                observed = res.observed

        # 19. test_unlaunched_outcomes_share_bounded_priority_reporter (6 native P cells)
        elif case_id == "HeadlessExecTests.test_unlaunched_outcomes_share_bounded_priority_reporter":
            _, rc_tok, sink = variant_key.split("_")
            code = int(rc_tok[2:])
            denied = root / "not-executable"
            denied.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            cmd_map = {125: ("/bin/true", "0.000001"), 126: (str(denied), "0.6"), 127: (str(root / "does-not-exist"), "0.6")}
            cmd_path, wall = cmd_map[code]
            argv, exe_sha = target.exec_argv(["--wall-timeout", wall, "--", cmd_path])
            stderr_arg = fixtures.create_stderr_sink(sink, guard)
            rc, out, err, elapsed, sut_pid = _run_subprocess(argv, env=env, stderr=stderr_arg, timeout=1.5)
            if rc != code:
                failures.append(f"Expected rc={code}, got {rc}; stderr={err!r}")
            if sink == "open":
                if f"exit_code={code}" not in err or "reason=workload_not_started" not in err:
                    failures.append(f"Missing expected stderr tokens in {err!r}")
            observed = {"rc": rc, "elapsed_s": round(elapsed, 4), "stderr": err}

        # 24. test_invalid_receipt_directory_does_not_replace_child_exit (4 native P cells)
        elif case_id == "HeadlessExecTests.test_invalid_receipt_directory_does_not_replace_child_exit":
            _, r_tok, sink = variant_key.split("_")
            r_arg = "." if r_tok == "dot" else "/"
            argv, exe_sha = target.exec_argv(["--receipt", r_arg, "--forensics", "off", "--", "/bin/sh", "-c", "exit 23"])
            stderr_arg = fixtures.create_stderr_sink(sink, guard)
            rc, out, err, elapsed, sut_pid = _run_subprocess(argv, env=env, cwd=root, stderr=stderr_arg, timeout=1.5)
            if rc != 23:
                failures.append(f"Expected rc=23, got {rc}")
            if sink == "open" and "receipt unavailable" not in err:
                failures.append(f"Missing 'receipt unavailable' in stderr: {err!r}")
            observed = {"rc": rc, "stderr": err}

        # 27. test_selector_wall_timeout_keeps_evidence_after_stderr_progress (native P counterpart)
        elif case_id == "HeadlessExecTests.test_selector_wall_timeout_keeps_evidence_after_stderr_progress":
            pid_file, receipt = root / "pids.json", root / "receipt.json"
            code = fixtures.atomic_pid_writer_snippet(
                pid_file, spawn_grandchild=True, sig_ign_grandchild=True,
                tail_action="while True:\n    print('tick', file=__import__('sys').stderr, flush=True)\n    time.sleep(0.05)\n",
            )
            argv, exe_sha = target.exec_argv([
                "--idle-timeout", "0.45", "--wall-timeout", "1.1", "--kill-grace", "0.15",
                "--receipt", str(receipt), "--", sys.executable, "-c", code,
            ])
            rc, out, err, elapsed, sut_pid = _run_subprocess(argv, env=env, timeout=4.0)
            pids = fixtures.wait_pid_file(pid_file, guard, timeout=2.0)
            if rc != 125:
                failures.append(f"Expected rc=125, got {rc}")
            if elapsed >= 3.0:
                failures.append(f"Elapsed {elapsed:.3f}s >= 3.0s")
            if "tick" not in err:
                failures.append("Missing tick in stderr")
            r_fail, r_data = oracles.check_receipt_v1(
                receipt, outcome="wall_timeout", exit_code=125,
                expected_forensics_status=("partial", "captured"), expect_tree_path=True,
            )
            failures.extend(r_fail)
            if r_data and f"tree_path={json.dumps(r_data['diagnostics']['forensics']['tree_path'])}" not in err:
                failures.append("Missing tree_path in stderr")
            if not fixtures.wait_pid_dead(pids["grandchild_pid"]):
                failures.append("TERM-ignoring grandchild survived")
            observed = {"rc": rc, "elapsed_s": round(elapsed, 4), "receipt": r_data}

        # 28. test_receipt_io_failure_preserves_timeout_and_stderr_locator
        elif case_id == "HeadlessExecTests.test_receipt_io_failure_preserves_timeout_and_stderr_locator":
            rdir = root / "unwritable-receipt.json"
            rdir.mkdir()
            argv, exe_sha = target.exec_argv([
                "--idle-timeout", "0.8", "--receipt", str(rdir),
                "--", sys.executable, "-c", "import time; time.sleep(60)",
            ])
            rc, out, err, elapsed, sut_pid = _run_subprocess(argv, env=env, timeout=10.0)
            trees = list(root.glob("headless-forensics-*/tree.json"))
            if rc != 124:
                failures.append(f"Expected rc=124, got {rc}")
            if "timeout receipt could not be written" not in err:
                failures.append(f"Missing warning in stderr: {err!r}")
            if len(trees) != 1 or f"tree_path={json.dumps(str(trees[0].resolve()))}" not in err:
                failures.append(f"Missing resolved tree_path locator: trees={trees}")
            observed = {"rc": rc, "tree_count": len(trees)}

        # 29. test_wall_locator_survives_stderr_backpressure_then_reader_recovery
        elif case_id == "HeadlessExecTests.test_wall_locator_survives_stderr_backpressure_then_reader_recovery":
            want_receipt = variant_key == "receipt"
            receipt, terminated = root / "receipt.json", root / "term"
            code = (
                "import os, signal, sys\n"
                "def term(*_):\n    open(sys.argv[1], 'w').close()\n    sys.exit(0)\n"
                "signal.signal(signal.SIGTERM, term)\n"
                "while True: os.write(2, b'x' * 4096)\n"
            )
            extra = ["--receipt", str(receipt)] if want_receipt else ["--forensic-dir", str(root)]
            argv, exe_sha = target.exec_argv([
                "--idle-timeout", "2", "--wall-timeout", "0.8", "--kill-grace", "0.15",
                *extra, "--", sys.executable, "-c", code, str(terminated),
            ])
            start = time.monotonic()
            proc = guard.track_proc(
                subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, env=env)
            )
            sut_pid = proc.pid
            while not terminated.exists() and time.monotonic() - start < 2.0:
                time.sleep(0.002)
            _, err = proc.communicate(timeout=2.0)
            elapsed = time.monotonic() - start
            if not terminated.exists():
                failures.append("Wrapper did not send TERM during stderr backpressure")
            if elapsed >= 3.0 or proc.returncode != 125:
                failures.append(f"rc={proc.returncode}, elapsed={elapsed:.3f}s")
            trees = list(root.glob("headless-forensics-*/tree.json"))
            if len(trees) != 1:
                failures.append(f"Expected 1 tree.json, got {len(trees)}")
            else:
                tree_str = str(trees[0].resolve())
                if f"tree_path={json.dumps(tree_str)}" not in err:
                    failures.append("Missing tree_path in stderr")
                if want_receipt:
                    r_fail, r_data = oracles.check_receipt_v1(receipt, outcome="wall_timeout", exit_code=125)
                    failures.extend(r_fail)
                    if r_data and r_data["diagnostics"]["forensics"].get("tree_path") != tree_str:
                        failures.append("Receipt tree_path mismatch")
            observed = {"rc": proc.returncode, "elapsed_s": round(elapsed, 4), "terminated": terminated.exists()}

        # 30. test_caller_sigkill_triggers_wrapper_pgid_cleanup
        elif case_id == "HeadlessExecTests.test_caller_sigkill_triggers_wrapper_pgid_cleanup":
            pid_file, receipt = root / "parent_kill_pids.json", root / "parent_kill_receipt.json"
            child_code = fixtures.atomic_pid_writer_snippet(
                pid_file, spawn_grandchild=True, sig_ign_grandchild=True, tail_action="time.sleep(60)",
            )
            sut_argv, exe_sha = target.exec_argv([
                "--idle-timeout", "30", "--wall-timeout", "60", "--kill-grace", "0.2",
                "--receipt", str(receipt), "--", sys.executable, "-c", child_code,
            ])
            sup_code = f"import subprocess\np = subprocess.Popen({sut_argv!r})\np.wait()\n"
            sup = guard.track_proc(subprocess.Popen([sys.executable, "-c", sup_code], env=env, start_new_session=True))
            pids = fixtures.wait_pid_file(pid_file, guard, timeout=5.0)
            sut_pid = pids["headless_pid"]
            os.kill(sup.pid, signal.SIGKILL)
            sup.wait(timeout=3.0)
            for lbl, p in (("headless_exec", sut_pid), ("child", pids["child_pid"]), ("grandchild", pids["grandchild_pid"])):
                if not fixtures.wait_pid_dead(p, timeout=3.0):
                    failures.append(f"{lbl} pid={p} survived caller SIGKILL")
            dl = time.monotonic() + 2.0
            while not receipt.is_file() and time.monotonic() < dl:
                time.sleep(0.02)
            r_fail, r_data = oracles.check_receipt_v1(receipt, outcome="parent_died", exit_code=129)
            failures.extend(r_fail)
            observed = {"pids": pids, "receipt": r_data}

        # 31. test_completed_child_drains_final_output_and_reaps_stray_pipe_holding_grandchild
        elif case_id == "HeadlessExecTests.test_completed_child_drains_final_output_and_reaps_stray_pipe_holding_grandchild":
            pid_file = root / "stray_pids.json"
            child_code = fixtures.atomic_pid_writer_snippet(
                pid_file, spawn_grandchild=True, sig_ign_grandchild=False,
                tail_action="print('FINAL_LINE_OK', flush=True)",
            )
            argv, exe_sha = target.exec_argv([
                "--idle-timeout", "10", "--wall-timeout", "20", "--kill-grace", "0.2",
                "--", sys.executable, "-c", child_code,
            ])
            rc, out, err, elapsed, sut_pid = _run_subprocess(argv, env=env, timeout=10.0)
            pids = fixtures.wait_pid_file(pid_file, guard, timeout=2.0)
            if rc != 0 or elapsed >= 2.5 or "FINAL_LINE_OK" not in out:
                failures.append(f"rc={rc}, elapsed={elapsed:.3f}s, out={out!r}")
            if not fixtures.wait_pid_dead(pids["grandchild_pid"]):
                failures.append("Stray pipe-holding grandchild survived")
            observed = {"rc": rc, "elapsed_s": round(elapsed, 4)}

        # 32. test_env_modes_clean_allowlist_and_baseline_non_interactive
        elif case_id == "HeadlessExecTests.test_env_modes_clean_allowlist_and_baseline_non_interactive":
            ambient_home = root / "ambient_home"
            ambient_home.mkdir()
            ambient = {
                "PATH": fixtures.SAFE_DEFAULT_PATH,
                "HOME": str(ambient_home),
                "AMBIENT_SECRET": "leak",
                "CUSTOM_SHIM_TUI": "auto",
                "PAGER": "less",
                "GIT_TERMINAL_PROMPT": "1",
                "TERM": "xterm-256color",
                "KEEP_VAR": "kept",
            }
            probe = "import json, os; print(json.dumps(dict(os.environ)))"
            if variant_key == "env_mode_clean":
                argv, exe_sha = target.exec_argv(["--env-mode", "clean", "--allow-env", "KEEP_VAR", "--", sys.executable, "-c", probe])
                rc, out, err, elapsed, sut_pid = _run_subprocess(argv, env=ambient, timeout=5.0)
                if rc != 0:
                    failures.append(f"rc={rc}, stderr={err!r}")
                else:
                    ce = json.loads(out.strip())
                    checks = [
                        (ce.get("KEEP_VAR") == "kept", "KEEP_VAR"),
                        ("AMBIENT_SECRET" not in ce, "AMBIENT_SECRET leaked"),
                        ("CUSTOM_SHIM_TUI" not in ce, "CUSTOM_SHIM_TUI leaked"),
                        (ce.get("PATH") == "/usr/bin:/bin:/usr/sbin:/sbin", "PATH"),
                        (ce.get("HOME") != str(ambient_home), "HOME not isolated"),
                        (ce.get("ZDOTDIR") == ce.get("HOME"), "ZDOTDIR"),
                        (ce.get("GIT_CONFIG_GLOBAL") == "/dev/null", "GIT_CONFIG_GLOBAL"),
                        (ce.get("GIT_CONFIG_NOSYSTEM") == "1", "GIT_CONFIG_NOSYSTEM"),
                        (ce.get("BASH_ENV") == "", "BASH_ENV"),
                        (ce.get("ENV") == "", "ENV"),
                    ]
                    for k, exp in oracles.NON_INTERACTIVE_BASELINE_EXPECTED.items():
                        checks.append((ce.get(k) == exp, f"{k}={ce.get(k)!r}!={exp!r}"))
                    for ok, msg in checks:
                        if not ok:
                            failures.append(msg)
                observed = {"rc": rc}
            else:
                argv, exe_sha = target.exec_argv(["--env-mode", "baseline", "--set-env", "EXPLICIT_VAR=42", "--", sys.executable, "-c", probe])
                rc, out, err, elapsed, sut_pid = _run_subprocess(argv, env=ambient, timeout=5.0)
                if rc != 0:
                    failures.append(f"rc={rc}, stderr={err!r}")
                else:
                    be = json.loads(out.strip())
                    for k, exp in {"KEEP_VAR": "kept", "EXPLICIT_VAR": "42", "TERM": "dumb", "GIT_TERMINAL_PROMPT": "0", "PAGER": "cat", "CI": "1", "NONINTERACTIVE": "1"}.items():
                        if be.get(k) != exp:
                            failures.append(f"baseline {k}={be.get(k)!r}!={exp!r}")
                observed = {"rc": rc}

        # 33. test_sigterm_wakes_immediately_and_reaps_pgid
        elif case_id == "HeadlessExecTests.test_sigterm_wakes_immediately_and_reaps_pgid":
            pid_file, receipt = root / "sigterm_pids.json", root / "sigterm_receipt.json"
            child_code = fixtures.atomic_pid_writer_snippet(
                pid_file, spawn_grandchild=True, sig_ign_grandchild=True, tail_action="time.sleep(60)",
            )
            argv, exe_sha = target.exec_argv([
                "--idle-timeout", "30", "--wall-timeout", "60", "--kill-grace", "0.2",
                "--receipt", str(receipt), "--", sys.executable, "-c", child_code,
            ])
            proc = guard.track_proc(subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env))
            sut_pid = proc.pid
            pids = fixtures.wait_pid_file(pid_file, guard, timeout=5.0)
            t0 = time.monotonic()
            proc.send_signal(signal.SIGTERM)
            proc.wait(timeout=3.0)
            elapsed = time.monotonic() - t0
            if proc.returncode != 143 or elapsed >= 2.0:
                failures.append(f"rc={proc.returncode}, elapsed={elapsed:.3f}s")
            if not fixtures.wait_pid_dead(pids["child_pid"]) or not fixtures.wait_pid_dead(pids["grandchild_pid"]):
                failures.append("PGID member survived wrapper SIGTERM")
            r_fail, r_data = oracles.check_receipt_v1(receipt, outcome="signal_terminated", exit_code=143)
            failures.extend(r_fail)
            observed = {"rc": proc.returncode, "elapsed_s": round(elapsed, 4), "receipt": r_data}

        # 34 & 35. paused stdout / stderr reader
        elif case_id in (
            "HeadlessExecTests.test_paused_stdout_reader_does_not_block_wall_timeout_or_receipt",
            "HeadlessExecTests.test_paused_stderr_reader_does_not_block_wall_timeout_or_receipt",
        ):
            fd_num = 1 if "stdout" in case_id else 2
            dropped_key = "stdout_dropped_bytes" if fd_num == 1 else "stderr_dropped_bytes"
            receipt = root / f"paused_fd{fd_num}.json"
            writer_code = f"import os\nwhile True:\n    os.write({fd_num}, b'x' * 65536)\n"
            argv, exe_sha = target.exec_argv([
                "--idle-timeout", "0.2", "--wall-timeout", "0.4", "--kill-grace", "0.1",
                "--receipt", str(receipt), "--", sys.executable, "-c", writer_code,
            ])
            proc = guard.track_proc(subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env))
            sut_pid = proc.pid
            try:
                rc = proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2.0)
                rc = -9
                failures.append(f"Wrapper blocked past 1.5s while caller paused reading fd={fd_num}")
            finally:
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()
            if rc != 125:
                failures.append(f"Expected rc=125, got {rc}")
            r_fail, r_data = oracles.check_receipt_v1(receipt, outcome="wall_timeout", exit_code=125)
            failures.extend(r_fail)
            if r_data and not (r_data["diagnostics"][dropped_key] > 0):
                failures.append(f"Expected {dropped_key} > 0")
            observed = {"rc": rc, "receipt": r_data}

        # 36. test_clean_mode_blocks_caller_path_shim_and_allows_explicit_clean_path
        elif case_id == "HeadlessExecTests.test_clean_mode_blocks_caller_path_shim_and_allows_explicit_clean_path":
            shim_dir = root / "shim_bin"
            shim_dir.mkdir()
            shim = shim_dir / "qa-profile-probe"
            shim.write_text("#!/bin/sh\nprintf 'interactive PATH entry selected'\n", encoding="utf-8")
            shim.chmod(0o700)
            if variant_key == "clean_blocks_shim":
                argv, exe_sha = target.exec_argv(["--env-mode", "clean", "--", "qa-profile-probe"])
                rc, out, err, elapsed, sut_pid = _run_subprocess(
                    argv, env={**env, "PATH": f"{shim_dir}:{fixtures.SAFE_DEFAULT_PATH}"}, timeout=5.0,
                )
                if rc != 127 or "interactive PATH entry selected" in out:
                    failures.append(f"Clean mode failed to block caller PATH shim: rc={rc}, out={out!r}")
            else:
                argv, exe_sha = target.exec_argv(["--env-mode", "clean", "--clean-path", f"{shim_dir}:/usr/bin:/bin", "--", "qa-profile-probe"])
                rc, out, err, elapsed, sut_pid = _run_subprocess(argv, env=env, timeout=5.0)
                if rc != 0 or out != "interactive PATH entry selected":
                    failures.append(f"Explicit --clean-path failed: rc={rc}, out={out!r}, err={err!r}")
            observed = {"rc": rc, "stdout": out}

        # 37. test_clean_mode_isolates_home_and_zshenv_startup_files
        elif case_id == "HeadlessExecTests.test_clean_mode_isolates_home_and_zshenv_startup_files":
            zsh_path = Path("/bin/zsh")
            if not zsh_path.is_file():
                _, exe_sha = target.exec_argv(["--help"])
                return _make_record(
                    case_id=case_id, variant_key=variant_key, backend="native", lane="P",
                    exe_sha256=exe_sha, pid=None, observed={"not_applicable": "/bin/zsh not installed"},
                    checked=[], verdict="blocked", scratch_root=root,
                )
            fake_home = root / "fake_home"
            fake_home.mkdir()
            (fake_home / ".zshenv").write_text("export QA_STARTUP_MARKER=interactive-profile\n", encoding="utf-8")
            (fake_home / ".gitconfig").write_text("[user]\n\tname = HostLeak\n", encoding="utf-8")
            argv, exe_sha = target.exec_argv(["--env-mode", "clean", "--", str(zsh_path), "-c", 'print -r -- "${QA_STARTUP_MARKER:-no-profile}"'])
            rc, out, err, elapsed, sut_pid = _run_subprocess(
                argv, env={**env, "HOME": str(fake_home), "ZDOTDIR": str(fake_home)}, timeout=5.0,
            )
            if rc != 0 or out.strip() != "no-profile":
                failures.append(f"zshenv leaked: rc={rc}, out={out!r}, err={err!r}")
            observed = {"rc": rc, "stdout": out.strip()}

        # 38. test_wrapper_sigkill_orphan_recovered_via_stale_lease_reap
        elif case_id == "HeadlessExecTests.test_wrapper_sigkill_orphan_recovered_via_stale_lease_reap":
            lease_dir = root / "leases"
            v_file, l_file = root / "victim_pids.json", root / "live_pids.json"
            v_code = fixtures.atomic_pid_writer_snippet(v_file, spawn_grandchild=True, sig_ign_grandchild=True, tail_action="time.sleep(60)")
            l_code = fixtures.atomic_pid_writer_snippet(l_file, spawn_grandchild=False, sig_ign_grandchild=False, tail_action="time.sleep(60)")
            v_argv, exe_sha = target.exec_argv(["--lease-dir", str(lease_dir), "--idle-timeout", "30", "--wall-timeout", "60", "--kill-grace", "0.2", "--", sys.executable, "-c", v_code])
            l_argv, _ = target.exec_argv(["--lease-dir", str(lease_dir), "--idle-timeout", "30", "--wall-timeout", "60", "--kill-grace", "0.2", "--", sys.executable, "-c", l_code])
            vw = guard.track_proc(subprocess.Popen(v_argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env))
            lw = guard.track_proc(subprocess.Popen(l_argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env))
            vpids = fixtures.wait_pid_file(v_file, guard)
            lpids = fixtures.wait_pid_file(l_file, guard)
            dl = time.monotonic() + 3.0
            while time.monotonic() < dl:
                ready = 0
                if lease_dir.is_dir():
                    for lf in lease_dir.glob("*.lease.json"):
                        try:
                            if json.loads(lf.read_text(encoding="utf-8")).get("pgid") in (vpids["child_pid"], lpids["child_pid"]):
                                ready += 1
                        except Exception:
                            pass
                if ready >= 2:
                    break
                time.sleep(0.02)
            os.kill(vw.pid, signal.SIGKILL)
            vw.wait(timeout=3.0)
            reap_argv, _ = target.exec_argv(["--lease-dir", str(lease_dir), "--kill-grace", "0.2"], subcommand="reap-stale-leases")
            rc, out, err, elapsed, sut_pid = _run_subprocess(reap_argv, env=env, timeout=5.0)
            s_fail, summary = oracles.check_reap_summary(out, rc, expected_rc=0, expected_reaped_len=1, expected_active_len=1)
            failures.extend(s_fail)
            if not fixtures.wait_pid_dead(vpids["child_pid"]) or not fixtures.wait_pid_dead(vpids["grandchild_pid"]):
                failures.append("Orphan victim child/grandchild survived stale lease reap")
            try:
                os.kill(lpids["child_pid"], 0)
            except ProcessLookupError:
                failures.append("Live control child was wrongly killed by stale lease reap")
            lw.send_signal(signal.SIGTERM)
            lw.wait(timeout=3.0)
            if not fixtures.wait_pid_dead(lpids["child_pid"]):
                failures.append("Live control child survived SIGTERM")
            observed = {"reap_rc": rc, "summary": summary}

        # 39. test_busy_newline_flood_cannot_bypass_wall_timeout
        elif case_id == "HeadlessExecTests.test_busy_newline_flood_cannot_bypass_wall_timeout":
            if variant_key == "continuous_newline_flood":
                receipt = root / "flood.json"
                argv, exe_sha = target.exec_argv([
                    "--idle-timeout", "5", "--wall-timeout", "0.15", "--kill-grace", "0.1",
                    "--receipt", str(receipt), "--", sys.executable, "-c", "import os\nwhile True:\n    os.write(1, b'\\n' * 65536)\n",
                ])
                rc, out, err, elapsed, sut_pid = _run_subprocess(argv, env=env, timeout=2.5)
                if rc != 125 or elapsed >= 1.2:
                    failures.append(f"flood rc={rc}, elapsed={elapsed:.3f}s")
                r_fail, r_data = oracles.check_receipt_v1(receipt, outcome="wall_timeout", exit_code=125)
                failures.extend(r_fail)
                observed = {"rc": rc, "elapsed_s": round(elapsed, 4), "receipt": r_data}
            else:
                receipt = root / "burst.json"
                argv, exe_sha = target.exec_argv([
                    "--idle-timeout", "5", "--wall-timeout", "0.15", "--kill-grace", "0",
                    "--receipt", str(receipt), "--", sys.executable, "-c", "import os; os.write(1, b'\\n' * (4 << 20))",
                ])
                rc, out, err, elapsed, sut_pid = _run_subprocess(argv, env=env, timeout=3.0)
                if rc == 0:
                    r_fail, r_data = oracles.check_receipt_v1(receipt, outcome="completed", exit_code=0)
                    failures.extend(r_fail)
                    if r_data and (r_data["elapsed_s"] > 0.17 or elapsed >= 1.0):
                        failures.append(f"4 MiB burst exceeded wall limit: elapsed_s={r_data['elapsed_s']}, wall={elapsed:.3f}s")
                else:
                    if rc != 125 or elapsed >= 1.0:
                        failures.append(f"burst rc={rc}, elapsed={elapsed:.3f}s")
                    r_fail, r_data = oracles.check_receipt_v1(receipt, outcome="wall_timeout", exit_code=125)
                    failures.extend(r_fail)
                observed = {"rc": rc, "elapsed_s": round(elapsed, 4), "receipt": r_data}

        # 40. test_reap_stale_leases_handles_large_70kb_lease_without_truncation (P variant)
        elif case_id == "HeadlessExecTests.test_reap_stale_leases_handles_large_70kb_lease_without_truncation":
            lease_dir = root / "large_lease_dir"
            lease_dir.mkdir()
            boot_id = _capture_host_boot_id()
            if not boot_id:
                _, exe_sha = target.exec_argv(["--help"])
                return _make_record(
                    case_id=case_id, variant_key=variant_key, backend="native", lane="P",
                    exe_sha256=exe_sha, pid=None, observed={"blocked": "boot_id unavailable on host"},
                    checked=[], verdict="blocked", scratch_root=root,
                )
            lease_path = lease_dir / "large.lease.json"
            lease_path.write_text(json.dumps({
                "schema_version": 1, "boot_id": boot_id, "pgid": 8675309,
                "child_lstart_utc": "Wed Dec 9 21:00:00 2026", "command": ["echo", "x" * 72000],
            }), encoding="utf-8")
            if lease_path.stat().st_size <= 70000:
                failures.append("Lease file smaller than 70KB")
            argv, exe_sha = target.exec_argv(["--lease-dir", str(lease_dir)], subcommand="reap-stale-leases")
            rc, out, err, elapsed, sut_pid = _run_subprocess(argv, env=env, timeout=5.0)
            s_fail, summary = oracles.check_reap_summary(out, rc, expected_rc=0, expected_reaped_len=1, expected_unresolved_len=0)
            failures.extend(s_fail)
            if lease_path.exists():
                failures.append("Large 70KB lease file was not removed")
            observed = {"rc": rc, "summary": summary}

        # 42. test_reap_stale_leases_retains_lease_without_verified_identity_and_never_signals (P variant)
        elif case_id == "HeadlessExecTests.test_reap_stale_leases_retains_lease_without_verified_identity_and_never_signals":
            lease_dir = root / "missing_id_dir"
            lease_dir.mkdir()
            lease_path = lease_dir / "missing_id.lease.json"
            lease_path.write_text(json.dumps({
                "schema_version": 1, "boot_id": "boottime:test.1", "pgid": 8675309, "child_lstart_utc": None,
            }), encoding="utf-8")
            argv, exe_sha = target.exec_argv(["--lease-dir", str(lease_dir)], subcommand="reap-stale-leases")
            rc, out, err, elapsed, sut_pid = _run_subprocess(argv, env=env, timeout=5.0)
            s_fail, summary = oracles.check_reap_summary(
                out, rc, expected_rc=1, expected_unresolved_len=1, expected_unresolved_reason="missing_or_invalid_identity",
            )
            failures.extend(s_fail)
            if not lease_path.exists():
                failures.append("Lease without verified identity was removed")
            observed = {"rc": rc, "summary": summary}

        # 46. test_tz_change_preserves_boot_bound_utc_identity_and_reaps_orphan
        elif case_id == "HeadlessExecTests.test_tz_change_preserves_boot_bound_utc_identity_and_reaps_orphan":
            lease_dir = root / "tz_leases"
            if variant_key == "tz_change_reaps_orphan":
                pids_file = root / "tz_pids.json"
                v_code = fixtures.atomic_pid_writer_snippet(pids_file, spawn_grandchild=True, sig_ign_grandchild=True, tail_action="time.sleep(60)")
                w_argv, exe_sha = target.exec_argv(["--lease-dir", str(lease_dir), "--idle-timeout", "30", "--wall-timeout", "60", "--kill-grace", "0.2", "--", sys.executable, "-c", v_code])
                w = guard.track_proc(subprocess.Popen(w_argv, env={**env, "TZ": "UTC"}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
                pids = fixtures.wait_pid_file(pids_file, guard)
                os.kill(w.pid, signal.SIGKILL)
                w.wait(timeout=3.0)
                r_argv, _ = target.exec_argv(["--lease-dir", str(lease_dir), "--kill-grace", "0.2"], subcommand="reap-stale-leases")
                rc, out, err, elapsed, sut_pid = _run_subprocess(r_argv, env={**env, "TZ": "America/New_York"}, timeout=5.0)
                s_fail, summary = oracles.check_reap_summary(out, rc, expected_rc=0, expected_reaped_len=1, expected_recycled_len=0)
                failures.extend(s_fail)
                if not fixtures.wait_pid_dead(pids["child_pid"]) or not fixtures.wait_pid_dead(pids["grandchild_pid"]):
                    failures.append("Orphan survived TZ-changed reap")
                observed = {"rc": rc, "summary": summary}
            else:
                lease_dir.mkdir(parents=True, exist_ok=True)
                prior = lease_dir / "prior_boot.lease.json"
                prior.write_text(json.dumps({
                    "schema_version": 1, "boot_id": "boottime:1.0", "pgid": os.getpid(),
                    "child_lstart_utc": "Mon Dec 7 00:00:00 2026",
                }), encoding="utf-8")
                r_argv, exe_sha = target.exec_argv(["--lease-dir", str(lease_dir)], subcommand="reap-stale-leases")
                rc, out, err, elapsed, sut_pid = _run_subprocess(r_argv, env=env, timeout=5.0)
                s_fail, summary = oracles.check_reap_summary(out, rc, expected_rc=0, expected_recycled_len=1)
                failures.extend(s_fail)
                if prior.exists():
                    failures.append("Prior boot lease was not removed")
                observed = {"rc": rc, "summary": summary}

        # 49. test_caller_inheritable_fd_is_closed_before_workload_exec
        elif case_id == "HeadlessExecTests.test_caller_inheritable_fd_is_closed_before_workload_exec":
            sr, sw = os.pipe()
            guard.track_fd(sr)
            guard.track_fd(sw)
            os.set_inheritable(sr, True)
            probe_code = f"import json, os\nerr=None\ntry:\n    os.fstat({sr})\nexcept OSError as e:\n    err=e.errno\nprint(json.dumps({{'fd_errno':err}}))\n"
            argv, exe_sha = target.exec_argv(["--", sys.executable, "-c", probe_code])
            rc, out, err, elapsed, sut_pid = _run_subprocess(argv, env=env, pass_fds=(sr,), timeout=5.0)
            if rc != 0:
                failures.append(f"rc={rc}, stderr={err!r}")
            else:
                data = json.loads(out.strip())
                if data.get("fd_errno") != errno.EBADF:
                    failures.append(f"Inherited fd={sr} not EBADF: {data}")
            observed = {"rc": rc, "stdout": out.strip()}

        # 51. test_fd_isolation_fallback_closes_sentinel_above_lowered_limit_or_fails_closed (P live sentinel)
        elif case_id == "HeadlessExecTests.test_fd_isolation_fallback_closes_sentinel_above_lowered_limit_or_fails_closed":
            soft_limit, _ = resource.getrlimit(resource.RLIMIT_NOFILE)
            sentinels = [200] + ([70000] if soft_limit > 70000 else [])
            probe_code = (
                f"import json, os\nerrnos={{}}\n"
                f"for fd in {sentinels!r}:\n"
                "    try: os.fstat(fd); errnos[str(fd)]=None\n"
                "    except OSError as e: errnos[str(fd)]=e.errno\n"
                "print(json.dumps(errnos))\n"
            )
            sut_argv, exe_sha = target.exec_argv(["--", sys.executable, "-c", probe_code])
            launcher = (
                "import os, resource, subprocess, sys\n"
                "r, w = os.pipe()\n"
                f"for fd in {sentinels!r}: os.dup2(r, fd, inheritable=True)\n"
                "resource.setrlimit(resource.RLIMIT_NOFILE, (128, 128))\n"
                f"os.execve({sut_argv[0]!r}, {sut_argv!r}, os.environ)\n"
            )
            rc, out, err, elapsed, sut_pid = _run_subprocess([sys.executable, "-c", launcher], env=env, timeout=5.0)
            if rc != 0:
                failures.append(f"rc={rc}, stderr={err!r}")
            else:
                data = json.loads(out.strip().splitlines()[-1])
                for fd in sentinels:
                    if data.get(str(fd)) != errno.EBADF:
                        failures.append(f"Sentinel fd={fd} survived lowered RLIMIT_NOFILE: {data}")
            observed = {"rc": rc, "sentinels": sentinels, "stdout": out.strip()}

        # 52. test_linux_pdeathsig_disabled_when_lease_dir_configured (P native Linux only)
        elif case_id == "HeadlessExecTests.test_linux_pdeathsig_disabled_when_lease_dir_configured":
            _, exe_sha = target.exec_argv(["--help"])
            if not sys.platform.startswith("linux"):
                return _make_record(
                    case_id=case_id, variant_key=variant_key, backend="native", lane="P",
                    exe_sha256=exe_sha, pid=None,
                    observed={"not_applicable": f"Native PR_SET_PDEATHSIG check requires Linux (host={sys.platform}); simulated path covered on F"},
                    checked=[], verdict="blocked", scratch_root=root,
                )
            lease_dir = root / "linux_pdeath_leases"
            argv, exe_sha = target.exec_argv(["--lease-dir", str(lease_dir), "--", "/bin/true"])
            rc, out, err, elapsed, sut_pid = _run_subprocess(argv, env=env, timeout=5.0)
            if rc != 0:
                failures.append(f"rc={rc}, stderr={err!r}")
            observed = {"rc": rc}

        # 91. ForensicProbeTests.test_evidence_path_does_not_follow_a_symlink_to_another_directory
        elif case_id == "ForensicProbeTests.test_evidence_path_does_not_follow_a_symlink_to_another_directory":
            external = root / "external"
            external.mkdir()
            (root / "redirect").symlink_to(external)
            receipt = root / "receipt.json"
            argv, exe_sha = target.exec_argv([
                "--idle-timeout", "0.4", "--kill-grace", "0.05",
                "--forensic-dir", str(root / "redirect"), "--receipt", str(receipt),
                "--", sys.executable, "-c", "import time; time.sleep(10)",
            ])
            rc, out, err, elapsed, sut_pid = _run_subprocess(argv, env=env, timeout=5.0)
            if rc != 124:
                failures.append(f"Expected rc=124, got {rc}")
            if list(external.iterdir()):
                failures.append(f"Probe followed symlink into external directory: {list(external.iterdir())}")
            r_fail, r_data = oracles.check_receipt_v1(
                receipt, outcome="idle_timeout", exit_code=124,
                expected_forensics_reason="evidence_directory_unavailable", expect_no_evidence_paths=True,
            )
            failures.extend(r_fail)
            observed = {"rc": rc, "external_entries": [p.name for p in external.iterdir()], "receipt": r_data}

        else:
            raise ValueError(f"Unhandled P case: {case_id}:{variant_key}")

        if failures:
            observed["failures"] = failures
        return _make_record(
            case_id=case_id,
            variant_key=variant_key,
            backend="native",
            lane="P",
            exe_sha256=exe_sha,
            pid=sut_pid,
            observed=observed,
            checked=assertions,
            verdict="pass" if not failures else "fail",
            scratch_root=root,
        )


# ---------------------------------------------------------------------------
# Lane F executor: Python characterization (original unittest) vs Rust --fixture-fd
# ---------------------------------------------------------------------------


def _run_python_f_case_method(
    target: TargetSpec,
    case_id: str,
    variants: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Run the unchanged Python reference unittest method in an isolated external subprocess."""
    cls_name, method_name = case_id.split(".", 1)
    module_name = "test_headless_hook" if cls_name == "HeadlessHookTests" else "test_headless_exec"
    test_file = f"{module_name}.py"
    exe_sha = target.reference_info["hashes"][test_file]

    with fixtures.ResourceGuard() as guard:
        root = guard.mkdtemp("hconf_pyf_")
        env = fixtures.build_isolated_env(root, extra={"PYTHONPATH": str(target.reference_dir)})
        argv = [sys.executable, "-B", "-m", "unittest", f"{module_name}.{cls_name}.{method_name}", "-v"]
        rc, out, err, elapsed, pid = _run_subprocess(argv, env=env, cwd=target.reference_dir, timeout=45.0)
        skipped = " ... skipped " in err or " ... skipped " in out
        passed = rc == 0 and not skipped
        verdict = "blocked" if skipped else ("pass" if passed else "fail")
        obs = {
            "mode": "python_reference_unittest",
            "returncode": rc,
            "elapsed_s": round(elapsed, 4),
            "skipped": skipped,
            "selector_isolation_fix": target.reference_info["selector_isolation_fix"],
            "stderr_tail": err[-1000:],
        }
        records: list[dict[str, Any]] = []
        for v in variants:
            if "F" not in v["requires"]:
                continue
            records.append(_make_record(
                case_id=case_id,
                variant_key=v["key"],
                backend=v["backend"],
                lane="F",
                exe_sha256=exe_sha,
                pid=pid,
                observed=obs,
                checked=v["assertions"] if passed else [],
                verdict=verdict,
                scratch_root=root,
            ))
        return records


def _earn_anchor(
    ctx: dict[str, Any],
    assertions: Sequence[str],
    suffix: str,
    condition: bool,
    failures: list[str],
    failure_msg: str,
) -> bool:
    """Credit matching manifest anchor(s) only when an independent predicate passes."""
    if not condition:
        failures.append(failure_msg)
        return False
    checked: list[str] = ctx.setdefault("checked_anchors", [])
    matched = [a for a in assertions if a == suffix or a.endswith(suffix)]
    if not matched:
        failures.append(f"No manifest assertion anchor matched suffix {suffix!r}")
        return False
    for anchor in matched:
        if anchor not in checked:
            checked.append(anchor)
    return True


def _check_terminal_done(
    events: Sequence[fixtures.FixtureEvent],
    expected_code: int,
    expected_outcome: str,
    failures: list[str],
) -> fixtures.FixtureEvent | None:
    """Verify exactly one terminal 'done' event matching expected exit_code and outcome."""
    done_evs = [e for e in events if e.point == "done"]
    if not done_evs:
        failures.append("Missing terminal 'done' event")
        return None
    if len(done_evs) != 1:
        failures.append(f"Expected exactly 1 'done' event, got {len(done_evs)}")
    done_ev = done_evs[-1]
    ev_code = done_ev.values.get("exit_code")
    ev_outcome = done_ev.values.get("outcome")
    if ev_code != expected_code or isinstance(ev_code, bool):
        failures.append(f"done.exit_code={ev_code!r} != {expected_code}")
    if ev_outcome != expected_outcome:
        failures.append(f"done.outcome={ev_outcome!r} != {expected_outcome!r}")
    return done_ev


def _check_backend_select_event(
    events: Sequence[fixtures.FixtureEvent],
    done_ev: fixtures.FixtureEvent | None,
    expected_backend: str,
    failures: list[str],
) -> fixtures.FixtureEvent | None:
    sel_evs = [e for e in events if e.point == "backend_select"]
    if not sel_evs:
        failures.append("Missing 'backend_select' event")
        return None
    sel_ev = sel_evs[-1]
    actual = sel_ev.values.get("backend")
    if actual != expected_backend:
        failures.append(f"backend_select.backend={actual!r} != {expected_backend!r}")
    if done_ev is not None and not (sel_ev.seq < done_ev.seq):
        failures.append(f"Event order violation: backend_select.seq={sel_ev.seq} not < done.seq={done_ev.seq}")
    return sel_ev


def _speculative_disposal_args(
    base: Path,
    *,
    wall_timeout: str = "2",
    receipt: Path | None = None,
    extra_workload: str = "",
) -> list[str]:
    workload = (
        "from pathlib import Path\n"
        "import sys, time\n"
        "base = Path(sys.argv[1])\n"
        "while not list(base.glob('headless-forensics-*/tree.json')): time.sleep(0.005)\n"
        "(base / 'observed-tree').touch()\n"
        + extra_workload
    )
    args = [
        "--wall-timeout", wall_timeout,
        "--idle-timeout", "1.5",
        "--kill-grace", "0.05",
        "--forensic-dir", str(base),
    ]
    if receipt is not None:
        args.extend(["--receipt", str(receipt)])
    args.extend(["--", sys.executable, "-c", workload, str(base)])
    return args


def _verify_path_under_dir(raw_path: Any, base_dir: Path, *, expected_name: str | None = None) -> tuple[bool, str]:
    if not isinstance(raw_path, str) or not raw_path:
        return False, f"expected non-empty path string, got {raw_path!r}"
    p = Path(raw_path)
    if expected_name is not None and p.name != expected_name:
        return False, f"path basename {p.name!r} != {expected_name!r} ({raw_path!r})"
    try:
        p.resolve().relative_to(base_dir.resolve())
    except ValueError:
        return False, f"path {raw_path!r} is outside isolated base {str(base_dir)!r}"
    return True, ""


def _wait_pid_dead_checked(pid: int, label: str, timeout: float = 3.0) -> tuple[bool, float, str | None]:
    start = time.monotonic()
    deadline = start + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True, round(time.monotonic() - start, 4), None
        except PermissionError:
            return False, round(time.monotonic() - start, 4), f"{label} pid={pid} still exists (PermissionError)"
        time.sleep(0.03)
    return False, round(time.monotonic() - start, 4), f"{label} pid={pid} remained alive after {timeout:.1f}s"


_SPECULATIVE_UNLINK_BACKENDS: dict[tuple[str, str], str] = {
    ("native", "native"): "native",
    ("selector", "selector"): "selector",
}

_SPECULATIVE_UNLINK_SIGNAL_VARIANTS: dict[tuple[str, str], signal.Signals] = {
    ("native_sigterm", "native"): signal.SIGTERM,
    ("native_sigint", "native"): signal.SIGINT,
    ("selector_sigterm", "selector"): signal.SIGTERM,
    ("selector_sigint", "selector"): signal.SIGINT,
}

_DUAL_SINK_DRAIN_VARIANTS: dict[tuple[str, str], signal.Signals | None] = {
    ("native_recover", "native"): None,
    ("native_sigterm", "native"): signal.SIGTERM,
    ("native_sigint", "native"): signal.SIGINT,
    ("selector_recover", "selector"): None,
    ("selector_sigterm", "selector"): signal.SIGTERM,
    ("selector_sigint", "selector"): signal.SIGINT,
}

_UNLAUNCHED_PRIORITY_VARIANTS: dict[tuple[str, str], tuple[int, str, str]] = {
    ("selector_rc125_open", "selector"): (125, "open", "wall_timeout"),
    ("selector_rc125_full", "selector"): (125, "full", "wall_timeout"),
    ("selector_rc126_open", "selector"): (126, "open", "spawn_error"),
    ("selector_rc126_full", "selector"): (126, "full", "spawn_error"),
    ("selector_rc127_open", "selector"): (127, "open", "spawn_error"),
    ("selector_rc127_full", "selector"): (127, "full", "spawn_error"),
}

_UNLAUNCHED_CLEAN_HOME_VARIANTS: dict[tuple[str, str], bool] = {
    ("native_eio", "native"): False,
    ("native_held", "native"): True,
    ("selector_eio", "selector"): False,
    ("selector_held", "selector"): True,
}

_WALL_CLIPPED_CLEANUP_VARIANTS: dict[tuple[str, str], bool] = {
    ("native_noreceipt", "native"): False,
    ("native_receipt", "native"): True,
    ("selector_noreceipt", "selector"): False,
    ("selector_receipt", "selector"): True,
}

_INVALID_RECEIPT_DIR_VARIANTS: dict[tuple[str, str], tuple[str, str]] = {
    ("selector_dot_open", "selector"): (".", "open"),
    ("selector_dot_full", "selector"): (".", "full"),
    ("selector_root_open", "selector"): ("/", "open"),
    ("selector_root_full", "selector"): ("/", "full"),
}

_EXACT_FD_ISOLATION_ERR = (
    "Cannot guarantee FD isolation: descriptor enumeration and kernel close-to-end primitives are unavailable"
)

_PDEATHSIG_VARIANTS: dict[tuple[str, str], tuple[bool, bool, bool]] = {
    ("pdeathsig_with_lease_disabled", "native"): (True, True, False),
    ("pdeathsig_without_lease_enabled", "native"): (True, False, True),
    ("pdeathsig_no_parent_watch_disabled", "native"): (False, False, False),
}

_SLICE_C_WORKER_EXIT_VARIANTS: dict[tuple[str, str], tuple[str, bool]] = {
    ("nonzero", "native"): ("probe_worker_exit:2", False),
    ("truncated", "native"): ("probe_protocol_truncated", True),
    ("invalid", "native"): ("probe_protocol_error", True),
}

_SLICE_C_LIVE_EOF_VARIANTS: dict[tuple[str, str], int] = {
    ("eperm_denied", "native"): errno.EPERM,
    ("esrch_gone", "native"): errno.ESRCH,
}

_SLICE_D_SAMPLER_FAILURE_VARIANTS: dict[tuple[str, str], tuple[str, str]] = {
    ("permission_error", "native"): ("PermissionError", "sample_unavailable"),
    ("file_not_found_error", "native"): ("FileNotFoundError", "sample_unavailable"),
    ("timeout_expired", "native"): ("TimeoutExpired", "probe_budget_elapsed"),
}

_SLICE_D_COLLECT_SINGLE_VARIANTS: set[tuple[str, str, str]] = {
    (
        "ForensicProbeTests.test_linux_stack_reads_at_most_one_byte_past_limit_and_does_not_elevate",
        "linux_stack_reads_at_most_one_byte_past_limit_and_does_not_elevate",
        "native",
    ),
    (
        "ForensicProbeTests.test_link_recovery_checks_identity_size_and_directory_at_advertisement",
        "link_recovery_checks_identity_size_and_directory_at_advertisement",
        "native",
    ),
    (
        "ForensicProbeTests.test_recycled_leader_is_rejected_before_census",
        "recycled_leader_is_rejected_before_census",
        "native",
    ),
    (
        "ForensicProbeTests.test_recycled_target_is_rejected_before_sampling",
        "recycled_target_is_rejected_before_sampling",
        "native",
    ),
    (
        "ForensicProbeTests.test_census_cannot_introduce_a_target_without_a_preexisting_birth_token",
        "census_cannot_introduce_a_target_without_a_preexisting_birth_token",
        "native",
    ),
    (
        "ForensicProbeTests.test_recycled_target_during_sample_discards_stack_without_erasing_the_tree",
        "recycled_target_during_sample_discards_stack_without_erasing_the_tree",
        "native",
    ),
    (
        "ForensicProbeTests.test_census_persists_only_safe_fields_and_excludes_other_groups_and_uids",
        "census_persists_only_safe_fields_and_excludes_other_groups_and_uids",
        "native",
    ),
    (
        "ForensicProbeTests.test_evidence_caps_and_target_order_are_applied_before_publication",
        "evidence_caps_and_target_order_are_applied_before_publication",
        "native",
    ),
    (
        "ForensicProbeTests.test_failed_fsync_does_not_publish_a_false_tree_path_or_sample",
        "failed_fsync_does_not_publish_a_false_tree_path_or_sample",
        "native",
    ),
}


def _check_fp_done(
    events: Sequence[fixtures.FixtureEvent],
    failures: list[str],
) -> tuple[fixtures.FixtureEvent | None, dict[str, Any]]:
    done_evs = [e for e in events if e.point == "done"]
    if not done_evs:
        failures.append("Missing terminal 'done' event")
        return None, {}
    if len(done_evs) != 1:
        failures.append(f"Expected exactly 1 'done' event, got {len(done_evs)}")
    done_ev = done_evs[-1]
    forensics = done_ev.values.get("forensics")
    if not isinstance(forensics, dict):
        failures.append(f"done.forensics missing or not dict: {forensics!r}")
        return done_ev, {}
    return done_ev, forensics


def _pid_is_gone_or_linux_zombie(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    if sys.platform.startswith("linux"):
        stat_file = Path(f"/proc/{pid}/stat")
        try:
            if not stat_file.exists():
                return True
            raw = stat_file.read_bytes()
            if raw.rsplit(b")", 1)[1].split()[0] == b"Z":
                return True
        except OSError:
            return True
    return False


def _pgid_is_alive(pgid: int) -> bool:
    if pgid <= 1:
        return False
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _check_reap_done(
    events: Sequence[fixtures.FixtureEvent],
    expected_code: int,
    failures: list[str],
    label: str = "",
) -> fixtures.FixtureEvent | None:
    prefix = f"{label}: " if label else ""
    done_evs = [e for e in events if e.point == "done"]
    if not done_evs:
        failures.append(f"{prefix}Missing terminal 'done' event")
        return None
    if len(done_evs) != 1:
        failures.append(f"{prefix}Expected exactly 1 'done' event, got {len(done_evs)}")
    done_ev = done_evs[-1]
    ev_code = done_ev.values.get("exit_code")
    if ev_code != expected_code or isinstance(ev_code, bool):
        failures.append(f"{prefix}done.exit_code={ev_code!r} != {expected_code}")
    return done_ev


def _run_secondary_rust_fault_cmd(
    fault_bin: Path,
    case_id: str,
    variant_key: str,
    backend: str,
    root: Path,
    cli_args: Sequence[str],
    full_env: dict[str, str],
    guard: fixtures.ResourceGuard,
    *,
    timeout_s: float = 5.0,
    inject_fixture_fd: bool = False,
) -> dict[str, Any]:
    sub_session = fixtures.FixtureSession(case_id, variant_key, backend, root)
    try:
        resolved_args = [
            a.replace("__FIXTURE_FD__", str(sub_session.child_fd)) if inject_fixture_fd else a
            for a in cli_args
        ]
        argv = [str(fault_bin), "--fixture-fd", str(sub_session.child_fd), *resolved_args]
        t0 = time.monotonic()
        sub_proc = guard.track_proc(subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(root),
            env=full_env,
            pass_fds=(sub_session.child_fd,),
        ))
        sub_pid = sub_proc.pid
        sub_session.close_child_side()
        sub_session.send_handshake()
        try:
            out_b, err_b = sub_proc.communicate(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            sub_proc.kill()
            out_b, err_b = sub_proc.communicate(timeout=1.5)
            return {
                "pid": sub_pid,
                "returncode": sub_proc.returncode,
                "stdout": (out_b or b"").decode("utf-8", "replace"),
                "stderr": (err_b or b"").decode("utf-8", "replace"),
                "elapsed_s": round(time.monotonic() - t0, 4),
                "events": sub_session.drain_until_eof(time.monotonic() + 0.5),
                "timed_out": True,
                "fixture_fd": sub_session.child_fd,
            }
        elapsed_s = round(time.monotonic() - t0, 4)
        sub_events = sub_session.drain_until_eof(time.monotonic() + 0.5)
        return {
            "pid": sub_pid,
            "returncode": sub_proc.returncode,
            "stdout": (out_b or b"").decode("utf-8", "replace"),
            "stderr": (err_b or b"").decode("utf-8", "replace"),
            "elapsed_s": elapsed_s,
            "events": sub_events,
            "timed_out": False,
            "fixture_fd": sub_session.child_fd,
        }
    finally:
        sub_session.close()


def _fd_isolation_probe_code(sentinels: Sequence[int]) -> str:
    return (
        "import errno, json, os\n"
        f"sentinels = {list(sentinels)!r}\n"
        "fixture_fd = __FIXTURE_FD__\n"
        "errnos = {}\n"
        "for fd in sentinels:\n"
        "    try:\n"
        "        os.fstat(fd)\n"
        "        errnos[str(fd)] = None\n"
        "    except OSError as exc:\n"
        "        errnos[str(fd)] = exc.errno\n"
        "try:\n"
        "    os.fstat(fixture_fd)\n"
        "    errnos['fixture_fd'] = None\n"
        "except OSError as exc:\n"
        "    errnos['fixture_fd'] = exc.errno\n"
        "print(json.dumps(errnos))\n"
    )


def _run_rust_f_variant(
    target: TargetSpec,
    case_id: str,
    variant_key: str,
    backend: str,
    assertions: Sequence[str],
) -> dict[str, Any]:
    """Execute one F variant against Rust --fault-bin using the --fixture-fd LF JSON protocol."""
    assert target.fault_bin is not None and target.fault_sha256 is not None
    script = fixtures.FAULT_SCRIPTS[(case_id, variant_key)]
    with fixtures.ResourceGuard() as guard:
        root = guard.mkdtemp("hconf_rf_")
        env = fixtures.build_isolated_env(root)
        session = fixtures.FixtureSession(case_id, variant_key, backend, root)
        failures: list[str] = []
        observed: dict[str, Any] = {"script_family": script.family}
        sut_pid: int | None = None
        ctx: dict[str, Any] = {}
        protocol_error = False
        ev_failures: list[str] = []

        try:
            # Build ordinary CLI argv + fixture setup per case family
            cli_args, extra_env, stderr_arg, stdin_opt, ctx = _prepare_rust_f_invocation(
                case_id, variant_key, backend, root, guard,
            )
            missing_def = ctx.get("missing_definition")
            if missing_def is not None:
                observed["missing_definition"] = missing_def
                observed["failures"] = [missing_def]
                return _make_record(
                    case_id=case_id,
                    variant_key=variant_key,
                    backend=backend,
                    lane="F",
                    exe_sha256=target.fault_sha256,
                    pid=None,
                    observed=observed,
                    checked=[],
                    verdict="blocked",
                    scratch_root=root,
                )

            full_env = {**env, **extra_env}
            if ctx.get("inject_fixture_fd_placeholder"):
                cli_args = [a.replace("__FIXTURE_FD__", str(session.child_fd)) for a in cli_args]
            ctx["fixture_fd"] = session.child_fd
            ctx["fault_bin"] = target.fault_bin
            ctx["full_env"] = full_env
            ctx["guard"] = guard
            argv = [str(target.fault_bin), "--fixture-fd", str(session.child_fd), *cli_args]
            rlimit_cfg = ctx.get("child_rlimit_launcher")
            if rlimit_cfg is not None:
                sentinels_cfg = list(rlimit_cfg["sentinels"])
                rlimit_pair = rlimit_cfg.get("rlimit")
                rlimit_line = (
                    f"resource.setrlimit(resource.RLIMIT_NOFILE, {tuple(rlimit_pair)!r})\n"
                    if rlimit_pair is not None
                    else ""
                )
                launcher_code = (
                    "import os, resource, sys\n"
                    "r, w = os.pipe()\n"
                    f"for fd in {sentinels_cfg!r}:\n"
                    "    os.dup2(r, fd, inheritable=True)\n"
                    f"os.set_inheritable({session.child_fd}, True)\n"
                    f"{rlimit_line}"
                    f"os.execve({argv[0]!r}, {argv!r}, os.environ)\n"
                )
                spawn_argv = [sys.executable, "-c", launcher_code]
            else:
                spawn_argv = argv
            start = time.monotonic()
            proc = guard.track_proc(subprocess.Popen(
                spawn_argv,
                stdin=stdin_opt,
                stdout=ctx.get("stdout_fd", subprocess.PIPE),
                stderr=stderr_arg,
                cwd=str(ctx.get("cwd", root)),
                env=full_env,
                pass_fds=(session.child_fd, *ctx.get("pass_fds", ())),
            ))
            sut_pid = proc.pid
            ctx["sut_pid"] = sut_pid
            session.close_child_side()
            session.send_handshake()

            # Execute finite driver_actions on held barriers
            _drive_rust_f_actions(script, session, proc, ctx, start, failures)

            # Collect process completion and drain fixture socket
            strict_deadline = ctx.get("strict_deadline_s")
            if strict_deadline is not None:
                timeout_left = max(0.0, strict_deadline - (time.monotonic() - start))
            else:
                timeout_left = max(0.5, ctx.get("timeout_s", 5.0) - (time.monotonic() - start))
            out_bytes, err_bytes = b"", b""
            if ctx.get("communicated_in_actions"):
                out_bytes = ctx.get("captured_out", b"")
                err_bytes = ctx.get("captured_err", b"")
            elif proc.poll() is None:
                if strict_deadline is not None and timeout_left <= 0.0:
                    proc.kill()
                    proc.wait(timeout=1.5)
                    failures.append(
                        f"Rust fault-bin exceeded strict deadline {strict_deadline:.2f}s for {case_id}:{variant_key}"
                    )
                else:
                    try:
                        if ctx.get("raw_pipes"):
                            proc.wait(timeout=timeout_left)
                        else:
                            out_b, err_b = proc.communicate(timeout=timeout_left)
                            out_bytes = out_b or b""
                            err_bytes = err_b or b""
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=1.5)
                        failures.append(f"Rust fault-bin timed out for {case_id}:{variant_key}")
            else:
                if not ctx.get("raw_pipes"):
                    out_b, err_b = proc.communicate(timeout=1.0)
                    out_bytes = out_b or b""
                    err_bytes = err_b or b""
            elapsed = ctx.get("total_elapsed_s", time.monotonic() - start)
            if strict_deadline is not None and elapsed > strict_deadline:
                failures.append(
                    f"Command elapsed {elapsed:.4f}s exceeded strict deadline {strict_deadline:.2f}s for {case_id}:{variant_key}"
                )
            events = session.drain_until_eof(time.monotonic() + 0.5)

            if ctx.get("run_row13_positive_control"):
                ctrl_res = _run_secondary_rust_fault_cmd(
                    target.fault_bin,
                    case_id,
                    variant_key,
                    backend,
                    root,
                    ["--reap-stale-leases", "--lease-dir", str(ctx["ctrl_lease_dir"])],
                    full_env,
                    guard,
                    timeout_s=5.0,
                )
                ctx["row13_positive_control"] = ctrl_res
                ev_failures = oracles.check_fault_script_events(script, ctrl_res["events"])
            elif ctx.get("use_reap_events_for_oracle"):
                ev_failures = oracles.check_fault_script_events(script, ctx.get("reap_events", ()))
            else:
                ev_failures = oracles.check_fault_script_events(script, events)
            failures.extend(ev_failures)

            if ctx.get("run_row18_fourth_subcheck"):
                sub_lease_dir: Path = ctx["subcheck_lease_dir"]
                sub_res = _run_secondary_rust_fault_cmd(
                    target.fault_bin,
                    case_id,
                    variant_key,
                    backend,
                    root,
                    [
                        "--no-parent-watch",
                        "--lease-dir",
                        str(sub_lease_dir),
                        "--",
                        sys.executable,
                        "-c",
                        _fd_isolation_probe_code(()),
                    ],
                    full_env,
                    guard,
                    timeout_s=5.0,
                    inject_fixture_fd=True,
                )
                ctx["row18_fourth_subcheck"] = sub_res
                sub_ev_failures = oracles.check_fault_script_events(script, sub_res["events"])
                for sf in sub_ev_failures:
                    failures.append(f"fourth_subcheck: {sf}")

            # Run family-specific postcondition oracle
            post_failures, post_obs = _verify_rust_f_postconditions(
                case_id, variant_key, proc.returncode, out_bytes, err_bytes, elapsed, events, ctx, assertions,
            )
            failures.extend(post_failures)
            observed.update({
                "returncode": proc.returncode,
                "elapsed_s": round(elapsed, 4),
                "events": [{"seq": e.seq, "point": e.point, "values": e.values} for e in events],
                **post_obs,
            })
        except fixtures.FixtureProtocolError as exc:
            protocol_error = True
            failures.append(f"FixtureProtocolError: {exc}")
        finally:
            if ctx.get("lease_launch_case"):
                gate_ev = ctx.get("event:capture_pid_lstart")
                if gate_ev is not None:
                    cpid = gate_ev.values.get("child_pid")
                    if isinstance(cpid, int) and not isinstance(cpid, bool) and cpid > 0:
                        guard.track_pid(cpid)
            for owned_pid in ctx.get("owned_pids", ()):
                if isinstance(owned_pid, int) and not isinstance(owned_pid, bool) and owned_pid > 0:
                    guard.track_pid(owned_pid)
            session.close()

        missing_post = ctx.get("missing_postcondition")
        if missing_post is not None:
            observed["missing_definition"] = missing_post
            if failures:
                observed["failures"] = failures
            has_runtime_fail = protocol_error or bool(ev_failures)
            return _make_record(
                case_id=case_id,
                variant_key=variant_key,
                backend=backend,
                lane="F",
                exe_sha256=target.fault_sha256,
                pid=sut_pid,
                observed=observed,
                checked=[],
                verdict="fail" if has_runtime_fail else "blocked",
                scratch_root=root,
            )

        if ctx.get("use_earned_anchors"):
            checked_anchors: list[str] = list(ctx.get("checked_anchors", []))
            if not failures:
                missing_anchors = [a for a in assertions if a not in checked_anchors]
                if missing_anchors:
                    failures.append(
                        f"Incomplete verification: manifest anchor(s) not earned: {missing_anchors}"
                    )
        elif ctx.get("lease_launch_case"):
            checked_anchors = list(ctx.get("checked_anchors", []))
        elif protocol_error:
            checked_anchors = []
        else:
            checked_anchors = list(assertions)

        if failures:
            observed["failures"] = failures
        return _make_record(
            case_id=case_id,
            variant_key=variant_key,
            backend=backend,
            lane="F",
            exe_sha256=target.fault_sha256,
            pid=sut_pid,
            observed=observed,
            checked=checked_anchors,
            verdict="pass" if not failures else "fail",
            scratch_root=root,
        )


def _prepare_rust_f_invocation(
    case_id: str,
    variant_key: str,
    backend: str,
    root: Path,
    guard: fixtures.ResourceGuard,
) -> tuple[list[str], dict[str, str], Any, Any, dict[str, Any]]:
    """Build exact CLI arguments, pipes, and temp files for a Rust F variant."""
    extra_env: dict[str, str] = {}
    stderr_arg: Any = subprocess.PIPE
    stdin_opt: Any = subprocess.DEVNULL
    ctx: dict[str, Any] = {"root": root, "timeout_s": 5.0}

    if case_id == "HeadlessExecTests.test_missing_system_temp_preserves_timeout_with_forensics_auto_and_off":
        mode = "auto" if variant_key == "mode_auto" else "off"
        ctx["mode"] = mode
        return ["--forensics", mode, "--idle-timeout", "0.2", "--kill-grace", "0.05", "--", "/bin/sleep", "5"], extra_env, stderr_arg, stdin_opt, ctx

    if case_id == "HeadlessExecTests.test_real_shared_pipe_priority_dispatch_and_full_cutoff_on_both_pollers":
        mode = variant_key.split("_", 1)[1]
        receipt = root / "receipt.json"
        r_fd, w_fd = os.pipe()
        alias = os.dup(w_fd)
        for fd in (r_fd, w_fd, alias):
            guard.track_fd(fd)
        os.set_blocking(r_fd, False)
        ctx.update({
            "mode": mode, "receipt": receipt, "reader": r_fd, "writer": w_fd, "alias": alias,
            "flags_initial": fcntl.fcntl(alias, fcntl.F_GETFL), "stdout_fd": w_fd, "raw_pipes": True, "timeout_s": 2.0,
        })
        cli = [
            "--wall-timeout", "0.55", "--kill-grace", "0.02", "--forensics", "off",
            "--receipt", str(receipt), "--", sys.executable, "-c",
            "import os,time; os.write(1,b'O'*1536); os.write(2,b'E'*1536); time.sleep(10)",
        ]
        return cli, extra_env, w_fd, stdin_opt, ctx

    if case_id == "HeadlessExecTests.test_post_loop_outcome_sink_receipt_matrix":
        parts = variant_key.split("_")
        idx = int(parts[1][1:])
        sink = parts[-1]
        want_receipt = parts[-2] == "receipt"
        matrix_cases = [
            (0, "completed", "pass"), (23, "completed", "sys.exit(23)"),
            (143, "completed", "os.kill(os.getpid(), signal.SIGTERM)"),
            (124, "idle_timeout", "time.sleep(2)"), (125, "wall_timeout", "time.sleep(2)"),
            (129, "parent_died", "time.sleep(2)"),
            (143, "signal_terminated", "time.sleep(.03); os.kill(os.getppid(), signal.SIGTERM); time.sleep(2)"),
            (130, "signal_terminated", "time.sleep(.03); os.kill(os.getppid(), signal.SIGINT); time.sleep(2)"),
        ]
        code, outcome, workload = matrix_cases[idx]
        receipt = root / f"matrix-{variant_key}.json"
        args = [
            "--wall-timeout", "0.15" if outcome == "wall_timeout" else "0.65",
            "--idle-timeout", "0.12" if outcome == "idle_timeout" else "1",
            "--kill-grace", "0.02", "--forensics", "off",
        ]
        if want_receipt:
            args.extend(["--receipt", str(receipt)])
        args.extend(["--", sys.executable, "-c", "import os, signal, sys, time; " + workload])
        stderr_arg = fixtures.create_stderr_sink(sink, guard)
        ctx.update({"code": code, "outcome": outcome, "want_receipt": want_receipt, "sink": sink, "receipt": receipt, "timeout_s": 2.0})
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if case_id == "HeadlessExecTests.test_faulted_final_io_preserves_latch_and_filesystem_ownership":
        _, fault, sig_k = variant_key.split("_")
        receipt = root / "receipt.json"
        receipt.write_text('{"previous":true}\n', encoding="utf-8")
        receipt.chmod(0o400)
        args = ["--wall-timeout", "0.65", "--kill-grace", "0.05", "--forensics", "off", "--receipt", str(receipt)]
        if fault == "lease":
            args.extend(["--lease-dir", str(root / "leases")])
        if fault == "home":
            args.extend(["--env-mode", "clean"])
        args.extend(["--", "/bin/sh", "-c", "exit 23"])
        extra_env["TMPDIR"] = str(root)
        ctx.update({"fault": fault, "sig_k": sig_k, "receipt": receipt, "timeout_s": 2.0})
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if case_id == "HeadlessExecTests.test_cancel_after_last_receipt_check_revokes_actual_rename_on_both_pollers":
        receipt = root / "receipt.json"
        receipt.write_text('{"old":true}', encoding="utf-8")
        args = ["--wall-timeout", "0.75", "--forensics", "off", "--receipt", str(receipt), "--", "/bin/sh", "-c", "exit 23"]
        ctx.update({"receipt": receipt, "timeout_s": 2.0})
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "HeadlessExecTests.test_unlaunched_clean_home_failure_or_stall_is_in_both_reporters"
        and (variant_key, backend) in _UNLAUNCHED_CLEAN_HOME_VARIANTS
    ):
        held = _UNLAUNCHED_CLEAN_HOME_VARIANTS[(variant_key, backend)]
        base = root / "home_tmp"
        base.mkdir()
        receipt = base / "receipt.json"
        args = [
            "--wall-timeout", "0.55", "--env-mode", "clean", "--forensics", "off",
            "--receipt", str(receipt), "--", "headless-test-no-such-executable",
        ]
        extra_env["TMPDIR"] = str(base)
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "receipt": receipt,
            "held": held,
            "timeout_s": 1.25,
            "strict_deadline_s": 1.25,
        })
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "HeadlessExecTests.test_cli_stalled_speculative_unlink_preserves_completed_receipt"
        and (variant_key, backend) in _SPECULATIVE_UNLINK_BACKENDS
    ):
        base = root / "speculative_stalled"
        base.mkdir()
        receipt = base / "receipt.json"
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "receipt": receipt,
            "timeout_s": 3.0,
            "strict_deadline_s": 3.0,
        })
        return _speculative_disposal_args(base, wall_timeout="2", receipt=receipt), extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "HeadlessExecTests.test_cli_signal_interrupts_stalled_speculative_unlink_without_receipt"
        and (variant_key, backend) in _SPECULATIVE_UNLINK_SIGNAL_VARIANTS
    ):
        base = root / "speculative_signal"
        base.mkdir()
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "signal": _SPECULATIVE_UNLINK_SIGNAL_VARIANTS[(variant_key, backend)],
            "timeout_s": 3.0,
        })
        return _speculative_disposal_args(base, wall_timeout="2", receipt=None), extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "HeadlessExecTests.test_invalidated_probe_reports_cleanup_failure_after_activity"
        and (variant_key, backend) in _SPECULATIVE_UNLINK_BACKENDS
    ):
        base = root / "speculative_invalidated"
        base.mkdir()
        receipt = base / "receipt.json"
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "receipt": receipt,
            "timeout_s": 3.0,
            "strict_deadline_s": 3.0,
        })
        args = _speculative_disposal_args(
            base,
            wall_timeout="2",
            receipt=receipt,
            extra_workload="print('fresh activity', flush=True)\ntime.sleep(0.20)\n",
        )
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "HeadlessExecTests.test_signals_and_reader_recovery_when_both_streams_are_full"
        and (variant_key, backend) in _DUAL_SINK_DRAIN_VARIANTS
    ):
        sig = _DUAL_SINK_DRAIN_VARIANTS[(variant_key, backend)]
        out_r, out_w = os.pipe()
        err_r, err_w = os.pipe()
        for fd in (out_r, out_w, err_r, err_w):
            guard.track_fd(fd)
        os.set_blocking(out_r, False)
        os.set_blocking(err_r, False)
        filled_out = fixtures.fill_pipe_nonblocking(out_w, b"x")
        filled_err = fixtures.fill_pipe_nonblocking(err_w, b"x")
        os.set_blocking(out_w, True)
        os.set_blocking(err_w, True)
        receipt = root / "receipt.json"
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "signal": sig,
            "out_r": out_r,
            "out_w": out_w,
            "err_r": err_r,
            "err_w": err_w,
            "filled_out": filled_out,
            "filled_err": filled_err,
            "receipt": receipt,
            "stdout_fd": out_w,
            "raw_pipes": True,
            "timeout_s": 1.5,
        })
        args = [
            "--wall-timeout", "0.5", "--forensics", "off", "--receipt", str(receipt),
            "--", "/bin/sh", "-c", "printf output; printf error >&2; exit 23",
        ]
        return args, extra_env, err_w, stdin_opt, ctx

    if (
        case_id == "HeadlessExecTests.test_unlaunched_outcomes_share_bounded_priority_reporter"
        and (variant_key, backend) in _UNLAUNCHED_PRIORITY_VARIANTS
    ):
        code, sink, expected_outcome = _UNLAUNCHED_PRIORITY_VARIANTS[(variant_key, backend)]
        denied = root / "not-executable"
        denied.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        denied.chmod(0o644)
        cmd_map = {
            125: ("/bin/true", "0.000001"),
            126: (str(denied), "0.6"),
            127: (str(root / "does-not-exist"), "0.6"),
        }
        cmd_path, wall = cmd_map[code]
        stderr_arg = fixtures.create_stderr_sink(sink, guard)
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "expected_code": code,
            "expected_outcome": expected_outcome,
            "sink": sink,
            "expected_backend": backend,
            "timeout_s": 1.0,
            "strict_deadline_s": 1.0,
        })
        return ["--wall-timeout", wall, "--", cmd_path], extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "HeadlessExecTests.test_wall_clipped_cleanup_still_gets_priority_window"
        and (variant_key, backend) in _WALL_CLIPPED_CLEANUP_VARIANTS
    ):
        want_receipt = _WALL_CLIPPED_CLEANUP_VARIANTS[(variant_key, backend)]
        base = root / "wall_clipped"
        base.mkdir()
        receipt = base / "receipt.json"
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "want_receipt": want_receipt,
            "receipt": receipt,
            "timeout_s": 2.0,
            "strict_deadline_s": 2.0,
        })
        args = _speculative_disposal_args(base, wall_timeout="1.25", receipt=receipt if want_receipt else None)
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "HeadlessExecTests.test_invalid_receipt_directory_does_not_replace_child_exit"
        and (variant_key, backend) in _INVALID_RECEIPT_DIR_VARIANTS
    ):
        receipt_arg, sink = _INVALID_RECEIPT_DIR_VARIANTS[(variant_key, backend)]
        scratch_cwd = root / "invalid_receipt_cwd"
        scratch_cwd.mkdir()
        stderr_arg = fixtures.create_stderr_sink(sink, guard)
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "receipt_arg": receipt_arg,
            "sink": sink,
            "expected_backend": backend,
            "cwd": scratch_cwd,
            "scratch_cwd": scratch_cwd,
            "timeout_s": 1.0,
            "strict_deadline_s": 1.0,
        })
        args = ["--receipt", receipt_arg, "--forensics", "off", "--", "/bin/sh", "-c", "exit 23"]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "HeadlessExecTests.test_selector_wall_timeout_keeps_evidence_after_stderr_progress"
        and (variant_key, backend) == ("selector_wall_evidence", "selector")
    ):
        pid_file = root / "pids.json"
        receipt = root / "receipt.json"
        code = fixtures.atomic_pid_writer_snippet(
            pid_file,
            spawn_grandchild=True,
            sig_ign_grandchild=True,
            tail_action=(
                "while True:\n"
                "    print('tick', file=__import__('sys').stderr, flush=True)\n"
                "    time.sleep(0.05)\n"
            ),
        )
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "pid_file": pid_file,
            "receipt": receipt,
            "expected_backend": backend,
            "owned_pids": [],
            "timeout_s": 4.0,
            "strict_deadline_s": 4.0,
        })
        args = [
            "--idle-timeout", "0.45", "--wall-timeout", "1.1", "--kill-grace", "0.15",
            "--receipt", str(receipt), "--", sys.executable, "-c", code,
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "HeadlessExecTests.test_reap_stale_leases_handles_large_70kb_lease_without_truncation"
        and (variant_key, backend) == ("large_70kb_synthetic_boot_census", "native")
    ):
        lease_dir = root / "large_lease_dir"
        lease_dir.mkdir()
        lp = lease_dir / "large.lease.json"
        lp.write_text(
            json.dumps({
                "schema_version": 1,
                "boot_id": "boottime:test.1",
                "pgid": 8675309,
                "child_lstart_utc": "Wed Dec 9 21:00:00 2026",
                "command": ["echo", "x" * 72000],
            }),
            encoding="utf-8",
        )
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "lease_dir": lease_dir,
            "lease_path": lp,
            "lease_size": lp.stat().st_size,
            "timeout_s": 5.0,
        })
        return ["--reap-stale-leases", "--lease-dir", str(lease_dir)], extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "HeadlessExecTests.test_reap_stale_leases_retains_lease_and_exits_nonzero_when_ps_census_fails"
        and (variant_key, backend) == ("reap_stale_leases_retains_lease_and_exits_nonzero_when_ps_census_fails", "native")
    ):
        lease_dir = root / "census_fail_dir"
        lease_dir.mkdir()
        lp = lease_dir / "census.lease.json"
        lp.write_text(
            json.dumps({
                "schema_version": 1,
                "boot_id": "boottime:test.1",
                "pgid": 8675309,
                "child_lstart_utc": "Wed Dec 9 21:00:00 2026",
            }),
            encoding="utf-8",
        )
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "lease_dir": lease_dir,
            "lease_path": lp,
            "timeout_s": 5.0,
        })
        return ["--reap-stale-leases", "--lease-dir", str(lease_dir)], extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "HeadlessExecTests.test_reap_stale_leases_retains_lease_without_verified_identity_and_never_signals"
        and (variant_key, backend) == ("missing_lstart_negative_signal_spy", "native")
    ):
        lease_dir = root / "missing_id_dir"
        lease_dir.mkdir()
        lp = lease_dir / "missing_id.lease.json"
        lp.write_text(
            json.dumps({
                "schema_version": 1,
                "boot_id": "boottime:test.1",
                "pgid": 8675309,
                "child_lstart_utc": None,
            }),
            encoding="utf-8",
        )
        ctrl_dir = root / "control_nonmember_dir"
        ctrl_dir.mkdir()
        ctrl_lp = ctrl_dir / "nonmember.lease.json"
        ctrl_lp.write_text(
            json.dumps({
                "schema_version": 1,
                "boot_id": "boottime:test.1",
                "pgid": 8675310,
                "child_lstart_utc": "Wed Dec 9 21:00:00 2026",
            }),
            encoding="utf-8",
        )
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "lease_dir": lease_dir,
            "lease_path": lp,
            "ctrl_lease_dir": ctrl_dir,
            "ctrl_lease_path": ctrl_lp,
            "run_row13_positive_control": True,
            "timeout_s": 5.0,
        })
        return ["--reap-stale-leases", "--lease-dir", str(lease_dir)], extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "HeadlessExecTests.test_reap_stale_leases_retains_lease_when_group_survives_kill"
        and (variant_key, backend) == ("reap_stale_leases_retains_lease_when_group_survives_kill", "native")
    ):
        lease_dir = root / "surviving_group_dir"
        lease_dir.mkdir()
        lp = lease_dir / "survive.lease.json"
        lp.write_text(
            json.dumps({
                "schema_version": 1,
                "boot_id": "boottime:test.1",
                "pgid": 8675309,
                "child_lstart_utc": "Wed Dec 9 21:00:00 2026",
            }),
            encoding="utf-8",
        )
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "lease_dir": lease_dir,
            "lease_path": lp,
            "timeout_s": 5.0,
        })
        return ["--reap-stale-leases", "--lease-dir", str(lease_dir)], extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "HeadlessExecTests.test_reap_stale_leases_retains_leaderless_group_without_positive_proof"
        and (variant_key, backend) == ("reap_stale_leases_retains_leaderless_group_without_positive_proof", "native")
    ):
        lease_dir = root / "leaderless_dir"
        lease_dir.mkdir()
        lp = lease_dir / "leaderless.lease.json"
        lp.write_text(
            json.dumps({
                "schema_version": 1,
                "boot_id": "boottime:test.1",
                "pgid": 20,
                "child_lstart_utc": "Mon Dec 7 08:00:00 2026",
            }),
            encoding="utf-8",
        )
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "lease_dir": lease_dir,
            "lease_path": lp,
            "timeout_s": 5.0,
        })
        return ["--reap-stale-leases", "--lease-dir", str(lease_dir)], extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "HeadlessExecTests.test_macos_clock_step_preserves_boot_session_uuid_and_reaps_same_boot_orphan"
        and (variant_key, backend) == ("clock_step_reaps_same_boot_orphan", "native")
    ):
        lease_dir = root / "clock_step_leases"
        pids_file = root / "clock_step_pids.json"
        victim_code = fixtures.atomic_pid_writer_snippet(
            pids_file,
            spawn_grandchild=True,
            sig_ign_grandchild=True,
            tail_action="time.sleep(60)",
        )
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "lease_dir": lease_dir,
            "pids_file": pids_file,
            "owned_pids": [],
            "stdout_fd": subprocess.DEVNULL,
            "timeout_s": 8.0,
        })
        args = [
            "--lease-dir", str(lease_dir),
            "--idle-timeout", "30",
            "--wall-timeout", "60",
            "--kill-grace", "0.2",
            "--", sys.executable, "-c", victim_code,
        ]
        return args, extra_env, subprocess.DEVNULL, stdin_opt, ctx

    if (
        case_id == "HeadlessExecTests.test_macos_clock_step_preserves_boot_session_uuid_and_reaps_same_boot_orphan"
        and (variant_key, backend) == ("missing_boot_uuid_fails_closed", "native")
    ):
        fail_dir = root / "boot_uuid_fail_leases"
        fail_dir.mkdir()
        fail_lease = fail_dir / "pending.lease.json"
        fail_lease.write_text(
            json.dumps({
                "schema_version": 1,
                "boot_id": "darwin:00000000-0000-0000-0000-000000000001",
                "pgid": 8675309,
                "child_lstart_utc": "Wed Dec 9 21:00:00 2026",
            }),
            encoding="utf-8",
        )
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "lease_dir": fail_dir,
            "lease_path": fail_lease,
            "timeout_s": 5.0,
        })
        return ["--reap-stale-leases", "--lease-dir", str(fail_dir), "--kill-grace", "0.1"], extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "HeadlessExecTests.test_fd_isolation_fallback_closes_sentinel_above_lowered_limit_or_fails_closed"
        and (variant_key, backend) == ("lowered_rlimit_closes_sentinels", "native")
    ):
        soft_limit, _ = resource.getrlimit(resource.RLIMIT_NOFILE)
        sentinels = [200] + ([70000] if soft_limit > 70000 else [])
        probe_code = _fd_isolation_probe_code(sentinels)
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "sentinels": sentinels,
            "inject_fixture_fd_placeholder": True,
            "child_rlimit_launcher": {"sentinels": sentinels, "rlimit": (128, 128)},
            "timeout_s": 5.0,
            "strict_deadline_s": 5.0,
        })
        return ["--", sys.executable, "-c", probe_code], extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "HeadlessExecTests.test_fd_isolation_fallback_closes_sentinel_above_lowered_limit_or_fails_closed"
        and (variant_key, backend) == ("linux_close_range_and_enosys", "native")
    ):
        probe_code = _fd_isolation_probe_code(())
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "inject_fixture_fd_placeholder": True,
            "timeout_s": 5.0,
            "strict_deadline_s": 5.0,
        })
        return ["--", sys.executable, "-c", probe_code], extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "HeadlessExecTests.test_fd_isolation_fallback_closes_sentinel_above_lowered_limit_or_fails_closed"
        and (variant_key, backend) == ("unverifiable_fd_coverage_refuses_launch", "native")
    ):
        lease_dir = root / "unverified_fd_leases"
        marker = root / "unverified_fd_marker.txt"
        _, cur_hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        rlimit_pair = (128, min(131072, cur_hard))
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "lease_dir": lease_dir,
            "marker": marker,
            "child_rlimit_launcher": {"sentinels": [200], "rlimit": rlimit_pair},
            "timeout_s": 5.0,
            "strict_deadline_s": 5.0,
        })
        args = ["--lease-dir", str(lease_dir), "--", "/usr/bin/touch", str(marker)]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "HeadlessExecTests.test_linux_pdeathsig_disabled_when_lease_dir_configured"
        and (variant_key, backend) in _PDEATHSIG_VARIANTS
    ):
        watch_parent, has_lease, expect_called = _PDEATHSIG_VARIANTS[(variant_key, backend)]
        lease_dir = root / f"linux_sim_leases_{variant_key}"
        args: list[str] = []
        if not watch_parent:
            args.append("--no-parent-watch")
        if has_lease:
            args.extend(["--lease-dir", str(lease_dir)])
        args.extend(["--", sys.executable, "-c", _fd_isolation_probe_code(())])
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "watch_parent": watch_parent,
            "has_lease": has_lease,
            "expect_called": expect_called,
            "lease_dir": lease_dir if has_lease else None,
            "inject_fixture_fd_placeholder": True,
            "timeout_s": 5.0,
            "strict_deadline_s": 5.0,
        })
        if variant_key == "pdeathsig_no_parent_watch_disabled":
            ctx["run_row18_fourth_subcheck"] = True
            ctx["subcheck_lease_dir"] = root / "linux_sim_leases_nowatch_with_lease"
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if case_id == "HeadlessExecTests.test_stalled_lease_setup_is_pending_and_never_releases_the_workload_gate":
        lease_dir = root / "leases"
        marker = root / "workload"
        receipt = root / "receipt.json"
        ctx.update({
            "lease_launch_case": True,
            "lease_dir": lease_dir,
            "marker": marker,
            "receipt": receipt,
            "timeout_s": 1.5,
            "strict_deadline_s": 1.5,
            "checked_anchors": [],
            "owned_pids": [],
        })
        args = [
            "--wall-timeout", "0.55", "--kill-grace", "0.05", "--forensics", "off",
            "--lease-dir", str(lease_dir),
            "--receipt", str(receipt),
            "--", "/usr/bin/touch", str(marker),
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if case_id == "HeadlessExecTests.test_directory_fsync_eio_fails_closed_without_publishing_or_starting_workload":
        lease_dir = root / "fsync_eio_leases"
        marker = root / "fsync_eio_marker.txt"
        ctx.update({
            "lease_launch_case": True,
            "lease_dir": lease_dir,
            "marker": marker,
            "timeout_s": 5.0,
            "strict_deadline_s": 5.0,
            "checked_anchors": [],
            "owned_pids": [],
        })
        args = ["--lease-dir", str(lease_dir), "--", "/usr/bin/touch", str(marker)]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if case_id == "HeadlessExecTests.test_wrapper_sigkill_at_preexec_gate_prevents_workload_and_leaves_no_orphan_or_lease":
        lease_dir = root / "gate_leases"
        workload_marker = root / "workload_ran.txt"
        workload = f"import pathlib, time; pathlib.Path({str(workload_marker)!r}).write_text('RAN'); time.sleep(60)"
        ctx.update({
            "lease_launch_case": True,
            "lease_dir": lease_dir,
            "workload_marker": workload_marker,
            "stdout_fd": subprocess.DEVNULL,
            "timeout_s": 5.0,
            "checked_anchors": [],
            "owned_pids": [],
        })
        args = [
            "--lease-dir", str(lease_dir), "--idle-timeout", "30", "--wall-timeout", "60",
            "--", sys.executable, "-c", workload,
        ]
        return args, extra_env, subprocess.DEVNULL, stdin_opt, ctx

    if case_id == "HeadlessExecTests.test_preexec_deadline_expiry_aborts_before_workload_starts":
        lease_dir = root / "deadline_gate_leases"
        marker = root / "deadline_marker.txt"
        ctx.update({
            "lease_launch_case": True,
            "lease_dir": lease_dir,
            "marker": marker,
            "timeout_s": 5.0,
            "strict_deadline_s": 5.0,
            "checked_anchors": [],
            "owned_pids": [],
        })
        args = [
            "--lease-dir", str(lease_dir), "--wall-timeout", "0.05", "--kill-grace", "0",
            "--", "/usr/bin/touch", str(marker),
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if case_id == "HeadlessExecTests.test_released_gate_with_held_exec_confirmation_is_not_unlaunched":
        lease_dir = root / "leases"
        marker = root / "workload"
        receipt = root / "receipt.json"
        workload = (
            "import os, pathlib, sys, time\n"
            "pathlib.Path(sys.argv[1]).write_text(str(os.getpid()))\n"
            "time.sleep(10)\n"
        )
        ctx.update({
            "lease_launch_case": True,
            "lease_dir": lease_dir,
            "marker": marker,
            "receipt": receipt,
            "timeout_s": 1.5,
            "strict_deadline_s": 1.5,
            "checked_anchors": [],
            "owned_pids": [],
        })
        args = [
            "--wall-timeout", "0.45", "--kill-grace", "0.05", "--forensics", "off",
            "--lease-dir", str(lease_dir), "--receipt", str(receipt),
            "--", sys.executable, "-c", workload, str(marker),
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "HeadlessExecTests.test_cli_success_waits_for_delayed_speculative_disposal"
        and (variant_key, backend) in _SPECULATIVE_UNLINK_BACKENDS
    ):
        base = root / "speculative_delayed"
        base.mkdir()
        receipt = base / "receipt.json"
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "receipt": receipt,
            "timeout_s": 4.0,
            "strict_deadline_s": 4.0,
        })
        return _speculative_disposal_args(base, wall_timeout="2", receipt=receipt), extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_normal_eof_reaps_without_signalling_zombie_and_retains_valid_tree"
        and (variant_key, backend) == ("normal_eof_reaps_without_signalling_zombie_and_retains_valid_tree", "native")
    ):
        base = root / "probe_base"
        base.mkdir()
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "timeout_s": 4.0,
        })
        args = [
            "--idle-timeout", "0.4", "--wall-timeout", "4.0", "--forensic-budget", "1.0",
            "--kill-grace", "0.02", "--forensic-dir", str(base), "--", "/bin/sleep", "5",
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_worker_exit_and_invalid_tail_keep_only_acknowledged_evidence"
        and (variant_key, backend) in _SLICE_C_WORKER_EXIT_VARIANTS
    ):
        expected_reason, expect_tree = _SLICE_C_WORKER_EXIT_VARIANTS[(variant_key, backend)]
        base = root / "probe_base"
        base.mkdir()
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "expected_reason": expected_reason,
            "expect_tree": expect_tree,
            "timeout_s": 4.0,
        })
        args = [
            "--idle-timeout", "0.4", "--wall-timeout", "4.0", "--forensic-budget", "1.0",
            "--kill-grace", "0.02", "--forensic-dir", str(base), "--", "/bin/sleep", "5",
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_split_status_frame_is_not_accepted_until_complete"
        and (variant_key, backend) == ("split_status_frame_is_not_accepted_until_complete", "native")
    ):
        base = root / "probe_base"
        base.mkdir()
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "timeout_s": 4.0,
        })
        args = [
            "--idle-timeout", "0.4", "--wall-timeout", "4.0", "--forensic-budget", "1.0",
            "--kill-grace", "0.02", "--forensic-dir", str(base), "--", "/bin/sleep", "5",
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_eof_from_live_helper_closes_lifeline_even_if_group_signal_fails"
        and (variant_key, backend) in _SLICE_C_LIVE_EOF_VARIANTS
    ):
        base = root / "probe_base"
        base.mkdir()
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "killpg_errno": _SLICE_C_LIVE_EOF_VARIANTS[(variant_key, backend)],
            "timeout_s": 4.0,
        })
        args = [
            "--idle-timeout", "0.4", "--wall-timeout", "4.0", "--forensic-budget", "1.0",
            "--kill-grace", "0.02", "--forensic-dir", str(base), "--", "/bin/sleep", "5",
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_helper_lifeline_cancels_blocked_sampler_and_descendant_on_live_denial"
        and (variant_key, backend) == ("helper_lifeline_cancels_blocked_sampler_and_descendant_on_live_denial", "native")
    ):
        base = root / "probe_base"
        base.mkdir()
        extra_env["HEADLESS_CONFORMANCE_PYTHON"] = sys.executable
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "owned_pids": [],
            "timeout_s": 6.0,
        })
        args = [
            "--idle-timeout", "2.0", "--wall-timeout", "6.0", "--forensic-budget", "3.0",
            "--kill-grace", "0.02", "--forensic-dir", str(base), "--", "/bin/sleep", "10",
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_helper_gets_only_its_own_directory_not_workload_or_lease_fds"
        and (variant_key, backend) == ("helper_gets_only_its_own_directory_not_workload_or_lease_fds", "native")
    ):
        base = root / "probe_base"
        base.mkdir()
        lease_dir = root / "helper_fd_leases"
        extra_env["HEADLESS_SENTINEL_FD"] = "200"
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "lease_dir": lease_dir,
            "child_rlimit_launcher": {"sentinels": [200], "rlimit": None},
            "timeout_s": 4.0,
        })
        args = [
            "--idle-timeout", "0.4", "--wall-timeout", "4.0", "--forensic-budget", "1.0",
            "--kill-grace", "0.02", "--lease-dir", str(lease_dir), "--forensic-dir", str(base),
            "--", "/bin/sleep", "5",
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_selector_setup_failure_reaps_ungated_helper_and_closes_fds"
        and (variant_key, backend) == ("selector_setup_failure_reaps_ungated_helper_and_closes_fds", "native")
    ):
        base = root / "probe_base"
        base.mkdir()
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "timeout_s": 4.0,
        })
        args = [
            "--idle-timeout", "0.4", "--wall-timeout", "4.0", "--forensic-budget", "1.0",
            "--kill-grace", "0.02", "--forensic-dir", str(base), "--", "/bin/sleep", "5",
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_launcher_failure_is_optional_on_the_watchdog"
        and (variant_key, backend) == ("launcher_failure_is_optional_on_the_watchdog", "native")
    ):
        base = root / "probe_base"
        base.mkdir()
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "timeout_s": 4.0,
        })
        args = [
            "--idle-timeout", "0.4", "--wall-timeout", "4.0", "--forensic-budget", "1.0",
            "--kill-grace", "0.02", "--forensic-dir", str(base), "--", "/bin/sleep", "5",
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_popen_failure_discards_reserved_directory"
        and (variant_key, backend) == ("popen_failure_discards_reserved_directory", "native")
    ):
        base = root / "probe_base"
        base.mkdir()
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "timeout_s": 4.0,
        })
        args = [
            "--idle-timeout", "0.4", "--wall-timeout", "4.0", "--forensic-budget", "1.0",
            "--kill-grace", "0.02", "--forensic-dir", str(base), "--", "/bin/sleep", "5",
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_ready_pipe_is_not_read_past_probe_deadline"
        and (variant_key, backend) == ("ready_pipe_is_not_read_past_probe_deadline", "native")
    ):
        base = root / "probe_base"
        base.mkdir()
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "timeout_s": 4.0,
        })
        args = [
            "--idle-timeout", "0.4", "--wall-timeout", "4.0", "--forensic-budget", "1.0",
            "--kill-grace", "0.02", "--forensic-dir", str(base), "--", "/bin/sleep", "5",
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_late_spawn_after_result_cannot_open_collection_gate"
        and (variant_key, backend) == ("late_spawn_after_result_cannot_open_collection_gate", "native")
    ):
        base = root / "probe_base"
        base.mkdir()
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "timeout_s": 5.0,
        })
        args = [
            "--idle-timeout", "0.6", "--wall-timeout", "4.0", "--forensic-budget", "1.0",
            "--kill-grace", "0.02", "--forensic-dir", str(base), "--", "/bin/sleep", "5",
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_cancel_during_gate_write_revokes_permission_to_collect"
        and (variant_key, backend) == ("cancel_during_gate_write_revokes_permission_to_collect", "native")
    ):
        base = root / "probe_base"
        base.mkdir()
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "timeout_s": 5.0,
        })
        args = [
            "--idle-timeout", "1.0", "--wall-timeout", "5.0", "--forensic-budget", "3.0",
            "--kill-grace", "0.02", "--forensic-dir", str(base), "--", "/bin/sleep", "10",
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_truncated_sample_cleans_its_child_before_probe_settlement"
        and (variant_key, backend) == ("truncated_sample_cleans_its_child_before_probe_settlement", "native")
    ):
        base = root / "probe_base"
        base.mkdir()
        extra_env["HEADLESS_CONFORMANCE_PYTHON"] = sys.executable
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "owned_pids": [],
            "timeout_s": 5.0,
        })
        args = [
            "--idle-timeout", "1.5", "--wall-timeout", "5.0", "--forensic-budget", "2.0",
            "--kill-grace", "0.02", "--forensic-dir", str(base), "--", "/bin/sleep", "10",
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_cancel_between_mkdir_and_open_removes_owned_run_directory"
        and (variant_key, backend) == ("cancel_between_mkdir_and_open_removes_owned_run_directory", "native")
    ):
        base = root / "probe_base"
        base.mkdir()
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "timeout_s": 5.0,
        })
        args = [
            "--idle-timeout", "0.6", "--wall-timeout", "4.0", "--forensic-budget", "1.0",
            "--kill-grace", "0.02", "--forensic-dir", str(base), "--", "/bin/sleep", "5",
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_stalled_disposal_cannot_offer_or_keep_late_evidence"
        and (variant_key, backend) == ("stalled_disposal_cannot_offer_or_keep_late_evidence", "native")
    ):
        base = root / "probe_base"
        base.mkdir()
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "timeout_s": 5.0,
        })
        args = [
            "--idle-timeout", "0.4", "--wall-timeout", "4.0", "--forensic-budget", "1.0",
            "--kill-grace", "0.02", "--forensic-dir", str(base), "--", "/bin/sleep", "5",
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_failed_initial_fstat_removes_only_the_reserved_empty_directory"
        and (variant_key, backend) == ("failed_initial_fstat_removes_only_the_reserved_empty_directory", "native")
    ):
        base = root / "probe_base"
        base.mkdir()
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "timeout_s": 4.0,
        })
        args = [
            "--idle-timeout", "0.4", "--wall-timeout", "4.0", "--forensic-budget", "1.0",
            "--kill-grace", "0.02", "--forensic-dir", str(base), "--", "/bin/sleep", "5",
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (case_id, variant_key, backend) in _SLICE_D_COLLECT_SINGLE_VARIANTS:
        base = root / "probe_base"
        base.mkdir()
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "timeout_s": 4.0,
        })
        args = [
            "--idle-timeout", "0.4", "--wall-timeout", "4.0", "--forensic-budget", "1.0",
            "--kill-grace", "0.02", "--forensic-dir", str(base), "--", "/bin/sleep", "5",
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_sampler_failure_leaves_only_the_tree_and_an_explicit_reason"
        and (variant_key, backend) in _SLICE_D_SAMPLER_FAILURE_VARIANTS
    ):
        expected_error_kind, expected_reason = _SLICE_D_SAMPLER_FAILURE_VARIANTS[(variant_key, backend)]
        base = root / "probe_base"
        base.mkdir()
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "expected_error_kind": expected_error_kind,
            "expected_reason": expected_reason,
            "timeout_s": 4.0,
        })
        args = [
            "--idle-timeout", "0.4", "--wall-timeout", "4.0", "--forensic-budget", "1.0",
            "--kill-grace", "0.02", "--forensic-dir", str(base), "--", "/bin/sleep", "5",
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_idle_probe_invalidates_on_activity_and_respects_one_launch_per_budget"
        and (variant_key, backend) == ("idle_probe_invalidates_on_activity_and_respects_one_launch_per_budget", "native")
    ):
        base = root / "probe_base"
        base.mkdir()
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "timeout_s": 4.0,
        })
        args = [
            "--idle-timeout", "2", "--wall-timeout", "8", "--forensic-budget", "2",
            "--kill-grace", "0.02", "--forensic-dir", str(base), "--", "/bin/sleep", "0.2",
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_output_does_not_invalidate_a_wall_probe"
        and (variant_key, backend) == ("output_does_not_invalidate_a_wall_probe", "native")
    ):
        base = root / "probe_base"
        base.mkdir()
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "timeout_s": 4.0,
        })
        args = [
            "--idle-timeout", "4", "--wall-timeout", "2", "--forensic-budget", "2",
            "--kill-grace", "0.02", "--forensic-dir", str(base), "--", "/bin/sleep", "0.2",
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_completed_disposal_wait_is_clipped_to_remaining_wall_time"
        and (variant_key, backend) == ("completed_disposal_wait_is_clipped_to_remaining_wall_time", "native")
    ):
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "timeout_s": 4.0,
        })
        args = ["--forensics", "off", "--", "true"]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_workload_term_precedes_probe_cancel_and_kill_is_after_grace"
        and (variant_key, backend) == ("workload_term_precedes_probe_cancel_and_kill_is_after_grace", "native")
    ):
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "timeout_s": 4.0,
        })
        args = [
            "--idle-timeout", "0.05", "--wall-timeout", "4.0", "--kill-grace", "0.125",
            "--forensics", "off", "--", "/bin/sleep", "5",
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_recovered_stderr_gets_locator_before_workload_backlog_even_after_drops"
        and (variant_key, backend) == ("recovered_stderr_gets_locator_before_workload_backlog_even_after_drops", "native")
    ):
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "timeout_s": 4.0,
        })
        args = ["--forensics", "off", "--", "true"]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_priority_preempts_partial_eagain_and_accounts_for_epipe"
        and (variant_key, backend) == ("priority_preempts_partial_eagain_and_accounts_for_epipe", "native")
    ):
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "timeout_s": 4.0,
        })
        args = ["--forensics", "off", "--", "true"]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_denied_group_verification_releases_flock_but_retains_lease"
        and (variant_key, backend) == ("denied_group_verification_releases_flock_but_retains_lease", "native")
    ):
        base = root / "probe_base"
        base.mkdir()
        lease_path = base / "retained.lease.json"
        lease_path.write_text('{"identity":"owned but unresolved"}', encoding="utf-8")
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "lease_path": lease_path,
            "timeout_s": 4.0,
        })
        args = ["--forensics", "off", "--", "true"]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_receipt_and_retired_epipe_suffix_share_one_ledger_without_changing_caller_flags"
        and (variant_key, backend) == ("receipt_and_retired_epipe_suffix_share_one_ledger_without_changing_caller_flags", "native")
    ):
        base = root / "probe_base"
        base.mkdir()
        receipt_path = base / "receipt.json"
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "receipt": receipt_path,
            "timeout_s": 4.0,
        })
        args = ["--receipt", str(receipt_path), "--forensics", "off", "--", "true"]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_cancel_before_receipt_admission_never_invokes_replace"
        and (variant_key, backend) == ("cancel_before_receipt_admission_never_invokes_replace", "native")
    ):
        base = root / "probe_base"
        base.mkdir()
        receipt_path = base / "receipt.json"
        receipt_path.write_text('{"old":true}', encoding="utf-8")
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "receipt": receipt_path,
            "timeout_s": 5.0,
        })
        args = ["--receipt", str(receipt_path), "--forensics", "off", "--", "true"]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_cancel_during_admitted_receipt_replace_is_bounded_and_atomic"
        and (variant_key, backend) == ("cancel_during_admitted_receipt_replace_is_bounded_and_atomic", "native")
    ):
        base = root / "probe_base"
        base.mkdir()
        receipt_path = base / "receipt.json"
        receipt_path.write_text('{"old":true}', encoding="utf-8")
        os.chmod(receipt_path, 0o400)
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "base_dir": base,
            "receipt": receipt_path,
            "timeout_s": 5.0,
        })
        args = ["--receipt", str(receipt_path), "--forensics", "off", "--", "true"]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_linux_member_turnover_keeps_group_pinned_through_kill"
        and (variant_key, backend) == ("linux_member_turnover_keeps_group_pinned_through_kill", "native")
    ):
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "timeout_s": 4.0,
        })
        args = [
            "--idle-timeout", "0.05", "--wall-timeout", "4.0", "--kill-grace", "0.125",
            "--forensics", "off", "--", "/bin/sleep", "5",
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    if (
        case_id == "ForensicProbeTests.test_group_leader_is_not_reaped_until_after_last_group_signal"
        and (variant_key, backend) == ("group_leader_is_not_reaped_until_after_last_group_signal", "native")
    ):
        ctx.update({
            "use_earned_anchors": True,
            "checked_anchors": [],
            "timeout_s": 4.0,
        })
        args = [
            "--idle-timeout", "0.05", "--wall-timeout", "4.0", "--kill-grace", "0.05",
            "--forensics", "off", "--", "/bin/sleep", "5",
        ]
        return args, extra_env, stderr_arg, stdin_opt, ctx

    # Fail closed: do not spawn an unbound default sleeper for unimplemented F cases
    ctx["missing_definition"] = (
        f"Missing Rust F invocation definition for {case_id}:{variant_key} (backend={backend})"
    )
    return [], extra_env, stderr_arg, stdin_opt, ctx


def _drive_rust_f_actions(
    script: fixtures.FaultScript,
    session: fixtures.FixtureSession,
    proc: subprocess.Popen[Any],
    ctx: dict[str, Any],
    start: float,
    failures: list[str],
) -> None:
    if script.case_id == "HeadlessExecTests.test_real_shared_pipe_priority_dispatch_and_full_cutoff_on_both_pollers":
        mode = ctx["mode"]
        alias = ctx["alias"]
        reader = ctx["reader"]
        ev_ready = session.wait_for_point("ready", start + 0.6)
        ctx["flags_before_fill"] = fcntl.fcntl(alias, fcntl.F_GETFL)
        ctx["filled_len"] = fixtures.fill_pipe_nonblocking(alias, b"F")
        ctx["flags_after_fill"] = fcntl.fcntl(alias, fcntl.F_GETFL)
        if mode != "priority_first":
            session.send_release(ev_ready.seq)
            ev_disp = session.wait_for_point("dispatched", start + 0.7)
            ctx["dispatched_tag"] = str(ev_disp.values.get("tag", "")).encode("ascii")
            ctx["returned_before_note"] = any(e.point == "returned" for e in session.events)
        ev_note = session.wait_for_point("note", start + 1.2)
        ctx["warning"] = str(ev_note.values.get("warning_text", "")).encode("utf-8")
        ctx["flags_during_note"] = fcntl.fcntl(alias, fcntl.F_GETFL)
        if mode == "priority_first":
            ctx["dispatched_tag"] = next((str(e.values.get("tag", "")).encode("ascii") for e in session.events if e.point == "dispatched"), None)
            session.send_release(ev_ready.seq)
        if mode == "full_through_cutoff":
            proc.wait(timeout=0.6)
            ctx["received"] = fixtures.read_available(reader)
        else:
            received = bytearray(fixtures.read_available(reader))
            limit = start + 1.3
            while proc.poll() is None and time.monotonic() < limit:
                time.sleep(0.001)
                received.extend(fixtures.read_available(reader))
            proc.wait(timeout=0.1)
            received.extend(fixtures.read_available(reader))
            ctx["received"] = bytes(received)
        ctx["flags_after_exit"] = fcntl.fcntl(alias, fcntl.F_GETFL)
        return

    if ctx.get("use_earned_anchors"):
        for action in script.driver_actions:
            if action == "retain_hold_through_teardown_cutoff":
                ctx["hold_retained"] = True
            elif action == "retain_hold":
                ctx["hold_retained"] = True
                if script.case_id == "HeadlessExecTests.test_cli_signal_interrupts_stalled_speculative_unlink_without_receipt":
                    sig_t0 = ctx.get("signal_sent_at", time.monotonic())
                    try:
                        out_b, err_b = proc.communicate(timeout=0.4)
                        ctx["post_signal_elapsed_s"] = round(time.monotonic() - sig_t0, 4)
                        ctx["captured_out"] = out_b or b""
                        ctx["captured_err"] = err_b or b""
                        ctx["communicated_in_actions"] = True
                        ctx["post_signal_completed"] = True
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        out_b, err_b = proc.communicate(timeout=1.0)
                        ctx["post_signal_elapsed_s"] = round(time.monotonic() - sig_t0, 4)
                        ctx["captured_out"] = out_b or b""
                        ctx["captured_err"] = err_b or b""
                        ctx["communicated_in_actions"] = True
                        ctx["post_signal_completed"] = False
                        failures.append(
                            f"Process did not exit within 0.4s after signal for {script.case_id}:{script.variant_key}"
                        )
            elif action == "prefill_both_pipes":
                if not (ctx.get("filled_out", 0) > 0 and ctx.get("filled_err", 0) > 0):
                    failures.append(
                        f"Both pipes must be prefilled before drain: out={ctx.get('filled_out')}, err={ctx.get('filled_err')}"
                    )
            elif action == "recover_both_readers":
                chunks_out = fixtures.read_available(ctx["out_r"])
                chunks_err = fixtures.read_available(ctx["err_r"])
                try:
                    rc_wait = proc.wait(timeout=0.7)
                    ctx["wait_completed_in_budget"] = True
                    ctx["wait_rc"] = rc_wait
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=1.0)
                    ctx["wait_completed_in_budget"] = False
                    failures.append(
                        f"Process did not exit within 0.7s after reader recovery for {script.case_id}:{script.variant_key}"
                    )
                ctx["total_elapsed_s"] = time.monotonic() - start
                ctx["out_received"] = chunks_out + fixtures.read_available(ctx["out_r"])
                ctx["err_received"] = chunks_err + fixtures.read_available(ctx["err_r"])
            elif action.startswith("prepare_stderr:"):
                expected_sink = action.split(":", 1)[1]
                if ctx.get("sink") != expected_sink:
                    failures.append(f"Prepared stderr sink {ctx.get('sink')!r} != script {expected_sink!r}")
            elif action.startswith("wait:"):
                pt = action.split(":", 1)[1]
                if pt == "unlink-entered" and script.case_id == "HeadlessExecTests.test_cli_signal_interrupts_stalled_speculative_unlink_without_receipt":
                    deadline = start + 1.5
                elif pt == "drain" and script.case_id == "HeadlessExecTests.test_signals_and_reader_recovery_when_both_streams_are_full":
                    deadline = start + 0.75
                else:
                    deadline = time.monotonic() + 2.5
                ev = session.wait_for_point(pt, deadline)
                ctx[f"event:{pt}"] = ev
            elif action.startswith("send_signal:"):
                sig_name = action.split(":", 1)[1].upper()
                sig_obj = getattr(signal, sig_name, None)
                if sig_obj is None:
                    failures.append(f"Unsupported signal in driver_action {action!r}")
                    return
                ctx["signal_sent_at"] = time.monotonic()
                proc.send_signal(sig_obj)
                if script.case_id == "HeadlessExecTests.test_signals_and_reader_recovery_when_both_streams_are_full":
                    try:
                        rc_wait = proc.wait(timeout=0.45)
                        ctx["wait_completed_in_budget"] = True
                        ctx["wait_rc"] = rc_wait
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=1.0)
                        ctx["wait_completed_in_budget"] = False
                        failures.append(
                            f"Process did not exit within 0.45s after {sig_name} for {script.case_id}:{script.variant_key}"
                        )
                    ctx["total_elapsed_s"] = time.monotonic() - start
            elif action.startswith("release:"):
                pt = action.split(":", 1)[1]
                ev = ctx.get(f"event:{pt}")
                if ev is None:
                    failures.append(f"Cannot release unobserved point {pt!r}")
                    return
                session.send_release(ev.seq)
            elif action == "sigkill_sut":
                os.kill(proc.pid, signal.SIGKILL)
                proc.wait(timeout=2.0)
            elif action == "sigkill_victim_wrapper":
                pids_file: Path = ctx["pids_file"]
                lease_dir: Path = ctx["lease_dir"]
                pids_data: dict[str, Any] | None = None
                dl = time.monotonic() + 3.0
                while time.monotonic() < dl:
                    if pids_file.is_file():
                        try:
                            parsed = json.loads(pids_file.read_text(encoding="utf-8"))
                            if (
                                isinstance(parsed, dict)
                                and isinstance(parsed.get("child_pid"), int)
                                and isinstance(parsed.get("grandchild_pid"), int)
                            ):
                                pids_data = parsed
                                ctx.setdefault("owned_pids", []).extend(
                                    [parsed["grandchild_pid"], parsed["child_pid"]]
                                )
                                break
                        except (OSError, json.JSONDecodeError):
                            pass
                    time.sleep(0.02)
                ctx["pids"] = pids_data
                if pids_data is None:
                    failures.append(f"Timed out waiting for victim PID file {pids_file}")

                lease_files: list[Path] = []
                dl = time.monotonic() + 3.0
                while time.monotonic() < dl:
                    lease_files = sorted(lease_dir.glob("*.lease.json")) if lease_dir.is_dir() else []
                    if lease_files:
                        break
                    time.sleep(0.02)
                ctx["lease_files"] = lease_files
                if len(lease_files) == 1:
                    try:
                        ctx["lease_rec"] = json.loads(lease_files[0].read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError) as exc:
                        failures.append(f"Failed to parse published lease {lease_files[0]}: {exc}")
                try:
                    start_ev = session.wait_for_point("sysctl.kern.boottime", time.monotonic() + 2.0)
                    ctx["event:start_boottime"] = start_ev
                except fixtures.FixtureProtocolError as exc:
                    failures.append(f"Victim start sysctl.kern.boottime not observed: {exc}")

                os.kill(proc.pid, signal.SIGKILL)
                proc.wait(timeout=3.0)
                ctx["start_events"] = session.drain_until_eof(time.monotonic() + 0.5)
            elif action == "reap_with_stepped_boottime":
                reap_res = _run_secondary_rust_fault_cmd(
                    ctx["fault_bin"],
                    script.case_id,
                    script.variant_key,
                    script.backend,
                    ctx["root"],
                    ["--reap-stale-leases", "--lease-dir", str(ctx["lease_dir"]), "--kill-grace", "0.2"],
                    ctx["full_env"],
                    ctx["guard"],
                    timeout_s=5.0,
                )
                ctx["reap_result"] = reap_res
                ctx["reap_events"] = reap_res["events"]
                ctx["use_reap_events_for_oracle"] = True
                ctx["communicated_in_actions"] = True
                ctx["captured_out"] = reap_res["stdout"].encode("utf-8")
                ctx["captured_err"] = reap_res["stderr"].encode("utf-8")
                if reap_res.get("timed_out"):
                    failures.append("Stepped-boottime reaper timed out after 5.0s")
            elif action == "verify_descendant_pgid":
                ev = ctx.get("event:nested-pids.json")
                if ev is None:
                    failures.append("nested-pids.json event missing before verify_descendant_pgid")
                    return
                helper_pid = ev.values.get("helper_pid")
                descendants = ev.values.get("descendants")
                ctx["helper_pid"] = helper_pid
                ctx["descendants"] = descendants
                pgid_checks: dict[int, int | None] = {}
                if isinstance(descendants, list):
                    for pid in descendants:
                        if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0:
                            ctx.setdefault("owned_pids", []).append(pid)
                            try:
                                pgid_checks[pid] = os.getpgid(pid)
                            except OSError:
                                pgid_checks[pid] = None
                ctx["descendant_pgids"] = pgid_checks
            elif action == "verify_descendants_dead":
                try:
                    out_b, err_b = proc.communicate(timeout=3.5)
                    ctx["captured_out"] = out_b or b""
                    ctx["captured_err"] = err_b or b""
                    ctx["communicated_in_actions"] = True
                except subprocess.TimeoutExpired:
                    proc.kill()
                    out_b, err_b = proc.communicate(timeout=1.0)
                    ctx["captured_out"] = out_b or b""
                    ctx["captured_err"] = err_b or b""
                    ctx["communicated_in_actions"] = True
                    failures.append("Row 23 fault-bin timed out waiting for lifeline termination")
                descendants = ctx.get("descendants") or []
                dl = time.monotonic() + 1.0
                still_alive: list[int] = []
                for pid in descendants:
                    if not isinstance(pid, int) or isinstance(pid, bool):
                        continue
                    while not _pid_is_gone_or_linux_zombie(pid) and time.monotonic() < dl:
                        time.sleep(0.005)
                    if not _pid_is_gone_or_linux_zombie(pid):
                        still_alive.append(pid)
                ctx["descendants_still_alive"] = still_alive
            elif action == "observe_settlement_pending":
                if script.case_id == "ForensicProbeTests.test_late_spawn_after_result_cannot_open_collection_gate":
                    proc.send_signal(signal.SIGTERM)
                ev_pend = session.wait_for_point("settlement_pending", time.monotonic() + 2.0)
                ctx["event:settlement_pending"] = ev_pend
            elif action == "cancel_probe":
                proc.send_signal(signal.SIGTERM)
                if script.case_id == "ForensicProbeTests.test_cancel_during_gate_write_revokes_permission_to_collect":
                    ev_stop = session.wait_for_point("probe_stopped", time.monotonic() + 1.5)
                    ctx["event:probe_stopped"] = ev_stop
                elif script.case_id == "ForensicProbeTests.test_cancel_between_mkdir_and_open_removes_owned_run_directory":
                    ev_pend = session.wait_for_point("settlement_pending", time.monotonic() + 2.0)
                    ctx["event:settlement_pending"] = ev_pend
            elif action == "cancel_receipt":
                receipt_path: Path | None = ctx.get("receipt")
                if receipt_path is not None and receipt_path.is_file():
                    try:
                        ctx["driver_json_before_cancel"] = json.loads(receipt_path.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        ctx["driver_json_before_cancel"] = None
                proc.send_signal(signal.SIGTERM)
                ev_cancel = session.wait_for_point("receipt_cancelled", time.monotonic() + 2.0)
                ctx["event:receipt_cancelled"] = ev_cancel
                if receipt_path is not None and receipt_path.is_file():
                    try:
                        ctx["driver_json_after_cancel_before_release"] = json.loads(
                            receipt_path.read_text(encoding="utf-8")
                        )
                    except (OSError, json.JSONDecodeError):
                        ctx["driver_json_after_cancel_before_release"] = None
            else:
                failures.append(
                    f"Unsupported FaultScript driver_action {action!r} for {script.case_id}:{script.variant_key}"
                )
                return
        return

    for action in script.driver_actions:
        if action.startswith("wait:"):
            pt = action.split(":", 1)[1]
            ev = session.wait_for_point(pt, time.monotonic() + 2.5)
            ctx[f"event:{pt}"] = ev
        elif action.startswith("release:"):
            pt = action.split(":", 1)[1]
            ev = ctx.get(f"event:{pt}")
            if ev is not None:
                session.send_release(ev.seq)
        elif action.startswith("send_signal:"):
            sig_name = action.split(":", 1)[1].upper()
            proc.send_signal(getattr(signal, sig_name))
        elif action == "sigkill_sut":
            os.kill(proc.pid, signal.SIGKILL)
            proc.wait(timeout=2.0)


def _verify_rust_f_postconditions(
    case_id: str,
    variant_key: str,
    rc: int,
    out_bytes: bytes,
    err_bytes: bytes,
    elapsed: float,
    events: Sequence[fixtures.FixtureEvent],
    ctx: dict[str, Any],
    assertions: Sequence[str],
) -> tuple[list[str], dict[str, Any]]:
    out = out_bytes.decode("utf-8", "replace")
    err = err_bytes.decode("utf-8", "replace")
    if case_id == "HeadlessExecTests.test_real_shared_pipe_priority_dispatch_and_full_cutoff_on_both_pollers":
        res = oracles.evaluate_shared_pipe_cell(
            mode=ctx["mode"], rc=rc, elapsed_s=elapsed,
            flags_initial=ctx["flags_initial"], flags_before_fill=ctx["flags_before_fill"],
            flags_after_fill=ctx["flags_after_fill"], flags_during_note=ctx["flags_during_note"],
            flags_after_exit=ctx["flags_after_exit"], filled_len=ctx["filled_len"],
            received=ctx["received"], warning=ctx["warning"],
            dispatched_tag=ctx.get("dispatched_tag"),
            returned_seen=any(e.point == "returned" for e in events),
            receipt_path=ctx["receipt"], assertions=assertions,
        )
        return res.failures, res.observed

    if case_id == "HeadlessExecTests.test_post_loop_outcome_sink_receipt_matrix":
        res = oracles.evaluate_teardown_matrix_cell(
            code=ctx["code"], outcome=ctx["outcome"], want_receipt=ctx["want_receipt"],
            sink=ctx["sink"], actual_rc=rc, stderr=err, elapsed_s=elapsed,
            receipt_path=ctx["receipt"], assertions=assertions,
        )
        return res.failures, res.observed

    if case_id == "HeadlessExecTests.test_faulted_final_io_preserves_latch_and_filesystem_ownership":
        lease_unlocked = None
        if ctx["fault"] == "lease":
            leases = list((ctx["root"] / "leases").glob("*.lease.json"))
            if len(leases) == 1:
                try:
                    with leases[0].open("r") as lf:
                        fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    lease_unlocked = True
                except BlockingIOError:
                    lease_unlocked = False
            else:
                lease_unlocked = False
        res = oracles.evaluate_final_io_cell(
            fault=ctx["fault"], signalled=ctx["sig_k"] != "eio", rc=rc, stderr=err,
            barrier_reached=any(e.point == "entered" for e in events),
            base_dir=ctx["root"], receipt_path=ctx["receipt"], lease_unlocked=lease_unlocked,
            assertions=assertions,
        )
        return res.failures, res.observed

    if case_id == "HeadlessExecTests.test_cancel_after_last_receipt_check_revokes_actual_rename_on_both_pollers":
        ev = next((e for e in events if e.point == "rename-result"), None)
        res = oracles.evaluate_receipt_revocation(
            rc=rc, stderr=err,
            revoked_is_fifo=bool(ev.values.get("revoked_is_fifo")) if ev else False,
            rename_errno=ev.values.get("errno") if ev else None,
            receipt_path=ctx["receipt"], base_dir=ctx["root"], assertions=assertions,
        )
        return res.failures, res.observed

    if case_id == "HeadlessExecTests.test_missing_system_temp_preserves_timeout_with_forensics_auto_and_off":
        expected_status = (
            "unavailable reason=evidence_directory_unavailable"
            if ctx["mode"] == "auto"
            else "disabled reason=forensics_off_or_zero_budget"
        )
        f: list[str] = []
        if rc != 124:
            f.append(f"Expected rc=124, got {rc}")
        if f"forensics={expected_status}" not in err:
            f.append(f"Missing forensics={expected_status} in stderr: {err!r}")
        return f, {"stderr": err}

    if case_id == "HeadlessExecTests.test_stalled_lease_setup_is_pending_and_never_releases_the_workload_gate":
        f: list[str] = []
        checked: list[str] = ctx.setdefault("checked_anchors", [])

        def _mark(suffix: str) -> None:
            for a in assertions:
                if a.endswith(suffix) and a not in checked:
                    checked.append(a)

        fsync_evs = [e for e in events if e.point == "fsync"]
        done_evs = [e for e in events if e.point == "done"]
        fsync_ev = fsync_evs[-1] if fsync_evs else None
        done_ev = done_evs[-1] if done_evs else None

        _mark(":1039:1")
        if rc != 125:
            f.append(f"Expected rc=125, got {rc}")
        if done_ev is None:
            f.append("Missing terminal 'done' event")
        else:
            if len(done_evs) != 1:
                f.append(f"Expected exactly 1 'done' event, got {len(done_evs)}")
            if done_ev.values.get("exit_code") != 125 or isinstance(done_ev.values.get("exit_code"), bool):
                f.append(f"done.exit_code={done_ev.values.get('exit_code')!r} != 125")
            if done_ev.values.get("outcome") != "wall_timeout":
                f.append(f"done.outcome={done_ev.values.get('outcome')!r} != 'wall_timeout'")

        _mark(":1040:1")
        fsync_is_dir = fsync_ev.values.get("is_dir") if fsync_ev is not None else None
        if fsync_ev is None or fsync_is_dir is not True:
            f.append(f"Expected fsync(is_dir=True), got event={fsync_ev!r}")
        elif done_ev is not None and not (fsync_ev.seq < done_ev.seq):
            f.append(f"Event order violation: fsync.seq={fsync_ev.seq} not < done.seq={done_ev.seq}")

        marker = ctx["marker"]
        marker_exists = marker.exists()
        _mark(":1041:1")
        if marker_exists:
            f.append(f"Workload marker unexpectedly exists: {marker}")

        _mark(":1042:1")
        if "cleanup=cleanup_pending" not in err:
            f.append(f"Missing 'cleanup=cleanup_pending' in stderr: {err!r}")

        receipt = ctx["receipt"]
        r_fail, r_data = oracles.check_receipt_v1(
            receipt, outcome="wall_timeout", exit_code=125, expect_pid_none=True,
            expected_forensics_reason="workload_not_started", expected_cleanup="cleanup_pending",
        )
        if r_data is not None:
            _mark(":1044:1")
            if isinstance(r_data.get("diagnostics"), dict) and isinstance(r_data["diagnostics"].get("forensics"), dict):
                _mark(":1046:1")
        f.extend(r_fail)

        lease_dir = ctx["lease_dir"]
        leases = sorted(lease_dir.glob("*.lease.json")) if lease_dir.is_dir() else []
        lease_lock_acquired = False
        if len(leases) != 1:
            f.append(f"Expected exactly 1 retained lease file, got {len(leases)}: {[p.name for p in leases]}")
        else:
            try:
                with leases[0].open("r") as lock_fh:
                    fcntl.flock(lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                lease_lock_acquired = True
            except OSError as exc:
                f.append(f"Failed nonblocking exclusive flock on retained lease {leases[0].name}: {exc}")

        return f, {
            "stderr": err,
            "marker_exists": marker_exists,
            "fsync_is_dir": fsync_is_dir,
            "done_values": done_ev.values if done_ev is not None else None,
            "receipt": r_data,
            "lease_count": len(leases),
            "lease_names": [p.name for p in leases],
            "lease_lock_acquired": lease_lock_acquired,
        }

    if case_id == "HeadlessExecTests.test_directory_fsync_eio_fails_closed_without_publishing_or_starting_workload":
        f = []
        checked = ctx.setdefault("checked_anchors", [])

        def _mark(suffix: str) -> None:
            for a in assertions:
                if a.endswith(suffix) and a not in checked:
                    checked.append(a)

        fsync_evs = [e for e in events if e.point == "os.fsync"]
        done_evs = [e for e in events if e.point == "done"]
        fsync_ev = fsync_evs[-1] if fsync_evs else None
        done_ev = done_evs[-1] if done_evs else None

        fsync_is_dir = fsync_ev.values.get("is_dir") if fsync_ev is not None else None
        if fsync_ev is None or fsync_is_dir is not True:
            f.append(f"Expected os.fsync(is_dir=True), got event={fsync_ev!r}")
        elif done_ev is not None and not (fsync_ev.seq < done_ev.seq):
            f.append(f"Event order violation: os.fsync.seq={fsync_ev.seq} not < done.seq={done_ev.seq}")

        _mark(":1855:1")
        _mark(":1858:1")
        if rc != 127:
            f.append(f"Expected rc=127, got {rc}")
        if done_ev is None:
            f.append("Missing terminal 'done' event")
        else:
            if len(done_evs) != 1:
                f.append(f"Expected exactly 1 'done' event, got {len(done_evs)}")
            _mark(":1857:1")
            if done_ev.values.get("outcome") != "spawn_error":
                f.append(f"done.outcome={done_ev.values.get('outcome')!r} != 'spawn_error'")
            if done_ev.values.get("exit_code") != 127 or isinstance(done_ev.values.get("exit_code"), bool):
                f.append(f"done.exit_code={done_ev.values.get('exit_code')!r} != 127")

        marker = ctx["marker"]
        marker_exists = marker.exists()
        _mark(":1859:1")
        if marker_exists:
            f.append(f"Workload marker unexpectedly exists despite directory fsync EIO: {marker}")

        lease_dir = ctx["lease_dir"]
        active_leases = sorted(p.name for p in lease_dir.glob("*.lease.json")) if lease_dir.is_dir() else []
        _mark(":1861:1")
        if active_leases:
            f.append(f"Unexpected published lease files after directory fsync EIO: {active_leases}")

        return f, {
            "stderr": err,
            "marker_exists": marker_exists,
            "fsync_is_dir": fsync_is_dir,
            "done_values": done_ev.values if done_ev is not None else None,
            "active_leases": active_leases,
        }

    if case_id == "HeadlessExecTests.test_wrapper_sigkill_at_preexec_gate_prevents_workload_and_leaves_no_orphan_or_lease":
        f = []
        checked = ctx.setdefault("checked_anchors", [])

        def _mark(suffix: str) -> None:
            for a in assertions:
                if a.endswith(suffix) and a not in checked:
                    checked.append(a)

        gate_evs = [e for e in events if e.point == "capture_pid_lstart"]
        gate_ev = gate_evs[-1] if gate_evs else ctx.get("event:capture_pid_lstart")
        done_evs = [e for e in events if e.point == "done"]
        if done_evs:
            f.append(f"Unexpected synthetic 'done' event after SIGKILL: {done_evs!r}")

        if rc != -signal.SIGKILL:
            f.append(f"Expected SUT termination by SIGKILL ({-signal.SIGKILL}), got rc={rc}")

        child_pid = gate_ev.values.get("child_pid") if gate_ev is not None else None
        _mark("_wait_pid_file:162:1")
        child_dead = False
        death_wait_s: float | None = None
        if not isinstance(child_pid, int) or isinstance(child_pid, bool) or child_pid <= 0:
            f.append(f"Expected valid positive int child_pid in capture_pid_lstart, got {child_pid!r}")
        else:
            ctx.setdefault("owned_pids", []).append(child_pid)
            death_start = time.monotonic()
            death_deadline = death_start + 3.0
            _mark("_assert_pid_dead:172:1")
            _mark("_assert_pid_dead:174:1")
            perm_err = False
            while time.monotonic() < death_deadline:
                try:
                    os.kill(child_pid, 0)
                except ProcessLookupError:
                    child_dead = True
                    death_wait_s = round(time.monotonic() - death_start, 4)
                    break
                except PermissionError:
                    perm_err = True
                    f.append(f"gated pre-exec child pid={child_pid} still exists (PermissionError)")
                    break
                time.sleep(0.03)
            if not child_dead and not perm_err:
                death_wait_s = round(time.monotonic() - death_start, 4)
                f.append(f"gated pre-exec child pid={child_pid} remained alive after 3.0s")

        workload_marker = ctx["workload_marker"]
        marker_exists = workload_marker.exists()
        _mark(":1704:1")
        if marker_exists:
            f.append(f"Workload ran before durable lease publication: {workload_marker}")

        lease_dir = ctx["lease_dir"]
        active_leases = sorted(p.name for p in lease_dir.glob("*.lease.json")) if lease_dir.is_dir() else []
        _mark(":1706:1")
        if active_leases:
            f.append(f"Unexpected published lease files after preexec SIGKILL: {active_leases}")

        return f, {
            "stderr": err,
            "sut_sigkilled": rc == -signal.SIGKILL,
            "child_pid": child_pid,
            "child_dead": child_dead,
            "child_death_wait_s": death_wait_s,
            "workload_marker_exists": marker_exists,
            "active_leases": active_leases,
        }

    if case_id == "HeadlessExecTests.test_preexec_deadline_expiry_aborts_before_workload_starts":
        f = []
        checked = ctx.setdefault("checked_anchors", [])

        def _mark(suffix: str) -> None:
            for a in assertions:
                if a.endswith(suffix) and a not in checked:
                    checked.append(a)

        lstart_evs = [e for e in events if e.point == "capture_pid_lstart"]
        done_evs = [e for e in events if e.point == "done"]
        lstart_ev = lstart_evs[-1] if lstart_evs else None
        done_ev = done_evs[-1] if done_evs else None

        child_pid = lstart_ev.values.get("child_pid") if lstart_ev is not None else None
        if lstart_ev is None or not isinstance(child_pid, int) or isinstance(child_pid, bool) or child_pid <= 0:
            f.append(f"Expected capture_pid_lstart with positive int child_pid, got event={lstart_ev!r}")
        else:
            ctx.setdefault("owned_pids", []).append(child_pid)
            if done_ev is not None and not (lstart_ev.seq < done_ev.seq):
                f.append(f"Event order violation: capture_pid_lstart.seq={lstart_ev.seq} not < done.seq={done_ev.seq}")

        _mark(":1832:1")
        _mark(":1835:1")
        if rc != 125:
            f.append(f"Expected rc=125, got {rc}")
        if done_ev is None:
            f.append("Missing terminal 'done' event")
        else:
            if len(done_evs) != 1:
                f.append(f"Expected exactly 1 'done' event, got {len(done_evs)}")
            _mark(":1834:1")
            if done_ev.values.get("outcome") != "wall_timeout":
                f.append(f"done.outcome={done_ev.values.get('outcome')!r} != 'wall_timeout'")
            if done_ev.values.get("exit_code") != 125 or isinstance(done_ev.values.get("exit_code"), bool):
                f.append(f"done.exit_code={done_ev.values.get('exit_code')!r} != 125")

        marker = ctx["marker"]
        marker_exists = marker.exists()
        _mark(":1836:1")
        if marker_exists:
            f.append(f"Workload started after pre-exec wall deadline elapsed: {marker}")

        lease_dir = ctx["lease_dir"]
        active_leases = sorted(p.name for p in lease_dir.glob("*.lease.json")) if lease_dir.is_dir() else []
        _mark(":1838:1")
        if active_leases:
            f.append(f"Unexpected published lease files after pre-exec deadline expiry: {active_leases}")

        return f, {
            "stderr": err,
            "child_pid": child_pid,
            "marker_exists": marker_exists,
            "done_values": done_ev.values if done_ev is not None else None,
            "active_leases": active_leases,
        }

    if case_id == "HeadlessExecTests.test_released_gate_with_held_exec_confirmation_is_not_unlaunched":
        f = []
        checked = ctx.setdefault("checked_anchors", [])

        def _mark(suffix: str) -> None:
            for a in assertions:
                if a.endswith(suffix) and a not in checked:
                    checked.append(a)

        pipe_evs = [e for e in events if e.point == "_wait_launch_pipe"]
        done_evs = [e for e in events if e.point == "done"]
        pipe_ev = pipe_evs[-1] if pipe_evs else None
        done_ev = done_evs[-1] if done_evs else None

        call_index = pipe_ev.values.get("call_index") if pipe_ev is not None else None
        if pipe_ev is None or call_index != 2 or isinstance(call_index, bool):
            f.append(f"Expected _wait_launch_pipe(call_index=2), got event={pipe_ev!r}")
        elif done_ev is not None and not (pipe_ev.seq < done_ev.seq):
            f.append(f"Event order violation: _wait_launch_pipe.seq={pipe_ev.seq} not < done.seq={done_ev.seq}")

        _mark(":1079:1")
        if rc != 125:
            f.append(f"Expected rc=125, got {rc}")
        if done_ev is None:
            f.append("Missing terminal 'done' event")
        else:
            if len(done_evs) != 1:
                f.append(f"Expected exactly 1 'done' event, got {len(done_evs)}")
            if done_ev.values.get("exit_code") != 125 or isinstance(done_ev.values.get("exit_code"), bool):
                f.append(f"done.exit_code={done_ev.values.get('exit_code')!r} != 125")
            if done_ev.values.get("outcome") != "wall_timeout":
                f.append(f"done.outcome={done_ev.values.get('outcome')!r} != 'wall_timeout'")

        marker = ctx["marker"]
        marker_pid: int | None = None
        if not marker.is_file():
            f.append(f"Missing real workload PID marker: {marker}")
        else:
            raw_pid = marker.read_text(encoding="utf-8").strip()
            try:
                parsed_pid = int(raw_pid)
                if parsed_pid <= 0:
                    raise ValueError("non-positive PID")
                marker_pid = parsed_pid
                ctx.setdefault("owned_pids", []).append(marker_pid)
            except ValueError:
                f.append(f"Invalid workload PID marker content: {raw_pid!r}")

        receipt = ctx["receipt"]
        r_fail, r_data = oracles.check_receipt_v1(
            receipt,
            outcome="wall_timeout",
            exit_code=125,
            expected_pid=marker_pid,
            expected_pgid=marker_pid,
            expected_forensics_reason="exec_confirmation_unavailable",
        )
        if r_data is not None:
            if marker_pid is not None:
                _mark(":1082:1")
            if isinstance(r_data.get("diagnostics"), dict) and isinstance(r_data["diagnostics"].get("forensics"), dict):
                _mark(":1083:1")
        f.extend(r_fail)

        child_dead = False
        death_wait_s: float | None = None
        if marker_pid is not None:
            _mark(":1084:1")
            if f"pid={marker_pid}" not in err:
                f.append(f"Missing 'pid={marker_pid}' in stderr: {err!r}")
            death_start = time.monotonic()
            death_deadline = death_start + 3.0
            _mark("_assert_pid_dead:172:1")
            _mark("_assert_pid_dead:174:1")
            perm_err = False
            while time.monotonic() < death_deadline:
                try:
                    os.kill(marker_pid, 0)
                except ProcessLookupError:
                    child_dead = True
                    death_wait_s = round(time.monotonic() - death_start, 4)
                    break
                except PermissionError:
                    perm_err = True
                    f.append(f"workload after unconfirmed exec pid={marker_pid} still exists (PermissionError)")
                    break
                time.sleep(0.03)
            if not child_dead and not perm_err:
                death_wait_s = round(time.monotonic() - death_start, 4)
                f.append(f"workload after unconfirmed exec pid={marker_pid} remained alive after 3.0s")

        lease_dir = ctx["lease_dir"]
        remaining_leases = sorted(p.name for p in lease_dir.glob("*.lease.json")) if lease_dir.is_dir() else []
        _mark(":1086:1")
        if remaining_leases:
            f.append(f"Unexpected remaining lease files after unconfirmed exec cleanup: {remaining_leases}")

        return f, {
            "stderr": err,
            "launch_pipe_call_index": call_index,
            "done_values": done_ev.values if done_ev is not None else None,
            "marker_pid": marker_pid,
            "receipt": r_data,
            "child_dead": child_dead,
            "child_death_wait_s": death_wait_s,
            "remaining_leases": remaining_leases,
        }

    if case_id == "HeadlessExecTests.test_cli_stalled_speculative_unlink_preserves_completed_receipt":
        f = []
        base_dir: Path = ctx["base_dir"]
        receipt: Path = ctx["receipt"]
        done_ev = _check_terminal_done(events, 0, "completed", f)
        unlink_evs = [e for e in events if e.point == "unlink-entered"]
        unlink_ev = unlink_evs[-1] if unlink_evs else None
        unlink_ok = False
        unlink_err = "missing unlink-entered event"
        if unlink_ev is not None:
            path_ok, path_err = _verify_path_under_dir(unlink_ev.values.get("path"), base_dir, expected_name="tree.json")
            order_ok = done_ev is None or unlink_ev.seq < done_ev.seq
            if path_ok and order_ok:
                unlink_ok = True
            else:
                unlink_err = path_err or f"unlink-entered.seq={unlink_ev.seq} not < done.seq={done_ev.seq if done_ev else None}"

        _earn_anchor(ctx, assertions, ":449:1", elapsed < 1.85, f, f"Elapsed {elapsed:.4f}s >= 1.85s")
        _earn_anchor(ctx, assertions, ":450:1", rc == 0 and done_ev is not None and done_ev.values.get("exit_code") == 0 and done_ev.values.get("outcome") == "completed", f, f"Expected rc=0 and completed done event, got rc={rc}, stderr={err!r}")
        _earn_anchor(ctx, assertions, ":451:1", unlink_ok, f, f"Speculative unlink barrier failed: {unlink_err}")
        observed_tree_exists = (base_dir / "observed-tree").is_file()
        _earn_anchor(ctx, assertions, ":452:1", observed_tree_exists, f, f"Workload did not write observed-tree marker in {base_dir}")
        _earn_anchor(ctx, assertions, ":453:1", "cleanup=cleanup_pending" in err, f, f"Missing 'cleanup=cleanup_pending' in stderr: {err!r}")
        r_fail, r_data = oracles.check_receipt_v1(receipt, outcome="completed", exit_code=0, expected_mode=0o600)
        f.extend(r_fail)
        _earn_anchor(ctx, assertions, ":455:1", not r_fail and r_data is not None and (r_data.get("outcome"), r_data.get("exit_code")) == ("completed", 0), f, f"Receipt completed/0 check failed: {r_fail}")
        evidence = r_data["diagnostics"]["forensics"] if (r_data is not None and isinstance(r_data.get("diagnostics"), dict) and isinstance(r_data["diagnostics"].get("forensics"), dict)) else {}
        _earn_anchor(ctx, assertions, ":457:1", bool(evidence) and evidence.get("cleanup") == "cleanup_pending", f, f"Receipt forensics.cleanup={evidence.get('cleanup')!r} != 'cleanup_pending'")
        no_locators = bool(evidence) and {"tree_path", "stack_path"}.isdisjoint(evidence) and "tree_path=" not in err and "stack_path=" not in err
        _earn_anchor(ctx, assertions, ":458:1", no_locators, f, f"Unexpected evidence locators in receipt/stderr: evidence={evidence!r}, stderr={err!r}")
        stalled_trees = sorted(str(p.relative_to(base_dir)) for p in base_dir.glob("headless-forensics-*/tree.json"))
        _earn_anchor(ctx, assertions, ":459:1", bool(stalled_trees), f, "Stalled tree.json missing (unlink stall not exercised)")
        return f, {
            "stderr": err,
            "observed_tree": observed_tree_exists,
            "unlink_path": unlink_ev.values.get("path") if unlink_ev else None,
            "stalled_trees": stalled_trees,
            "receipt": r_data,
        }

    if case_id == "HeadlessExecTests.test_cli_signal_interrupts_stalled_speculative_unlink_without_receipt":
        f = []
        base_dir = ctx["base_dir"]
        done_ev = _check_terminal_done(events, 0, "completed", f)
        unlink_ev = ctx.get("event:unlink-entered")
        unlink_ok = False
        unlink_err = "unlink-entered not observed within 1.5s"
        if unlink_ev is not None:
            path_ok, path_err = _verify_path_under_dir(unlink_ev.values.get("path"), base_dir, expected_name="tree.json")
            order_ok = done_ev is None or unlink_ev.seq < done_ev.seq
            if path_ok and order_ok:
                unlink_ok = True
            else:
                unlink_err = path_err or f"unlink-entered.seq={unlink_ev.seq} not < done.seq={done_ev.seq if done_ev else None}"

        _earn_anchor(ctx, assertions, ":473:1", unlink_ok, f, f"Speculative tree unlink barrier not reached: {unlink_err}")
        post_sig_ok = bool(ctx.get("post_signal_completed")) and ctx.get("post_signal_elapsed_s", 99.0) <= 0.4
        _earn_anchor(ctx, assertions, ":480:1", rc == 0 and post_sig_ok and done_ev is not None and done_ev.values.get("exit_code") == 0 and done_ev.values.get("outcome") == "completed", f, f"Expected rc=0 within 0.4s after signal, got rc={rc}, post_sig={ctx.get('post_signal_elapsed_s')}, stderr={err!r}")
        observed_tree_exists = (base_dir / "observed-tree").is_file()
        _earn_anchor(ctx, assertions, ":481:1", observed_tree_exists, f, f"Workload did not write observed-tree marker in {base_dir}")
        _earn_anchor(ctx, assertions, ":482:1", "cleanup=cleanup_pending" in err, f, f"Missing 'cleanup=cleanup_pending' in stderr: {err!r}")
        _earn_anchor(ctx, assertions, ":483:1", "tree_path=" not in err, f, f"Unexpected 'tree_path=' in stderr: {err!r}")
        _earn_anchor(ctx, assertions, ":484:1", "stack_path=" not in err, f, f"Unexpected 'stack_path=' in stderr: {err!r}")
        if (base_dir / "receipt.json").exists():
            f.append("Unexpected receipt.json created when --receipt was omitted")
        stalled_trees = sorted(str(p.relative_to(base_dir)) for p in base_dir.glob("headless-forensics-*/tree.json"))
        if not stalled_trees:
            f.append("Expected stalled tree.json to remain while hold is retained")
        return f, {
            "stderr": err,
            "observed_tree": observed_tree_exists,
            "post_signal_elapsed_s": ctx.get("post_signal_elapsed_s"),
            "unlink_path": unlink_ev.values.get("path") if unlink_ev else None,
            "stalled_trees": stalled_trees,
        }

    if case_id == "HeadlessExecTests.test_invalidated_probe_reports_cleanup_failure_after_activity":
        f = []
        base_dir = ctx["base_dir"]
        receipt = ctx["receipt"]
        done_ev = _check_terminal_done(events, 0, "completed", f)
        unlink_evs = [e for e in events if e.point == "unlink-entered"]
        unlink_ev = unlink_evs[-1] if unlink_evs else None
        unlink_ok = False
        if unlink_ev is not None:
            path_ok, path_err = _verify_path_under_dir(unlink_ev.values.get("path"), base_dir, expected_name="tree.json")
            if not path_ok:
                f.append(f"Invalid unlink-entered path: {path_err}")
            elif done_ev is not None and not (unlink_ev.seq < done_ev.seq):
                f.append(f"Event order violation: unlink-entered.seq={unlink_ev.seq} not < done.seq={done_ev.seq}")
            else:
                unlink_ok = True
        else:
            f.append("Missing 'unlink-entered' event")
        observed_tree_exists = (base_dir / "observed-tree").is_file()
        if not observed_tree_exists:
            f.append("Workload did not observe speculative tree before activity")

        _earn_anchor(ctx, assertions, ":494:1", rc == 0 and elapsed <= 3.0 and unlink_ok and observed_tree_exists and done_ev is not None and done_ev.values.get("exit_code") == 0 and done_ev.values.get("outcome") == "completed", f, f"Expected rc=0 within 3s after invalidated probe unlink EIO, got rc={rc}, elapsed={elapsed:.4f}s, stderr={err!r}")
        _earn_anchor(ctx, assertions, ":495:1", "fresh activity" in out, f, f"Missing 'fresh activity' in stdout: {out!r}")
        _earn_anchor(ctx, assertions, ":496:1", "cleanup=owner_cleanup_needed" in err, f, f"Missing 'cleanup=owner_cleanup_needed' in stderr: {err!r}")
        r_fail, r_data = oracles.check_receipt_v1(receipt, outcome="completed", exit_code=0, expected_mode=0o600, expected_cleanup="owner_cleanup_needed")
        f.extend(r_fail)
        evidence = r_data["diagnostics"]["forensics"] if (r_data is not None and isinstance(r_data.get("diagnostics"), dict) and isinstance(r_data["diagnostics"].get("forensics"), dict)) else {}
        _earn_anchor(ctx, assertions, ":498:1", not r_fail and bool(evidence) and evidence.get("cleanup") == "owner_cleanup_needed", f, f"Receipt forensics.cleanup={evidence.get('cleanup')!r} != 'owner_cleanup_needed'")
        no_locators = bool(evidence) and {"tree_path", "stack_path"}.isdisjoint(evidence) and "tree_path=" not in err and "stack_path=" not in err
        _earn_anchor(ctx, assertions, ":499:1", no_locators, f, f"Unexpected evidence locators in receipt/stderr: evidence={evidence!r}, stderr={err!r}")
        return f, {
            "stdout": out,
            "stderr": err,
            "observed_tree": observed_tree_exists,
            "unlink_path": unlink_ev.values.get("path") if unlink_ev else None,
            "receipt": r_data,
        }

    if case_id == "HeadlessExecTests.test_signals_and_reader_recovery_when_both_streams_are_full":
        f = []
        sig = ctx["signal"]
        receipt = ctx["receipt"]
        done_ev = _check_terminal_done(events, 23, "completed", f)
        drain_ev = ctx.get("event:drain")
        drain_ok = (
            drain_ev is not None
            and drain_ev.values.get("phase") == "ordinary_drain"
            and (done_ev is None or drain_ev.seq < done_ev.seq)
        )
        _earn_anchor(ctx, assertions, "_check_dual_sink_drain:539:1", drain_ok, f, f"Ordinary drain barrier not observed: {drain_ev!r}")

        wait_ok = bool(ctx.get("wait_completed_in_budget")) and rc == 23 and done_ev is not None and done_ev.values.get("exit_code") == 23 and done_ev.values.get("outcome") == "completed"
        if sig is None:
            _earn_anchor(ctx, assertions, "_check_dual_sink_drain:545:1", wait_ok, f, f"Expected rc=23 within 0.7s on reader recovery, got rc={rc}, wait_ok={ctx.get('wait_completed_in_budget')}")
            filled_out = ctx["filled_out"]
            filled_err = ctx["filled_err"]
            out_recv: bytes = ctx.get("out_received", b"")
            err_recv: bytes = ctx.get("err_received", b"")
            out_tail = out_recv[filled_out:] if out_recv[:filled_out] == b"x" * filled_out else b""
            err_tail = err_recv[filled_err:] if err_recv[:filled_err] == b"x" * filled_err else b""
            _earn_anchor(ctx, assertions, "_check_dual_sink_drain:546:1", out_recv[:filled_out] == b"x" * filled_out and b"output" in out_tail, f, f"Recovered stdout missing exact witness b'output': tail={out_tail!r}")
            _earn_anchor(ctx, assertions, "_check_dual_sink_drain:547:1", err_recv[:filled_err] == b"x" * filled_err and b"error" in err_tail, f, f"Recovered stderr missing exact witness b'error': tail={err_tail!r}")
        else:
            _earn_anchor(ctx, assertions, "_check_dual_sink_drain:542:1", wait_ok, f, f"Expected rc=23 within 0.45s on {sig.name}, got rc={rc}, wait_ok={ctx.get('wait_completed_in_budget')}")
            out_tail = b""
            err_tail = b""

        total_elapsed = ctx.get("total_elapsed_s", elapsed)
        _earn_anchor(ctx, assertions, "_check_dual_sink_drain:552:1", total_elapsed < 0.75, f, f"Total elapsed {total_elapsed:.4f}s >= 0.75s")
        exp_out_drop = 0 if sig is None else len(b"output")
        exp_err_drop = 0 if sig is None else len(b"error")
        r_fail, r_data = oracles.check_receipt_v1(
            receipt, outcome="completed", exit_code=23, expected_mode=0o600,
        )
        f.extend(r_fail)
        _earn_anchor(ctx, assertions, "_check_dual_sink_drain:554:1", not r_fail and r_data is not None and r_data.get("exit_code") == 23, f, f"Receipt exit_code=23 check failed: {r_fail}")
        diag = r_data.get("diagnostics", {}) if isinstance(r_data, dict) else {}
        _earn_anchor(ctx, assertions, "_check_dual_sink_drain:556:1", isinstance(diag, dict) and diag.get("stdout_dropped_bytes") == exp_out_drop, f, f"stdout_dropped_bytes={diag.get('stdout_dropped_bytes')!r} != {exp_out_drop}")
        _earn_anchor(ctx, assertions, "_check_dual_sink_drain:557:1", isinstance(diag, dict) and diag.get("stderr_dropped_bytes") == exp_err_drop, f, f"stderr_dropped_bytes={diag.get('stderr_dropped_bytes')!r} != {exp_err_drop}")
        return f, {
            "signal": sig.name if sig is not None else None,
            "filled_out": ctx["filled_out"],
            "filled_err": ctx["filled_err"],
            "out_tail": out_tail.decode("utf-8", "replace"),
            "err_tail": err_tail.decode("utf-8", "replace"),
            "total_elapsed_s": round(total_elapsed, 4),
            "receipt": r_data,
        }

    if case_id == "HeadlessExecTests.test_unlaunched_outcomes_share_bounded_priority_reporter":
        f = []
        expected_code: int = ctx["expected_code"]
        expected_outcome: str = ctx["expected_outcome"]
        sink: str = ctx["sink"]
        done_ev = _check_terminal_done(events, expected_code, expected_outcome, f)
        sel_ev = _check_backend_select_event(events, done_ev, ctx["expected_backend"], f)
        core_ok = (
            rc == expected_code
            and elapsed <= 1.0
            and sel_ev is not None
            and sel_ev.values.get("backend") == ctx["expected_backend"]
            and done_ev is not None
            and done_ev.values.get("exit_code") == expected_code
            and done_ev.values.get("outcome") == expected_outcome
        )
        _earn_anchor(ctx, assertions, ":815:1", core_ok, f, f"Expected rc={expected_code} ({expected_outcome}) via {ctx['expected_backend']} within 1.0s, got rc={rc}, elapsed={elapsed:.4f}s, stderr={err!r}")
        if sink == "open":
            _earn_anchor(ctx, assertions, ":817:1", f"exit_code={expected_code}" in err, f, f"Missing 'exit_code={expected_code}' in open stderr: {err!r}")
            _earn_anchor(ctx, assertions, ":818:1", "reason=workload_not_started" in err, f, f"Missing 'reason=workload_not_started' in open stderr: {err!r}")
        return f, {
            "sink": sink,
            "expected_code": expected_code,
            "expected_outcome": expected_outcome,
            "stderr": err,
        }

    if case_id == "HeadlessExecTests.test_unlaunched_clean_home_failure_or_stall_is_in_both_reporters":
        f = []
        base_dir = ctx["base_dir"]
        receipt = ctx["receipt"]
        held: bool = ctx["held"]
        expected_cleanup = "cleanup_pending" if held else "owner_cleanup_needed"
        done_ev = _check_terminal_done(events, 127, "spawn_error", f)
        cleanup_evs = [e for e in events if e.point == "cleanup-entered"]
        cleanup_ev = cleanup_evs[-1] if cleanup_evs else None
        raw_home = cleanup_ev.values.get("home_path") if cleanup_ev is not None else None
        home_ok = False
        home_err = "missing cleanup-entered event"
        if cleanup_ev is not None:
            if not isinstance(raw_home, str) or not raw_home:
                home_err = f"invalid home_path={raw_home!r}"
            else:
                hp = Path(raw_home)
                in_base, rel_err = _verify_path_under_dir(raw_home, base_dir)
                if not in_base:
                    home_err = rel_err
                elif not hp.name.startswith("headless_exec_home_"):
                    home_err = f"home_path basename {hp.name!r} does not start with 'headless_exec_home_'"
                elif not hp.is_dir():
                    home_err = f"HOME path is not an existing directory: {raw_home!r}"
                elif done_ev is not None and not (cleanup_ev.seq < done_ev.seq):
                    home_err = f"cleanup-entered.seq={cleanup_ev.seq} not < done.seq={done_ev.seq}"
                else:
                    home_ok = True

        _earn_anchor(ctx, assertions, ":979:1", rc == 127 and elapsed <= 1.25 and done_ev is not None and done_ev.values.get("exit_code") == 127 and done_ev.values.get("outcome") == "spawn_error", f, f"Expected rc=127 (spawn_error) within 1.25s, got rc={rc}, elapsed={elapsed:.4f}s, stderr={err!r}")
        _earn_anchor(ctx, assertions, ":980:1", home_ok, f, f"Clean HOME fault path verification failed: {home_err}")
        _earn_anchor(ctx, assertions, ":982:1", f"cleanup={expected_cleanup}" in err, f, f"Missing 'cleanup={expected_cleanup}' in stderr: {err!r}")
        _earn_anchor(ctx, assertions, ":983:1", "Executable not found" in err, f, f"Missing 'Executable not found' in stderr: {err!r}")
        r_fail, r_data = oracles.check_receipt_v1(
            receipt, outcome="spawn_error", exit_code=127, expected_mode=0o600, expect_pid_none=True,
        )
        f.extend(r_fail)
        _earn_anchor(ctx, assertions, ":985:1", not r_fail and r_data is not None and (r_data.get("outcome"), r_data.get("exit_code"), r_data.get("pid")) == ("spawn_error", 127, None), f, f"Receipt spawn_error/127/None check failed: {r_fail}")
        evidence = r_data["diagnostics"]["forensics"] if (r_data is not None and isinstance(r_data.get("diagnostics"), dict) and isinstance(r_data["diagnostics"].get("forensics"), dict)) else {}
        _earn_anchor(ctx, assertions, ":987:1", bool(evidence) and (evidence.get("reason"), evidence.get("cleanup")) == ("workload_not_started", expected_cleanup), f, f"Receipt forensics (reason, cleanup)={(evidence.get('reason'), evidence.get('cleanup'))!r} != ('workload_not_started', {expected_cleanup!r})")
        return f, {
            "held": held,
            "expected_cleanup": expected_cleanup,
            "home_path": raw_home,
            "home_is_dir": home_ok,
            "stderr": err,
            "receipt": r_data,
        }

    if case_id == "HeadlessExecTests.test_wall_clipped_cleanup_still_gets_priority_window":
        f = []
        base_dir = ctx["base_dir"]
        want_receipt: bool = ctx["want_receipt"]
        receipt = ctx["receipt"]
        done_ev = _check_terminal_done(events, 0, "completed", f)
        unlink_evs = [e for e in events if e.point == "unlink-entered"]
        unlink_ev = unlink_evs[-1] if unlink_evs else None
        unlink_ok = False
        unlink_err = "missing unlink-entered event"
        if unlink_ev is not None:
            path_ok, path_err = _verify_path_under_dir(unlink_ev.values.get("path"), base_dir, expected_name="tree.json")
            order_ok = done_ev is None or unlink_ev.seq < done_ev.seq
            if path_ok and order_ok:
                unlink_ok = True
            else:
                unlink_err = path_err or f"unlink-entered.seq={unlink_ev.seq} not < done.seq={done_ev.seq if done_ev else None}"
        observed_tree_exists = (base_dir / "observed-tree").is_file()
        if not observed_tree_exists:
            f.append("Workload did not write observed-tree marker")
        stalled_trees = sorted(str(p.relative_to(base_dir)) for p in base_dir.glob("headless-forensics-*/tree.json"))
        if not stalled_trees:
            f.append("Stalled tree.json missing while hold is retained")

        _earn_anchor(ctx, assertions, ":997:1", rc == 0 and elapsed <= 2.0 and observed_tree_exists and done_ev is not None and done_ev.values.get("exit_code") == 0 and done_ev.values.get("outcome") == "completed", f, f"Expected rc=0 within 2.0s, got rc={rc}, elapsed={elapsed:.4f}s, stderr={err!r}")
        _earn_anchor(ctx, assertions, ":998:1", unlink_ok and bool(stalled_trees), f, f"Speculative unlink barrier failed: {unlink_err}")
        _earn_anchor(ctx, assertions, ":999:1", "cleanup=cleanup_pending" in err, f, f"Missing 'cleanup=cleanup_pending' in stderr: {err!r}")
        _earn_anchor(ctx, assertions, ":1000:1", "tree_path=" not in err, f, f"Unexpected 'tree_path=' in stderr: {err!r}")
        r_data = None
        if want_receipt:
            r_fail, r_data = oracles.check_receipt_v1(receipt, outcome="completed", exit_code=0, expected_mode=0o600)
            f.extend(r_fail)
            _earn_anchor(ctx, assertions, ":1002:1", not r_fail and r_data is not None and r_data.get("exit_code") == 0, f, f"Receipt exit_code=0 check failed: {r_fail}")
        else:
            if receipt.exists():
                f.append(f"Unexpected receipt created when --receipt was omitted: {receipt}")
        return f, {
            "want_receipt": want_receipt,
            "observed_tree": observed_tree_exists,
            "unlink_path": unlink_ev.values.get("path") if unlink_ev else None,
            "stalled_trees": stalled_trees,
            "stderr": err,
            "receipt": r_data,
        }

    if case_id == "HeadlessExecTests.test_invalid_receipt_directory_does_not_replace_child_exit":
        f = []
        sink = ctx["sink"]
        scratch_cwd: Path = ctx["scratch_cwd"]
        done_ev = _check_terminal_done(events, 23, "completed", f)
        sel_ev = _check_backend_select_event(events, done_ev, ctx["expected_backend"], f)
        cwd_entries = sorted(p.name for p in scratch_cwd.iterdir())
        if cwd_entries:
            f.append(f"Invalid receipt destination wrote unexpected entries in private cwd: {cwd_entries}")
        core_ok = (
            rc == 23
            and elapsed <= 1.0
            and not cwd_entries
            and sel_ev is not None
            and sel_ev.values.get("backend") == ctx["expected_backend"]
            and done_ev is not None
            and done_ev.values.get("exit_code") == 23
            and done_ev.values.get("outcome") == "completed"
        )
        _earn_anchor(ctx, assertions, ":1014:1", core_ok, f, f"Expected rc=23 within 1.0s with clean cwd, got rc={rc}, elapsed={elapsed:.4f}s, cwd_entries={cwd_entries}, stderr={err!r}")
        if sink == "open":
            _earn_anchor(ctx, assertions, ":1016:1", "receipt unavailable" in err, f, f"Missing 'receipt unavailable' in open stderr: {err!r}")
        return f, {
            "receipt_arg": ctx["receipt_arg"],
            "sink": sink,
            "cwd_entries": cwd_entries,
            "stderr": err,
        }

    if case_id == "HeadlessExecTests.test_selector_wall_timeout_keeps_evidence_after_stderr_progress":
        f = []
        pid_file: Path = ctx["pid_file"]
        receipt = ctx["receipt"]
        done_ev = _check_terminal_done(events, 125, "wall_timeout", f)
        sel_ev = _check_backend_select_event(events, done_ev, ctx["expected_backend"], f)
        pids: dict[str, Any] | None = None
        pid_err = ""
        try:
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if pid_file.is_file():
                    try:
                        parsed = json.loads(pid_file.read_text(encoding="utf-8"))
                        if isinstance(parsed, dict) and isinstance(parsed.get("child_pid"), int) and isinstance(parsed.get("grandchild_pid"), int):
                            pids = parsed
                            ctx.setdefault("owned_pids", []).extend([parsed["grandchild_pid"], parsed["child_pid"]])
                            break
                    except (OSError, json.JSONDecodeError):
                        pass
                time.sleep(0.02)
            if pids is None:
                pid_err = f"Timed out waiting for PID file {pid_file}"
        except OSError as exc:
            pid_err = f"Failed reading PID file {pid_file}: {exc}"
        _earn_anchor(ctx, assertions, "_wait_pid_file:162:1", pids is not None, f, pid_err or "PID file missing")

        core_ok = (
            rc == 125
            and sel_ev is not None
            and sel_ev.values.get("backend") == ctx["expected_backend"]
            and done_ev is not None
            and done_ev.values.get("exit_code") == 125
            and done_ev.values.get("outcome") == "wall_timeout"
        )
        _earn_anchor(ctx, assertions, ":1110:1", core_ok, f, f"Expected rc=125 (wall_timeout) via selector, got rc={rc}, stderr={err!r}")
        _earn_anchor(ctx, assertions, ":1111:1", elapsed < 3.0, f, f"Elapsed {elapsed:.4f}s >= 3.0s")
        _earn_anchor(ctx, assertions, ":1112:1", "tick" in err, f, f"Missing 'tick' progress output in stderr: {err!r}")

        r_fail, r_data = oracles.check_receipt_v1(
            receipt, outcome="wall_timeout", exit_code=125, expected_mode=0o600,
            expected_forensics_status=("partial", "captured"), expect_tree_path=True,
        )
        f.extend(r_fail)
        evidence = r_data["diagnostics"]["forensics"] if (r_data is not None and isinstance(r_data.get("diagnostics"), dict) and isinstance(r_data["diagnostics"].get("forensics"), dict)) else {}
        tree_path = evidence.get("tree_path")
        tree_is_file = isinstance(tree_path, str) and bool(tree_path) and Path(tree_path).is_file()
        _earn_anchor(ctx, assertions, ":1115:1", not r_fail and evidence.get("status") in ("partial", "captured"), f, f"Receipt forensics.status={evidence.get('status')!r} not in ('partial', 'captured')")
        _earn_anchor(ctx, assertions, ":1116:1", tree_is_file, f, f"Expected existing tree_path file, got {tree_path!r}")
        expected_locator = f"tree_path={json.dumps(tree_path)}" if isinstance(tree_path, str) else ""
        _earn_anchor(ctx, assertions, ":1117:1", bool(expected_locator) and expected_locator in err, f, f"Missing JSON-quoted locator {expected_locator!r} in stderr")

        gc_dead = False
        gc_wait_s: float | None = None
        if pids is not None:
            gc_dead, gc_wait_s, gc_err = _wait_pid_dead_checked(pids["grandchild_pid"], "TERM-ignoring grandchild", timeout=3.0)
            _earn_anchor(ctx, assertions, "_assert_pid_dead:172:1", gc_dead, f, gc_err or "grandchild still alive")
            _earn_anchor(ctx, assertions, "_assert_pid_dead:174:1", gc_dead, f, gc_err or "grandchild remained alive")
        else:
            f.append("Cannot verify grandchild death without PID file")

        pgid = r_data.get("pgid") if isinstance(r_data, dict) else None
        pgid_absent = False
        pgid_err = f"Invalid receipt pgid={pgid!r}"
        if isinstance(pgid, int) and not isinstance(pgid, bool) and pgid > 0:
            try:
                os.killpg(pgid, 0)
                pgid_err = f"Workload process group pgid={pgid} still alive"
            except ProcessLookupError:
                pgid_absent = True
            except PermissionError:
                pgid_err = f"Workload process group pgid={pgid} still exists (PermissionError)"
        _earn_anchor(ctx, assertions, ":1119:1", pgid_absent, f, pgid_err)

        return f, {
            "stderr": err,
            "pids": pids,
            "grandchild_dead": gc_dead,
            "grandchild_death_wait_s": gc_wait_s,
            "pgid_absent": pgid_absent,
            "tree_path": tree_path,
            "receipt": r_data,
        }

    if (
        case_id == "HeadlessExecTests.test_reap_stale_leases_handles_large_70kb_lease_without_truncation"
        and variant_key == "large_70kb_synthetic_boot_census"
    ):
        f = []
        lease_path: Path = ctx["lease_path"]
        lease_size: int = ctx["lease_size"]
        done_ev = _check_reap_done(events, 0, f)
        boot_evs = [e for e in events if e.point == "capture_boot_id"]
        ps_evs = [e for e in events if e.point == "snapshot_ps_table"]
        kill_evs = [e for e in events if e.point == "killpg_with_grace"]
        boot_ok = len(boot_evs) == 1 and boot_evs[0].values.get("boot_id") == "boottime:test.1"
        ps_ok = len(ps_evs) == 1 and ps_evs[0].values.get("row_count") == 1 and not isinstance(ps_evs[0].values.get("row_count"), bool)
        order_ok = boot_ok and ps_ok and done_ev is not None and (boot_evs[0].seq < ps_evs[0].seq < done_ev.seq)
        if not boot_ok:
            f.append(f"Expected 1 capture_boot_id(boottime:test.1), got {boot_evs!r}")
        if not ps_ok:
            f.append(f"Expected 1 snapshot_ps_table(row_count=1), got {ps_evs!r}")
        if kill_evs:
            f.append(f"Unexpected killpg_with_grace on absent synthetic group: {kill_evs!r}")
        if boot_ok and ps_ok and done_ev is not None and not order_ok:
            f.append("Causal order violation: capture_boot_id < snapshot_ps_table < done")
        s_fail, summary = oracles.check_reap_summary(
            out, rc, expected_rc=0, expected_reaped_len=1, expected_active_len=0, expected_recycled_len=0, expected_unresolved_len=0,
        )
        f.extend(s_fail)
        reaped_row = summary["reaped"][0] if (summary and len(summary["reaped"]) == 1 and isinstance(summary["reaped"][0], dict)) else None
        _earn_anchor(ctx, assertions, ":1580:1", lease_size > 70000, f, f"Large lease size {lease_size} <= 70000")
        _earn_anchor(ctx, assertions, ":1593:1", rc == 0 and done_ev is not None and done_ev.values.get("exit_code") == 0 and order_ok and not kill_evs, f, f"Expected rc=0 with valid boot/ps/done trace, got rc={rc}, stderr={err!r}")
        _earn_anchor(ctx, assertions, ":1595:1", not s_fail and reaped_row is not None and reaped_row.get("pgid") == 8675309 and reaped_row.get("reaped_live") is False, f, f"Expected 1 non-live reaped row for pgid=8675309, got {summary!r}")
        _earn_anchor(ctx, assertions, ":1596:1", reaped_row is not None and not reaped_row.get("corrupt_or_empty"), f, f"Unexpected corrupt_or_empty flag on large lease reap: {reaped_row!r}")
        _earn_anchor(ctx, assertions, ":1597:1", summary is not None and summary.get("unresolved") == [], f, f"Expected unresolved=[], got {summary!r}")
        lease_exists = lease_path.exists()
        _earn_anchor(ctx, assertions, ":1598:1", not lease_exists, f, f"Large 70KB lease file was not removed: {lease_path}")
        return f, {
            "lease_size": lease_size,
            "lease_exists": lease_exists,
            "killpg_attempts": len(kill_evs),
            "summary": summary,
            "stderr": err,
        }

    if (
        case_id == "HeadlessExecTests.test_reap_stale_leases_retains_lease_and_exits_nonzero_when_ps_census_fails"
        and variant_key == "reap_stale_leases_retains_lease_and_exits_nonzero_when_ps_census_fails"
    ):
        f = []
        lease_path = ctx["lease_path"]
        done_ev = _check_reap_done(events, 1, f)
        boot_evs = [e for e in events if e.point == "capture_boot_id"]
        ps_evs = [e for e in events if e.point == "snapshot_ps_table"]
        kill_evs = [e for e in events if e.point == "killpg_with_grace"]
        boot_ok = len(boot_evs) == 1 and boot_evs[0].values.get("boot_id") == "boottime:test.1"
        ps_ok = len(ps_evs) == 1 and ps_evs[0].values.get("unavailable") is True
        order_ok = boot_ok and ps_ok and done_ev is not None and (boot_evs[0].seq < ps_evs[0].seq < done_ev.seq)
        if not boot_ok:
            f.append(f"Expected 1 capture_boot_id(boottime:test.1), got {boot_evs!r}")
        if not ps_ok:
            f.append(f"Expected 1 snapshot_ps_table(unavailable=True), got {ps_evs!r}")
        if boot_ok and ps_ok and done_ev is not None and not order_ok:
            f.append("Causal order violation: capture_boot_id < snapshot_ps_table < done")
        s_fail, summary = oracles.check_reap_summary(
            out, rc, expected_rc=1, expected_reaped_len=0, expected_active_len=0, expected_recycled_len=0,
            expected_unresolved_len=1, expected_unresolved_reason="ps_census_unavailable",
        )
        f.extend(s_fail)
        lease_exists = lease_path.exists()
        _earn_anchor(ctx, assertions, ":1613:1", len(kill_evs) == 0, f, f"Must not signal when ps census fails: {kill_evs!r}")
        _earn_anchor(ctx, assertions, ":1619:1", rc == 1 and done_ev is not None and done_ev.values.get("exit_code") == 1 and order_ok, f, f"Expected rc=1 with boot/ps_fail/done trace, got rc={rc}, stderr={err!r}")
        _earn_anchor(ctx, assertions, ":1620:1", lease_exists, f, "Lease must be retained when ps census fails")
        _earn_anchor(ctx, assertions, ":1622:1", not s_fail and summary is not None and len(summary["unresolved"]) == 1, f, f"Expected 1 unresolved (ps_census_unavailable), got {summary!r}")
        return f, {
            "lease_exists": lease_exists,
            "killpg_attempts": len(kill_evs),
            "summary": summary,
            "stderr": err,
        }

    if (
        case_id == "HeadlessExecTests.test_reap_stale_leases_retains_lease_without_verified_identity_and_never_signals"
        and variant_key == "missing_lstart_negative_signal_spy"
    ):
        f = []
        lease_path = ctx["lease_path"]
        ctrl_path: Path = ctx["ctrl_lease_path"]
        done_ev = _check_reap_done(events, 1, f, label="subject")
        subj_boot_evs = [e for e in events if e.point == "capture_boot_id"]
        subj_ps_evs = [e for e in events if e.point == "snapshot_ps_table"]
        subj_kill_evs = [e for e in events if e.point == "killpg_with_grace"]
        early_short_circuit = not subj_boot_evs and not subj_ps_evs
        if not early_short_circuit:
            f.append(f"Subject null-lstart lease must short-circuit before boot/PS: boot={subj_boot_evs!r}, ps={subj_ps_evs!r}")
        if subj_kill_evs:
            f.append(f"Subject null-lstart lease attempted forbidden killpg: {subj_kill_evs!r}")
        s_fail, summary = oracles.check_reap_summary(
            out, rc, expected_rc=1, expected_reaped_len=0, expected_active_len=0, expected_recycled_len=0,
            expected_unresolved_len=1, expected_unresolved_reason="missing_or_invalid_identity",
        )
        f.extend(s_fail)

        ctrl_res: dict[str, Any] = ctx.get("row13_positive_control", {})
        ctrl_events: list[fixtures.FixtureEvent] = list(ctrl_res.get("events", ()))
        ctrl_pid = ctrl_res.get("pid")
        ctrl_rc = ctrl_res.get("returncode")
        ctrl_out = str(ctrl_res.get("stdout", ""))
        ctrl_done = _check_reap_done(ctrl_events, 0, f, label="positive_control")
        ctrl_boot_evs = [e for e in ctrl_events if e.point == "capture_boot_id"]
        ctrl_ps_evs = [e for e in ctrl_events if e.point == "snapshot_ps_table"]
        ctrl_kill_evs = [e for e in ctrl_events if e.point == "killpg_with_grace"]
        ctrl_distinct_pid = isinstance(ctrl_pid, int) and ctrl_pid > 0 and ctrl_pid != ctx.get("sut_pid")
        ctrl_boot_ok = len(ctrl_boot_evs) == 1 and ctrl_boot_evs[0].values.get("boot_id") == "boottime:test.1"
        ctrl_ps_ok = len(ctrl_ps_evs) == 1 and ctrl_ps_evs[0].values.get("row_count") == 1 and not isinstance(ctrl_ps_evs[0].values.get("row_count"), bool)
        ctrl_order_ok = ctrl_boot_ok and ctrl_ps_ok and ctrl_done is not None and (ctrl_boot_evs[0].seq < ctrl_ps_evs[0].seq < ctrl_done.seq)
        if not ctrl_distinct_pid:
            f.append(f"Positive control must use distinct PID: subject={ctx.get('sut_pid')}, control={ctrl_pid}")
        if not ctrl_boot_ok:
            f.append(f"Positive control expected 1 capture_boot_id(boottime:test.1), got {ctrl_boot_evs!r}")
        if not ctrl_ps_ok:
            f.append(f"Positive control expected 1 snapshot_ps_table(row_count=1), got {ctrl_ps_evs!r}")
        if ctrl_kill_evs:
            f.append(f"Positive control attempted forbidden killpg: {ctrl_kill_evs!r}")
        if ctrl_boot_ok and ctrl_ps_ok and ctrl_done is not None and not ctrl_order_ok:
            f.append("Positive control causal order violation: capture_boot_id < snapshot_ps_table < done")
        c_fail, c_summary = oracles.check_reap_summary(
            ctrl_out, ctrl_rc if isinstance(ctrl_rc, int) else -1,
            expected_rc=0, expected_reaped_len=1, expected_active_len=0, expected_recycled_len=0, expected_unresolved_len=0,
        )
        for cf in c_fail:
            f.append(f"positive_control: {cf}")
        c_row = c_summary["reaped"][0] if (c_summary and len(c_summary["reaped"]) == 1 and isinstance(c_summary["reaped"][0], dict)) else None
        ctrl_absent_ok = (
            not c_fail
            and ctrl_rc == 0
            and c_row is not None
            and c_row.get("pgid") == 8675310
            and c_row.get("reaped_live") is False
            and not ctrl_path.exists()
        )
        if not ctrl_absent_ok:
            f.append(f"Positive control absent-reap check failed: rc={ctrl_rc}, summary={c_summary!r}, exists={ctrl_path.exists()}")

        lease_exists = lease_path.exists()
        _earn_anchor(ctx, assertions, ":1637:1", not subj_kill_evs and not ctrl_kill_evs and ctrl_distinct_pid and ctrl_order_ok, f, f"Negative signal spy or positive boot/PS control failed: subj_kill={subj_kill_evs!r}, ctrl_kill={ctrl_kill_evs!r}")
        _earn_anchor(ctx, assertions, ":1643:1", rc == 1 and done_ev is not None and done_ev.values.get("exit_code") == 1 and early_short_circuit, f, f"Subject expected rc=1 with early short-circuit before boot/PS, got rc={rc}, stderr={err!r}")
        _earn_anchor(ctx, assertions, ":1644:1", lease_exists, f, "Lease must be retained when child_lstart_utc identity is missing")
        _earn_anchor(ctx, assertions, ":1646:1", not s_fail and summary is not None and len(summary["unresolved"]) == 1 and ctrl_absent_ok, f, f"Subject unresolved or positive control reap failed: subject={summary!r}, control={c_summary!r}")
        return f, {
            "lease_exists": lease_exists,
            "subject_early_short_circuit": early_short_circuit,
            "subject_killpg_attempts": len(subj_kill_evs),
            "summary": summary,
            "stderr": err,
            "positive_control": {
                "pid": ctrl_pid,
                "returncode": ctrl_rc,
                "elapsed_s": ctrl_res.get("elapsed_s"),
                "lease_removed": not ctrl_path.exists(),
                "killpg_attempts": len(ctrl_kill_evs),
                "summary": c_summary,
                "events": [{"seq": e.seq, "point": e.point, "values": e.values} for e in ctrl_events],
            },
        }

    if (
        case_id == "HeadlessExecTests.test_reap_stale_leases_retains_lease_when_group_survives_kill"
        and variant_key == "reap_stale_leases_retains_lease_when_group_survives_kill"
    ):
        f = []
        lease_path = ctx["lease_path"]
        done_ev = _check_reap_done(events, 1, f)
        boot_evs = [e for e in events if e.point == "capture_boot_id"]
        ps_evs = [e for e in events if e.point == "snapshot_ps_table"]
        kill_evs = [e for e in events if e.point == "killpg_with_grace"]
        boot_ok = len(boot_evs) == 1 and boot_evs[0].values.get("boot_id") == "boottime:test.1"
        ps_ok = len(ps_evs) == 2 and all(
            e.values.get("row_count") == 1 and not isinstance(e.values.get("row_count"), bool)
            for e in ps_evs
        )
        kill_ok = len(kill_evs) == 1 and kill_evs[0].values.get("pgid") == 8675309 and not isinstance(kill_evs[0].values.get("pgid"), bool)
        order_ok = (
            boot_ok
            and ps_ok
            and kill_ok
            and done_ev is not None
            and (boot_evs[0].seq < ps_evs[0].seq < kill_evs[0].seq < ps_evs[1].seq < done_ev.seq)
        )
        if not boot_ok:
            f.append(f"Expected 1 capture_boot_id(boottime:test.1), got {boot_evs!r}")
        if not ps_ok:
            f.append(f"Expected 2 snapshot_ps_table(row_count=1) calls (pre & post kill), got {ps_evs!r}")
        if not kill_ok:
            f.append(f"Expected 1 killpg_with_grace(pgid=8675309), got {kill_evs!r}")
        if boot_ok and ps_ok and kill_ok and done_ev is not None and not order_ok:
            f.append("Causal order violation: boot < ps1 < killpg < ps2 < done")
        s_fail, summary = oracles.check_reap_summary(
            out, rc, expected_rc=1, expected_reaped_len=0, expected_active_len=0, expected_recycled_len=0,
            expected_unresolved_len=1, expected_unresolved_reason="reap_unverified_or_alive",
        )
        f.extend(s_fail)
        lease_exists = lease_path.exists()
        _earn_anchor(ctx, assertions, ":1667:1", rc == 1 and done_ev is not None and done_ev.values.get("exit_code") == 1 and order_ok, f, f"Expected rc=1 with surviving-group kill/re-census trace, got rc={rc}, stderr={err!r}")
        _earn_anchor(ctx, assertions, ":1668:1", lease_exists, f, "Lease must be retained when group survives kill")
        _earn_anchor(ctx, assertions, ":1670:1", not s_fail and summary is not None and len(summary["unresolved"]) == 1, f, f"Expected 1 unresolved (reap_unverified_or_alive), got {summary!r}")
        return f, {
            "lease_exists": lease_exists,
            "ps_census_count": len(ps_evs),
            "killpg_attempts": len(kill_evs),
            "summary": summary,
            "stderr": err,
        }

    if (
        case_id == "HeadlessExecTests.test_reap_stale_leases_retains_leaderless_group_without_positive_proof"
        and variant_key == "reap_stale_leases_retains_leaderless_group_without_positive_proof"
    ):
        f = []
        lease_path = ctx["lease_path"]
        done_ev = _check_reap_done(events, 1, f)
        boot_evs = [e for e in events if e.point == "capture_boot_id"]
        ps_evs = [e for e in events if e.point == "snapshot_ps_table"]
        kill_evs = [e for e in events if e.point == "killpg_with_grace"]
        boot_ok = len(boot_evs) == 1 and boot_evs[0].values.get("boot_id") == "boottime:test.1"
        ps_ok = len(ps_evs) == 1 and ps_evs[0].values.get("row_count") == 1 and not isinstance(ps_evs[0].values.get("row_count"), bool)
        order_ok = boot_ok and ps_ok and done_ev is not None and (boot_evs[0].seq < ps_evs[0].seq < done_ev.seq)
        if not boot_ok:
            f.append(f"Expected 1 capture_boot_id(boottime:test.1), got {boot_evs!r}")
        if not ps_ok:
            f.append(f"Expected 1 snapshot_ps_table(row_count=1), got {ps_evs!r}")
        if boot_ok and ps_ok and done_ev is not None and not order_ok:
            f.append("Causal order violation: capture_boot_id < snapshot_ps_table < done")
        s_fail, summary = oracles.check_reap_summary(
            out, rc, expected_rc=1, expected_reaped_len=0, expected_active_len=0, expected_recycled_len=0,
            expected_unresolved_len=1, expected_unresolved_reason="unverified_group_identity",
        )
        f.extend(s_fail)
        lease_exists = lease_path.exists()
        _earn_anchor(ctx, assertions, ":1726:1", len(kill_evs) == 0, f, f"Must not signal leaderless unverified group: {kill_evs!r}")
        _earn_anchor(ctx, assertions, ":1732:1", rc == 1 and done_ev is not None and done_ev.values.get("exit_code") == 1 and order_ok, f, f"Expected rc=1 with boot/ps/done trace, got rc={rc}, stderr={err!r}")
        _earn_anchor(ctx, assertions, ":1733:1", lease_exists, f, "Leaderless group without positive proof must retain lease")
        _earn_anchor(ctx, assertions, ":1735:1", not s_fail and summary is not None and len(summary["unresolved"]) == 1, f, f"Expected 1 unresolved (unverified_group_identity), got {summary!r}")
        return f, {
            "lease_exists": lease_exists,
            "killpg_attempts": len(kill_evs),
            "summary": summary,
            "stderr": err,
        }

    if (
        case_id == "HeadlessExecTests.test_macos_clock_step_preserves_boot_session_uuid_and_reaps_same_boot_orphan"
        and variant_key == "clock_step_reaps_same_boot_orphan"
    ):
        f = []
        pids = ctx.get("pids")
        lease_files: list[Path] = list(ctx.get("lease_files", ()))
        lease_rec = ctx.get("lease_rec") if isinstance(ctx.get("lease_rec"), dict) else None
        start_ev = ctx.get("event:start_boottime")
        reap_res: dict[str, Any] = ctx.get("reap_result", {})
        reap_rc = reap_res.get("returncode")
        reap_out = str(reap_res.get("stdout", ""))
        reap_err = str(reap_res.get("stderr", ""))
        reap_events: list[fixtures.FixtureEvent] = list(ctx.get("reap_events", ()))

        _earn_anchor(ctx, assertions, "_wait_pid_file:162:1", isinstance(pids, dict) and isinstance(pids.get("child_pid"), int) and isinstance(pids.get("grandchild_pid"), int), f, f"Victim PID file not observed: {pids!r}")
        _earn_anchor(ctx, assertions, ":1930:1", len(lease_files) == 1, f, f"Expected exactly 1 published lease file, got {lease_files!r}")

        reap_boot_evs = [e for e in reap_events if e.point == "sysctl.kern.boottime"]
        reap_boot_ev = reap_boot_evs[-1] if reap_boot_evs else None
        reap_done_ev = _check_reap_done(reap_events, 0, f, label="reap")

        lease_boot_id = str(lease_rec.get("boot_id", "")) if lease_rec else ""
        start_boot_id = start_ev.values.get("boot_id") if start_ev is not None else None
        reap_boot_id = reap_boot_ev.values.get("boot_id") if reap_boot_ev is not None else None
        uuid_stable_across_step = (
            lease_boot_id.startswith("darwin:")
            and start_ev is not None
            and reap_boot_ev is not None
            and start_ev.values.get("phase") == "start"
            and reap_boot_ev.values.get("phase") == "reap"
            and start_ev.values.get("boottime") == "{ sec = 1700000000, usec = 123456 }"
            and reap_boot_ev.values.get("boottime") == "{ sec = 1700003600, usec = 123456 }"
            and start_ev.values.get("boot_id_prefix") == "darwin"
            and reap_boot_ev.values.get("boot_id_prefix") == "darwin"
            and start_boot_id == lease_boot_id
            and reap_boot_id == start_boot_id
        )
        _earn_anchor(
            ctx, assertions, ":1932:1", uuid_stable_across_step, f,
            f"Expected stable darwin: session UUID across +3600s boottime step: lease={lease_boot_id!r}, start={start_ev.values if start_ev else None!r}, reap={reap_boot_ev.values if reap_boot_ev else None!r}",
        )

        order_ok = reap_boot_ev is not None and reap_done_ev is not None and (reap_boot_ev.seq < reap_done_ev.seq)
        s_fail, summary = oracles.check_reap_summary(
            reap_out, reap_rc if isinstance(reap_rc, int) else -1,
            expected_rc=0, expected_reaped_len=1, expected_active_len=0, expected_recycled_len=0, expected_unresolved_len=0,
        )
        f.extend(s_fail)
        reap_row = summary["reaped"][0] if (summary and len(summary["reaped"]) == 1 and isinstance(summary["reaped"][0], dict)) else None
        _earn_anchor(ctx, assertions, ":1957:1", reap_rc == 0 and reap_done_ev is not None and reap_done_ev.values.get("exit_code") == 0 and order_ok, f, f"Stepped-boottime reaper failed: rc={reap_rc}, stderr={reap_err!r}")
        _earn_anchor(ctx, assertions, ":1959:1", not s_fail and summary is not None and len(summary["reaped"]) == 1, f, f"Expected 1 reaped orphan, got {summary!r}")
        _earn_anchor(ctx, assertions, ":1960:1", reap_row is not None and reap_row.get("reaped_live") is True, f, f"Expected reaped_live=True, got {reap_row!r}")
        _earn_anchor(ctx, assertions, ":1961:1", summary is not None and summary.get("skipped_recycled") == [], f, f"Expected skipped_recycled=[], got {summary!r}")
        _earn_anchor(ctx, assertions, ":1962:1", summary is not None and summary.get("unresolved") == [], f, f"Expected unresolved=[], got {summary!r}")
        lease_removed = len(lease_files) == 1 and not lease_files[0].exists()
        _earn_anchor(ctx, assertions, ":1963:1", lease_removed, f, f"Reaped lease file still exists: {lease_files!r}")

        child_dead, gc_dead = False, False
        child_wait_s, gc_wait_s = None, None
        dead_errs: list[str] = []
        if isinstance(pids, dict) and isinstance(pids.get("child_pid"), int) and isinstance(pids.get("grandchild_pid"), int):
            child_dead, child_wait_s, c_err = _wait_pid_dead_checked(pids["child_pid"], "same-boot orphan child", timeout=3.0)
            gc_dead, gc_wait_s, g_err = _wait_pid_dead_checked(pids["grandchild_pid"], "same-boot orphan grandchild", timeout=3.0)
            if c_err:
                dead_errs.append(c_err)
            if g_err:
                dead_errs.append(g_err)
        else:
            dead_errs.append("Missing victim PIDs")
        both_dead = child_dead and gc_dead
        _earn_anchor(ctx, assertions, "_assert_pid_dead:172:1", both_dead, f, "; ".join(dead_errs) or "orphan alive")
        _earn_anchor(ctx, assertions, "_assert_pid_dead:174:1", both_dead, f, "; ".join(dead_errs) or "orphan remained alive")

        return f, {
            "victim_wrapper_rc": rc,
            "reap_pid": reap_res.get("pid"),
            "reap_rc": reap_rc,
            "pids": pids,
            "lease_boot_id": lease_boot_id,
            "start_boottime_event": start_ev.values if start_ev else None,
            "reap_boottime_event": reap_boot_ev.values if reap_boot_ev else None,
            "reap_events": [{"seq": e.seq, "point": e.point, "values": e.values} for e in reap_events],
            "summary": summary,
            "lease_removed": lease_removed,
            "child_dead": child_dead,
            "child_death_wait_s": child_wait_s,
            "grandchild_dead": gc_dead,
            "grandchild_death_wait_s": gc_wait_s,
            "reap_stderr": reap_err,
        }

    if (
        case_id == "HeadlessExecTests.test_macos_clock_step_preserves_boot_session_uuid_and_reaps_same_boot_orphan"
        and variant_key == "missing_boot_uuid_fails_closed"
    ):
        f = []
        fail_lease = ctx["lease_path"]
        done_ev = _check_reap_done(events, 1, f)
        uuid_evs = [e for e in events if e.point == "sysctl.kern.bootsessionuuid"]
        uuid_ev = uuid_evs[-1] if uuid_evs else None
        kill_evs = [e for e in events if e.point == "killpg_with_grace"]
        if kill_evs:
            f.append(f"Missing boot UUID must never signal synthetic pgid: {kill_evs!r}")
        order_ok = uuid_ev is not None and done_ev is not None and (uuid_ev.seq < done_ev.seq)
        s_fail, summary = oracles.check_reap_summary(
            out, rc, expected_rc=1, expected_reaped_len=0, expected_active_len=0, expected_recycled_len=0,
            expected_unresolved_len=1, expected_unresolved_reason="boot_id_unavailable",
        )
        f.extend(s_fail)
        boot_is_none = (
            uuid_ev is not None
            and "boot_id" in uuid_ev.values
            and uuid_ev.values["boot_id"] is None
            and uuid_ev.values.get("uuid_rc") == 1
            and uuid_ev.values.get("boottime") == "{ sec = 1700003600, usec = 123456 }"
        )
        lease_exists = fail_lease.exists()
        _earn_anchor(ctx, assertions, ":1995:1", not s_fail and summary is not None and order_ok and not kill_evs, f, f"Missing-UUID reap summary or event ordering failed: summary={summary!r}, stderr={err!r}")
        _earn_anchor(ctx, assertions, ":1997:1", boot_is_none, f, f"Expected boot_id=None with uuid_rc=1 and boottime present, got {uuid_ev.values if uuid_ev else None!r}")
        _earn_anchor(ctx, assertions, ":1998:1", rc == 1 and done_ev is not None and done_ev.values.get("exit_code") == 1, f, f"Expected rc=1, got rc={rc}")
        _earn_anchor(ctx, assertions, ":1999:1", lease_exists, f, "Pending lease must be retained when kern.bootsessionuuid fails")
        _earn_anchor(ctx, assertions, ":2000:1", summary is not None and len(summary["unresolved"]) == 1 and summary["unresolved"][0].get("reason") == "boot_id_unavailable", f, f"Expected reason='boot_id_unavailable', got {summary!r}")
        return f, {
            "lease_exists": lease_exists,
            "killpg_attempts": len(kill_evs),
            "uuid_event": uuid_ev.values if uuid_ev else None,
            "summary": summary,
            "stderr": err,
        }

    if (
        case_id == "HeadlessExecTests.test_fd_isolation_fallback_closes_sentinel_above_lowered_limit_or_fails_closed"
        and variant_key == "lowered_rlimit_closes_sentinels"
    ):
        f = []
        sentinels: list[int] = ctx["sentinels"]
        done_ev = _check_terminal_done(events, 0, "completed", f)
        fd_evs = [e for e in events if e.point == "fd_dirs_unavailable"]
        fd_ev = fd_evs[-1] if fd_evs else None
        expected_strategy = "darwin_proc_pidinfo" if sys.platform == "darwin" else "linux_close_range"
        fd_ok = (
            fd_ev is not None
            and fd_ev.values.get("strategy") == expected_strategy
            and done_ev is not None
            and fd_ev.seq < done_ev.seq
        )
        if not fd_ok:
            f.append(f"Expected fd_dirs_unavailable(strategy={expected_strategy!r}) before done, got {fd_ev!r}")
        probe_res: dict[str, Any] | None = None
        out_lines = [ln for ln in out.splitlines() if ln.strip()]
        if out_lines:
            try:
                parsed = json.loads(out_lines[-1])
                if isinstance(parsed, dict):
                    probe_res = parsed
            except json.JSONDecodeError as exc:
                f.append(f"Invalid sentinel probe JSON stdout: {exc}; stdout={out!r}")
        else:
            f.append(f"Empty sentinel probe stdout; stderr={err!r}")
        fixture_fd_closed = probe_res is not None and probe_res.get("fixture_fd") == errno.EBADF
        if not fixture_fd_closed:
            f.append(f"Fixture descriptor leaked or unchecked in workload: probe_res={probe_res!r}")
        sentinels_closed = probe_res is not None and all(probe_res.get(str(fd)) == errno.EBADF for fd in sentinels)
        _earn_anchor(ctx, assertions, ":2034:1", rc == 0 and fd_ok and probe_res is not None and fixture_fd_closed, f, f"Lowered-rlimit sentinel launch failed: rc={rc}, fd_ev={fd_ev!r}, probe={probe_res!r}, stderr={err!r}")
        _earn_anchor(ctx, assertions, ":2038:1", done_ev is not None and done_ev.values.get("outcome") == "completed", f, f"Expected completed outcome, got {done_ev!r}")
        _earn_anchor(ctx, assertions, ":2039:1", rc == 0 and done_ev is not None and done_ev.values.get("exit_code") == 0, f, f"Expected exit_code=0, got rc={rc}")
        _earn_anchor(ctx, assertions, ":2041:1", sentinels_closed, f, f"Sentinel FD(s) {sentinels!r} survived lowered RLIMIT_NOFILE: {probe_res!r}")
        return f, {
            "sentinels": sentinels,
            "probe_res": probe_res,
            "fixture_fd_closed": fixture_fd_closed,
            "strategy": fd_ev.values.get("strategy") if fd_ev else None,
            "stderr": err,
        }

    if (
        case_id == "HeadlessExecTests.test_fd_isolation_fallback_closes_sentinel_above_lowered_limit_or_fails_closed"
        and variant_key == "linux_close_range_and_enosys"
    ):
        f = []
        done_ev = _check_terminal_done(events, 0, "completed", f)
        ce_evs = [e for e in events if e.point == "_close_extra_fds"]
        ce_ev = ce_evs[-1] if ce_evs else None
        order_ok = ce_ev is not None and done_ev is not None and (ce_ev.seq < done_ev.seq)
        probe_res = None
        out_lines = [ln for ln in out.splitlines() if ln.strip()]
        if out_lines:
            try:
                parsed = json.loads(out_lines[-1])
                if isinstance(parsed, dict):
                    probe_res = parsed
            except json.JSONDecodeError as exc:
                f.append(f"Invalid workload probe JSON stdout: {exc}; stdout={out!r}")
        fixture_fd_closed = probe_res is not None and probe_res.get("fixture_fd") == errno.EBADF
        if not fixture_fd_closed:
            f.append(f"Fixture descriptor leaked or unchecked in workload: probe_res={probe_res!r}")
        expected_ranges = [[3, 3, 0], [5, 6, 0], [8, 10, 0], [12, 0xFFFFFFFF, 0]]
        recorded_ranges = ce_ev.values.get("recorded_ranges") if ce_ev is not None else None
        ranges_ok = (
            order_ok
            and rc == 0
            and fixture_fd_closed
            and ce_ev is not None
            and ce_ev.values.get("keep_fds") == [4, 7, 11]
            and ce_ev.values.get("ok_pass") is True
            and recorded_ranges == expected_ranges
        )
        enosys_ok = (
            order_ok
            and ce_ev is not None
            and ce_ev.values.get("enosys_failed_closed") is True
            and ce_ev.values.get("enosys_errno") == errno.EMFILE
            and ce_ev.values.get("enosys_stop_count") == 1
        )
        _earn_anchor(ctx, assertions, ":2057:1", ranges_ok, f, f"Expected close_range gaps {expected_ranges!r}, got {ce_ev.values if ce_ev else None!r}, rc={rc}")
        _earn_anchor(ctx, assertions, ":2071:1", enosys_ok, f, f"Expected ENOSYS fail-closed (EMFILE on first gap), got {ce_ev.values if ce_ev else None!r}")
        return f, {
            "recorded_ranges": recorded_ranges,
            "enosys_failed_closed": ce_ev.values.get("enosys_failed_closed") if ce_ev else None,
            "enosys_errno": ce_ev.values.get("enosys_errno") if ce_ev else None,
            "enosys_stop_count": ce_ev.values.get("enosys_stop_count") if ce_ev else None,
            "fixture_fd_closed": fixture_fd_closed,
            "stderr": err,
        }

    if (
        case_id == "HeadlessExecTests.test_fd_isolation_fallback_closes_sentinel_above_lowered_limit_or_fails_closed"
        and variant_key == "unverifiable_fd_coverage_refuses_launch"
    ):
        f = []
        marker: Path = ctx["marker"]
        lease_dir: Path = ctx["lease_dir"]
        done_ev = _check_terminal_done(events, 127, "spawn_error", f)
        ce_evs = [e for e in events if e.point == "_close_extra_fds"]
        ce_ev = ce_evs[-1] if ce_evs else None
        witness_ok = (
            ce_ev is not None
            and ce_ev.values.get("refused_before_exec") is True
            and ce_ev.values.get("errno") == errno.EMFILE
            and done_ev is not None
            and ce_ev.seq < done_ev.seq
        )
        marker_exists = marker.exists()
        active_leases = sorted(p.name for p in lease_dir.glob("*.lease.json")) if lease_dir.is_dir() else []
        exact_err_fragment = f"error={_EXACT_FD_ISOLATION_ERR}"
        err_has_exact = exact_err_fragment in err and "FD isolation" in err
        _earn_anchor(ctx, assertions, ":2090:1", witness_ok and elapsed <= 5.0, f, f"Expected real failed-call _close_extra_fds(refused_before_exec=True, errno=EMFILE) before done within 5s, got ce_ev={ce_ev!r}, elapsed={elapsed:.4f}s")
        _earn_anchor(ctx, assertions, ":2092:1", done_ev is not None and done_ev.values.get("outcome") == "spawn_error" and "outcome=spawn_error" in err, f, f"Expected spawn_error outcome in done and stderr, got done={done_ev!r}, stderr={err!r}")
        _earn_anchor(ctx, assertions, ":2093:1", rc == 127 and done_ev is not None and done_ev.values.get("exit_code") == 127 and "exit_code=127" in err, f, f"Expected exit_code=127 in rc, done, and stderr, got rc={rc}, stderr={err!r}")
        _earn_anchor(ctx, assertions, ":2094:1", err_has_exact, f, f"Actual CLI stderr missing exact FD isolation diagnostic {exact_err_fragment!r}: stderr={err!r}")
        _earn_anchor(ctx, assertions, ":2095:1", not marker_exists, f, f"Workload ran when full FD coverage was unavailable: {marker}")
        _earn_anchor(ctx, assertions, ":2097:1", active_leases == [], f, f"Unexpected published leases after refused launch: {active_leases}")
        return f, {
            "refused_before_exec": ce_ev.values.get("refused_before_exec") if ce_ev else None,
            "errno": ce_ev.values.get("errno") if ce_ev else None,
            "marker_exists": marker_exists,
            "active_leases": active_leases,
            "stderr": err,
        }

    if (
        case_id == "HeadlessExecTests.test_linux_pdeathsig_disabled_when_lease_dir_configured"
        and variant_key in (
            "pdeathsig_with_lease_disabled",
            "pdeathsig_without_lease_enabled",
            "pdeathsig_no_parent_watch_disabled",
        )
    ):
        f = []
        expect_called: bool = ctx["expect_called"]
        lease_dir_opt: Path | None = ctx.get("lease_dir")
        done_ev = _check_terminal_done(events, 0, "completed", f)
        pd_evs = [e for e in events if e.point == "_set_linux_pdeathsig"]
        pd_ev = pd_evs[-1] if pd_evs else None
        invoked_evs = [e for e in events if e.point == "_set_linux_pdeathsig_invoked"]
        order_ok = pd_ev is not None and done_ev is not None and (pd_ev.seq < done_ev.seq)
        actual_called = pd_ev.values.get("called") if pd_ev is not None else None
        if not order_ok:
            f.append(f"Expected _set_linux_pdeathsig before done, got pd_ev={pd_ev!r}, done={done_ev!r}")
        if not expect_called and invoked_evs:
            f.append(f"Forbidden _set_linux_pdeathsig_invoked observed on disabled key: {invoked_evs!r}")
        probe_res = None
        out_lines = [ln for ln in out.splitlines() if ln.strip()]
        if out_lines:
            try:
                parsed = json.loads(out_lines[-1])
                if isinstance(parsed, dict):
                    probe_res = parsed
            except json.JSONDecodeError as exc:
                f.append(f"Invalid workload probe JSON stdout: {exc}; stdout={out!r}")
        fixture_fd_closed = probe_res is not None and probe_res.get("fixture_fd") == errno.EBADF
        if not fixture_fd_closed:
            f.append(f"Fixture descriptor leaked or unchecked in workload: probe_res={probe_res!r}")
        remaining_leases = (
            sorted(p.name for p in lease_dir_opt.glob("*.lease.json"))
            if (lease_dir_opt is not None and lease_dir_opt.is_dir())
            else []
        )
        if remaining_leases:
            f.append(f"Unexpected stale lease left after completed run: {remaining_leases}")

        _earn_anchor(ctx, assertions, ":2104:1", pd_ev is not None and isinstance(actual_called, bool) and order_ok, f, f"Missing boolean child-boundary _set_linux_pdeathsig observation: {pd_ev!r}")
        if variant_key == "pdeathsig_with_lease_disabled":
            _earn_anchor(ctx, assertions, ":2106:1", actual_called is False and not invoked_evs, f, f"Expected called=False with lease_dir configured, got called={actual_called!r}")
            _earn_anchor(ctx, assertions, ":2136:1", rc == 0 and fixture_fd_closed and not remaining_leases, f, f"Expected rc=0 with isolated fixture FD and clean lease dir, got rc={rc}, stderr={err!r}")
            _earn_anchor(ctx, assertions, ":2138:1", done_ev is not None and (done_ev.values.get("outcome"), done_ev.values.get("exit_code"), actual_called) == ("completed", 0, False), f, f"Expected completed/0/called=False, got done={done_ev!r}, called={actual_called!r}")
            return f, {
                "called": actual_called,
                "fixture_fd_closed": fixture_fd_closed,
                "remaining_leases": remaining_leases,
                "stderr": err,
            }
        if variant_key == "pdeathsig_without_lease_enabled":
            _earn_anchor(ctx, assertions, ":2107:1", actual_called is True, f, f"Expected called=True without lease_dir, got called={actual_called!r}")
            _earn_anchor(ctx, assertions, ":2136:1", rc == 0 and fixture_fd_closed, f, f"Expected rc=0 with isolated fixture FD, got rc={rc}, stderr={err!r}")
            _earn_anchor(ctx, assertions, ":2139:1", done_ev is not None and (done_ev.values.get("outcome"), done_ev.values.get("exit_code"), actual_called) == ("completed", 0, True), f, f"Expected completed/0/called=True, got done={done_ev!r}, called={actual_called!r}")
            return f, {
                "called": actual_called,
                "fixture_fd_closed": fixture_fd_closed,
                "stderr": err,
            }

        # pdeathsig_no_parent_watch_disabled + fourth predicate combination (watch_parent=False, has_lease=True)
        sub_res: dict[str, Any] = ctx.get("row18_fourth_subcheck", {})
        sub_events: list[fixtures.FixtureEvent] = list(sub_res.get("events", ()))
        sub_rc = sub_res.get("returncode")
        sub_pid = sub_res.get("pid")
        sub_done = _check_terminal_done(sub_events, 0, "completed", f)
        sub_pd_evs = [e for e in sub_events if e.point == "_set_linux_pdeathsig"]
        sub_pd_ev = sub_pd_evs[-1] if sub_pd_evs else None
        sub_invoked_evs = [e for e in sub_events if e.point == "_set_linux_pdeathsig_invoked"]
        sub_called = sub_pd_ev.values.get("called") if sub_pd_ev is not None else None
        sub_probe_res = None
        sub_out_lines = [ln for ln in str(sub_res.get("stdout", "")).splitlines() if ln.strip()]
        if sub_out_lines:
            try:
                parsed = json.loads(sub_out_lines[-1])
                if isinstance(parsed, dict):
                    sub_probe_res = parsed
            except json.JSONDecodeError:
                pass
        sub_fixture_closed = sub_probe_res is not None and sub_probe_res.get("fixture_fd") == errno.EBADF
        sub_lease_dir: Path = ctx["subcheck_lease_dir"]
        sub_remaining = sorted(p.name for p in sub_lease_dir.glob("*.lease.json")) if sub_lease_dir.is_dir() else []
        sub_ok = (
            isinstance(sub_pid, int)
            and sub_pid > 0
            and sub_pid != ctx.get("sut_pid")
            and sub_rc == 0
            and sub_done is not None
            and sub_pd_ev is not None
            and sub_pd_ev.seq < sub_done.seq
            and sub_called is False
            and not sub_invoked_evs
            and sub_fixture_closed
            and not sub_remaining
        )
        _earn_anchor(ctx, assertions, ":2108:1", actual_called is False and not invoked_evs, f, f"Expected called=False with --no-parent-watch and no lease, got called={actual_called!r}")
        _earn_anchor(ctx, assertions, ":2109:1", sub_ok, f, f"Fourth predicate subcheck (watch_parent=False, has_lease=True) failed: rc={sub_rc}, called={sub_called!r}, invoked={sub_invoked_evs!r}, fixture_closed={sub_fixture_closed}, remaining_leases={sub_remaining}")
        _earn_anchor(ctx, assertions, ":2136:1", rc == 0 and fixture_fd_closed and sub_rc == 0 and sub_fixture_closed, f, f"Expected rc=0 and closed fixture FD on both launches, got rc={rc}, sub_rc={sub_rc}")
        _earn_anchor(ctx, assertions, ":2140:1", done_ev is not None and (done_ev.values.get("outcome"), done_ev.values.get("exit_code"), actual_called) == ("completed", 0, False), f, f"Expected completed/0/called=False, got done={done_ev!r}, called={actual_called!r}")
        return f, {
            "called": actual_called,
            "fixture_fd_closed": fixture_fd_closed,
            "fourth_combination_subcheck": {
                "pid": sub_pid,
                "returncode": sub_rc,
                "called": sub_called,
                "invoked_count": len(sub_invoked_evs),
                "fixture_fd_closed": sub_fixture_closed,
                "remaining_leases": sub_remaining,
                "events": [{"seq": e.seq, "point": e.point, "values": e.values} for e in sub_events],
            },
            "stderr": err,
        }

    if (
        case_id == "HeadlessExecTests.test_cli_success_waits_for_delayed_speculative_disposal"
        and variant_key in ("native", "selector")
    ):
        f = []
        base_dir: Path = ctx["base_dir"]
        receipt_path: Path = ctx["receipt"]
        done_ev = _check_terminal_done(events, 0, "completed", f)
        unlink_evs = [e for e in events if e.point == "unlink-entered"]
        unlink_ev = unlink_evs[-1] if unlink_evs else None
        if unlink_ev is None:
            f.append("Missing unlink-entered event")
        elif done_ev is not None and not (unlink_ev.seq < done_ev.seq):
            f.append(f"Expected unlink-entered before done: unlink={unlink_ev.seq}, done={done_ev.seq}")
        observed_tree = (base_dir / "observed-tree").is_file()
        leftover_dirs = sorted(p.name for p in base_dir.glob("headless-forensics-*"))
        has_stdout_witness = "disposed speculative evidence" in out
        receipt_data: Any = None
        if receipt_path.is_file():
            try:
                receipt_data = json.loads(receipt_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                f.append(f"Failed to parse receipt JSON {receipt_path}: {exc}")
        else:
            f.append(f"Expected receipt file at {receipt_path}")
        receipt_outcome = receipt_data.get("outcome") if isinstance(receipt_data, dict) else None

        _earn_anchor(ctx, assertions, ":434:1", rc == 0 and elapsed <= 4.0, f, f"Expected rc=0 within 4s, got rc={rc}, elapsed={elapsed:.4f}s, stderr={err!r}")
        _earn_anchor(ctx, assertions, ":435:1", observed_tree, f, "Workload did not create observed-tree marker")
        _earn_anchor(ctx, assertions, ":436:1", not leftover_dirs, f, f"Speculative forensic dir(s) left behind: {leftover_dirs}")
        _earn_anchor(ctx, assertions, ":437:1", has_stdout_witness, f, f"Missing post-unlink stdout witness 'disposed speculative evidence': stdout={out!r}")
        _earn_anchor(ctx, assertions, ":438:1", receipt_outcome == "completed", f, f"Expected receipt outcome='completed', got {receipt_outcome!r}")
        return f, {
            "observed_tree": observed_tree,
            "leftover_dirs": leftover_dirs,
            "stdout_witness": has_stdout_witness,
            "receipt_outcome": receipt_outcome,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_normal_eof_reaps_without_signalling_zombie_and_retains_valid_tree"
        and variant_key == "normal_eof_reaps_without_signalling_zombie_and_retains_valid_tree"
    ):
        f = []
        done_ev, forensics = _check_fp_done(events, f)
        helper_ev = next((e for e in events if e.point == "probe_helper"), None)
        killpg_evs = [e for e in events if e.point == "os.killpg"]
        receive_ms = done_ev.values.get("receive_ms") if done_ev else None
        coord_joined = bool(done_ev.values.get("coordinator_joined")) if done_ev else False
        helper_rc = helper_ev.values.get("helper_rc") if helper_ev else None
        stdin_closed = helper_ev.values.get("stdin_closed") if helper_ev else None
        stdout_closed = helper_ev.values.get("stdout_closed") if helper_ev else None
        killpg_called = helper_ev.values.get("killpg_called") if helper_ev else None
        tree_path_str = forensics.get("tree_path")
        tree_json: Any = None
        if isinstance(tree_path_str, str) and Path(tree_path_str).is_file():
            try:
                tree_json = json.loads(Path(tree_path_str).read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                f.append(f"Failed to read retained tree_path {tree_path_str}: {exc}")

        _earn_anchor(ctx, assertions, ":2222:1", isinstance(receive_ms, int) and receive_ms <= 2000, f, f"Receive did not finish within 2s: receive_ms={receive_ms!r}")
        _earn_anchor(ctx, assertions, "finish_probe:2198:1", coord_joined, f, "Probe coordinator did not settle within 1s")
        _earn_anchor(ctx, assertions, ":2224:1", killpg_called is False and not killpg_evs, f, f"Unexpected killpg on normal EOF: killpg_called={killpg_called!r}, events={killpg_evs!r}")
        _earn_anchor(ctx, assertions, ":2226:1", helper_rc == 0 and not isinstance(helper_rc, bool), f, f"Expected helper_rc=0, got {helper_rc!r}")
        _earn_anchor(ctx, assertions, ":2227:1", stdin_closed is True, f, f"Expected stdin_closed=True, got {stdin_closed!r}")
        _earn_anchor(ctx, assertions, ":2228:1", stdout_closed is True, f, f"Expected stdout_closed=True, got {stdout_closed!r}")
        _earn_anchor(ctx, assertions, ":2229:1", forensics.get("status") == "partial", f, f"Expected status='partial', got {forensics.get('status')!r}")
        _earn_anchor(ctx, assertions, ":2230:1", forensics.get("reason") == "sample_unavailable", f, f"Expected reason='sample_unavailable', got {forensics.get('reason')!r}")
        _earn_anchor(ctx, assertions, ":2231:1", tree_json == {"members": []}, f, f"Expected retained tree.json == {{'members': []}}, got {tree_json!r} (path={tree_path_str!r})")
        return f, {
            "forensics": forensics,
            "helper_rc": helper_rc,
            "killpg_called": killpg_called,
            "tree_json": tree_json,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_worker_exit_and_invalid_tail_keep_only_acknowledged_evidence"
        and variant_key in ("nonzero", "truncated", "invalid")
    ):
        f = []
        base_dir: Path = ctx["base_dir"]
        expected_reason: str = ctx["expected_reason"]
        expect_tree: bool = ctx["expect_tree"]
        done_ev, forensics = _check_fp_done(events, f)
        helper_ev = next((e for e in events if e.point == "probe_helper"), None)
        receive_ms = done_ev.values.get("receive_ms") if done_ev else None
        coord_joined = bool(done_ev.values.get("coordinator_joined")) if done_ev else False
        helper_rc = helper_ev.values.get("helper_rc") if helper_ev else None
        stdin_closed = helper_ev.values.get("stdin_closed") if helper_ev else None
        stdout_closed = helper_ev.values.get("stdout_closed") if helper_ev else None
        has_tree = "tree_path" in forensics
        tree_ok = not expect_tree
        if expect_tree and isinstance(forensics.get("tree_path"), str):
            tp = Path(forensics["tree_path"])
            if tp.is_file():
                try:
                    tree_ok = json.loads(tp.read_text(encoding="utf-8")) == {"members": []}
                except (OSError, json.JSONDecodeError):
                    tree_ok = False
        elif not expect_tree:
            tree_ok = not has_tree and list(base_dir.iterdir()) == []

        _earn_anchor(ctx, assertions, ":2245:1", isinstance(receive_ms, int) and receive_ms <= 2000, f, f"Receive exceeded 2s: receive_ms={receive_ms!r}")
        _earn_anchor(ctx, assertions, "finish_probe:2198:1", coord_joined, f, "Probe coordinator did not settle within 1s")
        _earn_anchor(ctx, assertions, ":2247:1", forensics.get("reason") == expected_reason, f, f"Expected reason={expected_reason!r}, got {forensics.get('reason')!r}")
        _earn_anchor(ctx, assertions, ":2248:1", has_tree == expect_tree and tree_ok, f, f"Tree expectation mismatch: expect_tree={expect_tree}, has_tree={has_tree}, tree_ok={tree_ok}, forensics={forensics!r}")
        _earn_anchor(ctx, assertions, ":2249:1", "stack_path" not in forensics, f, f"Unexpected stack_path in forensics: {forensics!r}")
        _earn_anchor(ctx, assertions, ":2251:1", isinstance(helper_rc, int) and not isinstance(helper_rc, bool), f, f"Expected non-null helper_rc, got {helper_rc!r}")
        _earn_anchor(ctx, assertions, ":2252:1", stdin_closed is True, f, f"Expected stdin_closed=True, got {stdin_closed!r}")
        _earn_anchor(ctx, assertions, ":2253:1", stdout_closed is True, f, f"Expected stdout_closed=True, got {stdout_closed!r}")
        return f, {
            "forensics": forensics,
            "helper_rc": helper_rc,
            "expected_reason": expected_reason,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_split_status_frame_is_not_accepted_until_complete"
        and variant_key == "split_status_frame_is_not_accepted_until_complete"
    ):
        f = []
        _done_ev, forensics = _check_fp_done(events, f)
        feed_ev = next((e for e in events if e.point == "_ProbeProtocol.feed"), None)
        p1 = feed_ev.values.get("prepared_after_part1") if feed_ev else None
        p2 = feed_ev.values.get("prepared_after_part2") if feed_ev else None
        pending_len = feed_ev.values.get("pending_len") if feed_ev else None

        _earn_anchor(ctx, assertions, ":2258:1", p1 == {}, f, f"Expected prepared_after_part1 == {{}}, got {p1!r}")
        _earn_anchor(ctx, assertions, ":2260:1", p2 == {"tree.json": [1, 2, 3]}, f, f"Expected prepared_after_part2 == {{'tree.json': [1, 2, 3]}}, got {p2!r}")
        _earn_anchor(ctx, assertions, ":2261:1", pending_len == 0 and not isinstance(pending_len, bool), f, f"Expected pending_len == 0, got {pending_len!r}")
        return f, {
            "prepared_after_part1": p1,
            "prepared_after_part2": p2,
            "pending_len": pending_len,
            "forensics": forensics,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_eof_from_live_helper_closes_lifeline_even_if_group_signal_fails"
        and variant_key in ("eperm_denied", "esrch_gone")
    ):
        f = []
        done_ev, forensics = _check_fp_done(events, f)
        k_ev = next((e for e in events if e.point == "os.killpg"), None)
        receive_ms = done_ev.values.get("receive_ms") if done_ev else None
        coord_joined = bool(done_ev.values.get("coordinator_joined")) if done_ev else False
        helper_pid = k_ev.values.get("helper_pid") if k_ev else None
        killpg_calls = k_ev.values.get("killpg_calls") if k_ev else None
        order = k_ev.values.get("order") if k_ev else None
        helper_rc = k_ev.values.get("helper_rc") if k_ev else None
        stdin_closed = k_ev.values.get("stdin_closed") if k_ev else None
        stdout_closed = k_ev.values.get("stdout_closed") if k_ev else None
        expected_calls = [[helper_pid, int(signal.SIGKILL)]] if isinstance(helper_pid, int) else None

        _earn_anchor(ctx, assertions, ":2272:1", isinstance(receive_ms, int) and receive_ms <= 2000, f, f"Receive exceeded 2s: receive_ms={receive_ms!r}")
        _earn_anchor(ctx, assertions, "finish_probe:2198:1", coord_joined, f, "Probe coordinator did not settle within 1s")
        _earn_anchor(ctx, assertions, ":2275:1", killpg_calls == expected_calls and order == ["killpg", "disconnect", "reap"], f, f"Expected killpg_calls={expected_calls!r} in order ['killpg','disconnect','reap'], got calls={killpg_calls!r}, order={order!r}")
        _earn_anchor(ctx, assertions, ":2276:1", helper_rc == 0 and not isinstance(helper_rc, bool), f, f"Expected helper_rc=0, got {helper_rc!r}")
        _earn_anchor(ctx, assertions, ":2277:1", stdin_closed is True, f, f"Expected stdin_closed=True, got {stdin_closed!r}")
        _earn_anchor(ctx, assertions, ":2278:1", stdout_closed is True, f, f"Expected stdout_closed=True, got {stdout_closed!r}")
        _earn_anchor(ctx, assertions, ":2279:1", forensics.get("reason") == "probe_protocol_incomplete", f, f"Expected reason='probe_protocol_incomplete', got {forensics.get('reason')!r}")
        return f, {
            "killpg_calls": killpg_calls,
            "order": order,
            "helper_rc": helper_rc,
            "forensics": forensics,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_helper_lifeline_cancels_blocked_sampler_and_descendant_on_live_denial"
        and variant_key == "helper_lifeline_cancels_blocked_sampler_and_descendant_on_live_denial"
    ):
        f = []
        base_dir: Path = ctx["base_dir"]
        done_ev, forensics = _check_fp_done(events, f)
        marker_exists = (base_dir / "nested-pids.json").is_file()
        helper_pid = ctx.get("helper_pid")
        descendants = ctx.get("descendants")
        pgid_checks: dict[int, int | None] = ctx.get("descendant_pgids", {})
        still_alive: list[int] = ctx.get("descendants_still_alive", [])
        helper_rc = done_ev.values.get("helper_rc") if done_ev else None
        killpg_calls = done_ev.values.get("killpg_calls") if done_ev else None
        expected_calls = [[helper_pid, int(signal.SIGKILL)]] if isinstance(helper_pid, int) else None
        all_in_helper_pgid = (
            isinstance(helper_pid, int)
            and isinstance(descendants, list)
            and len(descendants) == 2
            and all(pgid_checks.get(pid) == helper_pid for pid in descendants)
        )

        _earn_anchor(ctx, assertions, ":2305:1", marker_exists, f, "nested-pids.json marker never created")
        _earn_anchor(ctx, assertions, ":2307:1", isinstance(descendants, list) and len(descendants) == 2, f, f"Expected 2 descendants, got {descendants!r}")
        _earn_anchor(ctx, assertions, ":2309:1", all_in_helper_pgid, f, f"Expected both descendants in helper PGID {helper_pid!r}, got {pgid_checks!r}")
        _earn_anchor(ctx, assertions, "finish_probe:2198:1", done_ev is not None, f, "Probe did not settle")
        _earn_anchor(ctx, assertions, ":2313:1", killpg_calls == expected_calls, f, f"Expected 1 denied killpg call {expected_calls!r}, got {killpg_calls!r}")
        _earn_anchor(ctx, assertions, ":2314:1", helper_rc == -int(signal.SIGKILL), f, f"Expected helper_rc=-SIGKILL ({-int(signal.SIGKILL)}), got {helper_rc!r}")
        _earn_anchor(ctx, assertions, ":2315:1", forensics.get("cleanup") == "probe_group_signal_denied", f, f"Expected cleanup='probe_group_signal_denied', got {forensics.get('cleanup')!r}")
        _earn_anchor(ctx, assertions, ":2316:1", "tree_path" not in forensics, f, f"Unexpected tree_path in forensics: {forensics!r}")
        _earn_anchor(ctx, assertions, ":2326:1", not still_alive, f, f"Descendant(s) survived lifeline kill within 1s: {still_alive!r}")
        return f, {
            "helper_pid": helper_pid,
            "descendants": descendants,
            "descendant_pgids": pgid_checks,
            "still_alive": still_alive,
            "helper_rc": helper_rc,
            "killpg_calls": killpg_calls,
            "forensics": forensics,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_helper_gets_only_its_own_directory_not_workload_or_lease_fds"
        and variant_key == "helper_gets_only_its_own_directory_not_workload_or_lease_fds"
    ):
        f = []
        done_ev, forensics = _check_fp_done(events, f)
        helper_ev = next((e for e in events if e.point == "probe_helper"), None)
        receive_ms = done_ev.values.get("receive_ms") if done_ev else None
        coord_joined = bool(done_ev.values.get("coordinator_joined")) if done_ev else False
        sentinel_errno = helper_ev.values.get("sentinel_errno") if helper_ev else None
        fixture_fd_errno = helper_ev.values.get("fixture_fd_errno") if helper_ev else None
        dir_ok = helper_ev.values.get("dir_ok") if helper_ev else None
        helper_rc = helper_ev.values.get("helper_rc") if helper_ev else None
        stdin_closed = helper_ev.values.get("stdin_closed") if helper_ev else None
        stdout_closed = helper_ev.values.get("stdout_closed") if helper_ev else None

        _earn_anchor(ctx, assertions, ":2342:1", isinstance(receive_ms, int) and receive_ms <= 2000, f, f"Receive exceeded 2s: receive_ms={receive_ms!r}")
        _earn_anchor(ctx, assertions, "finish_probe:2198:1", coord_joined, f, "Probe coordinator did not settle within 1s")
        _earn_anchor(ctx, assertions, ":2344:1", forensics.get("reason") == "fds_isolated" and sentinel_errno == errno.EBADF and fixture_fd_errno == errno.EBADF and dir_ok is True, f, f"FD isolation check failed: reason={forensics.get('reason')!r}, sentinel_errno={sentinel_errno!r}, fixture_fd_errno={fixture_fd_errno!r}, dir_ok={dir_ok!r}")
        _earn_anchor(ctx, assertions, ":2345:1", helper_rc == 0 and not isinstance(helper_rc, bool), f, f"Expected helper_rc=0, got {helper_rc!r}")
        _earn_anchor(ctx, assertions, ":2346:1", stdin_closed is True, f, f"Expected stdin_closed=True, got {stdin_closed!r}")
        _earn_anchor(ctx, assertions, ":2347:1", stdout_closed is True, f, f"Expected stdout_closed=True, got {stdout_closed!r}")
        return f, {
            "sentinel_errno": sentinel_errno,
            "fixture_fd_errno": fixture_fd_errno,
            "dir_ok": dir_ok,
            "helper_rc": helper_rc,
            "forensics": forensics,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_selector_setup_failure_reaps_ungated_helper_and_closes_fds"
        and variant_key == "selector_setup_failure_reaps_ungated_helper_and_closes_fds"
    ):
        f = []
        base_dir: Path = ctx["base_dir"]
        done_ev, forensics = _check_fp_done(events, f)
        sel_ev = next((e for e in events if e.point == "selectors.DefaultSelector"), None)
        started_evs = [e for e in events if e.point == "collection_started"]
        receive_ms = done_ev.values.get("receive_ms") if done_ev else None
        coord_joined = bool(done_ev.values.get("coordinator_joined")) if done_ev else False
        helper_rc = sel_ev.values.get("helper_rc") if sel_ev else None
        stdin_closed = sel_ev.values.get("stdin_closed") if sel_ev else None
        stdout_closed = sel_ev.values.get("stdout_closed") if sel_ev else None
        leftover = sorted(p.name for p in base_dir.iterdir())

        _earn_anchor(ctx, assertions, ":2351:1", not started_evs, f, f"Ungated helper started collection: {started_evs!r}")
        _earn_anchor(ctx, assertions, ":2357:1", isinstance(receive_ms, int) and receive_ms <= 2000, f, f"Receive exceeded 2s: receive_ms={receive_ms!r}")
        _earn_anchor(ctx, assertions, "finish_probe:2198:1", coord_joined, f, "Probe coordinator did not settle within 1s")
        _earn_anchor(ctx, assertions, ":2360:1", helper_rc in (0, -int(signal.SIGKILL)) and not isinstance(helper_rc, bool), f, f"Expected helper_rc in (0, -SIGKILL), got {helper_rc!r}")
        _earn_anchor(ctx, assertions, ":2361:1", stdin_closed is True, f, f"Expected stdin_closed=True, got {stdin_closed!r}")
        _earn_anchor(ctx, assertions, ":2362:1", stdout_closed is True, f, f"Expected stdout_closed=True, got {stdout_closed!r}")
        _earn_anchor(ctx, assertions, ":2363:1", forensics.get("reason") == "probe_pipe_or_selector_failed", f, f"Expected reason='probe_pipe_or_selector_failed', got {forensics.get('reason')!r}")
        _earn_anchor(ctx, assertions, ":2364:1", not leftover, f, f"Expected empty base dir, found {leftover!r}")
        return f, {
            "helper_rc": helper_rc,
            "leftover": leftover,
            "forensics": forensics,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_launcher_failure_is_optional_on_the_watchdog"
        and variant_key == "launcher_failure_is_optional_on_the_watchdog"
    ):
        f = []
        done_ev, forensics = _check_fp_done(events, f)
        launch_ev = next((e for e in events if e.point == "_ForensicProbe"), None)
        pgid_ps = done_ev.values.get("pgid_ps") if done_ev else None
        launcher_failed = launch_ev.values.get("launcher_failed") if launch_ev else None
        if rc != 124:
            f.append(f"Watchdog was affected by launcher failure: expected rc=124, got {rc}")

        _earn_anchor(ctx, assertions, ":2372:1", launcher_failed is True and forensics.get("reason") == "probe_launcher_unavailable", f, f"Expected launcher_failed=True and reason='probe_launcher_unavailable', got launcher_failed={launcher_failed!r}, forensics={forensics!r}")
        _earn_anchor(ctx, assertions, ":2373:1", pgid_ps == [], f, f"Expected empty pgid_ps [], got {pgid_ps!r}")
        return f, {
            "launcher_failed": launcher_failed,
            "pgid_ps": pgid_ps,
            "forensics": forensics,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_popen_failure_discards_reserved_directory"
        and variant_key == "popen_failure_discards_reserved_directory"
    ):
        f = []
        base_dir: Path = ctx["base_dir"]
        done_ev, forensics = _check_fp_done(events, f)
        popen_ev = next((e for e in events if e.point == "subprocess.Popen"), None)
        receive_ms = done_ev.values.get("receive_ms") if done_ev else None
        coord_joined = bool(done_ev.values.get("coordinator_joined")) if done_ev else False
        spawn_failed = popen_ev.values.get("spawn_failed") if popen_ev else None
        leftover = sorted(p.name for p in base_dir.iterdir())

        _earn_anchor(ctx, assertions, ":2390:1", spawn_failed is True and isinstance(receive_ms, int) and receive_ms <= 2000, f, f"Spawn failure or receive wait failed: spawn_failed={spawn_failed!r}, receive_ms={receive_ms!r}")
        _earn_anchor(ctx, assertions, "finish_probe:2198:1", coord_joined, f, "Probe coordinator did not settle within 1s")
        _earn_anchor(ctx, assertions, ":2392:1", forensics.get("reason") == "probe_launch_or_io_failed", f, f"Expected reason='probe_launch_or_io_failed', got {forensics.get('reason')!r}")
        _earn_anchor(ctx, assertions, ":2393:1", not leftover, f, f"Reserved directory not discarded: {leftover!r}")
        return f, {
            "spawn_failed": spawn_failed,
            "leftover": leftover,
            "forensics": forensics,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_ready_pipe_is_not_read_past_probe_deadline"
        and variant_key == "ready_pipe_is_not_read_past_probe_deadline"
    ):
        f = []
        _done_ev, forensics = _check_fp_done(events, f)
        read_ev = next((e for e in events if e.point == "os.read"), None)
        read_calls = read_ev.values.get("read_calls") if read_ev else None
        in_loop_reads = read_ev.values.get("in_loop_reads") if read_ev else None
        post_cancel_reads = read_ev.values.get("post_cancel_reads") if read_ev else None
        reap_cancel_called = read_ev.values.get("reap_cancel_called") if read_ev else None
        ev_reason = read_ev.values.get("reason") if read_ev else None
        only_one_recovery_64k = (
            isinstance(read_calls, list)
            and len(read_calls) == 1
            and isinstance(read_calls[0], list)
            and len(read_calls[0]) == 2
            and read_calls[0][1] == 65536
            and in_loop_reads == 0
            and post_cancel_reads == 1
        )

        _earn_anchor(ctx, assertions, ":2411:1", ev_reason == "probe_budget_elapsed" and forensics.get("reason") == "probe_budget_elapsed", f, f"Expected probe_budget_elapsed, got ev_reason={ev_reason!r}, forensics={forensics!r}")
        _earn_anchor(ctx, assertions, ":2412:1", reap_cancel_called is True, f, f"Expected reap_cancel_called=True, got {reap_cancel_called!r}")
        _earn_anchor(ctx, assertions, ":2413:1", only_one_recovery_64k, f, f"Expected single 65536B post-cancel recovery read with 0 in-loop reads, got calls={read_calls!r}, in_loop={in_loop_reads!r}, post={post_cancel_reads!r}")
        return f, {
            "read_calls": read_calls,
            "in_loop_reads": in_loop_reads,
            "post_cancel_reads": post_cancel_reads,
            "reap_cancel_called": reap_cancel_called,
            "forensics": forensics,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_late_spawn_after_result_cannot_open_collection_gate"
        and variant_key == "late_spawn_after_result_cannot_open_collection_gate"
    ):
        f = []
        base_dir: Path = ctx["base_dir"]
        done_ev, forensics = _check_fp_done(events, f)
        popen_ev = ctx.get("event:subprocess.Popen")
        pend_ev = ctx.get("event:settlement_pending")
        wrapper_forensics = done_ev.values.get("wrapper_forensics") if done_ev else None
        coord_joined = bool(done_ev.values.get("coordinator_joined")) if done_ev else False
        helper_rc = done_ev.values.get("helper_rc") if done_ev else None
        leftover = sorted(p.name for p in base_dir.iterdir())
        pre_reason = pend_ev.values.get("reason") if pend_ev else None
        pre_elapsed = pend_ev.values.get("elapsed_ms") if pend_ev else None
        wrapper_ok = (
            isinstance(wrapper_forensics, dict)
            and wrapper_forensics.get("reason") == "discarded_probe"
            and wrapper_forensics.get("cleanup") == "cleanup_pending"
            and "cleanup=cleanup_pending" in err
        )
        if not wrapper_ok:
            f.append(f"Wrapper output check failed: wrapper_forensics={wrapper_forensics!r}, stderr={err!r}")

        _earn_anchor(ctx, assertions, ":2438:1", popen_ev is not None and popen_ev.values.get("entered") is True, f, f"Spawn barrier not entered: {popen_ev!r}")
        _earn_anchor(ctx, assertions, ":2442:1", pre_reason == "probe_settlement_pending" and forensics.get("reason") == "probe_settlement_pending", f, f"Expected probe_settlement_pending before release & in done.forensics, got pre={pre_reason!r}, done={forensics.get('reason')!r}")
        _earn_anchor(ctx, assertions, ":2443:1", isinstance(pre_elapsed, int) and not isinstance(pre_elapsed, bool) and isinstance(forensics.get("elapsed_ms"), int) and forensics.get("elapsed_ms") == pre_elapsed, f, f"Expected preserved integer elapsed_ms, got pre={pre_elapsed!r}, done={forensics.get('elapsed_ms')!r}")
        _earn_anchor(ctx, assertions, ":2447:1", coord_joined, f, "Probe coordinator did not exit within 2s after release")
        _earn_anchor(ctx, assertions, ":2449:1", helper_rc in (0, -int(signal.SIGKILL)) and not isinstance(helper_rc, bool), f, f"Late-spawned helper entered collection or unexpected exit: helper_rc={helper_rc!r}")
        _earn_anchor(ctx, assertions, ":2450:1", not leftover, f, f"Reserved directory leaked after late spawn: {leftover!r}")
        return f, {
            "forensics": forensics,
            "wrapper_forensics": wrapper_forensics,
            "helper_rc": helper_rc,
            "coordinator_joined": coord_joined,
            "leftover": leftover,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_cancel_during_gate_write_revokes_permission_to_collect"
        and variant_key == "cancel_during_gate_write_revokes_permission_to_collect"
    ):
        f = []
        base_dir: Path = ctx["base_dir"]
        done_ev, forensics = _check_fp_done(events, f)
        write_ev = ctx.get("event:os.write")
        stop_ev = ctx.get("event:probe_stopped")
        coord_joined = bool(done_ev.values.get("coordinator_joined")) if done_ev else False
        gate_write_ok = done_ev.values.get("gate_write_ok") if done_ev else None
        gate_write_errno = done_ev.values.get("gate_write_errno") if done_ev else None
        marker_exists = (base_dir / "collection-started").exists() or bool(done_ev.values.get("marker_exists") if done_ev else False)
        leftover = sorted(p.name for p in base_dir.iterdir())

        _earn_anchor(ctx, assertions, ":2464:1", write_ev is not None and stop_ev is not None, f, f"Gate hold or stop confirmation missing: write={write_ev!r}, stop={stop_ev!r}")
        _earn_anchor(ctx, assertions, ":2477:1", write_ev is not None and write_ev.values.get("gate_entered") is True, f, f"Gate write not entered: {write_ev!r}")
        _earn_anchor(ctx, assertions, ":2482:1", coord_joined, f, "Probe coordinator did not join within 2s after release")
        _earn_anchor(ctx, assertions, ":2483:1", not marker_exists and gate_write_ok is False and gate_write_errno == errno.EPIPE, f, f"Stale gate write was not revoked with EPIPE or worker entered collection: marker_exists={marker_exists}, gate_write_ok={gate_write_ok!r}, errno={gate_write_errno!r}")
        _earn_anchor(ctx, assertions, ":2484:1", not leftover, f, f"Expected empty base dir after gate revocation, found {leftover!r}")
        return f, {
            "gate_write_ok": gate_write_ok,
            "gate_write_errno": gate_write_errno,
            "marker_exists": marker_exists,
            "coordinator_joined": coord_joined,
            "leftover": leftover,
            "forensics": forensics,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_truncated_sample_cleans_its_child_before_probe_settlement"
        and variant_key == "truncated_sample_cleans_its_child_before_probe_settlement"
    ):
        f = []
        done_ev, forensics = _check_fp_done(events, f)
        child_ev = next((e for e in events if e.point == "child-pid"), None)
        sampler_child_pid = child_ev.values.get("sampler_child_pid") if child_ev else None
        helper_pgid = child_ev.values.get("helper_pgid") if child_ev else None
        if isinstance(sampler_child_pid, int) and not isinstance(sampler_child_pid, bool) and sampler_child_pid > 0:
            ctx.setdefault("owned_pids", []).append(sampler_child_pid)
        receive_ms = done_ev.values.get("receive_ms") if done_ev else None
        done_alive = done_ev.values.get("helper_pgid_alive") if done_ev else None
        stack_path_str = forensics.get("stack_path")
        stack_size = Path(stack_path_str).stat().st_size if isinstance(stack_path_str, str) and Path(stack_path_str).is_file() else None
        host_pgid_alive = _pgid_is_alive(helper_pgid) if isinstance(helper_pgid, int) else True

        _earn_anchor(ctx, assertions, ":2516:1", isinstance(receive_ms, int) and receive_ms <= 3000 and isinstance(sampler_child_pid, int) and sampler_child_pid > 1, f, f"Truncation sampler receive failed: receive_ms={receive_ms!r}, sampler_child_pid={sampler_child_pid!r}")
        _earn_anchor(ctx, assertions, "finish_probe:2198:1", done_ev is not None, f, "Probe did not settle")
        _earn_anchor(ctx, assertions, ":2521:1", forensics.get("reason") == "stack_truncated", f, f"Expected reason='stack_truncated', got {forensics.get('reason')!r}")
        _earn_anchor(ctx, assertions, ":2522:1", forensics.get("status") == "partial", f, f"Expected status='partial', got {forensics.get('status')!r}")
        _earn_anchor(ctx, assertions, ":2523:1", stack_size is not None and 0 < stack_size <= 256 * 1024, f, f"Expected stack_path size in (0, 262144], got size={stack_size!r}, path={stack_path_str!r}")
        _earn_anchor(ctx, assertions, ":2527:1", done_alive is False and not host_pgid_alive, f, f"Helper group still alive after truncation settlement: done_alive={done_alive!r}, host_alive={host_pgid_alive!r}, pgid={helper_pgid!r}")
        return f, {
            "sampler_child_pid": sampler_child_pid,
            "helper_pgid": helper_pgid,
            "stack_size": stack_size,
            "helper_pgid_alive": done_alive,
            "forensics": forensics,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_cancel_between_mkdir_and_open_removes_owned_run_directory"
        and variant_key == "cancel_between_mkdir_and_open_removes_owned_run_directory"
    ):
        f = []
        base_dir: Path = ctx["base_dir"]
        done_ev, forensics = _check_fp_done(events, f)
        mkdir_ev = ctx.get("event:os.mkdir")
        pend_ev = ctx.get("event:settlement_pending")
        popen_evs = [e for e in events if e.point == "subprocess.Popen"]
        coord_joined = bool(done_ev.values.get("coordinator_joined")) if done_ev else False
        pre_tree = pend_ev.values.get("tree_path_present") if pend_ev else None
        leftover = sorted(p.name for p in base_dir.iterdir())

        _earn_anchor(ctx, assertions, ":2549:1", mkdir_ev is not None and mkdir_ev.values.get("dir_created") is True, f, f"os.mkdir barrier not reached: {mkdir_ev!r}")
        _earn_anchor(ctx, assertions, ":2552:1", pre_tree is False and "tree_path" not in forensics, f, f"Unexpected tree_path on cancel between mkdir and open: pre_tree={pre_tree!r}, forensics={forensics!r}")
        _earn_anchor(ctx, assertions, ":2556:1", not popen_evs, f, f"Helper launch unexpectedly invoked: {popen_evs!r}")
        _earn_anchor(ctx, assertions, ":2557:1", coord_joined, f, "Probe coordinator did not exit within 2s after release")
        _earn_anchor(ctx, assertions, ":2558:1", not leftover, f, f"Owned run directory leaked after cancel between mkdir and open: {leftover!r}")
        return f, {
            "coordinator_joined": coord_joined,
            "leftover": leftover,
            "forensics": forensics,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_stalled_disposal_cannot_offer_or_keep_late_evidence"
        and variant_key == "stalled_disposal_cannot_offer_or_keep_late_evidence"
    ):
        f = []
        base_dir: Path = ctx["base_dir"]
        done_ev, forensics = _check_fp_done(events, f)
        disp_ev = ctx.get("event:_dispose_forensic_files")
        pend_ev = ctx.get("event:settlement_pending")
        receive_ms = done_ev.values.get("receive_ms") if done_ev else None
        coord_joined = bool(done_ev.values.get("coordinator_joined")) if done_ev else False
        pre_reason = pend_ev.values.get("reason") if pend_ev else None
        pre_tree = pend_ev.values.get("tree_path_present") if pend_ev else None
        leftover = sorted(p.name for p in base_dir.iterdir())

        _earn_anchor(ctx, assertions, ":2577:1", isinstance(receive_ms, int) and receive_ms <= 2000, f, f"Receive exceeded 2s: receive_ms={receive_ms!r}")
        _earn_anchor(ctx, assertions, ":2580:1", disp_ev is not None and disp_ev.values.get("cleanup_started") is True, f, f"Disposal hold not reached: {disp_ev!r}")
        _earn_anchor(ctx, assertions, ":2583:1", pre_reason == "probe_settlement_pending" and forensics.get("reason") == "probe_settlement_pending", f, f"Expected probe_settlement_pending, got pre={pre_reason!r}, done={forensics.get('reason')!r}")
        _earn_anchor(ctx, assertions, ":2584:1", pre_tree is False and "tree_path" not in forensics, f, f"Late tree_path offered on stalled disposal: pre_tree={pre_tree!r}, forensics={forensics!r}")
        _earn_anchor(ctx, assertions, ":2588:1", coord_joined, f, "Probe coordinator did not exit within 2s after release")
        _earn_anchor(ctx, assertions, ":2589:1", not leftover, f, f"Late evidence or run directory retained after abandonment: {leftover!r}")
        return f, {
            "coordinator_joined": coord_joined,
            "leftover": leftover,
            "forensics": forensics,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_failed_initial_fstat_removes_only_the_reserved_empty_directory"
        and variant_key == "failed_initial_fstat_removes_only_the_reserved_empty_directory"
    ):
        f = []
        base_dir: Path = ctx["base_dir"]
        done_ev, forensics = _check_fp_done(events, f)
        fstat_ev = next((e for e in events if e.point == "os.fstat"), None)
        coord_joined = bool(done_ev.values.get("coordinator_joined")) if done_ev else False
        fstat_failed = fstat_ev.values.get("fstat_failed") if fstat_ev else None
        leftover = sorted(p.name for p in base_dir.iterdir())

        _earn_anchor(ctx, assertions, ":2785:1", fstat_failed is True and fstat_ev is not None and fstat_ev.values.get("errno") == errno.EIO, f, f"Initial fstat EIO not observed: {fstat_ev!r}")
        _earn_anchor(ctx, assertions, "finish_probe:2198:1", coord_joined, f, "Probe coordinator did not settle within 1s")
        _earn_anchor(ctx, assertions, ":2787:1", forensics.get("reason") == "evidence_directory_unavailable", f, f"Expected reason='evidence_directory_unavailable', got {forensics.get('reason')!r}")
        _earn_anchor(ctx, assertions, ":2788:1", not leftover, f, f"Reserved empty directory was not removed: {leftover!r}")
        return f, {
            "fstat_failed": fstat_failed,
            "leftover": leftover,
            "forensics": forensics,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_linux_stack_reads_at_most_one_byte_past_limit_and_does_not_elevate"
        and variant_key == "linux_stack_reads_at_most_one_byte_past_limit_and_does_not_elevate"
    ):
        f = []
        _done_ev, forensics = _check_fp_done(events, f)
        sample_ev = next((e for e in events if e.point == "_sample_stack"), None)
        popen_evs = [e for e in events if e.point == "subprocess.Popen"]
        stack_path_opened = sample_ev.values.get("stack_path_opened") if sample_ev else None
        open_mode = sample_ev.values.get("open_mode") if sample_ev else None
        open_count = sample_ev.values.get("open_count") if sample_ev else None
        logical_read_calls = sample_ev.values.get("logical_read_calls") if sample_ev else None
        max_read_arg = sample_ev.values.get("max_read_arg") if sample_ev else None
        chunk_requests = sample_ev.values.get("chunk_requests") if sample_ev else None
        chunk_returned = sample_ev.values.get("chunk_returned") if sample_ev else None
        total_requested = sample_ev.values.get("total_bytes_requested") if sample_ev else None
        total_read = sample_ev.values.get("total_bytes_read") if sample_ev else None
        source_avail = sample_ev.values.get("source_available_bytes") if sample_ev else None
        over_read = sample_ev.values.get("over_read") if sample_ev else None
        output_len = sample_ev.values.get("output_len") if sample_ev else None
        truncated = sample_ev.values.get("truncated") if sample_ev else None

        stack_disk_ok = False
        stack_file_str = forensics.get("stack_path")
        if isinstance(stack_file_str, str) and Path(stack_file_str).is_file():
            st = Path(stack_file_str).stat()
            raw_bytes = Path(stack_file_str).read_bytes()
            stack_disk_ok = (
                st.st_size == 256 * 1024
                and stat.S_IMODE(st.st_mode) == 0o600
                and raw_bytes == b"x" * (256 * 1024)
            )
        chunks_ok = (
            logical_read_calls == 1
            and max_read_arg == 256 * 1024 + 1
            and isinstance(chunk_requests, list)
            and isinstance(chunk_returned, list)
            and len(chunk_requests) == 33
            and chunk_requests == chunk_returned
            and all(isinstance(c, int) and 0 < c <= 8192 for c in chunk_requests)
            and chunk_requests[-1] == 1
            and sum(chunk_requests) == 256 * 1024 + 1
            and total_requested == 256 * 1024 + 1
            and total_read == 256 * 1024 + 1
            and isinstance(source_avail, int)
            and source_avail > 256 * 1024 + 1
            and over_read is False
        )

        _earn_anchor(ctx, assertions, ":2420:1", truncated is True and forensics.get("reason") == "stack_truncated", f, f"Expected truncated=True and reason='stack_truncated', got truncated={truncated!r}, forensics={forensics!r}")
        _earn_anchor(ctx, assertions, ":2421:1", output_len == 256 * 1024 and stack_disk_ok, f, f"Expected 256KiB 0600 'x' stack output, got output_len={output_len!r}, stack_disk_ok={stack_disk_ok}, path={stack_file_str!r}")
        _earn_anchor(ctx, assertions, ":2422:1", stack_path_opened == "/proc/200/stack" and open_mode == "rb" and open_count == 1, f, f"Expected single open('/proc/200/stack', 'rb'), got path={stack_path_opened!r}, mode={open_mode!r}, count={open_count!r}")
        _earn_anchor(ctx, assertions, ":2423:1", chunks_ok, f, f"Bounded Linux reader trace mismatch: logical_calls={logical_read_calls!r}, max_read_arg={max_read_arg!r}, n_chunks={len(chunk_requests) if isinstance(chunk_requests, list) else None}, total_req={total_requested!r}, total_read={total_read!r}, over_read={over_read!r}")
        _earn_anchor(ctx, assertions, ":2424:1", not popen_evs, f, f"Unexpected elevation/Popen observed: {popen_evs!r}")
        return f, {
            "stack_path_opened": stack_path_opened,
            "logical_read_calls": logical_read_calls,
            "max_read_arg": max_read_arg,
            "chunk_count": len(chunk_requests) if isinstance(chunk_requests, list) else None,
            "total_bytes_requested": total_requested,
            "total_bytes_read": total_read,
            "over_read": over_read,
            "output_len": output_len,
            "truncated": truncated,
            "stack_disk_ok": stack_disk_ok,
            "forensics": forensics,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_link_recovery_checks_identity_size_and_directory_at_advertisement"
        and variant_key == "link_recovery_checks_identity_size_and_directory_at_advertisement"
    ):
        f = []
        base_dir: Path = ctx["base_dir"]
        _check_terminal_done(events, 124, "idle_timeout", f)
        pub_ev = next((e for e in events if e.point == "_publish_evidence"), None)
        unlink_injected = pub_ev.values.get("publish_unlink_injected") if pub_ev else None
        unlink_errno = pub_ev.values.get("publish_unlink_errno") if pub_ev else None
        expected_tree_path = pub_ev.values.get("expected_tree_path") if pub_ev else None
        temp_exists = pub_ev.values.get("temp_exists") if pub_ev else None
        same_inode = pub_ev.values.get("same_inode") if pub_ev else None
        tree_mode = pub_ev.values.get("tree_mode") if pub_ev else None
        tree_size = pub_ev.values.get("tree_size") if pub_ev else None
        recovered_tree = pub_ev.values.get("recovered_tree") if pub_ev else None
        after_unlink = pub_ev.values.get("after_unlink") if pub_ev else None
        after_symlink = pub_ev.values.get("after_symlink") if pub_ev else None
        replaced_dir_error = pub_ev.values.get("replaced_dir_error") if pub_ev else None
        replaced_dir_msg = pub_ev.values.get("replaced_dir_message") if pub_ev else ""
        leftover = sorted(p.name for p in base_dir.iterdir())

        _earn_anchor(ctx, assertions, ":2603:1", unlink_injected is True and unlink_errno == errno.ENOSPC and temp_exists is True and same_inode is True and tree_mode == 0o600 and isinstance(tree_size, int) and tree_size > 0, f, f"Temp unlink ENOSPC / hardlink identity check failed: {pub_ev.values if pub_ev else None!r}")
        _earn_anchor(ctx, assertions, ":2606:1", isinstance(expected_tree_path, str) and expected_tree_path.endswith("/tree.json") and recovered_tree == {"tree_path": expected_tree_path}, f, f"Expected recovered_tree == {{'tree_path': {expected_tree_path!r}}}, got {recovered_tree!r}")
        _earn_anchor(ctx, assertions, ":2608:1", after_unlink == {}, f, f"Expected reconcile after unlink == {{}}, got {after_unlink!r}")
        _earn_anchor(ctx, assertions, ":2610:1", after_symlink == {}, f, f"Expected reconcile after symlink == {{}}, got {after_symlink!r}")
        _earn_anchor(ctx, assertions, ":2613:1", replaced_dir_error is True and "identity changed" in str(replaced_dir_msg) and not leftover, f, f"Expected replaced_dir_error=True with identity error and clean base_dir, got err={replaced_dir_error!r}, msg={replaced_dir_msg!r}, leftover={leftover!r}")
        return f, {
            "recovered_tree": recovered_tree,
            "after_unlink": after_unlink,
            "after_symlink": after_symlink,
            "replaced_dir_error": replaced_dir_error,
            "same_inode": same_inode,
            "tree_mode": tree_mode,
            "leftover": leftover,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_idle_probe_invalidates_on_activity_and_respects_one_launch_per_budget"
        and variant_key == "idle_probe_invalidates_on_activity_and_respects_one_launch_per_budget"
    ):
        f = []
        base_dir: Path = ctx["base_dir"]
        _check_terminal_done(events, 0, "completed", f)
        sched_ev = next((e for e in events if e.point == "_Forensics.next_wake"), None)
        wake_0 = sched_ev.values.get("wake_0") if sched_ev else None
        launch_1_window = sched_ev.values.get("launch_1_window") if sched_ev else None
        stop_keep_arg = sched_ev.values.get("stop_keep_arg") if sched_ev else None
        stop_call_count = sched_ev.values.get("stop_call_count") if sched_ev else None
        wake_after_activity = sched_ev.values.get("wake_after_activity") if sched_ev else None
        launch_count_after_1_5 = sched_ev.values.get("launch_count_after_1_5") if sched_ev else None
        launch_2_window = sched_ev.values.get("launch_2_window") if sched_ev else None
        launch_count = sched_ev.values.get("launch_count") if sched_ev else None
        on_activity_results = sched_ev.values.get("on_activity_results") if sched_ev else None
        leftover = sorted(p.name for p in base_dir.iterdir())

        _earn_anchor(ctx, assertions, ":2622:1", wake_0 == 1.0, f, f"Expected wake_0 == 1.0, got {wake_0!r}")
        _earn_anchor(ctx, assertions, ":2624:1", launch_1_window == [1.0, 2.0], f, f"Expected launch_1_window == [1.0, 2.0], got {launch_1_window!r}")
        _earn_anchor(ctx, assertions, ":2626:1", stop_keep_arg is False and stop_call_count == 1 and on_activity_results == [True], f, f"Expected single stop(False) on activity, got keep={stop_keep_arg!r}, count={stop_call_count!r}, on_activity={on_activity_results!r}")
        _earn_anchor(ctx, assertions, ":2627:1", wake_after_activity == 1.5, f, f"Expected wake_after_activity == 1.5, got {wake_after_activity!r}")
        _earn_anchor(ctx, assertions, ":2628:1", launch_count_after_1_5 == 1, f, f"Expected launch_count_after_1_5 == 1, got {launch_count_after_1_5!r}")
        _earn_anchor(ctx, assertions, ":2630:1", launch_2_window == [3.0, 3.5], f, f"Expected launch_2_window == [3.0, 3.5], got {launch_2_window!r}")
        _earn_anchor(ctx, assertions, ":2631:1", launch_count == 2 and not leftover, f, f"Expected launch_count == 2 and empty base_dir, got count={launch_count!r}, leftover={leftover!r}")
        return f, {
            "wake_0": wake_0,
            "launch_1_window": launch_1_window,
            "stop_keep_arg": stop_keep_arg,
            "wake_after_activity": wake_after_activity,
            "launch_2_window": launch_2_window,
            "launch_count": launch_count,
            "leftover": leftover,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_output_does_not_invalidate_a_wall_probe"
        and variant_key == "output_does_not_invalidate_a_wall_probe"
    ):
        f = []
        base_dir: Path = ctx["base_dir"]
        _check_terminal_done(events, 0, "completed", f)
        sched_ev = next((e for e in events if e.point == "_Forensics.next_wake"), None)
        wake_0 = sched_ev.values.get("wake_0") if sched_ev else None
        launch_1_window = sched_ev.values.get("launch_1_window") if sched_ev else None
        launch_count = sched_ev.values.get("launch_count") if sched_ev else None
        stop_called_on_activity = sched_ev.values.get("stop_called_on_activity") if sched_ev else None
        stop_keep_on_wall = sched_ev.values.get("stop_keep_on_wall_timeout") if sched_ev else None
        stop_call_count = sched_ev.values.get("stop_call_count") if sched_ev else None
        on_activity_results = sched_ev.values.get("on_activity_results") if sched_ev else None
        leftover = sorted(p.name for p in base_dir.iterdir())

        _earn_anchor(ctx, assertions, ":2637:1", wake_0 == 1.0 and launch_1_window == [1.0, 2.0] and launch_count == 1, f, f"Expected wake_0=1.0 and single wall launch [1.0, 2.0], got wake={wake_0!r}, win={launch_1_window!r}, count={launch_count!r}")
        _earn_anchor(ctx, assertions, ":2640:1", stop_called_on_activity is False and on_activity_results == [False], f, f"Activity unexpectedly invalidated wall probe: stop_called={stop_called_on_activity!r}, on_activity={on_activity_results!r}")
        _earn_anchor(ctx, assertions, ":2642:1", stop_keep_on_wall is True and stop_call_count == 1 and not leftover, f, f"Expected single stop(True) on wall_timeout and clean base_dir, got keep={stop_keep_on_wall!r}, count={stop_call_count!r}, leftover={leftover!r}")
        return f, {
            "wake_0": wake_0,
            "stop_called_on_activity": stop_called_on_activity,
            "stop_keep_on_wall_timeout": stop_keep_on_wall,
            "leftover": leftover,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_recycled_leader_is_rejected_before_census"
        and variant_key == "recycled_leader_is_rejected_before_census"
    ):
        f = []
        base_dir: Path = ctx["base_dir"]
        _done_ev, forensics = _check_fp_done(events, f)
        id_ev = next((e for e in events if e.point == "_process_identity"), None)
        census_evs = [e for e in events if e.point == "_forensic_census"]
        ev_reason = id_ev.values.get("reason") if id_ev else None
        collect_result = id_ev.values.get("collect_result") if id_ev else None
        dir_empty = id_ev.values.get("dir_empty") if id_ev else None
        leftover = sorted(p.name for p in base_dir.iterdir())

        _earn_anchor(ctx, assertions, ":2675:1", not census_evs, f, f"Unexpected census after recycled leader: {census_evs!r}")
        _earn_anchor(ctx, assertions, ":2676:1", collect_result == {"reason": "leader_identity_unverified"} and ev_reason == "leader_identity_unverified" and forensics.get("reason") == "leader_identity_unverified" and "tree_path" not in forensics and "stack_path" not in forensics, f, f"Expected only leader_identity_unverified, got collect={collect_result!r}, ev={ev_reason!r}, forensics={forensics!r}")
        _earn_anchor(ctx, assertions, ":2677:1", dir_empty is True and not leftover, f, f"Expected empty run/base dir, got dir_empty={dir_empty!r}, leftover={leftover!r}")
        return f, {
            "collect_result": collect_result,
            "dir_empty": dir_empty,
            "leftover": leftover,
            "forensics": forensics,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_recycled_target_is_rejected_before_sampling"
        and variant_key == "recycled_target_is_rejected_before_sampling"
    ):
        f = []
        _done_ev, forensics = _check_fp_done(events, f)
        id_ev = next((e for e in events if e.point == "_process_identity"), None)
        sample_evs = [e for e in events if e.point == "_sample_stack"]
        ev_reason = id_ev.values.get("reason") if id_ev else None
        id_calls = id_ev.values.get("identity_calls") if id_ev else None
        tree_path_str = forensics.get("tree_path")
        run_entries: set[str] = set()
        tree_mode_ok = False
        if isinstance(tree_path_str, str) and Path(tree_path_str).is_file():
            tp = Path(tree_path_str)
            run_entries = {p.name for p in tp.parent.iterdir()}
            tree_mode_ok = stat.S_IMODE(tp.stat().st_mode) == 0o600

        _earn_anchor(ctx, assertions, ":2688:1", not sample_evs, f, f"Unexpected sample_stack after recycled target: {sample_evs!r}")
        _earn_anchor(ctx, assertions, ":2689:1", ev_reason == "sample_target_unavailable" and forensics.get("reason") == "sample_target_unavailable" and id_calls == 4, f, f"Expected sample_target_unavailable at identity call 4, got ev={ev_reason!r}, calls={id_calls!r}, forensics={forensics!r}")
        _earn_anchor(ctx, assertions, ":2690:1", "stack_path" not in forensics, f, f"Unexpected stack_path in forensics: {forensics!r}")
        _earn_anchor(ctx, assertions, ":2691:1", run_entries == {"tree.json"} and tree_mode_ok, f, f"Expected only 0600 tree.json in run dir, got entries={run_entries!r}, mode_ok={tree_mode_ok}, path={tree_path_str!r}")
        return f, {
            "identity_calls": id_calls,
            "run_entries": sorted(run_entries),
            "forensics": forensics,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_census_cannot_introduce_a_target_without_a_preexisting_birth_token"
        and variant_key == "census_cannot_introduce_a_target_without_a_preexisting_birth_token"
    ):
        f = []
        _done_ev, forensics = _check_fp_done(events, f)
        cen_ev = next((e for e in events if e.point == "_forensic_census"), None)
        sample_evs = [e for e in events if e.point == "_sample_stack"]
        ev_reason = cen_ev.values.get("reason") if cen_ev else None
        tree_path_str = forensics.get("tree_path")
        tree_ok = False
        run_entries: set[str] = set()
        if isinstance(tree_path_str, str) and Path(tree_path_str).is_file():
            tp = Path(tree_path_str)
            run_entries = {p.name for p in tp.parent.iterdir()}
            tree_ok = stat.S_IMODE(tp.stat().st_mode) == 0o600

        _earn_anchor(ctx, assertions, ":2700:1", not sample_evs, f, f"Unexpected sample_stack for member without birth token: {sample_evs!r}")
        _earn_anchor(ctx, assertions, ":2701:1", ev_reason == "sample_target_unavailable" and forensics.get("reason") == "sample_target_unavailable", f, f"Expected sample_target_unavailable, got ev={ev_reason!r}, forensics={forensics!r}")
        _earn_anchor(ctx, assertions, ":2702:1", "tree_path" in forensics and tree_ok, f, f"Expected valid 0600 tree_path, got forensics={forensics!r}")
        _earn_anchor(ctx, assertions, ":2703:1", "stack_path" not in forensics and run_entries == {"tree.json"}, f, f"Unexpected stack_path or extra files: forensics={forensics!r}, entries={run_entries!r}")
        return f, {
            "run_entries": sorted(run_entries),
            "forensics": forensics,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_recycled_target_during_sample_discards_stack_without_erasing_the_tree"
        and variant_key == "recycled_target_during_sample_discards_stack_without_erasing_the_tree"
    ):
        f = []
        _done_ev, forensics = _check_fp_done(events, f)
        samp_ev = next((e for e in events if e.point == "_sample_stack"), None)
        sampled_pid = samp_ev.values.get("sampled_pid") if samp_ev else None
        sample_calls = samp_ev.values.get("sample_calls") if samp_ev else None
        ev_reason = samp_ev.values.get("reason") if samp_ev else None
        tree_path_str = forensics.get("tree_path")
        tree_ok = False
        run_entries: set[str] = set()
        if isinstance(tree_path_str, str) and Path(tree_path_str).is_file():
            tp = Path(tree_path_str)
            run_entries = {p.name for p in tp.parent.iterdir()}
            tree_ok = stat.S_IMODE(tp.stat().st_mode) == 0o600

        _earn_anchor(ctx, assertions, ":2714:1", sampled_pid == 201 and sample_calls == [[201, 12.0]], f, f"Expected single sample call (201, 12.0), got sampled_pid={sampled_pid!r}, calls={sample_calls!r}")
        _earn_anchor(ctx, assertions, ":2715:1", ev_reason == "sample_empty_or_target_changed" and forensics.get("reason") == "sample_empty_or_target_changed", f, f"Expected sample_empty_or_target_changed, got ev={ev_reason!r}, forensics={forensics!r}")
        _earn_anchor(ctx, assertions, ":2716:1", "tree_path" in forensics and tree_ok, f, f"Expected retained 0600 tree_path, got forensics={forensics!r}")
        _earn_anchor(ctx, assertions, ":2717:1", "stack_path" not in forensics and run_entries == {"tree.json"}, f, f"Stack not discarded or extra files retained: forensics={forensics!r}, entries={run_entries!r}")
        return f, {
            "sampled_pid": sampled_pid,
            "sample_calls": sample_calls,
            "run_entries": sorted(run_entries),
            "forensics": forensics,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_census_persists_only_safe_fields_and_excludes_other_groups_and_uids"
        and variant_key == "census_persists_only_safe_fields_and_excludes_other_groups_and_uids"
    ):
        f = []
        base_dir: Path = ctx["base_dir"]
        _check_terminal_done(events, 124, "idle_timeout", f)
        cen_ev = next((e for e in events if e.point == "_forensic_census"), None)
        ps_args = cen_ev.values.get("ps_args") if cen_ev else None
        members = cen_ev.values.get("members") if cen_ev else None
        expected_member = {
            "pid": 200,
            "ppid": 1,
            "pgid": 200,
            "uid": os.geteuid(),
            "start_utc": "2026-01-01T00:00:00+00:00",
            "state": "S",
            "cpu_pct": 1.0,
            "elapsed": "00:12",
            "basename": "runner",
        }
        tree_files = list(base_dir.glob("headless-forensics-*/tree.json"))
        disk_ok = False
        disk_members: Any = None
        if len(tree_files) == 1:
            raw_tree = tree_files[0].read_text(encoding="utf-8")
            try:
                disk_doc = json.loads(raw_tree)
                disk_members = disk_doc.get("members") if isinstance(disk_doc, dict) else None
                disk_ok = (
                    disk_members == [expected_member]
                    and "/private/path/runner" not in raw_tree
                    and "foreign-user" not in raw_tree
                    and "foreign-group" not in raw_tree
                    and stat.S_IMODE(tree_files[0].stat().st_mode) == 0o600
                )
            except (OSError, json.JSONDecodeError):
                disk_ok = False

        _earn_anchor(ctx, assertions, ":2995:1", isinstance(ps_args, list) and len(ps_args) >= 2 and isinstance(ps_args[-1], str) and "command=" not in ps_args[-1], f, f"ps_args missing or included command=: {ps_args!r}")
        _earn_anchor(ctx, assertions, ":2996:1", members == [expected_member] and disk_ok, f, f"Census filtering/safe-field mismatch: event_members={members!r}, disk_members={disk_members!r}, expected={[expected_member]!r}")
        return f, {
            "ps_args": ps_args,
            "members": members,
            "disk_members": disk_members,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_evidence_caps_and_target_order_are_applied_before_publication"
        and variant_key == "evidence_caps_and_target_order_are_applied_before_publication"
    ):
        f = []
        _done_ev, forensics = _check_fp_done(events, f)
        samp_ev = next((e for e in events if e.point == "_sample_stack"), None)
        sampled_pid = samp_ev.values.get("sampled_pid") if samp_ev else None
        sample_calls = samp_ev.values.get("sample_calls") if samp_ev else None
        ev_reason = samp_ev.values.get("reason") if samp_ev else None
        tree_path_str = forensics.get("tree_path")
        stack_path_str = forensics.get("stack_path")
        tree_doc: Any = None
        tree_mode_ok = False
        if isinstance(tree_path_str, str) and Path(tree_path_str).is_file():
            tp = Path(tree_path_str)
            tree_mode_ok = stat.S_IMODE(tp.stat().st_mode) == 0o600
            try:
                tree_doc = json.loads(tp.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                f.append(f"Failed to parse tree.json {tree_path_str}: {exc}")
        stack_size: int | None = None
        stack_mode: int | None = None
        if isinstance(stack_path_str, str) and Path(stack_path_str).is_file():
            st = Path(stack_path_str).stat()
            stack_size = st.st_size
            stack_mode = stat.S_IMODE(st.st_mode)
        tree_members = tree_doc.get("members") if isinstance(tree_doc, dict) else None
        first_pid = tree_members[0].get("pid") if isinstance(tree_members, list) and tree_members and isinstance(tree_members[0], dict) else None

        _earn_anchor(ctx, assertions, ":3010:1", sampled_pid == 500 and sample_calls == [[500, 12.0]] and forensics.get("observed_pid") == 500, f, f"Expected single sample call (500, 12.0), got sampled_pid={sampled_pid!r}, calls={sample_calls!r}, observed_pid={forensics.get('observed_pid')!r}")
        _earn_anchor(ctx, assertions, ":3012:1", isinstance(tree_members, list) and len(tree_members) == 256 and tree_mode_ok, f, f"Expected 256 capped members in 0600 tree.json, got len={len(tree_members) if isinstance(tree_members, list) else None}, mode_ok={tree_mode_ok}")
        _earn_anchor(ctx, assertions, ":3013:1", isinstance(tree_doc, dict) and tree_doc.get("truncated") is True, f, f"Expected tree.truncated=True, got {tree_doc.get('truncated') if isinstance(tree_doc, dict) else None!r}")
        _earn_anchor(ctx, assertions, ":3014:1", first_pid == 200, f, f"Expected leader PID 200 first in capped tree, got {first_pid!r}")
        _earn_anchor(ctx, assertions, ":3015:1", stack_size == 256 * 1024, f, f"Expected stack.txt size == 262144, got {stack_size!r}")
        _earn_anchor(ctx, assertions, ":3016:1", stack_mode == 0o600, f, f"Expected stack.txt mode == 0o600, got {oct(stack_mode) if stack_mode is not None else None}")
        _earn_anchor(ctx, assertions, ":3017:1", ev_reason == "stack_truncated" and forensics.get("reason") == "stack_truncated", f, f"Expected reason='stack_truncated', got ev={ev_reason!r}, forensics={forensics!r}")
        return f, {
            "sampled_pid": sampled_pid,
            "sample_calls": sample_calls,
            "member_count": len(tree_members) if isinstance(tree_members, list) else None,
            "first_pid": first_pid,
            "stack_size": stack_size,
            "stack_mode": oct(stack_mode) if stack_mode is not None else None,
            "forensics": forensics,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_sampler_failure_leaves_only_the_tree_and_an_explicit_reason"
        and variant_key in ("permission_error", "file_not_found_error", "timeout_expired")
    ):
        f = []
        expected_error_kind: str = ctx["expected_error_kind"]
        expected_reason: str = ctx["expected_reason"]
        _done_ev, forensics = _check_fp_done(events, f)
        samp_ev = next((e for e in events if e.point == "_sample_stack"), None)
        ev_reason = samp_ev.values.get("reason") if samp_ev else None
        error_kind = samp_ev.values.get("error_kind") if samp_ev else None
        tree_path_str = forensics.get("tree_path")
        tree_is_file = False
        run_entries: set[str] = set()
        if isinstance(tree_path_str, str) and Path(tree_path_str).is_file():
            tp = Path(tree_path_str)
            tree_is_file = stat.S_IMODE(tp.stat().st_mode) == 0o600
            run_entries = {p.name for p in tp.parent.iterdir()}

        _earn_anchor(ctx, assertions, ":3031:1", ev_reason == expected_reason and forensics.get("reason") == expected_reason and error_kind == expected_error_kind, f, f"Expected reason={expected_reason!r} ({expected_error_kind}), got ev={ev_reason!r}, kind={error_kind!r}, forensics={forensics!r}")
        _earn_anchor(ctx, assertions, ":3032:1", tree_is_file, f, f"Expected valid 0600 tree.json file on disk, got path={tree_path_str!r}")
        _earn_anchor(ctx, assertions, ":3033:1", "stack_path" not in forensics and run_entries == {"tree.json"}, f, f"Unexpected stack_path or extra files: forensics={forensics!r}, entries={run_entries!r}")
        return f, {
            "error_kind": error_kind,
            "expected_reason": expected_reason,
            "run_entries": sorted(run_entries),
            "forensics": forensics,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_failed_fsync_does_not_publish_a_false_tree_path_or_sample"
        and variant_key == "failed_fsync_does_not_publish_a_false_tree_path_or_sample"
    ):
        f = []
        base_dir: Path = ctx["base_dir"]
        _done_ev, forensics = _check_fp_done(events, f)
        fsync_ev = next((e for e in events if e.point == "os.fsync"), None)
        sample_evs = [e for e in events if e.point == "_sample_stack"]
        ev_reason = fsync_ev.values.get("reason") if fsync_ev else None
        fsync_errno = fsync_ev.values.get("errno") if fsync_ev else None
        tree_exists_before = fsync_ev.values.get("tree_exists_before_dispose") if fsync_ev else None
        prepared = fsync_ev.values.get("prepared") if fsync_ev else None
        leftover = sorted(p.name for p in base_dir.iterdir())

        _earn_anchor(ctx, assertions, ":3042:1", ev_reason == "census_or_evidence_io_failed" and forensics.get("reason") == "census_or_evidence_io_failed" and fsync_errno == errno.ENOSPC, f, f"Expected census_or_evidence_io_failed with ENOSPC, got ev={ev_reason!r}, errno={fsync_errno!r}, forensics={forensics!r}")
        _earn_anchor(ctx, assertions, ":3043:1", not sample_evs, f, f"Unexpected sample_stack after failed fsync: {sample_evs!r}")
        _earn_anchor(ctx, assertions, ":3044:1", "tree_path" not in forensics and "stack_path" not in forensics, f, f"False tree_path or stack_path advertised after failed fsync: {forensics!r}")
        _earn_anchor(ctx, assertions, ":3045:1", tree_exists_before is False and prepared == [], f, f"tree.json existed or was prepared despite fsync failure: exists={tree_exists_before!r}, prepared={prepared!r}")
        _earn_anchor(ctx, assertions, ":3048:1", not leftover, f, f"Expected empty base_dir after disposal, found {leftover!r}")
        return f, {
            "fsync_errno": fsync_errno,
            "tree_exists_before_dispose": tree_exists_before,
            "leftover": leftover,
            "forensics": forensics,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_completed_disposal_wait_is_clipped_to_remaining_wall_time"
        and variant_key == "completed_disposal_wait_is_clipped_to_remaining_wall_time"
    ):
        f = []
        _check_terminal_done(events, 0, "completed", f)
        clk_ev = next((e for e in events if e.point == "_TeardownClock.wait"), None)
        sleep_count = clk_ev.values.get("sleep_count") if clk_ev else None
        sleep_total_s = clk_ev.values.get("sleep_total_s") if clk_ev else None
        sleep_calls = clk_ev.values.get("sleep_calls") if clk_ev else None
        deadline = clk_ev.values.get("deadline") if clk_ev else None

        calls_sum_ok = (
            isinstance(sleep_calls, list)
            and len(sleep_calls) == 2
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in sleep_calls)
            and abs(sum(sleep_calls) - 0.01) < 1e-7
        )
        _earn_anchor(ctx, assertions, ":2381:1", sleep_count == 2 and isinstance(sleep_calls, list) and len(sleep_calls) == 2, f, f"Expected 2 clipped waits, got count={sleep_count!r}, calls={sleep_calls!r}")
        _earn_anchor(ctx, assertions, ":2382:1", isinstance(sleep_total_s, (int, float)) and abs(sleep_total_s - 0.01) < 1e-7 and calls_sum_ok, f, f"Expected clipped wait sum ~0.01s, got total={sleep_total_s!r}, calls={sleep_calls!r}")
        _earn_anchor(ctx, assertions, ":2383:1", isinstance(deadline, (int, float)) and abs(deadline - 10.11) < 1e-7, f, f"Expected clock deadline ~10.11, got {deadline!r}")
        return f, {
            "sleep_count": sleep_count,
            "sleep_total_s": sleep_total_s,
            "sleep_calls": sleep_calls,
            "deadline": deadline,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_workload_term_precedes_probe_cancel_and_kill_is_after_grace"
        and variant_key == "workload_term_precedes_probe_cancel_and_kill_is_after_grace"
    ):
        f = []
        _check_terminal_done(events, 124, "idle_timeout", f)
        ab_ev = next((e for e in events if e.point == "_abort_pgid"), None)
        pgids_seen = ab_ev.values.get("pgids_seen") if ab_ev else None
        event_order = ab_ev.values.get("event_order") if ab_ev else None
        kill_time_s = ab_ev.values.get("kill_time_s") if ab_ev else None
        ev_outcome = ab_ev.values.get("outcome") if ab_ev else None
        ev_exit = ab_ev.values.get("exit_code") if ab_ev else None
        ev_idle_s = ab_ev.values.get("idle_s") if ab_ev else None

        _earn_anchor(ctx, assertions, ":2653:1", isinstance(pgids_seen, list) and len(pgids_seen) >= 3 and all(p == 200 for p in pgids_seen), f, f"Expected all killpg calls targeting pgid=200, got {pgids_seen!r}")
        _earn_anchor(ctx, assertions, ":2666:1", ev_outcome == "idle_timeout" and ev_exit == 124 and ev_idle_s == 3.0, f, f"Expected outcome ('idle_timeout', 124, 3.0), got ({ev_outcome!r}, {ev_exit!r}, {ev_idle_s!r})")
        _earn_anchor(ctx, assertions, ":2667:1", event_order == [int(signal.SIGTERM), "idle_timeout", int(signal.SIGKILL)], f, f"Expected event order [SIGTERM, 'idle_timeout', SIGKILL], got {event_order!r}")
        _earn_anchor(ctx, assertions, ":2668:1", isinstance(kill_time_s, (int, float)) and kill_time_s >= 0.125, f, f"Expected kill_time_s >= 0.125, got {kill_time_s!r}")
        _earn_anchor(ctx, assertions, ":2669:1", isinstance(kill_time_s, (int, float)) and kill_time_s < 0.145, f, f"Expected kill_time_s < 0.145, got {kill_time_s!r}")
        return f, {
            "pgids_seen": pgids_seen,
            "event_order": event_order,
            "kill_time_s": kill_time_s,
            "outcome": ev_outcome,
            "exit_code": ev_exit,
            "idle_s": ev_idle_s,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_recovered_stderr_gets_locator_before_workload_backlog_even_after_drops"
        and variant_key == "recovered_stderr_gets_locator_before_workload_backlog_even_after_drops"
    ):
        f = []
        _check_terminal_done(events, 0, "completed", f)
        write_evs = [e for e in events if e.point == "os.write"]
        barrier_ev = write_evs[0] if write_evs else None
        final_ev = write_evs[-1] if write_evs else None
        started_waited = final_ev.values.get("started_waited") if final_ev else None
        delivered = final_ev.values.get("delivered") if final_ev else None
        pipe_bytes = final_ev.values.get("pipe_bytes") if final_ev else None
        dropped_bytes = final_ev.values.get("dropped_bytes") if final_ev else None
        blocked = final_ev.values.get("blocked") if final_ev else None

        _earn_anchor(ctx, assertions, ":2734:1", len(write_evs) >= 2 and barrier_ev is not None and barrier_ev.values.get("entered") is True and started_waited is True, f, f"Busy write barrier not entered before backlog/priority: count={len(write_evs)}, barrier={barrier_ev!r}, started={started_waited!r}")
        _earn_anchor(ctx, assertions, ":2741:1", blocked is False, f, f"Expected blocked=False, got {blocked!r}")
        _earn_anchor(ctx, assertions, ":2742:1", dropped_bytes == len(b"backlogtoo much log"), f, f"Expected dropped_bytes==19, got {dropped_bytes!r}")
        _earn_anchor(ctx, assertions, ":2743:1", delivered == ["busy", "tree_path=/private/run/tree.json\n"] and pipe_bytes == "busytree_path=/private/run/tree.json\n", f, f"Expected exact busy then locator delivery, got delivered={delivered!r}, pipe_bytes={pipe_bytes!r}")
        return f, {
            "delivered": delivered,
            "pipe_bytes": pipe_bytes,
            "dropped_bytes": dropped_bytes,
            "blocked": blocked,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_priority_preempts_partial_eagain_and_accounts_for_epipe"
        and variant_key == "priority_preempts_partial_eagain_and_accounts_for_epipe"
    ):
        f = []
        _check_terminal_done(events, 0, "completed", f)
        wr_ev = next((e for e in events if e.point == "os.write"), None)
        saw_retry = wr_ev.values.get("saw_retry") if wr_ev else None
        seen_writes = wr_ev.values.get("seen_writes") if wr_ev else None
        epipe_chunk = wr_ev.values.get("epipe_chunk") if wr_ev else None
        pipe_bytes = wr_ev.values.get("pipe_bytes") if wr_ev else None
        dropped_bytes = wr_ev.values.get("dropped_bytes") if wr_ev else None
        blocked = wr_ev.values.get("blocked") if wr_ev else None

        _earn_anchor(ctx, assertions, ":2759:1", epipe_chunk == "ority", f, f"Expected EPIPE on exact suffix 'ority', got {epipe_chunk!r}")
        _earn_anchor(ctx, assertions, ":2765:1", saw_retry is True, f, f"Expected EAGAIN retry boundary before priority preemption, got {saw_retry!r}")
        _earn_anchor(ctx, assertions, ":2768:1", blocked is False, f, f"Expected blocked=False, got {blocked!r}")
        _earn_anchor(ctx, assertions, ":2769:1", seen_writes == ["or", "pri"] and pipe_bytes == "orpri", f, f"Expected seen_writes=['or', 'pri'] and pipe='orpri', got seen={seen_writes!r}, pipe={pipe_bytes!r}")
        _earn_anchor(ctx, assertions, ":2770:1", dropped_bytes == len(b"dinaryority"), f, f"Expected dropped_bytes==11, got {dropped_bytes!r}")
        return f, {
            "saw_retry": saw_retry,
            "seen_writes": seen_writes,
            "epipe_chunk": epipe_chunk,
            "pipe_bytes": pipe_bytes,
            "dropped_bytes": dropped_bytes,
            "blocked": blocked,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_denied_group_verification_releases_flock_but_retains_lease"
        and variant_key == "denied_group_verification_releases_flock_but_retains_lease"
    ):
        f = []
        lease_path: Path = ctx["lease_path"]
        done_ev, forensics = _check_fp_done(events, f)
        kill_ev = next((e for e in events if e.point == "os.killpg"), None)
        verify_calls = kill_ev.values.get("verify_calls") if kill_ev else None
        unlink_attempts = kill_ev.values.get("lease_can_unlink_attempts") if kill_ev else None
        lease_fd_closed = kill_ev.values.get("lease_fd_closed") if kill_ev else None
        fstat_errno = kill_ev.values.get("fstat_errno") if kill_ev else None
        flock_reacquired = kill_ev.values.get("flock_reacquired") if kill_ev else None
        done_rc = done_ev.values.get("exit_code") if done_ev else None

        disk_lease_json: Any = None
        driver_flock_ok = False
        if lease_path.is_file():
            try:
                disk_lease_json = json.loads(lease_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                f.append(f"Failed to read retained lease {lease_path}: {exc}")
            try:
                with lease_path.open("rb") as fh:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    driver_flock_ok = True
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError as exc:
                f.append(f"Retained lease still locked after finalize: {exc}")

        _earn_anchor(ctx, assertions, ":2807:1", verify_calls == [[200, 0]] and unlink_attempts == [200], f, f"Expected single verify killpg(200, 0) via lease_can_unlink, got verify={verify_calls!r}, attempts={unlink_attempts!r}")
        _earn_anchor(ctx, assertions, ":2808:1", rc == 125 and done_rc == 125, f, f"Expected exit_code=125, got rc={rc}, done_rc={done_rc!r}")
        _earn_anchor(ctx, assertions, ":2809:1", forensics.get("cleanup") == "owner_cleanup_needed", f, f"Expected forensics.cleanup='owner_cleanup_needed', got {forensics!r}")
        _earn_anchor(ctx, assertions, ":2810:1", disk_lease_json == {"identity": "owned but unresolved"}, f, f"Retained lease JSON mismatch: {disk_lease_json!r}")
        _earn_anchor(ctx, assertions, ":2811:1", lease_fd_closed is True and fstat_errno == errno.EBADF and flock_reacquired is True and driver_flock_ok is True, f, f"Lease FD not closed or flock not released: closed={lease_fd_closed!r}, errno={fstat_errno!r}, sut_flock={flock_reacquired!r}, driver_flock={driver_flock_ok!r}")
        return f, {
            "verify_calls": verify_calls,
            "lease_fd_closed": lease_fd_closed,
            "fstat_errno": fstat_errno,
            "flock_reacquired": flock_reacquired,
            "driver_flock_ok": driver_flock_ok,
            "disk_lease_json": disk_lease_json,
            "forensics": forensics,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_receipt_and_retired_epipe_suffix_share_one_ledger_without_changing_caller_flags"
        and variant_key == "receipt_and_retired_epipe_suffix_share_one_ledger_without_changing_caller_flags"
    ):
        f = []
        receipt_path: Path = ctx["receipt"]
        _check_terminal_done(events, 0, "completed", f)
        comp_evs = [e for e in events if e.point == "_complete_write"]
        final_ev = comp_evs[-1] if comp_evs else None
        epipe_attempted = final_ev.values.get("epipe_attempted") if final_ev else None
        epipe_errno = final_ev.values.get("epipe_errno") if final_ev else None
        retained_before = final_ev.values.get("retained_blocking_before") if final_ev else None
        retained_after = final_ev.values.get("retained_blocking_after") if final_ev else None
        note_len = final_ev.values.get("priority_note_len") if final_ev else None
        note_text = final_ev.values.get("priority_note_text") if final_ev else None
        sealed_dropped = final_ev.values.get("sealed_dropped_bytes") if final_ev else None
        result_dropped = final_ev.values.get("result_stderr_dropped_bytes") if final_ev else None
        post_release_sealed = final_ev.values.get("post_release_sealed_bytes") if final_ev else None

        disk_dropped: Any = None
        if receipt_path.is_file():
            try:
                doc = json.loads(receipt_path.read_text(encoding="utf-8"))
                disk_dropped = doc.get("diagnostics", {}).get("stderr_dropped_bytes")
            except (OSError, json.JSONDecodeError) as exc:
                f.append(f"Failed to parse receipt {receipt_path}: {exc}")

        note_ok = (
            isinstance(note_text, str)
            and "outcome=wall_timeout" in note_text
            and "reason=test_epipe" in note_text
            and isinstance(note_len, int)
            and note_len == len(note_text.encode("utf-8"))
            and note_len > 0
        )
        _earn_anchor(ctx, assertions, ":2841:1", retained_before is True, f, f"Writer altered caller shared descriptor blocking flag before finalize: {retained_before!r}")
        _earn_anchor(ctx, assertions, ":2847:1", len(comp_evs) >= 2 and epipe_attempted is True and epipe_errno == errno.EPIPE, f, f"Genuine EPIPE barrier not reached: count={len(comp_evs)}, attempted={epipe_attempted!r}, errno={epipe_errno!r}")
        _earn_anchor(ctx, assertions, ":2849:1", note_ok and disk_dropped == note_len and sealed_dropped == note_len, f, f"Receipt stderr_dropped_bytes mismatch: disk={disk_dropped!r}, sealed={sealed_dropped!r}, note_len={note_len!r}")
        _earn_anchor(ctx, assertions, ":2850:1", result_dropped == disk_dropped and disk_dropped == note_len, f, f"result.stderr_dropped_bytes mismatch: result={result_dropped!r}, disk={disk_dropped!r}")
        _earn_anchor(ctx, assertions, ":2851:1", retained_after is True, f, f"Shared descriptor blocking flag changed after finalize: {retained_after!r}")
        _earn_anchor(ctx, assertions, ":2855:1", post_release_sealed == disk_dropped and post_release_sealed == sealed_dropped, f, f"Late EPIPE changed sealed ledger: post_release={post_release_sealed!r}, disk={disk_dropped!r}, sealed={sealed_dropped!r}")
        return f, {
            "epipe_attempted": epipe_attempted,
            "epipe_errno": epipe_errno,
            "retained_blocking_before": retained_before,
            "retained_blocking_after": retained_after,
            "priority_note_len": note_len,
            "disk_dropped_bytes": disk_dropped,
            "sealed_dropped_bytes": sealed_dropped,
            "result_stderr_dropped_bytes": result_dropped,
            "post_release_sealed_bytes": post_release_sealed,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_cancel_before_receipt_admission_never_invokes_replace"
        and variant_key == "cancel_before_receipt_admission_never_invokes_replace"
    ):
        f = []
        receipt_path: Path = ctx["receipt"]
        _check_terminal_done(events, 0, "completed", f)
        commit_evs = [e for e in events if e.point == "_ReceiptOwner._commit"]
        replace_evs = [e for e in events if e.point == "os.replace"]
        cancel_ev = ctx.get("event:receipt_cancelled")
        barrier_ev = commit_evs[0] if commit_evs else None
        final_ev = commit_evs[-1] if commit_evs else None
        admitted = final_ev.values.get("admitted") if final_ev else None
        during_hold_json = final_ev.values.get("during_hold_json") if final_ev else None
        replace_during_hold = final_ev.values.get("replace_during_hold") if final_ev else None
        pub_settled = final_ev.values.get("publisher_settled_within_1s") if final_ev else None
        jan_settled = final_ev.values.get("janitor_settled_within_1s") if final_ev else None
        after_json = final_ev.values.get("after_json") if final_ev else None
        replace_after = final_ev.values.get("replace_after") if final_ev else None
        temp_exists_after = final_ev.values.get("temp_exists_after") if final_ev else None
        temp_path_str = final_ev.values.get("temp_path") if final_ev else None

        disk_final_json: Any = None
        if receipt_path.is_file():
            try:
                disk_final_json = json.loads(receipt_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                f.append(f"Failed to read final receipt {receipt_path}: {exc}")
        disk_temp_exists = Path(temp_path_str).exists() if isinstance(temp_path_str, str) and temp_path_str else True
        leftover_temps = [p.name for p in ctx["base_dir"].iterdir() if p.name != receipt_path.name]

        _earn_anchor(ctx, assertions, ":2876:1", len(commit_evs) >= 2 and barrier_ev is not None and barrier_ev.values.get("entered") is True and cancel_ev is not None and cancel_ev.values.get("admitted") is False and admitted is False, f, f"Before-grant barrier/cancel mismatch: count={len(commit_evs)}, barrier={barrier_ev!r}, cancel={cancel_ev!r}, admitted={admitted!r}")
        _earn_anchor(ctx, assertions, ":2880:1", ctx.get("driver_json_before_cancel") == {"old": True} and ctx.get("driver_json_after_cancel_before_release") == {"old": True} and during_hold_json == {"old": True}, f, f"Old receipt JSON not preserved during hold: before={ctx.get('driver_json_before_cancel')!r}, after_cancel={ctx.get('driver_json_after_cancel_before_release')!r}, sut_hold={during_hold_json!r}")
        _earn_anchor(ctx, assertions, ":2881:1", replace_during_hold == 0 and not replace_evs, f, f"os.replace invoked during hold: count={replace_during_hold!r}, evs={replace_evs!r}")
        _earn_anchor(ctx, assertions, ":2884:1", pub_settled is True, f, f"Receipt publisher did not settle within 1s: {pub_settled!r}")
        _earn_anchor(ctx, assertions, ":2885:1", jan_settled is True, f, f"Receipt janitor did not settle within 1s: {jan_settled!r}")
        _earn_anchor(ctx, assertions, ":2886:1", after_json == {"old": True} and disk_final_json == {"old": True}, f, f"Final receipt JSON mismatch: sut={after_json!r}, disk={disk_final_json!r}")
        _earn_anchor(ctx, assertions, ":2887:1", replace_after == 0 and not replace_evs, f, f"os.replace invoked after release: count={replace_after!r}, evs={replace_evs!r}")
        _earn_anchor(ctx, assertions, ":2888:1", temp_exists_after is False and disk_temp_exists is False and not leftover_temps, f, f"Receipt temp file survived cleanup: sut={temp_exists_after!r}, disk={disk_temp_exists!r}, leftover={leftover_temps!r}")
        return f, {
            "admitted": admitted,
            "during_hold_json": during_hold_json,
            "after_json": disk_final_json,
            "publisher_settled_within_1s": pub_settled,
            "janitor_settled_within_1s": jan_settled,
            "temp_exists_after": temp_exists_after,
            "leftover_temps": leftover_temps,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_cancel_during_admitted_receipt_replace_is_bounded_and_atomic"
        and variant_key == "cancel_during_admitted_receipt_replace_is_bounded_and_atomic"
    ):
        f = []
        receipt_path: Path = ctx["receipt"]
        _check_terminal_done(events, 0, "completed", f)
        rep_evs = [e for e in events if e.point == "os.replace"]
        barrier_ev = rep_evs[0] if rep_evs else None
        final_ev = rep_evs[-1] if rep_evs else None
        admitted = final_ev.values.get("admitted") if final_ev else None
        cancel_elapsed_s = final_ev.values.get("cancel_elapsed_s") if final_ev else None
        while_held_json = final_ev.values.get("while_held_json") if final_ev else None
        pub_settled = final_ev.values.get("publisher_settled_within_1s") if final_ev else None
        jan_settled = final_ev.values.get("janitor_settled_within_1s") if final_ev else None
        final_json = final_ev.values.get("final_json") if final_ev else None
        final_mode = final_ev.values.get("final_mode") if final_ev else None
        temp_exists_after = final_ev.values.get("temp_exists_after") if final_ev else None
        temp_path_str = final_ev.values.get("temp_path") if final_ev else None

        disk_final_json: Any = None
        disk_final_mode: int | None = None
        if receipt_path.is_file():
            try:
                disk_final_json = json.loads(receipt_path.read_text(encoding="utf-8"))
                disk_final_mode = stat.S_IMODE(receipt_path.stat().st_mode) & 0o777
            except (OSError, json.JSONDecodeError) as exc:
                f.append(f"Failed to read final receipt {receipt_path}: {exc}")
        disk_temp_exists = Path(temp_path_str).exists() if isinstance(temp_path_str, str) and temp_path_str else True
        leftover_temps = [p.name for p in ctx["base_dir"].iterdir() if p.name != receipt_path.name]

        _earn_anchor(ctx, assertions, ":2904:1", len(rep_evs) >= 2 and barrier_ev is not None and barrier_ev.values.get("entered") is True and barrier_ev.values.get("admitted") is True and admitted is True, f, f"Admitted os.replace barrier not entered: count={len(rep_evs)}, barrier={barrier_ev!r}, admitted={admitted!r}")
        _earn_anchor(ctx, assertions, ":2908:1", isinstance(cancel_elapsed_s, (int, float)) and 0.0 <= cancel_elapsed_s < 0.1, f, f"cancel() exceeded 0.1s bound: {cancel_elapsed_s!r}")
        _earn_anchor(ctx, assertions, ":2909:1", ctx.get("driver_json_before_cancel") == {"old": True} and ctx.get("driver_json_after_cancel_before_release") == {"old": True} and while_held_json == {"old": True}, f, f"Old receipt JSON not intact while os.replace held: before={ctx.get('driver_json_before_cancel')!r}, after_cancel={ctx.get('driver_json_after_cancel_before_release')!r}, sut={while_held_json!r}")
        _earn_anchor(ctx, assertions, ":2912:1", pub_settled is True, f, f"Receipt publisher did not settle within 1s: {pub_settled!r}")
        _earn_anchor(ctx, assertions, ":2913:1", jan_settled is True, f, f"Receipt janitor did not settle within 1s: {jan_settled!r}")
        _earn_anchor(ctx, assertions, ":2914:1", final_json in ({"old": True}, {"new": True}) and disk_final_json == final_json, f, f"Final receipt not atomic old/new JSON: sut={final_json!r}, disk={disk_final_json!r}")
        _earn_anchor(ctx, assertions, ":2915:1", final_mode == 0o400 and disk_final_mode == 0o400, f, f"Expected final receipt mode 0o400, got sut={oct(final_mode) if isinstance(final_mode, int) else final_mode!r}, disk={oct(disk_final_mode) if isinstance(disk_final_mode, int) else disk_final_mode!r}")
        _earn_anchor(ctx, assertions, ":2916:1", temp_exists_after is False and disk_temp_exists is False and not leftover_temps, f, f"Receipt temp file survived cleanup: sut={temp_exists_after!r}, disk={disk_temp_exists!r}, leftover={leftover_temps!r}")
        return f, {
            "admitted": admitted,
            "cancel_elapsed_s": cancel_elapsed_s,
            "while_held_json": while_held_json,
            "final_json": disk_final_json,
            "final_mode": oct(disk_final_mode) if disk_final_mode is not None else None,
            "temp_exists_after": temp_exists_after,
            "leftover_temps": leftover_temps,
            "rename_errno": final_ev.values.get("rename_errno") if final_ev else None,
            "revoked_is_fifo": final_ev.values.get("revoked_is_fifo") if final_ev else None,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_linux_member_turnover_keeps_group_pinned_through_kill"
        and variant_key == "linux_member_turnover_keeps_group_pinned_through_kill"
    ):
        f = []
        _check_terminal_done(events, 124, "idle_timeout", f)
        kg_ev = next((e for e in events if e.point == "killpg_with_grace"), None)
        pgids_seen = kg_ev.values.get("pgids_seen") if kg_ev else None
        stat_open_count = kg_ev.values.get("stat_open_count") if kg_ev else None
        stat_opened = kg_ev.values.get("stat_opened") if kg_ev else None
        proc_events = kg_ev.values.get("events") if kg_ev else None
        successor_alive = kg_ev.values.get("successor_alive") if kg_ev else None

        expected_events = [
            [int(signal.SIGTERM), 0.0, None],
            [int(signal.SIGKILL), 0.125, None],
            ["reap", 0.125, 0],
        ]
        _earn_anchor(ctx, assertions, ":2926:1", isinstance(pgids_seen, list) and len(pgids_seen) >= 3 and all(p == 200 for p in pgids_seen), f, f"Expected all killpg calls on pgid=200, got {pgids_seen!r}")
        _earn_anchor(ctx, assertions, ":2957:1", stat_open_count == 1 and stat_opened == [["/proc/201/stat", "rb"]], f, f"Expected single /proc/201/stat rb open, got count={stat_open_count!r}, opened={stat_opened!r}")
        _earn_anchor(ctx, assertions, ":2958:1", proc_events == expected_events, f, f"Expected events {expected_events!r}, got {proc_events!r}")
        _earn_anchor(ctx, assertions, ":2959:1", successor_alive is False, f, f"Expected successor_alive=False, got {successor_alive!r}")
        return f, {
            "pgids_seen": pgids_seen,
            "stat_open_count": stat_open_count,
            "stat_opened": stat_opened,
            "events": proc_events,
            "successor_alive": successor_alive,
            "stderr": err,
        }

    if (
        case_id == "ForensicProbeTests.test_group_leader_is_not_reaped_until_after_last_group_signal"
        and variant_key == "group_leader_is_not_reaped_until_after_last_group_signal"
    ):
        f = []
        _check_terminal_done(events, 124, "idle_timeout", f)
        kg_ev = next((e for e in events if e.point == "killpg_with_grace"), None)
        pgids_seen = kg_ev.values.get("pgids_seen") if kg_ev else None
        sent_signals = kg_ev.values.get("sent_signals") if kg_ev else None
        final_owner = kg_ev.values.get("final_owner") if kg_ev else None
        can_unlink = kg_ev.values.get("lease_can_unlink") if kg_ev else None
        unlink_attempts = kg_ev.values.get("lease_can_unlink_attempts") if kg_ev else None

        _earn_anchor(ctx, assertions, ":2966:1", isinstance(pgids_seen, list) and len(pgids_seen) >= 2 and all(p == 200 for p in pgids_seen), f, f"Expected all killpg calls on pgid=200, got {pgids_seen!r}")
        _earn_anchor(ctx, assertions, ":2980:1", can_unlink is False and unlink_attempts == [200], f, f"Expected lease_can_unlink(200) == False via real path, got can_unlink={can_unlink!r}, attempts={unlink_attempts!r}")
        _earn_anchor(ctx, assertions, ":2981:1", sent_signals == [["original", int(signal.SIGTERM)]], f, f"Expected sent_signals==[['original', SIGTERM]], got {sent_signals!r}")
        _earn_anchor(ctx, assertions, ":2982:1", final_owner == "replacement", f, f"Expected final_owner=='replacement', got {final_owner!r}")
        return f, {
            "pgids_seen": pgids_seen,
            "sent_signals": sent_signals,
            "final_owner": final_owner,
            "lease_can_unlink": can_unlink,
            "lease_can_unlink_attempts": unlink_attempts,
            "stderr": err,
        }

    # Fail closed: never credit unhandled F variants with generic length-only success
    missing_post = f"Missing Rust F postcondition verifier for {case_id}:{variant_key}"
    ctx["missing_postcondition"] = missing_post
    return [missing_post], {"stdout_len": len(out), "stderr_len": len(err)}


# ---------------------------------------------------------------------------
# W1 Wrapper & CLI Subcommand/Alias Extra Suites
# ---------------------------------------------------------------------------


def _run_w1_extra_case(target: TargetSpec, case_id: str, variant_key: str) -> dict[str, Any]:
    with fixtures.ResourceGuard() as guard:
        root = guard.mkdtemp("hconf_w1_")
        if target.mode == "rust_client":
            assert target.release_bin is not None and target.release_sha256 is not None
            aliases = fixtures.stage_rust_aliases(root / "home" / ".local" / "bin", target.release_bin)
            wrapper_exec = aliases["headless-run"]
            exe_sha = target.release_sha256
        else:
            wrapper_exec = fixtures.stage_wrapper_copy(target.wrapper_path, root / "bin", "headless-run")
            exe_sha = target.wrapper_sha256

        spy_log = root / "w1_spy.jsonl"
        failures: list[str] = []
        observed: dict[str, Any] = {}
        sut_pid: int | None = None

        if case_id == "W1.help_no_args_and_mkdir_700":
            lease_dir = root / "leases_new"
            env = fixtures.build_isolated_env(root, extra={"HEADLESS_LEASE_DIR": str(lease_dir)})
            rc, out, err, _, sut_pid = _run_subprocess([str(wrapper_exec)], env=env, timeout=5.0)
            if rc != 0 or out != fixtures.W1_USAGE_TEXT or err != "":
                failures.append(f"help mismatch: rc={rc}, err={err!r}")
            if not lease_dir.is_dir() or stat.S_IMODE(lease_dir.stat().st_mode) != 0o700:
                failures.append("Lease dir not created with 0700 before help")
            # Existing dir mode must not be chmodded
            lease_dir.chmod(0o755)
            rc2, _, _, _, _ = _run_subprocess([str(wrapper_exec), "--help"], env=env, timeout=5.0)
            if rc2 != 0 or stat.S_IMODE(lease_dir.stat().st_mode) != 0o755:
                failures.append("Existing lease dir mode was mutated")
            observed = {"rc": rc, "lease_dir_created": lease_dir.is_dir()}

        elif case_id == "W1.help_short_and_long_flags":
            for flag in ("-h", "--help"):
                ld = root / f"ld_{flag.lstrip('-')}"
                env = fixtures.build_isolated_env(root, extra={"HEADLESS_LEASE_DIR": str(ld)})
                rc, out, err, _, sut_pid = _run_subprocess([str(wrapper_exec), flag], env=env, timeout=5.0)
                if rc != 0 or out != fixtures.W1_USAGE_TEXT or not ld.is_dir():
                    failures.append(f"{flag} failed: rc={rc}, ld={ld.is_dir()}")
            observed = {"checked_flags": ["-h", "--help"]}

        elif case_id == "W1.mkdir_failure_aborts_before_help":
            blocker = root / "not_a_dir"
            blocker.write_text("file", encoding="utf-8")
            env = fixtures.build_isolated_env(root, extra={"HEADLESS_LEASE_DIR": str(blocker / "sub")})
            rc, out, err, _, sut_pid = _run_subprocess([str(wrapper_exec), "--help"], env=env, timeout=5.0)
            if rc == 0 or out != "":
                failures.append(f"mkdir failure did not abort before help: rc={rc}, out={out!r}")
            observed = {"rc": rc}

        elif case_id == "W1.reap_flag_execs_bin_and_ignores_tail":
            spy = fixtures.stage_w1_spy_bin(root / "spy", spy_log=spy_log, exit_codes=[0])
            ld = root / "reap_leases"
            env = fixtures.build_isolated_env(root, extra={"HEADLESS_EXEC_BIN": str(spy), "HEADLESS_LEASE_DIR": str(ld)})
            rc, out, err, _, sut_pid = _run_subprocess([str(wrapper_exec), "--reap", "ignored", "--extra"], env=env, timeout=5.0)
            calls = fixtures.read_spy_log(spy_log)
            if rc != 0 or len(calls) != 1 or calls[0]["argv"] != ["--reap-stale-leases", "--lease-dir", str(ld)]:
                failures.append(f"--reap spy mismatch: rc={rc}, calls={calls!r}")
            observed = {"rc": rc, "calls": calls}

        elif case_id == "W1.env_defaults_unset_and_empty":
            subruns_obs: dict[str, Any] = {}
            for subname, override_extra in (
                ("absent", None),
                (
                    "empty",
                    {
                        "HEADLESS_EXEC_BIN": "",
                        "HEADLESS_LEASE_DIR": "",
                        "HEADLESS_IDLE_TIMEOUT": "",
                        "HEADLESS_WALL_TIMEOUT": "",
                        "HEADLESS_ENV_MODE": "",
                    },
                ),
            ):
                subroot = root / f"sub_{subname}"
                subroot.mkdir(parents=True, exist_ok=True)
                work_cwd = subroot / "work"
                work_cwd.mkdir(parents=True, exist_ok=True)
                sub_spy_log = subroot / "w1_spy.jsonl"

                wrapper_dir = subroot / "wrapper_bin"
                if target.mode == "rust_client":
                    assert target.release_bin is not None and target.release_sha256 is not None
                    sub_aliases = fixtures.stage_rust_aliases(wrapper_dir, target.release_bin)
                    sub_wrapper = sub_aliases["headless-run"]
                    sub_target = sub_aliases["headless-exec"]
                    expected_target_sha = target.release_sha256
                else:
                    sub_wrapper = fixtures.stage_wrapper_copy(target.wrapper_path, wrapper_dir, "headless-run")
                    sub_target = sub_wrapper
                    expected_target_sha = target.wrapper_sha256

                home_bin = subroot / "home" / ".local" / "bin"
                spy = fixtures.stage_w1_spy_bin(
                    home_bin, spy_log=sub_spy_log, exit_codes=[0, 0], name="headless-exec",
                )

                sub_failures: list[str] = []
                if target.mode == "rust_client":
                    if not sub_wrapper.is_symlink() or os.readlink(sub_wrapper) != "headless-exec":
                        sub_failures.append(f"{subname}: headless-run is not relative symlink to headless-exec")

                wrap_st = os.stat(sub_target)
                spy_st = os.stat(spy)
                if (wrap_st.st_dev, wrap_st.st_ino) == (spy_st.st_dev, spy_st.st_ino):
                    sub_failures.append(f"{subname}: wrapper target and default BIN spy share inode {wrap_st.st_ino}")

                actual_target_sha = fixtures.sha256_file(sub_target)
                if actual_target_sha != expected_target_sha:
                    sub_failures.append(
                        f"{subname}: wrapper target SHA-256 mismatch before launch: {actual_target_sha} != {expected_target_sha}"
                    )

                if override_extra is None:
                    sub_env = fixtures.build_isolated_env(
                        subroot,
                        unset_keys=(
                            "HEADLESS_EXEC_BIN",
                            "HEADLESS_LEASE_DIR",
                            "HEADLESS_IDLE_TIMEOUT",
                            "HEADLESS_WALL_TIMEOUT",
                            "HEADLESS_ENV_MODE",
                        ),
                    )
                else:
                    sub_env = fixtures.build_isolated_env(subroot, extra=override_extra)

                rc, out, err, _, sub_pid = _run_subprocess(
                    [str(sub_wrapper), "/bin/true"], env=sub_env, cwd=work_cwd, timeout=5.0,
                )
                sut_pid = sub_pid
                calls = fixtures.read_spy_log(sub_spy_log)
                exp_ld = str(subroot / "home" / ".local" / "state" / "headless-exec" / "leases")
                exp_reap = ["--reap-stale-leases", "--lease-dir", exp_ld]
                exp_run = [
                    "--lease-dir", exp_ld, "--idle-timeout", "180", "--wall-timeout", "900",
                    "--env-mode", "baseline", "--", "/bin/true",
                ]
                exp_cwd = str(work_cwd.resolve())

                if rc != 0 or out != "" or err != "":
                    sub_failures.append(f"{subname}: expected rc=0 and quiet output, got rc={rc}, out={out!r}, err={err!r}")
                if not Path(exp_ld).is_dir():
                    sub_failures.append(f"{subname}: default lease dir not created: {exp_ld}")
                if len(calls) != 2:
                    sub_failures.append(f"{subname}: expected exactly 2 ordered spy calls, got {len(calls)}: {calls!r}")
                else:
                    c0, c1 = calls[0], calls[1]
                    if c0.get("call_index") != 0 or c1.get("call_index") != 1:
                        sub_failures.append(f"{subname}: call order mismatch: {calls!r}")
                    if c0.get("argv0") != str(spy) or c1.get("argv0") != str(spy):
                        sub_failures.append(f"{subname}: default BIN argv0 mismatch: {[c0.get('argv0'), c1.get('argv0')]!r}")
                    if c0.get("argv") != exp_reap:
                        sub_failures.append(f"{subname}: reap argv mismatch: {c0.get('argv')!r} != {exp_reap!r}")
                    if c1.get("argv") != exp_run:
                        sub_failures.append(f"{subname}: run argv mismatch: {c1.get('argv')!r} != {exp_run!r}")
                    if str(Path(str(c0.get("cwd", ""))).resolve()) != exp_cwd or str(Path(str(c1.get("cwd", ""))).resolve()) != exp_cwd:
                        sub_failures.append(f"{subname}: cwd mismatch: {[c0.get('cwd'), c1.get('cwd')]!r} != {exp_cwd!r}")
                    if c0.get("stdio") != ["chr", "chr", "chr"] or c0.get("stdout_devnull") is not True:
                        sub_failures.append(f"{subname}: reap stdio not quiet /dev/null: {c0!r}")
                    if c1.get("stdio") != ["chr", "fifo", "fifo"] or c1.get("stdout_devnull") is not False:
                        sub_failures.append(f"{subname}: run stdio not inherited pipes: {c1!r}")

                failures.extend(sub_failures)
                subruns_obs[subname] = {
                    "wrapper_pid": sub_pid,
                    "wrapper_target_sha256": actual_target_sha,
                    "wrapper_target_inode": wrap_st.st_ino,
                    "spy_inode": spy_st.st_ino,
                    "rc": rc,
                    "stdout": out,
                    "stderr": err,
                    "lease_dir_created": Path(exp_ld).is_dir(),
                    "calls": calls,
                }
            observed = {"subruns": subruns_obs}

        elif case_id == "W1.home_lazy_expansion":
            spy = fixtures.stage_w1_spy_bin(root / "spy", spy_log=spy_log, exit_codes=[0, 0])
            ld = root / "explicit_leases"
            env_no_home = fixtures.build_isolated_env(
                root, extra={"HEADLESS_EXEC_BIN": str(spy), "HEADLESS_LEASE_DIR": str(ld)}, unset_keys=("HOME",),
            )
            rc1, _, err1, _, sut_pid = _run_subprocess([str(wrapper_exec), "/bin/true"], env=env_no_home, timeout=5.0)
            if rc1 != 0:
                failures.append(f"Unset HOME failed when BIN & LEASE_DIR explicitly set: rc={rc1}, err={err1!r}")
            # When HOME is needed (HEADLESS_LEASE_DIR unset) and HOME is unset -> must fail nonzero (never touch real HOME)
            env_need_home = fixtures.build_isolated_env(
                root, extra={"HEADLESS_EXEC_BIN": str(spy)}, unset_keys=("HOME",),
            )
            rc2, _, _, _, _ = _run_subprocess([str(wrapper_exec), "--help"], env=env_need_home, timeout=5.0)
            if rc2 == 0:
                failures.append("Expected nonzero failure when HOME is unset and default LEASE_DIR needs HOME")
            observed = {"rc_explicit_no_home": rc1, "rc_needed_no_home": rc2}

        elif case_id == "W1.quiet_failing_reap_before_invalid_separator":
            spy = fixtures.stage_w1_spy_bin(
                root / "spy", spy_log=spy_log, exit_codes=[1],
                stdout_per_call=["NOISY_STDOUT\n"], stderr_per_call=["NOISY_STDERR\n"],
            )
            ld = root / "leases"
            env = fixtures.build_isolated_env(root, extra={"HEADLESS_EXEC_BIN": str(spy), "HEADLESS_LEASE_DIR": str(ld)})
            rc, out, err, _, sut_pid = _run_subprocess([str(wrapper_exec), "--idle-timeout", "10", "/bin/true"], env=env, timeout=5.0)
            exp_warn = fixtures.W1_WARN_UNRESOLVED_FMT % str(ld)
            if rc != 2:
                failures.append(f"Expected rc=2, got {rc}")
            if "NOISY_STDOUT" in out or "NOISY_STDERR" in err:
                failures.append("Reap stdout/stderr was not suppressed")
            if err != exp_warn + fixtures.W1_ERR_MISSING_SEP:
                failures.append(f"Expected exact warning+separator error, got {err!r}")
            observed = {"rc": rc, "stderr": err}

        elif case_id == "W1.missing_separator_and_missing_command":
            spy = fixtures.stage_w1_spy_bin(root / "spy", spy_log=spy_log, exit_codes=[0, 0])
            ld = root / "leases"
            env = fixtures.build_isolated_env(root, extra={"HEADLESS_EXEC_BIN": str(spy), "HEADLESS_LEASE_DIR": str(ld)})
            rc1, _, err1, _, sut_pid = _run_subprocess([str(wrapper_exec), "--idle-timeout", "5"], env=env, timeout=5.0)
            rc2, _, err2, _, _ = _run_subprocess([str(wrapper_exec), "--"], env=env, timeout=5.0)
            if rc1 != 2 or err1 != fixtures.W1_ERR_MISSING_SEP:
                failures.append(f"Missing separator error mismatch: rc={rc1}, err={err1!r}")
            if rc2 != 2 or err2 != fixtures.W1_ERR_MISSING_CMD:
                failures.append(f"Missing command error mismatch: rc={rc2}, err={err2!r}")
            observed = {"rc1": rc1, "rc2": rc2}

        elif case_id == "W1.extra_flags_repeated_and_lease_dir_separation":
            spy = fixtures.stage_w1_spy_bin(root / "spy", spy_log=spy_log, exit_codes=[0, 0])
            ld_start = root / "startup_leases"
            ld_run = root / "run_leases"
            env = fixtures.build_isolated_env(root, extra={"HEADLESS_EXEC_BIN": str(spy), "HEADLESS_LEASE_DIR": str(ld_start)})
            rc, _, err, _, sut_pid = _run_subprocess(
                [str(wrapper_exec), "--lease-dir", str(ld_run), "--idle-timeout", "42", "--", "/bin/true"], env=env, timeout=5.0,
            )
            calls = fixtures.read_spy_log(spy_log)
            if rc != 0 or len(calls) != 2:
                failures.append(f"rc={rc}, calls={calls!r}")
            else:
                if calls[0]["argv"] != ["--reap-stale-leases", "--lease-dir", str(ld_start)]:
                    failures.append(f"Startup reap redirected by extra flag: {calls[0]['argv']!r}")
                exp = ["--lease-dir", str(ld_start), "--idle-timeout", "180", "--wall-timeout", "900", "--env-mode", "baseline", "--lease-dir", str(ld_run), "--idle-timeout", "42", "--", "/bin/true"]
                if calls[1]["argv"] != exp:
                    failures.append(f"Repeated extra flags ordering mismatch: {calls[1]['argv']!r} != {exp!r}")
            observed = {"rc": rc, "calls": calls}

        elif case_id == "W1.argv_boundaries_spaces_verbs_and_tail_dashes":
            spy = fixtures.stage_w1_spy_bin(root / "spy", spy_log=spy_log, exit_codes=[0, 0])
            ld = root / "leases"
            env = fixtures.build_isolated_env(root, extra={"HEADLESS_EXEC_BIN": str(spy), "HEADLESS_LEASE_DIR": str(ld)})
            cmd_vec = ["hook", "arg with spaces", "--", "run", "reap-stale-leases"]
            rc, _, _, _, sut_pid = _run_subprocess([str(wrapper_exec), *cmd_vec], env=env, timeout=5.0)
            calls = fixtures.read_spy_log(spy_log)
            if rc != 0 or len(calls) != 2 or calls[1]["argv"][-len(cmd_vec):] != cmd_vec:
                failures.append(f"NUL-safe argv boundaries broken: calls={calls!r}")
            observed = {"rc": rc, "calls": calls}

        elif case_id == "W1.missing_and_denied_bin_exec_errors":
            ld = root / "leases"
            missing_bin = root / "no_such_bin"
            denied = root / "denied_bin"
            denied.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            denied.chmod(0o644)

            ref_root = root / "ref_w1"
            ref_wrapper = fixtures.stage_wrapper_copy(target.wrapper_path, ref_root / "bin", "headless-run")
            ref_ld = ref_root / "leases"
            ref_missing = ref_root / "no_such_bin"
            ref_denied = ref_root / "denied_bin"
            ref_denied.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            ref_denied.chmod(0o644)

            def _norm_w1_stream(text: str, subs: Sequence[tuple[Path, str]]) -> str:
                pairs: list[tuple[str, str]] = []
                seen_keys: set[str] = set()
                for path_obj, token in subs:
                    for cand in (str(path_obj.resolve()), str(path_obj)):
                        if cand and cand not in seen_keys:
                            seen_keys.add(cand)
                            pairs.append((cand, token))
                pairs.sort(key=lambda kv: len(kv[0]), reverse=True)
                out_text = text
                for raw_path, token in pairs:
                    out_text = out_text.replace(raw_path, token)
                return out_text

            sut_subs = [
                (wrapper_exec, "<WRAPPER>"),
                (missing_bin, "<MISSING_BIN>"),
                (denied, "<DENIED_BIN>"),
                (ld, "<LEASE_DIR>"),
            ]
            ref_subs = [
                (ref_wrapper, "<WRAPPER>"),
                (ref_missing, "<MISSING_BIN>"),
                (ref_denied, "<DENIED_BIN>"),
                (ref_ld, "<LEASE_DIR>"),
            ]
            env_miss = fixtures.build_isolated_env(root, extra={"HEADLESS_EXEC_BIN": str(missing_bin), "HEADLESS_LEASE_DIR": str(ld)})
            env_den = fixtures.build_isolated_env(root, extra={"HEADLESS_EXEC_BIN": str(denied), "HEADLESS_LEASE_DIR": str(ld)})
            ref_env_miss = fixtures.build_isolated_env(ref_root, extra={"HEADLESS_EXEC_BIN": str(ref_missing), "HEADLESS_LEASE_DIR": str(ref_ld)})
            ref_env_den = fixtures.build_isolated_env(ref_root, extra={"HEADLESS_EXEC_BIN": str(ref_denied), "HEADLESS_LEASE_DIR": str(ref_ld)})

            arms_obs: dict[str, Any] = {}
            rc_miss = -1
            rc_den = -1
            err_miss = ""
            err_den = ""
            for arm_name, argv_tail in (
                ("reap", ["--reap"]),
                ("exec_direct", ["/bin/true"]),
                ("exec_bare_sep", ["--", "/bin/true"]),
                ("exec_extra_flags", ["--idle-timeout", "5", "--", "/bin/true"]),
            ):
                for bin_kind, sut_env, ref_env in (
                    ("missing", env_miss, ref_env_miss),
                    ("denied", env_den, ref_env_den),
                ):
                    rc_s, out_s, err_s, _, pid_s = _run_subprocess([str(wrapper_exec), *argv_tail], env=sut_env, timeout=5.0)
                    rc_r, out_r, err_r, _, pid_r = _run_subprocess([str(ref_wrapper), *argv_tail], env=ref_env, timeout=5.0)
                    if sut_pid is None:
                        sut_pid = pid_s
                    if arm_name == "reap" and bin_kind == "missing":
                        rc_miss, err_miss = rc_s, err_s
                    elif arm_name == "reap" and bin_kind == "denied":
                        rc_den, err_den = rc_s, err_s
                    out_s_norm = _norm_w1_stream(out_s, sut_subs)
                    out_r_norm = _norm_w1_stream(out_r, ref_subs)
                    err_s_norm = _norm_w1_stream(err_s, sut_subs)
                    err_r_norm = _norm_w1_stream(err_r, ref_subs)
                    if rc_s == 0 or rc_s != rc_r:
                        failures.append(
                            f"{arm_name}/{bin_kind}: rc={rc_s} != verified private W1 rc={rc_r} (stderr={err_s_norm!r} vs {err_r_norm!r})"
                        )
                    if out_s_norm != out_r_norm:
                        failures.append(
                            f"{arm_name}/{bin_kind}: stdout mismatch {out_s_norm!r} != {out_r_norm!r}"
                        )
                    if not err_s_norm.strip() or err_s_norm != err_r_norm:
                        failures.append(
                            f"{arm_name}/{bin_kind}: stderr mismatch {err_s_norm!r} != {err_r_norm!r}"
                        )
                    arms_obs[f"{arm_name}_{bin_kind}"] = {
                        "rc": rc_s,
                        "ref_rc": rc_r,
                        "stdout": out_s_norm,
                        "stderr": err_s_norm,
                        "pid": pid_s,
                        "ref_pid": pid_r,
                        "exe_sha256": exe_sha,
                        "ref_wrapper_sha256": target.wrapper_sha256,
                    }
            observed = {
                "rc_missing": rc_miss,
                "rc_denied": rc_den,
                "err_missing": err_miss,
                "err_denied": err_den,
                "arms": arms_obs,
            }

        elif case_id == "W1.real_staged_engine_run_and_reap":
            ld = root / "real_leases"
            receipt = root / "w1_receipt.json"
            if target.mode == "rust_client":
                engine_bin = root / "home" / ".local" / "bin" / "headless-exec"
            else:
                engine_bin = fixtures.stage_python_launcher(root / "bin", target.reference_dir / "headless_exec.py", "headless-exec")
            env = fixtures.build_isolated_env(root, extra={"HEADLESS_EXEC_BIN": str(engine_bin), "HEADLESS_LEASE_DIR": str(ld)})
            rc, out, err, _, sut_pid = _run_subprocess(
                [str(wrapper_exec), "--receipt", str(receipt), "--", "/bin/echo", "w1-ok"], env=env, timeout=5.0,
            )
            if rc != 0 or out != "w1-ok\n":
                failures.append(f"Staged W1 run failed: rc={rc}, out={out!r}, err={err!r}")
            r_fail, r_data = oracles.check_receipt_v1(receipt, outcome="completed", exit_code=0)
            failures.extend(r_fail)
            rc_reap, out_reap, _, _, _ = _run_subprocess([str(wrapper_exec), "--reap"], env=env, timeout=5.0)
            s_fail, summary = oracles.check_reap_summary(out_reap, rc_reap, expected_rc=0, expected_unresolved_len=0)
            failures.extend(s_fail)
            observed = {"rc": rc, "receipt": r_data, "reap": summary}

        else:
            failures.append(f"Unknown W1 extra case: {case_id}")

        if failures:
            observed["failures"] = failures
        return _make_record(
            case_id=case_id, variant_key=variant_key, backend="native", lane="extra",
            exe_sha256=exe_sha, pid=sut_pid, observed=observed,
            checked=[f"{case_id}:{variant_key}"], verdict="pass" if not failures else "fail",
            scratch_root=root,
        )


def _run_cli_extra_case(target: TargetSpec, case_id: str, variant_key: str) -> dict[str, Any]:
    with fixtures.ResourceGuard() as guard:
        root = guard.mkdtemp("hconf_cli_")
        env = fixtures.build_isolated_env(root)
        failures: list[str] = []
        observed: dict[str, Any] = {}
        sut_pid: int | None = None
        exe_sha = ""

        if case_id == "CLI.pi_rewrite_inline_cmd_flag":
            bin_dir = root / "bin"
            spy_log = root / "rtk_spy.jsonl"
            fixtures.stage_hook_shims(bin_dir, rtk_output="rtk cargo test -p foo", spy_log=spy_log)
            env_h = fixtures.build_isolated_env(root, path_prefix=bin_dir)
            argv1, exe_sha = target.hook_argv(["rewrite", "--cmd=cargo test -p foo"])
            rc1, out1, err1, _, sut_pid = _run_subprocess(argv1, env=env_h, timeout=5.0)
            argv2, _ = target.hook_argv(["rewrite", "--cmd=git status"])
            rc2, out2, err2, _, _ = _run_subprocess(argv2, env=env_h, timeout=5.0)
            if rc1 != 0 or out1 != oracles.EXPECTED_BUFFERED_RTK_CARGO + "\n":
                failures.append(f"Pi --cmd rewrite failed: rc={rc1}, out={out1!r}, err={err1!r}")
            if rc2 != 1 or out2 != "":
                failures.append(f"Pi --cmd passthrough failed: rc={rc2}, out={out2!r}")
            observed = {"rc1": rc1, "out1": out1, "rc2": rc2}

        elif case_id == "CLI.rtk_exit_codes_0_3_error_and_timeout":
            for label, code, out_txt, sleep_s, expected in (
                ("rc0", 0, "rtk cargo test -p foo", 0.0, oracles.EXPECTED_BUFFERED_RTK_CARGO + "\n"),
                ("rc3", 3, "rtk cargo test -p foo", 0.0, oracles.EXPECTED_BUFFERED_RTK_CARGO + "\n"),
                ("rc1_failopen", 1, "rtk cargo test -p foo", 0.0, "headless-run -- cargo test -p foo\n"),
                ("empty_failopen", 0, "", 0.0, "headless-run -- cargo test -p foo\n"),
                ("timeout_failopen", 0, "rtk cargo test -p foo", 2.1, "headless-run -- cargo test -p foo\n"),
            ):
                bdir = root / f"bin_{label}"
                fixtures.stage_hook_shims(bdir, rtk_output=out_txt, rtk_exit_code=code, rtk_sleep_s=sleep_s)
                argv, exe_sha = target.hook_argv(["rewrite", "--cmd=cargo test -p foo"])
                rc, out, err, _, sut_pid = _run_subprocess(
                    argv, env=fixtures.build_isolated_env(root, path_prefix=bdir), timeout=5.0,
                )
                if rc != 0 or out != expected:
                    failures.append(f"{label}: rc={rc}, out={out!r} != {expected!r}")
            observed = {"checked": ["rc0", "rc3", "rc1_failopen", "empty_failopen", "timeout_failopen"]}

        elif case_id == "CLI.set_env_invalid_after_prep_is_argument_error_2":
            receipt = root / "argerr.json"
            argv, exe_sha = target.exec_argv(["--set-env", "INVALID_NO_EQUALS", "--receipt", str(receipt), "--", "/bin/true"])
            rc, out, err, _, sut_pid = _run_subprocess(argv, env=env, timeout=5.0)
            if rc != 2:
                failures.append(f"Expected rc=2, got {rc}")
            r_fail, r_data = oracles.check_receipt_v1(receipt, outcome="argument_error", exit_code=2, expect_pid_none=True)
            failures.extend(r_fail)
            observed = {"rc": rc, "receipt": r_data}

        elif case_id == "CLI.clean_path_without_clean_mode_rejected":
            argv, exe_sha = target.exec_argv(["--clean-path", "/usr/bin:/bin", "--", "/bin/true"])
            rc, out, err, _, sut_pid = _run_subprocess(argv, env=env, timeout=5.0)
            if rc != 2:
                failures.append(f"Expected rc=2, got {rc}")
            observed = {"rc": rc, "stderr": err}

        elif case_id == "CLI.release_binary_rejects_fixture_fd":
            marker = root / "fixture_fd_launched.marker"
            tripwire = root / "fixture_fd_tripwire.sh"
            tripwire.write_text(
                f"#!/bin/sh\nprintf launched > {fixtures._sh_quote(str(marker))}\n",
                encoding="utf-8",
            )
            tripwire.chmod(0o755)
            argv, exe_sha = target.exec_argv(["--fixture-fd", "9", "--", str(tripwire)])
            rc, out, err, _, sut_pid = _run_subprocess(argv, env=env, timeout=5.0)
            if rc != 2:
                failures.append(f"Production CLI must reject --fixture-fd with rc=2, got {rc}")
            if out != "":
                failures.append(f"Production CLI --fixture-fd rejection must emit empty stdout, got {out!r}")
            if marker.exists():
                failures.append("Production CLI launched command despite --fixture-fd rejection")
            if target.mode == "rust_client":
                expected_err = "[headless-exec] argument error: unrecognized arguments: --fixture-fd\n"
                if err != expected_err:
                    failures.append(
                        f"Production Rust CLI must reject --fixture-fd as unknown option "
                        f"(expected {expected_err!r}, got {err!r})"
                    )
            else:
                expected_tail = "headless_exec.py: error: unrecognized arguments: --fixture-fd\n"
                if not err.startswith("usage: headless_exec.py ") or not err.endswith(expected_tail):
                    failures.append(
                        f"Pinned Python CLI must reject --fixture-fd via argparse "
                        f"(expected usage + {expected_tail!r}, got {err!r})"
                    )
            observed = {
                "rc": rc,
                "stdout": out,
                "stderr": err,
                "launched": marker.exists(),
            }

        elif case_id == "CLI.subcommand_run_and_double_dash_escape":
            run_receipt = root / "run_subcmd_receipt.json"
            argv_run, exe_sha = target.exec_argv(
                ["--receipt", str(run_receipt), "--", "/bin/echo", "sub-ok"],
                subcommand="run",
            )
            rc, out, err, _, sut_pid = _run_subprocess(argv_run, env=env, timeout=5.0)
            if rc != 0 or out != "sub-ok\n" or err != "":
                failures.append(f"run subcommand failed: rc={rc}, out={out!r}, err={err!r}")
            r_fail, r_data = oracles.check_receipt_v1(run_receipt, outcome="completed", exit_code=0)
            failures.extend(r_fail)
            invocations: list[dict[str, Any]] = [
                {
                    "entry": "run",
                    "exe_sha256": exe_sha,
                    "pid": sut_pid,
                    "rc": rc,
                    "stdout": out,
                    "stderr": err,
                    "receipt_outcome": r_data.get("outcome") if isinstance(r_data, dict) else None,
                }
            ]

            marker_bin = root / "reserved_path_bin"
            marker_bin.mkdir(parents=True, exist_ok=True)
            marker_dir = root / "reserved_markers"
            marker_dir.mkdir(parents=True, exist_ok=True)
            for reserved_name in ("run", "hook", "reap-stale-leases"):
                marker_file = marker_dir / f"{reserved_name}.txt"
                script = marker_bin / reserved_name
                script.write_text(
                    "#!/bin/sh\n"
                    f"printf 'marker:%s:%s\\n' '{reserved_name}' \"$1\" > {fixtures._sh_quote(str(marker_file))}\n"
                    f"printf 'reserved:%s:%s\\n' '{reserved_name}' \"$1\"\n",
                    encoding="utf-8",
                )
                script.chmod(0o755)
            env_res = fixtures.build_isolated_env(root, path_prefix=marker_bin)
            for reserved_name in ("run", "hook", "reap-stale-leases"):
                arg_tok = f"payload-{reserved_name}"
                marker_file = marker_dir / f"{reserved_name}.txt"
                argv_res, sha_res = target.exec_argv(["--", reserved_name, arg_tok])
                rc_r, out_r, err_r, _, pid_r = _run_subprocess(argv_res, env=env_res, timeout=5.0)
                exp_out = f"reserved:{reserved_name}:{arg_tok}\n"
                exp_marker = f"marker:{reserved_name}:{arg_tok}\n"
                marker_text = marker_file.read_text(encoding="utf-8") if marker_file.is_file() else None
                if rc_r != 0 or out_r != exp_out or err_r != "":
                    failures.append(
                        f"literal -- {reserved_name} failed: rc={rc_r}, out={out_r!r} != {exp_out!r}, err={err_r!r}"
                    )
                if marker_text != exp_marker:
                    failures.append(
                        f"literal -- {reserved_name} marker mismatch: got {marker_text!r} != {exp_marker!r}"
                    )
                invocations.append(
                    {
                        "entry": f"escape:{reserved_name}",
                        "exe_sha256": sha_res,
                        "pid": pid_r,
                        "rc": rc_r,
                        "stdout": out_r,
                        "stderr": err_r,
                        "marker": marker_text,
                    }
                )
            observed = {"rc": rc, "receipt": r_data, "invocations": invocations}

        elif case_id == "CLI.subcommand_reap_stale_leases":
            ld = root / "empty_leases"
            ld.mkdir()
            argv_reap, exe_sha = target.exec_argv(["--lease-dir", str(ld)], subcommand="reap-stale-leases")
            rc, out, err, _, sut_pid = _run_subprocess(argv_reap, env=env, timeout=5.0)
            s_fail, summary = oracles.check_reap_summary(
                out,
                rc,
                expected_rc=0,
                expected_reaped_len=0,
                expected_active_len=0,
                expected_recycled_len=0,
                expected_unresolved_len=0,
            )
            failures.extend(s_fail)
            if err != "":
                failures.append(f"Unexpected stderr from reap-stale-leases: {err!r}")
            observed = {
                "rc": rc,
                "stdout": out,
                "stderr": err,
                "summary": summary,
                "invocations": [
                    {
                        "entry": "reap-stale-leases",
                        "exe_sha256": exe_sha,
                        "pid": sut_pid,
                        "rc": rc,
                    }
                ],
            }

        elif case_id == "CLI.subcommand_hook_and_alias_headless_hook":
            expected_line = oracles.EXPECTED_BUFFERED_RTK_CARGO + "\n"
            bin_verb = root / "shims_verb"
            spy_verb = root / "rtk_verb.jsonl"
            fixtures.stage_hook_shims(bin_verb, rtk_output="rtk cargo test -p foo", spy_log=spy_verb)
            argv_verb, exe_sha = target.hook_argv(["rewrite", "--cmd=cargo test -p foo"])
            rc_v, out_v, err_v, _, sut_pid = _run_subprocess(
                argv_verb,
                env=fixtures.build_isolated_env(root, path_prefix=bin_verb),
                timeout=5.0,
            )
            calls_v = fixtures.read_spy_log(spy_verb)
            if rc_v != 0 or out_v != expected_line or err_v != "":
                failures.append(f"hook verb failed: rc={rc_v}, out={out_v!r} != {expected_line!r}, err={err_v!r}")
            if [c["argv"] for c in calls_v] != [["rewrite", "cargo test -p foo"]]:
                failures.append(f"hook verb rtk spy mismatch: {calls_v!r}")

            alias_dir = root / "alias_bin"
            if alias_dir.exists():
                failures.append(f"alias staging directory already existed: {alias_dir}")
            if target.mode == "rust_client":
                assert target.release_bin is not None and target.release_sha256 is not None
                aliases = fixtures.stage_rust_aliases(alias_dir, target.release_bin)
                alias_exec = aliases["headless-hook"]
                if not alias_exec.is_symlink() or os.readlink(alias_exec) != "headless-exec":
                    failures.append(f"headless-hook alias is not relative symlink to headless-exec: {alias_exec}")
                alias_sha = fixtures.sha256_file(alias_exec)
                if alias_sha != target.release_sha256:
                    failures.append(f"headless-hook alias SHA mismatch: {alias_sha} != {target.release_sha256}")
            else:
                hook_script = target.reference_dir / "headless_hook.py"
                alias_exec = fixtures.stage_python_launcher(alias_dir, hook_script, "headless-hook")
                alias_sha = fixtures.sha256_file(alias_exec)
                script_sha = fixtures.sha256_file(hook_script)
                if script_sha != target.reference_info["hashes"]["headless_hook.py"]:
                    failures.append(f"headless_hook.py SHA mismatch: {script_sha}")

            bin_alias = root / "shims_alias"
            spy_alias = root / "rtk_alias.jsonl"
            fixtures.stage_hook_shims(bin_alias, rtk_output="rtk cargo test -p foo", spy_log=spy_alias)
            rc_a, out_a, err_a, _, pid_a = _run_subprocess(
                [str(alias_exec), "rewrite", "--cmd=cargo test -p foo"],
                env=fixtures.build_isolated_env(root, path_prefix=bin_alias),
                timeout=5.0,
            )
            calls_a = fixtures.read_spy_log(spy_alias)
            if rc_a != 0 or out_a != expected_line or err_a != "":
                failures.append(
                    f"headless-hook alias failed: rc={rc_a}, out={out_a!r} != {expected_line!r}, err={err_a!r}"
                )
            if [c["argv"] for c in calls_a] != [["rewrite", "cargo test -p foo"]]:
                failures.append(f"headless-hook alias rtk spy mismatch: {calls_a!r}")
            observed = {
                "rc": rc_a,
                "invocations": [
                    {
                        "entry": "hook_verb",
                        "exe_sha256": exe_sha,
                        "pid": sut_pid,
                        "rc": rc_v,
                        "stdout": out_v,
                        "stderr": err_v,
                        "rtk_calls": calls_v,
                    },
                    {
                        "entry": "alias_headless_hook",
                        "exe_sha256": alias_sha,
                        "pid": pid_a,
                        "rc": rc_a,
                        "stdout": out_a,
                        "stderr": err_a,
                        "rtk_calls": calls_a,
                    },
                ],
            }
        else:
            failures.append(f"Unknown CLI extra case: {case_id}")

        if failures:
            observed["failures"] = failures
        return _make_record(
            case_id=case_id, variant_key=variant_key, backend="native", lane="extra",
            exe_sha256=exe_sha, pid=sut_pid, observed=observed,
            checked=[f"{case_id}:{variant_key}"], verdict="pass" if not failures else "fail",
            scratch_root=root,
        )


_CTRL_STREAM_TAIL_LIMIT = 2048
_CTRL_TREE_BYTE_LIMIT = 4 * 1024 * 1024
_CTRL_STACK_BYTE_LIMIT = 256 * 1024
_CTRL_SAFE_CENSUS_KEYS = frozenset({
    "pid", "ppid", "pgid", "uid", "start_utc", "state", "cpu_pct", "elapsed", "basename",
})
_CTRL_TREE_ROOT_KEYS = frozenset({"members", "truncated"})


def _ctrl_normalize_paths(text: str, roots: Sequence[Path]) -> str:
    prefixes: list[str] = []
    seen: set[str] = set()
    for r in roots:
        for cand in (str(r.resolve()), str(r)):
            if cand and cand not in seen:
                seen.add(cand)
                prefixes.append(cand)
    prefixes.sort(key=len, reverse=True)
    out = text
    for pref in prefixes:
        if pref in out:
            out = out.replace(pref, "<SCRATCH_ROOT>")
    return out


def _ctrl_clip_tail(raw_bytes: bytes, roots: Sequence[Path], limit: int = _CTRL_STREAM_TAIL_LIMIT) -> tuple[str, int, bool]:
    full_len = len(raw_bytes)
    norm_text = _ctrl_normalize_paths(raw_bytes.decode("utf-8", errors="replace"), roots)
    norm_bytes = norm_text.encode("utf-8")
    if len(norm_bytes) <= limit:
        return norm_text, full_len, False
    tail_bytes = norm_bytes[-limit:]
    idx = 0
    while idx < len(tail_bytes) and (tail_bytes[idx] & 0xC0) == 0x80:
        idx += 1
    return tail_bytes[idx:].decode("utf-8", errors="replace"), full_len, True


def _ctrl_extract_warnings(stderr_text: str, roots: Sequence[Path]) -> list[str]:
    norm = _ctrl_normalize_paths(stderr_text, roots)
    warnings: list[str] = []
    for line in norm.splitlines():
        s = line.strip()
        if not s:
            continue
        if "[headless-exec]" in s or "warning" in s.lower() or "unavailable" in s.lower():
            encoded = s.encode("utf-8")
            if len(encoded) > 512:
                cut = encoded[:512]
                while cut and (cut[-1] & 0xC0) == 0x80:
                    cut = cut[:-1]
                s = cut.decode("utf-8", errors="replace")
            warnings.append(s)
            if len(warnings) >= 16:
                break
    return warnings


def _ctrl_exec_capture(
    argv: list[str],
    *,
    env: Mapping[str, str],
    timeout: float,
    guard: fixtures.ResourceGuard,
) -> tuple[int | None, bytes, bytes, float, int | None, bool, str | None]:
    start = time.monotonic()
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=dict(env),
        )
    except OSError as exc:
        return None, b"", b"", round(time.monotonic() - start, 4), None, False, f"spawn failed: {exc.strerror or exc}"
    pid = proc.pid
    guard.track_proc(proc)
    try:
        out_b, err_b = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        try:
            proc.kill()
        except OSError:
            pass
        try:
            out2, err2 = proc.communicate(timeout=2.0)
        except (subprocess.TimeoutExpired, OSError):
            out2, err2 = b"", b""
        part_out = exc.stdout if isinstance(exc.stdout, bytes) else (exc.stdout.encode("utf-8", errors="replace") if isinstance(exc.stdout, str) else b"")
        part_err = exc.stderr if isinstance(exc.stderr, bytes) else (exc.stderr.encode("utf-8", errors="replace") if isinstance(exc.stderr, str) else b"")
        return (
            None,
            part_out + (out2 or b""),
            part_err + (err2 or b""),
            round(time.monotonic() - start, 4),
            pid,
            True,
            f"subprocess timed out after {timeout:.2f}s",
        )
    except OSError as exc:
        return proc.poll(), b"", b"", round(time.monotonic() - start, 4), pid, False, f"subprocess I/O error: {exc.strerror or exc}"
    return proc.returncode, out_b or b"", err_b or b"", round(time.monotonic() - start, 4), pid, False, None


def _ctrl_inspect_receipt_fields(receipt_path: Path, r_fail: Sequence[str], r_data: Any) -> dict[str, Any]:
    try:
        os.lstat(receipt_path)
        present = True
    except OSError:
        present = False

    if not present:
        parse_status = "missing"
    elif r_data is None:
        parse_status = "parse_error"
    elif r_fail:
        parse_status = "parsed_with_errors"
    else:
        parse_status = "valid"

    outcome: str | None = None
    exit_code: int | None = None
    f_status: str | None = None
    f_reason: str | None = None
    f_cleanup: str | None = None
    tree_loc: bool | None = None
    stack_loc: bool | None = None

    if isinstance(r_data, Mapping):
        raw_out = r_data.get("outcome")
        if isinstance(raw_out, str):
            outcome = raw_out
        raw_ec = r_data.get("exit_code")
        if isinstance(raw_ec, int) and not isinstance(raw_ec, bool):
            exit_code = raw_ec
        diag = r_data.get("diagnostics")
        if isinstance(diag, Mapping):
            forensics = diag.get("forensics")
            if isinstance(forensics, Mapping):
                raw_st = forensics.get("status")
                if isinstance(raw_st, str):
                    f_status = raw_st
                raw_rsn = forensics.get("reason")
                if isinstance(raw_rsn, str):
                    f_reason = raw_rsn
                raw_cln = forensics.get("cleanup")
                if isinstance(raw_cln, str):
                    f_cleanup = raw_cln
                tp = forensics.get("tree_path")
                tree_loc = isinstance(tp, str) and bool(tp.strip())
                sp = forensics.get("stack_path")
                stack_loc = isinstance(sp, str) and bool(sp.strip())

    return {
        "receipt_present": present,
        "receipt_parse_status": parse_status,
        "receipt_outcome": outcome,
        "receipt_exit_code": exit_code,
        "forensics_status": f_status,
        "forensics_reason": f_reason,
        "forensics_cleanup": f_cleanup,
        "tree_locator_present": tree_loc,
        "stack_locator_present": stack_loc,
    }


def _ctrl_open_private_evidence(
    raw_path: Any,
    fdir: Path,
    expected_name: str,
) -> tuple[int | None, int | None, os.stat_result | None, os.stat_result | None, str | None, str | None]:
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None, None, None, None, None, f"Invalid or missing {expected_name} locator"
    p = Path(raw_path)
    if not p.is_absolute() or ".." in p.parts or p.name != expected_name:
        return None, None, None, None, None, f"Refused non-confined {expected_name} path"
    run_dir = p.parent
    run_name = run_dir.name
    if not run_name or "/" in run_name or not run_name.startswith("headless-forensics-"):
        return None, None, None, None, None, f"Refused {expected_name} outside private headless-forensics-* run dir"
    try:
        fdir_real = fdir.resolve()
        if run_dir.parent.resolve() != fdir_real:
            return None, None, None, None, None, f"Refused {expected_name} outside private forensic root"
    except OSError as exc:
        return None, None, None, None, None, f"Failed resolving forensic root: {exc.strerror or exc}"

    fdir_fd: int | None = None
    dir_fd: int | None = None
    file_fd: int | None = None
    try:
        fdir_fd = os.open(str(fdir_real), os.O_RDONLY | os.O_DIRECTORY)
        dir_fd = os.open(run_name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fdir_fd)
        st_dir = os.fstat(dir_fd)
        if not stat.S_ISDIR(st_dir.st_mode) or st_dir.st_uid != os.geteuid():
            raise OSError(errno.EACCES, "private run dir is not an owned directory")
        file_fd = os.open(expected_name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=dir_fd)
        st_file = os.fstat(file_fd)
        if not stat.S_ISREG(st_file.st_mode) or st_file.st_uid != os.geteuid():
            raise OSError(errno.EACCES, f"{expected_name} is not an owned regular file")
        rel = p.resolve().relative_to(fdir_real)
        if rel.parts != (run_name, expected_name):
            raise ValueError("resolved path escaped private run dir")
        ret_dir_fd, ret_file_fd = dir_fd, file_fd
        dir_fd = None
        file_fd = None
        return ret_dir_fd, ret_file_fd, st_dir, st_file, run_name, None
    except (OSError, ValueError) as exc:
        return None, None, None, None, None, f"Failed safe open of {expected_name}: {exc}"
    finally:
        for fd in (file_fd, dir_fd, fdir_fd):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass


def _ctrl_check_pgid_gone_readonly(pgid: int) -> tuple[bool, int | None, str | None]:
    ps_bin = shutil.which("ps") or "/bin/ps"
    try:
        proc = subprocess.run(
            [ps_bin, "-A", "-o", "pid=,pgid=,uid="],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=2.0,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, None, f"ps census for pgid check failed: {exc}"
    if proc.returncode != 0:
        return False, None, f"ps census returned rc={proc.returncode}"
    my_uid = os.geteuid()
    survivors = 0
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        try:
            _pid = int(parts[0])
            row_pgid = int(parts[1])
            row_uid = int(parts[2])
        except ValueError:
            continue
        if row_pgid == pgid and row_uid == my_uid:
            survivors += 1
    if survivors > 0:
        return False, survivors, f"Owned workload pgid={pgid} still has {survivors} live process(es) before cleanup"
    return True, 0, None


def _ctrl_read_and_validate_tree(
    raw_tp: Any,
    fdir: Path,
    *,
    check_strict_caps: bool = False,
    receipt_data: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any], tuple[str, int, int] | None, list[str]]:
    errors: list[str] = []
    meta: dict[str, Any] = {}
    identity: tuple[str, int, int] | None = None
    dir_fd, file_fd, st_dir, st_file, run_name, open_err = _ctrl_open_private_evidence(raw_tp, fdir, "tree.json")
    if open_err is not None or dir_fd is None or file_fd is None or st_dir is None or st_file is None or run_name is None:
        errors.append(open_err or "Unable to open tree.json safely")
        return None, meta, None, errors

    try:
        identity = (run_name, st_file.st_dev, st_file.st_ino)
        meta["run_dir_mode"] = oct(stat.S_IMODE(st_dir.st_mode))
        meta["tree_mode"] = oct(stat.S_IMODE(st_file.st_mode))
        meta["tree_size"] = st_file.st_size
        chunks: list[bytes] = []
        total = 0
        while True:
            try:
                chunk = os.read(file_fd, 65536)
            except OSError as exc:
                errors.append(f"Failed reading tree.json: {exc.strerror or exc}")
                return None, meta, identity, errors
            if not chunk:
                break
            total += len(chunk)
            if total > _CTRL_TREE_BYTE_LIMIT:
                errors.append(f"tree.json exceeded {_CTRL_TREE_BYTE_LIMIT} byte safety limit")
                return None, meta, identity, errors
            chunks.append(chunk)
        raw_bytes = b"".join(chunks)
    finally:
        try:
            os.close(file_fd)
        except OSError:
            pass
        try:
            os.close(dir_fd)
        except OSError:
            pass

    try:
        tree_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        errors.append(f"tree.json invalid UTF-8: {exc}")
        return None, meta, identity, errors
    try:
        tree_obj = json.loads(tree_text)
    except json.JSONDecodeError as exc:
        errors.append(f"tree.json invalid JSON: {exc}")
        return None, meta, identity, errors
    if not isinstance(tree_obj, dict):
        errors.append("tree.json root is not a JSON object")
        return None, meta, identity, errors
    members = tree_obj.get("members")
    if not isinstance(members, list):
        errors.append("tree.json members is not a list")
        return None, meta, identity, errors
    meta["member_count"] = len(members)
    if len(members) > 256:
        errors.append("tree.json exceeded 256 member cap")

    if check_strict_caps:
        if stat.S_IMODE(st_dir.st_mode) != 0o700:
            errors.append(f"forensic run dir mode {oct(stat.S_IMODE(st_dir.st_mode))} != 0o700")
        if stat.S_IMODE(st_file.st_mode) != 0o600:
            errors.append(f"tree.json mode {oct(stat.S_IMODE(st_file.st_mode))} != 0o600")
        if set(tree_obj.keys()) != _CTRL_TREE_ROOT_KEYS or not isinstance(tree_obj.get("truncated"), bool):
            errors.append(f"tree.json top-level schema mismatch: keys={sorted(tree_obj.keys())}")
        if not members:
            errors.append("tree.json members list is empty")

        receipt_pid = receipt_data.get("pid") if isinstance(receipt_data, Mapping) else None
        receipt_pgid = receipt_data.get("pgid") if isinstance(receipt_data, Mapping) else None
        valid_leader = (
            isinstance(receipt_pid, int) and not isinstance(receipt_pid, bool) and receipt_pid > 1
            and isinstance(receipt_pgid, int) and not isinstance(receipt_pgid, bool) and receipt_pgid > 1
            and receipt_pid == receipt_pgid
            and receipt_pgid != os.getpid()
            and receipt_pgid != os.getpgrp()
        )
        if not valid_leader:
            errors.append(f"Invalid smoke leader identity in receipt: pid={receipt_pid!r}, pgid={receipt_pgid!r}")

        my_uid = os.geteuid()
        leader_present = False
        safe_fields_ok = True
        for idx, row in enumerate(members):
            if not isinstance(row, dict) or set(row.keys()) != _CTRL_SAFE_CENSUS_KEYS:
                safe_fields_ok = False
                errors.append(
                    f"tree.json member[{idx}] unsafe or mismatched keys: "
                    f"{sorted(row.keys()) if isinstance(row, dict) else type(row).__name__}"
                )
                break
            pid_v = row["pid"]
            ppid_v = row["ppid"]
            pgid_v = row["pgid"]
            uid_v = row["uid"]
            cpu_v = row["cpu_pct"]
            state_v = row["state"]
            elapsed_v = row["elapsed"]
            base_v = row["basename"]
            if not (
                isinstance(pid_v, int) and not isinstance(pid_v, bool) and pid_v > 0
                and isinstance(ppid_v, int) and not isinstance(ppid_v, bool) and ppid_v >= 0
                and isinstance(pgid_v, int) and not isinstance(pgid_v, bool) and pgid_v > 0
                and isinstance(uid_v, int) and not isinstance(uid_v, bool) and uid_v == my_uid
                and oracles.is_valid_utc_iso8601(row["start_utc"])
                and isinstance(state_v, str) and bool(state_v)
                and isinstance(cpu_v, (int, float)) and not isinstance(cpu_v, bool)
                and cpu_v == cpu_v and cpu_v != float("inf") and cpu_v != float("-inf")
                and isinstance(elapsed_v, str) and bool(elapsed_v)
                and isinstance(base_v, str) and bool(base_v) and len(base_v) <= 256
                and "/" not in base_v and "time.sleep" not in base_v and " " not in base_v
            ):
                safe_fields_ok = False
                errors.append(f"tree.json member[{idx}] field value/type contract failed")
                break
            if valid_leader and pgid_v != receipt_pgid:
                safe_fields_ok = False
                errors.append(f"tree.json member[{idx}] pgid={pgid_v} != leader pgid={receipt_pgid}")
                break
            if valid_leader and pid_v == receipt_pgid:
                leader_present = True

        meta["safe_fields_ok"] = safe_fields_ok
        meta["leader_present"] = leader_present
        if valid_leader and not leader_present:
            errors.append(f"tree.json missing verified leader pid={receipt_pgid}")

        diag = receipt_data.get("diagnostics") if isinstance(receipt_data, Mapping) else None
        forensics = diag.get("forensics") if isinstance(diag, Mapping) else None
        if isinstance(forensics, Mapping) and "stack_path" in forensics and forensics["stack_path"] is not None:
            meta["stack_advertised"] = True
            s_dir_fd, s_file_fd, _s_dir, st_stack, s_run_name, s_err = _ctrl_open_private_evidence(
                forensics.get("stack_path"), fdir, "stack.txt",
            )
            if s_err is not None or s_dir_fd is None or s_file_fd is None or st_stack is None:
                errors.append(s_err or "Unable to open advertised stack.txt safely")
            else:
                try:
                    meta["stack_mode"] = oct(stat.S_IMODE(st_stack.st_mode))
                    meta["stack_size"] = st_stack.st_size
                    if s_run_name != run_name:
                        errors.append("stack.txt run dir does not match tree.json run dir")
                    if stat.S_IMODE(st_stack.st_mode) != 0o600:
                        errors.append(f"stack.txt mode {oct(stat.S_IMODE(st_stack.st_mode))} != 0o600")
                    if st_stack.st_size > _CTRL_STACK_BYTE_LIMIT:
                        errors.append(f"stack.txt size {st_stack.st_size} > {_CTRL_STACK_BYTE_LIMIT}")
                finally:
                    try:
                        os.close(s_file_fd)
                    except OSError:
                        pass
                    try:
                        os.close(s_dir_fd)
                    except OSError:
                        pass
        else:
            meta["stack_advertised"] = False

        if valid_leader and isinstance(receipt_pgid, int):
            gone, survivors, pg_err = _ctrl_check_pgid_gone_readonly(receipt_pgid)
            meta["pgid_gone"] = gone
            meta["pgid_survivors"] = survivors
            if pg_err is not None:
                errors.append(pg_err)

    return tree_obj, meta, identity, errors


def _ctrl_build_leg_obs(
    *,
    leg: str,
    pid: int | None,
    rc: int | None,
    elapsed_s: float | None,
    timed_out: bool,
    out_bytes: bytes,
    err_bytes: bytes,
    receipt_info: Mapping[str, Any],
    errors: Sequence[str],
    witnesses: Mapping[str, Any],
    roots: Sequence[Path],
) -> dict[str, Any]:
    out_tail, out_len, out_trunc = _ctrl_clip_tail(out_bytes, roots)
    err_tail, err_len, err_trunc = _ctrl_clip_tail(err_bytes, roots)
    err_text = err_bytes.decode("utf-8", errors="replace")
    warnings = _ctrl_extract_warnings(err_text, roots)
    norm_errors = [_ctrl_normalize_paths(e, roots) for e in errors]
    return {
        "leg": leg,
        "pid": pid,
        "rc": rc,
        "elapsed_s": elapsed_s,
        "timed_out": timed_out,
        "stdout_tail": out_tail,
        "stdout_len": out_len,
        "stdout_truncated": out_trunc,
        "stderr_tail": err_tail,
        "stderr_len": err_len,
        "stderr_truncated": err_trunc,
        "receipt_present": receipt_info["receipt_present"],
        "receipt_parse_status": receipt_info["receipt_parse_status"],
        "receipt_outcome": receipt_info["receipt_outcome"],
        "receipt_exit_code": receipt_info["receipt_exit_code"],
        "forensics_status": receipt_info["forensics_status"],
        "forensics_reason": receipt_info["forensics_reason"],
        "forensics_cleanup": receipt_info["forensics_cleanup"],
        "tree_locator_present": receipt_info["tree_locator_present"],
        "stack_locator_present": receipt_info["stack_locator_present"],
        "warnings": warnings,
        "errors": norm_errors,
        "witnesses": dict(witnesses),
    }


def _ctrl_run_smoke_leg(
    target: TargetSpec,
    root: Path,
    env: Mapping[str, str],
    guard: fixtures.ResourceGuard,
    *,
    check_strict_caps: bool = False,
) -> tuple[dict[str, Any], list[str], str, int | None]:
    receipt = root / "ctrl_receipt.json"
    fdir = root / "fdir"
    fdir.mkdir()
    argv, exe_sha = target.exec_argv([
        "--idle-timeout", "0.4", "--wall-timeout", "2.0", "--kill-grace", "0.05",
        "--forensic-dir", str(fdir), "--receipt", str(receipt),
        "--", sys.executable, "-c", "import time; time.sleep(5)",
    ])
    rc, out_b, err_b, elapsed_s, sut_pid, timed_out, io_err = _ctrl_exec_capture(
        argv, env=env, timeout=5.0, guard=guard,
    )
    leg_failures: list[str] = []
    if io_err is not None:
        leg_failures.append(io_err)
    elif rc != 124:
        leg_failures.append(f"smoke rc={rc} != 124")

    r_fail, r_data = oracles.check_receipt_v1(
        receipt, outcome="idle_timeout", exit_code=124, expected_mode=0o600,
        expected_forensics_status=("captured", "partial"), expect_tree_path=True,
    )
    leg_failures.extend(r_fail)
    r_info = _ctrl_inspect_receipt_fields(receipt, r_fail, r_data)
    witnesses: dict[str, Any] = {"tree_read_attempted": False}

    if not r_fail:
        diag = r_data.get("diagnostics") if isinstance(r_data, Mapping) else None
        forensics = diag.get("forensics") if isinstance(diag, Mapping) else None
        raw_tp = forensics.get("tree_path") if isinstance(forensics, Mapping) else None
        if not isinstance(raw_tp, str) or not raw_tp.strip():
            leg_failures.append(f"Missing or non-string tree_path locator: {raw_tp!r}")
        else:
            witnesses["tree_read_attempted"] = True
            _, tree_meta, _, tree_errs = _ctrl_read_and_validate_tree(
                raw_tp, fdir, check_strict_caps=check_strict_caps, receipt_data=r_data,
            )
            witnesses.update(tree_meta)
            leg_failures.extend(tree_errs)

    roots = (root,)
    leg_obs = _ctrl_build_leg_obs(
        leg="smoke",
        pid=sut_pid,
        rc=rc,
        elapsed_s=elapsed_s,
        timed_out=timed_out,
        out_bytes=out_b,
        err_bytes=err_b,
        receipt_info=r_info,
        errors=leg_failures,
        witnesses=witnesses,
        roots=roots,
    )
    return leg_obs, leg_obs["errors"], exe_sha, sut_pid


def _ctrl_run_disposal_activity_leg(target: TargetSpec) -> tuple[dict[str, Any], list[str]]:
    with fixtures.ResourceGuard() as leg_guard:
        leg_root = leg_guard.mkdtemp("hconf_ctrl_disp_")
        env = fixtures.build_isolated_env(leg_root)
        fdir = leg_root / "fdir"
        fdir.mkdir()
        receipt = leg_root / "receipt.json"
        extra_workload = (
            "print('fresh activity', flush=True)\n"
            "rem_end = time.monotonic() + 1.0\n"
            "while list(base.glob('headless-forensics-*')) and time.monotonic() < rem_end:\n"
            "    time.sleep(0.005)\n"
            "if not list(base.glob('headless-forensics-*')):\n"
            "    (base / 'observed-removed').touch()\n"
        )
        argv, _ = target.exec_argv(
            _speculative_disposal_args(fdir, wall_timeout="2", receipt=receipt, extra_workload=extra_workload)
        )
        rc, out_b, err_b, elapsed_s, pid, timed_out, io_err = _ctrl_exec_capture(
            argv, env=env, timeout=4.0, guard=leg_guard,
        )
        leg_failures: list[str] = []
        if io_err is not None:
            leg_failures.append(io_err)
        elif rc != 0:
            leg_failures.append(f"disposal_activity rc={rc} != 0")

        out_text = out_b.decode("utf-8", errors="replace")
        tree_seen = (fdir / "observed-tree").is_file()
        activity_seen = "fresh activity" in out_text
        removed_before_exit = (fdir / "observed-removed").is_file()
        remaining_run_dirs = len(list(fdir.glob("headless-forensics-*")))
        if not tree_seen:
            leg_failures.append("disposal_activity workload did not witness real tree.json")
        if not activity_seen:
            leg_failures.append("disposal_activity missing fresh flushed activity on stdout")
        if not removed_before_exit:
            leg_failures.append("disposal_activity workload did not witness forensic run dir removal before exit")
        if remaining_run_dirs != 0:
            leg_failures.append(f"disposal_activity left {remaining_run_dirs} forensic run dir(s)")

        r_fail, r_data = oracles.check_receipt_v1(
            receipt, outcome="completed", exit_code=0, expected_mode=0o600,
            expect_no_evidence_paths=True,
        )
        leg_failures.extend(r_fail)
        r_info = _ctrl_inspect_receipt_fields(receipt, r_fail, r_data)
        witnesses = {
            "observed_tree": tree_seen,
            "fresh_activity_stdout": activity_seen,
            "observed_removed_before_exit": removed_before_exit,
            "remaining_run_dirs": remaining_run_dirs,
        }
        leg_obs = _ctrl_build_leg_obs(
            leg="disposal_activity",
            pid=pid,
            rc=rc,
            elapsed_s=elapsed_s,
            timed_out=timed_out,
            out_bytes=out_b,
            err_bytes=err_b,
            receipt_info=r_info,
            errors=leg_failures,
            witnesses=witnesses,
            roots=(leg_root,),
        )
        return leg_obs, leg_obs["errors"]


def _ctrl_run_wall_first_leg(target: TargetSpec) -> tuple[dict[str, Any], list[str]]:
    with fixtures.ResourceGuard() as leg_guard:
        leg_root = leg_guard.mkdtemp("hconf_ctrl_wall_")
        env = fixtures.build_isolated_env(leg_root)
        fdir = leg_root / "fdir"
        fdir.mkdir()
        receipt = leg_root / "receipt.json"
        workload = (
            "from pathlib import Path\n"
            "import json, os, sys, time\n"
            "base = Path(sys.argv[1])\n"
            "end = time.monotonic() + 2.5\n"
            "found = None\n"
            "while time.monotonic() < end:\n"
            "    hits = sorted(base.glob('headless-forensics-*/tree.json'))\n"
            "    if hits:\n"
            "        found = hits[0]\n"
            "        break\n"
            "    time.sleep(0.005)\n"
            "if found is not None:\n"
            "    st = os.stat(found)\n"
            "    tmp = base / '.witnessed.tmp'\n"
            "    tmp.write_text(json.dumps({'run_dir': found.parent.name, 'dev': st.st_dev, 'ino': st.st_ino}), encoding='utf-8')\n"
            "    os.replace(tmp, base / 'witnessed-tree.json')\n"
            "    print('post-tree wall activity', flush=True)\n"
            "time.sleep(10)\n"
        )
        argv, _ = target.exec_argv([
            "--idle-timeout", "4", "--wall-timeout", "2", "--forensic-budget", "2",
            "--kill-grace", "0.05", "--forensic-dir", str(fdir), "--receipt", str(receipt),
            "--", sys.executable, "-c", workload, str(fdir),
        ])
        rc, out_b, err_b, elapsed_s, pid, timed_out, io_err = _ctrl_exec_capture(
            argv, env=env, timeout=4.0, guard=leg_guard,
        )
        leg_failures: list[str] = []
        if io_err is not None:
            leg_failures.append(io_err)
        elif rc != 125:
            leg_failures.append(f"wall_first rc={rc} != 125")

        out_text = out_b.decode("utf-8", errors="replace")
        post_tree_output = "post-tree wall activity" in out_text
        witnessed: dict[str, Any] | None = None
        w_file = fdir / "witnessed-tree.json"
        if w_file.is_file():
            try:
                parsed_w = json.loads(w_file.read_text(encoding="utf-8"))
                if isinstance(parsed_w, dict):
                    witnessed = parsed_w
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                leg_failures.append(f"wall_first failed reading witnessed-tree.json: {exc}")
        if witnessed is None:
            leg_failures.append("wall_first workload did not witness wall tree.json before output")
        if not post_tree_output:
            leg_failures.append("wall_first missing post-tree output on stdout")

        r_fail, r_data = oracles.check_receipt_v1(
            receipt, outcome="wall_timeout", exit_code=125, expected_mode=0o600,
            expected_forensics_status=("captured", "partial"), expect_tree_path=True,
        )
        leg_failures.extend(r_fail)
        r_info = _ctrl_inspect_receipt_fields(receipt, r_fail, r_data)
        witnesses: dict[str, Any] = {
            "witnessed_tree_before_output": witnessed is not None,
            "post_tree_output_stdout": post_tree_output,
            "retained_same_tree": False,
            "tree_read_attempted": False,
        }

        if not r_fail:
            diag = r_data.get("diagnostics") if isinstance(r_data, Mapping) else None
            forensics = diag.get("forensics") if isinstance(diag, Mapping) else None
            raw_tp = forensics.get("tree_path") if isinstance(forensics, Mapping) else None
            if not isinstance(raw_tp, str) or not raw_tp.strip():
                leg_failures.append(f"wall_first missing or non-string tree_path: {raw_tp!r}")
            else:
                witnesses["tree_read_attempted"] = True
                _, tree_meta, tree_ident, tree_errs = _ctrl_read_and_validate_tree(
                    raw_tp, fdir, check_strict_caps=False, receipt_data=r_data,
                )
                witnesses.update(tree_meta)
                leg_failures.extend(tree_errs)
                if not tree_errs and witnessed is not None and tree_ident is not None:
                    same = (
                        tree_ident[0] == witnessed.get("run_dir")
                        and tree_ident[1] == witnessed.get("dev")
                        and tree_ident[2] == witnessed.get("ino")
                    )
                    witnesses["retained_same_tree"] = same
                    if not same:
                        leg_failures.append("wall_first receipt did not retain the exact pre-output witnessed tree.json")

        leg_obs = _ctrl_build_leg_obs(
            leg="wall_first",
            pid=pid,
            rc=rc,
            elapsed_s=elapsed_s,
            timed_out=timed_out,
            out_bytes=out_b,
            err_bytes=err_b,
            receipt_info=r_info,
            errors=leg_failures,
            witnesses=witnesses,
            roots=(leg_root,),
        )
        return leg_obs, leg_obs["errors"]


def _ctrl_run_dual_full_pipes_leg(target: TargetSpec) -> tuple[dict[str, Any], list[str]]:
    with fixtures.ResourceGuard() as leg_guard:
        leg_root = leg_guard.mkdtemp("hconf_ctrl_dual_")
        env = fixtures.build_isolated_env(leg_root)
        receipt = leg_root / "receipt.json"
        ready_marker = leg_root / "dual_ready"

        out_r, out_w = os.pipe()
        err_r, err_w = os.pipe()
        for fd in (out_r, out_w, err_r, err_w):
            leg_guard.track_fd(fd)
        os.set_blocking(out_r, False)
        os.set_blocking(err_r, False)
        filled_out = fixtures.fill_pipe_nonblocking(out_w, b"x")
        filled_err = fixtures.fill_pipe_nonblocking(err_w, b"x")
        os.set_blocking(out_w, True)
        os.set_blocking(err_w, True)

        argv, _ = target.exec_argv([
            "--wall-timeout", "0.5", "--forensics", "off", "--receipt", str(receipt),
            "--", "/bin/sh", "-c", 'printf output; printf error >&2; : > "$1"; exit 23', "_", str(ready_marker),
        ])
        start = time.monotonic()
        leg_failures: list[str] = []
        pid: int | None = None
        rc: int | None = None
        timed_out = False
        out_buf = bytearray()
        err_buf = bytearray()
        ready_seen = False

        try:
            proc = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=out_w,
                stderr=err_w,
                env=dict(env),
            )
            pid = proc.pid
            leg_guard.track_proc(proc)
            deadline = start + 0.75
            while not ready_marker.is_file() and proc.poll() is None and time.monotonic() < deadline:
                time.sleep(0.001)
            ready_seen = ready_marker.is_file()

            while proc.poll() is None and time.monotonic() < deadline:
                c_out = fixtures.read_available(out_r)
                c_err = fixtures.read_available(err_r)
                if c_out:
                    out_buf.extend(c_out)
                if c_err:
                    err_buf.extend(c_err)
                if not c_out and not c_err:
                    time.sleep(0.001)

            if proc.poll() is None:
                rem = max(0.01, deadline - time.monotonic())
                try:
                    proc.wait(timeout=rem)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    try:
                        proc.kill()
                        proc.wait(timeout=1.0)
                    except (OSError, subprocess.TimeoutExpired):
                        pass
            out_buf.extend(fixtures.read_available(out_r))
            err_buf.extend(fixtures.read_available(err_r))
            rc = proc.returncode if not timed_out else None
        except OSError as exc:
            leg_failures.append(f"dual_full_pipes spawn/IO error: {exc.strerror or exc}")

        elapsed_s = round(time.monotonic() - start, 4)
        if timed_out:
            leg_failures.append("dual_full_pipes timed out past 0.75s bound")
        elif elapsed_s >= 0.75:
            leg_failures.append(f"dual_full_pipes elapsed {elapsed_s:.4f}s >= 0.75s")
        if not ready_seen:
            leg_failures.append("dual_full_pipes child did not reach ready marker")
        if not timed_out and rc != 23:
            leg_failures.append(f"dual_full_pipes rc={rc} != 23")

        out_prefix_ok = bytes(out_buf[:filled_out]) == b"x" * filled_out
        err_prefix_ok = bytes(err_buf[:filled_err]) == b"x" * filled_err
        out_payload = bytes(out_buf[filled_out:]) if out_prefix_ok else b""
        err_payload = bytes(err_buf[filled_err:]) if err_prefix_ok else b""
        if not out_prefix_ok:
            leg_failures.append("dual_full_pipes stdout fill prefix corrupted or incomplete")
        if not err_prefix_ok:
            leg_failures.append("dual_full_pipes stderr fill prefix corrupted or incomplete")
        if out_payload != b"output":
            leg_failures.append(f"dual_full_pipes stdout payload mismatch: len={len(out_payload)}")
        if err_payload != b"error":
            leg_failures.append(f"dual_full_pipes stderr payload mismatch: len={len(err_payload)}")

        r_fail, r_data = oracles.check_receipt_v1(
            receipt, outcome="completed", exit_code=23, expected_mode=0o600,
            expected_stdout_dropped=0, expected_stderr_dropped=0,
            expected_stdout_unresolved=0, expected_stderr_unresolved=0,
        )
        leg_failures.extend(r_fail)
        r_info = _ctrl_inspect_receipt_fields(receipt, r_fail, r_data)
        witnesses = {
            "filled_out": filled_out,
            "filled_err": filled_err,
            "ready_seen": ready_seen,
            "out_prefix_ok": out_prefix_ok,
            "err_prefix_ok": err_prefix_ok,
            "out_payload_ok": out_payload == b"output",
            "err_payload_ok": err_payload == b"error",
            "bound_s": 0.75,
        }
        leg_obs = _ctrl_build_leg_obs(
            leg="dual_full_pipes",
            pid=pid,
            rc=rc,
            elapsed_s=elapsed_s,
            timed_out=timed_out,
            out_bytes=out_payload,
            err_bytes=err_payload,
            receipt_info=r_info,
            errors=leg_failures,
            witnesses=witnesses,
            roots=(leg_root,),
        )
        return leg_obs, leg_obs["errors"]


def _ctrl_run_shared_pipe_leg(target: TargetSpec) -> tuple[dict[str, Any], list[str]]:
    with fixtures.ResourceGuard() as leg_guard:
        leg_root = leg_guard.mkdtemp("hconf_ctrl_shared_")
        env = fixtures.build_isolated_env(leg_root)
        receipt = leg_root / "receipt.json"
        term_marker = leg_root / "term_seen"

        r_fd, w_fd = os.pipe()
        alias = os.dup(w_fd)
        for fd in (r_fd, w_fd, alias):
            leg_guard.track_fd(fd)
        os.set_blocking(r_fd, False)
        flags_initial = fcntl.fcntl(alias, fcntl.F_GETFL)
        filled_len = fixtures.fill_pipe_nonblocking(alias, b"F")
        os.set_blocking(w_fd, True)
        flags_before = fcntl.fcntl(alias, fcntl.F_GETFL)

        workload = (
            "import os, signal, sys, time\n"
            "def _on_term(_s, _f):\n"
            "    open(sys.argv[1], 'wb').close()\n"
            "    os._exit(143)\n"
            "signal.signal(signal.SIGTERM, _on_term)\n"
            "os.write(1, b'O' * 1536)\n"
            "os.write(2, b'E' * 1536)\n"
            "while True:\n"
            "    time.sleep(1)\n"
        )
        argv, _ = target.exec_argv([
            "--wall-timeout", "0.55", "--kill-grace", "0.02", "--forensics", "off",
            "--receipt", str(receipt),
            "--", sys.executable, "-B", "-c", workload, str(term_marker),
        ])
        start = time.monotonic()
        leg_failures: list[str] = []
        pid: int | None = None
        rc: int | None = None
        timed_out = False
        term_seen = False
        during_alive: bool | None = None
        flags_during: int | None = None
        flags_after: int | None = None
        received = bytearray()

        try:
            proc = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=w_fd,
                stderr=w_fd,
                env=dict(env),
            )
            pid = proc.pid
            leg_guard.track_proc(proc)
            deadline = start + 1.15
            while not term_marker.is_file() and proc.poll() is None and time.monotonic() < deadline:
                time.sleep(0.001)
            term_seen = term_marker.is_file()
            during_alive = proc.poll() is None
            flags_during = fcntl.fcntl(alias, fcntl.F_GETFL)

            while proc.poll() is None and time.monotonic() < deadline:
                chunk = fixtures.read_available(r_fd)
                if chunk:
                    received.extend(chunk)
                else:
                    time.sleep(0.001)
            if proc.poll() is None:
                rem = max(0.01, deadline - time.monotonic())
                try:
                    proc.wait(timeout=rem)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    try:
                        proc.kill()
                        proc.wait(timeout=1.0)
                    except (OSError, subprocess.TimeoutExpired):
                        pass
            received.extend(fixtures.read_available(r_fd))
            flags_after = fcntl.fcntl(alias, fcntl.F_GETFL)
            rc = proc.returncode if not timed_out else None
        except OSError as exc:
            leg_failures.append(f"shared_blocking_pipe spawn/IO error: {exc.strerror or exc}")

        elapsed_s = round(time.monotonic() - start, 4)
        if timed_out:
            leg_failures.append("shared_blocking_pipe timed out past 1.15s bound")
        elif elapsed_s >= 1.15:
            leg_failures.append(f"shared_blocking_pipe elapsed {elapsed_s:.4f}s >= 1.15s")
        if not term_seen:
            leg_failures.append("shared_blocking_pipe workload did not record TERM marker")
        if not timed_out and rc != 125:
            leg_failures.append(f"shared_blocking_pipe rc={rc} != 125")

        nb_initial = bool(flags_initial & os.O_NONBLOCK)
        nb_before = bool(flags_before & os.O_NONBLOCK)
        nb_during = bool(flags_during & os.O_NONBLOCK) if flags_during is not None else None
        nb_after = bool(flags_after & os.O_NONBLOCK) if flags_after is not None else None
        if nb_initial or nb_before != nb_initial or nb_during != nb_before or nb_after != nb_before:
            leg_failures.append(
                f"shared_blocking_pipe alias O_NONBLOCK mutated: "
                f"initial={nb_initial}, before={nb_before}, during={nb_during}, after={nb_after}"
            )

        prefix_ok = bytes(received[:filled_len]) == b"F" * filled_len
        payload = bytes(received[filled_len:]) if prefix_ok else b""
        payload_text = payload.decode("utf-8", errors="replace")
        has_priority_note = (
            "outcome=wall_timeout" in payload_text
            and "exit_code=125" in payload_text
            and "forensics=disabled" in payload_text
        )
        if not prefix_ok:
            leg_failures.append("shared_blocking_pipe fill prefix corrupted or incomplete")
        if not has_priority_note:
            leg_failures.append("shared_blocking_pipe missing priority wall_timeout note after drain")

        r_fail, r_data = oracles.check_receipt_v1(
            receipt, outcome="wall_timeout", exit_code=125, expected_mode=0o600,
        )
        leg_failures.extend(r_fail)
        r_info = _ctrl_inspect_receipt_fields(receipt, r_fail, r_data)
        witnesses = {
            "filled_len": filled_len,
            "term_marker_seen": term_seen,
            "during_proc_alive": during_alive,
            "alias_nonblock_initial": nb_initial,
            "alias_nonblock_before": nb_before,
            "alias_nonblock_during": nb_during,
            "alias_nonblock_after": nb_after,
            "prefix_ok": prefix_ok,
            "priority_note_seen": has_priority_note,
            "bound_s": 1.15,
        }
        leg_obs = _ctrl_build_leg_obs(
            leg="shared_blocking_pipe",
            pid=pid,
            rc=rc,
            elapsed_s=elapsed_s,
            timed_out=timed_out,
            out_bytes=b"",
            err_bytes=payload,
            receipt_info=r_info,
            errors=leg_failures,
            witnesses=witnesses,
            roots=(leg_root,),
        )
        return leg_obs, leg_obs["errors"]


def _ctrl_finalize_observed(
    observed: dict[str, Any],
    legs: Sequence[dict[str, Any]],
    expected_leg_count: int,
    failures: list[str],
) -> None:
    if len(legs) != expected_leg_count:
        failures.append(f"Partial control execution: ran {len(legs)}/{expected_leg_count} legs")
    if not failures:
        for lg in legs:
            if (
                lg.get("pid") is None
                or lg.get("rc") is None
                or lg.get("elapsed_s") is None
                or lg.get("timed_out")
                or lg.get("receipt_parse_status") != "valid"
            ):
                failures.append(f"Incomplete telemetry on leg={lg.get('leg')!r}")
    if legs:
        focus = next((lg for lg in legs if lg.get("errors")), legs[0])
        for k, v in focus.items():
            observed[k] = v
    observed["legs"] = list(legs)


def _run_release_control(target: TargetSpec, ctrl: Mapping[str, Any]) -> dict[str, Any]:
    """Run a reachable release CLI counterpart control under lane P."""
    cid = ctrl["id"]
    key = ctrl["key"]
    with fixtures.ResourceGuard() as guard:
        root = guard.mkdtemp("hconf_ctrl_")
        env = fixtures.build_isolated_env(root)
        failures: list[str] = []
        observed: dict[str, Any] = {"linked_case_count": len(ctrl["linked_case_ids"])}
        sut_pid: int | None = None
        exe_sha = ""

        if cid == "Control.release_forensics_auto_and_off_timeout":
            for mode, tok in (("auto", "forensics="), ("off", "forensics=disabled reason=forensics_off_or_zero_budget")):
                argv, exe_sha = target.exec_argv(["--forensics", mode, "--idle-timeout", "0.2", "--kill-grace", "0.05", "--", "/bin/sleep", "5"])
                rc, _, err, _, sut_pid = _run_subprocess(argv, env=env, timeout=4.0)
                if rc != 124 or tok not in err:
                    failures.append(f"mode={mode}: rc={rc}, stderr={err!r}")
        elif cid == "Control.release_receipt_atomicity_and_mode_preservation":
            receipt = root / "receipt.json"
            receipt.write_text('{"previous":true}\n', encoding="utf-8")
            receipt.chmod(0o400)
            argv, exe_sha = target.exec_argv(["--forensics", "off", "--receipt", str(receipt), "--", "/bin/sh", "-c", "exit 23"])
            rc, _, err, _, sut_pid = _run_subprocess(argv, env=env, timeout=4.0)
            if rc != 23 or list(root.glob(".receipt.json.tmp.*")):
                failures.append(f"rc={rc}, temp leftovers exist")
            r_fail, _ = oracles.check_receipt_v1(receipt, outcome="completed", exit_code=23, expected_mode=0o400)
            failures.extend(r_fail)
        elif cid == "Control.release_unlaunched_clean_home_and_preexec_abort":
            receipt = root / "receipt.json"
            argv, exe_sha = target.exec_argv([
                "--env-mode", "clean", "--forensics", "off", "--receipt", str(receipt),
                "--", "headless-conformance-missing-binary",
            ])
            rc, _, err, _, sut_pid = _run_subprocess(argv, env={**env, "TMPDIR": str(root)}, timeout=4.0)
            if rc != 127 or list(root.glob("headless_exec_home_*")):
                failures.append(f"rc={rc} or isolated HOME leaked")
            r_fail, _ = oracles.check_receipt_v1(
                receipt, outcome="spawn_error", exit_code=127, expect_pid_none=True,
                expected_forensics_reason="workload_not_started",
            )
            failures.extend(r_fail)
        elif cid == "Control.release_stale_lease_reap_safety":
            ld = root / "bad_leases"
            ld.mkdir()
            bad = ld / "corrupt.lease.json"
            bad.write_text("{corrupt", encoding="utf-8")
            argv, exe_sha = target.exec_argv(["--lease-dir", str(ld)], subcommand="reap-stale-leases")
            rc, out, _, _, sut_pid = _run_subprocess(argv, env=env, timeout=4.0)
            s_fail, _ = oracles.check_reap_summary(out, rc, expected_rc=1, expected_unresolved_len=1, expected_unresolved_reason="corrupt_or_unreadable")
            failures.extend(s_fail)
            if not bad.exists():
                failures.append("Corrupt lease was deleted instead of retained")
        elif (cid, key) == ("Control.release_speculative_disposal_and_activity", "speculative_disposal_lifecycle"):
            smoke_obs, smoke_err, exe_sha, sut_pid = _ctrl_run_smoke_leg(target, root, env, guard, check_strict_caps=False)
            failures.extend(smoke_err)
            disp_obs, disp_err = _ctrl_run_disposal_activity_leg(target)
            failures.extend(disp_err)
            wall_obs, wall_err = _ctrl_run_wall_first_leg(target)
            failures.extend(wall_err)
            _ctrl_finalize_observed(observed, [smoke_obs, disp_obs, wall_obs], 3, failures)
        elif (cid, key) == ("Control.release_dual_full_pipes_and_shared_fifo", "full_pipe_and_shared_fifo_nonmutating"):
            smoke_obs, smoke_err, exe_sha, sut_pid = _ctrl_run_smoke_leg(target, root, env, guard, check_strict_caps=False)
            failures.extend(smoke_err)
            dual_obs, dual_err = _ctrl_run_dual_full_pipes_leg(target)
            failures.extend(dual_err)
            shared_obs, shared_err = _ctrl_run_shared_pipe_leg(target)
            failures.extend(shared_err)
            _ctrl_finalize_observed(observed, [smoke_obs, dual_obs, shared_obs], 3, failures)
        elif (cid, key) == ("Control.release_probe_evidence_caps_and_teardown", "probe_tree_schema_and_pgid_reap"):
            smoke_obs, smoke_err, exe_sha, sut_pid = _ctrl_run_smoke_leg(target, root, env, guard, check_strict_caps=True)
            failures.extend(smoke_err)
            _ctrl_finalize_observed(observed, [smoke_obs], 1, failures)
        else:
            failures.append(f"Unsupported release control: {cid}:{key}")
            observed["leg"] = "unsupported"

        if failures:
            observed["failures"] = failures
        return _make_record(
            case_id=cid, variant_key=key, backend="native", lane="control",
            exe_sha256=exe_sha, pid=sut_pid, observed=observed,
            checked=[f"{cid}:{key}"], verdict="pass" if not failures else "fail",
            scratch_root=root,
        )


# ---------------------------------------------------------------------------
# CLI entrypoint
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run.py",
        description="Language-agnostic CLI conformance runner for headless-exec.",
    )
    parser.add_argument("--reference", required=True, help="Directory with byte-verified reference Python baseline/tests.")
    parser.add_argument("--wrapper", required=True, help="Path to private scratch copy of W1 headless-run wrapper.")
    parser.add_argument("--out", required=True, help="Output directory for records.jsonl and summary.json.")
    parser.add_argument("--case", action="append", default=[], help="Optional Case.test_method filter (repeatable).")
    parser.add_argument("--bin", dest="release_bin", default=None, help="Release headless-exec binary (Rust client mode).")
    parser.add_argument("--fault-bin", dest="fault_bin", default=None, help="Conformance-instrumented binary (Rust client mode).")
    parser.add_argument("--cases", default=str(CONFORMANCE_DIR / "cases.json"), help="Path to cases.json inventory.")
    parser.add_argument("--include-controls", action="store_true", help="Also run separate release_controls suite.")
    parser.add_argument("--include-extras", action="store_true", help="Also run separate W1 and CLI alias/subcommand extra suites.")
    parser.add_argument("--verify-only", action="store_true", help="Validate inventory, hashes, and fixture bindings without executing tests.")
    parser.add_argument("--cargo-unit-json", default=None, help="Optional cargo test JSON lines file to join mandatory U cases.")
    return parser


def _atomic_write_text(dest: Path, content: str) -> None:
    tmp = dest.with_name(dest.name + ".unfinished")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, dest)


def main(argv: list[str] | None = None) -> int:
    ns = build_parser().parse_args(argv)
    if (ns.release_bin is None) != (ns.fault_bin is None):
        sys.stderr.write("error: --bin and --fault-bin must either both be omitted (Python characterization) or both be provided (Rust client mode)\n")
        return 2

    reference_dir = Path(ns.reference).resolve()
    wrapper_path = Path(ns.wrapper).resolve()
    out_dir = Path(ns.out).resolve()
    cases_path = Path(ns.cases).resolve()

    try:
        ref_info = fixtures.verify_reference_dir(reference_dir)
        wrapper_sha = fixtures.verify_wrapper_file(wrapper_path)
        cases_data = json.loads(cases_path.read_text(encoding="utf-8"))
        inv = oracles.validate_cases_inventory(cases_data, reference_dir)
    except (ValueError, OSError, json.JSONDecodeError, oracles.InventoryValidationError) as exc:
        sys.stderr.write(f"BLOCKED (preflight/inventory validation failed): {exc}\n")
        return 2

    mode = "rust_client" if ns.release_bin is not None else "python_characterization"
    release_bin: Path | None = None
    fault_bin: Path | None = None
    release_sha: str | None = None
    fault_sha: str | None = None
    if mode == "rust_client":
        release_bin = Path(ns.release_bin).resolve()
        fault_bin = Path(ns.fault_bin).resolve()
        if not release_bin.is_file() or not fault_bin.is_file():
            sys.stderr.write("BLOCKED: --bin and --fault-bin must both exist as regular executable files\n")
            return 2
        release_sha = fixtures.sha256_file(release_bin)
        fault_sha = fixtures.sha256_file(fault_bin)
        if release_sha == fault_sha:
            sys.stderr.write("BLOCKED: --bin and --fault-bin have identical SHA-256 (release artifact must not be the fault build)\n")
            return 2

    target = TargetSpec(
        mode=mode,
        reference_dir=reference_dir,
        wrapper_path=wrapper_path,
        wrapper_sha256=wrapper_sha,
        reference_info=ref_info,
        release_bin=release_bin,
        fault_bin=fault_bin,
        release_sha256=release_sha,
        fault_sha256=fault_sha,
    )

    case_by_id = {c["id"]: c for c in cases_data["cases"]}
    selected_cases: list[dict[str, Any]] = []
    if ns.case:
        unknown = [cid for cid in ns.case if cid not in case_by_id]
        if unknown:
            sys.stderr.write(f"BLOCKED: unknown --case ID(s): {unknown}\n")
            return 2
        seen_sel: set[str] = set()
        for cid in ns.case:
            if cid not in seen_sel:
                seen_sel.add(cid)
                selected_cases.append(case_by_id[cid])
    else:
        selected_cases = list(cases_data["cases"])

    out_dir.mkdir(parents=True, exist_ok=True)
    records_tmp = out_dir / "records.jsonl.unfinished"
    records_final = out_dir / "records.jsonl"
    summary_final = out_dir / "summary.json"

    records: list[dict[str, Any]] = []
    if not ns.verify_only:
        with records_tmp.open("w", encoding="utf-8") as rec_fh:
            def emit(rec: dict[str, Any]) -> None:
                records.append(rec)
                rec_fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
                rec_fh.flush()

            for case in selected_cases:
                cid = case["id"]
                plat_guard = case.get("platform_guard")
                if plat_guard and sys.platform != plat_guard:
                    for v in case["variants"]:
                        for lane in v["requires"]:
                            if lane == "U":
                                continue
                            emit(_make_record(
                                case_id=cid, variant_key=v["key"], backend=v["backend"], lane=lane,
                                exe_sha256=release_sha or ref_info["hashes"]["test_headless_exec.py"],
                                pid=None, observed={"not_applicable": f"platform_guard={plat_guard} (host={sys.platform})"},
                                checked=[], verdict="blocked",
                            ))
                    continue

                # Run P variants
                for v in case["variants"]:
                    if "P" not in v["requires"]:
                        continue
                    if cid.startswith("HeadlessHookTests."):
                        emit(_run_hook_p_variant(target, cid, v["key"], v["assertions"]))
                    else:
                        emit(_run_exec_p_variant(target, cid, v["key"], v["assertions"]))

                # Run F variants
                f_variants = [v for v in case["variants"] if "F" in v["requires"]]
                if f_variants:
                    if mode == "python_characterization":
                        for rec in _run_python_f_case_method(target, cid, f_variants):
                            emit(rec)
                    else:
                        for v in f_variants:
                            emit(_run_rust_f_variant(target, cid, v["key"], v["backend"], v["assertions"]))

            if ns.include_controls:
                for ctrl in cases_data["release_controls"]:
                    emit(_run_release_control(target, ctrl))

            if ns.include_extras:
                for w1_case in cases_data["extra_suites"]["w1_wrapper"]:
                    emit(_run_w1_extra_case(target, w1_case["id"], w1_case["key"]))
                for cli_case in cases_data["extra_suites"]["cli_aliases_and_subcommands"]:
                    emit(_run_cli_extra_case(target, cli_case["id"], cli_case["key"]))

        os.replace(records_tmp, records_final)

    unit_join_summary: dict[str, Any]
    unit_join_supplied = ns.cargo_unit_json is not None
    if unit_join_supplied:
        parse_errors: list[dict[str, Any]] = []
        cargo_events: list[Any] = []
        try:
            raw_text = Path(ns.cargo_unit_json).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            parse_errors.append({
                "line": None,
                "reason": "cargo_unit_json_read_error",
                "error": str(exc),
            })
        else:
            class _DuplicateJsonKeyError(ValueError):
                pass

            def _reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
                obj: dict[str, Any] = {}
                for key, value in pairs:
                    if key in obj:
                        raise _DuplicateJsonKeyError(f"duplicate JSON object key: {key!r}")
                    obj[key] = value
                return obj

            for lineno, raw_line in enumerate(raw_text.splitlines(), start=1):
                stripped = raw_line.strip()
                if not stripped:
                    continue
                try:
                    cargo_events.append(
                        json.loads(stripped, object_pairs_hook=_reject_duplicate_json_keys)
                    )
                except json.JSONDecodeError as exc:
                    parse_errors.append({
                        "line": lineno,
                        "reason": "invalid_json_line",
                        "error": exc.msg,
                        "raw": stripped[:200],
                    })
                except _DuplicateJsonKeyError as exc:
                    parse_errors.append({
                        "line": lineno,
                        "reason": "duplicate_json_key",
                        "error": str(exc),
                        "raw": stripped[:200],
                    })
        unit_join_summary = oracles.join_cargo_unit_results(cargo_events, cases_data)
        if parse_errors:
            unit_join_summary["parse_errors"] = parse_errors
            unit_join_summary["malformed_events"] = list(unit_join_summary.get("malformed_events", [])) + parse_errors
            unit_join_summary["malformed_count"] = len(unit_join_summary["malformed_events"])
            unit_join_summary["valid"] = False
            unit_join_summary["status"] = "invalid"
        unit_join_ok = bool(unit_join_summary.get("valid"))
    else:
        unit_join_summary = {
            "status": "pending_rust_unit_execution",
            "expected_u_cases": inv["unit_join_count"],
        }
        unit_join_ok = True

    lane_counts: dict[str, dict[str, int]] = {}
    backend_counts: dict[str, dict[str, int]] = {}
    failures: list[dict[str, Any]] = []
    for rec in records:
        lc = lane_counts.setdefault(rec["lane"], {"pass": 0, "fail": 0, "blocked": 0})
        lc[rec["verdict"]] += 1
        bc = backend_counts.setdefault(rec["backend"], {"pass": 0, "fail": 0, "blocked": 0})
        bc[rec["verdict"]] += 1
        if rec["verdict"] != "pass":
            failures.append({
                "id": rec["id"], "key": rec["key"], "backend": rec["backend"],
                "lane": rec["lane"], "verdict": rec["verdict"], "observed": rec["observed"],
            })

    if unit_join_supplied and not unit_join_ok:
        for res in unit_join_summary.get("results", []):
            if res.get("verdict") != "pass":
                failures.append({
                    "id": res["id"],
                    "key": res.get("symbol") or res.get("expected_symbol") or res["id"],
                    "backend": "rust_unit",
                    "lane": "U",
                    "verdict": res["verdict"],
                    "observed": res,
                })
        if unit_join_summary.get("malformed_count", 0) > 0:
            failures.append({
                "id": "unit_join.malformed_input",
                "key": "cargo_unit_json",
                "backend": "rust_unit",
                "lane": "U",
                "verdict": "fail",
                "observed": {
                    "malformed_count": unit_join_summary["malformed_count"],
                    "malformed_events": unit_join_summary.get("malformed_events", []),
                },
            })

    summary = {
        "schema_version": 1,
        "mode": mode,
        "platform": sys.platform,
        "verify_only": ns.verify_only,
        "rust_execution_status": "pending_rust_execution" if mode == "python_characterization" else "executed",
        "reference": ref_info,
        "wrapper_sha256": wrapper_sha,
        "binaries": {"release_sha256": release_sha, "fault_sha256": fault_sha},
        "inventory": {
            "schema_digest": inv["schema_digest"],
            "source_subtotals": inv["source_subtotals"],
            "self_assert_sites": inv["self_assert_sites"],
            "total_variants": inv["total_variants"],
            "lane_variant_counts": inv["lane_variant_counts"],
            "backend_variant_counts": inv["backend_variant_counts"],
            "total_unique_anchors": inv["total_unique_anchors"],
            "fault_script_count": inv["fault_script_count"],
            "unit_join_count": inv["unit_join_count"],
            "release_control_count": inv["release_control_count"],
            "extra_suite_counts": inv["extra_suite_counts"],
            "ordered_case_ids": inv["ordered_case_ids"],
        },
        "selected_case_count": len(selected_cases),
        "executed_record_count": len(records),
        "counts_by_lane": lane_counts,
        "counts_by_backend": backend_counts,
        "unit_join": unit_join_summary,
        "failures": failures,
    }
    _atomic_write_text(summary_final, json.dumps(summary, indent=2) + "\n")

    sys.stdout.write(json.dumps({
        "mode": mode,
        "rust_execution_status": summary["rust_execution_status"],
        "schema_digest": inv["schema_digest"],
        "selected_cases": len(selected_cases),
        "executed_records": len(records),
        "counts_by_lane": lane_counts,
        "counts_by_backend": backend_counts,
        "unit_join_status": unit_join_summary.get("status"),
        "unit_join_valid": unit_join_ok if unit_join_supplied else None,
        "failure_count": len(failures),
        "summary_path": str(summary_final),
        "records_path": str(records_final) if not ns.verify_only else None,
    }, indent=2) + "\n")

    if ns.verify_only:
        return 0 if unit_join_ok else 1
    if not records:
        return 2
    return 0 if (not failures and unit_join_ok) else 1


if __name__ == "__main__":
    sys.exit(main())
