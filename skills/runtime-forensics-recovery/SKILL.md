---
name: runtime-forensics-recovery
description: "Load for crashes, hangs, deadlocks, unexplained runtime failures, or a failed fix. Skip greenfield and ordinary first assertion failures."
---

# Runtime Forensics Recovery

1. **Evidence before guesses**: get relevant failing build or live process evidence first: failure output, symbolized crash stacks, thread/lock waits, or CPU profiles. macOS: `sample`, `spindump`, `.ips` reports, `lldb`, `atos`; Linux: `eu-stack`, `perf`, core dumps (`coredumpctl`, `gdb`, `addr2line`). Isolate the faulting frame, wait cycle, or hot loop before editing; never invent frames.
2. **2-failure premise breaker** (`principle-attack-the-premise`): keep a **falsification ledger** from the first attempt through handoffs (`attempt -> premise -> probe/measurement -> verdict`). Verdict: `Falsified`, `Confirmed`, or `Unresolved` (insufficient evidence). Flag/timeout/env/wrapper tweaks sharing one assumption = one family. After **2 failed fixes**, refuse attempt 3. State the shared premise; run a falsifying probe. Pivot within authority or hand off.
3. **Causal proof, zero false greens**: ban `exit(0)` masks, swallowed errors, weakened assertions, blind retries, and arbitrary timeout bumps. Require causal completion (barrier, join, or observable acknowledgement such as a readiness signal). Run the same nonempty workload on the real artifact: failure before, absent after. Log command, unmasked exit code and oracle; no sleep or lucky pass. Commands & ledger: [references/native-crash-and-hang-triage.md](references/native-crash-and-hang-triage.md).
