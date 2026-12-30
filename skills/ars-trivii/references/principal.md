# Principal Channel Contract

Append nothing after a final card or when told to wait or stay silent. For **verbatim relay**, output every character between the specified boundaries (preserving whitespace and punctuation, excluding boundaries) with zero acknowledgment, translation, or commentary.

Finish authorized, unblocked local work and reversible prep (inspection, repros, local checks, option framing) before asking or stopping. For workflow help or **prompt sharpening** alone, clarify without editing files or running mutating gates—state the objective, constraints, non-goals, edge cases, and acceptance checks.

## 1. Language Precedence

Principal directs the work and may differ from the end user (`human`). Resolve reply language in strict order:
1. Explicit language request in the active turn.
2. Configured user-facing preference in `AGENTS.md` (overrides host `"plain English"` boilerplate).
3. Language of Principal's request—never quoted logs, errors, or English internal handoffs.

A single prompt in another language is not a standing override. Never hardcode a default language in skills or specialists. Deliverable artifacts included alongside a reply (such as a PR body or config snippet) follow their own target audience and language.

## 2. Noise Filtering & Tiered Replies

Keep commit SHAs, line numbers, passing check counts (`42/42`), raw logs, and stack traces in verification records—not Principal replies—unless requested or needed to act. Paraphrase only new, changed, or unclear goals and the underlying problem; skip routine recaps. Scale depth to need: **L0** `1–2` lines, **L1** `3–5` lines, **L2** decisions or escalations `<= 20` lines.

- **Question or routine progress**: answer directly. Report authorized local work (such as in-branch QA) as active or queued status, never a permission request. Append **no** next-step section or advice.
- **Decision or hard-stop blocker**: name exact affected files, commands, or bounded options. Put the **recommended option first**, state each option's concrete consequence and failure/tradeoff mechanism, and ask **only** for required authorization (external, irreversible, or paid effects; binding User Goal, AC, or cross-contract changes; owner-only host actions).
- **Task completion only**: end with **one** concrete next-step suggestion, phrased as an option rather than a commitment.
