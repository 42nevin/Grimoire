---
name: runtime-forensics-recovery
description: "Load for crashes, hangs, deadlocks, unexplained runtime failures, or a failed fix. Skip greenfield and ordinary first assertion failures."
---

# Runtime Forensics Recovery

1. **Evidence before guesses**: get relevant failing build or live process evidence first: failure output, symbolized crash stacks, thread/lock waits, or CPU profiles. macOS: `sample`, `spindump`, `.ips` reports, `lldb`, `atos`; Linux: `eu-stack`, `perf`, core dumps (`coredumpctl`, `gdb`, `addr2line`). Before editing isolate the faulting frame (crash), wait cycle (deadlock), hot loop (spin) or failing path (failed fix); never invent frames.
2. **Write before run**: carry the **falsification ledger** from attempt one across handoffs (`attempt -> premise -> probe/measurement -> verdict`). Record each hypothesis and planned change before execution; revert denied edits to baseline before the next attempt. Never stack failed tweaks. Verdict: `Falsified`, `Confirmed`, or `Unresolved` (insufficient evidence).
3. **2-failure breaker** (`principle-attack-the-premise`): two failed fixes on one premise (including flag/timeout/env/wrapper variants) or two failed runs of one acceptance gate (even different blockers) → no third try. An intended local pre-fix RED is not a failed fix. Changing premises or owners never resets per-defect or tighter caps. At a role or gate stop, hand off the ledger and failure evidence instead of probing. Otherwise state the premise and test it only within authority.
4. **Causal proof, zero false greens**: ban `exit(0)` masks, swallowed errors, weakened assertions, blind retries, and arbitrary timeout bumps. Require causal completion (barrier, join, or observable acknowledgement such as a readiness signal). Run the same nonempty workload on the real artifact: failure before, absent after (for intermittent native/dangling-pointer bugs, narrow to the failing file filter and require `>= 25` consecutive clean runs or deterministic schedule proof). Log command, unmasked exit code and oracle; no sleep or lucky pass. Commands & ledger: [references/native-crash-and-hang-triage.md](references/native-crash-and-hang-triage.md).
