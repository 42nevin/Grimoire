#!/usr/bin/env python3
"""Fail-closed read-only upstream sparse mirror & triage lock for Grimoire.

Tracks upstream repository subtrees and pinned engineering corpora (such as `pstack/`
from `https://github.com/cursor/plugins.git`, `.github/` from
`https://github.com/vczh-libraries/GacUI.git`, `docs/` from
`https://github.com/tigerbeetle/tigerbeetle.git`, Gitiles `docs/` from
`https://chromium.googlesource.com/chromium/src`, and verification specifications from
`https://www.sqlite.org`) under `upstreams/<upstream-id>/`—strictly outside `skills/`
so `meta_skill` (`ms`) never indexes raw upstream prompts:

  1. Multi-transport pinned fetch (`git_sparse` shallow blobless sparse checkout,
     `gitiles` commit-pinned raw base64 fetch, and `http_static` content-addressed
     specification fetch) pulling only text artifacts while excluding noisy/binary
     prefixes and media extensions.
  2. Untrusted-text security hygiene scan rejecting symlinks, non-regular files,
     NUL/control bytes, Trojan-Source bidi overrides, and invisible Unicode tag
     smuggling before any file touches the checkout.
  3. Cryptographic read-only manifest (`lock.json`) with per-file SHA-256,
     aggregate Merkle `tree_sha256`, and `0444` read-only file permissions on disk.
  4. Unit-level triage & drift gate (`mapping.json`) covering every upstream
     skill, principle, playbook, agent, prompt, guideline, job, learning ledger,
     guide, and helper with `reviewed_sha256` tracking so upstream changes after
     `--bump` fail closed until explicitly reviewed.

Usage:
  python3 tools/sync_upstream.py --bump [--upstream ID] [--ref REF] [--allow-untriaged]
  python3 tools/sync_upstream.py sync [--upstream ID] [--ref REF] [--source-url URL] [--dry-run]
  python3 tools/sync_upstream.py verify [--repo REPO] [--upstream ID]
  python3 tools/sync_upstream.py report [--repo REPO] [--upstream ID] [--output PATH]
"""

from __future__ import annotations

import argparse
import base64
import email.utils
import hashlib
import http.client
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LOCK_SCHEMA_VERSION = 1
MAPPING_SCHEMA_VERSION = 1
DEFAULT_UPSTREAM_ID = "cursor-plugins"
DEFAULT_SOURCE_URL = "https://github.com/cursor/plugins.git"
DEFAULT_TRACKED_REF = "main"
DEFAULT_SPARSE_ROOTS = ("pstack",)
DEFAULT_EXCLUDE_PREFIXES = (
    "pstack/assets/",
    "pstack/automations/",
    "pstack/docs/guide/images/",
    "pstack/skills/statechart/scripts/test/",
)
GACUI_SOURCE_URL = "https://github.com/vczh-libraries/GacUI.git"
GACUI_TRACKED_REF = "master"
GACUI_SPARSE_ROOTS = (".github",)
GACUI_EXCLUDE_PREFIXES = (
    ".github/TaskLogs/",
)
TIGERBEETLE_SOURCE_URL = "https://github.com/tigerbeetle/tigerbeetle.git"
TIGERBEETLE_TRACKED_REF = "main"
TIGERBEETLE_SPARSE_ROOTS = ("docs",)
TIGERBEETLE_EXCLUDE_PREFIXES = (
    "docs/about/",
    "docs/assets/",
    "docs/coding/",
    "docs/gui/",
    "docs/operating/",
    "docs/reference/",
)
CHROMIUM_SOURCE_URL = "https://chromium.googlesource.com/chromium/src"
CHROMIUM_TRACKED_REF = "main"
CHROMIUM_SPARSE_ROOTS = ("docs",)
CHROMIUM_INCLUDE_FILES = (
    "docs/callback.md",
    "docs/dangling_ptr.md",
    "docs/dangling_ptr_guide.md",
    "docs/security/mojo.md",
    "docs/security/rule-of-2.md",
    "docs/threading_and_tasks.md",
    "docs/unsafe_buffers.md",
)
SQLITE_SOURCE_URL = "https://www.sqlite.org"
SQLITE_TRACKED_REF = "current"
SQLITE_SPARSE_ROOTS = ("docs",)
SQLITE_INCLUDE_FILES = (
    "docs/assert.html",
    "docs/atomiccommit.html",
    "docs/malloc.html",
    "docs/qmplan.html",
    "docs/testing.html",
)
RUST_ANALYZER_SOURCE_URL = "https://github.com/rust-lang/rust-analyzer.git"
RUST_ANALYZER_TRACKED_REF = "master"
RUST_ANALYZER_SPARSE_ROOTS = ("CLAUDE.md", "docs/book/src/contributing")
UV_SOURCE_URL = "https://github.com/astral-sh/uv.git"
UV_TRACKED_REF = "main"
UV_SPARSE_ROOTS = ("AGENTS.md",)
BEAUTIFULRUST_SOURCE_URL = "https://github.com/morganlinton/BeautifulRust.git"
BEAUTIFULRUST_TRACKED_REF = "main"
BEAUTIFULRUST_SPARSE_ROOTS = ("skills", "lints")
BEAUTIFULRUST_EXCLUDE_PREFIXES = (
    "skills/rust-best-practices/evals/",
    "skills/rust-review/evals/",
    "skills/rust-port/evals/",
    "lints/check/",
)
TRAILOFBITS_SKILLS_SOURCE_URL = "https://github.com/trailofbits/skills.git"
TRAILOFBITS_SKILLS_TRACKED_REF = "main"
TRAILOFBITS_SKILLS_SPARSE_ROOTS = ("plugins",)
TRAILOFBITS_SKILLS_EXCLUDE_PREFIXES = (
    "plugins/modern-python/hooks/shims/",
)
OPENAI_PLUGINS_SOURCE_URL = "https://github.com/openai/plugins.git"
OPENAI_PLUGINS_TRACKED_REF = "main"
OPENAI_PLUGINS_SPARSE_ROOTS = (
    "plugins/build-macos-apps",
    "plugins/build-ios-apps",
)
XCODE_BUILD_OPT_SOURCE_URL = "https://github.com/AvdLee/Xcode-Build-Optimization-Agent-Skill.git"
XCODE_BUILD_OPT_TRACKED_REF = "main"
XCODE_BUILD_OPT_SPARSE_ROOTS = ("skills", "references", ".github")
SWIFT_MIGRATION_SOURCE_URL = "https://github.com/swiftlang/swift-migration-guide.git"
SWIFT_MIGRATION_TRACKED_REF = "main"
SWIFT_MIGRATION_SPARSE_ROOTS = ("Guide.docc",)
SWIFT_TESTING_SOURCE_URL = "https://github.com/swiftlang/swift-testing.git"
SWIFT_TESTING_TRACKED_REF = "main"
SWIFT_TESTING_SPARSE_ROOTS = ("Sources/Testing/Testing.docc",)
TOKIO_WEBSITE_SOURCE_URL = "https://github.com/tokio-rs/website.git"
TOKIO_WEBSITE_TRACKED_REF = "master"
TOKIO_WEBSITE_SPARSE_ROOTS = ("content/tokio/tutorial", "content/tokio/topics")
AWS_BUILDERS_SOURCE_URL = "https://aws.amazon.com/builders-library"
AWS_BUILDERS_TRACKED_REF = "current"
AWS_BUILDERS_SPARSE_ROOTS = ("docs",)
AWS_BUILDERS_INCLUDE_FILES = (
    "docs/avoiding-fallback-in-distributed-systems",
    "docs/making-retries-safe-with-idempotent-APIs",
    "docs/timeouts-retries-and-backoff-with-jitter",
)
CHROME_RENDERINGNG_SOURCE_URL = "https://developer.chrome.com/docs/chromium"
CHROME_RENDERINGNG_TRACKED_REF = "current"
CHROME_RENDERINGNG_SPARSE_ROOTS = ("docs",)
CHROME_RENDERINGNG_INCLUDE_FILES = (
    "docs/renderingng",
    "docs/renderingng-architecture",
    "docs/renderingng-data-structures",
)
SQLITE_OPERATIONAL_INCLUDE_FILES = (
    "docs/fts5.html",
    "docs/isolation.html",
    "docs/lang_altertable.html",
    "docs/pragma.html",
    "docs/queryplanner-ng.html",
    "docs/security.html",
    "docs/stricttables.html",
    "docs/wal.html",
)
ABSEIL_FAST_SOURCE_URL = "https://github.com/abseil/abseil.github.io.git"
ABSEIL_FAST_TRACKED_REF = "master"
ABSEIL_FAST_SPARSE_ROOTS = ("fast",)
GOOGLE_SRE_SOURCE_URL = "https://sre.google/sre-book"
GOOGLE_SRE_TRACKED_REF = "current"
GOOGLE_SRE_SPARSE_ROOTS = ("docs",)
GOOGLE_SRE_INCLUDE_FILES = (
    "docs/addressing-cascading-failures",
    "docs/handling-overload",
)
WATCHMAN_SOURCE_URL = "https://github.com/facebook/watchman.git"
WATCHMAN_TRACKED_REF = "main"
WATCHMAN_SPARSE_ROOTS = ("website/docs",)
FFMPEG_SOURCE_URL = "https://github.com/FFmpeg/FFmpeg.git"
FFMPEG_TRACKED_REF = "master"
FFMPEG_SPARSE_ROOTS = (
    "libavcodec/avcodec.h",
    "libavformat/avformat.h",
    "libavutil/channel_layout.h",
    "libavutil/frame.h",
    "libavutil/pixfmt.h",
    "libavutil/rational.h",
    "doc/examples",
)
W3C_CSS_COLOR_SOURCE_URL = "https://www.w3.org/TR"
W3C_CSS_COLOR_TRACKED_REF = "current"
W3C_CSS_COLOR_SPARSE_ROOTS = ("docs",)
W3C_CSS_COLOR_INCLUDE_FILES = (
    "docs/css-color-4",
)
HARFBUZZ_SOURCE_URL = "https://harfbuzz.github.io"
HARFBUZZ_TRACKED_REF = "current"
HARFBUZZ_SPARSE_ROOTS = ("docs",)
HARFBUZZ_INCLUDE_FILES = (
    "docs/buffers-language-script-and-direction.html",
    "docs/clusters.html",
    "docs/shaping-and-shape-plans.html",
    "docs/what-does-harfbuzz-do.html",
    "docs/what-is-harfbuzz.html",
    "docs/working-with-harfbuzz-clusters.html",
)
UNICODE_UAX_SOURCE_URL = "https://www.unicode.org/reports"
UNICODE_UAX_TRACKED_REF = "current"
UNICODE_UAX_SPARSE_ROOTS = ("docs",)
UNICODE_UAX_INCLUDE_FILES = (
    "docs/tr9",
    "docs/tr14",
    "docs/tr15",
    "docs/tr29",
)
WEBGPU_BP_SOURCE_URL = "https://github.com/toji/toji.dev.git"
WEBGPU_BP_TRACKED_REF = "main"
WEBGPU_BP_SPARSE_ROOTS = ("webgpu-best-practices",)
WGPU_SOURCE_URL = "https://github.com/gfx-rs/wgpu.git"
WGPU_TRACKED_REF = "trunk"
WGPU_SPARSE_ROOTS = ("docs",)
EMILKOWALSKI_SKILLS_SOURCE_URL = "https://github.com/emilkowalski/skills.git"
EMILKOWALSKI_SKILLS_TRACKED_REF = "main"
EMILKOWALSKI_SKILLS_SPARSE_ROOTS = ("skills",)
JAKUBKREHEL_SKILLS_SOURCE_URL = "https://github.com/jakubkrehel/skills.git"
JAKUBKREHEL_SKILLS_TRACKED_REF = "main"
JAKUBKREHEL_SKILLS_SPARSE_ROOTS = ("skills",)
MAKE_INTERFACES_FEEL_BETTER_SOURCE_URL = "https://github.com/jakubkrehel/make-interfaces-feel-better.git"
MAKE_INTERFACES_FEEL_BETTER_TRACKED_REF = "main"
MAKE_INTERFACES_FEEL_BETTER_SPARSE_ROOTS = ("skills",)
GRIDLINES_SOURCE_URL = "https://github.com/pritamux/gridlines.git"
GRIDLINES_TRACKED_REF = "main"
GRIDLINES_SPARSE_ROOTS = ("skills",)
IBELICK_SKILLS_SOURCE_URL = "https://github.com/ibelick/skills.git"
IBELICK_SKILLS_TRACKED_REF = "main"
IBELICK_SKILLS_SPARSE_ROOTS = ("skills",)
WEB_INTERFACE_GUIDELINES_SOURCE_URL = "https://github.com/vercel-labs/web-interface-guidelines.git"
WEB_INTERFACE_GUIDELINES_TRACKED_REF = "main"
WEB_INTERFACE_GUIDELINES_SPARSE_ROOTS = ("command.md",)
ANTHROPIC_FRONTEND_DESIGN_SOURCE_URL = "https://github.com/anthropics/skills.git"
ANTHROPIC_FRONTEND_DESIGN_TRACKED_REF = "main"
ANTHROPIC_FRONTEND_DESIGN_SPARSE_ROOTS = ("skills/frontend-design",)
W3C_ARIA_PRACTICES_SOURCE_URL = "https://github.com/w3c/aria-practices.git"
W3C_ARIA_PRACTICES_TRACKED_REF = "main"
W3C_ARIA_PRACTICES_SPARSE_ROOTS = ("content/patterns",)
W3C_ARIA_PRACTICES_EXCLUDE_PREFIXES = (
    "*/examples/",
    "*/images/",
)
W3C_DESIGN_TOKENS_SOURCE_URL = "https://www.designtokens.org/tr/2025.10"
W3C_DESIGN_TOKENS_TRACKED_REF = "current"
W3C_DESIGN_TOKENS_SPARSE_ROOTS = ("docs",)
W3C_DESIGN_TOKENS_INCLUDE_FILES = (
    "docs/color",
    "docs/format",
    "docs/resolver",
)
GOVUK_DESIGN_SYSTEM_SOURCE_URL = "https://github.com/alphagov/govuk-design-system.git"
GOVUK_DESIGN_SYSTEM_TRACKED_REF = "main"
GOVUK_DESIGN_SYSTEM_SPARSE_ROOTS = ("src/patterns",)
TUFTE_DATA_VIZ_SOURCE_URL = "https://github.com/caylent/tufte-data-viz.git"
TUFTE_DATA_VIZ_TRACKED_REF = "main"
TUFTE_DATA_VIZ_SPARSE_ROOTS = ("SKILL.md", "rules")
OBSERVABLE_PLOT_SOURCE_URL = "https://github.com/observablehq/plot.git"
OBSERVABLE_PLOT_TRACKED_REF = "main"
OBSERVABLE_PLOT_SPARSE_ROOTS = ("docs",)
OBSERVABLE_PLOT_EXCLUDE_PREFIXES = (
    "docs/.vitepress/",
    "docs/public/",
    "docs/data/",
    "docs/components/",
)
OIL_UI_SOURCE_URL = "https://github.com/oil-oil/oil-ui.git"
OIL_UI_TRACKED_REF = "main"
OIL_UI_SPARSE_ROOTS = ("SKILL.md", "references", "scripts", "assets", "skills")
OIL_UI_EXCLUDE_PREFIXES = (
    "assets/readme/",
    "assets/vendor/",
)
TRANSITIONS_AGENT_SOURCE_URL = "https://github.com/Jakubantalik/transitions.dev.git"
TRANSITIONS_AGENT_TRACKED_REF = "main"
TRANSITIONS_AGENT_SPARSE_ROOTS = ("agent/lib", "agent/bin")
TRANSITIONS_AGENT_EXCLUDE_PREFIXES = (
    "agent/lib/recipe-specs.json",
)
VIBEDESIGN_SKILLS_SOURCE_URL = "https://github.com/kubai087/vibedesign-skills.git"
VIBEDESIGN_SKILLS_TRACKED_REF = "main"
VIBEDESIGN_SKILLS_SPARSE_ROOTS = ("skills",)
DUALFACE_STE_ZH_SOURCE_URL = "https://github.com/dualface/ste-zh.git"
DUALFACE_STE_ZH_TRACKED_REF = "main"
DUALFACE_STE_ZH_SPARSE_ROOTS = ("SKILL.md", "references")
LUCAS_SKILLS_SOURCE_URL = "https://github.com/lucasmeijer/lucas-skills.git"
LUCAS_SKILLS_TRACKED_REF = "main"
LUCAS_SKILLS_SPARSE_ROOTS = ("skills/lplan",)
MATTPOCOCK_SKILLS_SOURCE_URL = "https://github.com/mattpocock/skills.git"
MATTPOCOCK_SKILLS_TRACKED_REF = "main"
MATTPOCOCK_SKILLS_SPARSE_ROOTS = ("skills/productivity/writing-for-agents",)
PAULGRAHAM_SIMPLY_SOURCE_URL = "https://paulgraham.com"
PAULGRAHAM_SIMPLY_TRACKED_REF = "current"
PAULGRAHAM_SIMPLY_SPARSE_ROOTS = ("docs",)
PAULGRAHAM_SIMPLY_INCLUDE_FILES = ("docs/simply.html",)
# Ignore the rotating host and render time, not editorial comments.
PAULGRAHAM_RENDER_FOOTER = re.compile(
    rb"\n?<!--[ \t]*html\d+\.prod\.store\.[\w.-]+[ \t]+"
    rb"[A-Z][a-z]{2} [A-Z][a-z]{2} +\d{1,2} \d{2}:\d{2}:\d{2} [A-Z]+ \d{4}[ \t]*-->\s*\Z"
)
VTRIVEDY_SKILLS_SOURCE_URL = "https://github.com/vtrivedy/skills.git"
VTRIVEDY_SKILLS_TRACKED_REF = "main"
VTRIVEDY_SKILLS_SPARSE_ROOTS = ("skills",)
AST_GREP_AGENT_SKILL_SOURCE_URL = "https://github.com/ast-grep/agent-skill.git"
AST_GREP_AGENT_SKILL_TRACKED_REF = "main"
AST_GREP_AGENT_SKILL_SPARSE_ROOTS = ("ast-grep/skills",)
RESERVED_UPSTREAM_META_FILES = {
    "lock.json",
    "mapping.json",
    "DISTILLATION_PLAN.md",
    "LEDGER.md",
}
DEFAULT_EXCLUDE_EXTENSIONS = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".pdf",
    ".mp4",
    ".mov",
    ".woff",
    ".woff2",
    ".ttf",
    ".zip",
    ".tar",
    ".gz",
)
TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS = DEFAULT_EXCLUDE_EXTENSIONS + (
    ".svg",
    ".avif",
    ".wasm",
    ".bin",
    ".db",
    ".sqlite",
    ".pyc",
    ".o",
    ".a",
    ".so",
    ".dylib",
    ".dll",
    ".exe",
    ".burp",
    ".jar",
    ".class",
    ".pcap",
)
ALLOWED_TRANSPORTS = {"git_sparse", "gitiles", "http_static"}
HEX_SHA1_RE = re.compile(r"^[0-9a-f]{40}$")
HEX_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
UPSTREAM_ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
GITHUB_TREE_URL_RE = re.compile(
    r"^https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/tree/([^/]+)/(.+?)/?$"
)
SQLITE_LAST_UPDATED_RE = re.compile(
    r"last updated on (\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})Z",
    re.IGNORECASE,
)

