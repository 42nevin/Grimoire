#!/usr/bin/env python3
"""Zero-network offline unit tests for skills/evaluate-open-source/scripts/supply_chain_audit.py."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "skills" / "evaluate-open-source" / "scripts" / "supply_chain_audit.py"


def _load_mod():
    spec = importlib.util.spec_from_file_location("supply_chain_audit", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["supply_chain_audit"] = mod
    spec.loader.exec_module(mod)
    return mod


class FakeCachingHttp:
    """In-memory stub for CachingHttp — guarantees zero network access."""

    def __init__(self, responses: dict[str, object], mod) -> None:
        self.responses = responses
        self.mod = mod
        self.calls: list[tuple[str, str]] = []
        self.post_payloads: list[tuple[str, dict]] = []
        self.cache_caveat = None
        self.stats = {"hits": 0, "fetched": 0, "offline_misses": 0, "errors": 0, "stale": 0}

    def get_json(self, url: str, headers=None):
        self.calls.append(("GET", url))
        if url not in self.responses:
            raise self.mod.NotFound(f"404 {url}")
        val = self.responses[url]
        if isinstance(val, Exception):
            raise val
        return val

    def post_json(self, url: str, payload: dict):
        self.calls.append(("POST", url))
        self.post_payloads.append((url, payload))
        val = self.responses.get(url)
        if callable(val):
            return val(payload)
        if val is None:
            return {"results": [{} for _ in payload.get("queries", [])]}
        return val


class SupplyChainAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mod = _load_mod()

    def test_p0_scorecard_zero_scores_flagged_and_high_scores_clean(self) -> None:
        # Worst-case 0 scores on Token-Permissions and Code-Review must be FLAGGED, never CLEAN.
        dep_bad = self.mod.Dependency(ecosystem="npm", name="badpkg", repo="github.com/org/bad")
        http_bad = FakeCachingHttp(
            {
                "https://api.github.com/repos/org/bad": {
                    "pushed_at": "2026-12-01T00:00:00Z",
                    "archived": False,
                },
                "https://api.scorecard.dev/projects/github.com/org/bad": {
                    "checks": [
                        {"name": "Dangerous-Workflow", "score": 10},
                        {"name": "Binary-Artifacts", "score": 10},
                        {"name": "Token-Permissions", "score": 0},
                        {"name": "Code-Review", "score": 0},
                    ]
                },
            },
            self.mod,
        )
        self.mod._enrich_repo_and_scorecard(http_bad, dep_bad, None)
        self.assertEqual(dep_bad.signals["token_permissions"].state, self.mod.State.FLAGGED)
        self.assertEqual(dep_bad.signals["code_review"].state, self.mod.State.FLAGGED)
        self.assertEqual(dep_bad.signals["dangerous_workflow"].state, self.mod.State.CLEAN)

        # Clean high scores pass cleanly.
        dep_good = self.mod.Dependency(ecosystem="npm", name="goodpkg", repo="github.com/org/good")
        http_good = FakeCachingHttp(
            {
                "https://api.github.com/repos/org/good": {
                    "pushed_at": "2026-12-01T00:00:00Z",
                    "archived": False,
                },
                "https://api.scorecard.dev/projects/github.com/org/good": {
                    "checks": [
                        {"name": "Dangerous-Workflow", "score": 10},
                        {"name": "Binary-Artifacts", "score": 10},
                        {"name": "Token-Permissions", "score": 10},
                        {"name": "Code-Review", "score": 9},
                    ]
                },
            },
            self.mod,
        )
        self.mod._enrich_repo_and_scorecard(http_good, dep_good, None)
        self.assertEqual(dep_good.signals["token_permissions"].state, self.mod.State.CLEAN)
        self.assertEqual(dep_good.signals["code_review"].state, self.mod.State.CLEAN)

    def test_p0_npm_audits_locked_version_not_latest(self) -> None:
        packument = {
            "dist-tags": {"latest": "2.0.0"},
            "maintainers": [{"name": "alice"}, {"name": "bob"}],
            "repository": {"url": "https://github.com/org/demo.git"},
            "versions": {
                "1.0.0": {
                    "version": "1.0.0",
                    "deprecated": "critical bug in 1.x",
                    "hasInstallScript": True,
                    "dist": {},
                },
                "2.0.0": {
                    "version": "2.0.0",
                    "hasInstallScript": False,
                    "dist": {"attestations": {"url": "https://registry.npmjs.org/att"}},
                },
            },
        }
        http = FakeCachingHttp({"https://registry.npmjs.org/demo": packument}, self.mod)
        meta_old = self.mod.fetch_npm(http, "demo", "1.0.0")
        self.assertTrue(meta_old["version_found"])
        self.assertEqual(meta_old["deprecated"], "critical bug in 1.x")
        self.assertTrue(meta_old["has_install_script"])
        self.assertFalse(meta_old["provenance"])

        meta_latest = self.mod.fetch_npm(http, "demo", "2.0.0")
        self.assertTrue(meta_latest["version_found"])
        self.assertIsNone(meta_latest["deprecated"])
        self.assertFalse(meta_latest["has_install_script"])
        self.assertTrue(meta_latest["provenance"])

        # Missing locked version must NOT fall back to latest; version_found must be False
        meta_missing = self.mod.fetch_npm(http, "demo", "1.5.0")
        self.assertFalse(meta_missing["version_found"])
        self.assertIsNone(meta_missing["has_install_script"])

    def test_p1_go_replace_marks_non_registry_and_never_queries_original(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            (proj / "go.mod").write_text(
                """module example.com/app

