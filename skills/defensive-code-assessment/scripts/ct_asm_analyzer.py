#!/usr/bin/env python3
"""Static assembly analyzer for constant-time cryptographic execution checks.

Compiles native C, C++, Rust, Go, or Swift source files across target optimization
levels (O0..Oz) or parses pre-emitted assembly (.s / .asm) directly, scanning for:
  1. Variable-latency hardware division, modulo, and square-root instructions across
     x86_64, i386, arm64, arm, riscv64, ppc64le, and s390x.
  2. Calls to compiler-emitted software division/modulo runtime helpers (such as
     __aeabi_idiv, __udivsi3, __umoddi3, __divti3) when hardware instructions are
     absent or lowered at -Os/-Oz.
  3. Optional conditional-branch and table-lookup worklist instructions (--warnings)
     for secret-data-flow triage.

Zero external dependencies beyond Python 3 standard library and local compilers.
Exits non-zero when errors are detected or when 0 instructions are analyzed.

Canonical CLI flags & JSON report keys (for companion skill alignment):
  CLI flags: --arch/-a, --compiler/-c, --opt-level/-O, --opt-levels, --warnings/-w,
             --func/-f, --assembly/--asm, --extra-flags/-X, --json, --list-arch
  JSON keys: passed (bool), total_errors, total_warnings, runs[*].{passed, error_count,
             warning_count, total_functions, total_instructions, violations[*].severity
             ("error" | "warning")}
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

ALLOWED_OPT_LEVELS = ("O0", "O1", "O2", "O3", "Os", "Oz")

# Compiler-lowered software division/modulo runtime helpers that execute data-dependent
# loops even when no hardware DIV/REM mnemonic appears in the function body.
SOFTWARE_DIV_HELPERS: dict[str, str] = {
    name: "Software integer division/modulo helper executes data-dependent loop iterations"
    for name in (
        "__aeabi_idiv",
        "__aeabi_uidiv",
        "__aeabi_idivmod",
        "__aeabi_uidivmod",
        "__aeabi_ldivmod",
        "__aeabi_uldivmod",
        "__divsi3",
        "__udivsi3",
        "__modsi3",
        "__umodsi3",
        "__divdi3",
        "__udivdi3",
        "__moddi3",
        "__umoddi3",
        "__divti3",
        "__udivti3",
        "__modti3",
        "__umodti3",
        "__divmodsi4",
        "__udivmodsi4",
        "__divmoddi4",
        "__udivmoddi4",
        "__divmodti4",
        "__udivmodti4",
        "runtime.panicdivide",
    )
}

DANGEROUS_INSTRUCTIONS: dict[str, dict[str, dict[str, str]]] = {
    "x86_64": {
        "errors": {
            "div": "Unsigned integer division has operand-dependent latency",
            "idiv": "Signed integer division has operand-dependent latency",
            "divb": "8-bit unsigned division has operand-dependent latency",
            "divw": "16-bit unsigned division has operand-dependent latency",
            "divl": "32-bit unsigned division has operand-dependent latency",
            "divq": "64-bit unsigned division has operand-dependent latency",
            "idivb": "8-bit signed division has operand-dependent latency",
            "idivw": "16-bit signed division has operand-dependent latency",
            "idivl": "32-bit signed division has operand-dependent latency",
            "idivq": "64-bit signed division has operand-dependent latency",
            "divss": "Scalar single-precision float division is variable-latency",
            "divsd": "Scalar double-precision float division is variable-latency",
            "divps": "Packed single-precision float division is variable-latency",
            "divpd": "Packed double-precision float division is variable-latency",
            "vdivss": "AVX scalar float division is variable-latency",
            "vdivsd": "AVX scalar double division is variable-latency",
            "vdivps": "AVX packed float division is variable-latency",
            "vdivpd": "AVX packed double division is variable-latency",
            "sqrtss": "Hardware square root is variable-latency",
            "sqrtsd": "Hardware double square root is variable-latency",
            "sqrtps": "Packed square root is variable-latency",
            "sqrtpd": "Packed double square root is variable-latency",
            "fdiv": "x87 floating-point division is variable-latency",
            "fsqrt": "x87 floating-point square root is variable-latency",
        },
        "warnings": {
            m: "Conditional branch leaks secret control flow if condition depends on secret data"
            for m in (
                "je", "jne", "jz", "jnz", "jg", "jge", "jl", "jle",
                "ja", "jae", "jb", "jbe", "js", "jns", "jo", "jno",
                "jp", "jnp", "jcxz", "jecxz", "jrcxz", "loop", "loope", "loopne",
            )
        },
    },
    "i386": {
        "errors": {
            "div": "Unsigned integer division has operand-dependent latency",
            "idiv": "Signed integer division has operand-dependent latency",
            "divb": "8-bit unsigned division has operand-dependent latency",
            "divw": "16-bit unsigned division has operand-dependent latency",
            "divl": "32-bit unsigned division has operand-dependent latency",
            "idivb": "8-bit signed division has operand-dependent latency",
            "idivw": "16-bit signed division has operand-dependent latency",
            "idivl": "32-bit signed division has operand-dependent latency",
            "fdiv": "x87 floating-point division is variable-latency",
            "fsqrt": "x87 floating-point square root is variable-latency",
        },
        "warnings": {
            m: "Conditional branch leaks secret control flow if condition depends on secret data"
            for m in (
                "je", "jne", "jz", "jnz", "jg", "jge", "jl", "jle",
                "ja", "jae", "jb", "jbe", "js", "jns", "jo", "jno",
            )
        },
    },
    "arm64": {
        "errors": {
            "udiv": "ARM64 UDIV has data-dependent early-termination latency",
            "sdiv": "ARM64 SDIV has data-dependent early-termination latency",
            "udivw": "Go Plan 9 ARM64 32-bit UDIVW has data-dependent latency",
            "sdivw": "Go Plan 9 ARM64 32-bit SDIVW has data-dependent latency",
            "fdiv": "ARM64 floating-point FDIV is variable-latency",
            "fsqrt": "ARM64 floating-point FSQRT is variable-latency",
        },
        "warnings": {
            **{
                m: "Conditional branch leaks secret control flow if condition depends on secret data"
                for m in (
                    "cbz", "cbnz", "tbz", "tbnz",
                    "b.eq", "b.ne", "b.cs", "b.hs", "b.cc", "b.lo", "b.mi", "b.pl",
                    "b.vs", "b.vc", "b.hi", "b.ls", "b.ge", "b.lt", "b.gt", "b.le",
                    "beq", "bne", "bge", "blt", "bgt", "ble", "bhi", "bls", "bhs", "blo",
                )
            },
        },
    },
    "arm": {
        "errors": {
            "udiv": "ARM UDIV has data-dependent latency",
            "sdiv": "ARM SDIV has data-dependent latency",
            "vdiv.f32": "VFP single-precision division is variable-latency",
            "vdiv.f64": "VFP double-precision division is variable-latency",
            "vsqrt.f32": "VFP single-precision square root is variable-latency",
            "vsqrt.f64": "VFP double-precision square root is variable-latency",
        },
        "warnings": {
            m: "Conditional branch leaks secret control flow if condition depends on secret data"
            for m in ("beq", "bne", "bgt", "blt", "bge", "ble", "bhi", "bls", "cbz", "cbnz")
        },
    },
    "riscv64": {
        "errors": {
            "div": "RISC-V signed division has operand-dependent latency",
            "divu": "RISC-V unsigned division has operand-dependent latency",
            "rem": "RISC-V signed remainder has operand-dependent latency",
            "remu": "RISC-V unsigned remainder has operand-dependent latency",
            "divw": "RISC-V 32-bit signed division has operand-dependent latency",
            "divuw": "RISC-V 32-bit unsigned division has operand-dependent latency",
            "remw": "RISC-V 32-bit signed remainder has operand-dependent latency",
            "remuw": "RISC-V 32-bit unsigned remainder has operand-dependent latency",
            "fdiv.s": "RISC-V float division is variable-latency",
            "fdiv.d": "RISC-V double division is variable-latency",
            "fsqrt.s": "RISC-V float square root is variable-latency",
            "fsqrt.d": "RISC-V double square root is variable-latency",
        },
        "warnings": {
            m: "Conditional branch leaks secret control flow if condition depends on secret data"
            for m in (
                "beq", "bne", "blt", "bge", "bltu", "bgeu",
                "beqz", "bnez", "blez", "bgez", "bltz", "bgtz",
                "c.beqz", "c.bnez",
            )
        },
    },
    "ppc64le": {
        "errors": {
            "divd": "PowerPC 64-bit signed division is variable-latency",
            "divdu": "PowerPC 64-bit unsigned division is variable-latency",
            "divw": "PowerPC 32-bit signed division is variable-latency",
            "divwu": "PowerPC 32-bit unsigned division is variable-latency",
            "modsd": "PowerPC 64-bit signed modulo is variable-latency",
            "modud": "PowerPC 64-bit unsigned modulo is variable-latency",
            "modsw": "PowerPC 32-bit signed modulo is variable-latency",
            "moduw": "PowerPC 32-bit unsigned modulo is variable-latency",
            "fdiv": "PowerPC floating-point division is variable-latency",
            "fsqrt": "PowerPC floating-point square root is variable-latency",
        },
        "warnings": {
            m: "Conditional branch leaks secret control flow if condition depends on secret data"
            for m in ("beq", "bne", "blt", "bgt", "ble", "bge", "bc", "bdnz", "bdz")
        },
    },
    "s390x": {
        "errors": {
            "dr": "s390x divide register is variable-latency",
            "d": "s390x divide is variable-latency",
            "dsgr": "s390x 64-bit signed divide is variable-latency",
            "dsg": "s390x 64-bit signed divide memory is variable-latency",
            "dlgr": "s390x 64-bit logical divide is variable-latency",
            "dlg": "s390x 64-bit logical divide memory is variable-latency",
            "dlr": "s390x 32-bit logical divide is variable-latency",
            "dl": "s390x 32-bit logical divide memory is variable-latency",
        },
        "warnings": {
            m: "Conditional branch leaks secret control flow if condition depends on secret data"
            for m in ("je", "jne", "jh", "jl", "jhe", "jle", "ber", "bner", "brc", "brcl")
        },
    },
}

ARCH_ALIASES: dict[str, str] = {
    "x86_64": "x86_64",
    "amd64": "x86_64",
    "x64": "x86_64",
    "i386": "i386",
    "i686": "i386",
    "x86": "i386",
    "arm64": "arm64",
    "aarch64": "arm64",
    "arm64e": "arm64",
    "arm": "arm",
    "armv7": "arm",
    "armv7l": "arm",
    "riscv64": "riscv64",
    "ppc64le": "ppc64le",
    "powerpc64le": "ppc64le",
    "s390x": "s390x",
}

CLANG_TARGETS: dict[str, tuple[str, ...]] = {
    "x86_64": ("x86_64-apple-darwin", "x86_64-unknown-linux-gnu"),
    "i386": ("i386-unknown-linux-gnu",),
    "arm64": ("arm64-apple-darwin", "aarch64-unknown-linux-gnu"),
    "arm": ("armv7-unknown-linux-gnueabihf", "arm-none-eabi"),
    "riscv64": ("riscv64-unknown-linux-gnu", "riscv64-unknown-elf"),
    "ppc64le": ("powerpc64le-unknown-linux-gnu",),
    "s390x": ("s390x-unknown-linux-gnu",),
}

RUST_TARGETS: dict[str, tuple[str, ...]] = {
    "x86_64": ("x86_64-apple-darwin", "x86_64-unknown-linux-gnu"),
    "i386": ("i686-unknown-linux-gnu",),
    "arm64": ("aarch64-apple-darwin", "aarch64-unknown-linux-gnu"),
    "arm": ("armv7-unknown-linux-gnueabihf",),
    "riscv64": ("riscv64gc-unknown-linux-gnu",),
    "ppc64le": ("powerpc64le-unknown-linux-gnu",),
    "s390x": ("s390x-unknown-linux-gnu",),
}

GO_TARGETS: dict[str, tuple[str, str]] = {
    "x86_64": ("amd64", ""),
    "i386": ("386", ""),
    "arm64": ("arm64", ""),
    "arm": ("arm", ""),
    "riscv64": ("riscv64", "linux"),
    "ppc64le": ("ppc64le", "linux"),
    "s390x": ("s390x", "linux"),
}

CALL_MNEMONICS = frozenset({"call", "callq", "bl", "blr", "jal", "jalr", "brasl", "JMP"})


@dataclass
class Violation:
    function: str
    mnemonic: str
    instruction: str
    reason: str
    severity: str  # "error" | "warning"
    opt_level: str
    line: int | None = None
    address: str | None = None


@dataclass
class LevelReport:
    source_file: str
    architecture: str
    compiler: str
    optimization: str
    total_functions: int
    total_instructions: int
    violations: list[Violation] = field(default_factory=list)

    @property
    def error_count(self) -> int:
        return sum(1 for v in self.violations if v.severity == "error")

    @property
    def warning_count(self) -> int:
        return sum(1 for v in self.violations if v.severity == "warning")

    @property
    def passed(self) -> bool:
        return self.total_instructions > 0 and self.error_count == 0


def detect_host_arch() -> str:
    raw = platform.machine().lower()
    if raw not in ARCH_ALIASES:
        raise RuntimeError(f"unsupported host architecture {raw!r}; specify --arch explicitly")
    return ARCH_ALIASES[raw]


def normalize_arch(arch: str | None) -> str:
    if not arch:
        return detect_host_arch()
    key = arch.strip().lower()
    if key not in ARCH_ALIASES:
        supported = ", ".join(sorted(DANGEROUS_INSTRUCTIONS))
        raise RuntimeError(f"unsupported architecture {arch!r} (supported: {supported})")
    return ARCH_ALIASES[key]


def detect_compiler_for_source(source: Path, explicit: str | None) -> str:
    if explicit:
        return explicit.strip()
    ext = source.suffix.lower()
    if ext in {".c"}:
        for cand in ("clang", "gcc"):
            if shutil.which(cand):
                return cand
        raise FileNotFoundError("neither clang nor gcc found on PATH")
    if ext in {".cc", ".cpp", ".cxx"}:
        for cand in ("clang++", "g++"):
            if shutil.which(cand):
                return cand
        raise FileNotFoundError("neither clang++ nor g++ found on PATH")
    if ext == ".rs":
        if shutil.which("rustc"):
            return "rustc"
        raise FileNotFoundError("rustc not found on PATH")
    if ext == ".go":
        if shutil.which("go"):
            return "go"
        raise FileNotFoundError("go not found on PATH")
    if ext == ".swift":
        if shutil.which("swiftc"):
            return "swiftc"
        raise FileNotFoundError("swiftc not found on PATH")
    raise RuntimeError(
        f"cannot infer compiler for extension {ext!r}; pass --compiler or --assembly"
    )


def _select_clang_target(arch: str) -> str | None:
    host_arch = detect_host_arch()
    if arch == host_arch:
        return None
    is_darwin = sys.platform == "darwin"
    candidates = CLANG_TARGETS[arch]
    if is_darwin:
        darwin_first = [c for c in candidates if "apple-darwin" in c] + [
            c for c in candidates if "apple-darwin" not in c
        ]
        return darwin_first[0]
    linux_first = [c for c in candidates if "apple-darwin" not in c] + [
        c for c in candidates if "apple-darwin" in c
    ]
    return linux_first[0]


def _select_rust_target(rustc_bin: str, arch: str) -> str | None:
    host_arch = detect_host_arch()
    if arch == host_arch:
        return None
    for triple in RUST_TARGETS[arch]:
        chk = subprocess.run(
            [rustc_bin, "--print", "target-libdir", "--target", triple],
            capture_output=True,
            text=True,
            check=False,
        )
        if chk.returncode == 0 and Path(chk.stdout.strip()).is_dir():
            return triple
    raise RuntimeError(
        f"rustc target stdlib for architecture {arch!r} is not installed "
        f"(install one of {', '.join(RUST_TARGETS[arch])} via rustup target add)"
    )


_CLANG_NAME_RE = re.compile(r"^(?P<prefix>[A-Za-z0-9_.-]+-)?clang(?:\+\+)?(?:-\d+(?:\.\d+)*)?$")
_GCC_NAME_RE = re.compile(r"^(?P<prefix>[A-Za-z0-9_.-]+-)?g(?:cc|\+\+)(?:-\d+(?:\.\d+)*)?$")
_RUSTC_NAME_RE = re.compile(r"^rustc(?:-\d+(?:\.\d+)*)?$")
_SWIFTC_NAME_RE = re.compile(r"^swiftc(?:-\d+(?:\.\d+)*)?$")
_GO_NAME_RE = re.compile(r"^go(?:\d+(?:\.\d+)*)?$")


def _prefix_target_arch(prefix: str) -> str | None:
    """Resolve target architecture from a cross-compiler triple prefix (e.g. `aarch64-linux-gnu-`)."""
    head = prefix.rstrip("-").split("-", 1)[0].lower()
    if head in ARCH_ALIASES:
        return ARCH_ALIASES[head]
    # Handle prefixes like `armv7a`, `armv7eb`, `i586`, `riscv64gc`
    for alias, norm in (
        ("aarch64", "arm64"),
        ("arm64", "arm64"),
        ("armv", "arm"),
        ("arm", "arm"),
        ("x86_64", "x86_64"),
        ("amd64", "x86_64"),
        ("i386", "i386"),
        ("i486", "i386"),
        ("i586", "i386"),
        ("i686", "i386"),
        ("riscv64", "riscv64"),
        ("powerpc64le", "ppc64le"),
        ("ppc64le", "ppc64le"),
        ("s390x", "s390x"),
    ):
        if head.startswith(alias):
            return norm
    return None


def _classify_compiler(compiler: str) -> tuple[str, str | None]:
    """Return `(family, cross_prefix)` for native, versioned, or cross compiler binaries."""
    base_name = Path(compiler).name.lower()
    m_clang = _CLANG_NAME_RE.match(base_name)
    if m_clang:
        return ("clang", m_clang.group("prefix") or None)
    m_gcc = _GCC_NAME_RE.match(base_name)
    if m_gcc:
        return ("gcc", m_gcc.group("prefix") or None)
    if _RUSTC_NAME_RE.match(base_name):
        return ("rustc", None)
    if _SWIFTC_NAME_RE.match(base_name):
        return ("swiftc", None)
    if _GO_NAME_RE.match(base_name):
        return ("go", None)
    raise RuntimeError(f"unsupported compiler {compiler!r}")


def _validate_cross_prefix_arch(compiler: str, cross_prefix: str | None, requested_arch: str) -> None:
    if not cross_prefix:
        return
    prefix_arch = _prefix_target_arch(cross_prefix)
    if prefix_arch is None:
        raise RuntimeError(
            f"cannot verify target architecture of cross-compiler {compiler!r} against --arch {requested_arch!r}"
        )
    if prefix_arch != requested_arch:
        raise RuntimeError(
            f"cross-compiler {compiler!r} targets {prefix_arch!r}, which does not match requested --arch {requested_arch!r}"
        )


def _find_enclosing_go_mod(start_dir: Path) -> Path | None:
    cur = start_dir.resolve()
    for parent in (cur, *cur.parents):
        cand = parent / "go.mod"
        if cand.is_file():
            return cand
    return None


def compile_to_assembly(
    source: Path,
    *,
    arch: str,
    compiler: str,
    opt_level: str,
    extra_flags: Sequence[str],
) -> str:
    if opt_level not in ALLOWED_OPT_LEVELS:
        raise RuntimeError(f"unsupported optimization level {opt_level!r}")
    if not shutil.which(compiler):
        raise FileNotFoundError(f"compiler {compiler!r} not found on PATH")

    host_arch = detect_host_arch()
    family, cross_prefix = _classify_compiler(compiler)
    is_cross_prefixed = cross_prefix is not None
    _validate_cross_prefix_arch(compiler, cross_prefix, arch)

    with tempfile.TemporaryDirectory(prefix="ct-asm-") as td:
        tmp_dir = Path(td)
        asm_out = tmp_dir / "out.s"

        if family == "clang":
            cmd = [compiler, "-S", f"-{opt_level}", "-g0", "-fno-asynchronous-unwind-tables"]
            triple = None if is_cross_prefixed else _select_clang_target(arch)
            if triple:
                cmd.extend(["-target", triple])
            cmd.extend([*extra_flags, str(source), "-o", str(asm_out)])
            _run_compiler(cmd)
            return asm_out.read_text(encoding="utf-8", errors="replace")

        if family == "gcc":
            if arch != host_arch and not is_cross_prefixed:
                if not (host_arch == "x86_64" and arch == "i386"):
                    raise RuntimeError(
                        f"{compiler} cannot cross-compile from {host_arch} to {arch}; "
                        f"use clang or a cross-gcc binary"
                    )
                extra_arch = ["-m32"]
            else:
                extra_arch = []
            cmd = [
                compiler,
                "-S",
                f"-{opt_level}",
                "-g0",
                "-fno-asynchronous-unwind-tables",
                *extra_arch,
                *extra_flags,
                str(source),
                "-o",
                str(asm_out),
            ]
            _run_compiler(cmd)
            return asm_out.read_text(encoding="utf-8", errors="replace")

        if family == "rustc":
            rust_opt_map = {
                "O0": "0",
                "O1": "1",
                "O2": "2",
                "O3": "3",
                "Os": "s",
                "Oz": "z",
            }
            src_text = source.read_text(encoding="utf-8", errors="replace")
            has_main = bool(re.search(r"\bfn\s+main\s*\(", src_text))
            crate_type = "bin" if has_main else "lib"
            triple = _select_rust_target(compiler, arch)
            cmd = [
                compiler,
                "--emit=asm",
                f"--crate-type={crate_type}",
                "-C",
                f"opt-level={rust_opt_map[opt_level]}",
            ]
            if triple:
                cmd.extend(["--target", triple])
            cmd.extend([*extra_flags, str(source), "-o", str(asm_out)])
            _run_compiler(cmd)
            return asm_out.read_text(encoding="utf-8", errors="replace")

        if family == "swiftc":
            if arch != host_arch:
                if sys.platform == "darwin" and arch in {"arm64", "x86_64"}:
                    swift_arch = "arm64" if arch == "arm64" else "x86_64"
                    target_args = ["-target", f"{swift_arch}-apple-macosx13.0"]
                else:
                    raise RuntimeError(f"swiftc cross-compilation to {arch} is not configured")
            else:
                target_args = []
            swift_opt = "-Onone" if opt_level == "O0" else ("-Osize" if opt_level in {"Os", "Oz"} else "-O")
            src_text = source.read_text(encoding="utf-8", errors="replace")
            parse_lib = [] if "@main" in src_text or "main(" in src_text else ["-parse-as-library"]
            cmd = [
                compiler,
                "-emit-assembly",
                swift_opt,
                *parse_lib,
                *target_args,
                *extra_flags,
                str(source),
                "-o",
                str(asm_out),
            ]
            _run_compiler(cmd)
            return asm_out.read_text(encoding="utf-8", errors="replace")

        if family == "go":
            goarch, goos = GO_TARGETS[arch]
            env = dict(os.environ)
            env["GOARCH"] = goarch
            if goos:
                env["GOOS"] = goos
            gcflags = "-N -l" if opt_level == "O0" else ""
            src_real = str(source.resolve())
            src_text = source.read_text(encoding="utf-8", errors="replace")
            is_main = bool(re.search(r"(?m)^\s*package\s+main\b", src_text)) and bool(
                re.search(r"\bfunc\s+main\s*\(", src_text)
            )
            enclosing_go_mod = _find_enclosing_go_mod(source.parent)
            if is_main:
                bin_out = tmp_dir / "go_target.bin"
                build_cwd = source.parent
                build_cmd = [compiler, "build"]
                if gcflags:
                    build_cmd.append(f"-gcflags={gcflags}")
                build_cmd.extend([*extra_flags, "-o", str(bin_out), src_real])
            elif enclosing_go_mod is not None:
                # Build a package archive (.a) directly inside the module so sibling files and
                # go.mod/go.sum imports resolve without needing *_test.go files or mutating the tree.
                bin_out = tmp_dir / "go_pkg.a"
                build_cwd = source.parent
                build_cmd = [compiler, "build"]
                if gcflags:
                    build_cmd.append(f"-gcflags={gcflags}")
                build_cmd.extend([*extra_flags, "-o", str(bin_out), "."])
            else:
                bin_out = tmp_dir / "go_pkg.a"
                pkg_dir = tmp_dir / "gopkg"
                pkg_dir.mkdir()
                # Omit a hardcoded `go X.Y` directive so older/offline Go toolchains do not trigger downloads,
                # and disable enclosing GOWORK so standalone temp modules stay isolated from host workspaces.
                env["GOWORK"] = "off"
                (pkg_dir / "go.mod").write_text("module ctcheck\n", encoding="utf-8")
                copied = pkg_dir / source.name
                shutil.copyfile(source, copied)
                src_real = str(copied.resolve())
                build_cwd = pkg_dir
                build_cmd = [compiler, "build"]
                if gcflags:
                    build_cmd.append(f"-gcflags={gcflags}")
                build_cmd.extend([*extra_flags, "-o", str(bin_out), "."])
            proc = subprocess.run(
                build_cmd,
                cwd=build_cwd,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"go build failed: {(proc.stderr or proc.stdout).strip()}")
            if not bin_out.is_file():
                raise RuntimeError(f"go build produced no inspectable artifact at {bin_out}")
            dump = subprocess.run(
                [compiler, "tool", "objdump", str(bin_out)],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            if dump.returncode != 0:
                raise RuntimeError(f"go tool objdump failed: {(dump.stderr or dump.stdout).strip()}")
            return _filter_go_objdump_to_source(dump.stdout, Path(src_real))

    raise RuntimeError(f"unsupported compiler {compiler!r}")


def _run_compiler(cmd: Sequence[str]) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"compilation failed ({' '.join(cmd[:4])} ...): {detail}")


def _filter_go_objdump_to_source(objdump_text: str, source_file: Path) -> str:
    """Keep only `TEXT <sym>(SB) <source_file>` blocks so Go runtime divisions are excluded."""
    target_real = source_file.resolve().as_posix()
    target_name = source_file.name
    kept: list[str] = []
    keep_block = False
    for line in objdump_text.splitlines():
        if line.startswith("TEXT "):
            parts = line.split(None, 2)
            file_part = parts[2].strip() if len(parts) >= 3 else ""
            norm_part = file_part.replace("\\", "/")
            keep_block = (
                norm_part == target_real
                or norm_part.endswith("/" + target_name)
                or norm_part == target_name
            )
            if keep_block:
                sym = parts[1].removesuffix("(SB)")
                kept.append(f"{sym}:")
            continue
        if keep_block and line.strip():
            kept.append(line)
    return "\n".join(kept)


LABEL_RE = re.compile(r"^([A-Za-z_$.@][A-Za-z0-9_$.@/<>:,-]*):\s*(?:(?://|;|#).*)?$")
OBJDUMP_FUNC_RE = re.compile(r"^[0-9a-fA-F]+\s+<([^>]+)>:\s*$")
OBJDUMP_INSN_RE = re.compile(
    r"^\s*(?:0x)?([0-9a-fA-F]+):\s+(?:[0-9a-fA-F]{2,8}\s+)+([A-Za-z][A-Za-z0-9_.]*)(?:\s+(.*))?$"
)
GO_OBJDUMP_INSN_RE = re.compile(
    r"^\s*\S+:\d+\s+0x([0-9a-fA-F]+)\s+[0-9a-fA-F]+\s+([A-Za-z][A-Za-z0-9_.]*)(?:\s+(.*))?$"
)
GAS_INSN_RE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9_.]*)(?:\s+(.*))?$")


def _clean_symbol_target(operands: str) -> str:
    raw = operands.split(",", 1)[0].strip()
    if "<" in raw and ">" in raw:
        raw = raw.split("<", 1)[1].split(">", 1)[0]
    raw = raw.split("@", 1)[0].split("+", 1)[0].strip().lstrip("_$")
    if "(SB)" in raw:
        raw = raw.replace("(SB)", "")
    return raw


def parse_and_analyze_assembly(
    asm_text: str,
    *,
    source_label: str,
    arch: str,
    compiler_label: str,
    opt_level: str,
    include_warnings: bool,
    function_filter: str | None,
) -> LevelReport:
    arch_norm = normalize_arch(arch)
    rules = DANGEROUS_INSTRUCTIONS[arch_norm]
    error_mnemonics = rules["errors"]
    warn_mnemonics = rules["warnings"]
    fn_regex = re.compile(function_filter) if function_filter else None

    current_func = "<top>"
    seen_funcs: set[str] = set()
    total_insns = 0
    violations: list[Violation] = []

    for line_no, raw_line in enumerate(asm_text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith(("//", "#", ";", "/*")):
            continue

        m_obj_fn = OBJDUMP_FUNC_RE.match(stripped)
        if m_obj_fn:
            current_func = m_obj_fn.group(1)
            continue

        addr: str | None = None
        mnemonic: str | None = None
        operands = ""

        m_go = GO_OBJDUMP_INSN_RE.match(raw_line)
        if m_go:
            addr, mnemonic, operands = f"0x{m_go.group(1)}", m_go.group(2), m_go.group(3) or ""
        else:
            m_obj = OBJDUMP_INSN_RE.match(raw_line)
            if m_obj:
                addr, mnemonic, operands = f"0x{m_obj.group(1)}", m_obj.group(2), m_obj.group(3) or ""
            else:
                m_lbl = LABEL_RE.match(stripped)
                if m_lbl:
                    lbl = m_lbl.group(1)
                    if not lbl.startswith((".L", "LBB", "Ltmp", "Lfunc", ".cfi", ".loc")):
                        current_func = lbl
                    continue

                if stripped.startswith("."):
                    continue

                cleaned = re.split(
                    r"\s*(?://|;|#(?!-?(?:0x[0-9a-fA-F]+|[0-9]+|')))", stripped, maxsplit=1
                )[0].strip()
                if not cleaned:
                    continue
                m_gas = GAS_INSN_RE.match(cleaned)
                if m_gas:
                    mnemonic, operands = m_gas.group(1), m_gas.group(2) or ""

        if not mnemonic:
            continue

        if fn_regex and not fn_regex.search(current_func):
            continue

        seen_funcs.add(current_func)
        total_insns += 1
        mn_lower = mnemonic.lower()
        full_insn = f"{mnemonic} {operands}".strip()

        if mn_lower in error_mnemonics:
            violations.append(
                Violation(
                    function=current_func,
                    mnemonic=mnemonic,
                    instruction=full_insn,
                    reason=error_mnemonics[mn_lower],
                    severity="error",
                    opt_level=opt_level,
                    line=line_no,
                    address=addr,
                )
            )
            continue

        if mn_lower in {c.lower() for c in CALL_MNEMONICS} and operands:
            callee = _clean_symbol_target(operands)
            for helper_name, helper_reason in SOFTWARE_DIV_HELPERS.items():
                bare_helper = helper_name.lstrip("_")
                if callee == helper_name or callee == bare_helper or callee.endswith("." + helper_name):
                    violations.append(
                        Violation(
                            function=current_func,
                            mnemonic=f"{mnemonic} {helper_name}",
                            instruction=full_insn,
                            reason=helper_reason,
                            severity="error",
                            opt_level=opt_level,
                            line=line_no,
                            address=addr,
                        )
                    )
                    break

        if include_warnings and mn_lower in warn_mnemonics:
            violations.append(
                Violation(
                    function=current_func,
                    mnemonic=mnemonic,
                    instruction=full_insn,
                    reason=warn_mnemonics[mn_lower],
                    severity="warning",
                    opt_level=opt_level,
                    line=line_no,
                    address=addr,
                )
            )

    return LevelReport(
        source_file=source_label,
        architecture=arch_norm,
        compiler=compiler_label,
        optimization=opt_level,
        total_functions=len(seen_funcs),
        total_instructions=total_insns,
        violations=violations,
    )


def format_reports_text(reports: Sequence[LevelReport]) -> str:
    lines: list[str] = []
    for rep in reports:
        lines.extend(
            [
                "=" * 64,
                f"Constant-Time Assembly Report ({rep.optimization})",
                "=" * 64,
                f"Source:       {rep.source_file}",
                f"Architecture: {rep.architecture}",
                f"Compiler:     {rep.compiler}",
                f"Functions:    {rep.total_functions}",
                f"Instructions: {rep.total_instructions}",
                "",
            ]
        )
        if rep.total_instructions == 0:
            lines.append("ERROR: 0 instructions matched (vacuous analysis rejected).")
        elif rep.violations:
            for v in rep.violations:
                tag = "ERROR" if v.severity == "error" else "WARN"
                loc = f" (line {v.line})" if v.line else ""
                lines.append(f"[{tag}] {v.mnemonic} in {v.function}{loc}: {v.instruction}")
                lines.append(f"        {v.reason}")
        else:
            lines.append("No variable-time instruction violations detected.")
        status = "PASSED" if rep.passed else "FAILED"
        lines.append(
            f"Result ({rep.optimization}): {status} "
            f"(errors={rep.error_count}, warnings={rep.warning_count})"
        )
        lines.append("")
    return "\n".join(lines).rstrip()


def format_reports_json(reports: Sequence[LevelReport]) -> str:
    overall_passed = bool(reports) and all(r.passed for r in reports)
    payload = {
        "passed": overall_passed,
        "total_errors": sum(r.error_count for r in reports),
        "total_warnings": sum(r.warning_count for r in reports),
        "runs": [
            {
                "source_file": r.source_file,
                "architecture": r.architecture,
                "compiler": r.compiler,
                "optimization": r.optimization,
                "passed": r.passed,
                "total_functions": r.total_functions,
                "total_instructions": r.total_instructions,
                "error_count": r.error_count,
                "warning_count": r.warning_count,
                "violations": [
                    {
                        "function": v.function,
                        "mnemonic": v.mnemonic,
                        "instruction": v.instruction,
                        "reason": v.reason,
                        "severity": v.severity,
                        "opt_level": v.opt_level,
                        "line": v.line,
                        "address": v.address,
                    }
                    for v in r.violations
                ],
            }
            for r in reports
        ],
    }
    return json.dumps(payload, indent=2, sort_keys=True)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Static assembly constant-time instruction & helper analyzer."
    )
    p.add_argument("source_file", nargs="?", help="Source file (.c/.cpp/.rs/.go/.swift) or .s/.asm")
    p.add_argument("--arch", "-a", help="Target architecture (x86_64, i386, arm64, arm, riscv64, ppc64le, s390x)")
    p.add_argument("--compiler", "-c", help="Compiler executable (clang, gcc, rustc, go, swiftc)")
    p.add_argument("--opt-level", "-O", default="O2", choices=ALLOWED_OPT_LEVELS, help="Single optimization level")
    p.add_argument(
        "--opt-levels",
        help="Comma-separated optimization sweep (e.g. O0,O2,Os,Oz); overrides --opt-level",
    )
    p.add_argument("--warnings", "-w", action="store_true", help="Include conditional-branch warnings")
    p.add_argument("--func", "-f", help="Regex filter for function symbols")
    p.add_argument("--assembly", "--asm", action="store_true", help="Treat input file as pre-generated assembly")
    p.add_argument("--extra-flags", "-X", action="append", default=[], help="Extra compiler flags")
    p.add_argument("--json", action="store_true", help="Emit JSON report")
    p.add_argument("--list-arch", action="store_true", help="List supported architectures and exit")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.list_arch:
        for arch, tables in DANGEROUS_INSTRUCTIONS.items():
            print(f"{arch}: errors={len(tables['errors'])}, warnings={len(tables['warnings'])}")
        return 0

    if not args.source_file:
        print("error: source_file is required unless --list-arch is passed", file=sys.stderr)
        return 2

    src_path = Path(args.source_file)
    if not src_path.is_file():
        msg = f"input file not found: {src_path}"
        print(json.dumps({"error": msg}) if args.json else f"error: {msg}", file=sys.stderr)
        return 1

    try:
        if args.assembly or src_path.suffix.lower() in {".s", ".asm"}:
            if not args.arch:
                raise RuntimeError("--arch is required when analyzing assembly files directly")
            asm_text = src_path.read_text(encoding="utf-8", errors="replace")
            reports = [
                parse_and_analyze_assembly(
                    asm_text,
                    source_label=str(src_path),
                    arch=args.arch,
                    compiler_label="pre-generated-asm",
                    opt_level="asm",
                    include_warnings=args.warnings,
                    function_filter=args.func,
                )
            ]
        else:
            arch_norm = normalize_arch(args.arch)
            compiler = detect_compiler_for_source(src_path, args.compiler)
            if args.opt_levels:
                levels = [lv.strip() for lv in args.opt_levels.split(",") if lv.strip()]
                invalid = [lv for lv in levels if lv not in ALLOWED_OPT_LEVELS]
                if invalid or not levels:
                    raise RuntimeError(
                        f"invalid --opt-levels {args.opt_levels!r} "
                        f"(allowed: {', '.join(ALLOWED_OPT_LEVELS)})"
                    )
            else:
                levels = [args.opt_level]

            reports = []
            for lv in levels:
                asm_text = compile_to_assembly(
                    src_path,
                    arch=arch_norm,
                    compiler=compiler,
                    opt_level=lv,
                    extra_flags=args.extra_flags,
                )
                reports.append(
                    parse_and_analyze_assembly(
                        asm_text,
                        source_label=str(src_path),
                        arch=arch_norm,
                        compiler_label=compiler,
                        opt_level=lv,
                        include_warnings=args.warnings,
                        function_filter=args.func,
                    )
                )

        print(format_reports_json(reports) if args.json else format_reports_text(reports))
        return 0 if all(r.passed for r in reports) else 1
    except (FileNotFoundError, RuntimeError, OSError) as exc:
        if args.json:
            print(json.dumps({"passed": False, "error": str(exc)}, indent=2))
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
