# Artifact Playbooks

Open the section matching the deliverable being drafted, revised, or reviewed.

## 1. Research, Benchmark & Architecture Writeups

1. **Three-sentence pre-writing gate** (lock before drafting full prose):
   - *Scoped finding* intelligible to an engineer in an adjacent domain.
   - *Operational delta*: what decision, threshold, or invariant changes for builders or verifiers.
   - *Anchor evidence*: the single strongest figure, table, or trace (`Figure 1` / `Table 1`).
2. **Drafting contract**:
   - **Title the finding, not the topic**: *"Bounded Slot-Jitter Cuts 16-Producer Ring-Buffer p99 Stalls 3x Under Core Oversubscription"*, not *"Investigating Ring Buffer Retry Behavior"*.
   - **Claim + scope + calibrated metric upfront**: open with the finding, workload bounds (`16` producers on `4` cores, `64 KiB` frames), sample size `n`, and spread/range (`p99 18.4 ms, range 11.2–41.0 ms -> 5.7 ms, range 4.9–7.8 ms`, `n = 12` bursts).
   - **Mechanism, rival-hypothesis test & paired raw trace**: explain *why* the effect occurs, show the check ruling out competing explanations, carry **one running example** across sections, explain the hardest step twice (in direct prose and via trace/diagram/example), and pair every aggregate metric or chart with **one concrete raw observation** (*"In burst #7, `T3` stalled `41.0 ms` behind preempted `T1` at `seq=1024`"*).
   - **Selective dead-end pruning**: cut chronological lab notes, chat residue (*"after reverting PR #412"*), and trivial blunders (compile typos, off-by-one constants). Retain a failed approach **only** when a competent engineer would plausibly try it again (e.g., why `yield_now()` spin-backoff starves under OS preemption), stating its exact failure mechanism.
   - **Explicit untested limits**: state unverified regimes inline or in a dedicated scope/limits paragraph (*"Frames `> 64 KiB` over `io_uring` remain untested"*).
3. **Three-pass revision loop**:
   - *Pass 1 (Structural skeleton)*: verify that title + section headings + claim-first captions alone state the complete argument.
   - *Pass 2 (Cold-reader check)*: verify a reader without session context recovers claim, mechanism, evidence, and limits unambiguously.
   - *Pass 3 (Compression & ledger audit)*: cut ~20% of word count and re-verify every number, unit, and CLI flag against the raw measurement ledger.

## 2. Postmortems & Root-Cause Analyses (RCAs)

- Lead with **customer/system impact window, blast radius, and verified causal mechanism**—never an hour-by-hour Slack chronology.
- Separate: (1) observable timeline & `k/n` metrics, (2) proximate trigger vs. latent structural vulnerability, (3) detection/fencing counterfactual (*what invariant would have contained it*), (4) unconfirmed external claims (e.g., vendor firmware hypotheses), and (5) concrete remediation items with owner and verification oracle.

## 3. Normative Specs, RFCs & ADRs

- Separate binding constraints from revisable tactics and targets by source, not AC or `FR`/`C` labels.
- Write requirements as falsifiable predicates: explicit actor, condition before action, human-scale units (`ms`, `MiB`), zero unanchored pronouns, and `1` must-pass + `1` must-reject boundary case for non-obvious rules.
- Keep the Spec body focused on timeless contract truth; isolate rejected alternatives and tradeoff history in the ADR/Decision rationale section.

## 4. Operational Runbooks

Operators under incident pressure often execute the first command block they see:
- State exact prerequisites and environment checks first.
- Use active second-person imperatives. Place an inline **specific-loss and verified-precaution warning** immediately *before* any destructive or mutating command, even when source notes bury the caveat at the end:

  > Warning: This operation irreversibly deletes every unsynced journal entry. Verify that a current backup is readable and complete first. Only then run `journal reset --all`.

- Preserve exact prohibition scope (*"Never retry non-idempotent appends"*—neither weakening `"must not"` into advice nor over-broadening it to all appends) and pair each step with a readback verification command.

## 5. Commits, PRs, Release Notes, Prompts & CLI/UI Copy

- **PR & release drafts**: describe proposed vs. landed scope accurately—never state unbuilt or unrun checks as already verified, and cut diff-relative residue (*"previously we..."*) from code comments, tests, and docs.
- **CLI & UI micro-copy**: structure errors and warnings as `[what failed] -> [concrete cause/value] -> [exact recovery action or command]` in user-domain terms, avoiding internal enum dumps, passive voice, and apologetic filler.
- **Agent & system prompts**: front-load positive target behavior using canonical pretrained terms, inline rules shared by every branch, gate single-branch references behind explicit *"open before X"* pointers, and close procedures with exhaustive, checkable completion criteria.
