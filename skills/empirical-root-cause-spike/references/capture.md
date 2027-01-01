# Runtime Forensics Capture & Recovery (`empirical-root-cause-spike`)

Bounded runtime evidence capture and handoff mode for `implementor`, `developer`, and `test-runner` (and `sherlock` during live crash/hang/leak/DWARF triage). For authorized independent Sherlock root-cause spikes, git archaeology, offline trace SQLite analysis, or throwaway prototypes, load [spike.md](spike.md).

## 1. Authority & Scope Boundary

- **Bounded capture proceeds without Sherlock pre-authorization**: load for crashes, hangs, deadlocks, memory leaks/retain cycles, DWARF/symbol triage, unexplained runtime failures, or a **1st failed fix**.
- **Negative trigger (skip)**: skip on greenfield work and ordinary 1st unit-test assertion misses (count `0` failed fixes and proceed with focused unit-test diagnosis and repair, not escalation).
- **Authorized 2nd repair**: after Sherlock returns `[CONTRACT IMPACT: NONE — ROUTE TO IMPLEMENTOR]` or `[CONTRACT IMPACT: HYPOTHESIS REVISION — ROUTE TO IMPLEMENTOR]`, the authorized 2nd repair (`implementor` repair → `test-runner` verification) proceeds without resetting caps for unauthorized retries.

## 2. Evidence Before Guesses

- Gather failing build or live process evidence first: failure output, symbolized crash stacks, DWARF/UUID-verified debug info (`llvm-dwarfdump`), thread/lock waits, heap/memgraph ownership paths, or CPU profiles.
- Before editing, isolate the faulting frame (crash), wait cycle (deadlock), retaining edge (leak), hot loop (spin), or failing path (failed fix); **never invent frames**, and for crashes never claim a fix prior to actual core/backtrace inspection.
- **Bounded runtime telemetry (authorized edits only)**: when adding runtime telemetry during an authorized edit, emit one bounded subsystem/category-filterable event per action transition (`0` secrets/PII or value dumps), verify firing via filtered live logs, and strip noisy debug logs before finishing (read-only capture roles such as `test-runner` never edit source to add instrumentation).
- Cross-platform macOS (`sample`/`spindump`/`.ips`/`lldb`/`atos`/`leaks`/`log stream`) & Linux (`eu-stack`/`perf`/`coredumpctl`/`gdb`/`addr2line`) commands, DWARF traps, leak proof steps, and falsification ledger template: [native-crash-and-hang-triage.md](native-crash-and-hang-triage.md).

## 3. Write Before Run & Falsification Ledger

- Carry the persistent **falsification ledger** from attempt one across handoffs (`attempt -> premise -> probe/measurement -> verdict`).
- Record each hypothesis and planned change **before** execution; revert denied edits cleanly to baseline before the next attempt—never stack failed tweaks.
- Verdict enum: `Falsified`, `Confirmed`, or `Unresolved` (insufficient evidence). Log denied evidence retrieval (e.g. `permission denied` on a core file) as `Unresolved`—never as evidence for or against a premise—and take an authorized alternative evidence path or hand off rather than applying an unsupported fix.
- Preserve existing captures (`.cpuprofile`, `.json.gz`, spindump, `.heapsnapshot`, core/log) as fixed read-only datasets—never overwrite by re-running.

## 4. 2-Failure Breaker (Cross-Handoff)

- Two failed fixes per defect (even across different premises or flag, timeout, env, or wrapper variants) or two failed runs of one acceptance gate (even different blockers) across owners/handoffs → **no 3rd try**.
- Exclude intended local pre-fix RED and edit-compile loops; a verified fix separates defects. Changing premises or owners never resets per-defect or tighter caps.
- At a role or gate stop, hand off the falsification ledger and failure evidence (`[NEEDS ROOT-CAUSE DIAGNOSIS]` with SHA, output, and repro) instead of probing. Otherwise state the premise and test it only within authority.

## 5. Causal Proof & Zero False Greens

- **Banned false-green patterns**: `exit(0)` masking wrappers, swallowed errors/exceptions, weakened or deleted assertions, blind CI/local retry loops, and arbitrary timeout bumps.
- **Causal completion**: require a causal barrier, join, or observable acknowledgement (such as a readiness signal or pipe EOF + child join with expected state and no stray child left running)—never `sleep`, zero-work runs, or a single lucky pass.
- **Memory leaks & retain cycles**: lazy deferral/allocation is scope reduction, **not** a fix—delete the retaining edge and prove the **specific leaked type/path disappears** on the identical flow (never claim success solely because total leak count fell).
- **Real artifact before/after**: run the same nonempty workload on the real artifact—failure before, absent after. For intermittent native or dangling-pointer bugs, narrow to the failing file filter and require `>= 25` consecutive clean runs or deterministic schedule proof. Log exact command, unmasked exit code, and oracle.
