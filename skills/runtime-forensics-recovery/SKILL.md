---
name: runtime-forensics-recovery
description: "Load ONLY on runtime crashes, hangs, deadlocks, unexplained test/process failures, or after one or more failed fix attempts—never for routine greenfield coding."
---

# Runtime Forensics Recovery

1. **Binary/live telemetry before source guessing**: capture symbolized stacks, thread/lock waits, or CPU profiles first (macOS: `sample`, `spindump`, `lldb`, `atos`; Linux: `gdb`, `eu-stack`, `perf`, core dumps—never invent frames) and isolate the faulting frame, lock cycle, or hot loop before editing.
2. **2-failure premise breaker** (`principle-attack-the-premise`): flag/timeout/env/wrapper tweaks sharing one assumption = one family. After **2 failed fixes**, refuse attempt 3: state the shared premise in 1 sentence, run a falsifying probe, and maintain a **falsification ledger** (`attempt -> premise -> probe/metric -> verdict`) across handoffs.
3. **Causal proof, zero false greens**: ban `exit(0)` masks, swallowed errors, weakened assertions, blind retries, and arbitrary timeout bumps; prove fixes via causal barriers/joins/readiness signals and reproduced-before / absent-after evidence on the real artifact. Commands & ledger: [references/native-crash-and-hang-triage.md](references/native-crash-and-hang-triage.md).
