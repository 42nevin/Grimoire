"""Local Gemini launch decisions. Never drives a GUI, calls MCP, or grants authority."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import closing

if __package__:
    from tools.deploy_local import BRIDGE_WORKER_TOOLS, unique_json_object
else:
    # Python -I omits the script directory. Restore it only for the sibling import.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from deploy_local import BRIDGE_WORKER_TOOLS, unique_json_object
    finally:
        sys.path.pop(0)


class Hold(Exception):
    pass


def require(ok, reason):
    if not ok:
        raise Hold(reason)


def resolve(skill, binary):
    if not skill:
        result = subprocess.run(["ms", "show", "--meta", "-O", "json", "gemini-visual-launch"],
                                check=True, capture_output=True, timeout=10)
        skill = json.loads(result.stdout)["skill"]["origin_path"]
    path = Path(skill).expanduser().resolve(strict=True)
    root = path.parents[2]
    require(path == root / "skills/gemini-visual-launch/SKILL.md" and path.is_file()
            and (root / "tools/deploy_local.py").is_file(), "installed skill origin unavailable")
    local = Path.home() / ".local/share/lcu/current/bin/lcu"
    exe = Path(binary or (local if local.exists() else shutil.which("lcu") or "")).expanduser()
    require(exe.is_absolute() and exe.is_file() and os.access(exe, os.X_OK), "supply installed --lcu path")
    return {"root": str(root), "lcu": str(exe.resolve(strict=True))}


def tool_names(value):
    if isinstance(value, list) and all(isinstance(name, str) for name in value):
        return set(value)
    return None


def is_magpie_server(server):
    return isinstance(server, str) and re.fullmatch(
        r"magpie(?:-hub)?|custom_local_mcp__magpie(?:-hub)?-[a-z0-9]{6}", server) is not None


def discovery_pair(names, server, source):
    """Match both handles on the selected connector, never across discovery protocols."""
    if server != "intent-bridge" and source in (None, "find_tools"):
        prefix = server + ":" if server.startswith("custom_local_mcp__") else ""
        if prefix + "find_tools" in names and prefix + "call_tool" in names:
            return prefix + "find_tools", prefix + "call_tool"
    if source in (None, "list_mcp"):
        for prefix in ("", "client:"):
            discover, invoke = prefix + "list_mcp", prefix + "execute_mcp"
            if discover in names and invoke in names:
                return discover, invoke
    return None, None


def client_status(client, session):
    """Project a trusted Task inventory, not the server's own tools/list."""
    unknown = {"status": "unknown"}
    if (not isinstance(client, dict) or not isinstance(session, str) or not session.strip()
            or client.get("app") != "Gemini.app" or client.get("session") != session):
        return unknown
    route = client.get("route")
    status = client.get("status")
    out = {"client": "Gemini.app", "route": route if route in ("hub", "stdio") else "unknown"}
    if status in ("not-registered", "disabled", "disconnected"):
        return dict(out, status=status)
    if status != "active" or out["route"] == "unknown":
        return dict(out, **unknown)
    server = client.get("server", "magpie" if route == "hub" else "intent-bridge")
    if route == "hub":
        if not is_magpie_server(server):
            return dict(out, **unknown)
    elif server != "intent-bridge":
        return dict(out, **unknown)
    version = client.get("version")
    if version is not None and type(version) is not int:
        return dict(out, **unknown)
    if version is not None and version != 2:
        return dict(out, status="wrong-version")
    direct = tool_names(client.get("direct"))
    if direct is None:
        return dict(out, **unknown)
    # One callable namespace, never a union of partial routes or a broker's catalog.
    prefixes = ["", "intent-bridge__", "intent_bridge__", "mcp__intent_bridge__", "mcp__intent-bridge__"]
    if route == "hub":
        prefixes.extend(["mcp__magpie__intent_bridge__", "mcp__magpie__intent-bridge__"])
    names = direct
    listings = [key for key in ("find_tools", "list_mcp") if key in client]
    if len(listings) > 1:
        return dict(out, **unknown)
    source = listings[0] if listings else None
    discover, invoke = discovery_pair(direct, server, source)
    invoker = "direct"
    # A result belongs to one Task and one server; never fill gaps from direct.
    if source:
        listing = client[source]
        if (not invoke or not isinstance(listing, dict) or type(listing.get("ok")) is not bool
                or listing.get("session") != session or listing.get("server") != server):
            return dict(out, **unknown)
        if not listing["ok"]:
            return dict(out, status="discovery-failed", server=server)
        names = tool_names(listing.get("tools"))
        if names is None:
            return dict(out, **unknown)
        prefixes = ["intent-bridge__", "intent_bridge__"] if route == "hub" else [""]
        invoker = invoke
    prefix = max(prefixes, key=lambda p: sum(p + t in names for t in BRIDGE_WORKER_TOOLS))
    missing = sorted(t for t in BRIDGE_WORKER_TOOLS if prefix + t not in names)
    if missing and discover and not source:
        return dict(out, status="discovery-required", next=discover, server=server)
    if version is None:
        return dict(out, **unknown)
    status = "missing-tools" if missing else "ready"
    if len(missing) == len(BRIDGE_WORKER_TOOLS) and names.intersection({"run_code", "mcp__magpie__run_code"}):
        status = "broker-only"
    return dict(out, version=2, server=server, discovery=discover if source else None, invoker=invoker,
                namespace=prefix, workerTools=sorted(BRIDGE_WORKER_TOOLS), missing=missing, status=status)


