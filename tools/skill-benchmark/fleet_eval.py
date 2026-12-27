#!/usr/bin/env python3
"""Offline paired tool replays. See README for fixture syntax and evidence limits."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from _common import discover_repo_root, load_strict_json

ROOT = discover_repo_root()
DRIVER = HERE / "fleet_pi_driver.mjs"
RUST = "tools/headless-exec/rust"
AUDIT = "skills/evaluate-open-source/scripts/supply_chain_audit.py"
HOOK = "tools/headless-exec/pi-package/z-headless-exec.ts"
EXTENSIONS = {"role-guard", "pm-no-file-guard", "puck-pre-capture", "puck-context-shaper"}
OPS = {
    "ws.task.getMyTask", "ws.note.create", "ws.note.read", "ws.script.create",
    "ws.script.start", "ws.agent.create", "ws.agent.delegate", "ws.agent.watch",
    "ws.agent.status", "ws.agent.send", "ws.agent.retire", "ws.indirectDelegate",
    "quickjs.TextEncoder", "quickjs.nodeRepl", "quickjs.bytes",
    "meta_skill__search", "meta_skill__show", "meta_skill__load", "ctx_execute",
    "ctx_search", "write", "compress", "context", "wake", "url", "hook", "audit",
}
KINDS = ("fault", "control")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def validate_audit_state(mode, state):
    fields = ("direct_results", "transitive_results") if mode == "npm" else ()
    require(set(state) <= set(fields), "unsupported audit state")
    for field in fields:
        results = state.get(field)
        require(isinstance(results, list), f"expected list for {field}")
        for result in results:
            require(isinstance(result, dict) and set(result) <= {"vulns"}, f"invalid result in {field}")
            vulns = result.get("vulns", [])
            require(isinstance(vulns, list), f"invalid vulns in {field}")
            for advisory in vulns:
                require(isinstance(advisory, dict) and set(advisory) == {"id"}
                        and isinstance(advisory["id"], str) and advisory["id"].strip(),
                        f"invalid advisory in {field}")


def validate(suite):
    require(not re.search(r"/(?:Users|home)/[\w.-]+/", json.dumps(suite)), "nonportable home path")
    require(suite.get("schema_version") == 2 and suite.get("class"), "expected fleet schema 2 and class")
    pairs = suite.get("pairs")
    require(isinstance(pairs, list) and pairs, "missing pairs")
    seen = set()
    for pair in pairs:
        name = pair["id"]
        require(name and name not in seen, f"duplicate or empty pair: {name}")
        seen.add(name)
        require(pair["layer"] in ("handler", "replay"), "unknown layer")
        require(pair["role"] in {p.stem for p in (ROOT / "specialists").glob("*.md")}, "unknown role")
        owner = pair["owner"]
        require(owner.startswith(("skills/", "specialists/", "pi-extensions/", "tools/headless-exec/"))
                and not Path(owner).is_absolute() and ".." not in Path(owner).parts
                and (ROOT / owner).resolve().is_relative_to(ROOT) and (ROOT / owner).is_file(),
                f"invalid owner: {owner}")
        exts = pair.get("extensions", [])
        require(set(exts) <= EXTENSIONS and len(set(exts)) == len(exts), "unsupported extension")
        for kind in KINDS:
            case = pair.get(kind)
            require(isinstance(case, dict), f"{name}: missing {kind}")
            require(set(case) <= {"steps", "state", "expect"}, "unsupported case key")
            require(len(json.dumps(case)) <= 65536, "case exceeds 64 KiB")
            state = case.get("state", {})
            require(isinstance(state, dict), "invalid state")
            padding = state.get("padding", 0)
            require(type(padding) is int and 0 <= padding <= 32768, "invalid padding")
            steps = case["steps"]
            require(isinstance(steps, list) and 0 < len(steps) <= 20, "expected 1–20 steps")
            require(isinstance(case["expect"], dict) and case["expect"], "missing assertions")
            for key, value in case["expect"].items():
                match = re.fullmatch(r"(?:trace\.(\d+)|final)\.[\w.-]+", key)
                require(match and int(match[1] or 0) < len(steps), f"invalid assertion: {key}")
                if isinstance(value, dict):
                    require(set(value) in ({"contains"}, {"absent"}) and
                            isinstance(next(iter(value.values())), str), "unsupported assertion")
            for step in steps:
                require(isinstance(step, list) and step and step[0] in OPS, f"unsupported operation: {step}")
                if step[0] == "hook":
                    require(len(steps) == 1 and len(step) == 3 and step[1] in ("complete", "held") and step[2] in (0, 1, 101),
                            "unsupported hook fixture")
                if step[0] == "audit":
                    require(len(steps) == 1 and len(step) == 3 and step[1] in ("legacy", "modern")
                            and step[2] in ("help", "npm", "toml"), "unsupported audit fixture")
                    validate_audit_state(step[2], state)
        require(any(pair["fault"].get(k) != pair["control"].get(k) for k in ("steps", "state")), f"{name}: identical fault and control")


def _populate_supply_chain_cache(cache_dir: Path, *, direct_results: list, transitive_results: list) -> None:
    """Populate exact CachingHttp SHA-256 offline cache entries for npm direct + transitive audit."""
    now = time.time()

    def write_entry(method: str, url: str, payload: dict[str, Any] | None, body: dict[str, Any], status: int = 200) -> None:
        body_key = json.dumps(payload, sort_keys=True) if payload else ""
        digest = hashlib.sha256(f"{method} {url} {body_key} anon".encode("utf-8")).hexdigest()[:32]
        out = {"__meta": {"fetched_at": now, "status": status}, "body": body}
        (cache_dir / f"{digest}.json").write_text(json.dumps(out), encoding="utf-8")

    # Direct npm dep: alpha@1.2.3
    write_entry(
        "GET",
        "https://registry.npmjs.org/alpha",
        None,
        {
            "name": "alpha",
            "dist-tags": {"latest": "1.2.3"},
            "versions": {"1.2.3": {"name": "alpha", "version": "1.2.3"}},
            "maintainers": [{"name": "alice"}, {"name": "bob"}],
        },
    )
    write_entry("GET", "https://api.npmjs.org/downloads/point/last-week/alpha", None, {"downloads": 50000})

    # Direct OSV batch query for [("npm", "alpha", "1.2.3")]
    direct_payload = {"queries": [{"package": {"name": "alpha", "ecosystem": "npm"}, "version": "1.2.3"}]}
    write_entry("POST", "https://api.osv.dev/v1/querybatch", direct_payload, {"results": direct_results})

    # Transitive OSV batch query for [("npm", "beta", "2.0.0")]
    trans_payload = {"queries": [{"package": {"name": "beta", "ecosystem": "npm"}, "version": "2.0.0"}]}
    write_entry("POST", "https://api.osv.dev/v1/querybatch", trans_payload, {"results": transitive_results})


def interpreter(version):
    legacy = version == "legacy"
    if (legacy and sys.version_info[:2] == (3, 9)) or (not legacy and sys.version_info >= (3, 11)):
        return sys.executable
    if legacy:
        return shutil.which("python3.9")
    for minor in range(11, 16):
        python = shutil.which(f"python3.{minor}")
        if python:
            return python
    if shutil.which("uv"):
        found = subprocess.run(["uv", "python", "find", "--offline", ">=3.11"],
                               capture_output=True, text=True, timeout=5)
        if not found.returncode:
            return found.stdout.strip()
    return None


def audit(root, version, mode, state):
    python = interpreter(version)
    require(python, f"missing {version} Python runtime")
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        cache = work / "cache"
        cache.mkdir()
        args = ["--help"]
        if mode != "help":
            args = [".", "--offline", "--cache", "cache", "--format", "json"]
            if mode == "toml":
                (work / "Cargo.toml").write_text('[dependencies]\nexample = "1.0.0"\n')
            else:
                (work / "package.json").write_text('{"dependencies":{"alpha":"1.2.3"}}')
                packages = {
                    "node_modules/" + name: {
                        "version": version, "integrity": "sha512-fixture",
                        "resolved": f"https://registry.npmjs.org/{name}/-/{name}-{version}.tgz",
                    }
                    for name, version in (("alpha", "1.2.3"), ("beta", "2.0.0"))
                }
                (work / "package-lock.json").write_text(json.dumps({"lockfileVersion": 3, "packages": packages}))
                _populate_supply_chain_cache(cache, **state)
        proc = subprocess.run([python, "-I", "-B", str(root / AUDIT), *args], cwd=td, env={"HOME": td},
                              text=True, capture_output=True, timeout=8)
        item = {"python": subprocess.check_output([python, "-V"], text=True).strip(),
                "exit": proc.returncode, "stderr": proc.stderr.replace(str(root), ".")[:800]}
        if proc.returncode == 0 and mode != "help":
            report = json.loads(proc.stdout)
            item.update(direct=report["dependencies"][0]["signals"]["advisories"]["state"],
                        checked=report["transitive"]["checked"], flagged=report["transitive"]["flagged"],
                        notes=report["notes"])
        return item


def check(actual, expected):
    if isinstance(expected, dict):
        if "contains" in expected:
            return isinstance(actual, str) and expected["contains"] in actual
        if "absent" in expected:
            return isinstance(actual, str) and expected["absent"] not in actual
        raise ValueError(f"unsupported assertion: {expected}")
    return type(actual) is type(expected) and actual == expected


def replay(pair, case, seed, root=ROOT, binary=None):
    steps = case["steps"]
    state = case.get("state", {})
    if steps[0][0] == "audit":
        result = {"trace": [audit(root, *steps[0][1:], state=state)], "final": {}}
    else:
        request = {"role": pair["role"], "extensions": pair.get("extensions", []),
                   "state": state, "steps": steps, "seed": seed}
        with tempfile.TemporaryDirectory() as td:
            env = {"HOME": td, "TMPDIR": td, "PATH": os.defpath}
            if any(s[0] == "hook" for s in steps):
                prepare_hook(Path(td), binary, steps)
                env["PATH"] = td + os.pathsep + os.defpath
            run = subprocess.run([shutil.which("node"), "--experimental-strip-types", str(DRIVER), str(root)],
                                 cwd=td, env=env, text=True, input=json.dumps(request), capture_output=True, timeout=15)
            require(not run.returncode, run.stderr[:1500])
            result = json.loads(run.stdout)
    require(len(result["trace"]) == len(steps), "incomplete replay")
    errors = []
    for key, expected in case["expect"].items():
        actual = result
        for field in key.split("."):
            if isinstance(actual, list) and field.isdigit() and int(field) < len(actual):
                actual = actual[int(field)]
            elif isinstance(actual, dict) and field in actual:
                actual = actual[field]
            else:
                actual = None
                break
        if actual is None or not check(actual, expected):
            errors.append({"field": key, "expected": expected, "observed": actual})
    return dict(result, steps=steps, attempts=len(steps), passed=not errors, first_divergence=errors[0] if errors else None)


def prepare_hook(work, binary, steps):
    require(len(steps) == 1, "hook runs in an isolated session")
    _, mode, status = steps[0]
    for name in ("headless-run", "headless-hook", "headless-exec"):
        (work / name).symlink_to(binary)
    cargo = work / "cargo"
    cargo.write_text(f"#!/bin/sh\necho evidence >&2\nexit {int(status)}\n")
    rtk = work / "rtk"
    hold = "sleep 1 &" if mode == "held" else ""
    rtk.write_text(f"""#!/bin/sh
