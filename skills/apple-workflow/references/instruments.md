# Instruments & `xctrace` Safeguards

For `.trace` capture/analysis (route iOS ETTrace/memgraph to `build-ios-apps:ios-ettrace-performance` / `:ios-memgraph-leaks`; edit app code only when remediation is requested).

- **Scope & authorization**: confirm attach vs launch vs system-wide, target device, duration, and Debug vs Release config (**system-wide tracing requires explicit user authorization**; never auto-escalate if `--attach` fails). Pick an unused `.trace` output path (delete old bundles only if authorized) and narrow exports via signposts/time windows.
- **Quoted exit-gated capture** (never pipe/parse whitespace-broken stdout; never analyze failed/stale captures):
  ```sh
  TRACE_OUTPUT="<unused path>.trace"
  if xcrun xctrace record --template "<template>" --attach "<proc>" --time-limit "<dur>" --output "$TRACE_OUTPUT"; then
    xcrun xctrace export --input "$TRACE_OUTPUT" --toc
  else
    exit $?
  fi
  ```
- **Interpretation**: hot frames, allocation spikes, GPU stalls, and waits are **investigative leads, not proven causes**—ground claims in build config, symbols, and source, preserve `.trace` bundles, and separate observations from causal validation.