go 1.21

require (
    github.com/orig/replaced v1.2.3
    github.com/orig/kept v0.9.0
    github.com/orig/indirect-rep v1.0.0 // indirect
)

replace (
    github.com/orig/replaced => ../local-fork
    github.com/orig/indirect-rep v1.0.0 => github.com/fork/ind v1.0.1
)
""",
                encoding="utf-8",
            )
            deps, notes = self.mod._parse_go(proj)
            by_name = {d.name: d for d in deps}
            self.assertIsNotNone(by_name["github.com/orig/replaced"].non_registry_reason)
            self.assertIn("../local-fork", by_name["github.com/orig/replaced"].non_registry_reason)
            self.assertIsNone(by_name["github.com/orig/kept"].non_registry_reason)
            self.assertTrue(any("replaced" in n for n in notes))

            att, unv, src = self.mod._go_all_indirect(proj)
            self.assertEqual(src, "go.mod")
            self.assertEqual(att, [])
            self.assertEqual(len(unv), 1)
            self.assertEqual(unv[0]["name"], "github.com/orig/indirect-rep")

            # End-to-end run_audit with fake HTTP must NOT query proxy.golang.org for replaced module
            fake_http = FakeCachingHttp(
                {
                    "https://proxy.golang.org/github.com/orig/kept/@latest": {"Version": "v0.9.0"},
                    "https://api.github.com/repos/orig/kept": {"pushed_at": "2026-12-01T00:00:00Z", "archived": False},
                    "https://api.scorecard.dev/projects/github.com/orig/kept": {
                        "checks": [
                            {"name": "Dangerous-Workflow", "score": 10},
                            {"name": "Binary-Artifacts", "score": 10},
                            {"name": "Token-Permissions", "score": 10},
                            {"name": "Code-Review", "score": 8},
                        ]
                    },
                },
                self.mod,
            )
            with mock.patch.object(self.mod, "CachingHttp", return_value=fake_http), \
                 mock.patch.object(self.mod, "detect_gh_token", return_value=None):
                artifact = self.mod.run_audit(proj, cache_dir=proj / "cache", offline=False)
            queried_urls = [url for _m, url in fake_http.calls]
            self.assertFalse(any("replaced" in u for u in queried_urls), f"Replaced module was queried: {queried_urls}")
            dep_rep = next(d for d in artifact["dependencies"] if d["name"] == "github.com/orig/replaced")
            for crit in self.mod.CRITERIA:
                self.assertEqual(dep_rep["signals"][crit]["state"], "unassessable")

    def test_p1_gitlab_subgroup_slug_preserved(self) -> None:
        self.assertEqual(
            self.mod.normalize_repo_slug("https://gitlab.com/group/subgroup/repo.git"),
            "gitlab.com/group/subgroup/repo",
        )
        self.assertEqual(
            self.mod.normalize_repo_slug("https://gitlab.com/group/sub1/sub2/repo/-/tree/main"),
            "gitlab.com/group/sub1/sub2/repo",
        )
        self.assertEqual(
            self.mod.normalize_repo_slug("https://github.com/owner/repo/tree/main/pkg"),
            "github.com/owner/repo",
        )

    def test_p1_pypi_public_registry_validation(self) -> None:
        self.assertTrue(self.mod._is_public_pypi_registry("https://pypi.org/simple"))
        self.assertTrue(self.mod._is_public_pypi_registry("https://pypi.org/simple/"))
        self.assertFalse(self.mod._is_public_pypi_registry("https://packages.internal.example/simple"))
        self.assertFalse(self.mod._is_public_pypi_registry("http://pypi.org/simple"))
        self.assertFalse(self.mod._is_public_pypi_registry("https://pypi.org.evil.example/simple"))

    def test_p1_pypi_requirements_includes_and_continuations(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            (proj / "base.txt").write_text("requests==2.32.3\n", encoding="utf-8")
            (proj / "requirements.txt").write_text(
                "-r base.txt\nclick==8.1.7 \\\n  --hash=sha256:abc\n",
                encoding="utf-8",
            )
            deps, _notes = self.mod._parse_pypi(proj)
            by_name = {d.name: d for d in deps}
            self.assertIn("requests", by_name)
            self.assertEqual(by_name["requests"].version, "2.32.3")
            self.assertIn("click", by_name)
            self.assertEqual(by_name["click"].version, "8.1.7")

    def test_p1_npm_package_lock_v1_supported(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            (proj / "package-lock.json").write_text(
                json.dumps(
                    {
                        "name": "app",
                        "lockfileVersion": 1,
                        "dependencies": {
                            "lodash": {
                                "version": "4.17.21",
                                "resolved": "https://registry.npmjs.org/lodash/-/lodash-4.17.21.tgz",
                                "integrity": "sha512-abc",
                                "dependencies": {
                                    "nested-pkg": {
                                        "version": "1.0.0",
                                        "resolved": "https://private.example/nested.tgz",
                                        "integrity": "sha512-xyz",
                                    }
                                },
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            att, unv, src = self.mod._npm_all_locked(proj)
            self.assertEqual(src, "package-lock.json")
            self.assertEqual(att, [("npm", "lodash", "4.17.21", False)])
            self.assertEqual(len(unv), 1)
            self.assertEqual(unv[0]["name"], "nested-pkg")

    def test_p2_markdown_escaping_and_zero_value(self) -> None:
        self.assertEqual(self.mod._safe_cell(0), "0")
        escaped = self.mod._safe_cell("bad `code` | [link](http://evil) <script>x</script>\nline2")
        self.assertNotIn("\n", escaped)
        self.assertIn("\\|", escaped)
        self.assertIn("\\`", escaped)
        self.assertIn("\\<script\\>", escaped)
        self.assertIn("\\[link\\]", escaped)

    def test_p2_corrupt_cache_evicted_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cdir = Path(td) / "cache"
            cdir.mkdir(mode=0o755)
            orig_mode = cdir.stat().st_mode & 0o777
            http = self.mod.CachingHttp(cdir, offline=True)
            # Existing caller directory permissions must NOT be mutated by CachingHttp.
            self.assertEqual(cdir.stat().st_mode & 0o777, orig_mode)
            p = http._cache_path("GET", "https://example.invalid/x", "")
            p.write_text(json.dumps({"__meta": {"fetched_at": "not-a-float"}, "body": {}}), encoding="utf-8")
            self.assertIsNone(http._read_cache(p))
            self.assertFalse(p.exists())

    def test_qa_r1_private_npm_v1_and_go_tab_quoted_replace_zero_public_queries(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            (proj / "package.json").write_text(json.dumps({"dependencies": {"priv-pkg": "^1.0.0"}}), encoding="utf-8")
            (proj / "package-lock.json").write_text(
                json.dumps(
                    {
                        "name": "app",
                        "lockfileVersion": 1,
                        "dependencies": {
                            "priv-pkg": {
                                "version": "1.0.0",
                                "resolved": "https://npm.internal.example/priv-pkg-1.0.0.tgz",
                                "integrity": "sha512-abc",
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            (proj / "go.mod").write_text(
                'module example.com/app\n\ngo 1.21\n\n'
                'require (\n'
                '\tgithub.com/org/tabrep v1.0.0\n'
                '\tgithub.com/org/qrep v1.0.0\n'
                ')\n\n'
                'replace\tgithub.com/org/tabrep => ../tab-local\n'
                'replace "github.com/org/qrep" => ../quoted-local\n',
                encoding="utf-8",
            )
            fake_http = FakeCachingHttp({}, self.mod)
            with mock.patch.object(self.mod, "CachingHttp", return_value=fake_http), \
                 mock.patch.object(self.mod, "detect_gh_token", return_value=None):
                artifact = self.mod.run_audit(proj, cache_dir=proj / "cache", offline=False)
            self.assertEqual(fake_http.calls, [], f"Non-registry deps triggered public queries: {fake_http.calls}")
            self.assertEqual(len(artifact["dependencies"]), 3)
            for d in artifact["dependencies"]:
                self.assertIsNotNone(d["non_registry_reason"])

    def test_qa_r1_requirements_constraints_attached_r_and_private_index(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            (proj / "constraints.txt").write_text("lib==2.0.0\nunused==1.0.0\n", encoding="utf-8")
            (proj / "extra.txt").write_text("attached-pkg==3.1.0\n", encoding="utf-8")
            (proj / "requirements.txt").write_text(
                "lib\n-c constraints.txt\n-rextra.txt\n",
                encoding="utf-8",
            )
            deps, _ = self.mod._parse_pypi(proj)
            by_name = {d.name: d for d in deps}
            self.assertIn("lib", by_name)
            self.assertEqual(by_name["lib"].version, "2.0.0")
            self.assertEqual(by_name["lib"].version_source, "constraint-pin")
            self.assertNotIn("unused", by_name)
            self.assertIn("attached-pkg", by_name)
            self.assertEqual(by_name["attached-pkg"].version, "3.1.0")

            # Private --index-url marks packages non-public so zero PyPI/OSV lookups occur
            proj2 = Path(td) / "priv"
            proj2.mkdir()
            (proj2 / "requirements.txt").write_text(
                "--index-url https://pypi.internal.example/simple\ninternal-lib==1.0.0\n",
                encoding="utf-8",
            )
            fake_http = FakeCachingHttp({}, self.mod)
            with mock.patch.object(self.mod, "CachingHttp", return_value=fake_http), \
                 mock.patch.object(self.mod, "detect_gh_token", return_value=None):
                art = self.mod.run_audit(proj2, cache_dir=proj2 / "cache", offline=False)
            self.assertEqual(fake_http.calls, [])
            self.assertIsNotNone(art["dependencies"][0]["non_registry_reason"])

            # QA R2: requirements-base.txt included via -r from requirements.txt under private --index-url
            # must NOT be parsed standalone first (zero public PyPI/OSV lookups), and
            # requirements-constraints.txt included via -c must NOT add unused entries as direct deps.
            proj3 = Path(td) / "req_roles"
            proj3.mkdir()
            (proj3 / "requirements-base.txt").write_text("private-pkg==1.0.0\n", encoding="utf-8")
            (proj3 / "requirements.txt").write_text(
                "--index-url https://index.example/simple\n-r requirements-base.txt\n",
                encoding="utf-8",
            )
            fake_http3 = FakeCachingHttp({}, self.mod)
            with mock.patch.object(self.mod, "CachingHttp", return_value=fake_http3), \
                 mock.patch.object(self.mod, "detect_gh_token", return_value=None):
                art3 = self.mod.run_audit(proj3, cache_dir=proj3 / "cache", offline=False)
            self.assertEqual(fake_http3.calls, [], f"Private -r requirements-base.txt triggered public queries: {fake_http3.calls}")
            self.assertEqual([d["name"] for d in art3["dependencies"]], ["private-pkg"])
            self.assertIsNotNone(art3["dependencies"][0]["non_registry_reason"])

            proj4 = Path(td) / "req_constraints"
            proj4.mkdir()
            (proj4 / "requirements-constraints.txt").write_text("lib==2.0\nunused==1.0\n", encoding="utf-8")
            (proj4 / "requirements.txt").write_text("lib\n-c requirements-constraints.txt\n", encoding="utf-8")
            deps4, _ = self.mod._parse_pypi(proj4)
            by_name4 = {d.name: d for d in deps4}
            self.assertEqual(list(by_name4.keys()), ["lib"])
            self.assertEqual(by_name4["lib"].version, "2.0")
            self.assertEqual(by_name4["lib"].version_source, "constraint-pin")

    def test_r4_multihop_constraints_cycle_dual_role_diamond_and_private_dev_alias(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)

            # 1. Multi-hop -c through non-glob bridge + cycle -> lib only (constraint-pin 2.0), unused absent
            p_mc = root / "multihop_con"
            p_mc.mkdir()
            (p_mc / "requirements.txt").write_text("lib\n-c constraints.txt\n", encoding="utf-8")
            (p_mc / "constraints.txt").write_text("-c requirements-constraints.txt\n", encoding="utf-8")
            (p_mc / "requirements-constraints.txt").write_text(
                "-c constraints.txt\nlib==2.0\nunused==1.0\n", encoding="utf-8"
            )
            fake_mc = FakeCachingHttp(
                {
                    "https://pypi.org/pypi/lib/json": {
                        "info": {"version": "2.0", "project_urls": {}},
                        "releases": {"2.0": [{"yanked": False}]},
                    }
                },
                self.mod,
            )
            with mock.patch.object(self.mod, "CachingHttp", return_value=fake_mc), \
                 mock.patch.object(self.mod, "detect_gh_token", return_value=None):
                art_mc = self.mod.run_audit(p_mc, cache_dir=p_mc / "cache", offline=False)
            self.assertEqual([d["name"] for d in art_mc["dependencies"]], ["lib"])
            self.assertEqual(art_mc["dependencies"][0]["version"], "2.0")
            self.assertEqual(art_mc["dependencies"][0]["version_source"], "constraint-pin")
            self.assertFalse(any("unused" in u for _, u in fake_mc.calls))

            # 2. Dual-role: adding explicit -r to the same constraint file makes both lib and unused direct
            (p_mc / "requirements.txt").write_text(
                "lib\n-c constraints.txt\n-r requirements-constraints.txt\n", encoding="utf-8"
            )
            deps_dual, _ = self.mod._parse_pypi(p_mc)
            self.assertEqual(sorted(d.name for d in deps_dual), ["lib", "unused"])

            # 3. Diamond & -r cycle with swapped parent ordering & both index flags (--index-url / --extra-index-url)
            for idx_flag in ("--index-url", "--extra-index-url"):
                for priv_first in (True, False):
                    p_dia = root / f"dia_{idx_flag.strip('-')}_{priv_first}"
                    p_dia.mkdir()
                    (p_dia / "shared.txt").write_text("Shared_Pkg==1.0\n", encoding="utf-8")
                    priv_name = "requirements-a.txt" if priv_first else "requirements-z.txt"
                    pub_name = "requirements-z.txt" if priv_first else "requirements-a.txt"
                    (p_dia / priv_name).write_text(
                        f"{idx_flag} https://priv.example/simple\n-r shared.txt\n", encoding="utf-8"
                    )
                    (p_dia / pub_name).write_text("-r shared.txt\n", encoding="utf-8")
                    fake_dia = FakeCachingHttp({}, self.mod)
                    with mock.patch.object(self.mod, "CachingHttp", return_value=fake_dia), \
                         mock.patch.object(self.mod, "detect_gh_token", return_value=None):
                        art_dia = self.mod.run_audit(p_dia, cache_dir=p_dia / "cache", offline=False)
                    self.assertEqual(fake_dia.calls, [], f"Diamond leaked public query ({idx_flag}, priv_first={priv_first})")
                    self.assertEqual(len(art_dia["dependencies"]), 1)
                    self.assertIsNotNone(art_dia["dependencies"][0]["non_registry_reason"])

            # 4. Rootless -r cycle with private index -> zero public queries
            p_cyc = root / "req_cycle"
            p_cyc.mkdir()
            (p_cyc / "requirements-a.txt").write_text(
                "--index-url https://priv.example/simple\n-r requirements-b.txt\n", encoding="utf-8"
            )
            (p_cyc / "requirements-b.txt").write_text(
                "-r requirements-a.txt\ncycle-pkg==1.0\n", encoding="utf-8"
            )
            fake_cyc = FakeCachingHttp({}, self.mod)
            with mock.patch.object(self.mod, "CachingHttp", return_value=fake_cyc), \
                 mock.patch.object(self.mod, "detect_gh_token", return_value=None):
                art_cyc = self.mod.run_audit(p_cyc, cache_dir=p_cyc / "cache", offline=False)
            self.assertEqual(fake_cyc.calls, [])
            self.assertEqual([d["name"] for d in art_cyc["dependencies"]], ["cycle-pkg"])
            self.assertIsNotNone(art_cyc["dependencies"][0]["non_registry_reason"])

            # 5. Private-dev + public-runtime name alias -> non-registry wins, runtime dev=False, zero calls
            p_alias = root / "priv_dev_pub_run"
            p_alias.mkdir()
            (p_alias / "requirements-dev.txt").write_text(
                "--index-url https://priv.example/simple\nMy_Pkg==1.0\n", encoding="utf-8"
            )
            (p_alias / "requirements.txt").write_text("my-pkg==1.0\n", encoding="utf-8")
            fake_alias = FakeCachingHttp({}, self.mod)
            with mock.patch.object(self.mod, "CachingHttp", return_value=fake_alias), \
                 mock.patch.object(self.mod, "detect_gh_token", return_value=None):
                art_alias = self.mod.run_audit(p_alias, cache_dir=p_alias / "cache", offline=False)
            self.assertEqual(fake_alias.calls, [])
            self.assertEqual(len(art_alias["dependencies"]), 1)
            self.assertFalse(art_alias["dependencies"][0]["dev"])
            self.assertIsNotNone(art_alias["dependencies"][0]["non_registry_reason"])

            # 6. All-public twin control -> one direct package and queries PyPI + OSV
            p_pub = root / "all_public_twin"
            p_pub.mkdir()
            (p_pub / "requirements-dev.txt").write_text("My_Pkg==1.0\n", encoding="utf-8")
            (p_pub / "requirements.txt").write_text("my-pkg==1.0\n", encoding="utf-8")
            fake_pub = FakeCachingHttp(
                {
                    "https://pypi.org/pypi/my-pkg/json": {
                        "info": {"version": "1.0", "project_urls": {}},
                        "releases": {"1.0": [{"yanked": False}]},
                    }
                },
                self.mod,
            )
            with mock.patch.object(self.mod, "CachingHttp", return_value=fake_pub), \
                 mock.patch.object(self.mod, "detect_gh_token", return_value=None):
                art_pub = self.mod.run_audit(p_pub, cache_dir=p_pub / "cache", offline=False)
            self.assertEqual(len(art_pub["dependencies"]), 1)
            self.assertIsNone(art_pub["dependencies"][0]["non_registry_reason"])
            self.assertTrue(any("pypi.org/pypi/my-pkg/json" in u for _, u in fake_pub.calls))
            self.assertTrue(any("api.osv.dev/v1/querybatch" in u for _, u in fake_pub.calls))

    def test_r5_conflicting_pins_preserved_ambiguous_vs_single_constraint_pin(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pypi_meta = {
                "https://pypi.org/pypi/lib/json": {
                    "info": {"version": "3.0", "project_urls": {}},
                    "releases": {
                        "1.0": [{"yanked": False}],
                        "2.0": [{"yanked": False}],
                        "3.0": [{"yanked": False}],
                    },
                }
            }

            # (a) Conflicting manifest pins (1.0 vs 2.0) with PyPI latest 3.0 -> stays ambiguous,
            #     never falls back to latest-release 3.0, zero OSV queries, advisories & deprecated unassessable.
            p_conflict = root / "conflict"
            p_conflict.mkdir()
            (p_conflict / "requirements.txt").write_text("lib==1.0\n", encoding="utf-8")
            (p_conflict / "requirements-dev.txt").write_text("lib==2.0\n", encoding="utf-8")
            fake_conflict = FakeCachingHttp(pypi_meta, self.mod)
            with mock.patch.object(self.mod, "CachingHttp", return_value=fake_conflict), \
                 mock.patch.object(self.mod, "detect_gh_token", return_value=None):
                art_conflict = self.mod.run_audit(p_conflict, cache_dir=p_conflict / "cache", offline=False)

            self.assertEqual(len(art_conflict["dependencies"]), 1)
            dep_c = art_conflict["dependencies"][0]
            self.assertIsNone(dep_c["version"])
            self.assertEqual(dep_c["version_source"], "conflicting-pins")
            self.assertEqual(dep_c["signals"]["advisories"]["state"], "unassessable")
            self.assertEqual(dep_c["signals"]["deprecated"]["state"], "unassessable")
            self.assertEqual(fake_conflict.post_payloads, [])

            # (b) Positive control: single constraint pin sends strictly 2.0 to OSV (not latest 3.0).
            p_single = root / "single_pin"
            p_single.mkdir()
            (p_single / "requirements.txt").write_text("lib\n-c constraints.txt\n", encoding="utf-8")
            (p_single / "constraints.txt").write_text("lib==2.0\nunused==1.0\n", encoding="utf-8")
            fake_single = FakeCachingHttp(pypi_meta, self.mod)
            with mock.patch.object(self.mod, "CachingHttp", return_value=fake_single), \
                 mock.patch.object(self.mod, "detect_gh_token", return_value=None):
                art_single = self.mod.run_audit(p_single, cache_dir=p_single / "cache", offline=False)

            self.assertEqual(len(art_single["dependencies"]), 1)
            dep_s = art_single["dependencies"][0]
            self.assertEqual(dep_s["version"], "2.0")
            self.assertEqual(dep_s["version_source"], "constraint-pin")
            self.assertEqual(dep_s["signals"]["advisories"]["state"], "assessed_clean")
            self.assertEqual(len(fake_single.post_payloads), 1)
            self.assertEqual(
                fake_single.post_payloads[0][1]["queries"],
                [{"package": {"name": "lib", "ecosystem": "PyPI"}, "version": "2.0"}],
            )

    @unittest.skipIf(sys.version_info < (3, 11), "tomllib requires Python 3.11+")
    def test_p1_uv_custom_registry_and_cargo_multiversion_patch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            (proj / "pyproject.toml").write_text(
                '[project]\nname = "demo"\ndependencies = ["internal-pkg", "public-pkg"]\n',
                encoding="utf-8",
            )
            (proj / "uv.lock").write_text(
                """version = 1

