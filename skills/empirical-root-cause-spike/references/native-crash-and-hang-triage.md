# Native Crash, Hang, Leak & DWARF Triage

Commands, DWARF symbol forensics, leak proof rules, and ledger for `empirical-root-cause-spike` ([capture.md](capture.md)).

## 1. Cross-Platform Live & Post-Mortem Commands

- **Hang**: macOS `sample <pid> 5`, `spindump <pid>`; Linux `eu-stack -p <pid>`, `gdb -batch -ex "thread apply all bt" -p <pid>` (lock/wait cycle).
- **Spin**: macOS `sample <pid> 3`, `xctrace`; Linux `perf record -F 99 -g -p <pid> -- sleep 3 && perf report --stdio` (hot loop).
- **Crash**: macOS `lldb -c <core> --batch -o "bt all"`; Linux `coredumpctl gdb --batch -ex "bt full"` (faulting PC/locals).
- **Symbols**: macOS `atos -o <dSYM> -l <load> <pc>`; Linux `addr2line -f -C -e <bin> <off>` (`file:line`).
- **Leaks & retain cycles**: capture heap/memgraph after driving the release-expected flow (`leaks --outputGraph=<path>.memgraph <pid>`, `leaks --traceTree=<addr> <file.memgraph>`, or `--groupByType` when unreachable self-cycles lack root paths). Identify intended lifetime, delete the retaining edge (lazy allocation != leak fix), and prove the specific type/path vanishes on recapture.

## 2. DWARF & Debug-Info Forensics (`llvm-dwarfdump`)

- **Tool & container traps**: run `dwarfdump --version` first (LLVM `llvm-dwarfdump` vs libdwarf `dwarfdump` flags differ). On macOS, linked Mach-O binaries carry **no** DWARF (it stays in `.o` until `dsymutil` builds `.dSYM`)—point `llvm-dwarfdump` at the UUID-matched `.dSYM` (`--uuid`) or `.o`, never the stripped executable (`pyelftools` is ELF-only; use LLVM tools or Rust `gimli`+`object` / `libdwarf` for Mach-O).
- **Query escalation**: `--find=<name>` (fast accelerator lookup, non-exhaustive) → `--name=<pat> [--regex]` (exhaustive) / `--lookup=<pc>` (**program address**, never DIE offset) → `--debug-info=<die_offset> --show-children` (parameters, locals, struct fields) → `pyelftools`/`gimli`/`libdwarf` script (never hand-parse DWARF).
- **DIE indirection & integrity**: resolve `DW_AT_abstract_origin` (inlined frames) and `DW_AT_specification` (out-of-line definitions) chains and walk `DW_AT_type` modifier wrappers (`DW_TAG_const_type`, `DW_TAG_pointer_type`) before concluding data is absent; audit suspect binaries/rewriters via `llvm-dwarfdump --verify` (`--verify-json`) and `--statistics` (check `DW_AT_producer` for forced `-gdwarf-2/3` flags).

## 3. Falsification Ledger

| Try | Premise | Probe & Metric | Verdict |
| --- | --- | --- | --- |
| `1` | "Indexing is just slow" | Longer timeout: still hung | **Unresolved** |
| `2` (after handoff) | Same | Single worker still hangs; `sample`/`eu-stack`: caller holds mutex while joining worker waiting on it | **Falsified** |

Stop and hand off the wait cycle.
