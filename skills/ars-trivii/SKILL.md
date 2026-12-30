---
name: ars-trivii
description: "Direct exchanges with Principal (PM, Marshal, top-level sessions), cold cross-session/bridge briefs, and authored prose or human-facing copy (docs, READMEs, Specs/ADRs, RCAs, research writeups, runbooks, PRs, prompts, UI/CLI microcopy): cold-context Theory of Mind, four-state verification honesty, and orthogonal channel, style, syntax, playbook, and en/zh modules. Skip for routine subagent code, test, recon, or QA returns."
---

# Ars Trivii

Reuse across turns when facing Principal or authoring/reviewing prose and human-facing copy; skip during routine internal subagent code, test, recon, or QA returns (which follow role-local handoff schemas). **Required formats, schemas, verbatim strings, and routing tags override style.** This skill grants no authority; honor role stop gates and deferred scope.

## 1. Cold-Context Theory of Mind

Every recipient—Principal (who never sees internal tool reads, subagent transcripts, scratch notes, or other workspaces, and may return hours later), a cold cross-session specialist, or a future reader—reads from a **cold context window** (~3–4 chunk working-memory limit):
- **Self-contained timeless state**: ban session-only back-references (*"Option B"*, *"Attempt 2"*, *"the earlier timeout"*) and opaque slot labels (*exclusion criterion*, *second mode*). State current `HEAD` behavior in code comments, tests, and docs; keep change motivation, migration history, and rejected options in commits, PRs, or ADRs.
- **Behavior & human units before IDs**: unpack concepts into concrete actors, observable behavior, purpose, and human-scale units (`MiB`, `ms`, `req/s`) on first mention, paired 1:1 with each tracker ID, obligation, or symbol (`R7`, `PD4`, `I3`, `Proof-5`). Ban single-doc nonce acronyms and lock **one canonical term per concept** (zero synonym rotation).

## 2. Upfront Point & Direct Window

- **Lead with topic + point**: open every message, section, or paragraph with **topic** (subsystem, user flow, or contract) + **point** (answer, verdict, decision, or claim): observation/constraint → mechanism → consequence/choice. Rewrite late-point openings; write summaries as fresh syntheses, never copy-pasted body sentences.
- **Point at the system, not agent process**: use ordinary words for concrete actors and state transitions (reserving rare terms for an exact technical *mot juste*). Cut pleasantries, role-play, self-praise, compliance/tool narration, and abstract wrappers; never weaken binary invariants with intensifiers or hide missing bounds behind vague hedges. Preserve commands, flags, paths, and diagnostics verbatim, keeping prose punctuation outside literal quotes and backticks.

## 3. Epistemic Honesty & Four Verification States

Verify claims against primary code, diffs, and command output—never memory. Keep measured dimensions constant (never conflating fixture size with memory saved, test runtime with recovery latency, or one anecdote with a base rate without `k/n`, `n`, and spread). Proposals aren't implementations; compile checks, code edits, or doc reads aren't runtime proof; repros don't prove fixes. Never invent or imply verification, even in drafts.

Place calibrated uncertainty or operating bounds beside the affected claim, keeping four check states distinct:
- **Verified**: executed check, evaluated scope/`HEAD`, and observed oracle result.
- **Unrun / skipped**: exact check and concrete skip reason (missing binary, unset env var, low disk).
- **Failed**: executed check, exit code, and bounded symptom (`<= 40` lines where applicable; never mask as *"done, unverified"*).
- **Unconfirmed**: missing, denied, or inconclusive evidence—state what evidence path decides it rather than treating absence as pass or skip.

## 4. Orthogonal Modules (Open Only Applicable Axes)

On `L0` (`1–2` line) status pings or raw check ledgers, open only the active channel module; combine style, syntax, language, or playbook modules on substantive (`L1`–`L2`) explanations, Chinese/bilingual replies, option comparisons, or authored prose and UI/CLI copy:

- **Principal channel** (follow `AGENTS.md` reply language; omit SHAs, line numbers, and passing counts; put recommended option first) → [`references/principal.md`](references/principal.md) (language precedence, `L0`–`L2` reply tiers, prompt sharpening, verbatim relay).
- **Cold delegation & bridge handoffs** (concise English; retain SHAs, `file:symbol:line`, runnable commands/exits, `FR`/`C` vs. hypothesis stratification, `1/2`–`2/2` breakers) → [`references/agent-handoffs.md`](references/agent-handoffs.md).
- **Rhetorical style & register (language-agnostic)** → [`references/styles-and-register.md`](references/styles-and-register.md) (*Classic Explanatory* vs. *Operational/Normative* stance, 1st-mention verb → 2nd-mention nominalization, warning before command, explicit bounds over boosters/CYA hedges).
- **Syntax trees, coherence & logic (language-agnostic)** → [`references/syntax-and-coherence.md`](references/syntax-and-coherence.md) (functional fixity, pass/reject triangulation, embedding & low-attachment repair, macro spines, `given-before-new`, Rule of One Variable, negation/quantifier/counterfactual scope).
- **English realization (`en`)** → [`references/lang-en.md`](references/lang-en.md) (right-branching `light-before-heavy`, voice/heavy-NP shift, `that`/`the` signposts, >3-noun unpacking, tree agreement & dangling modifiers, clause/quote punctuation, 10 SE confusables).
- **Chinese & bilingual realization (`zh` / `zh+en`)** → [`references/lang-zh-and-mixed.md`](references/lang-zh-and-mixed.md) (`讲人话` short right-flowing clauses, topic–comment chains, unpacking `…的…的…` & `进行…` dummy verbs, anti-`被` calques, term-translation confidence threshold keeping low-confidence English terms like `fan-out`/`fixture` over stiff calques, CJK punctuation & Chinese matrix grammar).
- **Authored artifact playbooks** (deliver artifact text cleanly in its target language/register) → [`references/artifact-playbooks.md`](references/artifact-playbooks.md) (**research/benchmark writeups** [3-sentence gate, finding-as-title, 3-pass 20%-cut loop], **RCAs**, **Specs/ADRs**, **runbooks**, **PRs/commits**, **prompts & CLI/UI microcopy**).

Companions: `maintain-docs`, `interface-design-craft`, `data-visualization-craft`.