[[package]]
name = "internal-pkg"
version = "1.0.0"
source = { registry = "https://packages.internal.example/simple" }

[[package]]
name = "public-pkg"
version = "2.0.0"
source = { registry = "https://pypi.org/simple" }
""",
                encoding="utf-8",
            )
            py_deps, _ = self.mod._parse_pypi(proj)
            py_map = {d.name: d for d in py_deps}
            self.assertIsNotNone(py_map["internal-pkg"].non_registry_reason)
            self.assertIsNone(py_map["public-pkg"].non_registry_reason)

            att, unv, _ = self.mod._uv_all_locked(proj)
            self.assertEqual(att, [("PyPI", "public-pkg", "2.0.0", None)])
            self.assertEqual([u["name"] for u in unv], ["internal-pkg"])

            # Cargo multi-version disambiguation + [patch.crates-io] + local path crate in lockfile
            (proj / "Cargo.toml").write_text(
                """[package]
name = "myroot"
version = "0.1.0"

[dependencies]
syn = "2"
ambig = "1"
patched = "1"

[patch.crates-io]
patched = { path = "../patched" }
""",
                encoding="utf-8",
            )
            (proj / "Cargo.lock").write_text(
                """version = 3

[[package]]
name = "myroot"
version = "0.1.0"
dependencies = ["syn 2.0.50"]