def registered_hub(registration):
    """Pin the expected route, not a claim about what a blank Task can call."""
    require(isinstance(registration, dict) and registration.get("app") == "Gemini.app"
            and registration.get("route") == "hub" and registration.get("status") == "enabled"
            and is_magpie_server(registration.get("server"))
            and registration.get("bridge") in ("intent-bridge", "intent_bridge"),
            "enabled Gemini Magpie Hub registration required")
    server = registration["server"]
    handles = tool_names(registration.get("handles"))
    discover, invoke = discovery_pair(handles or set(), server, "find_tools")
    require(discover, "registered Hub needs matching find_tools and call_tool")
    return dict(route="hub", server=server, namespace=registration["bridge"] + "__",
                discovery=discover, invoker=invoke)


def task_evidence(data):
    """Registration can constrain a Task result, never supply missing evidence."""
    status = client_status(data.get("client"), data["session"])
    if data.get("mode") != "two-stage":
        return status, None
    hub = registered_hub(data.get("registration"))
    if status["status"] == "discovery-required":
        if status["server"] != hub["server"] or status["next"] != hub["discovery"]:
            status = {"status": "unknown"}
    elif status["status"] == "ready":
        listing = data["client"].get("find_tools", {})
        if listing.get("truncated", False) is not False or any(status[k] != v for k, v in hub.items()):
            status = {"status": "unknown"}
    return status, hub


def handoff_target(data):
    note, worktree = data["note"], data["worktree"]
    require(re.fullmatch(r"[A-Za-z0-9._-]{1,128}", note) and note.lower() != "spec"
            and worktree.isascii() and worktree.isprintable() and Path(worktree).is_absolute()
            and ".." not in Path(worktree).parts, "invalid handoff note or worktree")
    return note, worktree


def worker_names(prefix):
    return f"{prefix}read_handoff, {prefix}claim_handoff, {prefix}read_notes, {prefix}settle_handoff"


def verified_trigger(data, status):
    """Compile the one allowed line from verified names. No send or reservation."""
    require(data.get("mode", "verified") == "verified", "literal mode must keep the exact approved line")
    require(status["status"] == "ready", "Gemini Task MCP tools: " + status["status"])
    note, worktree = handoff_target(data)
    prefix = status["namespace"]
    discover = status["discovery"]
    if not discover:
        discovery, method = "", "named MCP tools"
    elif discover.endswith("find_tools"):
        discovery = (f"Before file access, reuse this Task's {discover} result for {prefix.removesuffix('__')} "
                     "or call it once if absent. Stop on failure or missing names; no retry or route switch. ")
        method = f"only {status['invoker']}(name, arguments) for these MCP tools"
    else:
        discovery = f"Before file access, call Gemini {discover} once unless all four tools are visible. "
        method = "native " + status["invoker"]
    return (f"{discovery}On {status['server']} use {method}: {worker_names(prefix)}. Read, verify owner and folder, "
            f"claim once and follow handoff {note} in {worktree}. "
            "Read planned noteIds batches sequentially on that claim; block on missing IDs, truncation or client omissions. "
            "Stop on missing tools, denial or failed claim. No run_code, CLI, shell or repo writes.")


