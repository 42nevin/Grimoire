---
name: swiftui-api-modernization
description: "Modernize SwiftUI APIs or resolve deprecations within the requested code and deployment target."
---

# SwiftUI API Modernization

Use for requested modernization/API-currency reviews or a deprecation directly
blocking the task. Ordinary SwiftUI implementation or refactoring does not require it.

Determine the platform, deployment target, and SDK first. Search the relevant API
section in [Latest APIs](references/latest-apis.md); verify availability and semantic
compatibility against the installed SDK or current Apple documentation. The reference
is organized primarily by iOS version, not a macOS availability matrix.

For soft deprecations, read [Soft Deprecation](references/soft-deprecation.md).
Distinguish deprecated or incompatible APIs from APIs that are merely older. Keep
migrations within the requested scope and verify behavior affected by the replacement.

## Provenance

Selected tooling/reference material vendored and adapted from
AvdLee/SwiftUI-Agent-Skill under the MIT License.
See `LICENSE.avdlee`.
