#!/usr/bin/env python3
"""Paired positive/negative offline tests for declarative skill lint assets in skills/*/assets/."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = REPO_ROOT / "skills"

AST_GREP_BIN = shutil.which("ast-grep")
RUFF_BIN = shutil.which("ruff")


def _run_ast_grep(rule_path: Path, target_dir: Path) -> list[dict]:
    assert AST_GREP_BIN is not None
    proc = subprocess.run(
        [AST_GREP_BIN, "scan", "--rule", str(rule_path), "--json=compact", str(target_dir)],
        capture_output=True,
        text=True,
    )
    if proc.returncode not in (0, 1):
        raise AssertionError(
            f"ast-grep failed on {rule_path} (rc={proc.returncode}):\n{proc.stderr}\n{proc.stdout}"
        )
    out = proc.stdout.strip()
    if not out:
        return []
    return json.loads(out)


class DeclarativeSkillLintAssetsTests(unittest.TestCase):
    def test_all_new_sg_rules_exist_and_are_plain_text_utf8(self) -> None:
        expected = [
            SKILLS_DIR / "cpp-craft" / "assets" / "sg-rules.yml",
            SKILLS_DIR / "swift-craft" / "assets" / "sg-rules.yml",
            SKILLS_DIR / "typescript-craft" / "assets" / "sg-rules.yml",
            SKILLS_DIR / "filesystem-and-vfs-craft" / "assets" / "sg-rules.yml",
            SKILLS_DIR / "media-and-color-pipeline" / "assets" / "sg-rules.yml",
            SKILLS_DIR / "implementation-craft" / "assets" / "sg-rules.yml",
        ]
        for path in expected:
            self.assertTrue(path.is_file(), f"Missing asset: {path}")
            text = path.read_text(encoding="utf-8")
            self.assertIn("id:", text)
            self.assertIn("language:", text)
            self.assertIn("rule:", text)

    def test_skill_md_invocation_commands_are_complete_and_disclose_warning_exit_zero(self) -> None:
        sg_skills = (
            "cpp-craft",
            "swift-craft",
            "typescript-craft",
            "filesystem-and-vfs-craft",
            "media-and-color-pipeline",
            "implementation-craft",
        )
        for sid in sg_skills:
            text = (SKILLS_DIR / sid / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn(
                f"`ast-grep scan --rule skills/{sid}/assets/sg-rules.yml <target>`",
                text,
                msg=f"{sid}/SKILL.md must contain a complete copy-pasteable ast-grep command span",
            )
            self.assertIn("[assets/sg-rules.yml](assets/sg-rules.yml)", text)
            self.assertIn("exit `0`", text, msg=f"{sid}/SKILL.md must disclose warning hits exit 0")
            self.assertNotIn("`ast-grep scan --rule`", text)

        py_text = (SKILLS_DIR / "python-craft" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("`ruff check --config skills/python-craft/assets/ruff-craft.toml <target>`", py_text)
        self.assertIn("[assets/ruff-craft.toml](assets/ruff-craft.toml)", py_text)
        self.assertNotIn("`ruff check --config`", py_text)

    @unittest.skipIf(AST_GREP_BIN is None, "ast-grep CLI not on PATH")
    def test_cpp_header_using_namespace_positive_negative_and_hxx_fallback(self) -> None:
        rule = SKILLS_DIR / "cpp-craft" / "assets" / "sg-rules.yml"
        # Ensure rule does not falsely advertise unsupported auto-scanned `.hxx` glob.
        self.assertNotIn("*.hxx", rule.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "bad.hpp").write_text("using namespace std;\nusing namespace foo::bar;\n", encoding="utf-8")
            (root / "bad.hh").write_text("using namespace detail;\n", encoding="utf-8")
            (root / "bad.h").write_text("using namespace mylib;\n", encoding="utf-8")
            (root / "ok.h").write_text("using std::string;\nint foo(int x);\n", encoding="utf-8")
            (root / "ok.hpp").write_text(
                "using std::string;\nnamespace fs = std::filesystem;\n", encoding="utf-8"
            )
            (root / "ok.cpp").write_text("using namespace std;\n", encoding="utf-8")

            matches = _run_ast_grep(rule, root)
            matched_files = sorted(Path(m["file"]).name for m in matches)
            self.assertEqual(matched_files, ["bad.h", "bad.hh", "bad.hpp", "bad.hpp"])
            self.assertTrue(
                all(
                    m["ruleId"] in ("cpp-no-header-using-namespace", "cpp-no-c-header-using-namespace")
                    for m in matches
                )
            )

            # Paired `.hxx` documented `--lang cpp --stdin` fallback: violation matches, valid passes.
            assert AST_GREP_BIN is not None
            r_bad_hxx = subprocess.run(
                [AST_GREP_BIN, "run", "--lang", "cpp", "-p", "using namespace $NS;", "--stdin", "--json=compact"],
                input="using namespace std;\n",
                capture_output=True,
                text=True,
            )
            self.assertEqual(r_bad_hxx.returncode, 0, msg=r_bad_hxx.stderr)
            self.assertEqual(len(json.loads(r_bad_hxx.stdout)), 1)

            r_ok_hxx = subprocess.run(
                [AST_GREP_BIN, "run", "--lang", "cpp", "-p", "using namespace $NS;", "--stdin", "--json=compact"],
                input="using std::string;\nnamespace fs = std::filesystem;\n",
                capture_output=True,
                text=True,
            )
            self.assertEqual(json.loads(r_ok_hxx.stdout or "[]"), [])

    @unittest.skipIf(AST_GREP_BIN is None, "ast-grep CLI not on PATH")
    def test_swift_craft_rules_positive_and_negative(self) -> None:
        rule = SKILLS_DIR / "swift-craft" / "assets" / "sg-rules.yml"
        self.assertIn("Type-review hint", rule.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "bad.swift").write_text(
                "final class Box: @unchecked Sendable {\n"
                "    nonisolated(unsafe) var x = 0\n"
                "}\n"
                "extension Other: @unchecked Sendable {}\n"
                "nonisolated(unsafe) var globalCount = 0\n"
                "let r = NSRange(location: 0, length: raw.count)\n",
                encoding="utf-8",
            )
            (root / "ok.swift").write_text(
                "struct SafeBox: Sendable {\n"
                "    let x = 0\n"
                "    nonisolated func f() {}\n"
                "}\n"
                "let r1 = NSRange(location: 0, length: raw.utf16.count)\n",
                encoding="utf-8",
            )

            matches = _run_ast_grep(rule, root)
            self.assertTrue(all(Path(m["file"]).name == "bad.swift" for m in matches))
            ids = sorted(m["ruleId"] for m in matches)
            self.assertEqual(
                ids,
                [
                    "swift-no-nonisolated-unsafe",
                    "swift-no-nonisolated-unsafe",
                    "swift-no-nsrange-string-count",
                    "swift-no-unchecked-sendable",
                    "swift-no-unchecked-sendable",
                ],
            )

    @unittest.skipIf(AST_GREP_BIN is None, "ast-grep CLI not on PATH")
    def test_typescript_and_tsx_craft_rules_positive_and_negative(self) -> None:
        rule = SKILLS_DIR / "typescript-craft" / "assets" / "sg-rules.yml"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bad_common = (
                "type Ev = { id: string };\n"
                "const e = JSON.parse(raw) as Ev;\n"
                "function isEvBool(x: unknown): x is Ev { return Boolean(x); }\n"
                "function isEvNullOnly(x: unknown): x is Ev { return x !== null; }\n"
                "function isEvJsonParse(x: unknown): x is Ev { return Boolean(JSON.parse(String(x))); }\n"
                "function merge(dst: Record<string, unknown>, src: Record<string, unknown>, field: string) {\n"
                "  for (const k in src) { dst[k] = src[k]; }\n"
                "  for (const k in src) dst[k] = src[k];\n"
                "  for (const k in { ...src }) dst[k] = src[k];\n"
                "  for (const k in { [field]: 0 }) dst[k] = 0;\n"
                "}\n"
                "const n = parseInt(raw);\n"
            )
            ok_common = (
                "type Ev = { id: string };\n"
                "const u = JSON.parse(raw) as unknown;\n"
                "const c = { ok: true } as const;\n"
                "const s = { id: '1' } satisfies Ev;\n"
                "function isEvShape(x: unknown): x is Ev {\n"
                "  return typeof x === 'object' && x !== null && Object.hasOwn(x, 'id');\n"
                "}\n"
                "function isEvSchema(x: unknown): x is Ev {\n"
                "  return EvSchema.safeParse(x).success;\n"
                "}\n"
                "function isNum(x: unknown): x is number {\n"
                "  return Number.isFinite(x);\n"
                "}\n"
                "function loopOf(values: number[]) {\n"
                "  for (const i of [0, 1]) { values[i] = 10; }\n"
                "}\n"
                "function loopKnownLiteral(dst: Record<string, number>) {\n"
                "  for (const k in { a: 1, b: 2 }) dst[k] = 0;\n"
                "}\n"
                "function safeCopy(dst: Map<string, unknown>, src: Record<string, unknown>) {\n"
                "  for (const k in src) {\n"
                "    if (Object.hasOwn(src, k) && k !== '__proto__') { dst.set(k, src[k]); }\n"
                "  }\n"
                "}\n"
                "const n = parseInt(raw, 10);\n"
            )
            for ext in ("ts", "mts", "cts"):
                (root / f"bad.{ext}").write_text(bad_common, encoding="utf-8")
                (root / f"ok.{ext}").write_text(ok_common, encoding="utf-8")
            (root / "bad.tsx").write_text(
                bad_common + "export const BadView = () => <div>{e.id}{n}</div>;\n",
                encoding="utf-8",
            )
            (root / "ok.tsx").write_text(
                ok_common + "export const OkView = () => <span>{String(u)}{n}</span>;\n",
                encoding="utf-8",
            )

            matches = _run_ast_grep(rule, root)
            self.assertTrue(
                all(Path(m["file"]).name.startswith("bad.") for m in matches),
                msg=f"Unexpected false positive matches: {[(Path(m['file']).name, m['ruleId'], m['text']) for m in matches]}",
            )
            by_file: dict[str, list[str]] = {}
            for m in matches:
                by_file.setdefault(Path(m["file"]).name, []).append(m["ruleId"])

            expected_ts = sorted([
                "ts-no-json-parse-as-type",
                "ts-no-unchecked-type-predicate",
                "ts-no-unchecked-type-predicate",
                "ts-no-unchecked-type-predicate",
                "ts-no-for-in-dynamic-assign",
                "ts-no-for-in-dynamic-assign",
                "ts-no-for-in-dynamic-assign",
                "ts-no-for-in-dynamic-assign",
                "ts-no-parseint-missing-radix",
            ])
            for ext in ("ts", "mts", "cts"):
                self.assertEqual(sorted(by_file.get(f"bad.{ext}", [])), expected_ts, msg=f"bad.{ext}")
            self.assertEqual(
                sorted(by_file.get("bad.tsx", [])),
                [rid.replace("ts-", "tsx-", 1) for rid in expected_ts],
            )

            # R4 focused top-level vs nested dynamic object-literal matrix across .ts/.mts/.cts/.tsx
            with tempfile.TemporaryDirectory() as td_lit:
                lit_root = Path(td_lit)
                clean_literals = {
                    "fixed": "{ a: 1, b: 2 }",
                    "nested_spread": "{ a: { ...src }, b: 2 }",
                    "nested_comp": "{ a: { [field]: 0 }, b: 2 }",
                    "shorthand": "{ a }",
                    "static_method": "{ m() { return { ...src }; } }",
                    "static_getter": "{ get g() { return { [field]: 0 }; } }",
                }
                warn_literals = {
                    "top_spread": "{ ...src }",
                    "top_comp": "{ [field]: 0 }",
                    "mixed_spread": "{ a: 1, ...src }",
                    "mixed_comp": "{ a: 1, [field]: 0 }",
                    "comp_method": "{ [field]() {} }",
                    "comp_getter": "{ get [field]() { return 1; } }",
                }
                for ext in ("ts", "mts", "cts", "tsx"):
                    for label, lit in clean_literals.items():
                        (lit_root / f"ok_{label}.{ext}").write_text(
                            f"function f(dst: any, src: any, field: string, a: number) {{ for (const k in {lit}) dst[k] = 0; }}\n",
                            encoding="utf-8",
                        )
                    for label, lit in warn_literals.items():
                        (lit_root / f"bad_{label}.{ext}").write_text(
                            f"function f(dst: any, src: any, field: string) {{ for (const k in {lit}) dst[k] = 0; }}\n",
                            encoding="utf-8",
                        )

                lit_matches = _run_ast_grep(rule, lit_root)
                lit_by_file: dict[str, list[str]] = {}
                for m in lit_matches:
                    lit_by_file.setdefault(Path(m["file"]).name, []).append(m["ruleId"])

                for ext in ("ts", "mts", "cts", "tsx"):
                    expected_rid = "tsx-no-for-in-dynamic-assign" if ext == "tsx" else "ts-no-for-in-dynamic-assign"
                    for label in clean_literals:
                        fname = f"ok_{label}.{ext}"
                        self.assertEqual(lit_by_file.get(fname, []), [], msg=f"False positive on {fname}")
                    for label in warn_literals:
                        fname = f"bad_{label}.{ext}"
                        self.assertEqual(lit_by_file.get(fname, []), [expected_rid], msg=f"Missed {fname}")

    @unittest.skipIf(AST_GREP_BIN is None, "ast-grep CLI not on PATH")
    def test_filesystem_and_vfs_rules_positive_and_negative(self) -> None:
        rule = SKILLS_DIR / "filesystem-and-vfs-craft" / "assets" / "sg-rules.yml"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "bad.c").write_text(
                "int f(const char *p, int dfd, struct flock *fl) {\n"
                "  int fd = open(p, O_RDWR | O_CREAT, 0600);\n"
                "  int fd2 = openat(dfd, p, O_RDONLY);\n"
                "  fcntl(fd, F_SETLK, fl);\n"
                "  fcntl(fd2, F_SETLKW, fl);\n"
                "  return fd;\n"
                "}\n",
                encoding="utf-8",
            )
            (root / "ok.c").write_text(
                "int f(const char *p, int dfd, struct flock *fl) {\n"
                "  int fd = open(p, O_RDWR | O_CREAT | O_CLOEXEC, 0600);\n"
                "  int fd2 = openat(dfd, p, O_RDONLY | O_CLOEXEC);\n"
                "  fcntl(fd, F_OFD_SETLK, fl);\n"
                "  flock(fd2, LOCK_EX);\n"
                "  return fd;\n"
                "}\n",
                encoding="utf-8",
            )
            (root / "bad.py").write_text("import fcntl\nfcntl.lockf(fd, fcntl.LOCK_EX)\n", encoding="utf-8")
            (root / "ok.py").write_text("import fcntl\nfcntl.flock(fd, fcntl.LOCK_EX)\n", encoding="utf-8")

            matches = _run_ast_grep(rule, root)
            self.assertTrue(all(Path(m["file"]).name.startswith("bad.") for m in matches))
            ids = sorted(m["ruleId"] for m in matches)
            self.assertEqual(
                ids,
                [
                    "vfs-c-open-missing-cloexec",
                    "vfs-c-open-missing-cloexec",
                    "vfs-no-posix-fcntl-setlk",
                    "vfs-no-posix-fcntl-setlk",
                    "vfs-no-python-fcntl-lockf",
                ],
            )

    @unittest.skipIf(AST_GREP_BIN is None, "ast-grep CLI not on PATH")
    def test_media_ffmpeg_eagain_rule_positive_and_negative_controls(self) -> None:
        rule = SKILLS_DIR / "media-and-color-pipeline" / "assets" / "sg-rules.yml"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Positive violations: premature av_packet_unref on avcodec_send_packet EAGAIN without preceding same-send retry
            (root / "bad1_imm.c").write_text(
                "void d(AVCodecContext *c, AVPacket *pkt) {\n"
                "  int r = avcodec_send_packet(c, pkt);\n"
                "  if (r == AVERROR(EAGAIN)) { av_packet_unref(pkt); return; }\n"
                "}\n",
                encoding="utf-8",
            )
            (root / "bad2_inline.c").write_text(
                "void d(AVCodecContext *c, AVPacket *pkt) {\n"
                "  if (AVERROR(EAGAIN) == avcodec_send_packet(c, pkt)) { av_packet_unref(pkt); }\n"
                "}\n",
                encoding="utf-8",
            )
            (root / "bad3_single.c").write_text(
                "void d(AVCodecContext *c, AVPacket *pkt) {\n"
                "  int r;\n"
                "  r = avcodec_send_packet(c, pkt);\n"
                "  if (r == AVERROR(EAGAIN)) av_packet_unref(pkt);\n"
                "}\n",
                encoding="utf-8",
            )
            (root / "bad4_inline_single.c").write_text(
                "void d(AVCodecContext *c, AVPacket *pkt) {\n"
                "  if (avcodec_send_packet(c, pkt) == AVERROR(EAGAIN)) av_packet_unref(pkt);\n"
                "}\n",
                encoding="utf-8",
            )
            (root / "bad5_unref_before_retry_var.c").write_text(
                "void d(AVCodecContext *c, AVPacket *p) {\n"
                "  int r = avcodec_send_packet(c, p);\n"
                "  if (r == AVERROR(EAGAIN)) { av_packet_unref(p); drain(c); avcodec_send_packet(c, p); }\n"
                "}\n",
                encoding="utf-8",
            )
            (root / "bad6_unref_before_retry_inline.c").write_text(
                "void d(AVCodecContext *c, AVPacket *p) {\n"
                "  if (avcodec_send_packet(c, p) == AVERROR(EAGAIN)) { av_packet_unref(p); drain(c); avcodec_send_packet(c, p); }\n"
                "}\n",
                encoding="utf-8",
            )
            (root / "bad7_other_send_var.c").write_text(
                "void d(AVCodecContext *c, AVCodecContext *other_ctx, AVPacket *p, AVPacket *q) {\n"
                "  int r = avcodec_send_packet(c, p);\n"
                "  if (r == AVERROR(EAGAIN)) { avcodec_send_packet(other_ctx, q); av_packet_unref(p); }\n"
                "}\n",
                encoding="utf-8",
            )
            (root / "bad8_other_send_inline.c").write_text(
                "void d(AVCodecContext *c, AVCodecContext *other_ctx, AVPacket *p, AVPacket *q) {\n"
                "  if (avcodec_send_packet(c, p) == AVERROR(EAGAIN)) { avcodec_send_packet(other_ctx, q); av_packet_unref(p); }\n"
                "}\n",
                encoding="utf-8",
            )
            # Negative controls: valid same-send retries, receive_frame EAGAIN, reassigned var, other packet, else, !=
            (root / "ok_retry_if.c").write_text(
                "void d(AVCodecContext *c, AVPacket *pkt) {\n"
                "  int ret = avcodec_send_packet(c, pkt);\n"
                "  if (ret == AVERROR(EAGAIN)) {\n"
                "    drain(c);\n"
                "    ret = avcodec_send_packet(c, pkt);\n"
                "    if (!ret) av_packet_unref(pkt);\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            (root / "ok_retry_inline_if.c").write_text(
                "void d(AVCodecContext *c, AVPacket *pkt) {\n"
                "  if (avcodec_send_packet(c, pkt) == AVERROR(EAGAIN)) {\n"
                "    drain(c);\n"
                "    int ret = avcodec_send_packet(c, pkt);\n"
                "    if (!ret) av_packet_unref(pkt);\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            (root / "ok_retry_seq.c").write_text(
                "void d(AVCodecContext *c, AVPacket *pkt) {\n"
                "  int ret = avcodec_send_packet(c, pkt);\n"
                "  if (ret == AVERROR(EAGAIN)) { drain(c); avcodec_send_packet(c, pkt); av_packet_unref(pkt); }\n"
                "}\n",
                encoding="utf-8",
            )
            (root / "ok_retry_cond.c").write_text(
                "void d(AVCodecContext *c, AVPacket *pkt) {\n"
                "  int ret = avcodec_send_packet(c, pkt);\n"
                "  if (ret == AVERROR(EAGAIN)) { drain(c); if (avcodec_send_packet(c, pkt) == 0) av_packet_unref(pkt); }\n"
                "}\n",
                encoding="utf-8",
            )
            (root / "ok_recv_eagain.c").write_text(
                "void d(AVCodecContext *c, AVPacket *pkt, AVFrame *f) {\n"
                "  int r = avcodec_send_packet(c, pkt);\n"
                "  if (r == 0) {\n"
                "    int rr = avcodec_receive_frame(c, f);\n"
                "    if (rr == AVERROR(EAGAIN)) { av_packet_unref(pkt); }\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            (root / "ok_reassigned_recv.c").write_text(
                "void d(AVCodecContext *c, AVPacket *pkt, AVFrame *f) {\n"
                "  int r = avcodec_send_packet(c, pkt);\n"
                "  r = avcodec_receive_frame(c, f);\n"
                "  if (r == AVERROR(EAGAIN)) { av_packet_unref(pkt); }\n"
                "}\n",
                encoding="utf-8",
            )
            (root / "ok_other_pkt.c").write_text(
                "void d(AVCodecContext *c, AVPacket *pkt, AVPacket *other) {\n"
                "  int r = avcodec_send_packet(c, pkt);\n"
                "  if (r == AVERROR(EAGAIN)) { av_packet_unref(other); }\n"
                "}\n",
                encoding="utf-8",
            )
            (root / "ok_else.c").write_text(
                "void d(AVCodecContext *c, AVPacket *pkt) {\n"
                "  int r = avcodec_send_packet(c, pkt);\n"
                "  if (r == AVERROR(EAGAIN)) { drain(c); } else { av_packet_unref(pkt); }\n"
                "}\n",
                encoding="utf-8",
            )
            (root / "ok_neq.c").write_text(
                "void d(AVCodecContext *c, AVPacket *pkt) {\n"
                "  int r = avcodec_send_packet(c, pkt);\n"
                "  if (r != AVERROR(EAGAIN)) { av_packet_unref(pkt); }\n"
                "}\n",
                encoding="utf-8",
            )

            matches = _run_ast_grep(rule, root)
            matched_files = sorted(Path(m["file"]).name for m in matches)
            self.assertEqual(
                matched_files,
                [
                    "bad1_imm.c",
                    "bad2_inline.c",
                    "bad3_single.c",
                    "bad4_inline_single.c",
                    "bad5_unref_before_retry_var.c",
                    "bad6_unref_before_retry_inline.c",
                    "bad7_other_send_var.c",
                    "bad8_other_send_inline.c",
                ],
            )
            self.assertTrue(
                all(
                    m["ruleId"] in ("ffmpeg-no-unref-on-eagain", "ffmpeg-no-unref-on-eagain-inline")
                    for m in matches
                )
            )

            # R4 focused controls: single-arg mismatch (other_ctx, p) / (c, q) vs (c, p),
            # declaration vs separate assignment, and 1/2/8-deep brace wrapping around unref.
            with tempfile.TemporaryDirectory() as td_r4:
                r4 = Path(td_r4)
                # Clone bad7 (decl + assign) & bad8 (inline) with (other_ctx, p), (c, q), and clean (c, p)
                (r4 / "bad_var_decl_other_ctx.c").write_text(
                    "void d(AVCodecContext *c, AVCodecContext *other_ctx, AVPacket *p) {\n"
                    "  int r = avcodec_send_packet(c, p);\n"
                    "  if (r == AVERROR(EAGAIN)) { avcodec_send_packet(other_ctx, p); av_packet_unref(p); }\n"
                    "}\n",
                    encoding="utf-8",
                )
                (r4 / "bad_var_decl_other_pkt.c").write_text(
                    "void d(AVCodecContext *c, AVPacket *p, AVPacket *q) {\n"
                    "  int r = avcodec_send_packet(c, p);\n"
                    "  if (r == AVERROR(EAGAIN)) { avcodec_send_packet(c, q); av_packet_unref(p); }\n"
                    "}\n",
                    encoding="utf-8",
                )
                (r4 / "ok_var_decl_same_send.c").write_text(
                    "void d(AVCodecContext *c, AVPacket *p) {\n"
                    "  int r = avcodec_send_packet(c, p);\n"
                    "  if (r == AVERROR(EAGAIN)) { avcodec_send_packet(c, p); av_packet_unref(p); }\n"
                    "}\n",
                    encoding="utf-8",
                )
                (r4 / "bad_var_assign_other_ctx.c").write_text(
                    "void d(AVCodecContext *c, AVCodecContext *other_ctx, AVPacket *p) {\n"
                    "  int r;\n"
                    "  r = avcodec_send_packet(c, p);\n"
                    "  if (r == AVERROR(EAGAIN)) { avcodec_send_packet(other_ctx, p); av_packet_unref(p); }\n"
                    "}\n",
                    encoding="utf-8",
                )
                (r4 / "bad_var_assign_other_pkt.c").write_text(
                    "void d(AVCodecContext *c, AVPacket *p, AVPacket *q) {\n"
                    "  int r;\n"
                    "  r = avcodec_send_packet(c, p);\n"
                    "  if (r == AVERROR(EAGAIN)) { avcodec_send_packet(c, q); av_packet_unref(p); }\n"
                    "}\n",
                    encoding="utf-8",
                )
                (r4 / "ok_var_assign_same_send.c").write_text(
                    "void d(AVCodecContext *c, AVPacket *p) {\n"
                    "  int r;\n"
                    "  r = avcodec_send_packet(c, p);\n"
                    "  if (r == AVERROR(EAGAIN)) { avcodec_send_packet(c, p); av_packet_unref(p); }\n"
                    "}\n",
                    encoding="utf-8",
                )
                (r4 / "bad_inline_other_ctx.c").write_text(
                    "void d(AVCodecContext *c, AVCodecContext *other_ctx, AVPacket *p) {\n"
                    "  if (avcodec_send_packet(c, p) == AVERROR(EAGAIN)) { avcodec_send_packet(other_ctx, p); av_packet_unref(p); }\n"
                    "}\n",
                    encoding="utf-8",
                )
                (r4 / "bad_inline_other_pkt.c").write_text(
                    "void d(AVCodecContext *c, AVPacket *p, AVPacket *q) {\n"
                    "  if (avcodec_send_packet(c, p) == AVERROR(EAGAIN)) { avcodec_send_packet(c, q); av_packet_unref(p); }\n"
                    "}\n",
                    encoding="utf-8",
                )
                (r4 / "ok_inline_same_send.c").write_text(
                    "void d(AVCodecContext *c, AVPacket *p) {\n"
                    "  if (avcodec_send_packet(c, p) == AVERROR(EAGAIN)) { avcodec_send_packet(c, p); av_packet_unref(p); }\n"
                    "}\n",
                    encoding="utf-8",
                )

                # Wrap only av_packet_unref(pkt); in 1, 2, and 8 brace blocks across all 3 retry shapes -> 0 warnings;
                # wrapped unref BEFORE retry -> 1 warning each.
                for depth in (1, 2, 8):
                    wrapped_unref = ("{ " * depth) + "av_packet_unref(pkt);" + (" }" * depth)
                    (r4 / f"ok_wrap_retry_if_d{depth}.c").write_text(
                        "void d(AVCodecContext *c, AVPacket *pkt) {\n"
                        "  int ret = avcodec_send_packet(c, pkt);\n"
                        f"  if (ret == AVERROR(EAGAIN)) {{ drain(c); ret = avcodec_send_packet(c, pkt); if (!ret) {wrapped_unref} }}\n"
                        "}\n",
                        encoding="utf-8",
                    )
                    (r4 / f"ok_wrap_retry_inline_d{depth}.c").write_text(
                        "void d(AVCodecContext *c, AVPacket *pkt) {\n"
                        f"  if (avcodec_send_packet(c, pkt) == AVERROR(EAGAIN)) {{ drain(c); int ret = avcodec_send_packet(c, pkt); if (!ret) {wrapped_unref} }}\n"
                        "}\n",
                        encoding="utf-8",
                    )
                    (r4 / f"ok_wrap_retry_cond_d{depth}.c").write_text(
                        "void d(AVCodecContext *c, AVPacket *pkt) {\n"
                        "  int ret = avcodec_send_packet(c, pkt);\n"
                        f"  if (ret == AVERROR(EAGAIN)) {{ drain(c); if (avcodec_send_packet(c, pkt) == 0) {wrapped_unref} }}\n"
                        "}\n",
                        encoding="utf-8",
                    )
                    (r4 / f"bad_wrap_before_retry_var_d{depth}.c").write_text(
                        "void d(AVCodecContext *c, AVPacket *pkt) {\n"
                        "  int ret = avcodec_send_packet(c, pkt);\n"
                        f"  if (ret == AVERROR(EAGAIN)) {{ {wrapped_unref} drain(c); avcodec_send_packet(c, pkt); }}\n"
                        "}\n",
                        encoding="utf-8",
                    )
                    (r4 / f"bad_wrap_before_retry_inline_d{depth}.c").write_text(
                        "void d(AVCodecContext *c, AVPacket *pkt) {\n"
                        f"  if (avcodec_send_packet(c, pkt) == AVERROR(EAGAIN)) {{ {wrapped_unref} drain(c); avcodec_send_packet(c, pkt); }}\n"
                        "}\n",
                        encoding="utf-8",
                    )

                r4_matches = _run_ast_grep(rule, r4)
                r4_by_file: dict[str, list[str]] = {}
                for m in r4_matches:
                    r4_by_file.setdefault(Path(m["file"]).name, []).append(m["ruleId"])

                expected_r4_bad = {
                    "bad_var_decl_other_ctx.c": ["ffmpeg-no-unref-on-eagain"],
                    "bad_var_decl_other_pkt.c": ["ffmpeg-no-unref-on-eagain"],
                    "bad_var_assign_other_ctx.c": ["ffmpeg-no-unref-on-eagain"],
                    "bad_var_assign_other_pkt.c": ["ffmpeg-no-unref-on-eagain"],
                    "bad_inline_other_ctx.c": ["ffmpeg-no-unref-on-eagain-inline"],
                    "bad_inline_other_pkt.c": ["ffmpeg-no-unref-on-eagain-inline"],
                    "bad_wrap_before_retry_var_d1.c": ["ffmpeg-no-unref-on-eagain"],
                    "bad_wrap_before_retry_var_d2.c": ["ffmpeg-no-unref-on-eagain"],
                    "bad_wrap_before_retry_var_d8.c": ["ffmpeg-no-unref-on-eagain"],
                    "bad_wrap_before_retry_inline_d1.c": ["ffmpeg-no-unref-on-eagain-inline"],
                    "bad_wrap_before_retry_inline_d2.c": ["ffmpeg-no-unref-on-eagain-inline"],
                    "bad_wrap_before_retry_inline_d8.c": ["ffmpeg-no-unref-on-eagain-inline"],
                }
                self.assertEqual(r4_by_file, expected_r4_bad)

    def test_python_ruff_craft_toml_valid_and_honest_partial_coverage(self) -> None:
        cfg_path = SKILLS_DIR / "python-craft" / "assets" / "ruff-craft.toml"
        ref_path = SKILLS_DIR / "python-craft" / "references" / "tooling-typing-and-sharp-edges.md"
        self.assertTrue(cfg_path.is_file())
        raw = cfg_path.read_text(encoding="utf-8")
        ref_text = ref_path.read_text(encoding="utf-8")

        expected_codes = {
            "A001", "A002", "A003", "B006", "B023",
            "E711", "E712", "E722", "F632",
            "S102", "S110", "S301", "S307", "S311", "S506", "S602",
        }
        if sys.version_info >= (3, 11):
            import tomllib

            parsed = tomllib.loads(raw)
            self.assertEqual(parsed.get("target-version"), "py311")
            selected = set((parsed.get("lint") or {}).get("select") or [])
            self.assertEqual(selected, expected_codes)
        else:
            self.assertIn('target-version = "py311"', raw)
            self.assertIn("[lint]", raw)
            found = set(re.findall(r'"([A-Z]+[0-9]+)"', raw))
            self.assertEqual(found, expected_codes)

        # Verify reference honestly states partial coverage and names uncovered manual checks (incl. marshal S302).
        self.assertNotIn("9 of 10", ref_text)
        self.assertNotIn("`pickle`/`marshal`", ref_text)
        self.assertNotIn("`shelve` / `marshal`", raw)
        self.assertIn("`marshal` is S302, not selected here", raw)
        self.assertIn("Partial mechanical coverage", ref_text)
        for uncovered in (
            "shared mutable class attributes",
            "`marshal` (`S302`, not selected here)",
            "untrusted `.format()`",
            "iterator vs. sequence unpacking arity",
            "`==` MAC/digest comparisons",
            "stdlib-shadowing filenames",
            "pure-Python secret big-int math",
        ):
            self.assertIn(uncovered, ref_text)

    @unittest.skipIf(RUFF_BIN is None, "ruff CLI not on PATH")
    def test_python_ruff_craft_cli_per_category_positive_and_negative(self) -> None:
        cfg_path = SKILLS_DIR / "python-craft" / "assets" / "ruff-craft.toml"
        assert RUFF_BIN is not None
        cases = [
            ("B006", "def f(x, buf=[]):\n    return buf\n"),
            ("B023", "funcs = [lambda: i for i in range(3)]\n"),
            ("F632", "def f(x):\n    return x is 200\n"),
            ("E722", "try:\n    pass\nexcept:\n    pass\n"),
            ("S301", "import pickle\npickle.loads(b'x')\n"),
            ("S506", "import yaml\nyaml.load('a: 1')\n"),
            ("S602", "import subprocess\nsubprocess.run('echo hi', shell=True)\n"),
            ("S311", "import random\nval = random.randint(1, 10)\n"),
        ]
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for code, snippet in cases:
                p = root / f"bad_{code}.py"
                p.write_text(snippet, encoding="utf-8")
                r = subprocess.run(
                    [RUFF_BIN, "check", "--config", str(cfg_path), str(p)],
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(r.returncode, 0, msg=f"Expected {code} violation on {snippet!r}")
                self.assertIn(code, r.stdout)

            ok = root / "ok.py"
            ok.write_text(
                "import json, secrets, subprocess\n"
                "def f(x: int, buf: list[int] | None = None) -> object:\n"
                "    items = [] if buf is None else buf\n"
                "    if x == 200:\n"
                "        subprocess.run(['echo', str(x)], check=True)\n"
                "    return json.loads('{}'), items, secrets.token_hex(8)\n",
                encoding="utf-8",
            )
            r_ok = subprocess.run(
                [RUFF_BIN, "check", "--config", str(cfg_path), str(ok)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(r_ok.returncode, 0, msg=r_ok.stdout + r_ok.stderr)

    @unittest.skipIf(AST_GREP_BIN is None, "ast-grep CLI not on PATH")
    def test_implementation_craft_compound_assert_positive_and_negative(self) -> None:
        rule = SKILLS_DIR / "implementation-craft" / "assets" / "sg-rules.yml"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "src"
            tests = root / "tests"
            src.mkdir()
            tests.mkdir()

            # Positive violations (Rust, C, C++ — incl. #[cfg(not(test))] mod and prod headers)
            (src / "bad.rs").write_text(
                "#[doc = \"test helper docs\"]\n"
                "pub fn f(a: i32, b: i32) {\n"
                "    assert!(a > 0 && b > 0);\n"
                "    assert!(a > 0 && b > 0, \"both positive\");\n"
                "    debug_assert!(a == 1 && b == 2);\n"
                "}\n"
                "#[cfg(not(test))]\n"
                "mod production {\n"
                "    pub fn prod_fn(a: i32, b: i32) {\n"
                "        assert!(a > 0 && b > 0);\n"
                "    }\n"
                "}\n",
                encoding="utf-8",
            )
            (src / "bad.c").write_text(
                "#include <assert.h>\n"
                "void f(int a, int b) {\n"
                "    assert(a > 0 && b > 0);\n"
                "    assert(a && b);\n"
                "}\n",
                encoding="utf-8",
            )
            (src / "bad.h").write_text(
                "#include <assert.h>\n"
                "static inline void fh(int a, int b) { assert(a > 0 && b > 0); }\n",
                encoding="utf-8",
            )
            (src / "bad.cc").write_text(
                "#include <cassert>\n"
                "void fcc(int a, int b) { assert(a > 0 && b > 0); }\n",
                encoding="utf-8",
            )
            (src / "bad.cpp").write_text(
                "#include <cassert>\n"
                "void f(int a, int b) {\n"
                "    assert(a > 0 && b > 0);\n"
                "}\n",
                encoding="utf-8",
            )
            (src / "bad.hpp").write_text(
                "#include <cassert>\n"
                "inline void fhpp(int a, int b) { assert(a > 0 && b > 0); }\n",
                encoding="utf-8",
            )

            # Clean controls: single predicates, mixed ||, format-arg &&, const assert,
            # C/C++ canonical assert(cond && "message") idiom, nested fn_call(a && b),
            # #[cfg(test)] mod AND #[cfg(test)] fn helper, #[test], _Static_assert / static_assert,
            # tests/ & *_test.* (incl. *_test.h and *_test.hpp)
            (src / "ok.rs").write_text(
                "const _: () = assert!(1 > 0 && 2 > 0);\n"
                "fn check(v: bool) -> bool { v }\n"
                "pub fn f(a: i32, b: i32, flag: bool, s: &str) {\n"
                "    assert!(a > 0);\n"
                "    assert!(b > 0);\n"
                "    debug_assert!(a == 1);\n"
                "    assert!(s == \"a && b\");\n"
                "    assert!(check(a > 0 && b > 0));\n"
                "    assert!(matches!(a, 1 | 2));\n"
                "    assert!(a > 0 || b > 0 && flag);\n"
                "    assert!(flag, \"diag={}\", a > 0 && b > 0);\n"
                "}\n"
                "#[cfg(test)]\n"
                "fn cfg_test_helper(a: i32, b: i32) {\n"
                "    assert!(a > 0 && b > 0);\n"
                "}\n"
                "#[allow(dead_code)]\n"
                "#[cfg(test)]\n"
                "mod unit_tests {\n"
                "    fn helper(a: i32, b: i32) {\n"
                "        assert!(a > 0 && b > 0);\n"
                "    }\n"
                "}\n"
                "#[test]\n"
                "fn smoke() {\n"
                "    assert!(1 == 1 && 2 == 2);\n"
                "}\n",
                encoding="utf-8",
            )
            (src / "ok.c").write_text(
                "#include <assert.h>\n"
                "_Static_assert(1 && 2, \"compile time\");\n"
                "void f(int a, int b, int c) {\n"
                "    assert(a > 0);\n"
                "    assert(b > 0);\n"
                "    assert(a > 0 && \"a must be positive\");\n"
                "    assert((a && b) || c);\n"
                "}\n",
                encoding="utf-8",
            )
            (src / "ok.cpp").write_text(
                "#include <cassert>\n"
                "static_assert(1 && 2, \"compile time\");\n"
                "void f(int a, int b, int c) {\n"
                "    assert(a > 0);\n"
                "    assert(a > 0 && \"a must be positive\");\n"
                "    assert((a && b) || c);\n"
                "}\n",
                encoding="utf-8",
            )
            # Ignored test paths & test suffixes (incl. *_test.h and *_test.hpp)
            (tests / "integration.rs").write_text("fn t(a: i32, b: i32) { assert!(a > 0 && b > 0); }\n", encoding="utf-8")
            (src / "foo_test.rs").write_text("fn t(a: i32, b: i32) { assert!(a > 0 && b > 0); }\n", encoding="utf-8")
            (tests / "integration.c").write_text("void t(int a, int b) { assert(a && b); }\n", encoding="utf-8")
            (src / "foo_test.c").write_text("void t(int a, int b) { assert(a && b); }\n", encoding="utf-8")
            (src / "foo_test.h").write_text("static inline void th(int a, int b) { assert(a && b); }\n", encoding="utf-8")
            (src / "foo_test.cpp").write_text("void t(int a, int b) { assert(a && b); }\n", encoding="utf-8")
            (src / "foo_test.hpp").write_text("inline void thpp(int a, int b) { assert(a && b); }\n", encoding="utf-8")

            matches = _run_ast_grep(rule, root)
            by_file: dict[str, list[str]] = {}
            for m in matches:
                rel = Path(m["file"]).relative_to(root).as_posix()
                by_file.setdefault(rel, []).append(m["ruleId"])

            self.assertEqual(
                by_file,
                {
                    "src/bad.rs": [
                        "rust-split-compound-assert",
                        "rust-split-compound-assert",
                        "rust-split-compound-assert",
                        "rust-split-compound-assert",
                    ],
                    "src/bad.c": [
                        "c-split-compound-assert",
                        "c-split-compound-assert",
                    ],
                    "src/bad.h": [
                        "c-split-compound-assert",
                    ],
                    "src/bad.cc": [
                        "cpp-split-compound-assert",
                    ],
                    "src/bad.cpp": [
                        "cpp-split-compound-assert",
                    ],
                    "src/bad.hpp": [
                        "cpp-split-compound-assert",
                    ],
                },
            )


if __name__ == "__main__":
    unittest.main()