ALLOWED_DISPOSITIONS = {
    "covered_by",          # Already fully satisfied or superseded by existing Grimoire skill(s)
    "distilled_into",      # Upstream delta already distilled into existing Grimoire skill(s)
    "distill_pending",     # Queued to distill specific high-signal clauses into existing Grimoire skill(s)
    "planned_new_skill",   # Queued to become (or merge into) a new Grimoire micro-leaf / skill
    "reference_only",      # Tracked as optional domain/router reference; no standalone Grimoire leaf needed
    "excluded",            # Explicitly rejected (host-coupled, Tier-2 gate violation, or cold-recalled prose)
}
ALLOWED_PRIORITIES = {"P0", "P1", "P2", "P3", "none"}
REPORT_KIND_TITLES: tuple[tuple[str, str], ...] = (
    ("skill", "Operational Skills"),
    ("principle", "Engineering Principles"),
    ("playbook", "Task Playbooks"),
    ("agent", "Subagents"),
    ("instruction", "Root Instructions"),
    ("prompt", "Workflow Prompts"),
    ("guideline", "Engineering & Execution Guidelines"),
    ("job", "Verification Jobs & SOPs"),
    ("learning", "Frequency-Ranked Learning Ledgers"),
    ("guide", "Coding-Agent & Harness Guides"),
    ("helper", "Build & Execution Wrapper Helpers"),
)
ALLOWED_UNIT_KINDS = {kind for kind, _ in REPORT_KIND_TITLES}


@dataclass(frozen=True)
class UpstreamPreset:
    upstream_id: str
    source_url: str
    tracked_ref: str
    sparse_roots: tuple[str, ...]
    exclude_prefixes: tuple[str, ...]
    exclude_extensions: tuple[str, ...] = DEFAULT_EXCLUDE_EXTENSIONS
    transport: str = "git_sparse"
    include_files: tuple[str, ...] = ()
    sanitize_benign_format_chars: bool = False
    escape_bidi_controls_to_uplus: bool = False


UPSTREAM_PRESETS: dict[str, UpstreamPreset] = {
    "cursor-plugins": UpstreamPreset(
        upstream_id="cursor-plugins",
        source_url=DEFAULT_SOURCE_URL,
        tracked_ref=DEFAULT_TRACKED_REF,
        sparse_roots=DEFAULT_SPARSE_ROOTS,
        exclude_prefixes=DEFAULT_EXCLUDE_PREFIXES,
    ),
    "gacui": UpstreamPreset(
        upstream_id="gacui",
        source_url=GACUI_SOURCE_URL,
        tracked_ref=GACUI_TRACKED_REF,
        sparse_roots=GACUI_SPARSE_ROOTS,
        exclude_prefixes=GACUI_EXCLUDE_PREFIXES,
    ),
    "tigerbeetle": UpstreamPreset(
        upstream_id="tigerbeetle",
        source_url=TIGERBEETLE_SOURCE_URL,
        tracked_ref=TIGERBEETLE_TRACKED_REF,
        sparse_roots=TIGERBEETLE_SPARSE_ROOTS,
        exclude_prefixes=TIGERBEETLE_EXCLUDE_PREFIXES,
    ),
    "chromium": UpstreamPreset(
        upstream_id="chromium",
        source_url=CHROMIUM_SOURCE_URL,
        tracked_ref=CHROMIUM_TRACKED_REF,
        sparse_roots=CHROMIUM_SPARSE_ROOTS,
        exclude_prefixes=(),
        transport="gitiles",
        include_files=CHROMIUM_INCLUDE_FILES,
    ),
    "sqlite": UpstreamPreset(
        upstream_id="sqlite",
        source_url=SQLITE_SOURCE_URL,
        tracked_ref=SQLITE_TRACKED_REF,
        sparse_roots=SQLITE_SPARSE_ROOTS,
        exclude_prefixes=(),
        transport="http_static",
        include_files=SQLITE_INCLUDE_FILES + SQLITE_OPERATIONAL_INCLUDE_FILES,
    ),
    "rust-analyzer": UpstreamPreset(
        upstream_id="rust-analyzer",
        source_url=RUST_ANALYZER_SOURCE_URL,
        tracked_ref=RUST_ANALYZER_TRACKED_REF,
        sparse_roots=RUST_ANALYZER_SPARSE_ROOTS,
        exclude_prefixes=(),
    ),
    "uv": UpstreamPreset(
        upstream_id="uv",
        source_url=UV_SOURCE_URL,
        tracked_ref=UV_TRACKED_REF,
        sparse_roots=UV_SPARSE_ROOTS,
        exclude_prefixes=(),
    ),
    "beautifulrust": UpstreamPreset(
        upstream_id="beautifulrust",
        source_url=BEAUTIFULRUST_SOURCE_URL,
        tracked_ref=BEAUTIFULRUST_TRACKED_REF,
        sparse_roots=BEAUTIFULRUST_SPARSE_ROOTS,
        exclude_prefixes=BEAUTIFULRUST_EXCLUDE_PREFIXES,
    ),
    "trailofbits-skills": UpstreamPreset(
        upstream_id="trailofbits-skills",
        source_url=TRAILOFBITS_SKILLS_SOURCE_URL,
        tracked_ref=TRAILOFBITS_SKILLS_TRACKED_REF,
        sparse_roots=TRAILOFBITS_SKILLS_SPARSE_ROOTS,
        exclude_prefixes=TRAILOFBITS_SKILLS_EXCLUDE_PREFIXES,
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
    ),
    "openai-plugins": UpstreamPreset(
        upstream_id="openai-plugins",
        source_url=OPENAI_PLUGINS_SOURCE_URL,
        tracked_ref=OPENAI_PLUGINS_TRACKED_REF,
        sparse_roots=OPENAI_PLUGINS_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
    ),
    "xcode-build-optimization": UpstreamPreset(
        upstream_id="xcode-build-optimization",
        source_url=XCODE_BUILD_OPT_SOURCE_URL,
        tracked_ref=XCODE_BUILD_OPT_TRACKED_REF,
        sparse_roots=XCODE_BUILD_OPT_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
    ),
    "swift-migration-guide": UpstreamPreset(
        upstream_id="swift-migration-guide",
        source_url=SWIFT_MIGRATION_SOURCE_URL,
        tracked_ref=SWIFT_MIGRATION_TRACKED_REF,
        sparse_roots=SWIFT_MIGRATION_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
    ),
    "swift-testing": UpstreamPreset(
        upstream_id="swift-testing",
        source_url=SWIFT_TESTING_SOURCE_URL,
        tracked_ref=SWIFT_TESTING_TRACKED_REF,
        sparse_roots=SWIFT_TESTING_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
    ),
    "tokio-website": UpstreamPreset(
        upstream_id="tokio-website",
        source_url=TOKIO_WEBSITE_SOURCE_URL,
        tracked_ref=TOKIO_WEBSITE_TRACKED_REF,
        sparse_roots=TOKIO_WEBSITE_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
    ),
    "aws-builders-library": UpstreamPreset(
        upstream_id="aws-builders-library",
        source_url=AWS_BUILDERS_SOURCE_URL,
        tracked_ref=AWS_BUILDERS_TRACKED_REF,
        sparse_roots=AWS_BUILDERS_SPARSE_ROOTS,
        exclude_prefixes=(),
        transport="http_static",
        include_files=AWS_BUILDERS_INCLUDE_FILES,
        sanitize_benign_format_chars=True,
    ),
    "chrome-renderingng": UpstreamPreset(
        upstream_id="chrome-renderingng",
        source_url=CHROME_RENDERINGNG_SOURCE_URL,
        tracked_ref=CHROME_RENDERINGNG_TRACKED_REF,
        sparse_roots=CHROME_RENDERINGNG_SPARSE_ROOTS,
        exclude_prefixes=(),
        transport="http_static",
        include_files=CHROME_RENDERINGNG_INCLUDE_FILES,
        sanitize_benign_format_chars=True,
    ),
    "abseil-fast": UpstreamPreset(
        upstream_id="abseil-fast",
        source_url=ABSEIL_FAST_SOURCE_URL,
        tracked_ref=ABSEIL_FAST_TRACKED_REF,
        sparse_roots=ABSEIL_FAST_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
    ),
    "google-sre": UpstreamPreset(
        upstream_id="google-sre",
        source_url=GOOGLE_SRE_SOURCE_URL,
        tracked_ref=GOOGLE_SRE_TRACKED_REF,
        sparse_roots=GOOGLE_SRE_SPARSE_ROOTS,
        exclude_prefixes=(),
        transport="http_static",
        include_files=GOOGLE_SRE_INCLUDE_FILES,
        sanitize_benign_format_chars=True,
    ),
    "watchman": UpstreamPreset(
        upstream_id="watchman",
        source_url=WATCHMAN_SOURCE_URL,
        tracked_ref=WATCHMAN_TRACKED_REF,
        sparse_roots=WATCHMAN_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
    ),
    "ffmpeg": UpstreamPreset(
        upstream_id="ffmpeg",
        source_url=FFMPEG_SOURCE_URL,
        tracked_ref=FFMPEG_TRACKED_REF,
        sparse_roots=FFMPEG_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
    ),
    "w3c-css-color": UpstreamPreset(
        upstream_id="w3c-css-color",
        source_url=W3C_CSS_COLOR_SOURCE_URL,
        tracked_ref=W3C_CSS_COLOR_TRACKED_REF,
        sparse_roots=W3C_CSS_COLOR_SPARSE_ROOTS,
        exclude_prefixes=(),
        transport="http_static",
        include_files=W3C_CSS_COLOR_INCLUDE_FILES,
        sanitize_benign_format_chars=True,
        escape_bidi_controls_to_uplus=True,
    ),
    "harfbuzz": UpstreamPreset(
        upstream_id="harfbuzz",
        source_url=HARFBUZZ_SOURCE_URL,
        tracked_ref=HARFBUZZ_TRACKED_REF,
        sparse_roots=HARFBUZZ_SPARSE_ROOTS,
        exclude_prefixes=(),
        transport="http_static",
        include_files=HARFBUZZ_INCLUDE_FILES,
        sanitize_benign_format_chars=True,
        escape_bidi_controls_to_uplus=True,
    ),
    "unicode-uax": UpstreamPreset(
        upstream_id="unicode-uax",
        source_url=UNICODE_UAX_SOURCE_URL,
        tracked_ref=UNICODE_UAX_TRACKED_REF,
        sparse_roots=UNICODE_UAX_SPARSE_ROOTS,
        exclude_prefixes=(),
        transport="http_static",
        include_files=UNICODE_UAX_INCLUDE_FILES,
        sanitize_benign_format_chars=True,
        escape_bidi_controls_to_uplus=True,
    ),
    "webgpu-best-practices": UpstreamPreset(
        upstream_id="webgpu-best-practices",
        source_url=WEBGPU_BP_SOURCE_URL,
        tracked_ref=WEBGPU_BP_TRACKED_REF,
        sparse_roots=WEBGPU_BP_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
    ),
    "wgpu": UpstreamPreset(
        upstream_id="wgpu",
        source_url=WGPU_SOURCE_URL,
        tracked_ref=WGPU_TRACKED_REF,
        sparse_roots=WGPU_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
    ),
    "emilkowalski-skills": UpstreamPreset(
        upstream_id="emilkowalski-skills",
        source_url=EMILKOWALSKI_SKILLS_SOURCE_URL,
        tracked_ref=EMILKOWALSKI_SKILLS_TRACKED_REF,
        sparse_roots=EMILKOWALSKI_SKILLS_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
        escape_bidi_controls_to_uplus=True,
    ),
    "jakubkrehel-skills": UpstreamPreset(
        upstream_id="jakubkrehel-skills",
        source_url=JAKUBKREHEL_SKILLS_SOURCE_URL,
        tracked_ref=JAKUBKREHEL_SKILLS_TRACKED_REF,
        sparse_roots=JAKUBKREHEL_SKILLS_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
        escape_bidi_controls_to_uplus=True,
    ),
    "make-interfaces-feel-better": UpstreamPreset(
        upstream_id="make-interfaces-feel-better",
        source_url=MAKE_INTERFACES_FEEL_BETTER_SOURCE_URL,
        tracked_ref=MAKE_INTERFACES_FEEL_BETTER_TRACKED_REF,
        sparse_roots=MAKE_INTERFACES_FEEL_BETTER_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
        escape_bidi_controls_to_uplus=True,
    ),
    "gridlines": UpstreamPreset(
        upstream_id="gridlines",
        source_url=GRIDLINES_SOURCE_URL,
        tracked_ref=GRIDLINES_TRACKED_REF,
        sparse_roots=GRIDLINES_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
        escape_bidi_controls_to_uplus=True,
    ),
    "ibelick-skills": UpstreamPreset(
        upstream_id="ibelick-skills",
        source_url=IBELICK_SKILLS_SOURCE_URL,
        tracked_ref=IBELICK_SKILLS_TRACKED_REF,
        sparse_roots=IBELICK_SKILLS_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
        escape_bidi_controls_to_uplus=True,
    ),
    "web-interface-guidelines": UpstreamPreset(
        upstream_id="web-interface-guidelines",
        source_url=WEB_INTERFACE_GUIDELINES_SOURCE_URL,
        tracked_ref=WEB_INTERFACE_GUIDELINES_TRACKED_REF,
        sparse_roots=WEB_INTERFACE_GUIDELINES_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
        escape_bidi_controls_to_uplus=True,
    ),
    "anthropic-frontend-design": UpstreamPreset(
        upstream_id="anthropic-frontend-design",
        source_url=ANTHROPIC_FRONTEND_DESIGN_SOURCE_URL,
        tracked_ref=ANTHROPIC_FRONTEND_DESIGN_TRACKED_REF,
        sparse_roots=ANTHROPIC_FRONTEND_DESIGN_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
        escape_bidi_controls_to_uplus=True,
    ),
    "w3c-aria-practices": UpstreamPreset(
        upstream_id="w3c-aria-practices",
        source_url=W3C_ARIA_PRACTICES_SOURCE_URL,
        tracked_ref=W3C_ARIA_PRACTICES_TRACKED_REF,
        sparse_roots=W3C_ARIA_PRACTICES_SPARSE_ROOTS,
        exclude_prefixes=W3C_ARIA_PRACTICES_EXCLUDE_PREFIXES,
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS + (".js", ".css"),
        sanitize_benign_format_chars=True,
        escape_bidi_controls_to_uplus=True,
    ),
    "w3c-design-tokens": UpstreamPreset(
        upstream_id="w3c-design-tokens",
        source_url=W3C_DESIGN_TOKENS_SOURCE_URL,
        tracked_ref=W3C_DESIGN_TOKENS_TRACKED_REF,
        sparse_roots=W3C_DESIGN_TOKENS_SPARSE_ROOTS,
        exclude_prefixes=(),
        transport="http_static",
        include_files=W3C_DESIGN_TOKENS_INCLUDE_FILES,
        sanitize_benign_format_chars=True,
        escape_bidi_controls_to_uplus=True,
    ),
    "govuk-design-system": UpstreamPreset(
        upstream_id="govuk-design-system",
        source_url=GOVUK_DESIGN_SYSTEM_SOURCE_URL,
        tracked_ref=GOVUK_DESIGN_SYSTEM_TRACKED_REF,
        sparse_roots=GOVUK_DESIGN_SYSTEM_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS + (".njk", ".scss", ".js", ".yaml", ".yml", ".json"),
        sanitize_benign_format_chars=True,
        escape_bidi_controls_to_uplus=True,
    ),
    "tufte-data-viz": UpstreamPreset(
        upstream_id="tufte-data-viz",
        source_url=TUFTE_DATA_VIZ_SOURCE_URL,
        tracked_ref=TUFTE_DATA_VIZ_TRACKED_REF,
        sparse_roots=TUFTE_DATA_VIZ_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
        escape_bidi_controls_to_uplus=True,
    ),
    "observable-plot": UpstreamPreset(
        upstream_id="observable-plot",
        source_url=OBSERVABLE_PLOT_SOURCE_URL,
        tracked_ref=OBSERVABLE_PLOT_TRACKED_REF,
        sparse_roots=OBSERVABLE_PLOT_SPARSE_ROOTS,
        exclude_prefixes=OBSERVABLE_PLOT_EXCLUDE_PREFIXES,
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS + (".js", ".ts", ".vue", ".css", ".json", ".csv", ".tsv"),
        sanitize_benign_format_chars=True,
        escape_bidi_controls_to_uplus=True,
    ),
    "oil-ui": UpstreamPreset(
        upstream_id="oil-ui",
        source_url=OIL_UI_SOURCE_URL,
        tracked_ref=OIL_UI_TRACKED_REF,
        sparse_roots=OIL_UI_SPARSE_ROOTS,
        exclude_prefixes=OIL_UI_EXCLUDE_PREFIXES,
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
        escape_bidi_controls_to_uplus=True,
    ),
    "transitions-agent": UpstreamPreset(
        upstream_id="transitions-agent",
        source_url=TRANSITIONS_AGENT_SOURCE_URL,
        tracked_ref=TRANSITIONS_AGENT_TRACKED_REF,
        sparse_roots=TRANSITIONS_AGENT_SPARSE_ROOTS,
        exclude_prefixes=TRANSITIONS_AGENT_EXCLUDE_PREFIXES,
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
        escape_bidi_controls_to_uplus=True,
    ),
    "vibedesign-skills": UpstreamPreset(
        upstream_id="vibedesign-skills",
        source_url=VIBEDESIGN_SKILLS_SOURCE_URL,
        tracked_ref=VIBEDESIGN_SKILLS_TRACKED_REF,
        sparse_roots=VIBEDESIGN_SKILLS_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
        escape_bidi_controls_to_uplus=True,
    ),
    "dualface-ste-zh": UpstreamPreset(
        upstream_id="dualface-ste-zh",
        source_url=DUALFACE_STE_ZH_SOURCE_URL,
        tracked_ref=DUALFACE_STE_ZH_TRACKED_REF,
        sparse_roots=DUALFACE_STE_ZH_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
        escape_bidi_controls_to_uplus=True,
    ),
    "lucas-skills": UpstreamPreset(
        upstream_id="lucas-skills",
        source_url=LUCAS_SKILLS_SOURCE_URL,
        tracked_ref=LUCAS_SKILLS_TRACKED_REF,
        sparse_roots=LUCAS_SKILLS_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
        escape_bidi_controls_to_uplus=True,
    ),
    "mattpocock-skills": UpstreamPreset(
        upstream_id="mattpocock-skills",
        source_url=MATTPOCOCK_SKILLS_SOURCE_URL,
        tracked_ref=MATTPOCOCK_SKILLS_TRACKED_REF,
        sparse_roots=MATTPOCOCK_SKILLS_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
        escape_bidi_controls_to_uplus=True,
    ),
    "paulgraham-simply": UpstreamPreset(
        upstream_id="paulgraham-simply",
        source_url=PAULGRAHAM_SIMPLY_SOURCE_URL,
        tracked_ref=PAULGRAHAM_SIMPLY_TRACKED_REF,
        sparse_roots=PAULGRAHAM_SIMPLY_SPARSE_ROOTS,
        exclude_prefixes=(),
        transport="http_static",
        include_files=PAULGRAHAM_SIMPLY_INCLUDE_FILES,
        sanitize_benign_format_chars=True,
        escape_bidi_controls_to_uplus=True,
    ),
    "vtrivedy-skills": UpstreamPreset(
        upstream_id="vtrivedy-skills",
        source_url=VTRIVEDY_SKILLS_SOURCE_URL,
        tracked_ref=VTRIVEDY_SKILLS_TRACKED_REF,
        sparse_roots=VTRIVEDY_SKILLS_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
        escape_bidi_controls_to_uplus=True,
    ),
    "ast-grep-agent-skill": UpstreamPreset(
        upstream_id="ast-grep-agent-skill",
        source_url=AST_GREP_AGENT_SKILL_SOURCE_URL,
        tracked_ref=AST_GREP_AGENT_SKILL_TRACKED_REF,
        sparse_roots=AST_GREP_AGENT_SKILL_SPARSE_ROOTS,
        exclude_prefixes=(),
        exclude_extensions=TRAILOFBITS_SKILLS_EXCLUDE_EXTENSIONS,
        sanitize_benign_format_chars=True,
        escape_bidi_controls_to_uplus=True,
    ),
}


