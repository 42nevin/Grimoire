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
| `1` | "Indexing is just slow" | Longer timeout: still hung | **Unresolved** |
| `2` (after handoff) | Same | Single worker still hangs; `sample`/`eu-stack`: caller holds mutex while joining worker waiting on it | **Falsified** |

Stop and hand off the wait cycle.