def compile_trigger(data):
    """Compile both the message and its ledger binding from the same evidence."""
    status, hub = task_evidence(data)
    if hub is None:
        return verified_trigger(data, status), dict(route=status["route"], namespace=status["namespace"])

    require(data.get("twoStageApproved") is True and data.get("serverPassed") is True,
            "two-stage approval and installed server preflight required")
    require(isinstance(data.get("session"), str) and data["session"].strip(), "missing Task session")
    require("client" not in data or status["status"] == "discovery-required",
            "expected pending discovery on the registered Hub")
    note, worktree = handoff_target(data)
    line = (f"First, on {hub['server']} call {hub['discovery']} once for Intent Bridge. "
            "Before file access, handoff reads or claims, require one complete result in this Task listing all four exact v2 names: "
            f"{worker_names(hub['namespace'])}. Otherwise stop and report here; no retry or route switch. "
            f"Only then use {hub['invoker']}(name, arguments) for those names. Read handoff {note} by noteId, "
            f"verify owner and exact folder {worktree}, claim once and follow the handoff. "
            "Read planned noteIds batches sequentially on that claim; block on missing IDs, truncation or client omissions. "
            "Stop on denial, failed claim or lost receipt. After work, settle once with report and owner notification. "
            "No run_code, CLI, shell or repo writes.")
    return line, hub


def folder(ui, worktree):
    require(ui.get("completeMenu") is True and ui.get("allFiles") in ("off", "absent"),
            "folder menu incomplete or All files unsafe")
    target = Path(worktree)
    require(target.is_absolute() and ".." not in target.parts, "expected absolute worktree")
    for key in ("approved", "listed", "checked"):
        require(isinstance(ui.get(key), list) and all(isinstance(path, str) for path in ui[key]),
                "need exact folder rows")
    approved = {path for path in set(ui["approved"]).intersection(ui["listed"])
                if Path(path) == target or Path(path) in target.parents}
    if approved.intersection(ui["checked"]):
        return None
    require(approved, "no approved folder covers the worktree")
    return max(approved, key=lambda path: len(Path(path).parts))


def validate(d, now):
    for key in ("workspace", "note", "owner", "operator", "attempt", "round", "window", "session"):
        require(isinstance(d.get(key), str) and d[key].strip(), "incomplete dispatch identity")
    require(d.get("eligible") is True and d.get("briefApproved") is True and d.get("ownerActive") is True
            and d["note"].lower() != "spec", "bind fresh eligible note, approved brief and active owner first")
    grant = d.get("grant", {})
    scope = grant.get("scope")
    require(grant.get("issuer") == "principal" and grant.get("app") == "Gemini.app"
            and grant.get("operator") == d["operator"] and grant.get("window") == d["window"]
            and scope in ("one-send", "standing"), "missing scoped Principal approval")
    policy = grant.get("hostPolicy")
    require(policy == "bounded-lcu" or (policy == "lease" and grant.get("leaseId")
            and grant.get("leaseActive") is True), "host grant unavailable")
    if scope == "standing":
        start = expires = None
    else:
        start, expires = grant.get("start"), grant.get("expires")
        require(type(start) is int and type(expires) is int
                and start <= now < expires, "outside approved interval")
    line = d["line"]
    require(line and line.isprintable() and not line.lstrip().startswith("@"), "invalid one-line message")
    if d["mode"] == "literal":
        require(d.get("literalApproved") is True, "no explicit literal instruction")
        route = dict(route=None, namespace=None)
    else:
        if d["mode"] == "verified":
            require(d.get("serverPassed") is True, "verified server preflight required")
        expected, route = compile_trigger(d)
        require(line == expected, "trigger differs from bound MCP route, note or worktree")
    ui = d["ui"]
    require(ui.get("healthy") is True and ui.get("takeover") is False and ui.get("modal") is False
            and ui.get("task") is True and ui.get("window") == d["window"], "stop desktop actions")
    require(ui.get("settings") == "current" or (ui.get("settings") == "pinned"
            and ui.get("requiredModel") and ui.get("requiredModel") == ui.get("taskModel")
            and ui.get("requiredEffort") and ui.get("requiredEffort") == ui.get("taskEffort")),
            "required Task binding not verified")
    for target in [d["worktree"], *d.get("additionalWorktrees", [])]:
        require(folder(ui, target) is None, "verify checked coverage first")
    return {**{k: d[k] for k in ("workspace", "note", "owner", "round", "attempt", "operator",
                                  "session", "window", "mode", "worktree")},
            "additionalWorktrees": d.get("additionalWorktrees", []),
            **route,
            "settings": ui["settings"], "taskModel": ui.get("taskModel"), "taskEffort": ui.get("taskEffort"),
            "scope": scope, "start": start, "expires": expires, "policy": policy,
            "leaseId": grant.get("leaseId"), "sha256": hashlib.sha256(line.encode()).hexdigest()}


