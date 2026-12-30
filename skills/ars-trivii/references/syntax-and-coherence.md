# Syntax Trees, Coherence Arcs & Logical Precision (Language-Agnostic)

Prose converts a **web** of causal and structural dependencies into a **tree** of logical constituents, then serializes that tree into a **1D string** parsed under a cold reader's working-memory limit.

## 1. Functional-Fixity Unpacking & Boundary Triangulation

- **Unpack variable-on-variable blister packs**: phrases like *"Increases in producer contention granularity induce tail throughput stability degradation"* force readers to dereference four nested abstractions at once. Rewrite as actor + event + measurable effect (*"When 16 producers contend for 4 cores, p99 stall time spikes from 5.7 ms to 18.4 ms"*).
- **Defeat functional fixity**: replace abstract workflow-slot labels (*exclusion criterion, assessment token, second mode, fallback target*) with concrete inputs, predicates, actors, and state transitions (*"archived tenants"*, *"boolean pass/fail flag"*, *"read-only recovery mode"*).
- **Triangulate subtle boundaries**: whenever an invariant or rule admits edge-case misreading, pair one minimal conforming case with one minimal rejected counterexample, then verify against a fresh-context reader view.

## 2. Parse-Tree Geometry & Working-Memory Scheduling

- **Eliminate center-embedded suspension**: never wedge a multi-clause qualifier between a subject and its main verb (*"The hypothesis, that retrying a checkpoint that during leader election failed corrupts state, is false"* → *"A failed checkpoint retry during leader election does not corrupt committed state"*). Flatten nested `if A (when B [unless C])` ladders into ordered preconditions or an explicit decision table.
- **Prevent low-attachment misbinding**: readers attach a trailing modifier to the nearest plausible constituent. In specs and incident notes (*"postmortem on data loss with four SREs"*, *"reject requests from peers with expired leases"*), pull mutually attracted non-neighbors apart or re-order constituents (*"four-SRE postmortem on data loss"*, *"reject any request whose peer holds an expired lease"*) so only one parse tree exists.
- **Tree-level parallelism**: coordinate elements of matching syntactic and semantic rank across bullet lists, headings, correlatives (`both X and Y`, `either X or Y`, `not only X but Y`), and comparands—always compare metric to metric (*"`v2`'s p99 failover latency is lower than `v1`'s"* or *"than that of `v1`"*, never *"lower than `v1`"*).

## 3. Macro Arcs, Topic Strings & Rule of One Variable

- **Choose a predictable macro spine (never a debugging diary)**:
  - *Architecture / system overview*: global topology → component zoom → boundary contracts.
  - *Runtime / protocol mechanics*: ingress → pipeline/state stages in execution order → egress/commit.
  - *Root-cause analysis*: impact & blast radius → causal chain → structural invariant fix.
  - *Evaluation / trade-off argument*: scoped claim → mechanism → test ruling out rival hypotheses → operating limits.
- **Topic strings & entity lifecycle (`given-before-new`)**: keep the active subsystem or protagonist in early topic/subject position across a paragraph, stepping to a new focus via end-to-start chaining (`A -> B. B -> C.`). Introduce a new entity explicitly (`a replica`), then track it with definite reference (`the replica`), an unambiguous pronoun, or a clear superordinate.
- **Rule of One Variable**: when comparing designs, regions, versions, or before/after measurements, hold sentence frame, terminology, units, and **metric polarity** constant while varying only the contrasted value. Never compare *"Region A failed `< 2%`"* against *"Region B succeeded `99%`"*; align both to failure rate (`< 2%` vs. `1%`) or both to success rate (`> 98%` vs. `99%`).
- **Single, exact coherence connectives**: mark each logical link once (never *"The reason X stalled is because..."*) using the exact relation:
  - *Resemblance / contrast*: `similarly`, `by contrast`, `whereas` (avoid temporally ambiguous `while` when simultaneous timing could be misread).
  - *Contiguity / sequence*: default to chronological order; if spotlighting the outcome first, mark prior cause explicitly (`because X had overflowed`, `after`).
  - *Cause vs. concession*: `because` / `therefore` vs. `although` / `despite`.
  - *Attribution*: tag unverified customer reports, vendor claims, or untested hypotheses explicitly (*"The NIC vendor claims X; local repro has not confirmed it"*) so readers never mistake attribution for verified fact.

## 4. Negation, Quantifiers, Conditionals & Proportionality

- **Unpack covert & stacked negatives**: words like *few, doubt, deny, prevent, avoid, unless, fail to disallow* carry hidden logical negation. Replace stacked negatives with direct positive predicates where possible.
- **Plausible negation**: negate only claims a competent reader expects to hold; to rebut an unfamiliar misconception, stage it in two steps (*"A wall-clock timestamp looks monotonic across local calls; in fact, an NTP step can move `CLOCK_REALTIME` backward"*).
- **Pin quantifier & causal negation scope**:
  - Place `not`, `only`, `just`, and `even` immediately beside their target (*`not all nodes fenced`* or *`only 3 of 5 nodes fenced`*, never *`all nodes did not fence`*).
  - Ban scope-ambiguous `X not Y because Z` (*"Nodes did not fence because quorum was lost"*): write either *"Because quorum was lost, nodes skipped fencing"* or *"Nodes failed to fence not because quorum was lost, but because lease timers read `CLOCK_REALTIME`."*
- **Open vs. counterfactual conditionals**: keep live runtime branches in open indicative mood (*"If the lease expires, the worker aborts"*); keep unrealized postmortem paths strictly counterfactual (*"If the watchdog had detected the clock jump earlier, fencing would have blocked the write"*).
- **Evidentiary proportionality**: match prose length to evidentiary weight; isolate limitations and counterarguments in dedicated sections rather than hedging every sentence; test whether mechanisms compose rather than framing false dichotomies; critique technical arguments, never motives.
