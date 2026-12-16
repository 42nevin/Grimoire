# Debate Record

Apply [spec-workflow](../SKILL.md):

| Stage | Required Audit Fields |
| --- | --- |
| Selection | Government ID/family; Debate-eligible (`standard`) distinct families (excluding `reserve` unless Principal specifies); selected Opposition family → intra-family endpoint order (primary → declared same-family pre-dispatch fallback, logging skip reason); verified bindings |
| Inputs | Frozen common brief + scout pack revisions; isolated return note IDs |
| Seals | A & B `(author, note ID, rev, full SHA-256)`; whether A froze before B dispatch or wake buffering was proven |
| Reveal | Rechecked seals; for external bridge: exact note, canonical report + SHA-256 marker, received Lead wake |
| Critique | Counterexamples, challenged assumptions, alternatives, and dissent altering final boundary |
| Disposition | Converged, 1 factual/prototype Sherlock spike, or Principal value ruling via PM; residual risk |

## Five-line value tie card

1. Concrete user/failure scenario.
2. Option A + exact `FR`/`DP`/code boundary.
3. Option B + exact `FR`/`DP`/code boundary.
4. Evidence, practical tradeoff, and residual uncertainty.
5. Lead recommendation + exact Principal decision needed.