def advance(state, op, d, now):
    if op == "takeover":
        # Manual control may win the race before the launcher has even staged.
        if not state:
            state.update(binding={}, stopped=True, releaseAcknowledged=False)
        if not state.get("spent"):
            state.update(stage="uncertain", spent=True, origin=now, evidence="takeover")
        return {"action": "stop"}
    if op == "stage":
        require(not state, "already reserved; inspect status, never stage twice")
        binding = validate(d, now / 1e9)
        text = d["ui"]["composer"]
        if text != "":
            fragment = d.get("fragment", {})
            require(text == fragment.get("text") == "@" and fragment.get("replacementApproved") is True
                    and fragment.get("initialEmpty") is True and fragment.get("unchanged") is True
                    and all(fragment.get(k) == d[k] for k in ("operator", "session", "window", "attempt")),
                    "preserve draft; do not edit or navigate")
        state.update(binding=binding, stage="reserved", spent=False, origin=now, initialEmpty=text == "",
                     stopped=False, releaseAcknowledged=False)
        return {"action": "replace-fragment" if text else "stage"}
    require(state, "no matching reservation")
    if op == "status":
        return state
    if op == "event":
        origin = d["origin"]
        if (not state["binding"] or state["binding"]["attempt"] != d["attempt"] or type(origin) is not int
                or not state["origin"] < origin <= now):
            return {"changed": False}
        if d["stage"] == "observed" and state["stage"] == "uncertain" and d.get("evidence") == "submitted-turn":
            state.update(stage="observed", origin=origin, evidence="submitted-turn")
        elif d["stage"] == "stopped" and not state["stopped"]:
            state.update(stopped=True, origin=origin)
            if not state["spent"]:
                state.update(stage="not-sent")
        elif (d["stage"] == "released" and state["stopped"] and not state["releaseAcknowledged"]
              and state["binding"]["policy"] == "lease" and d.get("leaseId") == state["binding"]["leaseId"]
              and d.get("evidence") == "host-ack"):
            state.update(releaseAcknowledged=True, origin=origin)
        else:
            return {"changed": False}
        return {"changed": True}
    require(not state["spent"], "spent; reconcile without replay")
    require(op == "spend" and not state["stopped"] and validate(d, now / 1e9) == state["binding"],
            "reservation stopped or mismatched")
    require(d["ui"]["composer"] == d["line"] and d["ui"].get("enabled") is True,
            "verify full text and enabled Send")
    state.update(stage="uncertain", spent=True, origin=now, evidence="click-reserved")
    return {"action": "click-once"}


def transition(path, op, data):
    # One row per workspace/note also prevents a different round or owner from
    # reopening that note. Only return a click decision after a durable commit.
    key = (data["workspace"], data["note"])
    require(all(isinstance(k, str) and k and k == k.strip() for k in key), "invalid dispatch key")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS attempts (workspace TEXT, note TEXT, body TEXT, PRIMARY KEY(workspace,note))")
        row = db.execute("SELECT body FROM attempts WHERE workspace=? AND note=?", key).fetchone()
        state = json.loads(row[0]) if row else {}
        result = advance(state, op, data, time.time_ns())
        if op != "status" and result.get("changed") is not False:
            db.execute("INSERT OR REPLACE INTO attempts VALUES (?,?,?)", (*key, json.dumps(state)))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("op", choices=["resolve", "client", "trigger", "stage", "spend", "status", "event", "takeover"])
    parser.add_argument("--skill")
    parser.add_argument("--lcu")
    args = parser.parse_args()
    try:
        if args.op == "resolve":
            result = resolve(args.skill, args.lcu)
        else:
            data = json.load(sys.stdin, object_pairs_hook=unique_json_object)
            if args.op == "client":
                result, _ = task_evidence(data)
            elif args.op == "trigger":
                line, _ = compile_trigger(data)
                result = {"line": line}
            else:
                os.umask(0o077)
                folder_path = Path.home() / ".local/state/grimoire"
                folder_path.mkdir(mode=0o700, parents=True, exist_ok=True)
                result = transition(folder_path / "gemini.sqlite3", args.op, data)
    except Hold as error:
        print(json.dumps({"hold": str(error)}))
        return 1
    except (ValueError, TypeError, IndexError, KeyError, AttributeError, OSError, sqlite3.Error, subprocess.SubprocessError):
        print('{"hold":"invalid evidence, installation or local ledger unavailable"}')
        return 2
    print(json.dumps(result))
    return int(args.op == "client" and result["status"] != "ready")


if __name__ == "__main__":
    sys.exit(main())