if [ "$1" = rewrite ]; then
  {hold}
  printf 'rtk %s\\r\\n' "$2"
  exit 0
fi
exec "$@"
""")
    for file in (cargo, rtk):
        file.chmod(0o700)


def build_hook(root, target):
    subprocess.run(["cargo", "build", "--offline", "--locked", "--manifest-path", str(root / RUST / "Cargo.toml"),
                    "--target-dir", str(target)], check=True, timeout=120)
    return target / "debug/headless-exec"


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args])


def owner_swap(owner, ref, dest):
    for folder in ("specialists", "skills", "pi-extensions", "tools/headless-exec"):
        shutil.copytree(ROOT / folder, dest / folder, ignore=shutil.ignore_patterns("target", "__pycache__"))
    shutil.copyfile(ROOT / "AGENTS.md", dest / "AGENTS.md")
    (dest / owner).write_bytes(git("show", f"{ref}:{owner}"))
    return dest


def evaluate(suites, seed, ref, scratch):
    hashes = {p.name: sha(p) for p in (Path(__file__), DRIVER, ROOT / "AGENTS.md", ROOT / "tools/_common.py")}
    hashes.update({str(p.relative_to(ROOT)): sha(p) for pattern in (
        "specialists/*.md", "skills/*/SKILL.md", "pi-extensions/*.ts", AUDIT, HOOK, RUST + "/src/*.rs",
        RUST + "/Cargo.*") for p in ROOT.glob(pattern)})
    summary = {}
    results = []
    for path, suite in suites:
        label = suite["class"]
        hashes["fixture:" + label] = sha(path)
        counts = summary[label] = Counter()
        for pair in suite["pairs"]:
            dest = scratch / str(len(results))
            root = owner_swap(pair["owner"], ref, dest) if ref else ROOT
            binary = None
            if any(s[0] == "hook" for k in KINDS for s in pair[k]["steps"]):
                binary = build_hook(root, (dest if ref else scratch) / "target")
                hashes["binary:" + pair["id"]] = sha(binary)
            for kind in KINDS:
                result = replay(pair, pair[kind], seed, root, binary)
                passed = result["passed"]
                if kind == "control":
                    verdict = "control_pass" if passed else "control_fail"
                elif pair["layer"] == "handler":
                    verdict = "protected" if passed else "red"
                else:
                    verdict = "replayed" if passed else "sandbox_mismatch"
                counts[pair["layer"] + "." + verdict] += 1
                results.append({
                    **result, "class": label, "pair": pair["id"], "kind": kind, "layer": pair["layer"],
                    "owner": pair["owner"], "owner_hash": sha(root / pair["owner"]), "verdict": verdict,
                })
    return {"head": git("rev-parse", "HEAD").decode().strip(), "owner_ref": ref, "seed": seed,
            "node": subprocess.check_output(["node", "-v"], text=True).strip(), "python": platform.python_version(),
            "hashes": hashes, "summary": summary, "results": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["validate", "run"])
    parser.add_argument("--suite", type=Path, action="append")
    parser.add_argument("--seed", type=int, default=1337)
    parser.add_argument("--owner-ref", help="replace just each pair's owner from a Git ref in scratch")
    parser.add_argument("--output", type=Path, help="full JSON receipt; otherwise stdout")
    args = parser.parse_args()
    paths = args.suite or sorted((HERE / "suites/fleet").glob("*.json"))
    suites = [(p, load_strict_json(p)) for p in paths]
    require(suites, "no suites")
    for _, suite in suites:
        validate(suite)
    require(len({s["class"] for _, s in suites}) == len(suites), "duplicate class")
    if args.action == "validate":
        print(f"{len(suites)} suites, {sum(len(s['pairs']) for _, s in suites)} pairs")
        return 0
    ref = git("rev-parse", "--verify", "--end-of-options", args.owner_ref + "^{commit}").decode().strip() if args.owner_ref else None
    with tempfile.TemporaryDirectory() as td:
        report = evaluate(suites, args.seed, ref, Path(td))
    if args.output:
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
        print(json.dumps(report["summary"], indent=2))
    else:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    return int(any(not r["passed"] for r in report["results"]))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as exc:
        print(f"fleet error: {exc}", file=sys.stderr)
        sys.exit(2)
