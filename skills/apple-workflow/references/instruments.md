# Instruments & Trace Safeguards

Use for `xctrace` recording or `.trace` analysis across Apple platforms (for iOS ETTrace or memory-graph leaks, route to `build-ios-apps:ios-ettrace-performance` / `build-ios-apps:ios-memgraph-leaks`). Generic perf advice needs no recording; modify app code only if remediation is requested.

## Recording & Chaining
- Check for an installed profiling plugin first; else use `xcrun xctrace` (`list templates`, `list devices`, `record`, `export`).
- Clarify unspecified scope (attach vs launch vs system-wide; macOS vs simulator/device) before recording; **system-wide recording requires explicit authorization**. Pick an unused output path (delete existing bundles only if authorized). Resolve requested analysis slices via logs/signposts instead of summarizing the whole trace.
- **Quote paths & gate on exit status** (never pipe/parse stdout—spaces break parsing and pipes mask recording failures):

```sh
TRACE_OUTPUT="<unused path>.trace"
if xcrun xctrace record --template "<template>" \
    --attach "<process>" --time-limit "<duration>" \
    --output "$TRACE_OUTPUT"; then
  xcrun xctrace export --input "$TRACE_OUTPUT" --toc
else
  exit $?
fi
```

- Wait for manual sessions to finalize cleanly; report recording failures directly (never analyze an absent or stale trace).

## Evidence Interpretation
Correlated events, hot symbols, allocation spikes, GPU frame stalls, and wait intervals are **leads, not proven causes**. Ground findings in captured window, template, device, build config (Debug vs Release), symbols, and source; separate observations, hypotheses, and causal validation; preserve original `.trace` bundles and report collection limits.
