# Instruments Safeguards

Read for an Instruments recording or `.trace` analysis request. Generic
performance advice does not require a recording. Modify application code only
when remediation is requested.

## Recording and chaining

Resolve the installed SwiftUI Expert skill directory and set `SKILL_DIR` to it.
Read its `references/trace-recording.md` to record, or
`references/trace-analysis.md` to analyze. Execute its bundled
`scripts/record_trace.py` and `scripts/analyze_trace.py`; do not keep a local copy.
When both operations are requested, record successfully before analyzing.

Keep the requested target, collection scope, and signing requirements. If the
target is unspecified, clarify attach/launch/system-wide before collecting.
System-wide recording requires explicit authorization for that wider collection.
Choose an unused output path; remove an existing bundle only when its removal is
authorized. Resolve a requested analysis slice from logs/signposts before the
main analysis, rather than silently analyzing the entire trace.

Retain the explicit trace path, quote script/trace/output paths, and test recording
success. Whitespace-delimited log extraction loses paths containing spaces, and
a pipeline can mask recording failure. For an authorized fixed-duration attach
recording, adapt the target, duration, and destination in this pattern:

```sh
TRACE_OUTPUT="<unused trace output path>"
if python3 "${SKILL_DIR}/scripts/record_trace.py" \
    --attach "<requested app>" --time-limit "<requested duration>" \
    --output "$TRACE_OUTPUT"; then
  python3 "${SKILL_DIR}/scripts/analyze_trace.py" \
    --trace "$TRACE_OUTPUT" --json-only
else
  trace_status=$?
  exit "$trace_status"
fi
```

For manual sessions, follow the plugin's stop-file/finalization procedure; start
analysis only after the recording process exits successfully. Report a recording
failure as such rather than analyzing an absent or previous trace.

## Evidence interpretation

`main_running_coverage_pct` estimates coverage from observed main-thread samples
against an assumed one sample per millisecond in the correlation window. Check
the recording configuration and data coverage before interpreting it as CPU
utilization. Missing samples can mean collection gaps, not just inactivity.

- Below 25%: investigate waiting/blocking, corroborating thread states, stacks,
  and the operation. `Task.sleep` or an async actor call can suspend a task without
  blocking the main thread.
- At least 75%: CPU-intensive main-thread work is a candidate; inspect hot
  symbols and callers. Coverage alone does not prove CPU saturation.
- Between those thresholds: inspect both execution and waiting evidence; the
  percentage alone is inconclusive.

Correlated events, hot views, and invalidation edges are investigation leads,
not demonstrated causes. Ground findings in the captured window, configuration,
symbols, and source when available. Separate observations from hypotheses and
causal validation; preserve original trace bundles and report collection limits.
