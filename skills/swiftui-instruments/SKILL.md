---
name: swiftui-instruments
description: "Record or analyze Instruments traces for SwiftUI responsiveness and resource problems."
---

# SwiftUI Instruments

Use for an Instruments recording or trace-analysis request, including supplied
`.trace` files. Generic performance advice or ordinary SwiftUI work does not require it.

- To analyze a trace, read [Trace Analysis](references/trace-analysis.md) and use
  `scripts/analyze_trace.py`.
- To record one, read [Trace Recording](references/trace-recording.md) and use
  `scripts/record_trace.py`.
- When the request includes both, record and then analyze the resulting trace.

Resolve this skill's installed directory and set `SKILL_DIR` to that path before
using the reference commands. Quote script, trace, and output paths.

Base findings on captured evidence, distinguish correlation from demonstrated cause,
and map symbols to source when the workspace is available. Modify application code
only when remediation is requested. Preserve the recording scope, existing trace
bundles, and the repository's signing requirements.

## Provenance

Selected tooling/reference material vendored and adapted from
AvdLee/SwiftUI-Agent-Skill under the MIT License.
See `LICENSE.avdlee`.
