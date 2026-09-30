# API Modernization Safeguards

Read for an explicit modernization/API-currency review or a deprecation directly
blocking the requested task. Ordinary feature work and refactoring stay within
their original scope.

## Availability and scope

Resolve the installed SwiftUI Expert directory and search only the relevant entry
in its `references/latest-apis.md`. Read its `references/soft-deprecation.md` when
soft deprecation matters. These are lookup aids, not proof of availability.
Check the target platform, deployment target, installed SDK, and semantic
compatibility using SDK declarations or current Apple documentation; an iOS
version heading is not a macOS availability matrix.

Classify the API before changing it: hard-deprecated, soft-deprecated, incompatible
with the target, or simply older. An older API is not automatically deprecated.
Soft deprecation alone is informational, not a correctness bug or permission to
expand the assignment.

Review/migrate the explicitly requested code or the directly blocking API.
An explicit request for a broader API audit broadens that scope; a generic request
for observations does not require an unrelated migration scan. During unrelated
feature or bug-fix work, retain existing soft-deprecated usage and avoid unsolicited
migration offers, including other views in the same file. For new code, prefer
current APIs that actually fit the supported target.

## Completion

For replacements, verify affected observable behavior, including state/selection,
navigation or presentation, and accessibility where relevant. Preserve authored
content and history where the change touches an editor. Report the availability
evidence and behavioral verification, and identify anything unverified rather
than treating a clean compile as semantic equivalence.
