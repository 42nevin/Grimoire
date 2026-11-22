# Instruments & Trace Safeguards

Read for an Instruments (`xctrace`) recording or `.trace` analysis request on
any Apple platform (macOS, iOS, iPadOS, watchOS, tvOS, visionOS). Generic
performance advice does not require a recording. For iOS ETTrace simulator
profiles or memory-graph leak comparisons, route to
`build-ios-apps:ios-ettrace-performance` or `build-ios-apps:ios-memgraph-leaks`
while preserving the same target-scoping and evidence discipline. Modify
application code only when remediation is requested.

## Recording and chaining

Check for a matching installed profiling plugin first; otherwise use
`xcrun xctrace` directly (`xctrace list templates`, `xctrace list devices`,
`xctrace record`, `xctrace export`) for Time Profiler, Allocations, Leaks, App
Launch, Hangs, Core Animation, Metal System Trace, Network, or Energy profiles.

When both recording and analysis/export are requested, record successfully
before analyzing.

Keep the requested target, platform/device, collection scope, and signing
requirements. If the target is unspecified, clarify attach, launch, or
system-wide (and macOS vs. simulator/device) before collecting. System-wide
recording requires explicit authorization for that wider collection. Choose an
unused output path; remove an existing bundle only when its removal is
authorized. Resolve a requested analysis slice from logs/signposts before the
main analysis rather than silently summarizing the entire trace.

Retain the explicit trace path, quote all trace/output paths, and gate export or
analysis on recording exit status rather than piping or parsing whitespace-
delimited stdout (which breaks on spaces in paths and can mask recording
failures):

```sh
TRACE_OUTPUT="<unused trace output path>.trace"
if xcrun xctrace record --template "<template>" \
    --attach "<requested process>" --time-limit "<requested duration>" \
    --output "$TRACE_OUTPUT"; then
  xcrun xctrace export --input "$TRACE_OUTPUT" --toc
else
  trace_status=$?
  exit "$trace_status"
fi
```

For manual sessions, wait for the recording process to finalize and exit cleanly
before exporting or analyzing. Report a recording failure as such rather than
analyzing an absent or previous trace.

## Evidence interpretation

Correlated events, hot symbols, allocation spikes, GPU frame stalls, and wait
intervals are investigation leads, not demonstrated causes. Ground findings in
the captured window, template/configuration, target device, build configuration
(Debug vs. Release), symbols, and source when available. Separate observations
from hypotheses and causal validation; preserve original `.trace` bundles and
report collection limits.
