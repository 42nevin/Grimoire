# English Realization (`lang-en`)

English allows rich multi-clause sentences when syntax schedules low working-memory load (`light-before-heavy`) and preserves unambiguous parse-tree joints.

## 1. Clause Architecture & Reordering Gadgets

- **Right-branching `light-before-heavy`**: get to the main subject and finite verb early; hang heavy prepositional chains, relative clauses, and qualifiers on the right branch.
- **Unpack >3-noun pre-head piles**: English pre-nominal noun stacks hide internal attachment (`shard replica state transition timeout configuration` → `the timeout configuration for shard-replica state transitions`).
- **Deliberate voice, converse verbs & heavy-NP shift**:
  - Default to **active voice** when the actor is the topic or holds normative responsibility (`The coordinator fences stale leaders`).
  - Use **passive voice** or **converse verbs** (`B receives from A` vs. `A sends to B`; `B waits on A` vs. `A blocks B`) deliberately when the patient is the established **given** topic and the actor is unknown, irrelevant, or a heavy **new** phrase—and in object relative clauses where passivization shortens the filler–gap memory span.
  - Use **heavy-NP shift** when a direct object dwarfs a short complement (*"Write to WAL [every dirty page whose LSN exceeds the last checkpoint]"*).

## 2. Tree Signposts, Agreement & Folklore vs. Real Traps

- **Keep garden-path boundary markers**: retain `that`, `who`, `the`, and repeated prepositions/auxiliaries whenever dropping them lets adjacent words form a false temporary constituent (*"Confirm `that` the snapshot readers pinned before compaction..."*).
- **Check agreement and attachment on the tree**:
  - Match head nouns to verbs across intervening prepositional phrases, and ensure separated heads govern compatible prepositions (*"isolated `from`, and prioritized `over`, background compactions"*).
  - Fix **hijacked dangling modifiers**: an opening participial or infinitive clause (*"When retrying a timed-out RPC, ..."*, *"To preserve linearizability, ..."*) must bind to the grammatical subject of the main clause (*"...the client attaches the same idempotency key"*, not *"...p99 latency stays flat"*).
- **Ignore Latinate superstitions that hurt clarity**:
  - Split infinitives freely when pinning adverb scope (`to immediately abort` != `to abort immediately`).
  - Strand prepositions when idiomatic, open sentences with `And`, `But`, or `Because` for crisp discourse links, and use singular `they` for indefinite antecedents—or pluralize carefully without corrupting 1:1 ownership (*"Each worker flushes its own queue"*, not *"Workers flush their queue"*).

## 3. Technical Punctuation

- **Protect core joints & ban comma splices**: never insert a single comma between a heavy subject and its verb, or before an integrated `that` content clause (`the hypothesis that...`). Never join independent clauses with `, however,` or `, therefore,`—use `; however,`, a period, a colon, or a coordinating conjunction.
- **Restrictive vs. nonrestrictive clauses**: in technical contracts this distinction changes runtime behavior—use comma-free `that` for **restrictive** filters narrowing which items qualify (*"Evict leases `that` lack a heartbeat"*) and paired-comma `, which ... ,` strictly for **nonrestrictive** commentary applying to the whole set.
- **Serial comma, compound hyphens & literal quotes**:
  - Always use the serial comma (`A, B, and C`) to prevent list-tail misgrouping.
  - Hyphenate multi-word pre-nominal modifiers to block false noun attachment (`lock-free ring`, `64-KiB frame`, `zero-copy parser`; omit hyphens after `-ly` adverbs).
  - Use `:` after an independent clause to introduce an explanation, amplification, or list; limit `—` dashes to at most one spotlight or parenthetical pair per sentence.
  - **Logical punctuation around literals**: place periods, commas, colons, and semicolons **outside** quotation marks or backticks around commands, flags, strings, and identifiers (``Run `bench-ring --mode jitter`, then pass `--verify-order`.``).

## 4. Quantity & Software-Engineering Confusables

- **Quantity & number**: use `fewer` for discrete countable items (`fewer retries`, `fewer allocations`); `less than`, `under`, `over`, and `more than` are idiomatic for continuous quantities, units, thresholds, and bounds (`less than 4 GiB`, `under 50 ms`, `over 10,000 req/s`). Use `between` for pairwise transitions/relations across *N* named endpoints (`transitions between Idle, Draining, and Closed`) and `among` for collective distribution. Keep `criterion`/`phenomenon` (singular) distinct from `criteria`/`phenomena` (plural); `data` takes singular mass agreement in technical prose (`the data is checksummed`).
- **Ten confusables that corrupt technical meaning**:
  - **mitigate** (reduce severity: *mitigate blast radius*) != **militate against** (weigh against: *latency bounds militate against synchronous fsync*); *"mitigate against"* is ungrammatical.
  - **refute** (factive: *prove false with evidence*) != **dispute / reject** (merely challenge or deny an unproved claim).
  - **prescribe** (mandate/require) != **proscribe** (forbid/ban).
  - **parameter** (configurable variable or formal argument) != **boundary / constraint / limit**.
  - **practicable** (feasible to put into practice) != **practical** (useful, sensible, cost-effective).
  - **home in on** (converge on a target/fault) != **hone** (sharpen an edge or skill; *"hone in on"* is a blend error).
  - **affect** (verb: influence) != **effect** (noun: result; formal verb: bring about, *effect a cutover*).
  - **comprise** (the whole comprises the parts: *the cluster comprises 5 nodes*) != **compose** (parts compose the whole / *is composed of*).
  - **simplistic** (pejorative: naively reductive) != **simple / clean** (uncomplicated).
  - **fulsome** (pejorative: cloyingly excessive/unctuous) != **full / thorough / comprehensive**.