[[package]]
name = "syn"
version = "1.0.109"
source = "registry+https://github.com/rust-lang/crates.io-index"

[[package]]
name = "syn"
version = "2.0.50"
source = "registry+https://github.com/rust-lang/crates.io-index"

[[package]]
name = "ambig"
version = "1.0.0"
source = "registry+https://github.com/rust-lang/crates.io-index"

[[package]]
name = "ambig"
version = "2.0.0"
source = "registry+https://github.com/rust-lang/crates.io-index"

[[package]]
name = "local-helper"
version = "0.1.0"
""",
                encoding="utf-8",
            )
            c_deps, c_notes = self.mod._parse_cargo(proj)
            c_map = {d.name: d for d in c_deps}
            self.assertEqual(c_map["syn"].version, "2.0.50")
            self.assertIsNone(c_map["ambig"].version)
            self.assertEqual(c_map["ambig"].version_source, "ambiguous-lockfile")
            self.assertIsNotNone(c_map["patched"].non_registry_reason)
            self.assertTrue(any("multiple versions" in n for n in c_notes))

            c_att, c_unv, _ = self.mod._cargo_all_locked(proj)
            self.assertIn("local-helper", [u["name"] for u in c_unv])
            self.assertGreaterEqual(len(c_att), 4)

            # QA R1: Ambiguous Cargo.lock versions must NEVER fall back to registry latest (3.0.0) or clean advisories.
            proj_amb = Path(td) / "amb_cargo"
            proj_amb.mkdir()
            (proj_amb / "Cargo.toml").write_text('[package]\nname="r"\nversion="0.1.0"\n[dependencies]\nambig="1"\n', encoding="utf-8")
            (proj_amb / "Cargo.lock").write_text(
                'version = 3\n'
                '[[package]]\nname = "ambig"\nversion = "1.0.0"\nsource = "registry+https://github.com/rust-lang/crates.io-index"\n'
                '[[package]]\nname = "ambig"\nversion = "2.0.0"\nsource = "registry+https://github.com/rust-lang/crates.io-index"\n',
                encoding="utf-8",
            )
            fake_http = FakeCachingHttp(
                {
                    "https://crates.io/api/v1/crates/ambig": {
                        "crate": {"max_stable_version": "3.0.0", "recent_downloads": 5000},
                        "versions": [{"num": "3.0.0", "yanked": False}],
                    },
                    "https://crates.io/api/v1/crates/ambig/owners": {"users": [{"login": "a"}, {"login": "b"}]},
                },
                self.mod,
            )
            with mock.patch.object(self.mod, "CachingHttp", return_value=fake_http), \
                 mock.patch.object(self.mod, "detect_gh_token", return_value=None):
                art_amb = self.mod.run_audit(proj_amb, cache_dir=proj_amb / "cache", offline=False)
            dep_amb = art_amb["dependencies"][0]
            self.assertIsNone(dep_amb["version"])
            self.assertEqual(dep_amb["version_source"], "ambiguous-lockfile")
            self.assertEqual(dep_amb["signals"]["advisories"]["state"], "unassessable")
            self.assertEqual(dep_amb["signals"]["deprecated"]["state"], "unassessable")

            # QA R1: Editable uv package must never trigger public PyPI lookup
            proj_ed = Path(td) / "uv_ed"
            proj_ed.mkdir()
            (proj_ed / "pyproject.toml").write_text('[project]\nname="app"\ndependencies=["local-ed"]\n', encoding="utf-8")
            (proj_ed / "uv.lock").write_text(
                'version = 1\n[[package]]\nname = "local-ed"\nversion = "0.1.0"\nsource = { editable = "../local-ed" }\n',
                encoding="utf-8",
            )
            fake_http_ed = FakeCachingHttp({}, self.mod)
            with mock.patch.object(self.mod, "CachingHttp", return_value=fake_http_ed), \
                 mock.patch.object(self.mod, "detect_gh_token", return_value=None):
                art_ed = self.mod.run_audit(proj_ed, cache_dir=proj_ed / "cache", offline=False)
            self.assertEqual(fake_http_ed.calls, [])
            self.assertIsNotNone(art_ed["dependencies"][0]["non_registry_reason"])

    @unittest.skipIf(sys.version_info >= (3, 11), "Python <3.11 fail-closed TOML test")
    def test_toml_fails_closed_on_python_lt_311(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "Cargo.toml"
            p.write_text('[package]\nname = "x"\n', encoding="utf-8")
            with self.assertRaises(SystemExit) as ctx:
                self.mod._read_toml_obj(p)
            self.assertIn("Python 3.11+", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
