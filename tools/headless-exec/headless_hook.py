#!/usr/bin/env python3
"""Fail-open hook adapter wrapping autonomous batch build/test commands in headless-run.

Composes cleanly alongside token-saving command rewriters (`rtk`) without
wrapping interactive/short commands, compound pipelines, or already-headless runs.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys

RTK_BUFFERED_IDLE_TIMEOUT = 900
RTK_BUFFERED_WALL_TIMEOUT = 900
RTK_REWRITE_TIMEOUT_S = 1.5

_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=(.*)$")
_OPT_OUT_VALS = frozenset({"1", "true", "yes"})
_HELP_VERSION_FLAGS = frozenset({"-h", "--help", "-V", "--version"})
_SKIP_WRAPPERS = frozenset({"headless-run", "headless-exec", "headless_exec.py", "script", "nohup"})
_CARGO_BATCH_SUBCMDS = frozenset({"test", "nextest", "build", "check", "clippy", "run", "bench", "doc", "miri"})
_NODE_PKG_MANAGERS = frozenset({"npm", "pnpm", "yarn", "bun"})
_NODE_RUN_SCRIPTS = frozenset({"test", "build", "check", "typecheck", "lint"})
_PYTHON_MODS = frozenset({"unittest", "pytest"})
_SWIFT_SUBCMDS = frozenset({"test", "build"})
_GO_SUBCMDS = frozenset({"test", "build", "vet"})
_BAZEL_SUBCMDS = frozenset({"test", "build"})
_XCODE_PROBE_FLAGS = frozenset({"-version", "-help", "-h", "-list", "-showsdks", "-usage"})


def _tokenize_simple_shell(segment: str) -> list[tuple[int, int, str]] | None:
    """Lex a single simple command into [(raw_start, raw_end, decoded_text)].

    Returns None on any unquoted control operator, redirection, command
    substitution, or malformed quoting.
    """
    n = len(segment)
    i = 0
    tokens: list[tuple[int, int, str]] = []
    forbidden_unquoted = frozenset(";|<>(){}`&\n\r")

    while i < n:
        while i < n and segment[i] in " \t":
            i += 1
        if i >= n:
            break

        tok_start = i
        buf: list[str] = []
        in_single = False
        in_double = False

        while i < n:
            ch = segment[i]
            if in_single:
                if ch == "'":
                    in_single = False
                    i += 1
                else:
                    buf.append(ch)
                    i += 1
            elif in_double:
                if ch == '"':
                    in_double = False
                    i += 1
                elif ch == "\\":
                    if i + 1 >= n:
                        return None
                    nxt = segment[i + 1]
                    if nxt in ('"', "\\", "$", "`", "\n"):
                        if nxt != "\n":
                            buf.append(nxt)
                    else:
                        buf.append("\\" + nxt)
                    i += 2
                elif ch == "`" or (ch == "$" and i + 1 < n and segment[i + 1] == "("):
                    return None
                else:
                    buf.append(ch)
                    i += 1
            else:
                if ch in " \t":
                    break
                if ch in forbidden_unquoted:
                    return None
                if ch == "$" and i + 1 < n and segment[i + 1] == "(":
                    return None
                if ch == "'":
                    in_single = True
                    i += 1
                elif ch == '"':
                    in_double = True
                    i += 1
                elif ch == "\\":
                    if i + 1 >= n:
                        return None
                    buf.append(segment[i + 1])
                    i += 2
                else:
                    buf.append(ch)
                    i += 1

        if in_single or in_double:
            return None
        tokens.append((tok_start, i, "".join(buf)))

    return tokens


def _split_leading_cd(cmd: str) -> tuple[str | None, str] | None:
    """Split at most one unquoted `cd <dir> && <rest>` prefix; reject all other `&&`/controls."""
    n = len(cmd)
    i = 0
    in_single = False
    in_double = False
    split_pos: int | None = None

    while i < n:
        ch = cmd[i]
        if in_single:
            if ch == "'":
                in_single = False
            i += 1
        elif in_double:
            if ch == '"':
                in_double = False
                i += 1
            elif ch == "\\":
                if i + 1 >= n:
                    return None
                i += 2
            elif ch == "`" or (ch == "$" and i + 1 < n and cmd[i + 1] == "("):
                return None
            else:
                i += 1
        else:
            if ch in ";|<>(){}`\n\r":
                return None
            if ch == "$" and i + 1 < n and cmd[i + 1] == "(":
                return None
            if ch == "'":
                in_single = True
                i += 1
            elif ch == '"':
                in_double = True
                i += 1
            elif ch == "\\":
                if i + 1 >= n:
                    return None
                i += 2
            elif ch == "&":
                if i + 1 < n and cmd[i + 1] == "&":
                    if split_pos is not None:
                        return None
                    split_pos = i
                    i += 2
                else:
                    return None
            else:
                i += 1

    if in_single or in_double:
        return None
    if split_pos is None:
        return None, cmd

    cd_raw = cmd[:split_pos].strip()
    rest_raw = cmd[split_pos + 2 :].strip()
    cd_tokens = _tokenize_simple_shell(cd_raw)
    if cd_tokens is None or len(cd_tokens) != 2 or cd_tokens[0][2] != "cd":
        return None
    return cd_raw, rest_raw


def _is_allowed_non_rtk_argv(argv: list[str]) -> bool:
    if not argv or any(arg in _HELP_VERSION_FLAGS for arg in argv[1:]):
        return False
    cmd0 = os.path.basename(argv[0])
    if cmd0 in _SKIP_WRAPPERS:
        return False

    if cmd0 == "cargo":
        subcmd: str | None = None
        for tok in argv[1:]:
            if tok.startswith("+") or tok.startswith("-"):
                continue
            subcmd = tok
            break
        return subcmd in _CARGO_BATCH_SUBCMDS

    if cmd0 in ("pytest", "py.test", "ctest", "mvn", "gradle", "gradlew"):
        return True

    if cmd0 == "python" or cmd0.startswith("python3"):
        return len(argv) >= 3 and argv[1] == "-m" and argv[2] in _PYTHON_MODS

    if cmd0 == "uv":
        return len(argv) >= 3 and argv[1] == "run" and _is_allowed_non_rtk_argv(argv[2:])

    if cmd0 == "swift":
        return len(argv) >= 2 and argv[1] in _SWIFT_SUBCMDS

    if cmd0 == "xcodebuild":
        return not any(arg in _XCODE_PROBE_FLAGS for arg in argv[1:])

    if cmd0 in _NODE_PKG_MANAGERS:
        if len(argv) >= 2 and argv[1] == "test":
            return True
        return len(argv) >= 3 and argv[1] == "run" and argv[2] in _NODE_RUN_SCRIPTS

    if cmd0 == "go":
        return len(argv) >= 2 and argv[1] in _GO_SUBCMDS

    if cmd0 == "cmake":
        return "--build" in argv[1:]

    if cmd0 == "bazel":
        return len(argv) >= 2 and argv[1] in _BAZEL_SUBCMDS

    return False


def _is_allowed_batch_argv(argv: list[str]) -> bool:
    if not argv:
        return False
    cmd0 = os.path.basename(argv[0])
    if cmd0 in _SKIP_WRAPPERS:
        return False
    if cmd0 == "rtk":
        if len(argv) < 2:
            return False
        if argv[1] in ("bypass", "proxy"):
            return _is_allowed_non_rtk_argv(argv[2:])
        return _is_allowed_non_rtk_argv(argv[1:])
    return _is_allowed_non_rtk_argv(argv)


def _rtk_rewrite(cmd: str) -> str | None:
    try:
        proc = subprocess.run(
            ["rtk", "rewrite", cmd],
            capture_output=True,
            text=True,
            timeout=RTK_REWRITE_TIMEOUT_S,
        )
    except Exception:
        return None
    if proc.returncode not in (0, 3):
        return None
    rewritten = proc.stdout.strip()
    return rewritten or None


def rewrite_command(raw_cmd: str) -> str | None:
    """Wrap eligible batch build/test commands with `headless-run`, composing safely with `rtk`."""
    if not isinstance(raw_cmd, str):
        return None
    stripped = raw_cmd.strip()
    if not stripped:
        return None
    if os.environ.get("HEADLESS_DISABLED", "").lower() in _OPT_OUT_VALS:
        return None
    if shutil.which("headless-run") is None:
        return None

    split = _split_leading_cd(stripped)
    if split is None:
        return None
    cd_prefix, rest_cmd = split
    tokens = _tokenize_simple_shell(rest_cmd)
    if not tokens:
        return None

    idx = 0
    while idx < len(tokens):
        m = _ENV_ASSIGN_RE.match(tokens[idx][2])
        if m is None:
            break
        key = tokens[idx][2].split("=", 1)[0]
        if key == "HEADLESS_DISABLED" and m.group(1).lower() in _OPT_OUT_VALS:
            return None
        idx += 1

    if idx >= len(tokens):
        return None

    env_prefix = rest_cmd[: tokens[idx][0]].strip()
    tail_cmd = rest_cmd[tokens[idx][0] :].strip()
    argv = [tok[2] for tok in tokens[idx:]]

    if not _is_allowed_batch_argv(argv):
        return None

    cmd0 = os.path.basename(argv[0])
    if cmd0 == "rtk":
        effective_tail = tail_cmd
        is_buffered_rtk = not (len(argv) >= 2 and argv[1] in ("bypass", "proxy"))
    else:
        effective_tail = tail_cmd
        is_buffered_rtk = False
        if shutil.which("rtk") is not None:
            rewritten_rtk = _rtk_rewrite(tail_cmd)
            if rewritten_rtk:
                effective_tail = rewritten_rtk
                rtk_tokens = _tokenize_simple_shell(rewritten_rtk)
                if rtk_tokens:
                    r0 = os.path.basename(rtk_tokens[0][2])
                    r1 = rtk_tokens[1][2] if len(rtk_tokens) >= 2 else ""
                    is_buffered_rtk = r0 == "rtk" and r1 not in ("bypass", "proxy")

    if is_buffered_rtk:
        wrapped = (
            f"headless-run --idle-timeout {RTK_BUFFERED_IDLE_TIMEOUT} "
            f"--wall-timeout {RTK_BUFFERED_WALL_TIMEOUT} -- {effective_tail}"
        )
    else:
        wrapped = f"headless-run -- {effective_tail}"

    if env_prefix:
        wrapped = f"{env_prefix} {wrapped}"
    if cd_prefix:
        wrapped = f"{cd_prefix} && {wrapped}"
    return wrapped


def handle_antigravity(stdin_text: str) -> str:
    """Process Antigravity PreToolUse hook payload; always fail open."""
    try:
        payload = json.loads(stdin_text)
        tool_call = payload.get("toolCall") if isinstance(payload, dict) else None
        if not isinstance(tool_call, dict):
            return json.dumps({"decision": "allow"})
        if tool_call.get("name") != "run_command":
            return json.dumps({"decision": "allow"})
        args = tool_call.get("args")
        cmd = args.get("CommandLine") if isinstance(args, dict) else None
        rewritten = rewrite_command(cmd) if isinstance(cmd, str) else None
        if rewritten and rewritten != cmd:
            return json.dumps(
                {
                    "decision": "allow",
                    "reason": "Wrapped batch command in headless-run.",
                    "overwrite": {"CommandLine": rewritten},
                }
            )
    except Exception:
        pass
    return json.dumps({"decision": "allow"})


def handle_codex(stdin_text: str) -> str:
    """Process Codex/Claude/Droid PreToolUse hook payload; emit nothing when passing through."""
    try:
        payload = json.loads(stdin_text)
        if not isinstance(payload, dict):
            return ""
        if payload.get("tool_name") not in ("Bash", "Execute"):
            return ""
        tool_input = payload.get("tool_input")
        cmd = tool_input.get("command") if isinstance(tool_input, dict) else None
        rewritten = rewrite_command(cmd) if isinstance(cmd, str) else None
        if rewritten and rewritten != cmd:
            return json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "allow",
                        "permissionDecisionReason": "Wrapped batch command in headless-run",
                        "updatedInput": {"command": rewritten},
                    }
                }
            )
    except Exception:
        pass
    return ""


def handle_auto(stdin_text: str) -> str:
    """Auto-detect Antigravity (`toolCall`) vs Codex/Claude/Droid (`tool_name`) PreToolUse schema."""
    try:
        payload = json.loads(stdin_text)
    except Exception:
        return ""
    if not isinstance(payload, dict):
        return ""
    if "toolCall" in payload:
        return handle_antigravity(stdin_text)
    if "tool_name" in payload:
        return handle_codex(stdin_text)
    return ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PreToolUse hook adapter for headless-run.")
    parser.add_argument("mode", choices=["rewrite", "antigravity", "codex", "auto"])
    parser.add_argument("--cmd", default=None, help="Optional inline command for rewrite mode.")
    ns = parser.parse_args(argv)

    stdin_text = ns.cmd if ns.cmd is not None else sys.stdin.read()

    if ns.mode == "rewrite":
        rewritten = rewrite_command(stdin_text)
        if rewritten and rewritten != stdin_text.strip():
            sys.stdout.write(rewritten + "\n")
            return 0
        return 1

    if ns.mode == "antigravity":
        sys.stdout.write(handle_antigravity(stdin_text))
        return 0

    out = handle_auto(stdin_text) if ns.mode == "auto" else handle_codex(stdin_text)
    if out:
        sys.stdout.write(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
