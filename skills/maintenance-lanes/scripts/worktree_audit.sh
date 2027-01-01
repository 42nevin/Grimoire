#!/usr/bin/env bash
# Keep the shell entry point; Python 3 reads NUL-delimited Git records losslessly.
set -eu
exec python3 - "$@" <<'PY'
import argparse
import json
import os
import subprocess
import time

parser = argparse.ArgumentParser(prog="worktree_audit.sh", allow_abbrev=False, description=(
    "Inventory secondary Git worktrees, not removal permission. Offline by default. "
    "REMOTE compares a local origin tracking ref, not the live server. "
    "Paths use JSON string escapes without the enclosing quotes."))
parser.add_argument("-b", "--base", help="target commit or ref for ancestry")
parser.add_argument("--fetch", action="store_true", help="explicitly refresh the origin target first")
parser.add_argument("repo", nargs="?", default=".")
args = parser.parse_args()
try:
    os.chdir(args.repo)
except OSError as error:
    parser.error(str(error))
os.environ.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0")


def git(*args, path="."):
    return subprocess.run(["git", "-C", path, "-c", "core.fsmonitor=false", *args],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def value(*args, path="."):
    r = git(*args, path=path)
    if r.returncode or r.stderr:
        return None
    return os.fsdecode(r.stdout.removesuffix(b"\n"))


def commit(ref):
    return value("rev-parse", "--verify", "--end-of-options", ref + "^{commit}")


def escaped(s):
    return json.dumps(s)[1:-1]


default = value("symbolic-ref", "--short", "refs/remotes/origin/HEAD")
refs = [args.base] if args.base is not None else [default, "origin/main", "origin/master", "main", "master"]
base = next((ref for ref in refs if ref and commit(ref)), None)
if not base:
    parser.error("no base commit resolved; pass -b <ref> in a Git repository")
if args.fetch:
    if base == "origin/HEAD":
        base = default
    if not base or not base.startswith("origin/") or git("check-ref-format", "refs/remotes/" + base).returncode:
        parser.error("--fetch requires an origin/<branch> target")
    spec = "+refs/heads/" + base[len("origin/"):] + ":refs/remotes/" + base
    if git("fetch", "--no-tags", "--no-recurse-submodules", "origin", spec).returncode:
        parser.error("fetch failed; refusing stale target")
target = commit(base)
listing = git("worktree", "list", "--porcelain", "-z")
if not target or listing.returncode or listing.stderr or not listing.stdout.endswith(b"\0\0"):
    parser.error("incomplete worktree inventory or unresolved target")


def status(path):
    r = git("status", "--porcelain=v1", "-z", "-uall", "--ignored", "--no-renames",
            "--ignore-submodules=none", path=path)
    if r.returncode or r.stderr or (r.stdout and not r.stdout.endswith(b"\0")):
        return "unknown"
    counts = dict(wip=0, scratch=0, ignored=0)
    for entry in r.stdout.split(b"\0")[:-1]:
        counts[{b"??": "scratch", b"!!": "ignored"}.get(entry[:2], "wip")] += 1
    return ",".join(f"{k}:{v}" for k, v in counts.items() if v) or "clean"


def remote(branch, head):
    if not branch:
        return "detached"
    ref = "refs/remotes/origin/" + branch
    tip = commit(ref)
    if not tip:
        return "no-local-ref" if git("show-ref", "--verify", "--quiet", ref).returncode == 1 else "unknown"
    if tip == head:
        return "same-tip"
    lr = value("rev-list", "--left-right", "--count", tip + "..." + head)
    if not lr:
        return "unknown"
    parts = lr.split()
    if len(parts) != 2 or not (parts[0].isdigit() and parts[1].isdigit()):
        return "unknown"
    behind, ahead = int(parts[0]), int(parts[1])
    if ahead > 0 and behind > 0:
        return f"diverged:+{ahead},-{behind}"
    if ahead > 0:
        return f"ahead:{ahead}"
    if behind > 0:
        return f"behind:{behind}"
    return "same-tip"


records = []
for block in listing.stdout[:-2].split(b"\0\0"):
    fields = {}
    for line in block.split(b"\0"):
        key, _, val = os.fsdecode(line).partition(" ")
        fields[key] = val
    if fields:
        records.append(fields)

if not records or "worktree" not in records[0]:
    parser.error("incomplete worktree inventory")

print(f"# base: {escaped(base)} {target} (primary: {escaped(records[0]['worktree'])})")
print("SIZE_KiB\tAGE\tHEAD\tANCESTOR\tDIRTY\tREMOTE\tLOCKED\tLIVENESS\tBRANCH\tWORKTREE")
for wt in records[1:]:
    path = wt["worktree"]
    branch = wt.get("branch", "").removeprefix("refs/heads/")
    head = wt.get("HEAD", "unknown")
    size = age = ancestor = tracking = dirty = "unknown"
    if not os.path.isdir(path):
        dirty = "missing"
    elif (os.path.isfile(os.path.join(path, ".git")) and
          value("rev-parse", "--verify", "HEAD", path=path) == head):
        dirty = status(path)
        tracking = remote(branch, head)
        mb = git("merge-base", "--is-ancestor", head, target)
        ancestor = {0: "yes", 1: "no"}.get(mb.returncode, "unknown") if not mb.stderr else "unknown"
        timestamp = value("log", "-1", "--format=%ct", head)
        if timestamp and timestamp.isdigit():
            age = f"{(int(time.time()) - int(timestamp)) // 86400}d"
        du = subprocess.run(["du", "-sk", path], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        if not du.returncode and du.stdout:
            size = du.stdout.split()[0].decode("ascii")
    print(size, age, head, ancestor, dirty, tracking, "yes" if "locked" in wt else "no",
          "unknown", escaped(branch or "(detached)"), escaped(path), sep="\t")
PY