class UpstreamError(Exception):
    """Fail-closed upstream sync or verification error."""


def parse_github_tree_url(url: str) -> tuple[str, str, str] | None:
    """Parse `https://github.com/<owner>/<repo>/tree/<ref>/<subpath>` into `(clone_url, ref, subpath)`."""
    m = GITHUB_TREE_URL_RE.fullmatch(url.strip())
    if not m:
        return None
    owner_repo, ref, subpath = m.group(1), m.group(2), m.group(3)
    validate_rel_posix_path(subpath)
    return f"https://github.com/{owner_repo}.git", ref, subpath


def infer_upstream_id_from_url(source_url: str) -> str | None:
    normalized = source_url.rstrip("/")
    if not normalized.endswith(".git") and normalized.startswith("https://github.com/"):
        normalized_git = normalized + ".git"
    else:
        normalized_git = normalized
    for uid, preset in UPSTREAM_PRESETS.items():
        if preset.source_url.rstrip("/").lower() in (normalized.lower(), normalized_git.lower()):
            return uid
    return None


if __package__:
    from tools._common import (
        discover_repo_root as _discover_repo_root,
        reject_json_constant,
        strict_json,
        unique_json_object,
    )
else:
    from _common import (  # type: ignore[no-redef]
        discover_repo_root as _discover_repo_root,
        reject_json_constant,
        strict_json,
        unique_json_object,
    )


def load_strict_json(path: Path) -> dict[str, Any]:
    with open_regular_ro(path) as f:
        raw = f.read().decode("utf-8")
    data = strict_json(raw)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected top-level JSON object")
    return data


def discover_repo_root(explicit: str | None) -> Path:
    return _discover_repo_root(explicit, anchor=__file__)


