# Native Crash & Hang Triage

Commands and ledger for `runtime-forensics-recovery`.

## 1. Cross-Platform Commands

- **Hang**: macOS `sample <pid> 5`, `spindump <pid>`; Linux `eu-stack -p <pid>`, `gdb -batch -ex "thread apply all bt" -p <pid>` (lock/wait cycle).
- **Spin**: macOS `sample <pid> 3`, `xctrace`; Linux `perf record -F 99 -g -p <pid> -- sleep 3 && perf report --stdio` (hot loop).
- **Crash**: macOS `lldb -c <core> --batch -o "bt all"`; Linux `coredumpctl gdb --batch -ex "bt full"` (faulting PC/locals).
- **Symbols**: macOS `atos -o <dSYM> -l <load> <pc>`; Linux `addr2line -f -C -e <bin> <off>` (`file:line`).

## 2. Falsification Ledger

| Try | Premise | Probe & Metric | Verdict |
| --- | --- | --- | --- |
| `1–2` | "Build > 10s" | `sample`/`eu-stack`: 0% CPU pipe/lock cycle | **Falsified** |
| `3` | "Inherited fd" | `CLOEXEC` + EOF barrier; 20/20 `0` (`40ms`) | **Confirmed** |
