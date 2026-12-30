# Writing Styles & Register (Language-Agnostic)

Writing style is a **rhetorical stance**—how writer and reader orient toward the subject—not a natural language. Both *Classic Explanatory Style* and *Operational/Normative Style* apply equally in English, Chinese, or any other language; select stance by reader goal before applying natural-language grammar (`lang-en.md` or `lang-zh-and-mixed.md`).

## 1. Classic Explanatory Style (Explanations, Architecture Docs, RCAs, Research & Guides)

- **Joint visual attention**: direct an equally competent engineer's gaze onto a concrete system, protocol, or trace. Never narrate the act of writing (*"In this section we will discuss..."*), guild activity (*"Recent efforts have examined..."*), scrunched multi-section roadmaps, complaints that a concept is hard to define, or metaconcept wrappers (*level, framework, perspective, construct, context, in terms of*).
- **Verb-first staging → grounded nominalization**:
  - *First mention*: stage any new mechanism or failure with concrete actors and an active state-changing verb (*"When a leader loses quorum, it aborts uncommitted writes"*).
  - *Second mention*: once staged in working memory, compress that event into a specific retro-labeled noun phrase to anchor the next clause (*"This quorum-loss abort prevents split-brain visibility"*—never a bare clause-referring `This` or a pre-packed zombie-noun pile on first encounter).
- **Metaphors & quotation hygiene**: use physical or spatial metaphors only when their topology matches the code (queues draining, leases expiring, backpressure propagating). Purge dead clichés, mixed metaphors, apologetic scare quotes (*`a "smart" retry`*), and quotation marks used for emphasis (*`must "NEVER" block`*).

## 2. Operational / Normative Style (Specs, RFCs/ADRs, Runbooks, Prompts, CLI/UI Copy)

- **Deterministic execution over conversational variety**: optimize for zero-ambiguity parsing and safe action under stress. Name the exact responsible actor, binding obligation or imperative verb, explicit precondition, timeout/size bounds, and observable postcondition.
- **Condition-before-action & closed sets**: place guards, prerequisites, and destructive-consequence warnings *before* the command or state transition they govern. Enumerate valid inputs, states, or actions exhaustively—never end normative lists with *"etc."* or *"and so on"*.

## 3. Register Calibration, Boosters & Hedges

- **Separate register from stiffness**: formality (*register*) varies by artifact—crisp and impersonal in formal Specs/ADRs, direct peer-to-peer in READMEs and PRs, concise and recovery-oriented in CLI/UI errors—without legalese, passive blame-shifting, or bureaucratic diction (*utilize, facilitate, is determinative of*).
- **Delete intensifiers on categorical invariants**: modifiers like *very, highly, extremely, completely, truly* demote binary engineering properties onto a suspect sliding scale (*`atomic`* > *`very atomic`*; *`idempotent`* > *`highly idempotent`*; *`deterministic`* > *`completely deterministic`*). State the invariant unadorned and specify the domain where it holds.
- **Replace CYA hedges with explicit bounds**: defensive qualifiers (*somewhat, fairly, virtually, generally, under normal load, in most cases*) hide unspecified failure boundaries. Replace every hedge with:
  1. **Exact operating bounds**: *"Holds for frames `<= 64 KiB` over TCP; untested on `io_uring` jumbo frames."*
  2. **Measured distribution**: *"Median `5.7 ms` (`range 4.9–7.8 ms`, `n = 12` bursts)."*
  3. **True runtime modality**: keep genuine nondeterminism explicit (*"May drop duplicate ACKs during reconnect"*).