@contextmanager
def open_regular_ro(path: Path):
    if not hasattr(os, "O_NOFOLLOW"):
        raise UpstreamError("platform does not support O_NOFOLLOW safe file access")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise UpstreamError(f"cannot safely open regular file {path}: {exc}") from exc
    with os.fdopen(fd, "rb") as handle:
        st = os.fstat(handle.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise UpstreamError(f"expected regular file, got non-regular mode at {path}")
        yield handle


def validate_rel_posix_path(rel: str) -> None:
    if not isinstance(rel, str) or not rel or "\0" in rel or rel.startswith("/") or "\\" in rel:
        raise UpstreamError(f"invalid relative path {rel!r}")
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise UpstreamError(f"unsafe relative path traversal {rel!r}")


def has_excluded_extension(rel: str, exclude_extensions: tuple[str, ...] | list[str]) -> bool:
    lower = rel.lower()
    return any(lower.endswith(ext.lower()) for ext in exclude_extensions)


def matches_excluded_prefix(rel: str, exclude_prefixes: tuple[str, ...] | list[str]) -> bool:
    padded = "/" + rel
    for ex in exclude_prefixes:
        if ex.startswith("*/"):
            if ("/" + ex[2:]) in padded:
                return True
        elif rel.startswith(ex):
            return True
    return False


def is_forbidden_unicode(cp: int, *, at_start: bool) -> str | None:
    if 0x202A <= cp <= 0x202E or 0x2066 <= cp <= 0x2069 or cp in (0x061C, 0x200E, 0x200F):
        return f"Trojan-Source bidirectional control U+{cp:04X}"
    if 0xE0000 <= cp <= 0xE007F or 0xE0100 <= cp <= 0xE01EF:
        return f"invisible Unicode tag/variation smuggling character U+{cp:04X}"
    if cp in (0x200B, 0x200C, 0x2060):
        return f"zero-width invisible mark U+{cp:04X}"
    if cp == 0xFEFF and not at_start:
        return "mid-file zero-width no-break space U+FEFF"
    if cp < 32 and cp not in (9, 10, 13):
        return f"disallowed ASCII control byte 0x{cp:02X}"
    if cp == 0x7F:
        return "disallowed ASCII DEL 0x7F"
    return None


BENIGN_FORMAT_CHARS_RE = re.compile(r"[\u200b\u200c\u2060]")
BIDI_SPEC_CHARS_RE = re.compile(r"[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def sanitize_benign_format_bytes(data: bytes, *, escape_bidi_controls: bool = False) -> bytes:
    """Strip accidental copy-paste zero-width spaces/joiners; optionally escape literal bidi controls in i18n specs."""
    if b"\x00" in data:
        return data
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return data
    has_bom = text.startswith("\ufeff")
    body = text[1:] if has_bom else text
    cleaned = BENIGN_FORMAT_CHARS_RE.sub("", body).replace("\ufeff", "")
    if escape_bidi_controls:
        cleaned = BIDI_SPEC_CHARS_RE.sub(lambda m: f"<U+{ord(m.group(0)):04X}>", cleaned)
    if has_bom:
        cleaned = "\ufeff" + cleaned
    return cleaned.encode("utf-8") if cleaned != text else data


def scan_untrusted_bytes(rel: str, data: bytes) -> None:
    """Reject binary payloads, NULs, bidi overrides, and invisible prompt-injection tags."""
    if b"\x00" in data:
        raise UpstreamError(f"{rel}: binary NUL byte detected")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise UpstreamError(f"{rel}: non-UTF-8 file rejected ({exc})") from exc

    line_no = 1
    for idx, ch in enumerate(text):
        if ch == "\n":
            line_no += 1
            continue
        reason = is_forbidden_unicode(ord(ch), at_start=(idx == 0))
        if reason is not None:
            raise UpstreamError(f"{rel}:{line_no}: untrusted text hygiene failure ({reason})")


def compute_tree_sha256(files_manifest: dict[str, dict[str, Any]]) -> str:
    h = hashlib.sha256()
    for rel in sorted(files_manifest):
        meta = files_manifest[rel]
        h.update(f"{rel}\0{meta['bytes']}\0{meta['sha256']}\n".encode("utf-8"))
    return h.hexdigest()


def compute_content_pinned_sha1(extracted: dict[str, bytes]) -> str:
    h = hashlib.sha1(usedforsecurity=False)
    for rel in sorted(extracted):
        raw = extracted[rel]
        file_sha = hashlib.sha256(raw).hexdigest()
        h.update(f"{rel}\0{len(raw)}\0{file_sha}\n".encode("utf-8"))
    return h.hexdigest()


@dataclass(frozen=True)
class UpstreamUnit:
    unit_id: str
    kind: str
    rel_path: str
    sha256: str


DOCS_GUIDELINE_STEMS = {
    "tiger_style",
    "style",
    "callback",
    "dangling_ptr",
    "dangling_ptr_guide",
    "threading_and_tasks",
    "unsafe_buffers",
    "assert",
    "qmplan",
}
SKILL_COMPANION_HELPER_RE = re.compile(
    r"^(?:pstack/|\.github/|ast-grep/|plugins/[A-Za-z0-9_.-]+/)?skills/([A-Za-z0-9_.-]+)/(.+)$"
)
PLUGIN_ROOT_COMPANION_HELPER_RE = re.compile(
    r"^plugins/([A-Za-z0-9_.-]+)/((?:ct_analyzer|scripts|workflows|schemas|assets|hooks|references|prompts/clusters)/.+)$"
)
ROOT_COMPANION_HELPER_RE = re.compile(r"^((?:scripts|assets)/.+)$")
AGENT_MIT_HELPER_RE = re.compile(r"^agent/((?:lib|bin)/.+)$")
SKILL_COMPANION_SKIP_DIRS = {
    "test",
    "tests",
    "evals",
    "evals-extra",
    "fixtures",
    "__pycache__",
    ".calcifier",
}
SKILL_COMPANION_SKIP_NAMES = {
    "package.json",
    "package-lock.json",
    "tsconfig.json",
    "bun.lock",
    "bun.lockb",
    "pyproject.toml",
    "uv.lock",
    "poetry.lock",
    "Cargo.toml",
    "Cargo.lock",
    "requirements-test.txt",
    "test_helper.bash",
    ".gitignore",
    "LICENSE",
    "LICENSE.txt",
    "OFL.txt",
    "VERSION",
    "README",
    "Makefile",
}


def _is_skipped_companion_helper(subpath: str) -> bool:
    if subpath == "agents/openai.yaml" or subpath.endswith((".md", ".bats")):
        return True
    parts = subpath.split("/")
    fname = parts[-1]
    if any(seg in SKILL_COMPANION_SKIP_DIRS for seg in parts[:-1]):
        return True
    if fname in SKILL_COMPANION_SKIP_NAMES:
        return True
    if (
        fname.startswith("test_")
        or ".test." in fname
        or ".test-helper." in fname
        or fname.endswith("_test.py")
    ):
        return True
    return False


def discover_trackable_units(files_manifest: dict[str, dict[str, Any]]) -> dict[str, UpstreamUnit]:
    """Identify every discrete trackable instruction unit across upstream mirrors."""
    units: dict[str, UpstreamUnit] = {}
    categorized_skill_roots = {
        rel.rsplit("/", 1)[0]: rel.split("/")[2]
        for rel in files_manifest
        if re.fullmatch(r"skills/[A-Za-z0-9_.-]+/([A-Za-z0-9_.-]+)/SKILL\.md", rel)
    }

    def register(kind: str, name: str, rel: str, sha: str) -> None:
        uid = f"{kind}:{name}"
        if uid in units and units[uid].rel_path != rel and rel.startswith("plugins/"):
            plugin_slug = rel.split("/", 2)[1]
            uid = f"{kind}:{plugin_slug}-{name}"
        units[uid] = UpstreamUnit(unit_id=uid, kind=kind, rel_path=rel, sha256=sha)

    for rel in sorted(files_manifest):
        sha = str(files_manifest[rel]["sha256"])

        # --- Root-level agent instructions, standalone SKILL.md & command.md ---
        if rel == "SKILL.md":
            register("skill", "root-skill", rel, sha)
            continue

        if rel == "command.md":
            register("guideline", "command", rel, sha)
            continue

        m_root_instr = re.fullmatch(r"(AGENTS|CLAUDE|copilot-instructions)\.md", rel)
        if m_root_instr:
            register("instruction", m_root_instr.group(1), rel, sha)
            continue

        # --- cursor-plugins / pstack patterns ---
        m_skill = re.fullmatch(r"pstack/skills/([A-Za-z0-9_.-]+)/SKILL\.md", rel)
        if m_skill:
            name = m_skill.group(1)
            kind = "principle" if name.startswith("principle-") else "skill"
            register(kind, name, rel, sha)
            continue

        m_pb = re.fullmatch(r"pstack/skills/poteto-mode/playbooks/([A-Za-z0-9_.-]+)\.md", rel)
        if m_pb:
            name = m_pb.group(1)
            if name.lower() != "readme":
                register("playbook", name, rel, sha)
            continue

        m_alt_pb = re.fullmatch(r"pstack/playbooks/([A-Za-z0-9_.-]+)\.md", rel)
        if m_alt_pb:
            name = m_alt_pb.group(1)
            if name.lower() != "readme":
                register("playbook", name, rel, sha)
            continue

        m_pstack_ref = re.fullmatch(r"pstack/skills/([A-Za-z0-9_.-]+)/references/([A-Za-z0-9_./-]+)\.md", rel)
        if m_pstack_ref:
            stem = Path(rel).stem.lower()
            if stem not in {"readme", "index"}:
                slug = m_pstack_ref.group(2).replace("/", "-")
                register("guide", f"{m_pstack_ref.group(1)}-{slug}", rel, sha)
            continue

        m_pstack_skill_md = re.fullmatch(r"pstack/skills/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)\.md", rel)
        if m_pstack_skill_md:
            stem = m_pstack_skill_md.group(2).lower()
            if stem not in {"readme", "index", "changelog", "license"}:
                register("guide", f"{m_pstack_skill_md.group(1)}-{m_pstack_skill_md.group(2)}", rel, sha)
            continue

        m_pstack_doc = re.fullmatch(r"pstack/docs/(guide|harness)/([A-Za-z0-9_./-]+)\.md", rel)
        if m_pstack_doc:
            stem = Path(rel).stem.lower()
            if stem not in {"readme", "index"}:
                slug = m_pstack_doc.group(2).replace("/", "-")
                register("guide", f"pstack-{m_pstack_doc.group(1)}-{slug}", rel, sha)
            continue

        m_agent = re.fullmatch(r"pstack/agents/([A-Za-z0-9_.-]+)\.md", rel)
        if m_agent:
            name = m_agent.group(1)
            if name.lower() != "readme":
                register("agent", name, rel, sha)
            continue

        # --- .github agent-harness patterns (GacUI & standard .github layouts) ---
        m_gh_root = re.fullmatch(r"\.github/(copilot-instructions|AGENTS|CLAUDE)\.md", rel)
        if m_gh_root:
            register("instruction", m_gh_root.group(1), rel, sha)
            continue

        m_gh_skill = re.fullmatch(r"\.github/skills/([A-Za-z0-9_.-]+)/SKILL\.md", rel)
        if m_gh_skill:
            name = m_gh_skill.group(1)
            kind = "principle" if name.startswith("principle-") else "skill"
            register(kind, name, rel, sha)
            continue

        m_gh_agent = re.fullmatch(r"\.github/agents/([A-Za-z0-9_.-]+?)(?:\.agent)?\.md", rel)
        if m_gh_agent:
            name = m_gh_agent.group(1)
            if name.lower() != "readme":
                register("agent", name, rel, sha)
            continue

        m_gh_instr = re.fullmatch(r"\.github/instructions/([A-Za-z0-9_.-]+?)(?:\.instructions)?\.md", rel)
        if m_gh_instr:
            name = m_gh_instr.group(1)
            if name.lower() != "readme":
                register("instruction", name, rel, sha)
            continue

        m_gh_prompt = re.fullmatch(r"\.github/prompts/([A-Za-z0-9_.-]+?)(?:\.prompt)?\.md", rel)
        if m_gh_prompt:
            name = m_gh_prompt.group(1)
            if name.lower() != "readme":
                register("prompt", name, rel, sha)
            continue

        m_gh_guide = re.fullmatch(r"\.github/Guidelines/([A-Za-z0-9_.-]+)\.md", rel)
        if m_gh_guide:
            name = m_gh_guide.group(1)
            if name.lower() != "readme":
                register("guideline", name, rel, sha)
            continue

        m_gh_job = re.fullmatch(r"\.github/Jobs/([A-Za-z0-9_.-]+?)(?:\.prompt)?\.md", rel)
        if m_gh_job:
            name = m_gh_job.group(1)
            if name.lower() != "readme":
                register("job", name, rel, sha)
            continue

        m_gh_learning = re.fullmatch(r"\.github/Learning/([A-Za-z0-9_.-]+)\.md", rel)
        if m_gh_learning:
            register("learning", m_gh_learning.group(1), rel, sha)
            continue

        if rel == ".github/KnowledgeBase/Learning.md":
            register("learning", "KnowledgeBase_Learning", rel, sha)
            continue

        if rel == ".github/KnowledgeBase/Index.md":
            register("guide", "KnowledgeBase_Index", rel, sha)
            continue

        m_ca_manual = re.fullmatch(r"\.github/KnowledgeBase/manual/coding-agent/([A-Za-z0-9_./-]+)\.md", rel)
        if m_ca_manual:
            slug = m_ca_manual.group(1).replace("/", "-")
            register("guide", f"coding-agent-{slug}", rel, sha)
            continue

        m_proj_ca = re.fullmatch(
            r"\.github/KnowledgeBase/manual/([A-Za-z0-9_.-]+)/coding-agent/([A-Za-z0-9_./-]+)\.md",
            rel,
        )
        if m_proj_ca:
            proj = m_proj_ca.group(1)
            slug = m_proj_ca.group(2).replace("/", "-")
            register("guide", f"{proj}-coding-agent-{slug}", rel, sha)
            continue

        m_ut_manual = re.fullmatch(r"\.github/KnowledgeBase/manual/unittest/([A-Za-z0-9_.-]+)\.md", rel)
        if m_ut_manual:
            register("guide", f"unittest-{m_ut_manual.group(1)}", rel, sha)
            continue

        m_ps_helper = re.fullmatch(r"\.github/Scripts/(copilot[A-Za-z0-9_.-]+)\.ps1", rel)
        if m_ps_helper:
            register("helper", m_ps_helper.group(1), rel, sha)
            continue

        if rel == ".github/Ubuntu/build.sh":
            register("helper", "ubuntu-build", rel, sha)
            continue

        m_ubuntu_vl = re.fullmatch(r"\.github/Ubuntu/vl/([A-Za-z0-9_./-]+)", rel)
        if m_ubuntu_vl:
            slug = m_ubuntu_vl.group(1).replace("/", "-")
            register("helper", f"ubuntu-vl-{slug}", rel, sha)
            continue

        # --- ast-grep/agent-skill plugin subtree patterns ---
        m_ag_skill = re.fullmatch(r"ast-grep/skills/([A-Za-z0-9_.-]+)/SKILL\.md", rel)
        if m_ag_skill:
            name = m_ag_skill.group(1)
            kind = "principle" if name.startswith("principle-") else "skill"
            register(kind, name, rel, sha)
            continue

        m_ag_ref = re.fullmatch(r"ast-grep/skills/([A-Za-z0-9_.-]+)/references/([A-Za-z0-9_./-]+)\.md", rel)
        if m_ag_ref:
            stem = Path(rel).stem.lower()
            if stem not in {"readme", "index"}:
                slug = m_ag_ref.group(2).replace("/", "-")
                register("guide", f"{m_ag_ref.group(1)}-{slug}", rel, sha)
            continue

        # --- Categorized 2-level skills/<category>/<skill>/ patterns (mattpocock/skills) ---
        cat_match = next(
            ((croot, cname) for croot, cname in categorized_skill_roots.items() if rel.startswith(croot + "/")),
            None,
        )
        if cat_match is not None:
            croot, cname = cat_match
            csub = rel[len(croot) + 1 :]
            if csub == "SKILL.md":
                kind = "principle" if cname.startswith("principle-") else "skill"
                register(kind, cname, rel, sha)
            elif csub.startswith("references/") and csub.endswith(".md"):
                stem = Path(rel).stem.lower()
                if stem not in {"readme", "index"}:
                    slug = csub[len("references/") : -3].replace("/", "-")
                    register("guide", f"{cname}-{slug}", rel, sha)
            elif csub.endswith(".md"):
                stem = Path(rel).stem.lower()
                if stem not in {"readme", "index", "license"}:
                    slug = csub[:-3].replace("/", "-")
                    register("guide", f"{cname}-{slug}", rel, sha)
            elif not _is_skipped_companion_helper(csub):
                register("helper", f"{cname}-{csub.replace('/', '-')}", rel, sha)
            continue

        # --- Top-level skills/ & lints/ patterns (BeautifulRust) ---
        m_top_skill = re.fullmatch(r"skills/([A-Za-z0-9_.-]+)/SKILL\.md", rel)
        if m_top_skill:
            name = m_top_skill.group(1)
            kind = "principle" if name.startswith("principle-") else "skill"
            register(kind, name, rel, sha)
            continue

        m_top_ref = re.fullmatch(r"skills/([A-Za-z0-9_.-]+)/references/([A-Za-z0-9_./-]+)\.md", rel)
        if m_top_ref:
            stem = Path(rel).stem.lower()
            if stem not in {"readme", "index"}:
                slug = m_top_ref.group(2).replace("/", "-")
                register("guide", f"{m_top_ref.group(1)}-{slug}", rel, sha)
            continue

        m_top_extra_md = re.fullmatch(r"skills/([A-Za-z0-9_.-]+)/([A-Za-z0-9_./-]+)\.md", rel)
        if m_top_extra_md:
            stem = Path(rel).stem.lower()
            if stem not in {"readme", "index", "license"}:
                slug = m_top_extra_md.group(2).replace("/", "-")
                register("guide", f"{m_top_extra_md.group(1)}-{slug}", rel, sha)
            continue

        m_lint_toml = re.fullmatch(r"lints/([A-Za-z0-9_.-]+)\.toml", rel)
        if m_lint_toml:
            register("guideline", f"lints-{m_lint_toml.group(1)}", rel, sha)
            continue

        # --- Claude/agent plugin subtrees (Trail of Bits skills/plugins/<plugin>/...) ---
        m_plug_skill = re.fullmatch(r"plugins/[A-Za-z0-9_.-]+/skills/([A-Za-z0-9_.-]+)/SKILL\.md", rel)
        if m_plug_skill:
            name = m_plug_skill.group(1)
            kind = "principle" if name.startswith("principle-") else "skill"
            register(kind, name, rel, sha)
            continue

        m_plug_direct_skill = re.fullmatch(r"plugins/([A-Za-z0-9_.-]+)/SKILL\.md", rel)
        if m_plug_direct_skill:
            register("skill", m_plug_direct_skill.group(1), rel, sha)
            continue

        m_plug_root_instr = re.fullmatch(r"plugins/([A-Za-z0-9_.-]+)/(AGENTS|CLAUDE)\.md", rel)
        if m_plug_root_instr:
            register("instruction", f"{m_plug_root_instr.group(1)}-{m_plug_root_instr.group(2)}", rel, sha)
            continue

        m_plug_ref = re.fullmatch(
            r"plugins/[A-Za-z0-9_.-]+/skills/([A-Za-z0-9_.-]+)/references/([A-Za-z0-9_./-]+)\.md",
            rel,
        )
        if m_plug_ref:
            stem = Path(rel).stem.lower()
            if stem not in {"readme", "index"}:
                slug = m_plug_ref.group(2).replace("/", "-")
                register("guide", f"{m_plug_ref.group(1)}-{slug}", rel, sha)
            continue

        m_plug_skill_doc = re.fullmatch(
            r"plugins/[A-Za-z0-9_.-]+/skills/([A-Za-z0-9_.-]+)/((?:(?:resources|workflows|templates|prompts|examples)/[A-Za-z0-9_./-]+)|[A-Za-z0-9_.-]+)\.md",
            rel,
        )
        if m_plug_skill_doc:
            stem = Path(rel).stem.lower()
            if stem not in {"readme", "index", "changelog", "license"}:
                slug = m_plug_skill_doc.group(2).replace("/", "-")
                register("guide", f"{m_plug_skill_doc.group(1)}-{slug}", rel, sha)
            continue

        m_plug_root_doc = re.fullmatch(
            r"plugins/([A-Za-z0-9_.-]+)/(references|docs|examples)/([A-Za-z0-9_./-]+)\.md",
            rel,
        )
        if m_plug_root_doc:
            stem = Path(rel).stem.lower()
            if stem not in {"readme", "index", "changelog", "license"}:
                slug = f"{m_plug_root_doc.group(2)}-{m_plug_root_doc.group(3).replace('/', '-')}"
                register("guide", f"{m_plug_root_doc.group(1)}-{slug}", rel, sha)
            continue

        m_plug_agent = re.fullmatch(r"plugins/[A-Za-z0-9_.-]+/agents/([A-Za-z0-9_.-]+)\.md", rel)
        if m_plug_agent:
            name = m_plug_agent.group(1)
            if name.lower() != "readme":
                register("agent", name, rel, sha)
            continue

        m_plug_cmd = re.fullmatch(r"plugins/[A-Za-z0-9_.-]+/commands/([A-Za-z0-9_.-]+)\.md", rel)
        if m_plug_cmd:
            name = m_plug_cmd.group(1)
            if name.lower() != "readme":
                register("prompt", name, rel, sha)
            continue

        m_plug_cluster = re.fullmatch(r"plugins/[A-Za-z0-9_.-]+/prompts/clusters/([A-Za-z0-9_.-]+)\.md", rel)
        if m_plug_cluster:
            name = m_plug_cluster.group(1)
            if name.lower() != "readme":
                register("prompt", f"cluster-{name}", rel, sha)
            continue

        m_plug_gen_prompt = re.fullmatch(r"plugins/[A-Za-z0-9_.-]+/prompts/general/([A-Za-z0-9_.-]+)\.md", rel)
        if m_plug_gen_prompt:
            name = m_plug_gen_prompt.group(1)
            if name.lower() != "readme":
                register("prompt", f"general-{name}", rel, sha)
            continue

        # --- Root-level references/ & DocC / Tokio guides ---
        m_root_ref = re.fullmatch(r"references/([A-Za-z0-9_./-]+)\.md", rel)
        if m_root_ref:
            stem = Path(rel).stem.lower()
            if stem not in {"readme", "index"}:
                slug = m_root_ref.group(1).replace("/", "-")
                register("guide", f"ref-{slug}", rel, sha)
            continue

        m_docc = re.fullmatch(r"(?:[A-Za-z0-9_./-]+/)?([A-Za-z0-9_.-]+)\.docc/([A-Za-z0-9_./-]+)\.md", rel)
        if m_docc:
            stem = Path(rel).stem.lower()
            if stem not in {"readme", "index"}:
                slug = m_docc.group(2).replace("/", "-")
                register("guide", slug, rel, sha)
            continue

        m_tokio = re.fullmatch(r"content/tokio/(tutorial|topics)/([A-Za-z0-9_./-]+)\.md", rel)
        if m_tokio:
            stem = Path(rel).stem.lower()
            if stem not in {"readme", "index"}:
                slug = m_tokio.group(2).replace("/", "-")
                register("guide", f"{m_tokio.group(1)}-{slug}", rel, sha)
            continue

        # --- docs/ engineering-corpus patterns (TigerBeetle, Chromium, SQLite, rust-analyzer) ---
        m_doc = re.fullmatch(r"docs/([A-Za-z0-9_./-]+)\.(?:md|html)", rel)
        if m_doc:
            stem = Path(rel).stem.lower()
            if stem in {"readme", "index"}:
                continue
            sub = m_doc.group(1)
            slug = sub.replace("/", "-")
            if sub.startswith("security/") or stem in DOCS_GUIDELINE_STEMS:
                register("guideline", slug, rel, sha)
            else:
                register("guide", slug, rel, sha)
            continue

        m_doc_extless = re.fullmatch(r"docs/([A-Za-z0-9_/-]+)", rel)
        if m_doc_extless:
            stem = Path(rel).name.lower()
            if stem not in {"readme", "index"}:
                slug = m_doc_extless.group(1).replace("/", "-")
                register("guide", slug, rel, sha)
            continue

        m_fast = re.fullmatch(r"fast/([A-Za-z0-9_./-]+)\.(?:md|html)", rel)
        if m_fast:
            stem = Path(rel).stem.lower()
            if stem not in {"readme", "index"}:
                slug = m_fast.group(1).replace("/", "-")
                register("guideline", f"fast-{slug}", rel, sha)
            continue

        m_watchman = re.fullmatch(r"website/docs/([A-Za-z0-9_./-]+)\.md", rel)
        if m_watchman:
            stem = Path(rel).stem.lower()
            if stem not in {"readme", "index"}:
                slug = m_watchman.group(1).replace("/", "-")
                register("guide", f"watchman-{slug}", rel, sha)
            continue

        m_libav_hdr = re.fullmatch(r"(libav[a-z]+/[A-Za-z0-9_.-]+)\.h", rel)
        if m_libav_hdr:
            slug = m_libav_hdr.group(1).replace("/", "-")
            register("guideline", slug, rel, sha)
            continue

        m_ff_ex = re.fullmatch(r"doc/examples/([A-Za-z0-9_.-]+)\.c", rel)
        if m_ff_ex:
            register("guide", f"example-{m_ff_ex.group(1)}", rel, sha)
            continue

        m_webgpu_bp = re.fullmatch(r"webgpu-best-practices/([A-Za-z0-9_./-]+)\.(?:md|html)", rel)
        if m_webgpu_bp:
            stem = Path(rel).stem.lower()
            if stem not in {"readme", "index"}:
                slug = m_webgpu_bp.group(1).replace("/", "-")
                register("guide", f"webgpu-{slug}", rel, sha)
            continue

        m_rule = re.fullmatch(r"rules/([A-Za-z0-9_./-]+)\.md", rel)
        if m_rule:
            stem = Path(rel).stem.lower()
            if stem not in {"readme", "index"}:
                slug = m_rule.group(1).replace("/", "-")
                register("guideline", f"rule-{slug}", rel, sha)
            continue

        m_apg = re.fullmatch(r"content/patterns/([A-Za-z0-9_.-]+)/[A-Za-z0-9_.-]+-pattern\.html", rel)
        if m_apg:
            register("guide", f"apg-{m_apg.group(1)}", rel, sha)
            continue

        m_apg_other = re.fullmatch(r"content/patterns/([A-Za-z0-9_./-]+)\.html", rel)
        if m_apg_other:
            stem = Path(rel).stem.lower()
            if stem not in {"readme", "index", "patterns"}:
                slug = m_apg_other.group(1).replace("/", "-")
                register("guide", f"apg-{slug}", rel, sha)
            continue

        m_govuk_idx = re.fullmatch(r"src/patterns/([A-Za-z0-9_.-]+)/index\.md", rel)
        if m_govuk_idx:
            register("guide", f"govuk-{m_govuk_idx.group(1)}", rel, sha)
            continue

        m_govuk_other = re.fullmatch(r"src/patterns/([A-Za-z0-9_./-]+)\.md", rel)
        if m_govuk_other:
            stem = Path(rel).stem.lower()
            if stem not in {"readme", "index"}:
                slug = m_govuk_other.group(1).replace("/", "-")
                register("guide", f"govuk-{slug}", rel, sha)
            continue

        # --- Skill companion helpers (scripts, probes, templates, schemas inside skills/*) ---
        m_skill_comp = SKILL_COMPANION_HELPER_RE.fullmatch(rel)
        if m_skill_comp:
            comp_skill, comp_sub = m_skill_comp.group(1), m_skill_comp.group(2)
            if _is_skipped_companion_helper(comp_sub):
                continue
            register("helper", f"{comp_skill}-{comp_sub.replace('/', '-')}", rel, sha)
            continue

        # --- Plugin-root companion helpers (analyzers, scripts, workflows, schemas, hooks) ---
        m_plug_comp = PLUGIN_ROOT_COMPANION_HELPER_RE.fullmatch(rel)
        if m_plug_comp:
            plug_name, plug_sub = m_plug_comp.group(1), m_plug_comp.group(2)
            if _is_skipped_companion_helper(plug_sub):
                continue
            register("helper", f"{plug_name}-{plug_sub.replace('/', '-')}", rel, sha)
            continue

        # --- Root-level companion helpers & MIT agent-CLI modules ---
        m_root_comp = ROOT_COMPANION_HELPER_RE.fullmatch(rel)
        if m_root_comp:
            root_sub = m_root_comp.group(1)
            if _is_skipped_companion_helper(root_sub):
                continue
            register("helper", f"root-{root_sub.replace('/', '-')}", rel, sha)
            continue

        m_agent_comp = AGENT_MIT_HELPER_RE.fullmatch(rel)
        if m_agent_comp:
            agent_sub = m_agent_comp.group(1)
            if _is_skipped_companion_helper(agent_sub):
                continue
            register("helper", f"agent-{agent_sub.replace('/', '-')}", rel, sha)
            continue

    return units


def walk_regular_tree(root: Path, *, base: Path) -> dict[str, bytes]:
    """Walk `root` without following symlinks; return `{rel_posix: raw_bytes}`."""
    if root.is_symlink() or not stat.S_ISDIR(root.lstat().st_mode):
        raise UpstreamError(f"expected regular directory at {root}")
    collected: dict[str, bytes] = {}

    def visit(folder: Path) -> None:
        for entry in sorted(folder.iterdir()):
            if entry.name == ".DS_Store":
                continue
            st = entry.lstat()
            rel = entry.relative_to(base).as_posix()
            validate_rel_posix_path(rel)
            if stat.S_ISLNK(st.st_mode):
                raise UpstreamError(f"symlink forbidden in upstream mirror: {rel}")
            if stat.S_ISDIR(st.st_mode):
                visit(entry)
            elif stat.S_ISREG(st.st_mode):
                with open_regular_ro(entry) as f:
                    collected[rel] = f.read()
            else:
                raise UpstreamError(f"non-regular file forbidden in upstream mirror: {rel}")

    visit(root)
    return collected


def make_tree_writable_for_replace(target: Path) -> None:
    if not target.exists() and not target.is_symlink():
        return
    if target.is_symlink():
        target.unlink()
        return
    for dirpath, dirnames, filenames in os.walk(target, topdown=True, followlinks=False):
        dp = Path(dirpath)
        try:
            dp.chmod(0o755)
        except OSError:
            pass
        for fn in filenames:
            fp = dp / fn
            if not fp.is_symlink():
                try:
                    fp.chmod(0o644)
                except OSError:
                    pass
        for dn in dirnames:
            sub = dp / dn
            if not sub.is_symlink():
                try:
                    sub.chmod(0o755)
                except OSError:
                    pass


def scratch_parent_outside(repo: Path) -> Path:
    repo_resolved = repo.resolve()
    candidates = [os.environ.get("TMPDIR"), os.environ.get("TEMP"), os.environ.get("TMP"), "/tmp", "/var/tmp"]
    for cand in candidates:
        if cand and Path(cand).is_absolute():
            p = Path(cand).resolve()
            if p.is_dir() and os.access(p, os.W_OK | os.X_OK) and not p.is_relative_to(repo_resolved):
                return p
    raise UpstreamError("no writable temporary directory outside repository checkout")


def _http_get_bytes(url: str, *, timeout: int = 60) -> tuple[bytes, dict[str, str]]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "grimoire-sync-upstream/1.0",
            "Accept": "*/*",
            "Connection": "close",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            headers = {k.lower(): v for k, v in resp.headers.items()}
            return resp.read(), headers
    except urllib.error.HTTPError as exc:
        raise UpstreamError(f"HTTP {exc.code} fetching {url}") from exc
    except (urllib.error.URLError, http.client.IncompleteRead, TimeoutError, OSError) as exc:
        raise UpstreamError(f"network failure fetching {url}: {exc}") from exc


def _parse_gitiles_time(raw_time: str) -> str:
    raw = raw_time.strip()
    for fmt in ("%a %b %d %H:%M:%S %Y %z", "%a %b %d %H:%M:%S %Y"):
        try:
            dt = datetime.strptime(raw, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.isoformat()
        except ValueError:
            continue
    try:
        dt = email.utils.parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.isoformat()
    except (TypeError, ValueError):
        return raw


def _validate_include_files(
    include_files: tuple[str, ...],
    sparse_roots: tuple[str, ...],
    exclude_prefixes: tuple[str, ...],
    exclude_extensions: tuple[str, ...],
) -> None:
    if not include_files:
        raise UpstreamError("transport requires a non-empty include_files list")
    for rel in include_files:
        validate_rel_posix_path(rel)
        if not any(rel == sr or rel.startswith(sr + "/") for sr in sparse_roots):
            raise UpstreamError(f"include_files entry {rel!r} outside sparse_roots {sparse_roots!r}")
        if matches_excluded_prefix(rel, exclude_prefixes):
            raise UpstreamError(f"include_files entry {rel!r} matches excluded prefix")
        if has_excluded_extension(rel, exclude_extensions):
            raise UpstreamError(f"include_files entry {rel!r} matches excluded extension")


def fetch_gitiles_upstream(
    *,
    source_url: str,
    ref: str,
    sparse_roots: tuple[str, ...],
    exclude_prefixes: tuple[str, ...],
    exclude_extensions: tuple[str, ...] = DEFAULT_EXCLUDE_EXTENSIONS,
    include_files: tuple[str, ...],
) -> tuple[str, str, dict[str, bytes]]:
    """Fetch commit-pinned paths from a Gitiles host (`?format=JSON` + `?format=TEXT` base64)."""
    _validate_include_files(include_files, sparse_roots, exclude_prefixes, exclude_extensions)
    base_url = source_url.rstrip("/")
    if base_url.endswith(".git"):
        base_url = base_url[:-4]

    ref_candidates = [ref]
    if not HEX_SHA1_RE.fullmatch(ref) and not ref.startswith("refs/"):
        ref_candidates = [f"refs/heads/{ref}", ref]

    commit_obj: dict[str, Any] | None = None
    last_err: UpstreamError | None = None
    for cand in ref_candidates:
        quoted_ref = urllib.parse.quote(cand, safe="/")
        try:
            raw_meta, _ = _http_get_bytes(f"{base_url}/+/{quoted_ref}?format=JSON")
            if raw_meta.startswith(b")]}'\n"):
                raw_meta = raw_meta[5:]
            elif raw_meta.startswith(b")]}'"):
                raw_meta = raw_meta[4:].lstrip(b"\r\n")
            parsed = strict_json(raw_meta.decode("utf-8"))
            if isinstance(parsed, dict) and isinstance(parsed.get("commit"), str):
                commit_obj = parsed
                break
        except (UpstreamError, UnicodeDecodeError, ValueError) as exc:
            last_err = exc if isinstance(exc, UpstreamError) else UpstreamError(str(exc))

    if commit_obj is None:
        raise last_err or UpstreamError(f"failed to resolve Gitiles ref {ref!r} at {base_url}")

    pinned_sha = commit_obj["commit"]
    if not HEX_SHA1_RE.fullmatch(pinned_sha):
        raise UpstreamError(f"unexpected Gitiles commit SHA: {pinned_sha!r}")

    committer = commit_obj.get("committer")
    raw_time = committer.get("time") if isinstance(committer, dict) else None
    if not isinstance(raw_time, str) or not raw_time.strip():
        raise UpstreamError(f"missing committer timestamp in Gitiles commit {pinned_sha}")
    commit_date = _parse_gitiles_time(raw_time)

    extracted: dict[str, bytes] = {}
    for rel in sorted(set(include_files)):
        quoted_rel = urllib.parse.quote(rel, safe="/")
        b64_bytes, _ = _http_get_bytes(f"{base_url}/+/{pinned_sha}/{quoted_rel}?format=TEXT")
        try:
            raw = base64.b64decode(b64_bytes, validate=False)
        except Exception as exc:
            raise UpstreamError(f"{rel}: invalid Gitiles base64 payload ({exc})") from exc
        scan_untrusted_bytes(rel, raw)
        extracted[rel] = raw

    return pinned_sha, commit_date, extracted


def fetch_http_static_upstream(
    *,
    source_url: str,
    ref: str,
    sparse_roots: tuple[str, ...],
    exclude_prefixes: tuple[str, ...],
    exclude_extensions: tuple[str, ...] = DEFAULT_EXCLUDE_EXTENSIONS,
    include_files: tuple[str, ...],
    sanitize_benign_format_chars: bool = False,
    escape_bidi_controls_to_uplus: bool = False,
) -> tuple[str, str, dict[str, bytes]]:
    """Fetch static specification pages over HTTP(S) and compute a deterministic 40-hex manifest SHA."""
    _validate_include_files(include_files, sparse_roots, exclude_prefixes, exclude_extensions)
    if len(sparse_roots) != 1:
        raise UpstreamError("http_static transport requires exactly 1 sparse_root prefix")
    base_url = source_url.rstrip("/")
    sroot = sparse_roots[0]

    extracted: dict[str, bytes] = {}
    observed_dates: list[str] = []

    for rel in sorted(set(include_files)):
        sub_rel = Path(rel).relative_to(sroot).as_posix()
        quoted_sub = urllib.parse.quote(sub_rel, safe="/")
        try:
            raw, headers = _http_get_bytes(f"{base_url}/{quoted_sub}")
        except UpstreamError:
            if "." not in Path(sub_rel).name:
                raw, headers = _http_get_bytes(f"{base_url}/{quoted_sub}/")
            else:
                raise
        if sanitize_benign_format_chars or escape_bidi_controls_to_uplus:
            raw = sanitize_benign_format_bytes(raw, escape_bidi_controls=escape_bidi_controls_to_uplus)
        if base_url == PAULGRAHAM_SIMPLY_SOURCE_URL and rel in PAULGRAHAM_SIMPLY_INCLUDE_FILES:
            raw = PAULGRAHAM_RENDER_FOOTER.sub(b"\n", raw)
        scan_untrusted_bytes(rel, raw)
        extracted[rel] = raw

        text = raw.decode("utf-8")
        m_upd = SQLITE_LAST_UPDATED_RE.search(text)
        if m_upd:
            observed_dates.append(f"{m_upd.group(1)}T{m_upd.group(2)}+00:00")
        elif "last-modified" in headers:
            try:
                dt = email.utils.parsedate_to_datetime(headers["last-modified"])
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                observed_dates.append(dt.astimezone(timezone.utc).isoformat())
            except (TypeError, ValueError):
                pass

    pinned_sha = compute_content_pinned_sha1(extracted)
    if HEX_SHA1_RE.fullmatch(ref) and pinned_sha != ref:
        raise UpstreamError(
            f"http_static content drifted from requested pinned_sha (expected {ref}, got {pinned_sha})"
        )

    commit_date = max(observed_dates) if observed_dates else "1970-01-01T00:00:00+00:00"
    return pinned_sha, commit_date, extracted


def fetch_sparse_upstream(
    *,
    source_url: str,
    ref: str,
    sparse_roots: tuple[str, ...],
    exclude_prefixes: tuple[str, ...],
    exclude_extensions: tuple[str, ...] = DEFAULT_EXCLUDE_EXTENSIONS,
    scratch_parent: Path,
    sanitize_benign_format_chars: bool = False,
    escape_bidi_controls_to_uplus: bool = False,
) -> tuple[str, str, dict[str, bytes]]:
    """Fetch sparse roots at `ref` in an isolated temp git repo; return `(sha, commit_date, files)`."""
    git_bin = shutil.which("git")
    if not git_bin:
        raise UpstreamError("`git` binary not found on PATH")

    env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "echo",
        "LC_ALL": "C",
    }

    with tempfile.TemporaryDirectory(prefix="grimoire-upstream-", dir=scratch_parent) as td:
        tmp_repo = Path(td) / "checkout"
        tmp_repo.mkdir(parents=True, exist_ok=True)

        def run_git(*git_args: str) -> str:
            proc = subprocess.run(
                [git_bin, *git_args],
                cwd=tmp_repo,
                env=env,
                capture_output=True,
                text=True,
                timeout=180,
            )
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout).strip()
                raise UpstreamError(f"git {' '.join(git_args)} failed (exit {proc.returncode}): {detail}")
            return proc.stdout.strip()

        for sroot in sparse_roots:
            validate_rel_posix_path(sroot)
            if sroot in RESERVED_UPSTREAM_META_FILES:
                raise UpstreamError(f"sparse root {sroot!r} collides with reserved upstream metadata filename")

        run_git("init", "--quiet")
        run_git("remote", "add", "origin", source_url)
        run_git("fetch", "--quiet", "--filter=blob:none", "--depth", "1", "--no-tags", "origin", ref)

        pinned_sha = run_git("rev-parse", "--verify", "FETCH_HEAD")
        if not HEX_SHA1_RE.fullmatch(pinned_sha):
            raise UpstreamError(f"unexpected upstream HEAD SHA: {pinned_sha!r}")
        commit_date = run_git("show", "-s", "--format=%cI", "FETCH_HEAD")

        tree_roots: list[str] = []
        blob_roots: list[str] = []
        for sroot in sparse_roots:
            try:
                obj_type = run_git("cat-file", "-t", f"FETCH_HEAD:{sroot}")
            except UpstreamError as exc:
                raise UpstreamError(
                    f"sparse root {sroot!r} not found in upstream {source_url}@{pinned_sha}"
                ) from exc
            if obj_type == "tree":
                tree_roots.append(sroot)
            elif obj_type == "blob":
                blob_roots.append(sroot)
            else:
                raise UpstreamError(f"sparse root {sroot!r} has unsupported git object type {obj_type!r}")

        if any("/" in b for b in blob_roots):
            run_git("sparse-checkout", "init", "--no-cone")
            patterns = [f"/{t}/" for t in tree_roots] + [f"/{b}" for b in blob_roots]
            run_git("sparse-checkout", "set", *patterns)
            run_git("checkout", "--quiet", "--detach", "FETCH_HEAD")
        else:
            run_git("sparse-checkout", "init", "--cone")
            if tree_roots:
                run_git("sparse-checkout", "set", *tree_roots)
            run_git("checkout", "--quiet", "--detach", "FETCH_HEAD")
            for broot in blob_roots:
                if not (tmp_repo / broot).exists():
                    run_git("checkout", "--quiet", "FETCH_HEAD", "--", broot)

        extracted: dict[str, bytes] = {}
        for sroot in sparse_roots:
            root_path = tmp_repo / sroot
            if not root_path.exists() and not root_path.is_symlink():
                raise UpstreamError(f"sparse root {sroot!r} not found in upstream {source_url}@{pinned_sha}")
            st_root = root_path.lstat()
            if stat.S_ISLNK(st_root.st_mode):
                raise UpstreamError(f"symlink forbidden in upstream: {sroot}")
            if stat.S_ISREG(st_root.st_mode):
                if matches_excluded_prefix(sroot, exclude_prefixes) or has_excluded_extension(sroot, exclude_extensions):
                    continue
                with open_regular_ro(root_path) as f:
                    raw = f.read()
                if sanitize_benign_format_chars or escape_bidi_controls_to_uplus:
                    raw = sanitize_benign_format_bytes(raw, escape_bidi_controls=escape_bidi_controls_to_uplus)
                scan_untrusted_bytes(sroot, raw)
                extracted[sroot] = raw
                continue
            if not stat.S_ISDIR(st_root.st_mode):
                raise UpstreamError(f"sparse root {sroot!r} must be a regular file or directory")

            for dirpath, dirnames, filenames in os.walk(root_path, topdown=True, followlinks=False):
                dp = Path(dirpath)
                kept_dirs: list[str] = []
                for dn in sorted(dirnames):
                    sub = dp / dn
                    rel_dir = sub.relative_to(tmp_repo).as_posix() + "/"
                    if matches_excluded_prefix(rel_dir, exclude_prefixes):
                        continue
                    if sub.is_symlink():
                        raise UpstreamError(f"symlink directory forbidden in upstream: {rel_dir}")
                    kept_dirs.append(dn)
                dirnames[:] = kept_dirs

                for fn in sorted(filenames):
                    if fn == ".DS_Store":
                        continue
                    fp = dp / fn
                    rel = fp.relative_to(tmp_repo).as_posix()
                    validate_rel_posix_path(rel)
                    if matches_excluded_prefix(rel, exclude_prefixes):
                        continue
                    if has_excluded_extension(rel, exclude_extensions):
                        continue
                    st = fp.lstat()
                    if stat.S_ISLNK(st.st_mode):
                        raise UpstreamError(f"symlink file forbidden in upstream: {rel}")
                    if not stat.S_ISREG(st.st_mode):
                        raise UpstreamError(f"non-regular file forbidden in upstream: {rel}")
                    with open_regular_ro(fp) as f:
                        raw = f.read()
                    if sanitize_benign_format_chars or escape_bidi_controls_to_uplus:
                        raw = sanitize_benign_format_bytes(raw, escape_bidi_controls=escape_bidi_controls_to_uplus)
                    scan_untrusted_bytes(rel, raw)
                    extracted[rel] = raw

        if not extracted:
            raise UpstreamError("upstream sparse fetch matched 0 files after exclusions")
        return pinned_sha, commit_date, extracted


def build_lock_payload(
    *,
    upstream_id: str,
    source_url: str,
    tracked_ref: str,
    pinned_sha: str,
    pinned_commit_date: str,
    sparse_roots: tuple[str, ...],
    exclude_prefixes: tuple[str, ...],
    exclude_extensions: tuple[str, ...] = DEFAULT_EXCLUDE_EXTENSIONS,
    extracted: dict[str, bytes],
    materialized: bool = True,
    transport: str = "git_sparse",
    include_files: tuple[str, ...] = (),
) -> dict[str, Any]:
    files_manifest: dict[str, dict[str, Any]] = {}
    total_bytes = 0
    for rel in sorted(extracted):
        raw = extracted[rel]
        size = len(raw)
        total_bytes += size
        files_manifest[rel] = {
            "bytes": size,
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
    payload: dict[str, Any] = {
        "schema_version": LOCK_SCHEMA_VERSION,
        "upstream_id": upstream_id,
        "source_url": source_url,
        "tracked_ref": tracked_ref,
        "pinned_sha": pinned_sha,
        "pinned_commit_date": pinned_commit_date,
        "sparse_roots": list(sparse_roots),
        "exclude_prefixes": list(exclude_prefixes),
        "exclude_extensions": list(exclude_extensions),
        "unicode_scan": "clean",
        "file_count": len(files_manifest),
        "total_bytes": total_bytes,
        "tree_sha256": compute_tree_sha256(files_manifest),
        "files": files_manifest,
    }
    if transport != "git_sparse":
        payload["transport"] = transport
    if include_files:
        payload["include_files"] = list(include_files)
    if not materialized:
        payload["materialized"] = False
    return payload


def mirror_root(upstream_dir: Path, sparse_root: str, *, allow_file: bool = False) -> Path:
    validate_rel_posix_path(sparse_root)
    if sparse_root in RESERVED_UPSTREAM_META_FILES:
        raise UpstreamError(f"sparse root {sparse_root!r} collides with reserved upstream metadata filename")
    parts = sparse_root.split("/")
    path = upstream_dir
    for idx, part in enumerate(parts):
        path /= part
        if path.is_symlink():
            raise UpstreamError(f"symlink forbidden in upstream mirror: {path}")
        is_last = idx == len(parts) - 1
        if path.exists():
            if is_last and allow_file and path.is_file():
                continue
            if not path.is_dir():
                raise UpstreamError(f"expected regular mirror directory: {path}")
    return path


def prune_upstream_mirror_dirs(upstream_dir: Path, sparse_roots: tuple[str, ...] | list[str]) -> int:
    """Remove materialized sparse root files or directories under `upstream_dir`; return removed file count."""
    roots = [mirror_root(upstream_dir, root, allow_file=True) for root in sparse_roots]
    removed_files = 0
    for root in roots:
        if not root.exists():
            continue
        if root.is_file():
            try:
                root.chmod(0o644)
            except OSError:
                pass
            root.unlink()
            removed_files += 1
        else:
            removed_files += sum(len(filenames) for _, _, filenames in os.walk(root, followlinks=False))
            make_tree_writable_for_replace(root)
            shutil.rmtree(root)
        parent = root.parent
        while parent != upstream_dir and parent.exists() and not parent.is_symlink():
            if any(p.name != ".DS_Store" for p in parent.iterdir()):
                break
            shutil.rmtree(parent)
            parent = parent.parent
    return removed_files


def write_lock_atomically(upstream_dir: Path, lock: dict[str, Any]) -> None:
    lock_path = upstream_dir / "lock.json"
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=upstream_dir, prefix=".lock.json.tmp-", delete=False
    ) as handle:
        tmp_lock = Path(handle.name)
        try:
            handle.write(json.dumps(lock, indent=2, ensure_ascii=False) + "\n")
            handle.close()
            tmp_lock.chmod(0o644)
            tmp_lock.replace(lock_path)
        finally:
            tmp_lock.unlink(missing_ok=True)


def write_mirror_atomically(
    upstream_dir: Path,
    sparse_roots: tuple[str, ...],
    extracted: dict[str, bytes],
    lock: dict[str, Any],
    *,
    materialize: bool = True,
) -> None:
    if upstream_dir.parent.is_symlink() or upstream_dir.is_symlink():
        raise UpstreamError("upstream mirror directories must not be symlinks")
    upstream_dir.mkdir(parents=True, exist_ok=True)
    if not materialize:
        prune_upstream_mirror_dirs(upstream_dir, sparse_roots)
        write_lock_atomically(upstream_dir, lock)
        return

    destinations = [mirror_root(upstream_dir, root, allow_file=True) for root in sparse_roots]
    for sroot, dest_root in zip(sparse_roots, destinations):
        safe_tag = sroot.strip("/.").replace("/", "-") or "root"
        if sroot in extracted:
            staging_file = upstream_dir / f".staging-file-{safe_tag}-{os.getpid()}"
            staging_file.unlink(missing_ok=True)
            try:
                staging_file.write_bytes(extracted[sroot])
                staging_file.chmod(0o444)
                if dest_root.exists():
                    if dest_root.is_dir():
                        make_tree_writable_for_replace(dest_root)
                        shutil.rmtree(dest_root)
                    else:
                        try:
                            dest_root.chmod(0o644)
                        except OSError:
                            pass
                        dest_root.unlink()
                dest_root.parent.mkdir(parents=True, exist_ok=True)
                staging_file.rename(dest_root)
            finally:
                staging_file.unlink(missing_ok=True)
            continue

        staging_root = upstream_dir / f".staging-{safe_tag}-{os.getpid()}"
        if staging_root.exists():
            make_tree_writable_for_replace(staging_root)
            shutil.rmtree(staging_root)
        staging_root.mkdir(parents=True, exist_ok=True)
        try:
            for rel, raw in sorted(extracted.items()):
                if rel.startswith(sroot + "/"):
                    sub_rel = Path(rel).relative_to(sroot)
                    out_file = staging_root / sub_rel
                    out_file.parent.mkdir(parents=True, exist_ok=True)
                    out_file.write_bytes(raw)
                    out_file.chmod(0o444)
            if dest_root.exists():
                if dest_root.is_dir():
                    make_tree_writable_for_replace(dest_root)
                    shutil.rmtree(dest_root)
                else:
                    try:
                        dest_root.chmod(0o644)
                    except OSError:
                        pass
                    dest_root.unlink()
            dest_root.parent.mkdir(parents=True, exist_ok=True)
            staging_root.rename(dest_root)
        finally:
            if staging_root.exists():
                make_tree_writable_for_replace(staging_root)
                shutil.rmtree(staging_root, ignore_errors=True)

    write_lock_atomically(upstream_dir, lock)


def verify_single_upstream(
    repo: Path,
    upstream_id: str,
    *,
    allow_untriaged: bool = False,
    require_ledger: bool = True,
) -> list[str]:
    """Verify read-only hash lock, directory isolation, hygiene, triage coverage, and LEDGER.md parity."""
    issues: list[str] = []
    if not UPSTREAM_ID_RE.fullmatch(upstream_id):
        return [f"upstreams/{upstream_id}: invalid upstream id"]

    skills_dir = repo / "skills"
    forbidden_skill_Leak_names = {upstream_id, "pstack", *UPSTREAM_PRESETS.keys()}
    if any((skills_dir / name).exists() for name in forbidden_skill_Leak_names):
        issues.append("skills/ isolation breach: raw upstream directory found inside skills/")

    upstream_dir = repo / "upstreams" / upstream_id
    if not upstream_dir.exists():
        return [f"upstreams/{upstream_id}: missing upstream directory"]
    if upstream_dir.parent.is_symlink() or upstream_dir.is_symlink() or not upstream_dir.is_dir():
        return [f"upstreams/{upstream_id}: must be a regular directory (not symlink)"]

    lock_path = upstream_dir / "lock.json"
    if not lock_path.exists():
        return [f"upstreams/{upstream_id}/lock.json: missing read-only lockfile"]

    try:
        lock = load_strict_json(lock_path)
    except (UpstreamError, ValueError, OSError) as exc:
        return [f"upstreams/{upstream_id}/lock.json: invalid lockfile ({exc})"]

    required_keys = {
        "schema_version", "upstream_id", "source_url", "tracked_ref", "pinned_sha",
        "pinned_commit_date", "sparse_roots", "exclude_prefixes", "exclude_extensions",
        "unicode_scan", "file_count", "total_bytes", "tree_sha256", "files",
    }
    optional_keys = {"materialized", "transport", "include_files"}
    actual_keys = set(lock.keys())
    missing = sorted(required_keys - actual_keys)
    extra = sorted(actual_keys - (required_keys | optional_keys))
    if missing or extra:
        issues.append(f"upstreams/{upstream_id}/lock.json: schema key mismatch (missing={missing}, extra={extra})")
        return issues

    materialized = lock.get("materialized", True)
    if not isinstance(materialized, bool):
        issues.append(f"upstreams/{upstream_id}/lock.json: materialized must be a boolean")
        return issues

    transport = lock.get("transport", "git_sparse")
    if not isinstance(transport, str) or transport not in ALLOWED_TRANSPORTS:
        issues.append(f"upstreams/{upstream_id}/lock.json: unsupported transport {transport!r}")
        return issues

    include_files = lock.get("include_files", [])
    if not isinstance(include_files, list) or any(not isinstance(f, str) or not f for f in include_files):
        issues.append(f"upstreams/{upstream_id}/lock.json: include_files must be a string list")
        return issues
    if transport in {"gitiles", "http_static"} and not include_files:
        issues.append(f"upstreams/{upstream_id}/lock.json: transport {transport!r} requires non-empty include_files")
        return issues

    if lock["schema_version"] != LOCK_SCHEMA_VERSION or isinstance(lock["schema_version"], bool):
        issues.append(f"upstreams/{upstream_id}/lock.json: unsupported schema_version {lock['schema_version']!r}")
    if lock["upstream_id"] != upstream_id:
        issues.append(f"upstreams/{upstream_id}/lock.json: upstream_id {lock['upstream_id']!r} != {upstream_id!r}")
    if not isinstance(lock["pinned_sha"], str) or not HEX_SHA1_RE.fullmatch(lock["pinned_sha"]):
        issues.append(f"upstreams/{upstream_id}/lock.json: invalid 40-hex pinned_sha {lock['pinned_sha']!r}")
    if not isinstance(lock["tree_sha256"], str) or not HEX_SHA256_RE.fullmatch(lock["tree_sha256"]):
        issues.append(f"upstreams/{upstream_id}/lock.json: invalid 64-hex tree_sha256")
    if lock["unicode_scan"] != "clean":
        issues.append(f"upstreams/{upstream_id}/lock.json: unicode_scan must be 'clean'")

    sparse_roots = lock["sparse_roots"]
    exclude_prefixes = lock["exclude_prefixes"]
    exclude_extensions = lock["exclude_extensions"]
    files_manifest = lock["files"]
    if (not isinstance(sparse_roots, list) or not sparse_roots
            or any(not isinstance(s, str) for s in sparse_roots)):
        issues.append(f"upstreams/{upstream_id}/lock.json: sparse_roots must be a non-empty string list")
        return issues
    if not isinstance(exclude_prefixes, list) or any(not isinstance(e, str) for e in exclude_prefixes):
        issues.append(f"upstreams/{upstream_id}/lock.json: exclude_prefixes must be a string list")
        return issues
    if not isinstance(exclude_extensions, list) or any(not isinstance(e, str) or not e.startswith(".") for e in exclude_extensions):
        issues.append(f"upstreams/{upstream_id}/lock.json: exclude_extensions must be a list of dot-prefixed extensions")
        return issues
    if not isinstance(files_manifest, dict) or not files_manifest:
        issues.append(f"upstreams/{upstream_id}/lock.json: files must be a non-empty object")
        return issues
    if include_files and set(files_manifest.keys()) != set(include_files):
        issues.append(f"upstreams/{upstream_id}/lock.json: files keys must match declared include_files")
        return issues

    calc_total_bytes = 0
    for rel, meta in sorted(files_manifest.items()):
        try:
            validate_rel_posix_path(rel)
        except UpstreamError as exc:
            issues.append(f"upstreams/{upstream_id}/lock.json: {exc}")
            continue
        if not any(rel == sr or rel.startswith(sr + "/") for sr in sparse_roots):
            issues.append(f"upstreams/{upstream_id}/lock.json: {rel} outside declared sparse_roots")
        if matches_excluded_prefix(rel, exclude_prefixes):
            issues.append(f"upstreams/{upstream_id}/lock.json: {rel} matches excluded prefix")
        if has_excluded_extension(rel, exclude_extensions):
            issues.append(f"upstreams/{upstream_id}/lock.json: {rel} matches excluded extension")
        if (not isinstance(meta, dict) or set(meta.keys()) != {"bytes", "sha256"}
                or isinstance(meta.get("bytes"), bool) or not isinstance(meta.get("bytes"), int)
                or meta["bytes"] < 0 or not isinstance(meta.get("sha256"), str)
                or not HEX_SHA256_RE.fullmatch(meta["sha256"])):
            issues.append(f"upstreams/{upstream_id}/lock.json: malformed entry for {rel}")
            continue
        calc_total_bytes += meta["bytes"]

    if issues:
        return issues

    if lock["file_count"] != len(files_manifest):
        issues.append(f"upstreams/{upstream_id}/lock.json: file_count {lock['file_count']} != {len(files_manifest)}")
    if lock["total_bytes"] != calc_total_bytes:
        issues.append(f"upstreams/{upstream_id}/lock.json: total_bytes {lock['total_bytes']} != {calc_total_bytes}")
    expected_tree_sha = compute_tree_sha256(files_manifest)
    if lock["tree_sha256"] != expected_tree_sha:
        issues.append(f"upstreams/{upstream_id}/lock.json: tree_sha256 mismatch (tampered lockfile)")

    try:
        roots = [
            (root, mirror_root(upstream_dir, root, allow_file=(root in files_manifest)))
            for root in sparse_roots
        ]
    except UpstreamError as exc:
        return [*issues, f"upstreams/{upstream_id}: {exc}"]

    if materialized:
        actual_files: dict[str, bytes] = {}
        for sroot, root_dir in roots:
            is_file_root = sroot in files_manifest
            if not root_dir.exists():
                kind_word = "file" if is_file_root else "directory"
                issues.append(f"upstreams/{upstream_id}/{sroot}: missing locked sparse root {kind_word}")
                continue
            try:
                if is_file_root:
                    with open_regular_ro(root_dir) as f:
                        actual_files[sroot] = f.read()
                else:
                    actual_files.update(walk_regular_tree(root_dir, base=upstream_dir))
            except UpstreamError as exc:
                issues.append(f"upstreams/{upstream_id}: {exc}")

        locked_paths = set(files_manifest.keys())
        actual_paths = set(actual_files.keys())

        for missing_rel in sorted(locked_paths - actual_paths):
            issues.append(f"upstreams/{upstream_id}/{missing_rel}: READONLY_LOCK_MISSING (file deleted from mirror)")
        for extra_rel in sorted(actual_paths - locked_paths):
            issues.append(f"upstreams/{upstream_id}/{extra_rel}: READONLY_LOCK_EXTRA (untracked file added to mirror)")

        for common_rel in sorted(locked_paths & actual_paths):
            raw = actual_files[common_rel]
            meta = files_manifest[common_rel]
            actual_sha = hashlib.sha256(raw).hexdigest()
            if len(raw) != meta["bytes"] or actual_sha != meta["sha256"]:
                issues.append(
                    f"upstreams/{upstream_id}/{common_rel}: READONLY_LOCK_TAMPERED "
                    f"(expected sha256={meta['sha256'][:12]}..., got {actual_sha[:12]}...)"
                )
                continue
            try:
                scan_untrusted_bytes(common_rel, raw)
            except UpstreamError as exc:
                issues.append(f"upstreams/{upstream_id}/{exc}")
    else:
        for sroot, root_dir in roots:
            if not root_dir.exists() and not root_dir.is_symlink():
                continue
            if root_dir.is_file() and not root_dir.is_symlink():
                issues.append(
                    f"upstreams/{upstream_id}/{sroot}: READONLY_LOCK_EXTRA (stray file in pruned metadata-only mirror)"
                )
                continue
            try:
                stray_files = walk_regular_tree(root_dir, base=upstream_dir)
            except UpstreamError as exc:
                issues.append(f"upstreams/{upstream_id}: {exc}")
                continue
            if stray_files:
                for extra_rel in sorted(stray_files):
                    issues.append(
                        f"upstreams/{upstream_id}/{extra_rel}: READONLY_LOCK_EXTRA (stray file in pruned metadata-only mirror)"
                    )
            else:
                issues.append(
                    f"upstreams/{upstream_id}/{sroot}: READONLY_LOCK_EXTRA (stray directory in pruned metadata-only mirror)"
                )

    if not allow_untriaged and not issues:
        issues.extend(verify_upstream_mapping(repo, upstream_id, lock, require_ledger=require_ledger))

    return issues


def verify_upstream_mapping(
    repo: Path,
    upstream_id: str,
    lock: dict[str, Any],
    *,
    require_ledger: bool = True,
) -> list[str]:
    """Ensure every discovered upstream instruction unit is triaged and current."""
    issues: list[str] = []
    upstream_dir = repo / "upstreams" / upstream_id
    mapping_path = upstream_dir / "mapping.json"
    if not mapping_path.exists():
        return [f"upstreams/{upstream_id}/mapping.json: missing triage mapping file"]

    try:
        mapping = load_strict_json(mapping_path)
    except (UpstreamError, ValueError, OSError) as exc:
        return [f"upstreams/{upstream_id}/mapping.json: invalid JSON ({exc})"]

    if mapping.get("schema_version") != MAPPING_SCHEMA_VERSION or isinstance(mapping.get("schema_version"), bool):
        issues.append(f"upstreams/{upstream_id}/mapping.json: unsupported schema_version")
    if mapping.get("upstream_id") != upstream_id:
        issues.append(f"upstreams/{upstream_id}/mapping.json: upstream_id mismatch")
    if mapping.get("pinned_sha") != lock["pinned_sha"]:
        issues.append(
            f"upstreams/{upstream_id}/mapping.json: pinned_sha {mapping.get('pinned_sha')!r} "
            f"!= lock.json {lock['pinned_sha']!r} (re-triage required after bump)"
        )

    entries = mapping.get("units")
    if not isinstance(entries, dict):
        return [f"upstreams/{upstream_id}/mapping.json: 'units' must be a JSON object"]

    discovered = discover_trackable_units(lock["files"])

    for uid in sorted(set(discovered) - set(entries)):
        u = discovered[uid]
        issues.append(f"upstreams/{upstream_id}/mapping.json: UNTRIAGED_UPSTREAM_UNIT {uid} ({u.rel_path})")

    for stale_uid in sorted(set(entries) - set(discovered)):
        issues.append(f"upstreams/{upstream_id}/mapping.json: STALE_UPSTREAM_UNIT {stale_uid} (no longer in lock.json)")

    for uid in sorted(set(discovered) & set(entries)):
        u = discovered[uid]
        rec = entries[uid]
        if not isinstance(rec, dict):
            issues.append(f"upstreams/{upstream_id}/mapping.json: {uid} entry must be an object")
            continue
        kind = rec.get("kind")
        if kind not in ALLOWED_UNIT_KINDS or kind != u.kind:
            issues.append(f"upstreams/{upstream_id}/mapping.json: {uid} kind {kind!r} != expected {u.kind!r}")
        if rec.get("upstream_path") != u.rel_path:
            issues.append(f"upstreams/{upstream_id}/mapping.json: {uid} upstream_path mismatch")
        if rec.get("reviewed_sha256") != u.sha256:
            issues.append(
                f"upstreams/{upstream_id}/mapping.json: NEEDS_RE_TRIAGE {uid} "
                f"(upstream file changed since reviewed_sha256)"
            )
        disp = rec.get("disposition")
        if disp not in ALLOWED_DISPOSITIONS:
            issues.append(f"upstreams/{upstream_id}/mapping.json: {uid} invalid disposition {disp!r}")
        prio = rec.get("priority", "none")
        if prio not in ALLOWED_PRIORITIES:
            issues.append(f"upstreams/{upstream_id}/mapping.json: {uid} invalid priority {prio!r}")
        rationale = rec.get("rationale")
        if not isinstance(rationale, str) or not rationale.strip():
            issues.append(f"upstreams/{upstream_id}/mapping.json: {uid} requires non-empty rationale")

        targets = rec.get("grimoire_targets", [])
        if not isinstance(targets, list) or any(not isinstance(t, str) or not t for t in targets):
            issues.append(f"upstreams/{upstream_id}/mapping.json: {uid} grimoire_targets must be a string list")
            continue

        if disp in {"covered_by", "distilled_into", "distill_pending"} and not targets:
            issues.append(f"upstreams/{upstream_id}/mapping.json: {uid} ({disp}) requires >= 1 existing grimoire_targets path")
        for target in targets:
            try:
                validate_rel_posix_path(target)
            except UpstreamError as exc:
                issues.append(f"upstreams/{upstream_id}/mapping.json: {uid} invalid target {target!r} ({exc})")
                continue
            if not (target.startswith("skills/") or target.startswith("specialists/") or target.startswith("tools/") or target.startswith("pi-extensions/")):
                issues.append(f"upstreams/{upstream_id}/mapping.json: {uid} target {target!r} outside canonical Grimoire dirs")
                continue
            if disp in {"covered_by", "distilled_into", "distill_pending", "reference_only"}:
                if not (repo / target).is_file():
                    issues.append(f"upstreams/{upstream_id}/mapping.json: {uid} target file not found: {target}")

        if disp == "planned_new_skill":
            planned = rec.get("planned_targets", [])
            if (not isinstance(planned, list) or not planned
                    or any(not isinstance(p, str) or not p.startswith("skills/") for p in planned)):
                issues.append(f"upstreams/{upstream_id}/mapping.json: {uid} (planned_new_skill) requires planned_targets under skills/")

    if not issues and require_ledger:
        ledger_path = upstream_dir / "LEDGER.md"
        if not ledger_path.exists():
            issues.append(
                f"upstreams/{upstream_id}/LEDGER.md: missing distillation ledger "
                f"(run `python3 tools/sync_upstream.py report --upstream {upstream_id} --output upstreams/{upstream_id}/LEDGER.md`)"
            )
        else:
            try:
                with open_regular_ro(ledger_path) as f:
                    actual_md = f.read().decode("utf-8")
            except (UpstreamError, UnicodeDecodeError, OSError) as exc:
                issues.append(f"upstreams/{upstream_id}/LEDGER.md: invalid ledger file ({exc})")
            else:
                expected_md = render_markdown_report(lock, mapping)
                if actual_md != expected_md:
                    issues.append(
                        f"upstreams/{upstream_id}/LEDGER.md: STALE_UPSTREAM_LEDGER "
                        f"(out of sync with lock.json + mapping.json; regenerate via `sync_upstream.py report`)"
                    )

    return issues


def verify_repo_upstreams(repo: Path, *, require_present: bool = False) -> list[str]:
    """Entry point called by `deploy_local.py check` and `deploy_local.py deploy`."""
    issues: list[str] = []
    skills_dir = repo / "skills"
    if any((skills_dir / name).exists() for name in ("pstack", *UPSTREAM_PRESETS.keys())):
        issues.append("skills/ isolation breach: raw upstream directory found inside skills/")

    upstreams_root = repo / "upstreams"
    if not upstreams_root.exists():
        if require_present:
            issues.append("upstreams/: directory missing (--require-upstreams set)")
        return issues
    if upstreams_root.is_symlink() or not stat.S_ISDIR(upstreams_root.lstat().st_mode):
        return [*issues, "upstreams/: must be a regular directory (not symlink)"]

    subdirs = [
        p for p in sorted(upstreams_root.iterdir())
        if p.name != ".DS_Store" and (p.is_dir() or p.is_symlink())
    ]
    if not subdirs:
        return [*issues, "upstreams/: empty directory (expected >= 1 locked upstream mirror)"]

    for sub in subdirs:
        if sub.is_symlink():
            issues.append(f"upstreams/{sub.name}: symlink forbidden")
            continue
        issues.extend(verify_single_upstream(repo, sub.name))
    return issues


def render_markdown_report(lock: dict[str, Any], mapping: dict[str, Any]) -> str:
    units: dict[str, dict[str, Any]] = mapping["units"]
    by_kind: dict[str, list[tuple[str, dict[str, Any]]]] = {k: [] for k, _ in REPORT_KIND_TITLES}
    by_disp: dict[str, int] = {}
    for uid, rec in sorted(units.items()):
        by_kind.setdefault(rec["kind"], []).append((uid, rec))
        by_disp[rec["disposition"]] = by_disp.get(rec["disposition"], 0) + 1

    lines = [
        f"# Upstream Lock & Distillation Ledger (`{lock['upstream_id']}`)",
        "",
        f"- **Upstream**: `{lock['source_url']}` (`{lock['tracked_ref']}` @ `{lock['pinned_sha']}`, `{lock['pinned_commit_date']}`)",
        f"- **Locked Snapshot**: `{lock['file_count']}` files, `{lock['total_bytes']}` bytes, `tree_sha256={lock['tree_sha256'][:16]}...`",
        f"- **Triaged Units**: `{len(units)}` total ("
        + ", ".join(f"`{k}`={len(v)}" for k, v in by_kind.items() if v)
        + ")",
        "- **Disposition Breakdown**: " + ", ".join(f"`{k}`={v}" for k, v in sorted(by_disp.items())),
        "",
    ]

    section_no = 0
    for kind, title in REPORT_KIND_TITLES:
        rows = by_kind.get(kind, [])
        if not rows:
            continue
        section_no += 1
        lines.extend([
            f"## {section_no}. {title} ({len(rows)})",
            "",
            "| Unit | Disposition | Priority | Grimoire Target(s) | Distillation / Exclusion Rationale |",
            "| --- | --- | :---: | --- | --- |",
        ])
        for uid, rec in rows:
            short_name = uid.split(":", 1)[1]
            t_list = rec.get("grimoire_targets", []) + [f"*(planned)* {p}" for p in rec.get("planned_targets", [])]
            targets_str = ", ".join(f"`{t}`" for t in t_list) if t_list else "—"
            rationale = rec["rationale"].replace("|", "\\|")
            lines.append(
                f"| `{short_name}` | `{rec['disposition']}` | `{rec.get('priority', 'none')}` | {targets_str} | {rationale} |"
            )
        lines.append("")

    return "\n".join(lines)


def resolve_sync_parameters(
    repo: Path,
    args: argparse.Namespace,
) -> tuple[str, str, str, tuple[str, ...], tuple[str, ...], tuple[str, ...], str, tuple[str, ...]]:
    """Resolve `(upstream_id, source_url, ref, sparse_roots, exclude_prefixes, exclude_extensions, transport, include_files)`."""
    raw_url: str | None = getattr(args, "source_url", None)
    parsed_tree = parse_github_tree_url(raw_url) if raw_url else None
    url_clone, url_ref, url_sparse = parsed_tree if parsed_tree else (raw_url, None, None)

    explicit_upstream: str | None = getattr(args, "upstream", None)
    if explicit_upstream:
        upstream_id = explicit_upstream
    elif url_clone:
        upstream_id = infer_upstream_id_from_url(url_clone) or DEFAULT_UPSTREAM_ID
    else:
        upstream_id = DEFAULT_UPSTREAM_ID

    existing_lock: dict[str, Any] = {}
    if not UPSTREAM_ID_RE.fullmatch(upstream_id):
        raise UpstreamError(f"invalid upstream id {upstream_id!r}")
    lock_path = repo / "upstreams" / upstream_id / "lock.json"
    if lock_path.is_file():
        try:
            loaded = load_strict_json(lock_path)
            if loaded.get("upstream_id") == upstream_id:
                existing_lock = loaded
        except (UpstreamError, ValueError, OSError):
            existing_lock = {}

    preset = UPSTREAM_PRESETS.get(upstream_id)

    source_url = (
        url_clone
        or (str(existing_lock["source_url"]) if isinstance(existing_lock.get("source_url"), str) else None)
        or (preset.source_url if preset else DEFAULT_SOURCE_URL)
    )
    ref = (
        getattr(args, "ref", None)
        or url_ref
        or (str(existing_lock["tracked_ref"]) if isinstance(existing_lock.get("tracked_ref"), str) else None)
        or (preset.tracked_ref if preset else DEFAULT_TRACKED_REF)
    )

    cli_sparse = getattr(args, "sparse_root", None) or []
    if cli_sparse:
        sparse_roots = tuple(cli_sparse)
    elif url_sparse:
        sparse_roots = (url_sparse,)
    elif isinstance(existing_lock.get("sparse_roots"), list) and existing_lock["sparse_roots"]:
        sparse_roots = tuple(str(x) for x in existing_lock["sparse_roots"])
    elif preset:
        sparse_roots = preset.sparse_roots
    else:
        sparse_roots = DEFAULT_SPARSE_ROOTS

    cli_ex_pref = getattr(args, "exclude_prefix", None) or []
    if cli_ex_pref:
        exclude_prefixes = tuple(cli_ex_pref)
    elif isinstance(existing_lock.get("exclude_prefixes"), list):
        exclude_prefixes = tuple(str(x) for x in existing_lock["exclude_prefixes"])
    elif preset:
        exclude_prefixes = preset.exclude_prefixes
    else:
        exclude_prefixes = DEFAULT_EXCLUDE_PREFIXES

    cli_ex_ext = getattr(args, "exclude_ext", None) or []
    if cli_ex_ext:
        exclude_extensions = tuple(cli_ex_ext)
    elif isinstance(existing_lock.get("exclude_extensions"), list):
        exclude_extensions = tuple(str(x) for x in existing_lock["exclude_extensions"])
    elif preset:
        exclude_extensions = preset.exclude_extensions
    else:
        exclude_extensions = DEFAULT_EXCLUDE_EXTENSIONS

    cli_transport: str | None = getattr(args, "transport", None)
    if cli_transport:
        transport = cli_transport
    elif isinstance(existing_lock.get("transport"), str):
        transport = str(existing_lock["transport"])
    elif preset:
        transport = preset.transport
    else:
        transport = "git_sparse"
    if transport not in ALLOWED_TRANSPORTS:
        raise UpstreamError(f"unsupported transport {transport!r}")

    cli_include = getattr(args, "include_file", None) or []
    if cli_include:
        include_files = tuple(cli_include)
    elif isinstance(existing_lock.get("include_files"), list) and existing_lock["include_files"]:
        include_files = tuple(str(x) for x in existing_lock["include_files"])
    elif preset:
        include_files = preset.include_files
    else:
        include_files = ()

    return (
        upstream_id,
        source_url,
        ref,
        sparse_roots,
        exclude_prefixes,
        exclude_extensions,
        transport,
        include_files,
    )


def cmd_sync(args: argparse.Namespace) -> int:
    repo = discover_repo_root(args.repo)
    try:
        (
            upstream_id,
            source_url,
            tracked_ref,
            sparse_roots,
            exclude_prefixes,
            exclude_extensions,
            transport,
            include_files,
        ) = resolve_sync_parameters(repo, args)
        fetch_ref = tracked_ref
        if getattr(args, "pinned", False):
            lock_path = repo / "upstreams" / upstream_id / "lock.json"
            if not lock_path.is_file():
                raise UpstreamError(f"upstreams/{upstream_id}/lock.json: --pinned requires an existing lock.json")
            existing_lock = load_strict_json(lock_path)
            locked_sha = existing_lock.get("pinned_sha")
            if not isinstance(locked_sha, str) or not HEX_SHA1_RE.fullmatch(locked_sha):
                raise UpstreamError(f"upstreams/{upstream_id}/lock.json: --pinned requires a valid pinned_sha")
            fetch_ref = locked_sha
    except (UpstreamError, ValueError, OSError) as exc:
        print(f"UPSTREAM_SYNC: FAIL ({exc})")
        return 1

    materialize = not getattr(args, "metadata_only", False)

    preset_obj = UPSTREAM_PRESETS.get(upstream_id)
    sanitize_fmt = bool(preset_obj and preset_obj.sanitize_benign_format_chars)
    escape_bidi = bool(preset_obj and preset_obj.escape_bidi_controls_to_uplus)

    try:
        if transport == "git_sparse":
            scratch_parent = scratch_parent_outside(repo)
            pinned_sha, commit_date, extracted = fetch_sparse_upstream(
                source_url=source_url,
                ref=fetch_ref,
                sparse_roots=sparse_roots,
                exclude_prefixes=exclude_prefixes,
                exclude_extensions=exclude_extensions,
                scratch_parent=scratch_parent,
                sanitize_benign_format_chars=sanitize_fmt,
                escape_bidi_controls_to_uplus=escape_bidi,
            )
        elif transport == "gitiles":
            pinned_sha, commit_date, extracted = fetch_gitiles_upstream(
                source_url=source_url,
                ref=fetch_ref,
                sparse_roots=sparse_roots,
                exclude_prefixes=exclude_prefixes,
                exclude_extensions=exclude_extensions,
                include_files=include_files,
            )
        elif transport == "http_static":
            pinned_sha, commit_date, extracted = fetch_http_static_upstream(
                source_url=source_url,
                ref=fetch_ref,
                sparse_roots=sparse_roots,
                exclude_prefixes=exclude_prefixes,
                exclude_extensions=exclude_extensions,
                include_files=include_files,
                sanitize_benign_format_chars=sanitize_fmt,
                escape_bidi_controls_to_uplus=escape_bidi,
            )
        else:
            raise UpstreamError(f"unsupported transport {transport!r}")

        lock = build_lock_payload(
            upstream_id=upstream_id,
            source_url=source_url,
            tracked_ref=tracked_ref,
            pinned_sha=pinned_sha,
            pinned_commit_date=commit_date,
            sparse_roots=sparse_roots,
            exclude_prefixes=exclude_prefixes,
            exclude_extensions=exclude_extensions,
            extracted=extracted,
            materialized=materialize,
            transport=transport,
            include_files=include_files,
        )
    except UpstreamError as exc:
        print(f"UPSTREAM_SYNC: FAIL ({exc})")
        return 1

    units = discover_trackable_units(lock["files"])
    upstream_dir = repo / "upstreams" / upstream_id

    if args.dry_run:
        print(
            f"UPSTREAM_SYNC (dry-run): {upstream_id}@{pinned_sha[:12]} "
            f"(files={lock['file_count']}, bytes={lock['total_bytes']}, units={len(units)}, materialized={materialize})"
        )
        return 0

    try:
        write_mirror_atomically(upstream_dir, sparse_roots, extracted, lock, materialize=materialize)
    except (OSError, UpstreamError) as exc:
        print(f"UPSTREAM_SYNC: FAIL writing mirror ({exc})")
        return 1

    issues = verify_single_upstream(repo, upstream_id, allow_untriaged=args.allow_untriaged)
    mode_label = "MIRRORED" if materialize else "LOCKED_METADATA_ONLY"
    print(
        f"UPSTREAM_SYNC: {mode_label} {upstream_id}@{pinned_sha[:12]} "
        f"(files={lock['file_count']}, bytes={lock['total_bytes']}, units={len(units)})"
    )
    if issues:
        print(f"UPSTREAM_VERIFY: FAIL ({len(issues)} triage/lock issue(s)):")
        for item in issues:
            print(f"  - {item}")
        return 1

    print("UPSTREAM_VERIFY: PASS")
    return 0


def cmd_prune_mirror(args: argparse.Namespace) -> int:
    repo = discover_repo_root(args.repo)
    upstreams_root = repo / "upstreams"
    if args.upstream:
        target_ids = [args.upstream]
    else:
        if not upstreams_root.is_dir():
            print("UPSTREAM_PRUNE: FAIL (upstreams/ directory missing)")
            return 1
        target_ids = [
            p.name for p in sorted(upstreams_root.iterdir())
            if p.name != ".DS_Store" and p.is_dir() and not p.is_symlink()
        ]
    if not target_ids:
        print("UPSTREAM_PRUNE: FAIL (no upstream directories found)")
        return 1

    for uid in target_ids:
        issues = verify_single_upstream(repo, uid, allow_untriaged=args.allow_untriaged)
        if issues:
            print(f"UPSTREAM_PRUNE: FAIL (pre-prune verification failed for {uid}):")
            for item in issues:
                print(f"  - {item}")
            return 1

    total_removed = 0
    for uid in target_ids:
        up_dir = upstreams_root / uid
        lock = load_strict_json(up_dir / "lock.json")
        if args.dry_run:
            print(f"UPSTREAM_PRUNE (dry-run): {uid} (sparse_roots={lock['sparse_roots']})")
            continue
        try:
            removed = prune_upstream_mirror_dirs(up_dir, lock["sparse_roots"])
            lock["materialized"] = False
            write_lock_atomically(up_dir, lock)
        except (OSError, UpstreamError) as exc:
            print(f"UPSTREAM_PRUNE: FAIL ({uid}: {exc})")
            return 1
        total_removed += removed
        post_issues = verify_single_upstream(repo, uid, allow_untriaged=args.allow_untriaged)
        if post_issues:
            print(f"UPSTREAM_PRUNE: FAIL (post-prune verification failed for {uid}):")
            for item in post_issues:
                print(f"  - {item}")
            return 1
        print(f"UPSTREAM_PRUNE: PRUNED {uid} (removed_files={removed})")

    if not args.dry_run:
        print(f"UPSTREAM_PRUNE: PASS (total_removed_files={total_removed})")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    repo = discover_repo_root(args.repo)
    if args.upstream:
        issues = verify_single_upstream(repo, args.upstream, allow_untriaged=args.allow_untriaged)
    else:
        issues = verify_repo_upstreams(repo, require_present=True)
    if issues:
        print(f"UPSTREAM_VERIFY: FAIL ({len(issues)} issue(s)):")
        for item in issues:
            print(f"  - {item}")
        return 1
    print("UPSTREAM_VERIFY: PASS (0 issues)")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    repo = discover_repo_root(args.repo)
    upstream_id = args.upstream or DEFAULT_UPSTREAM_ID
    issues = verify_single_upstream(repo, upstream_id, allow_untriaged=False, require_ledger=False)
    if issues:
        print(f"UPSTREAM_REPORT: FAIL (verify failed with {len(issues)} issue(s)):")
        for item in issues:
            print(f"  - {item}")
        return 1
    upstream_dir = repo / "upstreams" / upstream_id
    lock = load_strict_json(upstream_dir / "lock.json")
    mapping = load_strict_json(upstream_dir / "mapping.json")
    md = render_markdown_report(lock, mapping)
    if args.output:
        out_p = Path(args.output).expanduser().resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(md, encoding="utf-8")
        print(f"Wrote upstream report: {out_p}")
    else:
        print(md)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Fail-closed read-only upstream sparse mirror & triage lock.")
    p.add_argument("--bump", action="store_true", help="Shortcut for `sync` pulling the latest tracked upstream ref.")
    p.add_argument("--repo", default=None, help="Grimoire repository root (default: auto-detected).")
    p.add_argument("--upstream", default=None, help=f"Upstream identifier (default: {DEFAULT_UPSTREAM_ID}).")
    p.add_argument("--source-url", default=None, help="Upstream git/Gitiles/HTTP URL, GitHub /tree/<ref>/<path> URL, or local repo path.")
    p.add_argument("--ref", default=None, help="Branch, tag, or 40-hex commit/manifest SHA to fetch.")
    p.add_argument("--transport", choices=sorted(ALLOWED_TRANSPORTS), default=None, help="Override upstream transport.")
    p.add_argument("--include-file", action="append", default=[], help="Explicit relative file path to fetch (for gitiles/http_static).")
    p.add_argument("--metadata-only", action="store_true", help="Write lock.json without keeping raw upstream mirror files on disk.")
    p.add_argument("--pinned", action="store_true", help="Re-materialize the exact pinned_sha from existing lock.json.")
    p.add_argument("--allow-untriaged", action="store_true", help="Allow missing/drifted mapping.json during initial bump.")
    p.add_argument("--dry-run", action="store_true", help="Fetch and scan in scratch space without writing upstreams/.")

    sub = sub_parsers = p.add_subparsers(dest="cmd", required=False)

    ps = sub_parsers.add_parser("sync", help="Fetch sparse upstream snapshot, scan untrusted text, and write lock.json.")
    ps.add_argument("--repo", default=None, help="Grimoire repository root.")
    ps.add_argument("--upstream", default=None)
    ps.add_argument("--source-url", default=None)
    ps.add_argument("--ref", default=None)
    ps.add_argument("--transport", choices=sorted(ALLOWED_TRANSPORTS), default=None)
    ps.add_argument("--include-file", action="append", default=[])
    ps.add_argument("--sparse-root", action="append", default=[])
    ps.add_argument("--exclude-prefix", action="append", default=[])
    ps.add_argument("--exclude-ext", action="append", default=[])
    ps.add_argument("--metadata-only", action="store_true", help="Write lock.json without keeping raw upstream mirror files on disk.")
    ps.add_argument("--pinned", action="store_true", help="Fetch and materialize the exact pinned_sha recorded in lock.json.")
    ps.add_argument("--allow-untriaged", action="store_true")
    ps.add_argument("--dry-run", action="store_true")
    ps.set_defaults(func=cmd_sync)

    pp = sub_parsers.add_parser("prune-mirror", help="Delete materialized raw mirror directories while preserving cryptographic lock.json + mapping.json.")
    pp.add_argument("--repo", default=None, help="Grimoire repository root.")
    pp.add_argument("--upstream", default=None, help="Specific upstream id (default: all under upstreams/).")
    pp.add_argument("--allow-untriaged", action="store_true")
    pp.add_argument("--dry-run", action="store_true")
    pp.set_defaults(func=cmd_prune_mirror)

    pv = sub.add_parser("verify", help="Verify read-only hash lock, untrusted-text hygiene, and triage mapping.")
    pv.add_argument("--repo", default=None, help="Grimoire repository root.")
    pv.add_argument("--upstream", default=None, help="Specific upstream id (default: all under upstreams/).")
    pv.add_argument("--allow-untriaged", action="store_true")
    pv.set_defaults(func=cmd_verify)

    pr = sub.add_parser("report", help="Render Markdown triage & distillation ledger from lock.json + mapping.json.")
    pr.add_argument("--repo", default=None, help="Grimoire repository root.")
    pr.add_argument("--upstream", default=DEFAULT_UPSTREAM_ID)
    pr.add_argument("--output", default=None, help="Optional output Markdown file path.")
    pr.set_defaults(func=cmd_report)

    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.cmd is None:
        if args.bump:
            args.sparse_root = []
            args.exclude_prefix = []
            args.exclude_ext = []
            return cmd_sync(args)
        parser.print_help()
        return 2
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
